"""Tables for owners, jobs, links and browser sessions.

There are no accounts. A phone registers once and keeps an opaque device key; the
browser gets a session from a one-time link (from the phone) or from the reusable
test link that shows only the reference jobs. Every secret is stored as a SHA-256
hash. The same tables run on SQLite (tests, bare local run) and Postgres (compose).
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    text,
)
from sqlalchemy.engine import Engine

JOB_STATUSES = ("queued", "running", "success", "fail")
OWNER_DEVICE = "device"
OWNER_REFERENCE = "reference"
LINK_ONCE = "once"
LINK_TEST = "test"

metadata = MetaData()

owners = Table(
    "owners",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("kind", String(16), nullable=False),
    Column("key_hash", String(64), unique=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

jobs = Table(
    "jobs",
    metadata,
    Column("id", String(24), primary_key=True),
    Column("owner_id", String(36), ForeignKey("owners.id", ondelete="CASCADE"), nullable=False),
    Column("capture_sha256", String(64), nullable=False),
    Column("label", String(32)),
    Column("status", String(16), nullable=False),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("method", String(64)),
    Column("reason", Text),
    Column("detail", Text),
    Column("metrics", JSON),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("started_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
    Column("last_opened_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("owner_id", "capture_sha256", name="jobs_owner_capture_key"),
    Index("jobs_owner_created_idx", "owner_id", "created_at"),
    Index(
        "jobs_queued_idx",
        "created_at",
        postgresql_where=text("status = 'queued'"),
        sqlite_where=text("status = 'queued'"),
    ),
)

links = Table(
    "links",
    metadata,
    Column("token_hash", String(64), primary_key=True),
    Column("owner_id", String(36), ForeignKey("owners.id", ondelete="CASCADE"), nullable=False),
    Column("kind", String(8), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True)),
    Column("used_at", DateTime(timezone=True)),
    Column("revoked_at", DateTime(timezone=True)),
)

sessions = Table(
    "sessions",
    metadata,
    Column("token_hash", String(64), primary_key=True),
    Column("owner_id", String(36), ForeignKey("owners.id", ondelete="CASCADE"), nullable=False),
    Column(
        "link_hash",
        String(64),
        ForeignKey("links.token_hash", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Index("sessions_link_idx", "link_hash"),
)


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(moment: datetime) -> datetime:
    """SQLite hands datetimes back without a zone; they were written in UTC."""
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_job_id() -> str:
    return f"job_{secrets.token_hex(6)}"


def connect(database_url: str) -> Engine:
    if database_url.startswith("sqlite:///"):
        from pathlib import Path

        Path(database_url[len("sqlite:///") :]).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(database_url, connect_args={"check_same_thread": False})

        @event.listens_for(engine, "connect")
        def _foreign_keys(dbapi_connection, _record) -> None:  # type: ignore[no-untyped-def]
            dbapi_connection.execute("PRAGMA foreign_keys = ON")

    else:
        engine = create_engine(
            database_url.replace("postgresql://", "postgresql+psycopg://", 1),
            pool_pre_ping=True,
        )
    metadata.create_all(engine)
    return engine
