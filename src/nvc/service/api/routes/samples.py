"""Sample captures a reviewer builds without a phone."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response

from nvc.service import schemas
from nvc.service.api.context import NOT_FOUND, TOO_MANY, UNAUTHORIZED, AppContext, caller, context
from nvc.service.api.routes.jobs import added_out
from nvc.service.domain.access import Caller

router = APIRouter()


@router.get("/api/samples", responses={**UNAUTHORIZED, 403: {"model": schemas.Problem}})
def list_samples(
    who: Caller = Depends(caller), ctx: AppContext = Depends(context)
) -> list[schemas.SampleCapture]:
    """Captures recorded with the phone app that a reviewer can build without a phone."""
    ctx.jobs.check_reviewer(who)
    return [
        schemas.SampleCapture(
            id=sample.capture.id,
            label=sample.capture.label or f"Sample {sample.capture.id}",
            note=sample.capture.note,
            duration_sec=(
                float(sample.capture.duration_sec)
                if sample.capture.duration_sec is not None
                else None
            ),
            depth_frames=sample.capture.depth_frames,
            size_bytes=sample.capture.size_bytes,
            job_id=sample.job_id,
        )
        for sample in ctx.jobs.samples(who.owner_id)
    ]


@router.post(
    "/api/samples/{sample_id}/build",
    status_code=201,
    responses={
        200: {"model": schemas.Job, "description": "This sample was built here before"},
        **UNAUTHORIZED,
        **NOT_FOUND,
        **TOO_MANY,
    },
)
def build_sample(
    sample_id: int,
    response: Response,
    who: Caller = Depends(caller),
    ctx: AppContext = Depends(context),
) -> schemas.Job:
    """Copy a sample capture into the reviewer's workspace and queue its build."""
    ctx.jobs.check_reviewer(who)
    ctx.throttle("uploads", who.owner_id)
    return added_out(ctx.jobs.build_sample(who.owner_id, sample_id), response)
