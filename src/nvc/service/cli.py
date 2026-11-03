"""``nvc-service``: run the API or the worker, and the service team's commands.

There is no admin panel; links, reference jobs and retention are handled here.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
from datetime import timedelta
from pathlib import Path

from sqlalchemy import delete, insert, select

from nvc.service import access
from nvc.service.bundle import missing_parts, zip_names
from nvc.service.db import connect, jobs, new_job_id, now, owners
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
    reference = commands.add_parser("add-reference", help="Queue a reference capture (S1, N1, …)")
    reference.add_argument("bundle", type=Path)
    reference.add_argument("--label", required=True)
    commands.add_parser("purge", help="Delete jobs not opened for the retention period")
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

        app = create_app(replace(settings, database_url="sqlite://"))
        print(json.dumps(app.openapi(), ensure_ascii=False, indent=2))
        return 0

    engine = connect(settings.database_url)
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
        with engine.begin() as conn:
            owner_id = access.reference_owner(conn)
            if conn.execute(
                select(jobs.c.id).where(jobs.c.owner_id == owner_id, jobs.c.capture_sha256 == sha)
            ).first():
                parser.error("this capture is already a reference job")
            store.put(f"captures/{job_id}.zip", args.bundle)
            moment = now()
            conn.execute(
                insert(jobs).values(
                    id=job_id,
                    owner_id=owner_id,
                    capture_sha256=sha,
                    label=args.label,
                    status="queued",
                    created_at=moment,
                    last_opened_at=moment,
                )
            )
        print(job_id)
        return 0

    if args.command == "purge":
        cutoff = now() - timedelta(days=settings.retention_days)
        with engine.begin() as conn:
            reference = select(owners.c.id).where(owners.c.kind == "reference")
            old = conn.execute(
                select(jobs.c.id).where(
                    jobs.c.last_opened_at < cutoff, jobs.c.owner_id.not_in(reference)
                )
            ).all()
            for row in old:
                store.delete_prefix(f"captures/{row.id}.zip")
                store.delete_prefix(f"packages/{row.id}")
            conn.execute(delete(jobs).where(jobs.c.id.in_([row.id for row in old])))
        print(f"deleted {len(old)} jobs")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
