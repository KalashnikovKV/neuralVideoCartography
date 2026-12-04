"""Captures and their builds: upload, list, one job, package files."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Path, Query, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import TypeAdapter

from nvc.service import schemas
from nvc.service.api.context import (
    BUILD_LIMITS,
    NOT_SIGNED_IN,
    PHONE_ONLY_ERROR,
    TOO_MANY,
    UNAUTHORIZED,
    AppContext,
    caller,
    context,
    invalid,
    not_found,
    phone,
    problem,
)
from nvc.service.domain import jobs as domain
from nvc.service.domain.access import Caller
from nvc.service.domain.jobs import Added
from nvc.service.models import JobView
from nvc.service.security import UPLOADS_BUSY

router = APIRouter(tags=["Jobs"])

NO_MAP = not_found("No such job for this caller", not_found=domain.NO_MAP)

# FastAPI writes a response model with pydantic's dump_json; the cached answer is written the
# same way, so it is byte-identical to an answer FastAPI would render itself.
JOB_LIST = TypeAdapter(list[schemas.Job])


def job_out(view: JobView) -> schemas.Job:
    """A ``v_job_status`` row as the API answer."""
    metrics = None
    if view.visual_triangles is not None:
        metrics = schemas.Metrics(
            visual_triangles=view.visual_triangles,
            collision_triangles=view.collision_triangles or 0,
            map_bytes=view.map_bytes or 0,
            collision_bytes=view.collision_bytes or 0,
            zone_m=(float(view.zone_x_m or 0), float(view.zone_z_m or 0)),
            height_m=float(view.height_m or 0),
            coverage=float(view.coverage) if view.coverage is not None else None,
            frame_count=view.frame_count,
            warnings=list(view.warnings),
        )
    return schemas.Job(
        id=view.job_id,
        label=view.label,
        status=view.status,  # type: ignore[arg-type]  # the view only holds the four statuses
        method=view.method,
        reason=view.reason,
        metrics=metrics,
        created_at=view.created_at,
        finished_at=view.finished_at,
    )


def added_out(added: Added, response: Response) -> schemas.Job:
    """201 for a new or requeued job, 200 for one that already existed."""
    if not added.created:
        response.status_code = 200
    return job_out(added.job)


@router.post(
    "/api/jobs",
    status_code=201,
    responses={
        200: {"model": schemas.Job, "description": "The same bundle was sent before"},
        400: {
            "model": schemas.BundleRejected,
            "description": "Not a capture bundle, or it lacks parts",
            "content": {
                "application/json": {
                    "examples": {
                        "missing_parts": {
                            "value": {
                                "detail": {
                                    "missing": ["LiDAR depth"],
                                    "message": "The capture is missing: LiDAR depth.",
                                }
                            }
                        },
                        "not_a_zip": {
                            "value": {
                                "detail": {
                                    "missing": [],
                                    "message": "This file is not a zip archive.",
                                }
                            }
                        },
                    }
                }
            },
        },
        401: problem(
            "No device key or session",
            no_credentials="Sign in to add a capture.",
            not_signed_in=NOT_SIGNED_IN,
        ),
        403: problem(
            "A reviewer or reference workspace cannot add captures",
            not_a_phone=domain.PHONE_UPLOADS,
        ),
        413: problem("Bundle is too large", too_large=domain.TOO_LARGE),
        **BUILD_LIMITS,
        503: problem(
            "The service is receiving the most captures it takes at once", busy=UPLOADS_BUSY
        ),
        **invalid(
            not_a_file={
                "type": "value_error",
                "loc": ["body", "bundle"],
                "msg": "Value error, Expected UploadFile, received: <class 'str'>",
                "input": "a text field",
                "ctx": {"error": {}},
            },
            bad_terms={
                "type": "string_pattern_mismatch",
                "loc": ["body", "terms"],
                "msg": "String should match pattern '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'",
                "input": "yesterday",
                "ctx": {"pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"},
            },
        ),
    },
)
def create_job(
    response: Response,
    bundle: UploadFile = File(
        ...,
        description=(
            "The capture as one zip: `video.mp4`, `poses.json`, `metadata.json` and "
            "`depth/index.json` with its depth frames, at the root or in one folder; "
            "up to 400 MB."
        ),
    ),
    terms: str | None = Form(
        default=None,
        # [0-9], not \d: \d takes any Unicode digit, which the database refuses.
        pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
        description=(
            "The version (date) of the capture terms the user accepted: own place or the "
            "owner's permission, no people, documents or screens in the frame. Kept with the "
            "capture as the record of that consent."
        ),
        examples=["2026-11-26"],
    ),
    who: Caller = Depends(caller),
    ctx: AppContext = Depends(context),
) -> schemas.Job:
    """Queue a capture bundle (zip).

    The same bundle again returns the existing job; after a service error it queues that job
    again. A capture that failed on its own merits keeps its reason: it needs a new capture.
    """
    # The guard has already checked the caller and the uploads rate limit before the body was
    # read (``admit_upload``); the permission is checked again here, where the caller is known.
    ctx.jobs.check_uploader(who)
    return added_out(ctx.jobs.upload(who.owner_id, bundle.file, terms), response)


STATUSES = "'queued', 'running', 'success' or 'fail'"


@router.get(
    "/api/jobs",
    responses={
        **UNAUTHORIZED,
        **invalid(
            unknown_status={
                "type": "literal_error",
                "loc": ["query", "status"],
                "msg": f"Input should be {STATUSES}",
                "input": "done",
                "ctx": {"expected": STATUSES},
            }
        ),
    },
)
def list_jobs(
    status: schemas.JobStatus | None = Query(
        default=None, description="Only the jobs with this status"
    ),
    who: Caller = Depends(caller),
    ctx: AppContext = Depends(context),
) -> list[schemas.Job]:
    """Jobs of the caller, newest first.

    The whole list in one answer: jobs are kept 90 days and a phone has a few dozen at most.
    While a map is being built the phone app asks every 5 seconds, the browser every 3.
    """

    def load() -> str:
        jobs = [job_out(view) for view in ctx.jobs.list(who.owner_id, status)]
        return JOB_LIST.dump_json(jobs, by_alias=True).decode()

    answer = ctx.lists.answer(who.owner_id, status, load)
    return Response(answer, media_type="application/json")  # type: ignore[return-value]


JOB_ID = Path(
    description="The id of the job, `job_` and 12 hex digits", examples=["job_78c2867cf325"]
)


@router.get("/api/jobs/{job_id}", responses={**UNAUTHORIZED, **NO_MAP})
def get_job(
    job_id: str = JOB_ID, who: Caller = Depends(caller), ctx: AppContext = Depends(context)
) -> schemas.Job:
    """One job of the caller; a job of another owner answers 404, like one that does not exist."""
    return job_out(ctx.jobs.get(who.owner_id, job_id))


@router.delete(
    "/api/jobs/{job_id}",
    status_code=204,
    response_class=Response,
    responses={
        **UNAUTHORIZED,
        **PHONE_ONLY_ERROR,
        **NO_MAP,
        409: problem("The map is being built", being_built=domain.BEING_BUILT),
        **TOO_MANY,
    },
)
def delete_job(
    job_id: str = JOB_ID, who: Caller = Depends(phone), ctx: AppContext = Depends(context)
) -> Response:
    """Delete a map from the service: the job, its capture and every file of the package.

    Only the phone app that sent the capture can do it; a connected computer cannot. The map
    disappears from the phone and from every connected computer; the capture stays on the phone
    and can be sent again. A map being built answers 409 until its build ends. Deleting it
    again answers 404. 60 deletions an hour per phone.
    """
    ctx.throttle("deletions", who.owner_id)
    ctx.jobs.delete(who.owner_id, job_id)
    return Response(status_code=204)


@router.get(
    "/api/jobs/{job_id}/files/{name}",
    response_class=Response,
    responses={
        200: {
            "description": "The file, with its media type",
            "content": {
                "model/gltf-binary": {"schema": {"type": "string", "format": "binary"}},
                "application/json": {"schema": {"type": "object"}},
                "image/jpeg": {"schema": {"type": "string", "format": "binary"}},
                "application/zip": {"schema": {"type": "string", "format": "binary"}},
            },
        },
        409: problem("The job is not a success", not_ready=domain.NOT_READY),
        **UNAUTHORIZED,
        404: problem(
            "No such job for this caller, or no such file",
            not_found=domain.NO_MAP,
            no_file=domain.NO_SUCH_FILE,
        ),
    },
)
def job_file(
    job_id: str = JOB_ID,
    name: str = Path(
        description=(
            "`map.glb`, `collision.glb`, `manifest.json`, `bounds.json`, `report.json` (the "
            "package), `package.zip` (the five in one archive), `frame.jpg` and `frame.json` "
            "(a photo of the place and its camera)"
        ),
        examples=["map.glb"],
    ),
    who: Caller = Depends(caller),
    ctx: AppContext = Depends(context),
) -> Response:
    """Package files of a successful job; a failed job has nothing to download.

    `package.zip` comes as an attachment named after the job. The files are the same for the
    life of the job: they never change once it succeeded.
    """
    found = ctx.jobs.file(who.owner_id, job_id, name)
    return FileResponse(found.path, media_type=found.media_type, filename=found.download_name)
