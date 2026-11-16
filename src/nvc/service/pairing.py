"""Connecting a computer to the phone app: QR code or typed code, approved on the phone.

1. The login page asks for a pairing. The service makes three random secrets and keeps only
   their SHA-256: the browser secret goes into an httpOnly cookie, the scan secret into the QR
   code, the 8-character code under it. All three stop working after two minutes.
2. The phone app scans the QR code or the user types the code. The app shows which browser is
   asking and the user approves; the pairing now belongs to the phone's owner.
3. The browser keeps asking with its cookie. Once approved, that browser alone gets a session,
   once: the pairing is deleted and a link of kind ``pair`` records the connection.

Seeing the QR code or the code is not enough to sign in: the session goes only to the browser
that holds the cookie, and only after the phone owner approves on the phone.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

from sqlalchemy import and_, delete, insert, select, update
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from nvc.service.db import LINK_PAIR, links, new_token, now, pairings, sessions, token_hash

# 32 letters and digits without 0, O, 1 and I, so the code is easy to read and to type.
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
QR_PREFIX = "nvcmaps://pair?s="
# The browser asks every few seconds; after approval it has this long to take the session.
CLAIM_WINDOW = timedelta(minutes=5)
CLEANUP_AFTER = timedelta(minutes=10)

PENDING = "pending"
EXPIRED = "expired"


@dataclass(frozen=True)
class NewPairing:
    browser_secret: str
    qr: str
    code: str
    expires_at: datetime


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def show_code(code: str) -> str:
    """KQ7P4XHM -> KQ7P-4XHM, as the login page shows it."""
    return f"{code[:4]}-{code[4:]}"


def read_code(text: str) -> str | None:
    """What the user typed, without spaces and dashes, in capitals; None if it cannot be a code."""
    code = re.sub(r"[\s-]", "", text).upper()
    if len(code) != CODE_LENGTH or any(char not in CODE_ALPHABET for char in code):
        return None
    return code


def read_qr(text: str) -> str | None:
    """The scan secret from the QR text ``nvcmaps://pair?s=...``; None for any other QR code."""
    parts = urlsplit(text.strip())
    if parts.scheme != "nvcmaps" or parts.netloc != "pair":
        return None
    values = parse_qs(parts.query).get("s", [])
    secret = values[0] if len(values) == 1 else ""
    return secret if re.fullmatch(r"[A-Za-z0-9_-]{32,64}", secret) else None


_BROWSERS = (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"))
_SYSTEMS = (
    ("iPhone", "iOS"),
    ("iPad", "iPadOS"),
    ("Android", "Android"),
    ("Windows", "Windows"),
    ("CrOS", "ChromeOS"),
    ("Mac OS X", "macOS"),
    ("Linux", "Linux"),
)


def describe_browser(user_agent: str) -> str:
    """Chrome on macOS: what the phone shows before the user approves."""
    browser = next((name for mark, name in _BROWSERS if mark in user_agent), "")
    if not browser:
        browser = "Safari" if "Safari/" in user_agent and "Version/" in user_agent else "A browser"
    system = next((name for mark, name in _SYSTEMS if mark in user_agent), "")
    return f"{browser} on {system}" if system else browser


def start(conn: Connection, browser: str, ttl_sec: int) -> NewPairing:
    """A new pairing for the login page; expired ones are cleared on the way."""
    moment = now()
    conn.execute(delete(pairings).where(pairings.c.expires_at < moment - CLEANUP_AFTER))
    browser_secret, scan_secret = new_token(), new_token()
    expires_at = moment + timedelta(seconds=ttl_sec)
    for _ in range(5):  # a code may, very rarely, repeat a live one
        code = new_code()
        try:
            with conn.begin_nested():
                conn.execute(
                    insert(pairings).values(
                        browser_hash=token_hash(browser_secret),
                        scan_hash=token_hash(scan_secret),
                        code_hash=token_hash(code),
                        browser=browser[:80],
                        created_at=moment,
                        expires_at=expires_at,
                    )
                )
            return NewPairing(browser_secret, f"{QR_PREFIX}{scan_secret}", code, expires_at)
        except IntegrityError:
            continue
    raise RuntimeError("could not make a unique pairing code")


def find_waiting(conn: Connection, *, scan_secret: str = "", code: str = "") -> Any:
    """The pairing behind a scanned QR code or a typed code, if it still waits for approval."""
    if scan_secret:
        match = pairings.c.scan_hash == token_hash(scan_secret)
    elif code:
        match = pairings.c.code_hash == token_hash(code)
    else:
        return None
    return conn.execute(
        select(pairings.c.id, pairings.c.browser, pairings.c.created_at).where(
            match, pairings.c.approved_by.is_(None), pairings.c.expires_at > now()
        )
    ).first()


def approve(conn: Connection, pairing_id: str, owner_id: str) -> bool:
    """Give a waiting pairing to the phone's owner; False if it expired or was approved."""
    moment = now()
    result = conn.execute(
        update(pairings)
        .where(
            pairings.c.id == pairing_id,
            pairings.c.approved_by.is_(None),
            pairings.c.expires_at > moment,
        )
        .values(approved_by=owner_id, approved_at=moment)
    )
    return result.rowcount == 1


def claim(conn: Connection, browser_secret: str, session_ttl_sec: int) -> str:
    """For the browser that asked: PENDING, EXPIRED or, once approved, a new session token."""
    moment = now()
    browser_hash = token_hash(browser_secret)
    row = conn.execute(
        select(pairings).where(pairings.c.browser_hash == browser_hash).with_for_update()
    ).first()
    if row is None:
        return EXPIRED
    if row.approved_by is None:
        return PENDING if row.expires_at > moment else EXPIRED
    conn.execute(delete(pairings).where(pairings.c.id == row.id))
    if row.approved_at < moment - CLAIM_WINDOW:
        return EXPIRED
    conn.execute(
        insert(links).values(
            token_hash=browser_hash, owner_id=row.approved_by, kind=LINK_PAIR, created_at=moment
        )
    )
    session = new_token()
    conn.execute(
        insert(sessions).values(
            token_hash=token_hash(session),
            link_hash=browser_hash,
            created_at=moment,
            expires_at=moment + timedelta(seconds=session_ttl_sec),
            browser=row.browser,
        )
    )
    return session


def connected(conn: Connection, owner_id: str) -> list[Any]:
    """Live browser sessions of an owner, newest first, for the phone's list of computers."""
    return list(
        conn.execute(
            select(sessions.c.id, sessions.c.browser, sessions.c.created_at, sessions.c.expires_at)
            .select_from(sessions.join(links, sessions.c.link_hash == links.c.token_hash))
            .where(links.c.owner_id == owner_id, sessions.c.expires_at > now())
            .order_by(sessions.c.created_at.desc())
        ).all()
    )


def disconnect(conn: Connection, owner_id: str, session_id: int) -> bool:
    """End one of the owner's browser sessions; False if it is not theirs or already gone."""
    own_links = select(links.c.token_hash).where(links.c.owner_id == owner_id)
    result = conn.execute(
        delete(sessions).where(
            and_(sessions.c.id == session_id, sessions.c.link_hash.in_(own_links))
        )
    )
    return result.rowcount == 1
