"""Connecting a computer to the phone, and the phone's list of connected computers."""

from __future__ import annotations

from enum import Enum
from typing import Literal, cast

from fastapi import APIRouter, Depends, Header, Request, Response, Security

from nvc.service import schemas
from nvc.service.api.context import (
    OPEN,
    PAIRING_SECRET,
    PHONE_ONLY_ERROR,
    TOO_MANY,
    UNAUTHORIZED,
    AppContext,
    client_ip,
    context,
    int_parsing,
    invalid,
    not_found,
    phone,
    problem,
)
from nvc.service.domain import pairing
from nvc.service.domain.access import Caller

router = APIRouter()

SIGN_IN: list[str | Enum] = ["Sign-in"]
COMPUTERS: list[str | Enum] = ["Computers"]
# What the phone sends: the QR code text or the typed code.
KEY_PROBLEMS = {
    400: problem(
        "Neither or both of qr and code, or not an NVC Maps code",
        neither=pairing.EITHER_KEY,
        foreign_qr=pairing.FOREIGN_QR,
        bad_code=pairing.CODE_FORMAT,
    ),
    **not_found("No computer waits with this code", wrong_code=pairing.WRONG_CODE),
    **invalid(
        not_a_string={
            "type": "string_type",
            "loc": ["body", "qr"],
            "msg": "Input should be a valid string",
            "input": 5,
        },
        not_json={
            "type": "json_invalid",
            "loc": ["body", 0],
            "msg": "JSON decode error",
            "input": {},
            "ctx": {"error": "Expecting value"},
        },
    ),
}


@router.post("/api/pairings", status_code=201, tags=SIGN_IN, responses=TOO_MANY, openapi_extra=OPEN)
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
    created = ctx.pairing.start(user_agent or "")
    response.set_cookie(
        ctx.pairing_cookie,
        created.browser_secret,
        max_age=settings.pairing_ttl_sec + int(pairing.CLAIM_WINDOW.total_seconds()),
        path=ctx.pairing_cookie_path,
        httponly=True,
        samesite="strict",
        secure=settings.secure_cookies,
    )
    return schemas.Pairing(
        qr=created.qr, code=pairing.show_code(created.code), expires_at=created.expires_at
    )


@router.post("/api/pairings/claim", tags=SIGN_IN)
def claim_pairing(
    request: Request,
    response: Response,
    ctx: AppContext = Depends(context),
    _secret: object = Security(PAIRING_SECRET),
) -> schemas.PairingStatus:
    """The login page asks whether the phone approved; the answer signs this browser in.

    `pending` — ask again in 2 seconds; `connected` — the session cookie is set; `expired` —
    start a new pairing. Without the pairing cookie the answer is `expired`.
    """
    secret = request.cookies.get(ctx.pairing_cookie)
    if not secret:
        return schemas.PairingStatus(status="expired")
    result = ctx.pairing.claim(secret)
    if result in (pairing.PENDING, pairing.EXPIRED):
        return schemas.PairingStatus(status=cast(Literal["pending", "expired"], result))
    ctx.set_session(response, result)
    response.delete_cookie(
        ctx.pairing_cookie,
        path=ctx.pairing_cookie_path,
        secure=ctx.settings.secure_cookies,
        httponly=True,
        samesite="strict",
    )
    return schemas.PairingStatus(status="connected")


@router.post(
    "/api/pairings/inspect",
    tags=SIGN_IN,
    responses={**KEY_PROBLEMS, **UNAUTHORIZED, **PHONE_ONLY_ERROR, **TOO_MANY},
)
def inspect_pairing(
    key: schemas.PairingKey, who: Caller = Depends(phone), ctx: AppContext = Depends(context)
) -> schemas.PairingRequest:
    """The phone app shows which computer asks before the user approves."""
    ctx.throttle("pairing-checks", who.owner_id)
    row = ctx.pairing.waiting_for(key.qr, key.code)
    return schemas.PairingRequest(browser=row.browser, requested_at=row.created_at)


@router.post(
    "/api/pairings/approve",
    status_code=204,
    response_class=Response,
    tags=SIGN_IN,
    responses={**KEY_PROBLEMS, **UNAUTHORIZED, **PHONE_ONLY_ERROR, **TOO_MANY},
)
def approve_pairing(
    key: schemas.PairingKey, who: Caller = Depends(phone), ctx: AppContext = Depends(context)
) -> Response:
    """The user agreed on the phone: the computer behind this code gets this phone's maps."""
    ctx.throttle("pairing-checks", who.owner_id)
    ctx.pairing.approve(key.qr, key.code, who.owner_id)
    return Response(status_code=204)


@router.get("/api/computers", tags=COMPUTERS, responses={**UNAUTHORIZED, **PHONE_ONLY_ERROR})
def list_computers(
    who: Caller = Depends(phone), ctx: AppContext = Depends(context)
) -> list[schemas.Computer]:
    """Computers signed in to this phone's maps, for Settings → Connected computers."""
    return [
        schemas.Computer(
            id=row.id,
            browser=row.browser,
            connected_at=row.created_at,
            expires_at=row.expires_at,
        )
        for row in ctx.pairing.computers(who.owner_id)
    ]


@router.delete(
    "/api/computers/{computer_id}",
    status_code=204,
    response_class=Response,
    tags=COMPUTERS,
    responses={
        **UNAUTHORIZED,
        **PHONE_ONLY_ERROR,
        **not_found("No such computer for this phone", not_connected=pairing.NO_COMPUTER),
        **invalid(not_a_number=int_parsing("path", "computer_id")),
    },
)
def disconnect_computer(
    computer_id: int, who: Caller = Depends(phone), ctx: AppContext = Depends(context)
) -> Response:
    """Sign a computer out from the phone: its session ends at once."""
    ctx.pairing.disconnect(who.owner_id, computer_id)
    return Response(status_code=204)
