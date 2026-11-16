"""``nvc-service``: run the API or the worker, and the service team's commands.

There is no admin panel; migrations, links, reference jobs, retention and erasure requests
are handled here.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
from pathlib import Path

from sqlalchemy import insert, select, text
from sqlalchemy.exc import DBAPIError

from nvc.service import access
from nvc.service.bundle import capture_info, missing_parts, zip_names
from nvc.service.db import (
    captures,
    connect,
    erasure_requests,
    erasure_requests_masked,
    jobs,
    new_job_id,
    now,
)
from nvc.service.settings import load_settings
from nvc.service.storage import LocalStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nvc-service", description="NVC Maps job service")
    commands = parser.add_subparsers(dest="command", required=True)
    api = commands.add_parser("api", help="Run the HTTP API")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", type=int, default=8000)
    commands.add_parser("worker", help="Run the build worker")
    commands.add_parser("openapi", help="Print the OpenAPI document (nvc-walk generates types)")
    login = commands.add_parser(
        "login-link", help="One-time browser link for a device (a new device without --key)"
    )
    login.add_argument("--key", help="Existing device key")
    commands.add_parser("test-link", help="Issue the test link; the previous one stops working")
    reference = commands.add_parser(
        "add-reference", help="Add a sample capture for reviewers (S1, N1, …) and build it"
    )
    reference.add_argument("bundle", type=Path)
    reference.add_argument("--label", required=True, help="Short name, e.g. 'S1 · Desk corner'")
    reference.add_argument("--note", help="What it shows and what to expect, for the reviewer")
    commands.add_parser("purge", help="Delete captures not opened for the retention period")
    commands.add_parser("migrate", help="Migrate the schema and load reference data (schema owner)")
    commands.add_parser("schema-sql", help="Print the DDL of all migrations (db/schema.sql)")
    commands.add_parser("data-dictionary", help="Print the data dictionary of the live database")
    commands.add_parser("seed-demo", help="Load the demo data of db/seed/demo.sql")
    erasure = commands.add_parser("erasure-add", help="Record an erasure request sent by e-mail")
    erasure.add_argument("--email", required=True)
    erasure.add_argument("--job", required=True)
    run = commands.add_parser("erasure-run", help="Carry out an erasure request")
    run.add_argument("request_id", type=int)
    commands.add_parser("erasure-list", help="List erasure requests with masked e-mails")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    settings = load_settings()

    if args.command == "api":
        import uvicorn

        from nvc.service.api import create_app
        from nvc.service.security import RedactLinkTokens

        config = uvicorn.Config(
            create_app(settings),
            host=args.host,
            port=args.port,
            proxy_headers=True,
            forwarded_allow_ips=settings.forwarded_allow_ips,
        )
        # uvicorn configures its loggers in Config(); the filter goes on afterwards.
        logging.getLogger("uvicorn.access").addFilter(RedactLinkTokens())
        uvicorn.Server(config).run()
        return 0

    if args.command == "openapi":
        import json
        from dataclasses import replace

        from nvc.service.api import create_app

        # The engine is created but never connects: no database is needed for the schema.
        app = create_app(replace(settings, database_url="postgresql://openapi@localhost/none"))
        print(json.dumps(app.openapi(), ensure_ascii=False, indent=2))
        return 0

    if args.command == "schema-sql":
        from nvc.service.migrate import schema_sql

        print(schema_sql(), end="")
        return 0

    if args.command == "migrate":
        from nvc.service.migrate import current_revision, upgrade

        upgrade(settings.database_url)
        with connect(settings.database_url).begin() as conn:
            print(f"schema at revision {current_revision(conn)}, reference data loaded")
        return 0

    engine = connect(settings.database_url)
    if args.command == "data-dictionary":
        from nvc.service.migrate import data_dictionary

        with engine.begin() as conn:
            print(data_dictionary(conn), end="")
        return 0

    if args.command == "seed-demo":
        from nvc.service.migrate import DB_DIR, run_sql_file

        run_sql_file(engine, DB_DIR / "seed" / "demo.sql")
        print("demo data loaded")
        return 0

    if args.command == "erasure-add":
        with engine.begin() as conn:
            request_id = conn.execute(
                insert(erasure_requests)
                .values(email=args.email.strip(), job_id=args.job.strip(), received_at=now())
                .returning(erasure_requests.c.id)
            ).scalar_one()
        print(f"erasure request {request_id}: answer within 30 days")
        return 0

    if args.command == "erasure-list":
        with engine.begin() as conn:
            rows = conn.execute(
                select(erasure_requests_masked).order_by(erasure_requests_masked.c.received_at)
            ).all()
        for row in rows:
            print(f"{row.id}\t{row.state}\t{row.email}\t{row.job_id}\tdue {row.due_at:%Y-%m-%d}")
        return 0

    if args.command == "worker":
        from nvc.service.worker import run_forever

        run_forever(settings, engine)
        return 0

    if args.command == "login-link":
        with engine.begin() as conn:
            if args.key:
                owner_id = access.owner_for_device_key(conn, args.key)
                if owner_id is None:
                    parser.error("unknown device key")
            else:
                owner_id, key = access.create_device(conn)
                print(f"device key: {key}")
            token = access.create_login_link(conn, owner_id, settings.login_link_ttl_sec)
        print(f"{settings.public_url}/auth/{token}")
        return 0

    if args.command == "test-link":
        with engine.begin() as conn:
            token = access.replace_test_link(conn)
        print(f"{settings.public_url}/t/{token}")
        return 0

    store = LocalStore(settings.storage_dir / "objects")
    if args.command == "add-reference":
        missing = missing_parts(zip_names(args.bundle))
        if missing:
            parser.error(f"bundle lacks: {', '.join(missing)}")
        sha = hashlib.sha256(args.bundle.read_bytes()).hexdigest()
        job_id = new_job_id()
        key = f"captures/{job_id}.zip"
        with engine.begin() as conn:
            owner_id = access.reference_owner(conn)
            same = captures.c.owner_id == owner_id, captures.c.sha256 == sha
            if conn.execute(select(captures.c.id).where(*same)).first():
                parser.error("this capture is already a reference job")
            store.put(key, args.bundle)
            moment = now()
            capture_id = conn.execute(
                insert(captures)
                .values(
                    owner_id=owner_id,
                    sha256=sha,
                    label=args.label,
                    note=args.note,
                    size_bytes=args.bundle.stat().st_size,
                    storage_key=key,
                    uploaded_at=moment,
                    **capture_info(args.bundle),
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
        print(job_id)
        return 0

    if args.command in ("purge", "erasure-run"):
        # The database decides what to delete and returns the object-store keys; the files
        # go after the commit, so a failed delete leaves files, never rows without files.
        try:
            with engine.begin() as conn:
                if args.command == "purge":
                    query = text("SELECT * FROM purge_expired(:days)")
                    rows = conn.execute(query, {"days": settings.retention_days}).all()
                else:
                    query = text("SELECT * FROM erase_job_data(:request)")
                    rows = conn.execute(query, {"request": args.request_id}).all()
        except DBAPIError as exc:
            parser.error(str(exc.orig).splitlines()[0])
        for row in rows:
            store.delete_prefix(row.file_key)
        removed = len({row.removed_capture for row in rows})
        print(f"deleted {removed} captures and {len(rows)} files")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
