"""``nvc-service``: run the API or the worker, and the service team's commands.

There is no admin panel; migrations, links, reference jobs, retention, erasure requests and
deleting a map on request are handled here.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from nvc.checksum import sha256_file
from nvc.service.bundle import read_bundle
from nvc.service.cache import JobLists, cache_for
from nvc.service.db import connect, new_job_id, now
from nvc.service.domain import access
from nvc.service.logs import configure_logging
from nvc.service.queue import job_queue
from nvc.service.repositories import ErasureRequests, Jobs, units_of_work
from nvc.service.settings import load_settings
from nvc.service.storage import LocalStore

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nvc-service", description="NVC Maps job service")
    commands = parser.add_subparsers(dest="command", required=True)
    api = commands.add_parser("api", help="Run the HTTP API")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", type=int, default=8000)
    commands.add_parser("worker", help="Run the build worker")
    commands.add_parser("openapi", help="Print the OpenAPI document (nvc-walk generates types)")
    commands.add_parser(
        "api-docs", help="Write docs/api/reference: openapi.json and endpoints.md from the code"
    )
    login = commands.add_parser(
        "login-link", help="One-time browser link for a device (a new device without --key)"
    )
    login.add_argument(
        "--key", help="Existing device key, written as --key=KEY: a key may start with '-'"
    )
    commands.add_parser("test-link", help="Issue the test link; the previous one stops working")
    reference = commands.add_parser(
        "add-reference", help="Add a sample capture for reviewers (S1, N1, …) and build it"
    )
    reference.add_argument("bundle", type=Path)
    reference.add_argument("--label", required=True, help="Short name, e.g. 'S1 · Desk corner'")
    reference.add_argument("--note", help="What it shows and what to expect, for the reviewer")
    commands.add_parser("purge", help="Delete captures not opened for the retention period")
    delete = commands.add_parser(
        "delete-map", help="Delete maps with their captures and files, whoever sent them"
    )
    delete.add_argument("job_ids", nargs="+", metavar="job_id", help="As in /maps/<job_id>")
    delete.add_argument(
        "--reference", action="store_true", help="Also delete sample maps of the reviewers"
    )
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

    configure_logging()
    settings = load_settings()

    if args.command == "api":
        import uvicorn

        from nvc.service.api import create_app

        config = uvicorn.Config(
            create_app(settings),
            host=args.host,
            port=args.port,
            proxy_headers=True,
            forwarded_allow_ips=settings.forwarded_allow_ips,
            # JSON logs from the root logger; the request line comes from RequestContext,
            # which also keeps link tokens out of it.
            log_config=None,
            access_log=False,
        )
        uvicorn.Server(config).run()
        return 0

    if args.command == "openapi":
        from nvc.service.apidoc import document, spec_text

        print(spec_text(document()), end="")
        return 0

    if args.command == "api-docs":
        from nvc.service.apidoc import write

        for path in write(Path.cwd()):
            print(path)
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

        # The demo rows carry fixed device keys and a live session: never on a real address.
        if urlsplit(settings.public_url).hostname not in LOCAL_HOSTS:
            parser.error(f"seed-demo runs only on a local stack, not on {settings.public_url}")
        run_sql_file(engine, DB_DIR / "seed" / "demo.sql")
        print("demo data loaded")
        return 0

    units = units_of_work(engine)
    if args.command == "erasure-add":
        with units.begin() as db:
            request_id = ErasureRequests(db).add(args.email.strip(), args.job.strip(), now())
        print(f"erasure request {request_id}: answer within 30 days")
        return 0

    if args.command == "erasure-list":
        with units.begin() as db:
            rows = ErasureRequests(db).masked()
        for row in rows:
            print(f"{row.id}\t{row.state}\t{row.email}\t{row.job_id}\tdue {row.due_at:%Y-%m-%d}")
        return 0

    if args.command == "worker":
        from nvc.service.worker import run_forever

        run_forever(settings, engine)
        return 0

    if args.command == "login-link":
        with units.begin() as db:
            if args.key:
                owner_id = access.owner_for_device_key(db, args.key)
                if owner_id is None:
                    parser.error("unknown device key")
            else:
                owner_id, key = access.create_device(db)
                print(f"device key: {key}")
            token = access.create_login_link(db, owner_id, settings.login_link_ttl_sec)
        print(f"{settings.public_url}/auth/{token}")
        return 0

    if args.command == "test-link":
        with units.begin() as db:
            token = access.replace_test_link(db)
        print(f"{settings.public_url}/t/{token}")
        return 0

    store = LocalStore(settings.storage_dir / "objects")
    if args.command == "add-reference":
        contents = read_bundle(args.bundle)
        if contents.missing:
            parser.error(f"bundle lacks: {', '.join(contents.missing)}")
        sha = sha256_file(args.bundle)
        with units.begin() as db:
            owner_id = access.reference_owner(db)
            if Jobs(db).has_capture(owner_id, sha):
                parser.error("this capture is already a reference job")
        job_id = new_job_id()
        key = f"captures/{job_id}.zip"
        # Copied with no transaction open; the row that points at the copy comes after it.
        store.put(key, args.bundle)
        moment = now()
        try:
            with units.begin() as db:
                Jobs(db).add(
                    job_id,
                    moment,
                    owner_id=owner_id,
                    sha256=sha,
                    label=args.label,
                    note=args.note,
                    size_bytes=args.bundle.stat().st_size,
                    storage_key=key,
                    uploaded_at=moment,
                    **contents.info,
                )
        except Exception:
            store.delete_prefix(key)
            raise
        job_queue(settings.rabbitmq_url).publish(job_id)
        print(job_id)
        return 0

    if args.command == "delete-map":
        gone, refused = _delete_maps(engine, store, args.job_ids, samples=args.reference)
        if gone:
            # Whose maps they were does not matter here: every list is read again.
            JobLists(cache_for(settings.redis_url)).changed_everywhere()
        return 1 if refused else 0

    if args.command in ("purge", "erasure-run"):
        from nvc.service.domain.retention import erase_request, purge_expired

        try:
            if args.command == "purge":
                deleted = purge_expired(engine, store, settings.retention_days)
            else:
                deleted = erase_request(engine, store, args.request_id)
        except DBAPIError as exc:
            parser.error(str(exc.orig).splitlines()[0])
        if deleted.captures:
            JobLists(cache_for(settings.redis_url)).changed_everywhere()
        print(f"deleted {deleted.captures} captures and {deleted.files} files")
        return 0

    return 1


def _delete_maps(
    engine: Engine, store: LocalStore, job_ids: list[str], *, samples: bool
) -> tuple[int, int]:
    """Deletes the maps one by one and says what became of each: (deleted, refused)."""
    from nvc.service.domain.retention import delete_map
    from nvc.service.repositories.retention import BeingBuilt, SampleMap

    gone = refused = 0
    for job_id in job_ids:
        try:
            deleted = delete_map(engine, store, job_id, samples=samples)
        except SampleMap:
            problem = "a sample map of the reviewers; add --reference to delete it"
        except BeingBuilt:
            problem = "being built; delete it when the build ends"
        else:
            if deleted.captures:
                print(f"{job_id}: deleted with its capture, {deleted.files} files")
                gone += 1
                continue
            problem = "no such map"
        print(f"{job_id}: {problem}", file=sys.stderr)
        refused += 1
    return gone, refused


if __name__ == "__main__":
    raise SystemExit(main())
