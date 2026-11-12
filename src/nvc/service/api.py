"""HTTP API for the phone and the browser (OpenAPI at /api/docs).

Access: the phone sends ``Authorization: Bearer <device key>``; the browser carries a
session cookie from a one-time or test link. A job of another owner answers 404, the
same as a job that does not exist.

Jobs are read from the ``v_job_status`` view and package files from ``artifacts``.
Responses are typed by ``nvc.service.schemas``; nvc-walk generates its client types from
``/api/openapi.json``.
"""

from __future__ import annotations

import hashlib
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import and_, func, insert, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from nvc.service import access, schemas
from nvc.service.bundle import BundleError, capture_info, missing_parts, zip_names
from nvc.service.db import (
    ACTIVE_STATUSES,
    FAULT_SERVICE,
    LINK_ONCE,
    LINK_TEST,
    OWNER_REFERENCE,
    artifact_kinds,
    artifacts,
    captures,
    connect,
    failure_reasons,
    job_status_view,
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

SESSION_COOKIE = "nvc_session"
MAX_ACTIVE_JOBS = 3
TOO_MANY: dict[int | str, dict[str, Any]] = {
    429: {"model": schemas.Problem, "description": "Rate limit or active job quota"}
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
    """A ``v_job_status`` row as the API answer."""
    metrics = None
    if row.visual_triangles is not None:
        metrics = schemas.Metrics(
            visual_triangles=row.visual_triangles,
            collision_triangles=row.collision_triangles,
            map_bytes=row.map_bytes,
            collision_bytes=row.collision_bytes,
            zone_m=(float(row.zone_x_m), float(row.zone_z_m)),
            height_m=float(row.height_m),
            coverage=float(row.coverage) if row.coverage is not None else None,
            frame_count=row.frame_count,
            warnings=list(row.warnings),
        )
    return schemas.Job(
        id=row.job_id,
        label=row.label,
        status=row.status,
        method=row.method,
        reason=row.reason,
        metrics=metrics,
        created_at=row.created_at,
        finished_at=row.finished_at,
    )


def job_row(job_id: str) -> Any:
    return select(job_status_view).where(job_status_view.c.job_id == job_id)


def latest_job(owner_id: str, sha: str) -> Any:
    """The newest job of this owner's capture with that hash, with the fault of its rejection."""
    return (
        select(jobs.c.id, jobs.c.status, failure_reasons.c.fault, captures.c.storage_key)
        .select_from(
            captures.join(jobs, jobs.c.capture_id == captures.c.id).outerjoin(
                failure_reasons, failure_reasons.c.code == jobs.c.failure_code
            )
        )
        .where(captures.c.owner_id == owner_id, captures.c.sha256 == sha)
        .order_by(jobs.c.created_at.desc())
        .limit(1)
    )


def create_app(settings: Settings | None = None) -> FastAPI:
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
        authorization: str | None = Header(default=None),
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
                job_row(job_id).where(job_status_view.c.owner_id == who.owner_id)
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
                .select_from(jobs.join(captures, jobs.c.capture_id == captures.c.id))
                .where(captures.c.owner_id == who.owner_id, jobs.c.status.in_(ACTIVE_STATUSES))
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
                existing = conn.execute(latest_job(who.owner_id, sha)).first()
            if existing and existing.status == "fail" and existing.fault == FAULT_SERVICE:
                # The service failed, not the capture: «Отправь съёмку ещё раз» builds it again.
                store.put(existing.storage_key, path)
                with engine.begin() as conn:
                    conn.execute(
                        update(jobs)
                        .where(jobs.c.id == existing.id)
                        .values(
                            status="queued",
                            attempts=0,
                            method=None,
                            failure_code=None,
                            detail=None,
                            started_at=None,
                            finished_at=None,
                            last_opened_at=now(),
                        )
                    )
                    row = conn.execute(job_row(existing.id)).one()
                return job_out(row)
            if existing:
                with engine.begin() as conn:
                    row = conn.execute(job_row(existing.id)).one()
                response.status_code = 200
                return job_out(row)
            job_id = new_job_id()
            key = f"captures/{job_id}.zip"
            info = capture_info(path)
            store.put(key, path)
        moment = now()
        try:
            with engine.begin() as conn:
                capture_id = conn.execute(
                    insert(captures)
                    .values(
                        owner_id=who.owner_id,
                        sha256=sha,
                        size_bytes=size,
                        storage_key=key,
                        uploaded_at=moment,
                        **info,
                    )
                    .returning(captures.c.id)
                ).scalar_one()
                conn.execute(
                    insert(jobs).values(
                        id=job_id,
                        capture_id=capture_id,
                        status="queued",
                        created_at=moment,
                        last_opened_at=moment,
                    )
                )
                row = conn.execute(job_row(job_id)).one()
        except IntegrityError:
            # The same capture arrived twice at once: the other request created the job.
            store.delete_prefix(key)
            with engine.begin() as conn:
                existing = conn.execute(latest_job(who.owner_id, sha)).one()
                row = conn.execute(job_row(existing.id)).one()
            response.status_code = 200
        return job_out(row)

    @app.get("/api/jobs", responses=UNAUTHORIZED)
    def list_jobs(
        status: schemas.JobStatus | None = None,
        who: Caller = Depends(caller),
    ) -> list[schemas.Job]:
        """Jobs of the caller, newest first."""
        view = job_status_view
        query = select(view).where(view.c.owner_id == who.owner_id)
        if status:
            query = query.where(view.c.status == status)
        with engine.begin() as conn:
            rows = conn.execute(query.order_by(view.c.created_at.desc())).all()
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
        with engine.begin() as conn:
            found = conn.execute(
                select(artifact_kinds.c.media_type, artifacts.c.storage_key)
                .select_from(
                    artifact_kinds.outerjoin(
                        artifacts,
                        and_(
                            artifacts.c.kind == artifact_kinds.c.name,
                            artifacts.c.job_id == job_id,
                        ),
                    )
                )
                .where(artifact_kinds.c.name == name)
            ).first()
        if found is None:
            raise HTTPException(404, "Такого файла в пакете нет.")
        if row.status != "success":
            raise HTTPException(409, "Пакет есть только у готового задания.")
        if found.storage_key is None:
            raise HTTPException(404, "Такого файла в пакете нет.")
        download = f"{job_id}.zip" if name == "package.zip" else None
        return store.response(found.storage_key, found.media_type, download)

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
