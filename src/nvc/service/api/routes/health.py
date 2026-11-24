"""Liveness of the service, for the container health check and the monitoring."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from nvc.service import schemas
from nvc.service.api.context import OPEN, AppContext, context

router = APIRouter(tags=["Service"])


@router.get("/api/health", openapi_extra=OPEN)
def health(ctx: AppContext = Depends(context)) -> schemas.Health:
    """Liveness for the container health check: the API answers and the database is reachable.

    Not logged and not counted in the request metrics; a failure answers 500.
    """
    ctx.access.ping()
    return schemas.Health(status="ok")
