"""Device keys, one-time and test links, reviewer workspaces, browser sessions."""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import and_, delete, insert, select, update
from sqlalchemy.engine import Connection

from nvc.service.db import (
    LINK_GUEST,
    LINK_ONCE,
    LINK_TEST,
    OWNER_DEVICE,
    OWNER_GUEST,
    OWNER_REFERENCE,
    links,
    new_token,
    now,
    owners,
    sessions,
    token_hash,
)


def create_device(conn: Connection) -> tuple[str, str]:
    """Register a phone. Returns (owner id, device key); the key is shown once."""
    key = new_token()
    owner_id = str(uuid.uuid4())
    conn.execute(
        insert(owners).values(
            id=owner_id, kind=OWNER_DEVICE, key_hash=token_hash(key), created_at=now()
        )
    )
    return owner_id, key


def owner_for_device_key(conn: Connection, key: str) -> str | None:
    row = conn.execute(
        select(owners.c.id).where(
            owners.c.key_hash == token_hash(key), owners.c.kind == OWNER_DEVICE
        )
    ).first()
    return row.id if row else None


def reference_owner(conn: Connection) -> str:
    row = conn.execute(select(owners.c.id).where(owners.c.kind == OWNER_REFERENCE)).first()
    if row:
        return row.id
    owner_id = str(uuid.uuid4())
    conn.execute(insert(owners).values(id=owner_id, kind=OWNER_REFERENCE, created_at=now()))
    return owner_id


def create_login_link(conn: Connection, owner_id: str, ttl_sec: int) -> str:
    token = new_token()
    moment = now()
    conn.execute(
        insert(links).values(
            token_hash=token_hash(token),
            owner_id=owner_id,
            kind=LINK_ONCE,
            created_at=moment,
            expires_at=moment + timedelta(seconds=ttl_sec),
        )
    )
    return token


def replace_test_link(conn: Connection) -> str:
    """Issue a new test link; the old one and every reviewer session stop working.

    Reviewer workspaces keep their uploads until retention removes them (7 days).
    """
    moment = now()
    old = select(links.c.token_hash).where(links.c.kind == LINK_TEST, links.c.revoked_at.is_(None))
    guests = select(links.c.token_hash).where(links.c.kind == LINK_GUEST)
    conn.execute(delete(sessions).where(sessions.c.link_hash.in_(old.union(guests))))
    conn.execute(
        update(links)
        .where(links.c.kind == LINK_TEST, links.c.revoked_at.is_(None))
        .values(revoked_at=moment)
    )
    token = new_token()
    conn.execute(
        insert(links).values(
            token_hash=token_hash(token),
            owner_id=reference_owner(conn),
            kind=LINK_TEST,
            created_at=moment,
        )
    )
    return token


def open_link(conn: Connection, token: str, kind: str, session_ttl_sec: int) -> str | None:
    """Trade a link for a session token, or None when the link is spent, expired or revoked."""
    moment = now()
    hashed = token_hash(token)
    row = conn.execute(
        select(links).where(
            links.c.token_hash == hashed, links.c.kind == kind, links.c.revoked_at.is_(None)
        )
    ).first()
    if row is None:
        return None
    if kind == LINK_ONCE:
        if row.used_at is not None or row.expires_at <= moment:
            return None
        spent = conn.execute(
            update(links)
            .where(links.c.token_hash == hashed, links.c.used_at.is_(None))
            .values(used_at=moment)
        )
        if spent.rowcount != 1:
            return None
    session = new_token()
    conn.execute(
        insert(sessions).values(
            token_hash=token_hash(session),
            link_hash=hashed,
            created_at=moment,
            expires_at=moment + timedelta(seconds=session_ttl_sec),
        )
    )
    return session


def session_owner(conn: Connection, session: str) -> tuple[str, str] | None:
    """(owner id, owner kind) for a live session; the owner is the owner of its link."""
    row = conn.execute(
        select(owners.c.id, owners.c.kind)
        .select_from(
            sessions.join(links, sessions.c.link_hash == links.c.token_hash).join(
                owners, links.c.owner_id == owners.c.id
            )
        )
        .where(and_(sessions.c.token_hash == token_hash(session), sessions.c.expires_at > now()))
    ).first()
    return (row.id, row.kind) if row else None


def end_session(conn: Connection, session: str) -> None:
    """Sign a browser out: the session row goes, the link that opened it stays spent."""
    conn.execute(delete(sessions).where(sessions.c.token_hash == token_hash(session)))


def open_reviewer_workspace(
    conn: Connection, test_token: str, session_ttl_sec: int, browser: str
) -> str | None:
    """Trade the test link for a fresh guest workspace and its session, or None if it is revoked.

    Each reviewer sees the sample maps and only their own uploads, never another reviewer's.
    """
    moment = now()
    valid = conn.execute(
        select(links.c.token_hash).where(
            links.c.token_hash == token_hash(test_token),
            links.c.kind == LINK_TEST,
            links.c.revoked_at.is_(None),
        )
    ).first()
    if valid is None:
        return None
    guest_id = str(uuid.uuid4())
    conn.execute(insert(owners).values(id=guest_id, kind=OWNER_GUEST, created_at=moment))
    link_hash = token_hash(new_token())
    conn.execute(
        insert(links).values(
            token_hash=link_hash, owner_id=guest_id, kind=LINK_GUEST, created_at=moment
        )
    )
    session = new_token()
    conn.execute(
        insert(sessions).values(
            token_hash=token_hash(session),
            link_hash=link_hash,
            created_at=moment,
            expires_at=moment + timedelta(seconds=session_ttl_sec),
            browser=browser[:80],
        )
    )
    return session
