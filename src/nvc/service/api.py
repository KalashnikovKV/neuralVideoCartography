"""HTTP API for the phone and the browser (OpenAPI at /api/docs).

Access: the phone sends ``Authorization: Bearer <device key>``; the browser carries a
session cookie. A computer gets it by pairing with the phone app (QR code or typed code,
approved on the phone; see ``nvc.service.pairing``), the service team by a one-time link,
anyone by the read-only test link. A job of another owner answers 404, the same as a job that
does not exist.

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

from nvc.service import access, pairing, schemas
from nvc.service.bundle import BundleError, capture_info, missing_parts, zip_names
from nvc.service.db import (
    ACTIVE_STATUSES,
    FAULT_SERVICE,
    LINK_ONCE,
    OWNER_DEVICE,
    OWNER_GUEST,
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
    owners,
)
from nvc.service.security import (
    SPA_CSP,
    GuardMiddleware,
    RateLimiter,
    SecurityHeadersMiddleware,
    client_key,
    origin_of,
)
from nvc.service.settings import Settings, load_settings
from nvc.service.storage import LocalStore

SESSION_COOKIE = "nvc_session"
PAIRING_COOKIE = "nvc_pairing"
WRONG_CODE = "This code is wrong or has expired. Refresh the page on the computer and try again."
MAX_ACTIVE_JOBS = 3
BUSY = "Three maps are already being built. Wait until one finishes."
TOO_MANY: dict[int | str, dict[str, Any]] = {
    429: {"model": schemas.Problem, "description": "Rate limit or active job quota"}
}


@dataclass(frozen=True)
class Caller:
    owner_id: str
    kind: str
    # True only for the phone app's device key; a browser session of the same owner is False,
    # so a signed-in computer cannot connect further computers.
    by_device_key: bool = False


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


class _Busy(Exception):
    """The owner reached MAX_ACTIVE_JOBS while the request was being handled."""


def active_jobs(conn: Any, owner_id: str, *, lock: bool = False) -> int:
    """Jobs of the owner that are queued or being built.

    With ``lock`` the owner row is locked first, so two requests of one phone that arrive
    together cannot both pass the cap; the second waits and counts the first one's job.
    """
    if lock:
        conn.execute(select(owners.c.id).where(owners.c.id == owner_id).with_for_update())
    return conn.execute(
        select(func.count())
        .select_from(jobs.join(captures, jobs.c.capture_id == captures.c.id))
        .where(captures.c.owner_id == owner_id, jobs.c.status.in_(ACTIVE_STATUSES))
    ).scalar_one()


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
        upload_path="/api/jobs",
        # The multipart envelope around the zip is a few hundred bytes; 1 MB is plenty.
        max_upload_bytes=settings.max_upload_bytes + 1024 * 1024,
        session_cookie=SESSION_COOKIE,
    )

    limits = {
        "devices": RateLimiter(limit=10, window_sec=3600),
        "redeem": RateLimiter(limit=30, window_sec=600),
        # The login page asks for a new QR code every two minutes while it is open.
        "pairings": RateLimiter(limit=40, window_sec=3600),
        # Per phone: scanning and typing codes; far too few tries to guess a live code.
        "pairing-checks": RateLimiter(limit=20, window_sec=600),
        "uploads": RateLimiter(limit=20, window_sec=3600),
    }

    def throttle(bucket: str, key: str) -> None:
        if not limits[bucket].allow(key):
            raise HTTPException(429, "Too many requests. Try again in a few minutes.")

    def client_ip(request: Request) -> str:
        return client_key(request.client.host if request.client else None)

    def caller(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> Caller:
        with engine.begin() as conn:
            if authorization and authorization.startswith("Bearer "):
                owner = access.owner_for_device_key(conn, authorization[len("Bearer ") :])
                if owner:
                    return Caller(owner, "device", by_device_key=True)
            session = request.cookies.get(SESSION_COOKIE)
            if session:
                found = access.session_owner(conn, session)
                if found:
                    return Caller(*found)
        raise HTTPException(
            401,
            "You are not signed in. Open the sign-in page and scan its QR code "
            "with the NVC Maps app.",
        )

    def own_job(job_id: str, who: Caller) -> Any:
        with engine.begin() as conn:
            row = conn.execute(
                job_row(job_id).where(job_status_view.c.owner_id == who.owner_id)
            ).first()
        if row is None:
            raise HTTPException(404, "This map was not found.")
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

    def device_only(who: Caller) -> None:
        if not who.by_device_key:
            raise HTTPException(403, "Only the NVC Maps app on your phone can do this.")

    def waiting_pairing(conn: Any, key: schemas.PairingKey) -> Any:
        if (key.qr is None) == (key.code is None):
            raise HTTPException(400, "Send either the QR code or the typed code.")
        if key.qr is not None:
            secret = pairing.read_qr(key.qr)
            if secret is None:
                raise HTTPException(400, "This is not an NVC Maps sign-in QR code.")
            row = pairing.find_waiting(conn, scan_secret=secret)
        else:
            code = pairing.read_code(key.code or "")
            if code is None:
                raise HTTPException(400, "The code has 8 letters and digits, like KQ7P-4XHM.")
            row = pairing.find_waiting(conn, code=code)
        if row is None:
            raise HTTPException(404, WRONG_CODE)
        return row

    @app.post("/api/pairings", status_code=201, responses=TOO_MANY)
    def start_pairing(
        request: Request, response: Response, user_agent: str | None = Header(default=None)
    ) -> schemas.Pairing:
        """The login page asks to connect this computer: a QR code and a code, for 2 minutes.

        The secret that will take the session goes into an httpOnly cookie of this browser;
        the QR code and the code only point the phone at this pairing.
        """
        throttle("pairings", client_ip(request))
        with engine.begin() as conn:
            created = pairing.start(
                conn, pairing.describe_browser(user_agent or ""), settings.pairing_ttl_sec
            )
        response.set_cookie(
            PAIRING_COOKIE,
            created.browser_secret,
            max_age=settings.pairing_ttl_sec + int(pairing.CLAIM_WINDOW.total_seconds()),
            path="/api/pairings",
            httponly=True,
            samesite="strict",
            secure=settings.secure_cookies,
        )
        return schemas.Pairing(
            qr=created.qr, code=pairing.show_code(created.code), expires_at=created.expires_at
        )

    @app.post("/api/pairings/claim", responses=TOO_MANY)
    def claim_pairing(request: Request, response: Response) -> schemas.PairingStatus:
        """The login page asks whether the phone approved; the answer signs this browser in."""
        secret = request.cookies.get(PAIRING_COOKIE)
        if not secret:
            return schemas.PairingStatus(status="expired")
        with engine.begin() as conn:
            result = pairing.claim(conn, secret, settings.session_ttl_sec)
        if result in (pairing.PENDING, pairing.EXPIRED):
            return schemas.PairingStatus(status=cast(Literal["pending", "expired"], result))
        set_session(response, result)
        response.delete_cookie(PAIRING_COOKIE, path="/api/pairings")
        return schemas.PairingStatus(status="connected")

    @app.post(
        "/api/pairings/inspect",
        responses={**UNAUTHORIZED, **NOT_FOUND, **TOO_MANY},
    )
    def inspect_pairing(
        key: schemas.PairingKey, who: Caller = Depends(caller)
    ) -> schemas.PairingRequest:
        """The phone app shows which computer asks before the user approves."""
        device_only(who)
        throttle("pairing-checks", who.owner_id)
        with engine.begin() as conn:
            row = waiting_pairing(conn, key)
        return schemas.PairingRequest(browser=row.browser, requested_at=row.created_at)

    @app.post(
        "/api/pairings/approve",
        status_code=204,
        response_class=Response,
        responses={**UNAUTHORIZED, **NOT_FOUND, **TOO_MANY},
    )
    def approve_pairing(key: schemas.PairingKey, who: Caller = Depends(caller)) -> Response:
        """The user agreed on the phone: the computer behind this code gets this phone's maps."""
        device_only(who)
        throttle("pairing-checks", who.owner_id)
        with engine.begin() as conn:
            row = waiting_pairing(conn, key)
            if not pairing.approve(conn, row.id, who.owner_id):
                raise HTTPException(404, WRONG_CODE)
        return Response(status_code=204)

    @app.get("/api/computers", responses=UNAUTHORIZED)
    def list_computers(who: Caller = Depends(caller)) -> list[schemas.Computer]:
        """Computers signed in to this phone's maps, for Settings → Connected computers."""
        device_only(who)
        with engine.begin() as conn:
            rows = pairing.connected(conn, who.owner_id)
        return [
            schemas.Computer(
                id=row.id,
                browser=row.browser,
                connected_at=row.created_at,
                expires_at=row.expires_at,
            )
            for row in rows
        ]

    @app.delete(
        "/api/computers/{computer_id}",
        status_code=204,
        response_class=Response,
        responses={**UNAUTHORIZED, **NOT_FOUND},
    )
    def disconnect_computer(computer_id: int, who: Caller = Depends(caller)) -> Response:
        """Sign a computer out from the phone."""
        device_only(who)
        with engine.begin() as conn:
            if not pairing.disconnect(conn, who.owner_id, computer_id):
                raise HTTPException(404, "This computer is not connected.")
        return Response(status_code=204)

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
            raise HTTPException(410, "This sign-in link has already been used or has expired.")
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
    def open_test_link(
        token: str, request: Request, user_agent: str | None = Header(default=None)
    ) -> RedirectResponse:
        """The reviewer link: a fresh workspace with the sample maps, removed after 7 days.

        A GET only creates an empty workspace for whoever opens it, so it is safe to follow.
        """
        throttle("redeem", client_ip(request))
        with engine.begin() as conn:
            session = access.open_reviewer_workspace(
                conn, token, settings.session_ttl_sec, pairing.describe_browser(user_agent or "")
            )
        if session is None:
            return RedirectResponse("/login?link=expired", status_code=303)
        response = RedirectResponse("/maps", status_code=303)
        set_session(response, session)
        return response

    @app.get("/api/session", responses=UNAUTHORIZED)
    def session_info(who: Caller = Depends(caller)) -> schemas.Session:
        kind = cast(Literal["device", "reference", "guest"], who.kind)
        return schemas.Session(kind=kind, can_upload=who.kind == OWNER_DEVICE)

    @app.delete("/api/session", status_code=204, response_class=Response)
    def sign_out(request: Request) -> Response:
        """End this browser's session; signing out twice is not an error."""
        session = request.cookies.get(SESSION_COOKIE)
        if session:
            with engine.begin() as conn:
                access.end_session(conn, session)
        response = Response(status_code=204)
        response.delete_cookie(SESSION_COOKIE, httponly=True, samesite="lax")
        return response

    @app.post(
        "/api/jobs",
        status_code=201,
        responses={
            200: {"model": schemas.Job, "description": "The same bundle was sent before"},
            400: {"model": schemas.BundleRejected, "description": "Bundle lacks parts"},
            403: {"model": schemas.Problem, "description": "Only a phone session adds captures"},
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
        # Only a phone adds captures: reviewers build our samples, the reference set is fixed.
        if who.kind != OWNER_DEVICE:
            raise HTTPException(403, "Captures are added from the NVC Maps app on a phone.")
        throttle("uploads", who.owner_id)
        with engine.begin() as conn:
            active = active_jobs(conn, who.owner_id)
        if active >= MAX_ACTIVE_JOBS:
            raise HTTPException(429, BUSY)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bundle.zip"
            digest = hashlib.sha256()
            size = 0
            with path.open("wb") as out:
                while chunk := bundle.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > settings.max_upload_bytes:
                        raise HTTPException(413, "The capture file is larger than 400 MB.")
                    digest.update(chunk)
                    out.write(chunk)
            try:
                missing = missing_parts(zip_names(path))
            except BundleError as exc:
                raise HTTPException(400, {"missing": [], "message": str(exc)}) from exc
            if missing:
                raise HTTPException(
                    400,
                    {
                        "missing": missing,
                        "message": f"The capture is missing: {', '.join(missing)}.",
                    },
                )
            sha = digest.hexdigest()
            with engine.begin() as conn:
                existing = conn.execute(latest_job(who.owner_id, sha)).first()
            if existing and existing.status == "fail" and existing.fault == FAULT_SERVICE:
                # The service failed, not the capture: sending it again builds it again.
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
                if active_jobs(conn, who.owner_id, lock=True) >= MAX_ACTIVE_JOBS:
                    raise _Busy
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
        except _Busy:
            store.delete_prefix(key)
            raise HTTPException(429, BUSY) from None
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
            raise HTTPException(404, "There is no such file in the package.")
        if row.status != "success":
            raise HTTPException(409, "Only a ready map has a package to download.")
        if found.storage_key is None:
            raise HTTPException(404, "There is no such file in the package.")
        download = f"{job_id}.zip" if name == "package.zip" else None
        return store.response(found.storage_key, found.media_type, download)

    def reviewer_only(who: Caller) -> None:
        if who.kind != OWNER_GUEST:
            raise HTTPException(403, "Sample captures are available with the reviewer link.")

    def sample_rows(conn: Any, owner_id: str, sample_id: int | None = None) -> list[Any]:
        """Sample captures with the reviewer's latest job built from each, if any."""
        mine = captures.alias("mine")
        built = (
            select(jobs.c.id)
            .select_from(jobs.join(mine, jobs.c.capture_id == mine.c.id))
            .where(mine.c.owner_id == owner_id, mine.c.sha256 == captures.c.sha256)
            .order_by(jobs.c.created_at.desc())
            .limit(1)
            .correlate(captures)
            .scalar_subquery()
        )
        query = (
            select(captures, built.label("job_id"))
            .select_from(captures.join(owners, owners.c.id == captures.c.owner_id))
            .where(owners.c.kind == OWNER_REFERENCE)
            .order_by(captures.c.uploaded_at, captures.c.id)
        )
        if sample_id is not None:
            query = query.where(captures.c.id == sample_id)
        return list(conn.execute(query).all())

    @app.get("/api/samples", responses={**UNAUTHORIZED, 403: {"model": schemas.Problem}})
    def list_samples(who: Caller = Depends(caller)) -> list[schemas.SampleCapture]:
        """Captures recorded with the phone app that a reviewer can build without a phone."""
        reviewer_only(who)
        with engine.begin() as conn:
            rows = sample_rows(conn, who.owner_id)
        return [
            schemas.SampleCapture(
                id=row.id,
                label=row.label or f"Sample {row.id}",
                note=row.note,
                duration_sec=float(row.duration_sec) if row.duration_sec is not None else None,
                depth_frames=row.depth_frames,
                size_bytes=row.size_bytes,
                job_id=row.job_id,
            )
            for row in rows
        ]

    @app.post(
        "/api/samples/{sample_id}/build",
        status_code=201,
        responses={
            200: {"model": schemas.Job, "description": "This sample was built here before"},
            **UNAUTHORIZED,
            **NOT_FOUND,
            **TOO_MANY,
        },
    )
    def build_sample(
        sample_id: int, response: Response, who: Caller = Depends(caller)
    ) -> schemas.Job:
        """Copy a sample capture into the reviewer's workspace and queue its build."""
        reviewer_only(who)
        throttle("uploads", who.owner_id)
        with engine.begin() as conn:
            found = sample_rows(conn, who.owner_id, sample_id)
            if not found:
                raise HTTPException(404, "This sample capture was not found.")
            sample = found[0]
            if sample.job_id is not None:
                response.status_code = 200
                return job_out(conn.execute(job_row(sample.job_id)).one())
            active = active_jobs(conn, who.owner_id)
        if active >= MAX_ACTIVE_JOBS:
            raise HTTPException(429, BUSY)
        job_id = new_job_id()
        key = f"captures/{job_id}.zip"
        store.copy(sample.storage_key, key)
        moment = now()
        try:
            with engine.begin() as conn:
                if active_jobs(conn, who.owner_id, lock=True) >= MAX_ACTIVE_JOBS:
                    raise _Busy
                capture_id = conn.execute(
                    insert(captures)
                    .values(
                        owner_id=who.owner_id,
                        sha256=sample.sha256,
                        label=sample.label,
                        size_bytes=sample.size_bytes,
                        duration_sec=sample.duration_sec,
                        video_width=sample.video_width,
                        video_height=sample.video_height,
                        depth_frames=sample.depth_frames,
                        storage_key=key,
                        uploaded_at=moment,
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
        except _Busy:
            store.delete_prefix(key)
            raise HTTPException(429, BUSY) from None
        except IntegrityError:
            # The same sample was started twice at once: the other request made the job.
            store.delete_prefix(key)
            with engine.begin() as conn:
                existing = conn.execute(latest_job(who.owner_id, sample.sha256)).one()
                row = conn.execute(job_row(existing.id)).one()
            response.status_code = 200
        return job_out(row)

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
