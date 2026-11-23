"""Test doubles and shortcuts the service tests share; they are not part of the service."""

from __future__ import annotations

import time
from collections.abc import Callable

from sqlalchemy.engine import Engine

from nvc.service.repositories import Jobs, units_of_work


class MemoryCache:
    """A cache in this process, with a clock the test can move."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.items: dict[str, tuple[str, float]] = {}

    def get_many(self, keys: list[str]) -> list[str | None]:
        moment = self.clock()
        found: list[str | None] = []
        for key in keys:
            item = self.items.get(key)
            found.append(item[0] if item and item[1] > moment else None)
        return found

    def set(self, key: str, value: str, ttl_sec: int) -> None:
        self.items[key] = (value, self.clock() + ttl_sec)

    def bump(self, key: str, ttl_sec: int) -> None:
        current = self.get_many([key])[0]
        self.set(key, str(int(current or 0) + 1), ttl_sec)


def next_queued(engine: Engine) -> str | None:
    """The oldest job waiting to be built."""
    with units_of_work(engine).begin() as db:
        queued = Jobs(db).queued_ids()
    return queued[0] if queued else None
