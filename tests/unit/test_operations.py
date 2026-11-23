"""The build queue, the cache and the metrics: unit tests with fakes, then the real services.

The tests of the real Redis and RabbitMQ need the disposable containers of the test profile
(see ``compose.yaml``); without them they are skipped locally and fail in CI.
"""

from __future__ import annotations

import dataclasses
import threading
import time
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from helpers import MemoryCache, next_queued  # noqa: E402
from prometheus_client import REGISTRY  # noqa: E402
from sqlalchemy import select, update  # noqa: E402
from test_service import (  # noqa: E402
    QUALITY_OK,
    backdate_start,
    bundle_bytes,
    device,
    fake_package,
    upload,
)

from nvc.service import bundle, cache, schemas, worker  # noqa: E402
from nvc.service.api.routes.jobs import JOB_LIST  # noqa: E402
from nvc.service.cache import (  # noqa: E402
    CacheDown,
    DeviceKeys,
    JobLists,
    NoCache,
    RedisCache,
    redis_client,
)
from nvc.service.db import connect, jobs  # noqa: E402
from nvc.service.domain import access, builds  # noqa: E402
from nvc.service.settings import Settings  # noqa: E402
from nvc.service.storage import LocalStore  # noqa: E402


def metric(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


class RecordingQueue:
    """A broker that remembers what was published, and whether the job row was committed."""

    def __init__(self, database_url: str, fail: bool = False) -> None:
        self.engine = connect(database_url)
        self.fail = fail
        self.published: list[tuple[str, bool]] = []

    def publish(self, job_id: str) -> None:
        if self.fail:
            raise ConnectionError("broker down")
        with self.engine.connect() as conn:
            committed = conn.execute(select(jobs.c.id).where(jobs.c.id == job_id)).first()
        self.published.append((job_id, committed is not None))


class DownCache:
    """A Redis that does not answer."""

    def get_many(self, keys: list[str]) -> list[str | None]:
        raise CacheDown

    def set(self, key: str, value: str, ttl_sec: int) -> None:
        raise CacheDown

    def bump(self, key: str, ttl_sec: int) -> None:
        raise CacheDown


def wire(app_client: TestClient, *, cache_: Any = None, queue: Any = None) -> JobLists:
    """Give the app another cache and broker, as create_app would with Redis and RabbitMQ."""
    ctx = app_client.app.state.context  # type: ignore[attr-defined]
    lists = JobLists(cache_ if cache_ is not None else NoCache())
    ctx.jobs.lists = lists
    ctx.access.device_keys = DeviceKeys(cache_ if cache_ is not None else NoCache())
    if queue is not None:
        ctx.jobs.queue = queue
    app_client.app.state.context = dataclasses.replace(ctx, lists=lists)  # type: ignore[attr-defined]
    return lists


def build_ok(_: bundle.BundleFiles, out: Path) -> builds.BuildOutcome:
    fake_package(out)
    return builds.BuildOutcome()


@pytest.fixture()
def quality_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    import nvc.quality

    monkeypatch.setattr(nvc.quality, "evaluate_package", lambda _: QUALITY_OK)


# --- The build queue ----------------------------------------------------------------------


def test_jobs_go_to_the_queue_after_their_row_is_committed(
    client: TestClient, settings: Settings
) -> None:
    queue = RecordingQueue(settings.database_url)
    wire(client, queue=queue)
    before = metric("nvc_jobs_queued_total", source="upload")

    job_id = upload(client, bundle_bytes(), device(client)).json()["id"]

    assert queue.published == [(job_id, True)]
    assert metric("nvc_jobs_queued_total", source="upload") == before + 1


def test_a_broker_failure_does_not_fail_the_upload(client: TestClient, settings: Settings) -> None:
    wire(client, queue=RecordingQueue(settings.database_url, fail=True))
    before = metric("nvc_queue_publish_errors_total")

    answer = upload(client, bundle_bytes(), device(client))

    assert answer.status_code == 201 and answer.json()["status"] == "queued"
    assert metric("nvc_queue_publish_errors_total") == before + 1
    # The job waits in the database; the worker publishes it again (see _recover).
    assert next_queued(connect(settings.database_url)) == answer.json()["id"]


def test_worker_skips_a_message_with_nothing_to_build(
    client: TestClient, settings: Settings, quality_passes: None
) -> None:
    job_id = upload(client, bundle_bytes(), device(client)).json()["id"]
    engine = connect(settings.database_url)
    store = LocalStore(settings.storage_dir / "objects")

    assert worker.handle(engine, store, job_id, build_ok) == "success"
    # The same message again, and a message for a job that does not exist.
    assert worker.handle(engine, store, job_id, build_ok) is None
    assert worker.handle(engine, store, "job_000000000000", build_ok) is None


def test_a_job_given_back_by_the_broker_is_built_again_then_given_up(
    client: TestClient, settings: Settings, quality_passes: None
) -> None:
    engine = connect(settings.database_url)
    store = LocalStore(settings.storage_dir / "objects")
    first = upload(client, bundle_bytes(salt="a"), device(client)).json()["id"]
    second = upload(client, bundle_bytes(salt="b"), device(client)).json()["id"]

    # A worker died while building: the job is still running, the broker gives it again.
    assert worker.claim(engine, first)
    assert not worker.claim(engine, first)  # not given back: someone builds it
    # Given back while its build may still be alive: left to that build.
    assert worker.handle(engine, store, first, build_ok, redelivered=True) is None
    backdate_start(engine, first)  # the worker died long ago
    assert worker.handle(engine, store, first, build_ok, redelivered=True) == "success"

    # A job that killed two workers fails instead of being tried forever.
    assert worker.claim(engine, second)
    backdate_start(engine, second)
    assert worker.claim(engine, second, redelivered=True)
    backdate_start(engine, second)
    assert worker.handle(engine, store, second, build_ok, redelivered=True) is None
    with engine.begin() as conn:
        row = conn.execute(select(jobs).where(jobs.c.id == second)).one()
    assert (row.status, row.failure_code, row.detail) == (
        "fail",
        "service_error",
        builds.ABANDONED,
    )


def test_worker_counts_builds_by_outcome(
    client: TestClient, settings: Settings, quality_passes: None
) -> None:
    engine = connect(settings.database_url)
    store = LocalStore(settings.storage_dir / "objects")
    ok = upload(client, bundle_bytes(salt="ok"), device(client)).json()["id"]
    bad = upload(client, bundle_bytes(salt="bad"), device(client)).json()["id"]
    successes = metric("nvc_builds_total", status="success", reason="none")
    no_poses = metric("nvc_builds_total", status="fail", reason="no_poses")

    worker.handle(engine, store, ok, build_ok)
    rejected = builds.BuildOutcome("PosesRequiredError", "x", code="no_poses")
    worker.handle(engine, store, bad, lambda *_: rejected)

    assert metric("nvc_builds_total", status="success", reason="none") == successes + 1
    assert metric("nvc_builds_total", status="fail", reason="no_poses") == no_poses + 1
    assert metric("nvc_worker_busy") == 0


class FakeConsumer:
    def __init__(self, waiting: int = 0) -> None:
        self.waiting_count = waiting
        self.heartbeats = 0
        self.published: list[str] = []

    def keep_alive(self, seconds: int) -> None:
        self.heartbeats += 1
        time.sleep(0.01)

    def waiting(self) -> int:
        return self.waiting_count

    def publish(self, job_id: str) -> None:
        self.published.append(job_id)


def test_a_build_runs_beside_the_broker_heartbeats() -> None:
    consumer = FakeConsumer()
    done = threading.Event()

    def slow_build() -> None:
        time.sleep(0.1)
        done.set()

    worker._while_alive(consumer, slow_build)  # type: ignore[arg-type]
    assert done.is_set() and consumer.heartbeats >= 3

    def broken() -> None:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        worker._while_alive(consumer, broken)  # type: ignore[arg-type]


def test_queued_jobs_without_a_message_are_published_again(
    client: TestClient, settings: Settings
) -> None:
    engine = connect(settings.database_url)
    job_id = upload(client, bundle_bytes(), device(client)).json()["id"]
    lists = JobLists(NoCache())

    busy = FakeConsumer(waiting=1)
    worker._recover(engine, busy, lists, stale_sec=1800)  # type: ignore[arg-type]
    assert busy.published == []  # messages are waiting: nothing was lost

    idle = FakeConsumer(waiting=0)
    worker._recover(engine, idle, lists, stale_sec=1800)  # type: ignore[arg-type]
    assert idle.published == [job_id]


# --- The cache ------------------------------------------------------------------------------


def test_a_cached_job_list_is_byte_identical_to_fastapis_own_answer() -> None:
    job = schemas.Job(
        id="job_0123456789ab",
        label="Плед на диване · S1",
        status="success",
        method="metric_depth_fusion",
        reason=None,
        metrics=schemas.Metrics(
            visual_triangles=10298,
            collision_triangles=2574,
            map_bytes=1_234_567,
            collision_bytes=98_765,
            zone_m=(0.8, 0.799),
            height_m=0.123,
            coverage=0.875,
            frame_count=48,
            warnings=["the floor is uneven"],
        ),
        created_at="2026-11-18T10:17:44.554906Z",  # type: ignore[arg-type]
        finished_at=None,
    )
    app = FastAPI()

    @app.get("/jobs")
    def jobs_route() -> list[schemas.Job]:
        return [job, job]

    native = TestClient(app).get("/jobs").content
    assert JOB_LIST.dump_json([job, job], by_alias=True) == native


def test_job_lists_are_cached_and_follow_every_change(
    client: TestClient, settings: Settings, quality_passes: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = MemoryCache()
    lists = wire(client, cache_=shared)
    phone = device(client)
    job_id = upload(client, bundle_bytes(), phone).json()["id"]
    service = client.app.state.context.jobs  # type: ignore[attr-defined]
    reads: list[str] = []
    real_list = service.list
    monkeypatch.setattr(service, "list", lambda *a: reads.append("db") or real_list(*a))

    first = client.get("/api/jobs", headers=phone)
    again = client.get("/api/jobs", headers=phone)
    assert first.content == again.content and reads == ["db"]
    assert first.json()[0]["status"] == "queued"
    assert first.headers["content-type"] == "application/json"

    # The worker builds it: the next poll sees the change at once.
    engine = connect(settings.database_url)
    store = LocalStore(settings.storage_dir / "objects")
    worker.handle(engine, store, job_id, build_ok, lists=lists)
    after = client.get("/api/jobs", headers=phone)
    assert after.json()[0]["status"] == "success" and reads == ["db", "db"]

    # A purge or an erasure changes many owners at once.
    client.get("/api/jobs", headers=phone)
    lists.changed_everywhere()
    client.get("/api/jobs", headers=phone)
    assert reads == ["db", "db", "db"]
    # Each status filter is its own answer.
    assert client.get("/api/jobs?status=queued", headers=phone).json() == []


def test_device_keys_are_looked_up_once(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    wire(client, cache_=MemoryCache())
    phone = device(client)
    lookups: list[str] = []
    real = access.owner_for_device_key
    monkeypatch.setattr(
        access, "owner_for_device_key", lambda db, key: lookups.append(key) or real(db, key)
    )

    for _ in range(3):
        assert client.get("/api/jobs", headers=phone).status_code == 200
    assert len(lookups) == 1
    # A key the service does not know is not remembered: it is asked about every time.
    for _ in range(2):
        assert client.get("/api/jobs", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert len(lookups) == 3


def test_a_cache_that_does_not_answer_sends_reads_to_the_database(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cache, "_last_warning", 0.0)
    wire(client, cache_=DownCache())
    errors = metric("nvc_cache_requests_total", cache="jobs", result="error")

    phone = device(client)
    upload(client, bundle_bytes(), phone)
    answer = client.get("/api/jobs", headers=phone)

    assert answer.status_code == 200 and len(answer.json()) == 1
    assert metric("nvc_cache_requests_total", cache="jobs", result="error") == errors + 1


def test_memory_cache_forgets_on_time() -> None:
    clock = [100.0]
    memory = MemoryCache(clock=lambda: clock[0])
    memory.set("a", "1", ttl_sec=10)
    memory.bump("v", ttl_sec=10)
    memory.bump("v", ttl_sec=10)
    assert memory.get_many(["a", "v", "missing"]) == ["1", "2", None]
    clock[0] += 11
    assert memory.get_many(["a", "v"]) == [None, None]
    assert NoCache().get_many(["a", "b"]) == [None, None]


# --- Metrics --------------------------------------------------------------------------------


def test_metrics_count_route_templates_and_skip_probes(client: TestClient) -> None:
    route = "/api/jobs/{job_id}"
    before = metric("nvc_http_requests_total", method="GET", route=route, status="401")
    probes = metric("nvc_http_requests_total", method="GET", route="/api/health", status="200")

    client.get("/api/jobs/job_secret123456")
    client.get("/api/health")
    scraped = client.get("/metrics")

    assert metric("nvc_http_requests_total", method="GET", route=route, status="401") == before + 1
    assert (
        metric("nvc_http_requests_total", method="GET", route="/api/health", status="200") == probes
    )
    assert scraped.status_code == 200 and "text/plain" in scraped.headers["content-type"]
    assert "nvc_http_request_duration_seconds_bucket" in scraped.text
    assert "job_secret123456" not in scraped.text


def test_refused_requests_are_counted_by_limit(client: TestClient) -> None:
    before = metric("nvc_rate_limited_total", bucket="devices")
    codes = [client.post("/api/devices").status_code for _ in range(11)]
    assert codes[-1] == 429
    assert metric("nvc_rate_limited_total", bucket="devices") == before + 1


# --- The real Redis -------------------------------------------------------------------------


@pytest.fixture()
def redis_cache(redis_url: str) -> RedisCache:
    client = redis_client(redis_url)
    client.flushdb()
    return RedisCache(client)


def test_redis_keeps_answers_and_versions(redis_cache: RedisCache) -> None:
    lists = JobLists(redis_cache)
    loads: list[int] = []

    def load() -> str:
        loads.append(1)
        return f'["answer {len(loads)}"]'

    assert lists.answer("owner", None, load) == '["answer 1"]'
    assert lists.answer("owner", None, load) == '["answer 1"]'
    lists.changed("owner")
    assert lists.answer("owner", None, load) == '["answer 2"]'
    lists.changed_everywhere()
    assert lists.answer("owner", None, load) == '["answer 3"]'
    assert lists.answer("other", None, load) == '["answer 4"]'


def test_redis_rate_limit_is_the_same_sliding_window(redis_url: str) -> None:
    from nvc.service.security import RateLimiter, SharedRateLimiter

    client = redis_client(redis_url)
    client.flushdb()
    shared = SharedRateLimiter(client, "test", limit=3, window_sec=1)
    other_process = SharedRateLimiter(client, "test", limit=3, window_sec=1)
    memory = RateLimiter(limit=3, window_sec=1)

    answers = [shared.allow("ip") if i % 2 else other_process.allow("ip") for i in range(5)]
    assert answers == [memory.allow("ip") for _ in range(5)] == [True, True, True, False, False]
    assert shared.allow("another ip")
    time.sleep(1.05)
    assert shared.allow("ip")


def test_a_redis_that_is_down_never_lifts_a_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from nvc.service.security import SharedRateLimiter

    monkeypatch.setattr(cache, "_last_warning", 0.0)
    down = redis_client("redis://127.0.0.1:1/0")
    limiter = SharedRateLimiter(down, "test", limit=2, window_sec=60)

    assert [limiter.allow("ip") for _ in range(3)] == [True, True, False]
    with pytest.raises(CacheDown):
        RedisCache(down).get_many(["a"])


# --- The real RabbitMQ ----------------------------------------------------------------------


@pytest.fixture()
def broker(rabbitmq_url: str) -> str:
    import pika

    from nvc.service.queue import QUEUE

    connection = pika.BlockingConnection(pika.URLParameters(rabbitmq_url))
    channel = connection.channel()
    channel.queue_declare(QUEUE, durable=True)
    channel.queue_purge(QUEUE)
    connection.close()
    return rabbitmq_url


def test_published_jobs_reach_a_worker_once_acknowledged(broker: str) -> None:
    from nvc.service.queue import Consumer, RabbitQueue

    RabbitQueue(broker).publish("job_aaaaaaaaaaaa")
    RabbitQueue(broker).publish("job_bbbbbbbbbbbb")

    with Consumer(broker) as consumer:
        assert consumer.waiting() == 2
        first = consumer.next(timeout_sec=2)
        assert first is not None and first.job_id == "job_aaaaaaaaaaaa"
        assert not first.redelivered
        # One at a time: the second waits until the first is acknowledged.
        assert consumer.next(timeout_sec=0.5) is None
        consumer.keep_alive(1)
        consumer.ack(first)
        second = consumer.next(timeout_sec=2)
        assert second is not None and second.job_id == "job_bbbbbbbbbbbb"
        # The worker dies without acknowledging it ...

    with Consumer(broker) as consumer:
        again = consumer.next(timeout_sec=2)
        # ... and the broker gives it to the next worker, marked as given before.
        assert again is not None and again.job_id == "job_bbbbbbbbbbbb" and again.redelivered
        consumer.ack(again)
        consumer.publish("job_cccccccccccc")
        third = consumer.next(timeout_sec=2)
        assert third is not None and third.job_id == "job_cccccccccccc"
        consumer.ack(third)
        assert consumer.waiting() == 0


def test_the_queue_survives_without_a_broker_configured() -> None:
    from nvc.service.queue import NoQueue, RabbitQueue, job_queue

    assert isinstance(job_queue(None), NoQueue)
    assert isinstance(job_queue("amqp://u:p@localhost/%2F"), RabbitQueue)
    NoQueue().publish("job_x")


def test_requeued_jobs_change_the_lists(client: TestClient, settings: Settings) -> None:
    from datetime import timedelta

    from nvc.service.db import now

    shared = MemoryCache()
    lists = JobLists(shared)
    engine = connect(settings.database_url)
    job_id = upload(client, bundle_bytes(), device(client)).json()["id"]
    assert worker.claim(engine, job_id)
    with engine.begin() as conn:
        conn.execute(update(jobs).values(started_at=now() - timedelta(hours=1)))

    shared.set("nvc:jobs:version", "7", ttl_sec=60)
    assert worker.requeue_stale(engine, 60, lists) == 1
    assert shared.get_many(["nvc:jobs:version"]) == ["8"]
