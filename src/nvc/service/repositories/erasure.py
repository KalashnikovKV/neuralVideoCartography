"""Requests to erase the data of a job (GDPR art. 17)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from nvc.service.models import ErasureRequest, ErasureRequestMasked


class ErasureRequests:
    def __init__(self, db: Session) -> None:
        self.db = db

    def add(self, email: str, job_id: str, moment: datetime) -> int:
        request = ErasureRequest(email=email, job_id=job_id, received_at=moment)
        self.db.add(request)
        self.db.flush()
        return request.id

    def masked(self) -> list[ErasureRequestMasked]:
        """Every request with the e-mail masked, oldest first."""
        return list(
            self.db.scalars(select(ErasureRequestMasked).order_by(ErasureRequestMasked.received_at))
        )
