"""Owners: phones, the reference set and reviewer workspaces."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from nvc.service.db import OWNER_DEVICE, OWNER_REFERENCE
from nvc.service.models import Owner


class Owners:
    def __init__(self, db: Session) -> None:
        self.db = db

    def add(self, kind: str, moment: datetime, *, key_hash: str | None = None) -> str:
        owner = Owner(id=str(uuid.uuid4()), kind=kind, created_at=moment)
        if key_hash is not None:
            owner.key_hash = key_hash
        self.db.add(owner)
        self.db.flush()
        return owner.id

    def device_with_key(self, key_hash: str) -> str | None:
        return self.db.scalar(
            select(Owner.id).where(Owner.key_hash == key_hash, Owner.kind == OWNER_DEVICE)
        )

    def reference(self) -> str | None:
        return self.db.scalar(select(Owner.id).where(Owner.kind == OWNER_REFERENCE))

    def lock(self, owner_id: str) -> None:
        """Hold the owner row until the transaction ends: requests of one owner take turns."""
        self.db.execute(select(Owner.id).where(Owner.id == owner_id).with_for_update())
