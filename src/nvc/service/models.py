"""ORM entities of the job service, mapped onto the tables of ``nvc.service.db``.

The schema belongs to the migrations; ``db`` describes its columns once and the classes here
are mapped onto those same ``Table`` objects (declarative with an imperative table), so the
ORM cannot drift from the database. The ``Mapped`` annotations only give the attributes their
Python types. Repositories (``nvc.service.repositories``) are the only code that queries them.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy.orm import DeclarativeBase, Mapped

from nvc.service import db


class Base(DeclarativeBase):
    metadata = db.metadata


class Owner(Base):
    """A phone, the reference set of sample captures, or one reviewer's workspace."""

    __table__ = db.owners
    id: Mapped[str]
    kind: Mapped[str]
    key_hash: Mapped[str | None]
    created_at: Mapped[datetime]


class Capture(Base):
    """An uploaded capture bundle; the zip itself lives in the object store."""

    __table__ = db.captures
    id: Mapped[int]
    owner_id: Mapped[str]
    sha256: Mapped[str]
    label: Mapped[str | None]
    size_bytes: Mapped[int]
    duration_sec: Mapped[Decimal | None]
    video_width: Mapped[int | None]
    video_height: Mapped[int | None]
    depth_frames: Mapped[int]
    storage_key: Mapped[str]
    uploaded_at: Mapped[datetime]
    note: Mapped[str | None]
    terms_version: Mapped[str | None]


class Job(Base):
    """One build of a capture into a map package."""

    __table__ = db.jobs
    id: Mapped[str]
    capture_id: Mapped[int]
    status: Mapped[str]
    failure_code: Mapped[str | None]
    detail: Mapped[str | None]
    method: Mapped[str | None]
    attempts: Mapped[int]
    created_at: Mapped[datetime]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    last_opened_at: Mapped[datetime]


class JobView(Base):
    """``v_job_status``: a job with its owner, reason, metrics and warnings. Read only."""

    __table__ = db.job_status_view
    job_id: Mapped[str]
    owner_id: Mapped[str]
    owner_kind: Mapped[str]
    label: Mapped[str | None]
    status: Mapped[str]
    status_title: Mapped[str]
    is_final: Mapped[bool]
    failure_code: Mapped[str | None]
    reason: Mapped[str | None]
    fault: Mapped[str | None]
    method: Mapped[str | None]
    attempts: Mapped[int]
    created_at: Mapped[datetime]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    last_opened_at: Mapped[datetime]
    queue_wait: Mapped[timedelta | None]
    build_time: Mapped[timedelta | None]
    visual_triangles: Mapped[int | None]
    collision_triangles: Mapped[int | None]
    map_bytes: Mapped[int | None]
    collision_bytes: Mapped[int | None]
    zone_x_m: Mapped[Decimal | None]
    zone_z_m: Mapped[Decimal | None]
    height_m: Mapped[Decimal | None]
    coverage: Mapped[Decimal | None]
    frame_count: Mapped[int | None]
    warnings: Mapped[list[str]]


class JobMetric(Base):
    __table__ = db.job_metrics
    job_id: Mapped[str]


class JobWarning(Base):
    __table__ = db.job_warnings
    job_id: Mapped[str]


class JobCheck(Base):
    __table__ = db.job_checks
    job_id: Mapped[str]


class Artifact(Base):
    """A file of a built package in the object store."""

    __table__ = db.artifacts
    job_id: Mapped[str]
    kind: Mapped[str]
    storage_key: Mapped[str]


class ArtifactKind(Base):
    __table__ = db.artifact_kinds
    name: Mapped[str]
    media_type: Mapped[str]


class FailureReason(Base):
    __table__ = db.failure_reasons
    code: Mapped[str]
    fault: Mapped[str]


class Link(Base):
    """A one-time, test, guest or pairing link; a browser session is opened through one."""

    __table__ = db.links
    token_hash: Mapped[str]
    owner_id: Mapped[str]
    kind: Mapped[str]
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime | None]
    used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]


class BrowserSession(Base):
    __table__ = db.sessions
    token_hash: Mapped[str]
    link_hash: Mapped[str]
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    id: Mapped[int]
    browser: Mapped[str | None]


class Pairing(Base):
    """A computer waiting for the phone to approve it."""

    __table__ = db.pairings
    id: Mapped[str]
    browser_hash: Mapped[str]
    scan_hash: Mapped[str]
    code_hash: Mapped[str]
    browser: Mapped[str]
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    approved_by: Mapped[str | None]
    approved_at: Mapped[datetime | None]


class ErasureRequest(Base):
    __table__ = db.erasure_requests
    id: Mapped[int]
    email: Mapped[str]
    job_id: Mapped[str]
    received_at: Mapped[datetime]


class ErasureRequestMasked(Base):
    """``erasure_requests_masked``: the requests with e-mails masked. Read only."""

    __table__ = db.erasure_requests_masked
    id: Mapped[int]
    email: Mapped[str]
    job_id: Mapped[str]
    received_at: Mapped[datetime]
    due_at: Mapped[datetime]
    state: Mapped[str]
