"""What every route needs: the app's services, the caller, rate limits and the session cookie."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import redis
from fastapi import Request, Response, Security
from fastapi.security import APIKeyCookie, HTTPBearer

from nvc.service import schemas
from nvc.service.cache import JobLists
from nvc.service.domain.access import AccessService, Caller
from nvc.service.domain.errors import NotAllowed, NotSignedIn, TooMany
from nvc.service.domain.jobs import BUSY, JobService
from nvc.service.domain.pairing import PairingService
from nvc.service.metrics import RATE_LIMITED
from nvc.service.security import Limiter, RateLimiter, SharedRateLimiter, client_key
from nvc.service.settings import Settings

SESSION_COOKIE = "nvc_session"
PAIRING_COOKIE = "nvc_pairing"
# Over HTTPS both cookies carry the __Host- prefix: a browser takes such a cookie only from this
# very host (Secure, Path=/, no Domain). cloudapp.azure.com is not a public suffix, so without
# the prefix another site under it could plant its own session cookie for this one.
HOST_PREFIX = "__Host-"
# Sessions opened before the prefix came keep their plain cookie until they expire (7 days, so
# by 2026-12-12; then this fallback can go). A plain cookie is believed only for a session that
# old, so another site cannot plant a session opened since.
PLAIN_SESSIONS_BEFORE = datetime(2026, 12, 5, tzinfo=UTC)

NOT_SIGNED_IN = (
    "You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app."
)
PHONE_ONLY = "Only the NVC Maps app on your phone can do this."
SLOW_DOWN = "Too many requests. Try again in a few minutes."

# How the caller proves who it is. They only describe the access in the OpenAPI document and
# never refuse a request themselves: ``caller`` decides, with one message for every route.
DEVICE_KEY = HTTPBearer(
    scheme_name="deviceKey",
    description=(
        "The device key of the NVC Maps app: `Authorization: Bearer <device key>`. "
        "`POST /api/devices` issues it once; the phone keeps it in the Keychain."
    ),
    auto_error=False,
)
BROWSER_SESSION = APIKeyCookie(
    name=SESSION_COOKIE,
    scheme_name="browserSession",
    description=(
        "The session of a signed-in browser: an httpOnly cookie set by the QR sign-in "
        "(`POST /api/pairings/claim`), a one-time link or the reviewer link. Over HTTPS it is "
        "named `__Host-nvc_session`."
    ),
    auto_error=False,
)
PAIRING_SECRET = APIKeyCookie(
    name=PAIRING_COOKIE,
    scheme_name="pairingCookie",
    description=(
        "The secret of a sign-in in progress: an httpOnly cookie that `POST /api/pairings` "
        "sets on the sign-in page; only that browser can take the session. Over HTTPS it is "
        "named `__Host-nvc_pairing`."
    ),
    auto_error=False,
)
# An operation anyone may call.
OPEN: dict[str, Any] = {"security": []}


def problem(description: str, **texts: str) -> dict[str, Any]:
    """An error answer as documented: ``{"detail": ...}`` with the texts the service sends."""
    examples = {name: {"value": {"detail": text}} for name, text in texts.items()}
    return {
        "model": schemas.Problem,
        "description": description,
        "content": {"application/json": {"examples": examples}},
    }


TOO_MANY: dict[int | str, dict[str, Any]] = {
    429: problem("Rate limit reached", rate_limit=SLOW_DOWN)
}
# A new build: the rate limit, or three maps of this owner in progress already.
BUILD_LIMITS: dict[int | str, dict[str, Any]] = {
    429: problem("Rate limit or the quota of maps in progress", rate_limit=SLOW_DOWN, busy=BUSY)
}
UNAUTHORIZED: dict[int | str, dict[str, Any]] = {
    401: problem("No session and no device key", not_signed_in=NOT_SIGNED_IN)
}
PHONE_ONLY_ERROR: dict[int | str, dict[str, Any]] = {
    403: problem("A browser session called an operation of the phone app", phone_only=PHONE_ONLY)
}


def not_found(description: str, **texts: str) -> dict[int | str, dict[str, Any]]:
    return {404: problem(description, **texts)}


def invalid(**errors: dict[str, Any]) -> dict[int | str, dict[str, Any]]:
    """422 as FastAPI answers a request that does not match the operation's schema, with one
    example per kind of mistake (a test sends each and compares the answer)."""
    examples = {name: {"value": {"detail": [error]}} for name, error in errors.items()}
    return {
        422: {
            "description": "The request does not match the schema",
            "content": {
                "application/json": {
                    "schema": {"$ref": "#/components/schemas/HTTPValidationError"},
                    "examples": examples,
                }
            },
        }
    }


def int_parsing(where: str, name: str) -> dict[str, Any]:
    """The error of a path or query parameter that is not a whole number."""
    return {
        "type": "int_parsing",
        "loc": [where, name],
        "msg": "Input should be a valid integer, unable to parse string as an integer",
        "input": "abc",
    }


# bucket: (requests, window in seconds)
LIMITS: dict[str, tuple[int, int]] = {
    "devices": (10, 3600),
    "redeem": (30, 600),
    # The login page asks for a new QR code every two minutes while it is open.
    "pairings": (40, 3600),
    # Per phone: scanning and typing codes; far too few tries to guess a live code.
    "pairing-checks": (20, 600),
    "uploads": (20, 3600),
    # Per phone: deleting maps one by one; a phone has a few dozen at most.
    "deletions": (60, 3600),
}


def rate_limits(client: redis.Redis | None = None) -> dict[str, Limiter]:
    """Shared by every API process through Redis when there is one, else per process."""
    if client is None:
        return {bucket: RateLimiter(limit, window) for bucket, (limit, window) in LIMITS.items()}
    return {
        bucket: SharedRateLimiter(client, bucket, limit, window)
        for bucket, (limit, window) in LIMITS.items()
    }


@dataclass(frozen=True)
class AppContext:
    """Built once by ``create_app`` and kept in ``app.state``: the composition root's output.

    Routes reach the database only through these services, each step one unit of work.
    """

    settings: Settings
    access: AccessService
    pairing: PairingService
    jobs: JobService
    limits: dict[str, Limiter]
    lists: JobLists

    def throttle(self, bucket: str, key: str) -> None:
        if not self.limits[bucket].allow(key):
            RATE_LIMITED.labels(bucket).inc()
            raise TooMany(SLOW_DOWN)

    @property
    def session_cookie(self) -> str:
        return HOST_PREFIX + SESSION_COOKIE if self.settings.secure_cookies else SESSION_COOKIE

    @property
    def pairing_cookie(self) -> str:
        return HOST_PREFIX + PAIRING_COOKIE if self.settings.secure_cookies else PAIRING_COOKIE

    @property
    def pairing_cookie_path(self) -> str:
        # A __Host- cookie must have Path=/; over plain HTTP it stays on the pairing routes.
        return "/" if self.settings.secure_cookies else "/api/pairings"

    def session_of(self, cookies: Mapping[str, str]) -> str | None:
        """The session token this browser sent, or None."""
        session = cookies.get(self.session_cookie)
        if session or not self.settings.secure_cookies:
            return session or None
        plain = cookies.get(SESSION_COOKIE)
        if plain and self.access.opened_before(plain, PLAIN_SESSIONS_BEFORE):
            return plain
        return None

    def set_session(self, response: Response, session: str) -> None:
        response.set_cookie(
            self.session_cookie,
            session,
            max_age=self.settings.session_ttl_sec,
            httponly=True,
            samesite="lax",
            secure=self.settings.secure_cookies,
        )

    def clear_session(self, response: Response) -> None:
        secure = self.settings.secure_cookies
        response.delete_cookie(self.session_cookie, httponly=True, samesite="lax", secure=secure)
        if secure:  # the plain cookie of a session opened before the prefix
            response.delete_cookie(SESSION_COOKIE, httponly=True, samesite="lax", secure=True)


def context(request: Request) -> AppContext:
    return request.app.state.context


def client_ip(request: Request) -> str:
    return client_key(request.client.host if request.client else None)


def _identify(request: Request) -> Caller:
    ctx = context(request)
    who = ctx.access.identify(request.headers.get("authorization"), ctx.session_of(request.cookies))
    if who is None:
        raise NotSignedIn(NOT_SIGNED_IN)
    return who


def caller(
    request: Request,
    _key: object = Security(DEVICE_KEY),
    _session: object = Security(BROWSER_SESSION),
) -> Caller:
    """The phone by its device key or the browser by its session cookie."""
    return _identify(request)


def phone(request: Request, _key: object = Security(DEVICE_KEY)) -> Caller:
    """The phone app only: a browser session is refused with 403."""
    who = _identify(request)
    if not who.by_device_key:
        raise NotAllowed(PHONE_ONLY)
    return who
