"""What every route needs: the app's services, the caller, rate limits and the session cookie."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import redis
from fastapi import Header, Request, Response

from nvc.service import schemas
from nvc.service.cache import DeviceKeys, JobLists
from nvc.service.domain import access
from nvc.service.domain.access import Caller
from nvc.service.domain.errors import NotAllowed, NotSignedIn, TooMany
from nvc.service.domain.jobs import JobService
from nvc.service.metrics import RATE_LIMITED
from nvc.service.repositories import UnitsOfWork
from nvc.service.security import Limiter, RateLimiter, SharedRateLimiter, client_key
from nvc.service.settings import Settings
from nvc.service.storage import LocalStore

SESSION_COOKIE = "nvc_session"
PAIRING_COOKIE = "nvc_pairing"

TOO_MANY: dict[int | str, dict[str, Any]] = {
    429: {"model": schemas.Problem, "description": "Rate limit or active job quota"}
}
UNAUTHORIZED: dict[int | str, dict[str, Any]] = {
    401: {"model": schemas.Problem, "description": "No session and no device key"}
}
NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"model": schemas.Problem, "description": "No such job for this caller"}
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
    """Built once by ``create_app`` and kept in ``app.state``: the composition root's output."""

    settings: Settings
    units: UnitsOfWork
    store: LocalStore
    jobs: JobService
    limits: dict[str, Limiter]
    device_keys: DeviceKeys
    lists: JobLists

    def throttle(self, bucket: str, key: str) -> None:
        if not self.limits[bucket].allow(key):
            RATE_LIMITED.labels(bucket).inc()
            raise TooMany("Too many requests. Try again in a few minutes.")

    def set_session(self, response: Response, session: str) -> None:
        response.set_cookie(
            SESSION_COOKIE,
            session,
            max_age=self.settings.session_ttl_sec,
            httponly=True,
            samesite="lax",
            secure=self.settings.secure_cookies,
        )


def context(request: Request) -> AppContext:
    return request.app.state.context


def client_ip(request: Request) -> str:
    return client_key(request.client.host if request.client else None)


def caller(
    request: Request,
    authorization: str | None = Header(default=None),
) -> Caller:
    """The phone by its device key or the browser by its session cookie."""
    ctx = context(request)
    with ctx.units.begin() as db:
        who = access.identify(
            db, authorization, request.cookies.get(SESSION_COOKIE), ctx.device_keys
        )
    if who is None:
        raise NotSignedIn(
            "You are not signed in. Open the sign-in page and scan its QR code "
            "with the NVC Maps app."
        )
    return who


def device_only(who: Caller) -> None:
    if not who.by_device_key:
        raise NotAllowed("Only the NVC Maps app on your phone can do this.")
