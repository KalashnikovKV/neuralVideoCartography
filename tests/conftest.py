from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def zone_poses_path(tmp_path: Path) -> Path:
    xs = [0.0, 0.25, 0.5, 0.75, 0.99]
    frames = []
    for index, x in enumerate(xs):
        frames.append(
            {
                "timestamp_sec": float(index),
                "transform": [
                    [1, 0, 0, x],
                    [0, 1, 0, 0],
                    [0, 0, 1, 0],
                    [0, 0, 0, 1],
                ],
            }
        )

    path = tmp_path / "poses.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "coordinate_system": {
                    "up_axis": "Y",
                    "units": "meters",
                    "convention": "camera_to_world",
                },
                "source": "arkit",
                "frames": frames,
            }
        ),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def room_poses_path(tmp_path: Path) -> Path:
    """Camera travel span > 1.5 m — not a small-zone capture."""
    frames = [
        {
            "timestamp_sec": 0.0,
            "transform": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
        },
        {
            "timestamp_sec": 1.0,
            "transform": [[1, 0, 0, 2.5], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
        },
    ]
    path = tmp_path / "poses_room.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "coordinate_system": {
                    "up_axis": "Y",
                    "units": "meters",
                    "convention": "camera_to_world",
                },
                "source": "arkit",
                "frames": frames,
            }
        ),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def metadata_fixture_dir(tmp_path: Path) -> Path:
    """Copy metadata fixtures and optional depth/index.json into tmp_path."""
    (tmp_path / "depth").mkdir(exist_ok=True)
    (tmp_path / "depth" / "index.json").write_text("{}", encoding="utf-8")

    for fixture in (FIXTURES / "metadata").glob("*.json"):
        (tmp_path / fixture.name).write_text(fixture.read_text(encoding="utf-8"), encoding="utf-8")
    return tmp_path


# --- PostgreSQL for the job service tests -------------------------------------------------
#
# NVC_TEST_DATABASE_URL points to a disposable server with trust authentication, as a
# superuser: `docker compose --profile test up -d db-test` gives
# postgresql://postgres@127.0.0.1:55432/postgres; CI starts the same as a service.
# The fixture creates the roles of db/init/01-roles.sh (without passwords), a fresh
# database owned by nvc_admin, and migrates it as nvc_admin. Tests connect as nvc_app.

TEST_ROLES = (
    ("nvc_admin", "CREATE ROLE nvc_admin LOGIN"),
    ("app_write", "CREATE ROLE app_write NOLOGIN"),
    ("app_read", "CREATE ROLE app_read NOLOGIN"),
    ("nvc_app", "CREATE ROLE nvc_app LOGIN IN ROLE app_write"),
    ("nvc_support", "CREATE ROLE nvc_support LOGIN IN ROLE app_read"),
)
DATA_TABLES = (
    "owners, captures, jobs, job_metrics, job_warnings, job_checks, artifacts, job_events, "
    "links, sessions, pairings, erasure_requests"
)


@dataclass(frozen=True)
class Postgres:
    server: str
    admin: str
    app: str
    support: str

    def url(self, user: str, database: str = "nvc_test") -> str:
        return url_for(self.server, user, database)


def url_for(server: str, user: str, database: str) -> str:
    from sqlalchemy.engine import make_url

    url = make_url(server).set(username=user, password=None, database=database)
    return url.render_as_string(hide_password=False)


def create_database(server: str, name: str) -> None:
    """Roles (if missing) and an empty database owned by nvc_admin."""
    from sqlalchemy import create_engine, text

    from nvc.service.db import engine_url

    engine = create_engine(engine_url(server), isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        for role, statement in TEST_ROLES:
            exists = conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role})
            if exists.first() is None:
                conn.exec_driver_sql(statement)
        conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        conn.exec_driver_sql(f'CREATE DATABASE "{name}" OWNER nvc_admin')
        conn.exec_driver_sql(f'REVOKE ALL ON DATABASE "{name}" FROM PUBLIC')
        conn.exec_driver_sql(f'GRANT CONNECT ON DATABASE "{name}" TO app_read, app_write')
    engine.dispose()


@pytest.fixture(scope="session")
def postgres() -> Postgres:
    server = os.environ.get("NVC_TEST_DATABASE_URL")
    if not server:
        if os.environ.get("CI"):
            pytest.fail("NVC_TEST_DATABASE_URL is not set in CI")
        pytest.skip(
            "PostgreSQL tests: docker compose --profile test up -d db-test, then set "
            "NVC_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55432/postgres"
        )
    pytest.importorskip("alembic")
    from nvc.service.migrate import upgrade

    create_database(server, "nvc_test")
    pg = Postgres(
        server=server,
        admin=url_for(server, "nvc_admin", "nvc_test"),
        app=url_for(server, "nvc_app", "nvc_test"),
        support=url_for(server, "nvc_support", "nvc_test"),
    )
    upgrade(pg.admin)
    return pg


@pytest.fixture()
def database_url(postgres: Postgres) -> str:
    """URL of the application role on a migrated database with no service data."""
    from sqlalchemy import create_engine

    from nvc.service.db import engine_url

    engine = create_engine(engine_url(postgres.admin))
    with engine.begin() as conn:
        conn.exec_driver_sql(f"TRUNCATE {DATA_TABLES} RESTART IDENTITY CASCADE")
    engine.dispose()
    return postgres.app


def _service_url(variable: str, start: str) -> str:
    """URL of a disposable test service; skipped locally without it, an error in CI."""
    url = os.environ.get(variable)
    if not url:
        if os.environ.get("CI"):
            pytest.fail(f"{variable} is not set in CI")
        pytest.skip(f"{start}, then set {variable}")
    return url


@pytest.fixture(scope="session")
def redis_url() -> str:
    return _service_url(
        "NVC_TEST_REDIS_URL",
        "Redis tests: docker compose --profile test up -d redis-test (redis://127.0.0.1:56379/0)",
    )


@pytest.fixture(scope="session")
def rabbitmq_url() -> str:
    return _service_url(
        "NVC_TEST_RABBITMQ_URL",
        "RabbitMQ tests: docker compose --profile test up -d rabbitmq-test "
        "(amqp://test:test@127.0.0.1:55672/%2F)",
    )


@pytest.fixture()
def settings(tmp_path: Path, database_url: str):  # noqa: ANN201 - Settings, imported lazily
    """Service settings on the test database, without a broker or a cache."""
    from nvc.service.settings import Settings

    return Settings(
        database_url=database_url,
        storage_dir=tmp_path / "storage",
        public_url="http://test",
        web_dir=None,
        secure_cookies=False,
    )


@pytest.fixture()
def client(settings):  # noqa: ANN001, ANN201 - Settings and TestClient, imported lazily
    """A client of the API on those settings."""
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from nvc.service.api import create_app

    return TestClient(create_app(settings), follow_redirects=False)
