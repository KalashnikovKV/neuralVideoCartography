"""Tables of the job service in PostgreSQL, as the code sees them.

The schema is created by the migrations in ``db/migrations`` (``nvc-service migrate``); this
module only describes the columns for queries. There are no accounts: a phone registers once
and keeps an opaque device key, the browser gets a session from a one-time link (from the
phone) or from the reusable test link that shows only the reference jobs. Every secret is
stored as a SHA-256 hash. ``tests/unit/test_database.py`` checks these tables against the
migrated database.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime
from functools import cache

from sqlalchemy import (
    ARRAY,
    CHAR,
    BigInteger,
    Boolean,
    Column,
    DateTime,
    FetchedValue,
    ForeignKey,
    Identity,
    Integer,
    Interval,
    MetaData,
    Numeric,
    SmallInteger,
    Table,
    Text,
    Uuid,
    create_engine,
)
from sqlalchemy.engine import Connection, Engine

JOB_STATUSES = ("queued", "running", "success", "fail")
ACTIVE_STATUSES = ("queued", "running")
OWNER_DEVICE = "device"
OWNER_REFERENCE = "reference"
OWNER_GUEST = "guest"
LINK_ONCE = "once"
LINK_TEST = "test"
LINK_PAIR = "pair"
LINK_GUEST = "guest"
FAULT_SERVICE = "service"

metadata = MetaData()


# A column the database fills when an insert leaves it out (DEFAULT in the migrations): the
# ORM then leaves it out too instead of sending NULL.
DB_DEFAULT = FetchedValue()


def _at(name: str, nullable: bool = False, *, defaulted: bool = False) -> Column:
    if defaulted:
        return Column(name, DateTime(timezone=True), nullable=nullable, server_default=DB_DEFAULT)
    return Column(name, DateTime(timezone=True), nullable=nullable)


job_statuses = Table(
    "job_statuses",
    metadata,
    Column("code", Text, primary_key=True),
    Column("title", Text, nullable=False),
    Column("is_final", Boolean, nullable=False),
)

failure_reasons = Table(
    "failure_reasons",
    metadata,
    Column("code", Text, primary_key=True),
    Column("message", Text, nullable=False),
    Column("fault", Text, nullable=False),
)

artifact_kinds = Table(
    "artifact_kinds",
    metadata,
    Column("name", Text, primary_key=True),
    Column("media_type", Text, nullable=False),
    Column("in_package", Boolean, nullable=False),
    Column("description", Text, nullable=False),
)

quality_checks = Table(
    "quality_checks",
    metadata,
    Column("code", Text, primary_key=True),
    Column("title", Text, nullable=False),
    Column("rule", Text, nullable=False),
)

owners = Table(
    "owners",
    metadata,
    Column("id", Uuid(as_uuid=False), primary_key=True),
    Column("kind", Text, nullable=False),
    Column("key_hash", CHAR(64)),
    _at("created_at", defaulted=True),
)

captures = Table(
    "captures",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("owner_id", Uuid(as_uuid=False), ForeignKey("owners.id"), nullable=False),
    Column("sha256", CHAR(64), nullable=False),
    Column("label", Text),
    Column("size_bytes", BigInteger, nullable=False),
    Column("duration_sec", Numeric(6, 2)),
    Column("video_width", Integer),
    Column("video_height", Integer),
    Column("depth_frames", Integer, nullable=False),
    Column("storage_key", Text, nullable=False),
    _at("uploaded_at", defaulted=True),
    Column("note", Text),
    Column("terms_version", Text),
)

jobs = Table(
    "jobs",
    metadata,
    Column("id", Text, primary_key=True),
    Column("capture_id", BigInteger, ForeignKey("captures.id"), nullable=False),
    Column(
        "status",
        Text,
        ForeignKey("job_statuses.code"),
        nullable=False,
        server_default=DB_DEFAULT,
    ),
    Column("failure_code", Text, ForeignKey("failure_reasons.code")),
    Column("detail", Text),
    Column("method", Text),
    Column("attempts", SmallInteger, nullable=False, server_default=DB_DEFAULT),
    _at("created_at", defaulted=True),
    _at("started_at", nullable=True),
    _at("finished_at", nullable=True),
    _at("last_opened_at", defaulted=True),
)

job_metrics = Table(
    "job_metrics",
    metadata,
    Column("job_id", Text, ForeignKey("jobs.id"), primary_key=True),
    Column("visual_triangles", Integer, nullable=False),
    Column("collision_triangles", Integer, nullable=False),
    Column("map_bytes", BigInteger, nullable=False),
    Column("collision_bytes", BigInteger, nullable=False),
    Column("zone_x_m", Numeric(6, 3), nullable=False),
    Column("zone_z_m", Numeric(6, 3), nullable=False),
    Column("height_m", Numeric(6, 3), nullable=False),
    Column("coverage", Numeric(4, 3)),
    Column("frame_count", Integer),
)

job_warnings = Table(
    "job_warnings",
    metadata,
    Column("job_id", Text, ForeignKey("jobs.id"), primary_key=True),
    Column("position", SmallInteger, primary_key=True),
    Column("message", Text, nullable=False),
)

job_checks = Table(
    "job_checks",
    metadata,
    Column("job_id", Text, ForeignKey("jobs.id"), primary_key=True),
    Column("check_code", Text, ForeignKey("quality_checks.code"), primary_key=True),
    Column("passed", Boolean, nullable=False),
    Column("detail", Text, nullable=False),
)

artifacts = Table(
    "artifacts",
    metadata,
    Column("job_id", Text, ForeignKey("jobs.id"), primary_key=True),
    Column("kind", Text, ForeignKey("artifact_kinds.name"), primary_key=True),
    Column("storage_key", Text, nullable=False),
    Column("size_bytes", BigInteger, nullable=False),
    Column("sha256", CHAR(64), nullable=False),
    _at("created_at", defaulted=True),
)

job_events = Table(
    "job_events",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("job_id", Text, ForeignKey("jobs.id"), nullable=False),
    Column("from_status", Text),
    Column("to_status", Text, nullable=False),
    Column("attempt", SmallInteger, nullable=False),
    _at("at"),
)

links = Table(
    "links",
    metadata,
    Column("token_hash", CHAR(64), primary_key=True),
    Column("owner_id", Uuid(as_uuid=False), ForeignKey("owners.id"), nullable=False),
    Column("kind", Text, nullable=False),
    _at("created_at", defaulted=True),
    _at("expires_at", nullable=True),
    _at("used_at", nullable=True),
    _at("revoked_at", nullable=True),
)

sessions = Table(
    "sessions",
    metadata,
    Column("token_hash", CHAR(64), primary_key=True),
    Column("link_hash", CHAR(64), ForeignKey("links.token_hash"), nullable=False),
    _at("created_at", defaulted=True),
    _at("expires_at"),
    Column("id", BigInteger, Identity(always=True), unique=True),
    Column("browser", Text),
)

pairings = Table(
    "pairings",
    metadata,
    Column("id", Uuid(as_uuid=False), primary_key=True, server_default=FetchedValue()),
    Column("browser_hash", CHAR(64), nullable=False),
    Column("scan_hash", CHAR(64), nullable=False),
    Column("code_hash", CHAR(64), nullable=False),
    Column("browser", Text, nullable=False),
    _at("created_at", defaulted=True),
    _at("expires_at"),
    Column("approved_by", Uuid(as_uuid=False), ForeignKey("owners.id")),
    _at("approved_at", nullable=True),
)

erasure_requests = Table(
    "erasure_requests",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("email", Text, nullable=False),
    Column("job_id", Text, nullable=False),
    _at("received_at", defaulted=True),
    _at("done_at", nullable=True),
    Column("captures_deleted", Integer),
)

# Views: read-only, never inserted into.
job_status_view = Table(
    "v_job_status",
    metadata,
    Column("job_id", Text, primary_key=True),
    Column("owner_id", Uuid(as_uuid=False)),
    Column("owner_kind", Text),
    Column("label", Text),
    Column("status", Text),
    Column("status_title", Text),
    Column("is_final", Boolean),
    Column("failure_code", Text),
    Column("reason", Text),
    Column("fault", Text),
    Column("method", Text),
    Column("attempts", SmallInteger),
    _at("created_at"),
    _at("started_at", nullable=True),
    _at("finished_at", nullable=True),
    _at("last_opened_at"),
    Column("queue_wait", Interval),
    Column("build_time", Interval),
    Column("visual_triangles", Integer),
    Column("collision_triangles", Integer),
    Column("map_bytes", BigInteger),
    Column("collision_bytes", BigInteger),
    Column("zone_x_m", Numeric(6, 3)),
    Column("zone_z_m", Numeric(6, 3)),
    Column("height_m", Numeric(6, 3)),
    Column("coverage", Numeric(4, 3)),
    Column("frame_count", Integer),
    Column("warnings", ARRAY(Text)),
)

erasure_requests_masked = Table(
    "erasure_requests_masked",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("email", Text),
    Column("job_id", Text),
    _at("received_at"),
    _at("due_at"),
    _at("done_at", nullable=True),
    Column("captures_deleted", Integer),
    Column("state", Text),
)


def now() -> datetime:
    return datetime.now(UTC)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_job_id() -> str:
    return f"job_{secrets.token_hex(6)}"


def engine_url(database_url: str) -> str:
    """``postgresql://…`` from the environment → the psycopg 3 driver URL SQLAlchemy needs."""
    if database_url.startswith("postgresql+psycopg://"):
        return database_url
    if database_url.startswith(("postgresql://", "postgres://")):
        return "postgresql+psycopg://" + database_url.split("://", 1)[1]
    raise ValueError(
        "NVC_DATABASE_URL must be a PostgreSQL URL: start Postgres with `docker compose up db`"
    )


@cache
def connect(database_url: str) -> Engine:
    """One engine (connection pool) per URL and process; the schema comes from the migrations."""
    return create_engine(engine_url(database_url), pool_pre_ping=True)


def run_script(conn: Connection, sql: str) -> None:
    """Run a script of several SQL statements on this connection, inside its transaction.

    Goes straight to the driver without parameters, so ``%`` in the text stays literal.
    """
    cursor = conn.connection.dbapi_connection.cursor()  # type: ignore[union-attr]
    try:
        cursor.execute(sql)
    finally:
        cursor.close()
