"""Signing a browser in and out: team links, the reviewer link, the session itself."""

from __future__ import annotations

from typing import Literal, cast

from fastapi import APIRouter, Depends, Header, Path, Request, Response, Security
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
    invalid,
    problem,
)
from nvc.service.domain import pairing
from nvc.service.domain.access import Caller
from nvc.service.domain.errors import Gone

router = APIRouter(tags=["Sign-in"])
SPENT_LINK = "This sign-in link has already been used or has expired."


@router.post(
    "/api/auth/redeem",
    status_code=204,
    response_class=Response,
    responses={
        410: problem("Link spent or expired", spent=SPENT_LINK),
        **TOO_MANY,
        **invalid(
            no_token={
                "type": "missing",
                "loc": ["body", "token"],
                "msg": "Field required",
                "input": {},
            }
        ),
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
    session = ctx.access.redeem(body.token)
    if session is None:
        raise Gone(SPENT_LINK)
    response = Response(status_code=204)
    ctx.set_session(response, session)
    return response


REVIEWER_LINK_ANSWER = {
    "description": (
        "A browser redirect. `Location: /maps` with `Set-Cookie: nvc_session=…` for a new reviewer "
        "workspace (or without a cookie when the browser is signed in already, which keeps its "
        "session); `Location: /login?link=expired` when the link was replaced or revoked."
    ),
    "headers": {
        "Location": {
            "description": "`/maps` or `/login?link=expired`",
            "schema": {"type": "string"},
        },
        "Set-Cookie": {
            "description": "The reviewer session, only for a new workspace",
            "schema": {"type": "string"},
        },
    },
}


@router.get(
    "/t/{token}",
    status_code=303,
    response_class=RedirectResponse,
    responses={303: REVIEWER_LINK_ANSWER, **TOO_MANY},
    openapi_extra=OPEN,
)
def open_test_link(
    request: Request,
    token: str = Path(description="The token of the reviewer link, from `nvc-service test-link`"),
    user_agent: str | None = Header(default=None),
    ctx: AppContext = Depends(context),
) -> RedirectResponse:
    """The reviewer link: a fresh workspace with the sample maps, removed after 7 days.

    A GET only creates an empty workspace for whoever opens it, so it is safe to follow. A
    browser that is already signed in keeps its session: a link on another site cannot sign
    it out of the phone's maps, and opening the link again keeps the reviewer's own builds.
    """
    ctx.throttle("redeem", client_ip(request))
    visit = ctx.access.visit_reviewer_link(
        token, request.cookies.get(SESSION_COOKIE), pairing.describe_browser(user_agent or "")
    )
    if visit.signed_in:
        return RedirectResponse("/maps", status_code=303)
    if visit.session is None:
        return RedirectResponse("/login?link=expired", status_code=303)
    response = RedirectResponse("/maps", status_code=303)
    ctx.set_session(response, visit.session)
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
        ctx.access.sign_out(session)
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, httponly=True, samesite="lax")
    return response
