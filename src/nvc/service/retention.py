"""Deleting what the service promised to delete: expired captures and erasure requests.

The database decides what goes (``purge_expired``, ``erase_job_data``) and returns the
object-store keys; the files go after the commit, so a failed delete leaves files, never rows
without files. The worker runs the purge once a day; the CLI runs both on demand.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

from nvc.service.storage import LocalStore


@dataclass(frozen=True)
class Deleted:
    captures: int
    files: int


def purge_expired(engine: Engine, store: LocalStore, retention_days: int) -> Deleted:
    """Captures not opened for ``retention_days`` and reviewer workspaces past their week."""
    query = text("SELECT * FROM purge_expired(:days)")
    return _delete(engine, store, query, {"days": retention_days})


def erase_request(engine: Engine, store: LocalStore, request_id: int) -> Deleted:
    """Everything of the job named in an erasure request."""
    query = text("SELECT * FROM erase_job_data(:request)")
    return _delete(engine, store, query, {"request": request_id})


def _delete(engine: Engine, store: LocalStore, query: Any, params: dict[str, int]) -> Deleted:
    with engine.begin() as conn:
        rows = conn.execute(query, params).all()
    for row in rows:
        store.delete_prefix(row.file_key)
    return Deleted(captures=len({row.removed_capture for row in rows}), files=len(rows))
