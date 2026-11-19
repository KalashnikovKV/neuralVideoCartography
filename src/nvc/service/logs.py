"""Structured logs and the one place an unexpected error becomes an answer.

Every log line is one JSON object: time, level, logger, message, the request or job it belongs
to and the fields the call passed in ``extra``. ``RequestContext`` gives each HTTP request an
id (taken from nginx's ``X-Request-ID`` when it looks like one), returns it in the answer,
writes one line per request and turns an exception no route handled into a JSON 500, so the
user gets the same ``{"detail": ...}`` shape as for every other error and support can find
the request by its id.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import time
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nvc.service.metrics import HTTP_DURATION, HTTP_IN_PROGRESS, HTTP_REQUESTS

request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
job_id: ContextVar[str | None] = ContextVar("job_id", default=None)

SERVER_ERROR = "Something went wrong on our side. Try again in a moment."
METRICS_PATH = "/metrics"
# Scraped and probed every few seconds: neither logged nor counted as traffic.
QUIET_PATHS = frozenset({METRICS_PATH, "/api/health"})
REQUEST_ID_HEADER = "x-request-id"
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,128}$")
_LINK_TOKEN = re.compile(r"^(/(?:auth|t)/)[^/?\s]+")

# Attributes every LogRecord has; anything else on a record came from ``extra``.
_STANDARD = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime"}

log = logging.getLogger("nvc.api")


def redact_link_token(path: str) -> str:
    """The route of a login or test link without its token, which is a credential."""
    return _LINK_TOKEN.sub(r"\1***", path)


class JsonFormatter(logging.Formatter):
    """One JSON object per line, ready for a log collector."""

    def format(self, record: logging.LogRecord) -> str:
        moment = datetime.fromtimestamp(record.created, UTC)
        entry: dict[str, object] = {
            "time": moment.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        for name, variable in (("request_id", request_id), ("job_id", job_id)):
            value = variable.get()
            if value is not None:
                entry[name] = value
        entry.update((key, value) for key, value in vars(record).items() if key not in _STANDARD)
        if record.exc_info:
            entry["error"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def configure_logging(level: int = logging.INFO) -> None:
    """JSON lines on stdout for the service, the worker and the CLI."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    # The broker client reports every connection it opens and closes at INFO: only its
    # warnings and errors are worth a line.
    logging.getLogger("pika").setLevel(logging.WARNING)


@contextmanager
def job_context(job: str) -> Generator[None]:
    """Every line logged while a job is built carries its id."""
    token = job_id.set(job)
    try:
        yield
    finally:
        job_id.reset(token)


class RequestContext:
    """Request id, one log line per request and the JSON 500 for unhandled errors."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = dict(scope["headers"]).get(REQUEST_ID_HEADER.encode(), b"").decode("latin-1")
        rid = incoming if _VALID_REQUEST_ID.match(incoming) else uuid.uuid4().hex
        token = request_id.set(rid)
        started = time.monotonic()
        status = 500
        response_started = False
        quiet = scope["path"] in QUIET_PATHS
        if not quiet:
            HTTP_IN_PROGRESS.inc()

        async def send_with_id(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                headers = [*message.get("headers", []), (REQUEST_ID_HEADER.encode(), rid.encode())]
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception:
            log.exception("unhandled error")
            if response_started:
                raise
            await _server_error(send_with_id)
        finally:
            if not quiet:
                seconds = time.monotonic() - started
                _observe(scope, status, seconds)
                log.info(
                    "request",
                    extra={
                        "method": scope["method"],
                        "path": redact_link_token(scope["path"]),
                        "status": status,
                        "duration_ms": round(seconds * 1000, 1),
                    },
                )
            request_id.reset(token)


def _observe(scope: Scope, status: int, seconds: float) -> None:
    """Count the request under its route template (``/api/jobs/{job_id}``), never its raw path,
    so a job id or a link token never becomes a label."""
    route = scope.get("route")
    template = getattr(route, "path", None) or "unmatched"
    method = scope["method"]
    HTTP_REQUESTS.labels(method, template, str(status)).inc()
    HTTP_DURATION.labels(method, template).observe(seconds)
    HTTP_IN_PROGRESS.dec()


async def _server_error(send: Send) -> None:
    body = json.dumps({"detail": SERVER_ERROR}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 500,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
