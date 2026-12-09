"""What retention and erasure delete: decided by the database functions of the migrations."""

from __future__ import annotations

from typing import Any

from psycopg.errors import ObjectInUse
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from nvc.service.db import OWNER_REFERENCE
from nvc.service.repositories.jobs import RUNNING


class BeingBuilt(Exception):
    """The job is being built: the worker is writing its package."""


class SampleMap(Exception):
    """The job is a sample capture shown to the reviewers."""


class Retention:
    """``purge_expired``, ``erase_job_data``, ``delete_phone_job`` and ``delete_captures``
    delete the rows and return, per removed capture, the object-store keys of its files
    (``removed_capture``, ``file_key``)."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def purge_expired(self, retention_days: int) -> list[Any]:
        query = text("SELECT * FROM purge_expired(:days)")
        return list(self.db.execute(query, {"days": retention_days}).all())

    def erase(self, request_id: int) -> list[Any]:
        query = text("SELECT * FROM erase_job_data(:request)")
        return list(self.db.execute(query, {"request": request_id}).all())

    def delete_phone_job(self, owner_id: str, job_id: str) -> list[Any]:
        """The phone's job with its capture; no rows when the phone has no such job.

        Raises BeingBuilt for a job being built; the transaction is then aborted.
        """
        query = text("SELECT * FROM delete_phone_job(CAST(:owner AS uuid), :job)")
        try:
            return list(self.db.execute(query, {"owner": owner_id, "job": job_id}).all())
        except DBAPIError as exc:
            if isinstance(exc.orig, ObjectInUse):
                raise BeingBuilt(job_id) from exc
            raise

    def delete_job(self, job_id: str, *, samples: bool = False) -> list[Any]:
        """Any owner's job with its capture, for the service team; no rows when there is no
        such job.

        Raises SampleMap for a sample capture of the reviewers unless ``samples``, and
        BeingBuilt for a job being built; nothing is deleted then.
        """
        found = self.db.execute(
            text(
                "SELECT j.capture_id, o.kind FROM jobs j"
                " JOIN captures c ON c.id = j.capture_id"
                " JOIN owners o ON o.id = c.owner_id"
                " WHERE j.id = :job"
            ),
            {"job": job_id},
        ).one_or_none()
        if found is None:
            return []
        if found.kind == OWNER_REFERENCE and not samples:
            raise SampleMap(job_id)
        # As in delete_phone_job: the worker takes a job by updating its row, so with the rows
        # locked it waits for this transaction, and a job it took first is seen as running.
        statuses = self.db.scalars(
            text("SELECT status FROM jobs WHERE capture_id = :capture FOR UPDATE"),
            {"capture": found.capture_id},
        ).all()
        if RUNNING in statuses:
            raise BeingBuilt(job_id)
        query = text("SELECT * FROM delete_captures(ARRAY[CAST(:capture AS bigint)])")
        return list(self.db.execute(query, {"capture": found.capture_id}).all())
