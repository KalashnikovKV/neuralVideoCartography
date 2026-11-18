"""Computers waiting for the phone to approve them."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nvc.service.models import Pairing


class Pairings:
    def __init__(self, db: Session) -> None:
        self.db = db

    def delete_expired(self, before: datetime) -> None:
        self.db.execute(
            delete(Pairing)
            .where(Pairing.expires_at < before)
            .execution_options(synchronize_session=False)
        )

    def add(self, **values: Any) -> bool:
        """Insert a pairing in a savepoint; False if its code repeats a live one."""
        try:
            with self.db.begin_nested():
                self.db.add(Pairing(**values))
                self.db.flush()
        except IntegrityError:
            return False
        return True

    def waiting(self, moment: datetime, *, scan_hash: str = "", code_hash: str = "") -> Any:
        """id, browser and created_at of a pairing that still waits, found by QR or by code."""
        if scan_hash:
            match = Pairing.scan_hash == scan_hash
        elif code_hash:
            match = Pairing.code_hash == code_hash
        else:
            return None
        return self.db.execute(
            select(Pairing.id, Pairing.browser, Pairing.created_at).where(
                match, Pairing.approved_by.is_(None), Pairing.expires_at > moment
            )
        ).first()

    def approve(self, pairing_id: str, owner_id: str, moment: datetime) -> bool:
        """False if it expired or was approved in the meantime."""
        result = self.db.execute(
            update(Pairing)
            .where(
                Pairing.id == pairing_id,
                Pairing.approved_by.is_(None),
                Pairing.expires_at > moment,
            )
            .values(approved_by=owner_id, approved_at=moment)
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount) == 1  # type: ignore[attr-defined]

    def lock_for_browser(self, browser_hash: str) -> Pairing | None:
        """The pairing of this browser, locked: two claims of one browser take turns."""
        return self.db.scalar(
            select(Pairing).where(Pairing.browser_hash == browser_hash).with_for_update()
        )

    def delete(self, pairing_id: str) -> None:
        self.db.execute(
            delete(Pairing)
            .where(Pairing.id == pairing_id)
            .execution_options(synchronize_session=False)
        )
