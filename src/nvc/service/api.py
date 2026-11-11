"""HTTP API for the phone and the browser (OpenAPI at /api/docs).

Access: the phone sends ``Authorization: Bearer <device key>``; the browser carries a
session cookie from a one-time or test link. A job of another owner answers 404, the
same as a job that does not exist.

Responses are typed by ``nvc.service.schemas``; nvc-walk generates its client types from
``/api/openapi.json``. Route signatures keep ``Optional``: FastAPI evaluates them at runtime
on Python 3.9.
"""

from __future__ import annotations

import hashlib
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Optional, cast

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from nvc.service import access, schemas
from nvc.service.bundle import BundleError, missing_parts, zip_names
from nvc.service.db import (
    LINK_ONCE,
    LINK_TEST,
    OWNER_REFERENCE,
    aware,
    connect,
    jobs,
    new_job_id,
    now,
)
from nvc.service.security import (
    SPA_CSP,
    GuardMiddleware,
    RateLimiter,
    SecurityHeadersMiddleware,
    origin_of,
)
from nvc.service.settings import Settings, load_settings
from nvc.service.storage import LocalStore
from nvc.service.worker import INTERNAL_REASON

SESSION_COOKIE = "nvc_session"
MAX_ACTIVE_JOBS = 3
TOO_MANY: dict[int | str, dict[str, Any]] = {
    429: {"model": schemas.Problem, "description": "Rate limit or active job quota"}
}
PACKAGE_FILES = {
    "map.glb": "model/gltf-binary",
    "collision.glb": "model/gltf-binary",
    "manifest.json": "application/json",
    "bounds.json": "application/json",
    "report.json": "application/json",
    "frame.jpg": "image/jpeg",
    "frame.json": "application/json",
    "package.zip": "application/zip",
}


@dataclass(frozen=True)
class Caller:
    owner_id: str
    kind: str


UNAUTHORIZED: dict[int | str, dict[str, Any]] = {
    401: {"model": schemas.Problem, "description": "No session and no device key"}
}
NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"model": schemas.Problem, "description": "No such job for this caller"}
}


def job_out(row: Any) -> schemas.Job:
    return schemas.Job(
        id=row.id,
        label=row.label,
        status=row.status,
        method=row.method,
        reason=row.reason,
        metrics=row.metrics,
        created_at=aware(row.created_at),
        finished_at=aware(row.finished_at) if row.finished_at else None,
    )


def same_capture(owner_id: str, sha: str) -> Any:
    return select(jobs).where(jobs.c.owner_id == owner_id, jobs.c.capture_sha256 == sha)


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    settings = settings or load_settings()
    engine: Engine = connect(settings.database_url)
    store = LocalStore(settings.storage_dir / "objects")
    app = FastAPI(
        title="NVC Maps",
        docs_url="/api/docs" if settings.api_docs else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.api_docs else None,
    )
    app.add_middleware(
        SecurityHeadersMiddleware,
        hsts=settings.secure_cookies,
        skip_csp_prefix="/api/docs" if settings.api_docs else None,
    )
    app.add_middleware(
        GuardMiddleware,
        allowed_origin=origin_of(settings.public_url),
        max_body_bytes=settings.max_upload_bytes + 1024 * 1024,
    )

    limits = {
        "devices": RateLimiter(limit=10, window_sec=3600),
        "redeem": RateLimiter(limit=30, window_sec=600),
        "links": RateLimiter(limit=30, window_sec=3600),
        "uploads": RateLimiter(limit=20, window_sec=3600),
    }

    def throttle(bucket: str, key: str) -> None:
        if not limits[bucket].allow(key):
            raise HTTPException(429, "Слишком много запросов. Попробуйте позже.")

    def client_ip(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    def caller(
        request: Request,
        authorization: Optional[str] = Header(default=None),
    ) -> Caller:
        with engine.begin() as conn:
            if authorization and authorization.startswith("Bearer "):
                owner = access.owner_for_device_key(conn, authorization[len("Bearer ") :])
                if owner:
                    return Caller(owner, "device")
            session = request.cookies.get(SESSION_COOKIE)
            if session:
                found = access.session_owner(conn, session)
                if found:
                    return Caller(*found)
        raise HTTPException(401, "Нужна ссылка с телефона или тестовая ссылка.")

    def own_job(job_id: str, who: Caller) -> Any:
        with engine.begin() as conn:
            row = conn.execute(
                select(jobs).where(jobs.c.id == job_id, jobs.c.owner_id == who.owner_id)
            ).first()
        if row is None:
            raise HTTPException(404, "Задание не найдено.")
        return row

    def set_session(response: Response, session: str) -> None:
        response.set_cookie(
            SESSION_COOKIE,
            session,
            max_age=settings.session_ttl_sec,
            httponly=True,
            samesite="lax",
            secure=settings.secure_cookies,
        )

    @app.post("/api/devices", status_code=201, responses=TOO_MANY)
    def register_device(request: Request) -> schemas.DeviceKey:
        """Phone registration: the device key is returned once and kept on the phone."""
        throttle("devices", client_ip(request))
        with engine.begin() as conn:
            _, key = access.create_device(conn)
        return schemas.DeviceKey(device_key=key)

    @app.post("/api/links", status_code=201, responses={**UNAUTHORIZED, **TOO_MANY})
    def login_link(who: Caller = Depends(caller)) -> schemas.LoginLink:
        """One-time browser link for «Открыть в браузере»: works once, for 10 minutes.

        The link opens a confirmation page; only its POST to /api/auth/redeem signs in, so a
        link sent by someone else cannot log the browser into their account by itself.
        """
        if who.kind != "device":
            raise HTTPException(403, "Ссылку выдаёт только телефон.")
        throttle("links", who.owner_id)
        with engine.begin() as conn:
            token = access.create_login_link(conn, who.owner_id, settings.login_link_ttl_sec)
        return schemas.LoginLink(url=f"{settings.public_url}/auth/{token}")

    @app.post(
        "/api/auth/redeem",
        status_code=204,
        response_class=Response,
        responses={
            410: {"model": schemas.Problem, "description": "Link spent or expired"},
            **TOO_MANY,
        },
    )
    def redeem_login_link(body: schemas.RedeemLink, request: Request) -> Response:
        """Trade a one-time link for a browser session cookie."""
        throttle("redeem", client_ip(request))
        with engine.begin() as conn:
            session = access.open_link(conn, body.token, LINK_ONCE, settings.session_ttl_sec)
        if session is None:
            raise HTTPException(410, "Ссылка уже открыта или истекла.")
        response = Response(status_code=204)
        set_session(response, session)
        return response

    @app.get("/api/health", include_in_schema=False)
    def health() -> dict[str, str]:
        """Liveness for the container healthcheck: the API answers and the database is reachable."""
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok"}

    @app.get("/t/{token}", include_in_schema=False)
    def open_test_link(token: str, request: Request) -> RedirectResponse:
        """The reusable test link: read-only reference jobs, so a plain GET is safe."""
        throttle("redeem", client_ip(request))
        with engine.begin() as conn:
            session = access.open_link(conn, token, LINK_TEST, settings.session_ttl_sec)
        if session is None:
            return RedirectResponse("/login?expired=1", status_code=303)
        response = RedirectResponse("/jobs", status_code=303)
        set_session(response, session)
        return response

    @app.get("/api/session", responses=UNAUTHORIZED)
    def session_info(who: Caller = Depends(caller)) -> schemas.Session:
        kind = cast(Literal["device", "reference"], who.kind)
        return schemas.Session(kind=kind, can_upload=who.kind != OWNER_REFERENCE)

    @app.post(
        "/api/jobs",
        status_code=201,
        responses={
            200: {"model": schemas.Job, "description": "The same bundle was sent before"},
            400: {"model": schemas.BundleRejected, "description": "Bundle lacks parts"},
            403: {"model": schemas.Problem, "description": "Test link sessions cannot upload"},
            413: {"model": schemas.Problem, "description": "Bundle is too large"},
            **UNAUTHORIZED,
            **TOO_MANY,
        },
    )
    def create_job(
        response: Response, bundle: UploadFile = File(...), who: Caller = Depends(caller)
    ) -> schemas.Job:
        """Queue a capture bundle (zip).

        The same bundle again returns the existing job; after a service error it queues that job
        again. A capture that failed on its own merits keeps its reason: it needs a new capture.
        """
        if who.kind == OWNER_REFERENCE:
            raise HTTPException(403, "По тестовой ссылке можно только смотреть эталоны.")
        throttle("uploads", who.owner_id)
        with engine.begin() as conn:
            active = conn.execute(
                select(func.count())
                .select_from(jobs)
                .where(jobs.c.owner_id == who.owner_id, jobs.c.status.in_(("queued", "running")))
            ).scalar_one()
        if active >= MAX_ACTIVE_JOBS:
            raise HTTPException(429, "Дождитесь окончания текущих сборок: их уже три.")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bundle.zip"
            digest = hashlib.sha256()
            size = 0
            with path.open("wb") as out:
                while chunk := bundle.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > settings.max_upload_bytes:
                        raise HTTPException(413, "Файл съёмки больше 400 МБ.")
                    digest.update(chunk)
                    out.write(chunk)
            try:
                missing = missing_parts(zip_names(path))
            except BundleError as exc:
                raise HTTPException(400, {"missing": [], "message": str(exc)}) from exc
            if missing:
                raise HTTPException(
                    400, {"missing": missing, "message": f"Не хватает: {', '.join(missing)}."}
                )
            sha = digest.hexdigest()
            with engine.begin() as conn:
                existing = conn.execute(same_capture(who.owner_id, sha)).first()
            if existing and existing.reason == INTERNAL_REASON:
                # The service failed, not the capture: «Отправь съёмку ещё раз» builds it again.
                store.put(f"captures/{existing.id}.zip", path)
                with engine.begin() as conn:
                    conn.execute(
                        update(jobs)
                        .where(jobs.c.id == existing.id)
                        .values(
                            status="queued",
                            attempts=0,
                            method=None,
                            reason=None,
                            detail=None,
                            metrics=None,
                            started_at=None,
                            finished_at=None,
                            last_opened_at=now(),
                        )
                    )
                    row = conn.execute(select(jobs).where(jobs.c.id == existing.id)).one()
                return job_out(row)
            if existing:
                response.status_code = 200
                return job_out(existing)
            job_id = new_job_id()
            store.put(f"captures/{job_id}.zip", path)
        moment = now()
        try:
            with engine.begin() as conn:
                conn.execute(
                    insert(jobs).values(
                        id=job_id,
                        owner_id=who.owner_id,
                        capture_sha256=sha,
                        status="queued",
                        created_at=moment,
                        last_opened_at=moment,
                    )
                )
                row = conn.execute(select(jobs).where(jobs.c.id == job_id)).one()
        except IntegrityError:
            store.delete_prefix(f"captures/{job_id}.zip")
            with engine.begin() as conn:
                row = conn.execute(same_capture(who.owner_id, sha)).one()
            response.status_code = 200
        return job_out(row)

    @app.get("/api/jobs", responses=UNAUTHORIZED)
    def list_jobs(
        status: Optional[schemas.JobStatus] = None,
        who: Caller = Depends(caller),
    ) -> list[schemas.Job]:
        """Jobs of the caller, newest first."""
        query = select(jobs).where(jobs.c.owner_id == who.owner_id)
        if status:
            query = query.where(jobs.c.status == status)
        with engine.begin() as conn:
            rows = conn.execute(query.order_by(jobs.c.created_at.desc())).all()
        return [job_out(row) for row in rows]

    @app.get("/api/jobs/{job_id}", responses={**UNAUTHORIZED, **NOT_FOUND})
    def get_job(job_id: str, who: Caller = Depends(caller)) -> schemas.Job:
        row = own_job(job_id, who)
        with engine.begin() as conn:
            conn.execute(update(jobs).where(jobs.c.id == job_id).values(last_opened_at=now()))
        return job_out(row)

    @app.get(
        "/api/jobs/{job_id}/files/{name}",
        response_class=Response,
        responses={
            200: {"description": "Package file", "content": {"application/octet-stream": {}}},
            409: {"model": schemas.Problem, "description": "The job is not a success"},
            **UNAUTHORIZED,
            **NOT_FOUND,
        },
    )
    def job_file(job_id: str, name: str, who: Caller = Depends(caller)) -> Response:
        """Package files of a successful job; a failed job has nothing to download."""
        row = own_job(job_id, who)
        if name not in PACKAGE_FILES:
            raise HTTPException(404, "Такого файла в пакете нет.")
        if row.status != "success":
            raise HTTPException(409, "Пакет есть только у готового задания.")
        download = f"{job_id}.zip" if name == "package.zip" else None
        return store.response(f"packages/{job_id}/{name}", PACKAGE_FILES[name], download)

    if settings.web_dir is not None:
        web_dir = settings.web_dir.resolve()

        @app.get("/{path:path}", include_in_schema=False)
        def web(path: str) -> FileResponse:
            if path.startswith("api/"):
                raise HTTPException(404)
            file = (web_dir / path).resolve()
            if path and web_dir in file.parents and file.is_file():
                return FileResponse(file)
            return FileResponse(
                web_dir / "index.html", headers={"content-security-policy": SPA_CSP}
            )

    return app
