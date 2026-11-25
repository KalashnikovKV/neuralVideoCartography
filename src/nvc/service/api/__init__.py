"""HTTP API for the phone and the browser (OpenAPI at /api/docs with ``NVC_API_DOCS=1``).

Access: the phone sends ``Authorization: Bearer <device key>``; the browser carries a
session cookie. A computer gets it by pairing with the phone app (QR code or typed code,
approved on the phone; see ``nvc.service.domain.pairing``), the service team by a one-time
link, anyone by the test link. A job of another owner answers 404, the same as a job that
does not exist.

Layers: the routes in ``routes/`` read the request and shape the answer, the rules live in
``nvc.service.domain``, the queries in ``nvc.service.repositories`` on the ORM entities of
``nvc.service.models``. ``create_app`` is the composition root that wires them together.
Responses are typed by ``nvc.service.schemas``; nvc-walk generates its client types from the
OpenAPI document.
"""

from __future__ import annotations

from fastapi import FastAPI, Response

from nvc.service.api.context import SESSION_COOKIE, AppContext, rate_limits
from nvc.service.api.errors import domain_error
from nvc.service.api.openapi import (
    API_VERSION,
    DESCRIPTION,
    SERVERS,
    SUMMARY,
    TAGS,
    TITLE,
    drop_impossible_validation_errors,
    operation_id,
)
from nvc.service.api.routes import auth, devices, health, jobs, pairings, samples
from nvc.service.api.routes.web import web_router
from nvc.service.cache import DeviceKeys, JobLists, NoCache, RedisCache, redis_client
from nvc.service.db import connect
from nvc.service.domain.access import AccessService
from nvc.service.domain.errors import DomainError
from nvc.service.domain.jobs import JobService, too_large
from nvc.service.domain.pairing import PairingService
from nvc.service.logs import METRICS_PATH, RequestContext
from nvc.service.metrics import latest
from nvc.service.queue import job_queue
from nvc.service.repositories import units_of_work
from nvc.service.security import GuardMiddleware, SecurityHeadersMiddleware, origin_of
from nvc.service.settings import Settings, load_settings
from nvc.service.storage import LocalStore

__all__ = ["SESSION_COOKIE", "create_app"]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    units = units_of_work(connect(settings.database_url))
    store = LocalStore(settings.storage_dir / "objects")
    client = redis_client(settings.redis_url) if settings.redis_url else None
    cache = RedisCache(client) if client else NoCache()
    lists = JobLists(cache)
    app = FastAPI(
        title=TITLE,
        summary=SUMMARY,
        description=DESCRIPTION,
        version=API_VERSION,
        openapi_tags=TAGS,
        servers=SERVERS,
        generate_unique_id_function=operation_id,
        docs_url="/api/docs" if settings.api_docs else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.api_docs else None,
    )
    app.state.context = AppContext(
        settings=settings,
        access=AccessService(units, DeviceKeys(cache), settings.session_ttl_sec),
        pairing=PairingService(units, settings.pairing_ttl_sec, settings.session_ttl_sec),
        jobs=JobService(
            units, store, settings.max_upload_bytes, job_queue(settings.rabbitmq_url), lists
        ),
        limits=rate_limits(client),
        lists=lists,
    )
    app.add_exception_handler(DomainError, domain_error)
    app.add_middleware(
        SecurityHeadersMiddleware,
        hsts=settings.secure_cookies,
        skip_csp_prefix="/api/docs" if settings.api_docs else None,
    )
    app.add_middleware(
        GuardMiddleware,
        allowed_origin=origin_of(settings.public_url),
        upload_path="/api/jobs",
        # The multipart envelope around the zip is a few hundred bytes; 1 MB is plenty.
        max_upload_bytes=settings.max_upload_bytes + 1024 * 1024,
        upload_too_large=too_large(settings.max_upload_bytes),
        session_cookie=SESSION_COOKIE,
    )
    # Outermost: every answer, a refusal of the guard included, carries the request id, and
    # an exception no route handled becomes a JSON 500 here.
    app.add_middleware(RequestContext)

    for module in (devices, pairings, auth, jobs, samples, health):
        app.include_router(module.router)
    drop_impossible_validation_errors(app)

    @app.get(METRICS_PATH, include_in_schema=False)
    def metrics() -> Response:
        """For Prometheus, inside the compose network: nginx does not forward this path."""
        body, content_type = latest()
        return Response(body, media_type=content_type)

    # Last: it answers every path the routes above do not.
    if settings.web_dir is not None:
        app.include_router(web_router(settings.web_dir))
    return app
