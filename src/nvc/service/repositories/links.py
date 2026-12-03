"""Links (one-time, test, guest, pairing) and the browser sessions opened through them."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import CompoundSelect, Select, and_, delete, exists, or_, select, update
from sqlalchemy.orm import Session

from nvc.service.db import LINK_GUEST, LINK_ONCE, LINK_PAIR, LINK_TEST
from nvc.service.models import BrowserSession, Link, Owner


class Links:
    def __init__(self, db: Session) -> None:
        self.db = db

    def add(
        self,
        token_hash: str,
        owner_id: str,
        kind: str,
        moment: datetime,
        *,
        expires_at: datetime | None = None,
    ) -> None:
        link = Link(token_hash=token_hash, owner_id=owner_id, kind=kind, created_at=moment)
        if expires_at is not None:
            link.expires_at = expires_at
        self.db.add(link)
        self.db.flush()

    def live(self, token_hash: str, kind: str) -> Link | None:
        """The link of that kind, unless it was revoked."""
        return self.db.scalar(
            select(Link).where(
                Link.token_hash == token_hash, Link.kind == kind, Link.revoked_at.is_(None)
            )
        )

    def spend(self, token_hash: str, moment: datetime) -> bool:
        """Mark a one-time link used; False if another request used it first."""
        result = self.db.execute(
            update(Link)
            .where(Link.token_hash == token_hash, Link.used_at.is_(None))
            .values(used_at=moment)
            .execution_options(synchronize_session=False)
        )
        return _rowcount(result) == 1

    def revoke_test_links(self, moment: datetime) -> None:
        self.db.execute(
            update(Link)
            .where(Link.kind == LINK_TEST, Link.revoked_at.is_(None))
            .values(revoked_at=moment)
            .execution_options(synchronize_session=False)
        )

    @staticmethod
    def live_test_and_guest_hashes() -> CompoundSelect:
        """The current test link and every reviewer workspace link, for ending their sessions."""
        test = select(Link.token_hash).where(Link.kind == LINK_TEST, Link.revoked_at.is_(None))
        guests = select(Link.token_hash).where(Link.kind == LINK_GUEST)
        return test.union(guests)

    def delete_spent(self, moment: datetime) -> int:
        """Links that can open nothing any more and that no session hangs on: one-time links
        used or expired, connections of computers whose sessions are gone, revoked test links."""
        unused = ~exists().where(BrowserSession.link_hash == Link.token_hash)
        spent = or_(
            and_(
                Link.kind == LINK_ONCE,
                or_(Link.used_at.is_not(None), Link.expires_at <= moment),
            ),
            Link.kind == LINK_PAIR,
            and_(Link.kind == LINK_TEST, Link.revoked_at.is_not(None)),
        )
        result = self.db.execute(
            delete(Link).where(spent, unused).execution_options(synchronize_session=False)
        )
        return _rowcount(result)

    @staticmethod
    def owned_by(owner_id: str) -> Select[Any]:
        return select(Link.token_hash).where(Link.owner_id == owner_id)


class BrowserSessions:
    def __init__(self, db: Session) -> None:
        self.db = db

    def add(
        self,
        token_hash: str,
        link_hash: str,
        moment: datetime,
        expires_at: datetime,
        *,
        browser: str | None = None,
    ) -> None:
        session = BrowserSession(
            token_hash=token_hash, link_hash=link_hash, created_at=moment, expires_at=expires_at
        )
        if browser is not None:
            session.browser = browser
        self.db.add(session)
        self.db.flush()

    def owner(self, token_hash: str, moment: datetime) -> tuple[str, str] | None:
        """(owner id, owner kind) of a live session; the owner is the owner of its link."""
        row = self.db.execute(
            select(Owner.id, Owner.kind)
            .select_from(BrowserSession)
            .join(Link, BrowserSession.link_hash == Link.token_hash)
            .join(Owner, Link.owner_id == Owner.id)
            .where(
                and_(BrowserSession.token_hash == token_hash, BrowserSession.expires_at > moment)
            )
        ).first()
        return (row.id, row.kind) if row else None

    def opened_before(self, token_hash: str, moment: datetime) -> bool:
        """Whether this session exists and was opened before ``moment``."""
        row = self.db.execute(
            select(BrowserSession.token_hash).where(
                and_(BrowserSession.token_hash == token_hash, BrowserSession.created_at < moment)
            )
        ).first()
        return row is not None

    def delete_expired(self, moment: datetime) -> int:
        result = self.db.execute(
            delete(BrowserSession)
            .where(BrowserSession.expires_at <= moment)
            .execution_options(synchronize_session=False)
        )
        return _rowcount(result)

    def end(self, token_hash: str) -> None:
        self.db.execute(
            delete(BrowserSession)
            .where(BrowserSession.token_hash == token_hash)
            .execution_options(synchronize_session=False)
        )

    def end_opened_by(self, link_hashes: Select[Any] | CompoundSelect) -> None:
        self.db.execute(
            delete(BrowserSession)
            .where(BrowserSession.link_hash.in_(link_hashes))
            .execution_options(synchronize_session=False)
        )

    def live_of(self, owner_id: str, moment: datetime) -> list[Any]:
        """Live sessions of an owner, newest first: id, browser, created_at, expires_at."""
        return list(
            self.db.execute(
                select(
                    BrowserSession.id,
                    BrowserSession.browser,
                    BrowserSession.created_at,
                    BrowserSession.expires_at,
                )
                .select_from(BrowserSession)
                .join(Link, BrowserSession.link_hash == Link.token_hash)
                .where(Link.owner_id == owner_id, BrowserSession.expires_at > moment)
                .order_by(BrowserSession.created_at.desc())
            ).all()
        )

    def end_one_of(self, owner_id: str, session_id: int) -> bool:
        """End one session of the owner; False if it is not theirs or already gone."""
        result = self.db.execute(
            delete(BrowserSession)
            .where(
                and_(
                    BrowserSession.id == session_id,
                    BrowserSession.link_hash.in_(Links.owned_by(owner_id)),
                )
            )
            .execution_options(synchronize_session=False)
        )
        return _rowcount(result) == 1


def _rowcount(result: Any) -> int:
    return int(result.rowcount)
