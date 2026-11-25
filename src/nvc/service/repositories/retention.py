"""What retention and erasure delete: decided by the database functions of the migrations."""

from __future__ import annotations

from typing import Any

from psycopg.errors import ObjectInUse
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session


class BeingBuilt(Exception):
    """The job is being built: the worker is writing its package."""


class Retention:
    """``purge_expired``, ``erase_job_data`` and ``delete_phone_job`` delete the rows and
    return, per removed capture, the object-store keys of its files (``removed_capture``,
    ``file_key``)."""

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
