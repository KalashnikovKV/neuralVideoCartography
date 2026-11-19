"""The phone app registers itself."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from nvc.service import schemas
from nvc.service.api.context import OPEN, TOO_MANY, AppContext, client_ip, context
from nvc.service.domain import access

router = APIRouter(tags=["Devices"])


@router.post("/api/devices", status_code=201, responses=TOO_MANY, openapi_extra=OPEN)
def register_device(request: Request, ctx: AppContext = Depends(context)) -> schemas.DeviceKey:
    """Phone registration: the device key is returned once and kept on the phone.

    The key is the phone's only credential: the service keeps its hash, so a lost key cannot
    be shown again. 10 registrations an hour per address.
    """
    ctx.throttle("devices", client_ip(request))
    with ctx.units.begin() as db:
        _, key = access.create_device(db)
    return schemas.DeviceKey(device_key=key)
