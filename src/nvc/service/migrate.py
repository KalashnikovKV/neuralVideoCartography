"""Schema versions and seed scripts of the job service database (``db/`` in the repository).

``upgrade`` runs the Alembic migrations as the schema owner and then the reference data;
``schema_sql`` joins the migrations into the DDL script ``db/schema.sql``;
``data_dictionary`` describes every table and column from the live catalog and comments.
"""

from __future__ import annotations

import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Connection, Engine

from nvc.service.db import engine_url, run_script
from nvc.service.settings import REPO_ROOT

DB_DIR = Path(os.environ.get("NVC_DB_DIR", str(REPO_ROOT / "db")))


def alembic_config(database_url: str = "") -> Config:
    config = Config(str(DB_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(DB_DIR / "migrations"))
    if database_url:
        # ConfigParser treats % as interpolation; a password may contain it.
        config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return config


def run_sql_file(engine: Engine, path: Path) -> None:
    """Run a script of plain SQL statements in one transaction."""
    with engine.begin() as conn:
        run_script(conn, path.read_text(encoding="utf-8"))


def upgrade(database_url: str, revision: str = "head") -> None:
    """Migrate the schema, then load the reference data (safe to repeat)."""
    command.upgrade(alembic_config(database_url), revision)
    if revision == "head":
        engine = create_engine(engine_url(database_url), poolclass=pool.NullPool)
        try:
            run_sql_file(engine, DB_DIR / "seed" / "reference.sql")
        finally:
            engine.dispose()


def downgrade(database_url: str, revision: str) -> None:
    command.downgrade(alembic_config(database_url), revision)


def current_revision(conn: Connection) -> str | None:
    return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()


def schema_sql() -> str:
    """The DDL of all migrations in order, as committed to ``db/schema.sql``."""
    script = ScriptDirectory.from_config(alembic_config())
    parts = [
        "-- DDL of the NVC Maps job service database (PostgreSQL 17).",
        "-- Generated from db/migrations by `nvc-service schema-sql`; do not edit by hand.",
        "-- Roles are created by db/init/01-roles.sh; reference data by db/seed/reference.sql.",
    ]
    for revision in reversed(list(script.walk_revisions())):
        module = revision.module
        parts.append(f"\n-- Migration {revision.revision}: {revision.doc}")
        parts.append(module.UPGRADE.strip("\n"))
    return "\n".join(parts) + "\n"


DICTIONARY_QUERY = text(
    """
    SELECT
        c.relname AS table_name,
        c.relkind AS kind,
        obj_description(c.oid, 'pg_class') AS table_comment,
        a.attname AS column_name,
        format_type(a.atttypid, a.atttypmod) AS data_type,
        a.attnotnull AS not_null,
        pg_get_expr(d.adbin, d.adrelid) AS default_value,
        col_description(c.oid, a.attnum) AS column_comment,
        a.attidentity <> '' AS is_identity
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
    LEFT JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'v') AND c.relname <> 'alembic_version'
    ORDER BY c.relkind, c.oid, a.attnum
    """
)

KEYS_QUERY = text(
    """
    SELECT
        c.conrelid::regclass::text AS table_name,
        c.contype AS kind,
        a.attname AS column_name,
        c.confrelid::regclass::text AS ref_table
    FROM pg_constraint c
    JOIN pg_namespace n ON n.oid = c.connamespace
    JOIN unnest(c.conkey) AS k(attnum) ON true
    JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum
    WHERE n.nspname = 'public' AND c.contype IN ('p', 'f', 'u')
    """
)

CHECKS_QUERY = text(
    """
    SELECT c.conrelid::regclass::text AS table_name, pg_get_constraintdef(c.oid) AS definition
    FROM pg_constraint c
    JOIN pg_namespace n ON n.oid = c.connamespace
    WHERE n.nspname = 'public' AND c.contype = 'c'
    ORDER BY c.conrelid, c.conname
    """
)


def _cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def data_dictionary(conn: Connection) -> str:
    """Markdown data dictionary built from the migrated database and its COMMENTs."""
    keys: dict[tuple[str, str], list[str]] = {}
    for row in conn.execute(KEYS_QUERY):
        label = {"p": "PK", "u": "UQ"}.get(row.kind) or f"FK → {row.ref_table}"
        keys.setdefault((row.table_name, row.column_name), []).append(label)
    checks: dict[str, list[str]] = {}
    for row in conn.execute(CHECKS_QUERY):
        checks.setdefault(row.table_name, []).append(row.definition)

    lines: list[str] = []
    current: str | None = None
    for row in conn.execute(DICTIONARY_QUERY):
        table: str = row.table_name
        if table != current:
            if current is not None:
                lines.extend(_checks_block(checks.get(current, [])))
            current = table
            kind = "View" if row.kind == "v" else "Table"
            lines += ["", f"### {kind} `{table}`", "", _cell(row.table_comment or ""), ""]
            lines += ["| Column | Type | Null | Keys | Default | Description |"]
            lines += ["|--------|------|------|------|---------|-------------|"]
        default = "identity" if row.is_identity else (row.default_value or "")
        column_keys = sorted(keys.get((table, row.column_name), []))
        lines.append(
            f"| `{row.column_name}` | {row.data_type} | {'no' if row.not_null else 'yes'} "
            f"| {', '.join(column_keys)} "
            f"| {_cell(default)} | {_cell(row.column_comment or '')} |"
        )
    if current is not None:
        lines.extend(_checks_block(checks.get(current, [])))
    return "\n".join(lines).strip() + "\n"


def _checks_block(definitions: list[str]) -> list[str]:
    if not definitions:
        return []
    return ["", "Checks:", ""] + [f"- `{_cell(item)}`" for item in definitions]
