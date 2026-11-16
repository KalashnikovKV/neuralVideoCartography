"""HTTP hardening: body size limit, Origin check, security headers, rate limits, log redaction."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import deque
from urllib.parse import urlsplit

from starlette.types import ASGIApp, Message, Receive, Scope, Send

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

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


async def _reject(send: Send, status: int, detail: str) -> None:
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
    """Rejects cross-site writes and oversized bodies before any parsing.

    Starlette spools a multipart upload to disk before the route runs, so the size limit
    has to sit here: a declared Content-Length is checked up front, a streamed body is
    counted as it arrives. Requests without an Origin header (the phone app) pass the
    Origin check; browsers always send it on POST.
    """

    def __init__(self, app: ASGIApp, *, allowed_origin: str, max_body_bytes: int) -> None:
        self.app = app
        self.allowed_origin = allowed_origin
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in UNSAFE_METHODS:
            await self.app(scope, receive, send)
            return
        headers = {
            key.decode("latin-1"): value.decode("latin-1") for key, value in scope["headers"]
        }
        origin = headers.get("origin")
        if origin is not None and origin != self.allowed_origin:
            await _reject(send, 403, "A request from another site was rejected.")
            return
        declared = headers.get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > self.max_body_bytes:
            await _reject(send, 413, "The capture file is larger than 400 MB.")
            return

        received = 0

        async def counted() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body_bytes:
                    raise _BodyTooLarge
            return message

        started = False

        async def tracked_send(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counted, tracked_send)
        except _BodyTooLarge:
            if not started:
                await _reject(send, 413, "The capture file is larger than 400 MB.")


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
    """Sliding-window counter per key, in process memory (one API process per deployment)."""

    def __init__(self, limit: int, window_sec: float) -> None:
        self.limit = limit
        self.window_sec = window_sec
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        moment = time.monotonic()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= moment - self.window_sec:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(moment)
            return True


_LINK_TOKEN = re.compile(r"^(/(?:auth|t)/)[^/?\s]+")


class RedactLinkTokens(logging.Filter):
    """Access log lines keep the route but not the login or test link token."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                _LINK_TOKEN.sub(r"\1***", arg) if isinstance(arg, str) else arg
                for arg in record.args
            )
        return True
