"""Signing a browser in and out: team links, the reviewer link, the session itself."""

from __future__ import annotations

from typing import Literal, cast

from fastapi import APIRouter, Depends, Header, Request, Response, Security
from fastapi.responses import RedirectResponse

from nvc.service import schemas
from nvc.service.api.context import (
    BROWSER_SESSION,
    OPEN,
    SESSION_COOKIE,
    TOO_MANY,
    UNAUTHORIZED,
    AppContext,
    caller,
    client_ip,
    context,
    problem,
)
from nvc.service.db import LINK_ONCE
from nvc.service.domain import access, pairing
from nvc.service.domain.access import Caller
from nvc.service.domain.errors import Gone
from nvc.service.repositories import ping

router = APIRouter(tags=["Sign-in"])
SPENT_LINK = "This sign-in link has already been used or has expired."


@router.post(
    "/api/auth/redeem",
    status_code=204,
    response_class=Response,
    responses={
        410: problem("Link spent or expired", spent=SPENT_LINK),
        **TOO_MANY,
    },
    openapi_extra=OPEN,
)
def redeem_login_link(
    body: schemas.RedeemLink, request: Request, ctx: AppContext = Depends(context)
) -> Response:
    """Trade a one-time link for a browser session cookie.

    The service team gets such links from `nvc-service login-link`; each works once, for
    10 minutes. The answer sets the `nvc_session` cookie.
    """
    ctx.throttle("redeem", client_ip(request))
    with ctx.units.begin() as db:
        session = access.open_link(db, body.token, LINK_ONCE, ctx.settings.session_ttl_sec)
    if session is None:
        raise Gone(SPENT_LINK)
    response = Response(status_code=204)
    ctx.set_session(response, session)
    return response


@router.get("/api/health", include_in_schema=False)
def health(ctx: AppContext = Depends(context)) -> dict[str, str]:
    """Liveness for the container healthcheck: the API answers and the database is reachable."""
    with ctx.units() as db:
        ping(db)
    return {"status": "ok"}


@router.get("/t/{token}", include_in_schema=False)
def open_test_link(
    token: str,
    request: Request,
    user_agent: str | None = Header(default=None),
    ctx: AppContext = Depends(context),
) -> RedirectResponse:
    """The reviewer link: a fresh workspace with the sample maps, removed after 7 days.

    A GET only creates an empty workspace for whoever opens it, so it is safe to follow. A
    browser that is already signed in keeps its session: a link on another site cannot sign
    it out of the phone's maps, and opening the link again keeps the reviewer's own builds.
    """
    ctx.throttle("redeem", client_ip(request))
    current = request.cookies.get(SESSION_COOKIE)
    with ctx.units.begin() as db:
        if current and access.session_owner(db, current):
            return RedirectResponse("/maps", status_code=303)
        session = access.open_reviewer_workspace(
            db, token, ctx.settings.session_ttl_sec, pairing.describe_browser(user_agent or "")
        )
    if session is None:
        return RedirectResponse("/login?link=expired", status_code=303)
    response = RedirectResponse("/maps", status_code=303)
    ctx.set_session(response, session)
    return response


@router.get("/api/session", responses=UNAUTHORIZED)
def session_info(who: Caller = Depends(caller)) -> schemas.Session:
    """Who is signed in: the phone's maps, the team's reference workspace or a reviewer's."""
    kind = cast(Literal["device", "reference", "guest"], who.kind)
    return schemas.Session(kind=kind, can_upload=who.can_upload)


@router.delete("/api/session", status_code=204, response_class=Response)
def sign_out(
    request: Request,
    ctx: AppContext = Depends(context),
    _session: object = Security(BROWSER_SESSION),
) -> Response:
    """End this browser's session; signing out twice is not an error."""
    session = request.cookies.get(SESSION_COOKIE)
    if session:
        with ctx.units.begin() as db:
            access.end_session(db, session)
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, httponly=True, samesite="lax")
    return response
