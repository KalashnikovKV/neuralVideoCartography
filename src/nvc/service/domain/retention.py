"""Deleting what the service promised to delete: expired captures and erasure requests.

The database decides what goes and returns the object-store keys; the files go after the
commit, so a failed delete leaves files, never rows without files. The worker runs the purge
once a day; the CLI runs both on demand.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.engine import Engine

from nvc.service.repositories import units_of_work
from nvc.service.repositories.retention import Retention
from nvc.service.storage import LocalStore


@dataclass(frozen=True)
class Deleted:
    captures: int
    files: int


def purge_expired(engine: Engine, store: LocalStore, retention_days: int) -> Deleted:
    """Captures not opened for ``retention_days`` and reviewer workspaces past their week."""
    return _delete(engine, store, lambda retention: retention.purge_expired(retention_days))


def erase_request(engine: Engine, store: LocalStore, request_id: int) -> Deleted:
    """Everything of the job named in an erasure request."""
    return _delete(engine, store, lambda retention: retention.erase(request_id))


def _delete(
    engine: Engine, store: LocalStore, select_rows: Callable[[Retention], list[Any]]
) -> Deleted:
    with units_of_work(engine).begin() as db:
        rows = select_rows(Retention(db))
    for row in rows:
        store.delete_prefix(row.file_key)
    return Deleted(captures=len({row.removed_capture for row in rows}), files=len(rows))
