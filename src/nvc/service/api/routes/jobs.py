"""Captures and their builds: upload, list, one job, package files."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Response, UploadFile
from pydantic import TypeAdapter

from nvc.service import schemas
from nvc.service.api.context import NOT_FOUND, TOO_MANY, UNAUTHORIZED, AppContext, caller, context
from nvc.service.domain.access import Caller
from nvc.service.domain.jobs import Added
from nvc.service.models import JobView

router = APIRouter()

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
        400: {"model": schemas.BundleRejected, "description": "Bundle lacks parts"},
        403: {"model": schemas.Problem, "description": "Only a phone session adds captures"},
        413: {"model": schemas.Problem, "description": "Bundle is too large"},
        **UNAUTHORIZED,
        **TOO_MANY,
    },
)
def create_job(
    response: Response,
    bundle: UploadFile = File(...),
    who: Caller = Depends(caller),
    ctx: AppContext = Depends(context),
) -> schemas.Job:
    """Queue a capture bundle (zip).

    The same bundle again returns the existing job; after a service error it queues that job
    again. A capture that failed on its own merits keeps its reason: it needs a new capture.
    """
    ctx.jobs.check_uploader(who)
    ctx.throttle("uploads", who.owner_id)
    return added_out(ctx.jobs.upload(who.owner_id, bundle.file), response)


@router.get("/api/jobs", responses=UNAUTHORIZED)
def list_jobs(
    status: schemas.JobStatus | None = None,
    who: Caller = Depends(caller),
    ctx: AppContext = Depends(context),
) -> list[schemas.Job]:
    """Jobs of the caller, newest first."""

    def load() -> str:
        jobs = [job_out(view) for view in ctx.jobs.list(who.owner_id, status)]
        return JOB_LIST.dump_json(jobs, by_alias=True).decode()

    answer = ctx.lists.answer(who.owner_id, status, load)
    return Response(answer, media_type="application/json")  # type: ignore[return-value]


@router.get("/api/jobs/{job_id}", responses={**UNAUTHORIZED, **NOT_FOUND})
def get_job(
    job_id: str, who: Caller = Depends(caller), ctx: AppContext = Depends(context)
) -> schemas.Job:
    return job_out(ctx.jobs.get(who.owner_id, job_id))


@router.get(
    "/api/jobs/{job_id}/files/{name}",
    response_class=Response,
    responses={
        200: {"description": "Package file", "content": {"application/octet-stream": {}}},
        409: {"model": schemas.Problem, "description": "The job is not a success"},
        **UNAUTHORIZED,
        **NOT_FOUND,
    },
)
def job_file(
    job_id: str, name: str, who: Caller = Depends(caller), ctx: AppContext = Depends(context)
) -> Response:
    """Package files of a successful job; a failed job has nothing to download."""
    found = ctx.jobs.file(who.owner_id, job_id, name)
    return ctx.store.response(found.storage_key, found.media_type, found.download_name)
