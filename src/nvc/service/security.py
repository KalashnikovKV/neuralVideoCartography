"""HTTP hardening: body size limits, anonymous upload refusal, Origin check, security
headers, rate limits."""

from __future__ import annotations

import ipaddress
import json
import threading
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Protocol
from urllib.parse import urlsplit

import redis
from starlette.requests import cookie_parser
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nvc.service.cache import warn_down

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# Every write but the capture upload is a small JSON object; 64 KB is far above any of them.
MAX_JSON_BODY_BYTES = 64 * 1024
BODY_TOO_LARGE = "The request is too large."
# Each upload being received takes up to 400 MB of the server's disk until the route has it, so
# only a few are received at once: a phone may hold 3 jobs at a time (MAX_ACTIVE_JOBS), and two
# phones sending together still fit.
MAX_CONCURRENT_UPLOADS = 8
UPLOADS_BUSY = "The service is busy receiving other captures. Try again in a minute."

# The checks of the upload route that need no body: (status, message) to refuse, else None.
# It gets the Authorization header and the cookies.
UploadAdmission = Callable[
    [str | None, dict[str, str]], Awaitable[tuple[int, str | dict[str, object]] | None]
]

# The SPA: Rapier instantiates its embedded wasm, GLTFLoader may create blob: URLs.
SPA_CSP = (
    "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; "
    "img-src 'self' blob: data:; connect-src 'self' blob: data:; object-src 'none'; "
    "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)
API_CSP = "default-src 'none'; frame-ancestors 'none'"


def origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


async def _reject(send: Send, status: int, detail: str | dict[str, object]) -> None:
    body = json.dumps({"detail": detail}, ensure_ascii=False).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class _BodyTooLarge(Exception):
    pass


class GuardMiddleware:
    """Rejects cross-site writes, anonymous uploads and oversized bodies before any parsing.

    Starlette spools a multipart upload to disk and FastAPI parses a JSON body before the route
    and its rate limits run, so the limits have to sit here: a declared Content-Length is
    checked up front, a streamed body is counted as it arrives. Only the upload route may send
    a capture; every other write is a few hundred bytes of JSON. An upload is admitted before a
    byte of it is read: it needs a valid device key or session, the uploads rate limit and a free
    place among the uploads being received. Requests without an Origin header (the phone app)
    pass the Origin check; browsers always send it on POST.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        allowed_origin: str,
        upload_path: str,
        max_upload_bytes: int,
        upload_too_large: str,
        session_cookies: tuple[str, ...],
        admit_upload: UploadAdmission | None = None,
        max_concurrent_uploads: int = MAX_CONCURRENT_UPLOADS,
        max_body_bytes: int = MAX_JSON_BODY_BYTES,
    ) -> None:
        self.app = app
        self.allowed_origin = allowed_origin
        self.upload_path = upload_path
        self.max_upload_bytes = max_upload_bytes
        self.upload_too_large = upload_too_large
        self.session_cookies = session_cookies
        self.admit_upload = admit_upload
        self.max_concurrent_uploads = max_concurrent_uploads
        self.uploads_in_progress = 0
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in UNSAFE_METHODS:
            await self.app(scope, receive, send)
            return
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope["headers"]
        }
        origin = headers.get("origin")
        if origin is not None and origin != self.allowed_origin:
            await _reject(send, 403, "A request from another site was rejected.")
            return
        upload = scope["method"] == "POST" and scope["path"] == self.upload_path
        cookies = cookie_parser(headers.get("cookie", "")) if upload else {}
        if upload and not self._has_credentials(headers, cookies):
            await _reject(send, 401, "Sign in to add a capture.")
            return
        limit, too_large = (
            (self.max_upload_bytes, self.upload_too_large)
            if upload
            else (self.max_body_bytes, BODY_TOO_LARGE)
        )
        declared = headers.get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > limit:
            await _reject(send, 413, too_large)
            return
        if not upload:
            await self._forward(scope, receive, send, limit, too_large)
            return
        # The refusals that cost nothing come before the admission, which counts against the
        # uploads rate limit: a 413 or a 503 must not use up a phone's hourly uploads.
        if self.uploads_in_progress >= self.max_concurrent_uploads:
            await _reject(send, 503, UPLOADS_BUSY)
            return
        # The place is taken before the admission is awaited, so two uploads that arrive together
        # cannot both see the last free place; a refused upload gives it back.
        self.uploads_in_progress += 1
        try:
            if self.admit_upload is not None:
                refusal = await self.admit_upload(headers.get("authorization"), cookies)
                if refusal is not None:
                    await _reject(send, *refusal)
                    return
            await self._forward(scope, receive, send, limit, too_large)
        finally:
            self.uploads_in_progress -= 1

    async def _forward(
        self, scope: Scope, receive: Receive, send: Send, limit: int, too_large: str
    ) -> None:
        """Hand the request to the app, counting the body as it arrives."""
        received = 0
        started = False
        rejected = False

        async def counted() -> Message:
            nonlocal received, rejected
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    # FastAPI turns an error while it reads the body into its own 400, so the
                    # 413 is sent from here and whatever the app answers after it is dropped.
                    if not started and not rejected:
                        rejected = True
                        await _reject(send, 413, too_large)
                    raise _BodyTooLarge
            return message

        async def tracked_send(message: Message) -> None:
            nonlocal started
            if rejected:
                return
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counted, tracked_send)
        except _BodyTooLarge:
            pass

    def _has_credentials(self, headers: dict[str, str], cookies: dict[str, str]) -> bool:
        """A device key or a session cookie is present; ``admit_upload`` checks that it is valid."""
        if headers.get("authorization", "").startswith("Bearer "):
            return True
        return any(cookies.get(name) for name in self.session_cookies)


class SecurityHeadersMiddleware:
    """Headers for every response; a route may set its own Content-Security-Policy."""

    def __init__(self, app: ASGIApp, *, hsts: bool, skip_csp_prefix: str | None = None) -> None:
        self.app = app
        self.hsts = hsts
        self.skip_csp_prefix = skip_csp_prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        skip_csp = bool(self.skip_csp_prefix) and scope["path"].startswith(self.skip_csp_prefix)

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {key.lower() for key, _ in headers}
                extra = [
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"x-frame-options", b"DENY"),
                    (b"cross-origin-opener-policy", b"same-origin"),
                    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
                ]
                if not skip_csp:
                    extra.append((b"content-security-policy", API_CSP.encode()))
                if self.hsts:
                    extra.append((b"strict-transport-security", b"max-age=31536000"))
                headers += [(key, value) for key, value in extra if key not in present]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, with_headers)


class RateLimiter:
    """Sliding-window counter per key, in process memory (one API process per deployment).

    Keys whose window has passed are swept once per window, so a stream of new addresses
    does not grow the table without end.
    """

    def __init__(self, limit: int, window_sec: float) -> None:
        self.limit = limit
        self.window_sec = window_sec
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._swept_at = time.monotonic()

    def allow(self, key: str) -> bool:
        moment = time.monotonic()
        with self._lock:
            if moment - self._swept_at >= self.window_sec:
                self._sweep(moment)
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= moment - self.window_sec:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(moment)
            return True

    def _sweep(self, moment: float) -> None:
        cutoff = moment - self.window_sec
        for key in [key for key, hits in self._hits.items() if not hits or hits[-1] <= cutoff]:
            del self._hits[key]
        self._swept_at = moment

    def __len__(self) -> int:
        return len(self._hits)


class Limiter(Protocol):
    def allow(self, key: str) -> bool: ...


# The same sliding window as RateLimiter, as one atomic step in Redis: drop the hits that left
# the window, refuse when the window is full, otherwise record this hit.
_SLIDING_WINDOW = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1] - ARGV[2])
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[3]) then
  return 0
end
redis.call('ZADD', KEYS[1], ARGV[1], ARGV[4])
redis.call('PEXPIRE', KEYS[1], math.ceil(ARGV[2] * 1000))
return 1
"""


class SharedRateLimiter:
    """The sliding window kept in Redis, so every API process counts the same hits.

    When Redis is unreachable the limit is counted in this process instead: a limit is never
    lifted because the cache is down.
    """

    def __init__(self, client: redis.Redis, bucket: str, limit: int, window_sec: float) -> None:
        self.bucket = bucket
        self.limit = limit
        self.window_sec = window_sec
        self.fallback = RateLimiter(limit, window_sec)
        self._script = client.register_script(_SLIDING_WINDOW)

    def allow(self, key: str) -> bool:
        try:
            allowed = self._script(
                keys=[f"nvc:limit:{self.bucket}:{key}"],
                args=[time.time(), self.window_sec, self.limit, uuid.uuid4().hex],
            )
        except redis.RedisError as exc:
            warn_down(exc)
            return self.fallback.allow(key)
        return bool(allowed)


def client_key(host: str | None) -> str:
    """Rate-limit key of an address: an IPv6 client owns a whole /64, so the /64 is the key."""
    if not host:
        return "unknown"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if address.version == 6:
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return host
