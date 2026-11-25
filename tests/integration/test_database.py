"""The PostgreSQL schema itself: rights, constraints, triggers, functions, migrations, docs.

Needs NVC_TEST_DATABASE_URL (see tests/conftest.py); the DDL file check runs without it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("alembic")
from sqlalchemy import create_engine, inspect, text  # noqa: E402
from sqlalchemy.engine import Engine  # noqa: E402
from sqlalchemy.exc import DBAPIError, IntegrityError  # noqa: E402

from nvc.service import db  # noqa: E402
from nvc.service.migrate import (  # noqa: E402
    DB_DIR,
    data_dictionary,
    downgrade,
    run_sql_file,
    schema_sql,
    upgrade,
)

REPO = Path(__file__).resolve().parents[2]

# What each group role may do with each relation. A new table or view must be added here and
# to the matrix in docs/database.md; the test fails until it is.
S, SIUD, SIU, NONE = "S", "SIUD", "SIU", ""
PRIVILEGES = {
    "job_statuses": (S, S),
    "failure_reasons": (S, S),
    "artifact_kinds": (S, S),
    "quality_checks": (S, S),
    "owners": (NONE, SIUD),
    "captures": (NONE, SIUD),
    "jobs": (NONE, SIUD),
    "job_metrics": (NONE, SIUD),
    "job_warnings": (NONE, SIUD),
    "job_checks": (NONE, SIUD),
    "artifacts": (NONE, SIUD),
    "links": (NONE, SIUD),
    "sessions": (NONE, SIUD),
    "pairings": (NONE, SIUD),
    "job_events": (S, S),
    "erasure_requests": (NONE, SIU),
    "v_job_status": (S, S),
    "erasure_requests_masked": (S, S),
    "alembic_version": (NONE, NONE),
}
FUNCTIONS = {
    "delete_captures(bigint[])": (False, True),
    "purge_expired(integer, integer)": (False, True),
    "erase_job_data(bigint)": (False, True),
    "delete_phone_job(uuid, text)": (False, True),
    "mask_email(text)": (True, True),
    "jobs_check_status()": (False, False),
    "jobs_log_status()": (False, False),
}
LETTERS = {"S": "SELECT", "I": "INSERT", "U": "UPDATE", "D": "DELETE"}


def engine_for(url: str) -> Engine:
    return create_engine(db.engine_url(url))


def new_job(conn, *, kind: str = "device", job_id: str = "job_aaaaaaaaaaaa") -> str:  # noqa: ANN001
    owner = conn.execute(
        text("INSERT INTO owners (kind, key_hash) VALUES (:k, :h) RETURNING id"),
        {"k": kind, "h": db.token_hash(job_id) if kind == "device" else None},
    ).scalar_one()
    capture = conn.execute(
        text(
            "INSERT INTO captures (owner_id, sha256, size_bytes, depth_frames, storage_key) "
            "VALUES (:o, :s, 1000, 10, :k) RETURNING id"
        ),
        {"o": owner, "s": db.token_hash(f"capture-{job_id}"), "k": f"captures/{job_id}.zip"},
    ).scalar_one()
    conn.execute(
        text("INSERT INTO jobs (id, capture_id) VALUES (:j, :c)"), {"j": job_id, "c": capture}
    )
    return job_id


def test_schema_sql_matches_the_migrations() -> None:
    committed = (DB_DIR / "schema.sql").read_text(encoding="utf-8")
    assert committed == schema_sql(), "run: nvc-service schema-sql > db/schema.sql"


def test_application_role_is_not_a_superuser_and_cannot_change_the_schema(
    database_url: str,
) -> None:
    with engine_for(database_url).connect() as conn:
        role = conn.execute(
            text("SELECT rolsuper, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = user")
        ).one()
        assert tuple(role) == (False, False, False)
        with pytest.raises(DBAPIError, match="permission denied"):
            conn.execute(text("CREATE TABLE intruder (id integer)"))


def test_privileges_match_the_matrix(postgres) -> None:  # noqa: ANN001
    with engine_for(postgres.admin).connect() as conn:
        relations = conn.execute(
            text(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'v')"
            )
        ).scalars()
        assert set(relations) == set(PRIVILEGES), "add the new relation to PRIVILEGES"
        for relation, expected in PRIVILEGES.items():
            for role, allowed in zip(("app_read", "app_write"), expected):
                for letter, privilege in LETTERS.items():
                    granted = conn.execute(
                        text("SELECT has_table_privilege(:r, :t, :p)"),
                        {"r": role, "t": relation, "p": privilege},
                    ).scalar_one()
                    assert granted == (letter in allowed), f"{role} {privilege} {relation}"
        for function, expected in FUNCTIONS.items():
            for role, allowed in zip(("app_read", "app_write"), expected):
                granted = conn.execute(
                    text("SELECT has_function_privilege(:r, :f, 'EXECUTE')"),
                    {"r": role, "f": function},
                ).scalar_one()
                assert granted == allowed, f"{role} EXECUTE {function}"


def test_support_role_sees_e_mails_only_masked(postgres, database_url: str) -> None:  # noqa: ANN001
    with engine_for(database_url).begin() as conn:
        conn.execute(
            text("INSERT INTO erasure_requests (email, job_id) VALUES (:e, :j)"),
            {"e": "kirill@example.com", "j": "job_aaaaaaaaaaaa"},
        )
    with engine_for(postgres.support).connect() as conn:
        masked = conn.execute(text("SELECT email, state FROM erasure_requests_masked")).one()
        assert tuple(masked) == ("k***@e***.com", "open")
        with pytest.raises(DBAPIError, match="permission denied"):
            conn.execute(text("SELECT email FROM erasure_requests"))


def test_status_trigger_allows_only_the_job_life_cycle(database_url: str) -> None:
    engine = engine_for(database_url)
    with engine.begin() as conn:
        job = new_job(conn)
    with pytest.raises(DBAPIError, match="cannot change to success"), engine.begin() as conn:
        conn.execute(
            text("UPDATE jobs SET status = 'success', finished_at = now() WHERE id = :j"),
            {"j": job},
        )
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE jobs SET status = 'running', started_at = now(), attempts = 1 WHERE id = :j"
            ),
            {"j": job},
        )
        conn.execute(
            text(
                "UPDATE jobs SET status = 'fail', failure_code = 'no_zone', finished_at = now() "
                "WHERE id = :j"
            ),
            {"j": job},
        )
        history = conn.execute(
            text("SELECT from_status, to_status FROM job_events WHERE job_id = :j ORDER BY id"),
            {"j": job},
        ).all()
    assert [tuple(row) for row in history] == [
        (None, "queued"),
        ("queued", "running"),
        ("running", "fail"),
    ]
    # The capture was at fault: the same job cannot go back to the queue.
    with pytest.raises(DBAPIError, match="cannot change to queued"), engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE jobs SET status = 'queued', failure_code = NULL, finished_at = NULL "
                "WHERE id = :j"
            ),
            {"j": job},
        )
    with pytest.raises(DBAPIError, match="permission denied"), engine.begin() as conn:
        conn.execute(text("DELETE FROM job_events"))


def test_constraints_reject_inconsistent_rows(database_url: str) -> None:
    engine = engine_for(database_url)
    with engine.begin() as conn:
        job = new_job(conn)
    bad = [
        "UPDATE jobs SET status = 'running' WHERE id = :j",  # running without started_at
        "INSERT INTO owners (kind) VALUES ('device')",  # a phone without a key
        "INSERT INTO owners (kind, key_hash) VALUES ('reference', NULL), ('reference', NULL)",
        "INSERT INTO job_metrics (job_id, visual_triangles, collision_triangles, map_bytes, "
        "collision_bytes, zone_x_m, zone_z_m, height_m) VALUES (:j, 100, 200, 1, 1, 0.8, 0.8, 0)",
        "INSERT INTO erasure_requests (email, job_id) VALUES ('not an e-mail', :j)",
    ]
    for statement in bad:
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(statement), {"j": job})


def test_purge_keeps_recent_reference_and_unfinished_captures(database_url: str) -> None:
    engine = engine_for(database_url)
    with engine.begin() as conn:
        old = new_job(conn, job_id="job_000000000001")
        recent = new_job(conn, job_id="job_000000000002")
        reference = new_job(conn, kind="reference", job_id="job_000000000003")
        queued = new_job(conn, job_id="job_000000000004")
        for job in (old, recent, reference):
            conn.execute(
                text("UPDATE jobs SET status = 'running', started_at = now() WHERE id = :j"),
                {"j": job},
            )
            conn.execute(
                text("UPDATE jobs SET status = 'success', finished_at = now() WHERE id = :j"),
                {"j": job},
            )
        conn.execute(
            text(
                "INSERT INTO artifacts (job_id, kind, storage_key, size_bytes, sha256) "
                "VALUES (:j, 'map.glb', 'packages/' || :j || '/map.glb', 10, :s)"
            ),
            {"j": old, "s": "a" * 64},
        )
        conn.execute(
            text("UPDATE jobs SET last_opened_at = now() - interval '91 days' WHERE id <> :j"),
            {"j": recent},
        )
        removed = conn.execute(text("SELECT * FROM purge_expired(90)")).all()
        left = conn.execute(text("SELECT id FROM jobs ORDER BY id")).scalars().all()
    assert sorted(row.file_key for row in removed) == [
        f"captures/{old}.zip",
        f"packages/{old}/map.glb",
    ]
    assert left == [recent, reference, queued]


def test_purge_removes_reviewer_workspaces_after_seven_days(database_url: str) -> None:
    engine = engine_for(database_url)
    with engine.begin() as conn:
        old_guest = conn.execute(
            text(
                "INSERT INTO owners (kind, created_at) VALUES ('guest', now() - interval '8 days') "
                "RETURNING id"
            )
        ).scalar_one()
        new_guest = conn.execute(
            text("INSERT INTO owners (kind) VALUES ('guest') RETURNING id")
        ).scalar_one()
        for owner, key in ((old_guest, "old"), (new_guest, "new")):
            conn.execute(
                text(
                    "INSERT INTO captures (owner_id, sha256, size_bytes, depth_frames, "
                    "storage_key) VALUES (:o, :s, 10, 1, :k)"
                ),
                {"o": owner, "s": db.token_hash(key), "k": f"captures/{key}.zip"},
            )
        removed = conn.execute(text("SELECT * FROM purge_expired(90)")).all()
        left = conn.execute(text("SELECT id FROM owners WHERE kind = 'guest'")).scalars().all()
    assert [row.file_key for row in removed] == ["captures/old.zip"]
    assert left == [new_guest]


def test_erasure_request_deletes_the_capture_once(database_url: str) -> None:
    engine = engine_for(database_url)
    with engine.begin() as conn:
        job = new_job(conn)
        request = conn.execute(
            text("INSERT INTO erasure_requests (email, job_id) VALUES ('a@b.lt', :j) RETURNING id"),
            {"j": job},
        ).scalar_one()
        removed = conn.execute(text("SELECT * FROM erase_job_data(:r)"), {"r": request}).all()
        done = conn.execute(
            text("SELECT captures_deleted FROM erasure_requests WHERE id = :r"), {"r": request}
        ).scalar_one()
    assert [row.file_key for row in removed] == [f"captures/{job}.zip"] and done == 1
    with pytest.raises(DBAPIError, match="was done"), engine.begin() as conn:
        conn.execute(text("SELECT * FROM erase_job_data(:r)"), {"r": request})


def owner_of(conn, job: str) -> str:  # noqa: ANN001
    return conn.execute(
        text(
            "SELECT c.owner_id FROM jobs j JOIN captures c ON c.id = j.capture_id WHERE j.id = :j"
        ),
        {"j": job},
    ).scalar_one()


def test_a_phone_deletes_only_its_own_job_and_not_while_it_is_built(database_url: str) -> None:
    engine = engine_for(database_url)
    delete = text("SELECT * FROM delete_phone_job(:o, :j)")
    with engine.begin() as conn:
        job = new_job(conn)
        phone = owner_of(conn, job)
        other = owner_of(conn, new_job(conn, job_id="job_bbbbbbbbbbbb"))
        reviewer_job = new_job(conn, kind="guest", job_id="job_cccccccccccc")
        reviewer = owner_of(conn, reviewer_job)
        # Another phone, a reviewer and an unknown job: nothing is deleted, as if it did not exist.
        assert conn.execute(delete, {"o": other, "j": job}).all() == []
        assert conn.execute(delete, {"o": reviewer, "j": reviewer_job}).all() == []
        assert conn.execute(delete, {"o": phone, "j": "job_dddddddddddd"}).all() == []
        conn.execute(
            text("UPDATE jobs SET status = 'running', started_at = now() WHERE id = :j"), {"j": job}
        )
    with pytest.raises(DBAPIError, match="being built"), engine.begin() as conn:
        conn.execute(delete, {"o": phone, "j": job})
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE jobs SET status = 'queued', started_at = NULL WHERE id = :j"), {"j": job}
        )
        removed = conn.execute(delete, {"o": phone, "j": job}).all()
        left = conn.execute(text("SELECT id FROM jobs ORDER BY id")).scalars().all()
    assert [row.file_key for row in removed] == [f"captures/{job}.zip"]
    assert left == ["job_bbbbbbbbbbbb", "job_cccccccccccc"]


def test_demo_data_covers_every_status_and_reason(database_url: str) -> None:
    engine = engine_for(database_url)
    run_sql_file(engine, DB_DIR / "seed" / "demo.sql")
    run_sql_file(engine, DB_DIR / "seed" / "demo.sql")  # repeatable
    with engine.connect() as conn:
        statuses = conn.execute(text("SELECT DISTINCT status FROM jobs")).scalars().all()
        reasons = conn.execute(
            text("SELECT code FROM failure_reasons EXCEPT SELECT failure_code FROM jobs")
        ).scalars()
        unused = set(reasons)
        assert conn.execute(text("SELECT count(*) FROM captures")).scalar_one() == 25
        assert conn.execute(text("SELECT count(*) FROM erasure_requests")).scalar_one() == 3
    assert sorted(statuses) == sorted(db.JOB_STATUSES)
    # The service_error job of the demo is also requeued; every reason appears at least once.
    assert unused == set()


def test_tables_in_code_match_the_database(postgres) -> None:  # noqa: ANN001
    inspector = inspect(engine_for(postgres.admin))
    for table in db.metadata.sorted_tables:
        columns = [column["name"] for column in inspector.get_columns(table.name)]
        assert columns == [column.name for column in table.columns], table.name


def test_data_dictionary_in_docs_is_current(postgres) -> None:  # noqa: ANN001
    with engine_for(postgres.admin).connect() as conn:
        dictionary = data_dictionary(conn)
    docs = (REPO / "docs" / "database.md").read_text(encoding="utf-8")
    start = docs.index("<!-- dictionary:start -->") + len("<!-- dictionary:start -->\n")
    end = docs.index("<!-- dictionary:end -->")
    assert docs[start:end].strip() == dictionary.strip(), "run: nvc-service data-dictionary"


def test_migrations_go_down_and_up_again(postgres) -> None:  # noqa: ANN001
    from conftest import create_database

    create_database(postgres.server, "nvc_migrations")
    url = postgres.url("nvc_admin", "nvc_migrations")
    upgrade(url)
    downgrade(url, "base")
    upgrade(url)
    with engine_for(url).connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM failure_reasons")).scalar_one() == 10
