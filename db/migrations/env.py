"""Alembic environment: runs the SQL migrations in db/migrations/versions online.

Each migration holds plain PostgreSQL in UPGRADE and DOWNGRADE; db/schema.sql is the
UPGRADE parts in order (`nvc-service schema-sql`), so offline mode is not used.
"""

from __future__ import annotations

import os

from alembic import context
from sqlalchemy import create_engine, pool

from nvc.service.db import engine_url

url = context.config.get_main_option("sqlalchemy.url") or os.environ.get("NVC_DATABASE_URL", "")
if context.is_offline_mode():
    raise SystemExit("Offline mode is not used: `nvc-service schema-sql` prints the DDL.")
engine = create_engine(engine_url(url), poolclass=pool.NullPool)
with engine.connect() as connection:
    context.configure(connection=connection, transaction_per_migration=True)
    with context.begin_transaction():
        context.run_migrations()
