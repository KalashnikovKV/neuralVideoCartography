"""Connecting a computer to the phone, and the phone's list of connected computers."""

from __future__ import annotations

from typing import Literal, cast

from fastapi import APIRouter, Depends, Header, Request, Response

from nvc.service import schemas
from nvc.service.api.context import (
    NOT_FOUND,
    PAIRING_COOKIE,
    TOO_MANY,
    UNAUTHORIZED,
    AppContext,
    caller,
    client_ip,
    context,
    device_only,
)
from nvc.service.domain import pairing
from nvc.service.domain.access import Caller
from nvc.service.domain.errors import NotFound

router = APIRouter()


@router.post("/api/pairings", status_code=201, responses=TOO_MANY)
def start_pairing(
    request: Request,
    response: Response,
    user_agent: str | None = Header(default=None),
    ctx: AppContext = Depends(context),
) -> schemas.Pairing:
    """The login page asks to connect this computer: a QR code and a code, for 2 minutes.

    The secret that will take the session goes into an httpOnly cookie of this browser;
    the QR code and the code only point the phone at this pairing.
    """
    ctx.throttle("pairings", client_ip(request))
    settings = ctx.settings
    with ctx.units.begin() as db:
        created = pairing.start(
            db, pairing.describe_browser(user_agent or ""), settings.pairing_ttl_sec
        )
    response.set_cookie(
        PAIRING_COOKIE,
        created.browser_secret,
        max_age=settings.pairing_ttl_sec + int(pairing.CLAIM_WINDOW.total_seconds()),
        path="/api/pairings",
        httponly=True,
        samesite="strict",
        secure=settings.secure_cookies,
    )
    return schemas.Pairing(
        qr=created.qr, code=pairing.show_code(created.code), expires_at=created.expires_at
    )


@router.post("/api/pairings/claim", responses=TOO_MANY)
def claim_pairing(
    request: Request, response: Response, ctx: AppContext = Depends(context)
) -> schemas.PairingStatus:
    """The login page asks whether the phone approved; the answer signs this browser in."""
    secret = request.cookies.get(PAIRING_COOKIE)
    if not secret:
        return schemas.PairingStatus(status="expired")
    with ctx.units.begin() as db:
        result = pairing.claim(db, secret, ctx.settings.session_ttl_sec)
    if result in (pairing.PENDING, pairing.EXPIRED):
        return schemas.PairingStatus(status=cast(Literal["pending", "expired"], result))
    ctx.set_session(response, result)
    response.delete_cookie(PAIRING_COOKIE, path="/api/pairings")
    return schemas.PairingStatus(status="connected")


@router.post(
    "/api/pairings/inspect",
    responses={**UNAUTHORIZED, **NOT_FOUND, **TOO_MANY},
)
def inspect_pairing(
    key: schemas.PairingKey, who: Caller = Depends(caller), ctx: AppContext = Depends(context)
) -> schemas.PairingRequest:
    """The phone app shows which computer asks before the user approves."""
    device_only(who)
    ctx.throttle("pairing-checks", who.owner_id)
    with ctx.units.begin() as db:
        row = pairing.waiting_for(db, key.qr, key.code)
    return schemas.PairingRequest(browser=row.browser, requested_at=row.created_at)


@router.post(
    "/api/pairings/approve",
    status_code=204,
    response_class=Response,
    responses={**UNAUTHORIZED, **NOT_FOUND, **TOO_MANY},
)
def approve_pairing(
    key: schemas.PairingKey, who: Caller = Depends(caller), ctx: AppContext = Depends(context)
) -> Response:
    """The user agreed on the phone: the computer behind this code gets this phone's maps."""
    device_only(who)
    ctx.throttle("pairing-checks", who.owner_id)
    with ctx.units.begin() as db:
        pairing.approve_waiting(db, key.qr, key.code, who.owner_id)
    return Response(status_code=204)


@router.get("/api/computers", responses=UNAUTHORIZED)
def list_computers(
    who: Caller = Depends(caller), ctx: AppContext = Depends(context)
) -> list[schemas.Computer]:
    """Computers signed in to this phone's maps, for Settings → Connected computers."""
    device_only(who)
    with ctx.units.begin() as db:
        rows = pairing.connected(db, who.owner_id)
    return [
        schemas.Computer(
            id=row.id,
            browser=row.browser,
            connected_at=row.created_at,
            expires_at=row.expires_at,
        )
        for row in rows
    ]


@router.delete(
    "/api/computers/{computer_id}",
    status_code=204,
    response_class=Response,
    responses={**UNAUTHORIZED, **NOT_FOUND},
)
def disconnect_computer(
    computer_id: int, who: Caller = Depends(caller), ctx: AppContext = Depends(context)
) -> Response:
    """Sign a computer out from the phone."""
    device_only(who)
    with ctx.units.begin() as db:
        if not pairing.disconnect(db, who.owner_id, computer_id):
            raise NotFound("This computer is not connected.")
    return Response(status_code=204)
