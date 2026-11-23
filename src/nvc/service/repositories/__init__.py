"""Data access: every query of the service, on the ORM entities of ``nvc.service.models``.

A repository wraps one ORM ``Session``; the caller opens the transaction (the unit of work)
with ``units_of_work(engine).begin()`` and decides where it ends, so a long step such as an
upload never holds a transaction open.
"""

from __future__ import annotations

from functools import cache

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from nvc.service.repositories.erasure import ErasureRequests
from nvc.service.repositories.jobs import Jobs
from nvc.service.repositories.links import BrowserSessions, Links
from nvc.service.repositories.owners import Owners
from nvc.service.repositories.pairings import Pairings

UnitsOfWork = sessionmaker[Session]


def ping(db: Session) -> None:
    """One round trip to the database, for the health check."""
    db.execute(text("SELECT 1"))


@cache
def units_of_work(engine: Engine) -> UnitsOfWork:
    """Sessions on the engine, made once per engine (engines live as long as the process, see
    ``db.connect``); objects stay readable after the commit that ends their unit."""
    return sessionmaker(engine, expire_on_commit=False)


__all__ = [
    "BrowserSessions",
    "ErasureRequests",
    "Jobs",
    "Links",
    "Owners",
    "Pairings",
    "ping",
    "UnitsOfWork",
    "units_of_work",
]
