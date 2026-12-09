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

from nvc.service.db import now
from nvc.service.domain.pairing import CLEANUP_AFTER
from nvc.service.repositories import BrowserSessions, Links, Pairings, units_of_work
from nvc.service.repositories.retention import Retention
from nvc.service.storage import LocalStore


@dataclass(frozen=True)
class Deleted:
    captures: int
    files: int


def purge_expired(engine: Engine, store: LocalStore, retention_days: int) -> Deleted:
    """Captures not opened for ``retention_days`` and reviewer workspaces past their week."""
    return _delete(engine, store, lambda retention: retention.purge_expired(retention_days))


@dataclass(frozen=True)
class Forgotten:
    sessions: int
    links: int


def forget_expired_access(engine: Engine) -> Forgotten:
    """Sessions past their end, links that can open nothing any more, pairings long expired.

    None of them lets anyone in, but each holds a browser label and a time: they are kept no
    longer than they work.
    """
    moment = now()
    with units_of_work(engine).begin() as db:
        sessions = BrowserSessions(db).delete_expired(moment)
        links = Links(db).delete_spent(moment)
        # An approved code can still be taken for a while after it expires: keep a margin.
        Pairings(db).delete_expired(moment - CLEANUP_AFTER)
    return Forgotten(sessions=sessions, links=links)


def erase_request(engine: Engine, store: LocalStore, request_id: int) -> Deleted:
    """Everything of the job named in an erasure request."""
    return _delete(engine, store, lambda retention: retention.erase(request_id))


def delete_map(engine: Engine, store: LocalStore, job_id: str, *, samples: bool = False) -> Deleted:
    """A map the service team names, whoever sent it: the job, its capture and every file,
    as when its phone deletes it. No captures deleted when there is no such map.

    Raises SampleMap for a sample capture of the reviewers unless ``samples``, and BeingBuilt
    while the map is being built.
    """
    deleted = _delete(
        engine, store, lambda retention: retention.delete_job(job_id, samples=samples)
    )
    if deleted.captures:
        # The rows name the files; their folder goes too, as when the phone deletes the map.
        store.delete_prefix(f"packages/{job_id}")
    return deleted


def _delete(
    engine: Engine, store: LocalStore, select_rows: Callable[[Retention], list[Any]]
) -> Deleted:
    with units_of_work(engine).begin() as db:
        rows = select_rows(Retention(db))
    for row in rows:
        store.delete_prefix(row.file_key)
    return Deleted(captures=len({row.removed_capture for row in rows}), files=len(rows))
