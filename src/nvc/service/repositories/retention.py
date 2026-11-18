"""What retention and erasure delete: decided by the database functions of the migrations."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


class Retention:
    """``purge_expired`` and ``erase_job_data`` delete the rows and return, per removed
    capture, the object-store keys of its files (``removed_capture``, ``file_key``)."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def purge_expired(self, retention_days: int) -> list[Any]:
        query = text("SELECT * FROM purge_expired(:days)")
        return list(self.db.execute(query, {"days": retention_days}).all())

    def erase(self, request_id: int) -> list[Any]:
        query = text("SELECT * FROM erase_job_data(:request)")
        return list(self.db.execute(query, {"request": request_id}).all())
