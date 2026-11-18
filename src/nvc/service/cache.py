"""Cache in Redis for what is read far more often than it changes.

- ``DeviceKeys``: device key → owner. A phone asks every few seconds with its key; the owner
  of a key never changes and a phone's owner is never deleted (only reviewer workspaces are),
  so the answer can be kept for an hour.
- ``JobLists``: the answer of ``GET /api/jobs``, which the phone and the browser poll while a
  map builds. Every change of an owner's jobs (added, claimed, finished, queued again) bumps
  that owner's version; a purge or an erasure, which touch many owners, bump the global one.
  Old answers are never read again and expire on their own.

Redis is a cache here, never the source of truth: when it is unreachable every lookup is a
miss, the database answers, and a warning is logged at most once a minute.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Protocol

import redis

from nvc.service.metrics import CACHE_REQUESTS

log = logging.getLogger("nvc.cache")

# Short timeouts: a Redis that does not answer must not hold a request up.
TIMEOUT_SEC = 0.5
DEVICE_TTL_SEC = 3600
JOB_LIST_TTL_SEC = 60
# Version keys outlive every answer they version; a day without changes resets them harmlessly.
VERSION_TTL_SEC = 24 * 3600


class Cache(Protocol):
    def get_many(self, keys: list[str]) -> list[str | None]: ...
    def set(self, key: str, value: str, ttl_sec: int) -> None: ...
    def bump(self, key: str, ttl_sec: int) -> None: ...


class CacheDown(Exception):
    """The cache could not be reached; the caller goes to the database."""


class NoCache:
    """No Redis configured: every lookup is a miss."""

    def get_many(self, keys: list[str]) -> list[str | None]:
        return [None] * len(keys)

    def set(self, key: str, value: str, ttl_sec: int) -> None:
        return None

    def bump(self, key: str, ttl_sec: int) -> None:
        return None


class MemoryCache:
    """A cache in this process, for tests and for one process that both reads and writes."""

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


class RedisCache:
    def __init__(self, client: redis.Redis) -> None:
        self.client = client

    def get_many(self, keys: list[str]) -> list[str | None]:
        try:
            return list(self.client.mget(keys))  # type: ignore[arg-type]
        except redis.RedisError as exc:
            raise CacheDown from exc

    def set(self, key: str, value: str, ttl_sec: int) -> None:
        try:
            self.client.set(key, value, ex=ttl_sec)
        except redis.RedisError as exc:
            raise CacheDown from exc

    def bump(self, key: str, ttl_sec: int) -> None:
        try:
            with self.client.pipeline() as pipe:
                pipe.incr(key)
                pipe.expire(key, ttl_sec)
                pipe.execute()
        except redis.RedisError as exc:
            raise CacheDown from exc


def redis_client(url: str) -> redis.Redis:
    return redis.Redis.from_url(
        url,
        decode_responses=True,
        socket_timeout=TIMEOUT_SEC,
        socket_connect_timeout=TIMEOUT_SEC,
    )


def cache_for(url: str | None) -> Cache:
    return RedisCache(redis_client(url)) if url else NoCache()


_last_warning = 0.0


def warn_down(exc: BaseException) -> None:
    """One warning a minute while the cache is unreachable, not one per request."""
    global _last_warning
    moment = time.monotonic()
    if moment - _last_warning >= 60:
        _last_warning = moment
        log.warning("cache unreachable, reading from the database: %s", exc.__cause__ or exc)


class DeviceKeys:
    """Device key hash → owner id, kept for an hour. Unknown keys are not remembered."""

    NAME = "device_keys"

    def __init__(self, cache: Cache) -> None:
        self.cache = cache

    def owner(self, key_hash: str, load: Callable[[], str | None]) -> str | None:
        key = f"nvc:device:{key_hash}"
        try:
            cached = self.cache.get_many([key])[0]
        except CacheDown as exc:
            warn_down(exc)
            CACHE_REQUESTS.labels(self.NAME, "error").inc()
            return load()
        if cached is not None:
            CACHE_REQUESTS.labels(self.NAME, "hit").inc()
            return cached
        CACHE_REQUESTS.labels(self.NAME, "miss").inc()
        owner = load()
        if owner is not None:
            try:
                self.cache.set(key, owner, DEVICE_TTL_SEC)
            except CacheDown as exc:
                warn_down(exc)
        return owner


class JobLists:
    """Answers of ``GET /api/jobs`` per owner and status filter, versioned for invalidation."""

    NAME = "jobs"
    GLOBAL = "nvc:jobs:version"

    def __init__(self, cache: Cache) -> None:
        self.cache = cache

    def answer(self, owner_id: str, status: str | None, load: Callable[[], str]) -> str:
        """The cached JSON answer, or ``load()`` stored for the next poll."""
        try:
            global_version, owner_version = self.cache.get_many(
                [self.GLOBAL, self._owner_version(owner_id)]
            )
            key = (
                f"nvc:jobs:{global_version or 0}:{owner_id}:{owner_version or 0}:{status or 'all'}"
            )
            cached = self.cache.get_many([key])[0]
        except CacheDown as exc:
            warn_down(exc)
            CACHE_REQUESTS.labels(self.NAME, "error").inc()
            return load()
        if cached is not None:
            CACHE_REQUESTS.labels(self.NAME, "hit").inc()
            return cached
        CACHE_REQUESTS.labels(self.NAME, "miss").inc()
        answer = load()
        try:
            self.cache.set(key, answer, JOB_LIST_TTL_SEC)
        except CacheDown as exc:
            warn_down(exc)
        return answer

    def changed(self, owner_id: str) -> None:
        """The owner's jobs changed: the next poll reads the database."""
        self._bump(self._owner_version(owner_id))

    def changed_everywhere(self) -> None:
        """Jobs of many owners changed (purge, erasure, jobs of a dead worker)."""
        self._bump(self.GLOBAL)

    def _bump(self, key: str) -> None:
        try:
            self.cache.bump(key, VERSION_TTL_SEC)
        except CacheDown as exc:
            # Answers expire within a minute anyway; a missed bump only delays the change.
            warn_down(exc)

    @staticmethod
    def _owner_version(owner_id: str) -> str:
        return f"nvc:jobs:version:{owner_id}"
