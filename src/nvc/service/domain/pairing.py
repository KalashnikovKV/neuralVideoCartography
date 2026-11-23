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

The functions work inside a unit of work the caller opened; ``PairingService`` gives the API
each step as one unit of work of its own.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

from sqlalchemy.orm import Session

from nvc.service.db import LINK_PAIR, new_token, now, token_hash
from nvc.service.domain.errors import Invalid, NotFound
from nvc.service.repositories import BrowserSessions, Links, Pairings, UnitsOfWork

# 32 letters and digits without 0, O, 1 and I, so the code is easy to read and to type.
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
QR_PREFIX = "nvcmaps://pair?s="
# The browser asks every few seconds; after approval it has this long to take the session.
CLAIM_WINDOW = timedelta(minutes=5)
CLEANUP_AFTER = timedelta(minutes=10)

PENDING = "pending"
EXPIRED = "expired"
WRONG_CODE = "This code is wrong or has expired. Refresh the page on the computer and try again."
EITHER_KEY = "Send either the QR code or the typed code."
FOREIGN_QR = "This is not an NVC Maps sign-in QR code."
CODE_FORMAT = "The code has 8 letters and digits, like KQ7P-4XHM."
NO_COMPUTER = "This computer is not connected."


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


def start(db: Session, browser: str, ttl_sec: int) -> NewPairing:
    """A new pairing for the login page; expired ones are cleared on the way."""
    moment = now()
    pairings = Pairings(db)
    pairings.delete_expired(moment - CLEANUP_AFTER)
    browser_secret, scan_secret = new_token(), new_token()
    expires_at = moment + timedelta(seconds=ttl_sec)
    for _ in range(5):  # a code may, very rarely, repeat a live one
        code = new_code()
        added = pairings.add(
            browser_hash=token_hash(browser_secret),
            scan_hash=token_hash(scan_secret),
            code_hash=token_hash(code),
            browser=browser[:80],
            created_at=moment,
            expires_at=expires_at,
        )
        if added:
            return NewPairing(browser_secret, f"{QR_PREFIX}{scan_secret}", code, expires_at)
    raise RuntimeError("could not make a unique pairing code")


def find_waiting(db: Session, *, scan_secret: str = "", code: str = "") -> Any:
    """The pairing behind a scanned QR code or a typed code, if it still waits for approval."""
    return Pairings(db).waiting(
        now(),
        scan_hash=token_hash(scan_secret) if scan_secret else "",
        code_hash=token_hash(code) if code else "",
    )


def waiting_for(db: Session, qr: str | None, code: str | None) -> Any:
    """The waiting pairing the phone read, by QR text or by typed code (exactly one of them)."""
    if (qr is None) == (code is None):
        raise Invalid(EITHER_KEY)
    if qr is not None:
        secret = read_qr(qr)
        if secret is None:
            raise Invalid(FOREIGN_QR)
        row = find_waiting(db, scan_secret=secret)
    else:
        typed = read_code(code or "")
        if typed is None:
            raise Invalid(CODE_FORMAT)
        row = find_waiting(db, code=typed)
    if row is None:
        raise NotFound(WRONG_CODE)
    return row


def approve(db: Session, pairing_id: str, owner_id: str) -> bool:
    """Give a waiting pairing to the phone's owner; False if it expired or was approved."""
    return Pairings(db).approve(pairing_id, owner_id, now())


def approve_waiting(db: Session, qr: str | None, code: str | None, owner_id: str) -> None:
    """The user agreed on the phone: the computer behind this code gets the phone's maps."""
    row = waiting_for(db, qr, code)
    if not approve(db, row.id, owner_id):
        raise NotFound(WRONG_CODE)


def claim(db: Session, browser_secret: str, session_ttl_sec: int) -> str:
    """For the browser that asked: PENDING, EXPIRED or, once approved, a new session token."""
    moment = now()
    browser_hash = token_hash(browser_secret)
    pairings = Pairings(db)
    row = pairings.lock_for_browser(browser_hash)
    if row is None:
        return EXPIRED
    if row.approved_by is None:
        return PENDING if row.expires_at > moment else EXPIRED
    pairings.delete(row.id)
    if row.approved_at is None or row.approved_at < moment - CLAIM_WINDOW:
        return EXPIRED
    Links(db).add(browser_hash, row.approved_by, LINK_PAIR, moment)
    session = new_token()
    BrowserSessions(db).add(
        token_hash(session),
        browser_hash,
        moment,
        moment + timedelta(seconds=session_ttl_sec),
        browser=row.browser,
    )
    return session


def connected(db: Session, owner_id: str) -> list[Any]:
    """Live browser sessions of an owner, newest first, for the phone's list of computers."""
    return BrowserSessions(db).live_of(owner_id, now())


def disconnect(db: Session, owner_id: str, session_id: int) -> bool:
    """End one of the owner's browser sessions; False if it is not theirs or already gone."""
    return BrowserSessions(db).end_one_of(owner_id, session_id)


class PairingService:
    """Connecting computers to a phone and signing them out; each step is one unit of work."""

    def __init__(self, units: UnitsOfWork, pairing_ttl_sec: int, session_ttl_sec: int) -> None:
        self.units = units
        self.pairing_ttl_sec = pairing_ttl_sec
        self.session_ttl_sec = session_ttl_sec

    def start(self, user_agent: str) -> NewPairing:
        with self.units.begin() as db:
            return start(db, describe_browser(user_agent), self.pairing_ttl_sec)

    def claim(self, browser_secret: str) -> str:
        """PENDING, EXPIRED or the new session token of the browser that asked."""
        with self.units.begin() as db:
            return claim(db, browser_secret, self.session_ttl_sec)

    def waiting_for(self, qr: str | None, code: str | None) -> Any:
        with self.units.begin() as db:
            return waiting_for(db, qr, code)

    def approve(self, qr: str | None, code: str | None, owner_id: str) -> None:
        with self.units.begin() as db:
            approve_waiting(db, qr, code, owner_id)

    def computers(self, owner_id: str) -> list[Any]:
        with self.units.begin() as db:
            return connected(db, owner_id)

    def disconnect(self, owner_id: str, session_id: int) -> None:
        """Sign one of the owner's computers out; NotFound if it is not theirs or gone."""
        with self.units.begin() as db:
            if not disconnect(db, owner_id, session_id):
                raise NotFound(NO_COMPUTER)
