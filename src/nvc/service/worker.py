"""Build worker: takes job ids from the build queue (RabbitMQ), builds, stores the result.

The ``jobs`` table decides what is built: a job is claimed with a conditional update, so a
message delivered twice or for a job that is no longer queued is skipped. The message is
acknowledged once the outcome is recorded; a worker that dies mid-build leaves it to the
broker, which gives it to the next worker (``redelivered``). That worker takes a job still
marked running only once it has run longer than ``stale_job_sec``: a build that is alive is
never started a second time beside it.

Each build runs in a child process with a time and memory limit. What its outcome means (the
reason of a failure, the quality budgets, how often a job is tried) is decided in
``nvc.service.domain.builds``; this module runs the process, the consumer loop and the
schedule. A success writes metrics, warnings, check results, file rows and the status in one
transaction.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

from pika.exceptions import AMQPError
from prometheus_client import start_http_server
from sqlalchemy.engine import Engine

from nvc.checksum import sha256_file
from nvc.service.bundle import BundleError, BundleFiles, extract
from nvc.service.cache import JobLists, NoCache, cache_for
from nvc.service.db import now
from nvc.service.domain import builds
from nvc.service.domain.builds import (
    ABANDONED,
    CRASH,
    FAIL,
    MAX_ATTEMPTS,
    OVER_BUDGET,
    SERVICE_ERROR,
    SUCCESS,
    TIMEOUT,
    BuildOutcome,
    Finished,
)
from nvc.service.domain.retention import forget_expired_access, purge_expired
from nvc.service.logs import job_context
from nvc.service.metrics import (
    BUILD_DURATION,
    BUILDS,
    JOBS_REPUBLISHED,
    JOBS_REQUEUED,
    RETENTION_DELETED,
    WORKER_BUSY,
)
from nvc.service.queue import Consumer
from nvc.service.repositories import Jobs, units_of_work
from nvc.service.settings import Settings
from nvc.service.storage import LocalStore

log = logging.getLogger("nvc.worker")

PACKAGE = ("map.glb", "collision.glb", "manifest.json", "bounds.json", "report.json")

MEMORY_LIMIT_BYTES = 6 * 1024**3
# Lines of the build process's output logged when a build fails.
OUTPUT_TAIL_LINES = 20
# Jobs of a worker that died are looked for this often, the retention purge runs daily.
REQUEUE_EVERY_SEC = 60
RECONNECT_SEC = 5
PURGE_EVERY_SEC = 24 * 3600
# An upload takes minutes: a file in the store's incoming folder a day old has no writer left.
INCOMING_MAX_AGE_SEC = 24 * 3600
# A job still marked running is taken again only after this long (Settings.stale_job_sec).
STALE_SEC = Settings.stale_job_sec


Builder = Callable[[BundleFiles, Path], BuildOutcome]


def _child_env() -> dict[str, str]:
    """The environment of the build without the service's settings.

    The child decodes an uploaded video and parses uploaded JSON; it needs neither the
    database address with its password nor anything else the service is configured with.

    Two malloc arenas: glibc gives every thread that allocates its own arena and reserves
    64 MB of address space for each, up to eight per core. The ray casting and the fusion run
    on a thread per core, so on a machine with many cores the reservations alone filled the
    memory limit of the build, and FFmpeg could no longer start the threads it decodes with.
    """
    env = {key: value for key, value in os.environ.items() if not key.startswith("NVC_")}
    env.setdefault("MALLOC_ARENA_MAX", "2")
    return env


def _log_output(output: bytes | str | None) -> None:
    """The last lines the build process printed, for a build that failed."""
    if not output:
        return
    text = output.decode("utf-8", "replace") if isinstance(output, bytes) else output
    tail = text.splitlines()[-OUTPUT_TAIL_LINES:]
    log.warning("build output, last %d lines", len(tail), extra={"output": "\n".join(tail)})


def subprocess_builder(timeout_sec: int, memory_limit_bytes: int = MEMORY_LIMIT_BYTES) -> Builder:
    """Run the pipeline in ``nvc.service.build_job``; kill it after ``timeout_sec``.

    The child sets its own memory limit before it loads the pipeline. Its stdout and stderr are
    kept together and logged only when the build fails.
    """

    def build(files: BundleFiles, out: Path) -> BuildOutcome:
        outcome = out.parent / "outcome.json"
        command = [sys.executable, "-m", "nvc.service.build_job"]
        command += [str(files.video), str(files.poses), str(files.metadata), str(out), str(outcome)]
        command.append(str(memory_limit_bytes))
        try:
            done = subprocess.run(
                command,
                timeout=timeout_sec,
                check=False,
                env=_child_env(),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
        except subprocess.TimeoutExpired as exc:
            _log_output(exc.output)
            return BuildOutcome(TIMEOUT, f"killed after {timeout_sec} s")
        if not outcome.is_file():
            _log_output(done.stdout)
            message = f"build process exited with code {done.returncode} without an outcome"
            return BuildOutcome(CRASH, message)
        result = json.loads(outcome.read_text(encoding="utf-8"))
        if result["error"] is not None:
            _log_output(done.stdout)
        return BuildOutcome(result["error"], result.get("message", ""), result.get("code"))

    return build


def claim(
    engine: Engine,
    job_id: str,
    *,
    redelivered: bool = False,
    stale_sec: int = STALE_SEC,
    lists: JobLists | None = None,
) -> str | None:
    """Mark the job as running and return its owner; None if there is nothing to build for
    this message.

    A message the broker gives again after a worker died finds its job still running: it is
    built once more when it has run longer than ``stale_sec`` (a live build is left alone), and
    failed once it has used up MAX_ATTEMPTS.
    """
    moment = now()
    stale_before = moment - timedelta(seconds=stale_sec)
    with units_of_work(engine).begin() as db:
        jobs = Jobs(db)
        owner = jobs.claim(
            job_id, moment, retry=redelivered, stale_before=stale_before, max_attempts=MAX_ATTEMPTS
        )
        if owner is not None or not redelivered:
            return owner
        abandoned = jobs.abandon(
            job_id,
            moment,
            stale_before=stale_before,
            failure_code=SERVICE_ERROR,
            detail=ABANDONED,
        )
    if abandoned is not None and lists is not None:
        lists.changed(abandoned)
    return None


def requeue_stale(engine: Engine, older_than_sec: int, lists: JobLists | None = None) -> int:
    """Jobs left running by a dead worker go back to the queue, or fail after MAX_ATTEMPTS.

    The broker normally gives such a job to the next worker at once; this catches a job whose
    message was lost. Returns how many were queued again.
    """
    moment = now()
    with units_of_work(engine).begin() as db:
        requeued, failed = Jobs(db).requeue_stale(
            moment - timedelta(seconds=older_than_sec),
            moment,
            max_attempts=MAX_ATTEMPTS,
            failure_code=SERVICE_ERROR,
            detail=ABANDONED,
        )
    if lists is not None and (requeued or failed):
        lists.changed_everywhere()
    return requeued


def _finish(jobs: Jobs, job_id: str, **values: Any) -> None:
    if values.get("detail"):
        values["detail"] = builds.detail(values["detail"])
    jobs.finish(job_id, now(), **values)


def fail(
    engine: Engine, job_id: str, code: str, detail: str, method: str | None = None
) -> Finished:
    with units_of_work(engine).begin() as db:
        _finish(Jobs(db), job_id, status=FAIL, failure_code=code, detail=detail, method=method)
    return Finished(FAIL, code)


def _save_checks(jobs: Jobs, job_id: str, results: Any) -> None:
    jobs.add_checks(
        [
            {
                "job_id": job_id,
                "check_code": item.code,
                "passed": item.passed,
                "detail": item.detail,
            }
            for item in results
            if item.applicable
        ]
    )


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def run_job(engine: Engine, store: LocalStore, job_id: str, build: Builder) -> Finished:
    """Build one claimed job and record its outcome."""
    from nvc.quality import evaluate_package

    units = units_of_work(engine)
    with units.begin() as db:
        jobs = Jobs(db)
        capture_key = jobs.capture_key(job_id)
        kinds = jobs.artifact_kinds()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        try:
            # Unpacked straight from the store: stored objects never change.
            files = extract(store.path(capture_key), work / "bundle")
        except (BundleError, FileNotFoundError) as exc:
            return fail(engine, job_id, SERVICE_ERROR, str(exc))
        out = work / "package"
        outcome = build(files, out)
        if outcome.error is not None:
            if not builds.capture_rejected(outcome):
                log.error("job %s: %s %s", job_id, outcome.error, outcome.message)
            detail = f"{outcome.error}: {outcome.message}"
            return fail(engine, job_id, builds.reason(outcome), detail)

        manifest = _read_json(out / "manifest.json")
        report = _read_json(out / "report.json")
        method = manifest.get("reconstruction_method")
        refused = builds.not_walkable(report)
        if refused is not None:
            return fail(engine, job_id, builds.NOT_WALKABLE, refused, method)

        quality = evaluate_package(out)
        refused = builds.over_budget(quality)
        if refused is not None:
            with units.begin() as db:
                jobs = Jobs(db)
                _save_checks(jobs, job_id, quality.results)
                _finish(
                    jobs,
                    job_id,
                    status=FAIL,
                    failure_code=OVER_BUDGET,
                    detail=refused,
                    method=method,
                )
            return Finished(FAIL, OVER_BUDGET)

        metrics, warnings = builds.metrics(
            report,
            _read_json(out / "bounds.json"),
            quality,
            map_bytes=(out / "map.glb").stat().st_size,
            collision_bytes=(out / "collision.glb").stat().st_size,
        )
        with zipfile.ZipFile(out / "package.zip", "w", zipfile.ZIP_DEFLATED) as package:
            for name in PACKAGE:
                package.write(out / name, name)
        # The manifest lists the checksums of the files it describes; the rest are hashed here.
        checksums = manifest.get("checksums")
        if not isinstance(checksums, dict):
            checksums = {}
        try:
            stored = []
            for path in sorted(out.iterdir()):
                if path.is_file() and path.name in kinds:
                    key = f"packages/{job_id}/{path.name}"
                    store.put(key, path)
                    stored.append(
                        {
                            "job_id": job_id,
                            "kind": path.name,
                            "storage_key": key,
                            "size_bytes": path.stat().st_size,
                            "sha256": checksums.get(path.name) or sha256_file(path),
                            "created_at": now(),
                        }
                    )
            with units.begin() as db:
                jobs = Jobs(db)
                jobs.add_result(job_id, metrics, warnings, stored)
                _save_checks(jobs, job_id, quality.results)
                _finish(jobs, job_id, status=SUCCESS, method=method)
        except Exception:
            if _status(engine, job_id) == SUCCESS:
                # Another build of this job committed first: its rows point at these keys.
                log.warning("job %s was stored by another build; this result is dropped", job_id)
                return Finished(SUCCESS)
            # The job was erased or purged while it was being built, or the database failed:
            # no row points at these files, so they must not stay in the store.
            store.delete_prefix(f"packages/{job_id}")
            raise
        return Finished(SUCCESS)


def _status(engine: Engine, job_id: str) -> str | None:
    with units_of_work(engine).begin() as db:
        return Jobs(db).status_of(job_id)


def handle(
    engine: Engine,
    store: LocalStore,
    job_id: str,
    build: Builder,
    *,
    redelivered: bool = False,
    lists: JobLists | None = None,
    stale_sec: int = STALE_SEC,
) -> str | None:
    """One message: claim the job, build it, record the outcome. Returns the final status, or
    None when the message had nothing to build."""
    lists = lists or JobLists(NoCache())
    owner = claim(engine, job_id, redelivered=redelivered, stale_sec=stale_sec, lists=lists)
    if owner is None:
        log.info("nothing to build for %s", job_id)
        return None
    lists.changed(owner)
    WORKER_BUSY.set(1)
    log.info("building %s", job_id)
    started = time.monotonic()
    try:
        finished = run_job(engine, store, job_id, build)
    except Exception as exc:  # noqa: BLE001 - a broken bundle must not stop the worker
        log.exception("job %s could not be built", job_id)
        finished = fail(engine, job_id, SERVICE_ERROR, str(exc))
    finally:
        WORKER_BUSY.set(0)
    seconds = time.monotonic() - started
    lists.changed(owner)
    BUILD_DURATION.observe(seconds)
    BUILDS.labels(finished.status, finished.failure_code or "none").inc()
    log.info(
        "%s %s in %.0f s",
        job_id,
        finished.status,
        seconds,
        extra={"status": finished.status, "duration_ms": round(seconds * 1000)},
    )
    return finished.status


def run_forever(settings: Settings, engine: Engine, poll_sec: float = 2.0) -> None:
    """Build jobs from the queue until stopped; reconnect when the broker goes away."""
    if not settings.rabbitmq_url:
        raise SystemExit("NVC_RABBITMQ_URL is not set: the worker takes its jobs from RabbitMQ")
    store = LocalStore(settings.storage_dir / "objects")
    build = subprocess_builder(settings.job_timeout_sec)
    lists = JobLists(cache_for(settings.redis_url))
    start_http_server(settings.metrics_port)
    while True:
        try:
            with Consumer(settings.rabbitmq_url) as consumer:
                log.info("worker ready")
                _serve(settings, engine, store, build, lists, consumer, poll_sec)
        except AMQPError as exc:
            log.warning("lost the broker (%s); connecting again in %d s", exc, RECONNECT_SEC)
            time.sleep(RECONNECT_SEC)


def _serve(
    settings: Settings,
    engine: Engine,
    store: LocalStore,
    build: Builder,
    lists: JobLists,
    consumer: Consumer,
    poll_sec: float,
) -> None:
    next_recover = next_purge = time.monotonic()
    while True:
        moment = time.monotonic()
        if moment >= next_recover:
            _recover(engine, consumer, lists, settings.stale_job_sec)
            next_recover = moment + REQUEUE_EVERY_SEC
        if moment >= next_purge:
            _purge(engine, store, settings.retention_days, lists)
            next_purge = moment + PURGE_EVERY_SEC
        delivery = consumer.next(poll_sec)
        if delivery is None:
            continue
        job_id, redelivered = delivery.job_id, delivery.redelivered
        with job_context(job_id):
            _while_alive(
                consumer,
                lambda: handle(
                    engine,
                    store,
                    job_id,
                    build,
                    redelivered=redelivered,
                    lists=lists,
                    stale_sec=settings.stale_job_sec,
                ),
            )
        consumer.ack(delivery)


def _while_alive(consumer: Consumer, work: Callable[[], object]) -> None:
    """Run ``work`` in a thread and answer the broker's heartbeats until it ends: a build may
    take 15 minutes, far longer than the broker waits for a silent connection.

    The thread runs in a copy of this context, so its log lines carry the job id. When the
    connection fails, the build is still waited for before the error goes up: the worker
    connects again only once the build's outcome is recorded, never beside it.
    """
    errors: list[BaseException] = []

    def target() -> None:
        try:
            work()
        except BaseException as exc:  # noqa: BLE001 - re-raised in the consumer's thread
            errors.append(exc)

    thread = threading.Thread(target=contextvars.copy_context().run, args=(target,), name="build")
    thread.start()
    try:
        while thread.is_alive():
            consumer.keep_alive(1)
            thread.join(timeout=0)
    except Exception:
        thread.join()
        raise
    if errors:
        raise errors[0]


def _recover(engine: Engine, consumer: Consumer, lists: JobLists, stale_sec: int) -> None:
    """Jobs of a dead worker back to the queue; queued jobs without a message published again.

    Republishing only when no message is waiting means every queued job in the database has
    lost its message (the broker was down when it was added); a duplicate would be skipped.
    """
    requeued = requeue_stale(engine, stale_sec, lists)
    if requeued:
        JOBS_REQUEUED.inc(requeued)
        log.warning("requeued %d stale jobs", requeued)
    if consumer.waiting():
        return
    with units_of_work(engine).begin() as db:
        orphans = Jobs(db).queued_ids()
    for job_id in orphans:
        consumer.publish(job_id)
        JOBS_REPUBLISHED.inc()
    if orphans:
        log.warning("published %d queued jobs again", len(orphans))


def _purge(engine: Engine, store: LocalStore, retention_days: int, lists: JobLists) -> None:
    """The daily retention purge; a failure is logged and tried again the next day."""
    try:
        deleted = purge_expired(engine, store, retention_days)
        forgotten = forget_expired_access(engine)
        stray = store.sweep_incoming(INCOMING_MAX_AGE_SEC)
    except Exception:  # noqa: BLE001 - the purge must not stop the builds
        log.exception("retention purge failed")
        return
    RETENTION_DELETED.labels("incoming").inc(stray)
    RETENTION_DELETED.labels("sessions").inc(forgotten.sessions)
    RETENTION_DELETED.labels("links").inc(forgotten.links)
    RETENTION_DELETED.labels("captures").inc(deleted.captures)
    RETENTION_DELETED.labels("files").inc(deleted.files)
    if deleted.captures:
        lists.changed_everywhere()
    log.info(
        "retention purge: %d captures, %d files, %d sessions, %d links, %d stray uploads",
        deleted.captures,
        deleted.files,
        forgotten.sessions,
        forgotten.links,
        stray,
    )
