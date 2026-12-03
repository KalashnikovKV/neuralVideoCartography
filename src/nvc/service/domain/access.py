"""Who is calling: device keys, one-time and test links, reviewer workspaces, browser sessions.

There are no accounts. A phone registers once and keeps an opaque device key; a browser gets a
session from pairing with the phone, from a one-time link of the service team, or from the
reusable test link, which opens a fresh reviewer workspace. Every secret is kept as a SHA-256.

The functions work inside a unit of work the caller opened (the CLI and the tests use them so);
``AccessService`` gives the API each step as one unit of work of its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from nvc.service.db import (
    LINK_GUEST,
    LINK_ONCE,
    LINK_TEST,
    OWNER_DEVICE,
    OWNER_GUEST,
    OWNER_REFERENCE,
    new_token,
    now,
    token_hash,
)
from nvc.service.repositories import BrowserSessions, Links, Owners, UnitsOfWork, ping

if TYPE_CHECKING:
    from nvc.service.cache import DeviceKeys

BEARER = "Bearer "


@dataclass(frozen=True)
class Caller:
    owner_id: str
    kind: str
    # True only for the phone app's device key; a browser session of the same owner is False,
    # so a signed-in computer cannot connect further computers.
    by_device_key: bool = False

    @property
    def can_upload(self) -> bool:
        """Only a phone adds captures: reviewers build our samples, the reference set is fixed."""
        return self.kind == OWNER_DEVICE


def identify(
    db: Session,
    authorization: str | None,
    session: str | None,
    device_keys: DeviceKeys | None = None,
) -> Caller | None:
    """The caller behind a device key or a session cookie; None for neither.

    Device keys go through ``device_keys`` when given: the owner of a key never changes.
    Sessions are always read from the database, so a sign-out takes effect at once.
    """
    if authorization and authorization.startswith(BEARER):
        key = authorization[len(BEARER) :]
        owner = (
            device_keys.owner(token_hash(key), lambda: owner_for_device_key(db, key))
            if device_keys
            else owner_for_device_key(db, key)
        )
        if owner:
            return Caller(owner, OWNER_DEVICE, by_device_key=True)
    if session:
        found = session_owner(db, session)
        if found:
            return Caller(*found)
    return None


def create_device(db: Session) -> tuple[str, str]:
    """Register a phone. Returns (owner id, device key); the key is shown once."""
    key = new_token()
    owner_id = Owners(db).add(OWNER_DEVICE, now(), key_hash=token_hash(key))
    return owner_id, key


def owner_for_device_key(db: Session, key: str) -> str | None:
    return Owners(db).device_with_key(token_hash(key))


def reference_owner(db: Session) -> str:
    """The owner of the sample captures, created on first use."""
    owners = Owners(db)
    return owners.reference() or owners.add(OWNER_REFERENCE, now())


def create_login_link(db: Session, owner_id: str, ttl_sec: int) -> str:
    token = new_token()
    moment = now()
    Links(db).add(
        token_hash(token),
        owner_id,
        LINK_ONCE,
        moment,
        expires_at=moment + timedelta(seconds=ttl_sec),
    )
    return token


def replace_test_link(db: Session) -> str:
    """Issue a new test link; the old one and every reviewer session stop working.

    Reviewer workspaces keep their uploads until retention removes them (7 days).
    """
    moment = now()
    links = Links(db)
    BrowserSessions(db).end_opened_by(links.live_test_and_guest_hashes())
    links.revoke_test_links(moment)
    token = new_token()
    links.add(token_hash(token), reference_owner(db), LINK_TEST, moment)
    return token


def open_link(db: Session, token: str, kind: str, session_ttl_sec: int) -> str | None:
    """Trade a link for a session token, or None when the link is spent, expired or revoked."""
    moment = now()
    hashed = token_hash(token)
    links = Links(db)
    link = links.live(hashed, kind)
    if link is None:
        return None
    if kind == LINK_ONCE:
        if link.used_at is not None or link.expires_at is None or link.expires_at <= moment:
            return None
        if not links.spend(hashed, moment):
            return None
    session = new_token()
    BrowserSessions(db).add(
        token_hash(session), hashed, moment, moment + timedelta(seconds=session_ttl_sec)
    )
    return session


def session_owner(db: Session, session: str) -> tuple[str, str] | None:
    """(owner id, owner kind) for a live session; the owner is the owner of its link."""
    return BrowserSessions(db).owner(token_hash(session), now())


def end_session(db: Session, session: str) -> None:
    """Sign a browser out: the session row goes, the link that opened it stays spent."""
    BrowserSessions(db).end(token_hash(session))


def open_reviewer_workspace(
    db: Session, test_token: str, session_ttl_sec: int, browser: str
) -> str | None:
    """Trade the test link for a fresh guest workspace and its session, or None if it is revoked.

    Each reviewer sees the sample maps and only their own builds, never another reviewer's.
    """
    moment = now()
    links = Links(db)
    if links.live(token_hash(test_token), LINK_TEST) is None:
        return None
    guest_id = Owners(db).add(OWNER_GUEST, moment)
    link_hash = token_hash(new_token())
    links.add(link_hash, guest_id, LINK_GUEST, moment)
    session = new_token()
    BrowserSessions(db).add(
        token_hash(session),
        link_hash,
        moment,
        moment + timedelta(seconds=session_ttl_sec),
        browser=browser[:80],
    )
    return session


@dataclass(frozen=True)
class ReviewerVisit:
    """What opening the reviewer link led to: the browser was signed in already (its session
    stays), or the session of a fresh workspace, or None when the link no longer works."""

    signed_in: bool
    session: str | None = None


class AccessService:
    """Who is calling and how a browser signs in; each step is one unit of work."""

    def __init__(self, units: UnitsOfWork, device_keys: DeviceKeys, session_ttl_sec: int) -> None:
        self.units = units
        self.device_keys = device_keys
        self.session_ttl_sec = session_ttl_sec

    def identify(self, authorization: str | None, session: str | None) -> Caller | None:
        with self.units.begin() as db:
            return identify(db, authorization, session, self.device_keys)

    def register_device(self) -> str:
        """A new phone; its device key, shown once."""
        with self.units.begin() as db:
            return create_device(db)[1]

    def redeem(self, token: str) -> str | None:
        """A session for a one-time link, or None when the link is spent or expired."""
        with self.units.begin() as db:
            return open_link(db, token, LINK_ONCE, self.session_ttl_sec)

    def visit_reviewer_link(
        self, token: str, current_session: str | None, browser: str
    ) -> ReviewerVisit:
        """A browser that is signed in keeps its session; any other gets a fresh workspace."""
        with self.units.begin() as db:
            if current_session and session_owner(db, current_session):
                return ReviewerVisit(signed_in=True)
            session = open_reviewer_workspace(db, token, self.session_ttl_sec, browser)
        return ReviewerVisit(signed_in=False, session=session)

    def sign_out(self, session: str) -> None:
        with self.units.begin() as db:
            end_session(db, session)

    def opened_before(self, session: str, moment: datetime) -> bool:
        """Whether this session was opened before ``moment`` (and still exists)."""
        with self.units.begin() as db:
            return BrowserSessions(db).opened_before(token_hash(session), moment)

    def ping(self) -> None:
        """One round trip to the database, for the health check."""
        with self.units() as db:
            ping(db)
