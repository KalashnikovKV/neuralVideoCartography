"""Sample captures a reviewer builds without a phone."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response

from nvc.service import schemas
from nvc.service.api.context import (
    BUILD_LIMITS,
    UNAUTHORIZED,
    AppContext,
    caller,
    context,
    int_parsing,
    invalid,
    not_found,
    problem,
)
from nvc.service.api.routes.jobs import added_out
from nvc.service.domain import jobs as domain
from nvc.service.domain.access import Caller

router = APIRouter(tags=["Samples"])

REVIEWERS_ONLY = {403: problem("Not a reviewer workspace", not_a_reviewer=domain.REVIEWERS_ONLY)}


@router.get("/api/samples", responses={**UNAUTHORIZED, **REVIEWERS_ONLY})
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
        **REVIEWERS_ONLY,
        **not_found("No such sample", not_found=domain.NO_SAMPLE),
        **BUILD_LIMITS,
        **invalid(not_a_number=int_parsing("path", "sample_id")),
    },
)
def build_sample(
    sample_id: int,
    response: Response,
    who: Caller = Depends(caller),
    ctx: AppContext = Depends(context),
) -> schemas.Job:
    """Copy a sample capture into the reviewer's workspace and queue its build.

    A sample already built in this workspace answers 200 with that job instead of a new one.
    """
    ctx.jobs.check_reviewer(who)
    ctx.throttle("uploads", who.owner_id)
    return added_out(ctx.jobs.build_sample(who.owner_id, sample_id), response)
