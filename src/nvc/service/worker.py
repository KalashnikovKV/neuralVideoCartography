"""Build worker: takes job ids from the build queue (RabbitMQ), builds, stores the result.

The ``jobs`` table decides what is built: a job is claimed with a conditional update, so a
message delivered twice or for a job that is no longer queued is skipped. The message is
acknowledged once the outcome is recorded; a worker that dies mid-build leaves it to the
broker, which gives it to the next worker (``redelivered``).

A rejected capture ends as ``fail`` with a reason code (``failure_reasons`` holds the
one-phrase message) and no package. A package that misses the quality budgets is also a
``fail``: it is never handed out as a map. Each build runs in a child process with a time
and memory limit; a job that took the worker down twice is failed instead of being retried
forever. A success writes metrics, warnings, check results, file rows and the status in
one transaction.
"""

from __future__ import annotations

import hashlib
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
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from pika.exceptions import AMQPError
from prometheus_client import start_http_server
from sqlalchemy.engine import Engine

from nvc.service.bundle import BundleError, BundleFiles, extract
from nvc.service.cache import JobLists, NoCache, cache_for
from nvc.service.db import now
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

MAX_ATTEMPTS = 2
MEMORY_LIMIT_BYTES = 6 * 1024**3
# Jobs of a worker that died are looked for this often, the retention purge runs daily.
REQUEUE_EVERY_SEC = 60
RECONNECT_SEC = 5
PURGE_EVERY_SEC = 24 * 3600

# Pipeline exception class → failure_reasons.code; the messages live in the database
# (db/seed/reference.sql), so the phone, the browser and the reports show the same text.
REASONS = {
    "PosesRequiredError": "no_poses",
    "PoseValidationError": "bad_poses",
    "DepthBundleError": "bad_depth",
    "ZoneCropError": "no_zone",
    "ReconstructionError": "no_surface",
}
SERVICE_ERROR = "service_error"
TIMEOUT = "timeout"
NOT_WALKABLE = "not_walkable"
OVER_BUDGET = "over_budget"
MAX_DETAIL = 2000


@dataclass(frozen=True)
class BuildOutcome:
    """``error`` is the pipeline exception class name, ``timeout`` or None on success."""

    error: str | None = None
    message: str = ""


Builder = Callable[[BundleFiles, Path], BuildOutcome]


def _limit_memory() -> None:
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT_BYTES, MEMORY_LIMIT_BYTES))


def _child_env() -> dict[str, str]:
    """The environment of the build without the service's settings.

    The child decodes an uploaded video and parses uploaded JSON; it needs neither the
    database address with its password nor anything else the service is configured with.
    """
    return {key: value for key, value in os.environ.items() if not key.startswith("NVC_")}


def subprocess_builder(timeout_sec: int) -> Builder:
    """Run the pipeline in ``nvc.service.build_job``; kill it after ``timeout_sec``."""

    def build(files: BundleFiles, out: Path) -> BuildOutcome:
        outcome = out.parent / "outcome.json"
        command = [sys.executable, "-m", "nvc.service.build_job"]
        command += [str(files.video), str(files.poses), str(files.metadata), str(out), str(outcome)]
        try:
            subprocess.run(
                command,
                timeout=timeout_sec,
                check=False,
                env=_child_env(),
                preexec_fn=_limit_memory if sys.platform == "linux" else None,
            )
        except subprocess.TimeoutExpired:
            return BuildOutcome("timeout", f"killed after {timeout_sec} s")
        if not outcome.is_file():
            return BuildOutcome("crash", "build process exited without an outcome")
        result = json.loads(outcome.read_text(encoding="utf-8"))
        return BuildOutcome(result["error"], result.get("message", ""))

    return build


ABANDONED = "worker stopped during the build twice"


def next_queued(engine: Engine) -> str | None:
    """The oldest job waiting to be built."""
    with units_of_work(engine).begin() as db:
        queued = Jobs(db).queued_ids()
    return queued[0] if queued else None


def claim(engine: Engine, job_id: str, *, redelivered: bool = False) -> bool:
    """Mark the job as running; False if there is nothing to build for this message.

    A message the broker gives again after a worker died finds its job still running: it is
    built once more, and failed once it has used up MAX_ATTEMPTS.
    """
    moment = now()
    with units_of_work(engine).begin() as db:
        jobs = Jobs(db)
        if jobs.claim(job_id, moment, retry=redelivered, max_attempts=MAX_ATTEMPTS):
            return True
        if redelivered:
            jobs.abandon(job_id, moment, failure_code=SERVICE_ERROR, detail=ABANDONED)
        return False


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
        values["detail"] = values["detail"][:MAX_DETAIL]
    jobs.finish(job_id, now(), **values)


def fail(engine: Engine, job_id: str, code: str, detail: str, method: str | None = None) -> None:
    with units_of_work(engine).begin() as db:
        _finish(Jobs(db), job_id, status="fail", failure_code=code, detail=detail, method=method)


def _triangles(path: Path) -> int:
    import trimesh

    mesh = trimesh.load(path, force="mesh")
    assert isinstance(mesh, trimesh.Trimesh)
    return len(mesh.faces)


def _metrics(out: Path) -> tuple[dict[str, Any], list[str]]:
    """Row of job_metrics and the report warnings."""
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    bounds = json.loads((out / "bounds.json").read_text(encoding="utf-8"))
    size = [hi - lo for lo, hi in zip(bounds["min"], bounds["max"])]
    coverage = report.get("coverage")
    row = {
        "visual_triangles": _triangles(out / "map.glb"),
        "collision_triangles": _triangles(out / "collision.glb"),
        "map_bytes": (out / "map.glb").stat().st_size,
        "collision_bytes": (out / "collision.glb").stat().st_size,
        "zone_x_m": round(size[0], 3),
        "zone_z_m": round(size[2], 3),
        "height_m": round(size[1], 3),
        "coverage": round(coverage, 3) if coverage is not None else None,
        "frame_count": report.get("frame_count"),
    }
    return row, [str(text) for text in report.get("warnings", []) if text]


def _reason(outcome: BuildOutcome) -> str:
    if outcome.error == "timeout":
        return TIMEOUT
    return REASONS.get(outcome.error or "", SERVICE_ERROR)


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


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_job(engine: Engine, store: LocalStore, job_id: str, build: Builder) -> str:
    """Build one claimed job and record its outcome. Returns the final status."""
    from nvc.quality import evaluate_package

    units = units_of_work(engine)
    with units.begin() as db:
        jobs = Jobs(db)
        capture_key = jobs.capture_key(job_id)
        kinds = jobs.artifact_kinds()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        capture = work / "capture.zip"
        store.fetch(capture_key, capture)
        try:
            files = extract(capture, work / "bundle")
        except (BundleError, FileNotFoundError) as exc:
            fail(engine, job_id, SERVICE_ERROR, str(exc))
            return "fail"
        out = work / "package"
        outcome = build(files, out)
        if outcome.error is not None:
            if outcome.error not in REASONS:
                log.error("job %s: %s %s", job_id, outcome.error, outcome.message)
            fail(engine, job_id, _reason(outcome), f"{outcome.error}: {outcome.message}")
            return "fail"

        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        method = manifest.get("reconstruction_method")
        report = json.loads((out / "report.json").read_text(encoding="utf-8"))
        if report.get("status") == "fail":
            detail = "; ".join(report.get("errors", [])) or "report status is fail"
            fail(engine, job_id, NOT_WALKABLE, detail, method)
            return "fail"

        quality = evaluate_package(out)
        if not quality.ok:
            failures = "; ".join(f"{item.code}: {item.detail}" for item in quality.failures())
            with units.begin() as db:
                jobs = Jobs(db)
                _save_checks(jobs, job_id, quality.results)
                _finish(
                    jobs,
                    job_id,
                    status="fail",
                    failure_code=OVER_BUDGET,
                    detail=failures,
                    method=method,
                )
            return "fail"

        metrics, warnings = _metrics(out)
        with zipfile.ZipFile(out / "package.zip", "w", zipfile.ZIP_DEFLATED) as package:
            for name in PACKAGE:
                package.write(out / name, name)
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
                            "sha256": _sha256(path),
                            "created_at": now(),
                        }
                    )
            with units.begin() as db:
                jobs = Jobs(db)
                jobs.add_result(job_id, metrics, warnings, stored)
                _save_checks(jobs, job_id, quality.results)
                _finish(jobs, job_id, status="success", method=method)
        except Exception:
            # The job was erased or purged while it was being built, or the database failed:
            # no row points at these files, so they must not stay in the store.
            store.delete_prefix(f"packages/{job_id}")
            raise
        return "success"


def handle(
    engine: Engine,
    store: LocalStore,
    job_id: str,
    build: Builder,
    *,
    redelivered: bool = False,
    lists: JobLists | None = None,
) -> str | None:
    """One message: claim the job, build it, record the outcome. Returns the final status, or
    None when the message had nothing to build."""
    lists = lists or JobLists(NoCache())
    owner = _owner(engine, job_id)
    if not claim(engine, job_id, redelivered=redelivered):
        if owner and redelivered:
            lists.changed(owner)  # it may just have been failed as abandoned
        log.info("nothing to build for %s", job_id)
        return None
    if owner:
        lists.changed(owner)
    WORKER_BUSY.set(1)
    log.info("building %s", job_id)
    started = time.monotonic()
    try:
        status = run_job(engine, store, job_id, build)
    except Exception as exc:  # noqa: BLE001 - a broken bundle must not stop the worker
        log.exception("job %s could not be built", job_id)
        fail(engine, job_id, SERVICE_ERROR, str(exc))
        status = "fail"
    finally:
        WORKER_BUSY.set(0)
    seconds = time.monotonic() - started
    if owner:
        lists.changed(owner)
    BUILD_DURATION.observe(seconds)
    BUILDS.labels(status, _failure_code(engine, job_id) or "none").inc()
    log.info(
        "%s %s in %.0f s",
        job_id,
        status,
        seconds,
        extra={"status": status, "duration_ms": round(seconds * 1000)},
    )
    return status


def _owner(engine: Engine, job_id: str) -> str | None:
    with units_of_work(engine).begin() as db:
        view = Jobs(db).find(job_id)
    return view.owner_id if view else None


def _failure_code(engine: Engine, job_id: str) -> str | None:
    with units_of_work(engine).begin() as db:
        view = Jobs(db).find(job_id)
    return view.failure_code if view else None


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
                lambda: handle(engine, store, job_id, build, redelivered=redelivered, lists=lists),
            )
        consumer.ack(delivery)


def _while_alive(consumer: Consumer, work: Callable[[], object]) -> None:
    """Run ``work`` in a thread and answer the broker's heartbeats until it ends: a build may
    take 15 minutes, far longer than the broker waits for a silent connection."""
    errors: list[BaseException] = []

    def target() -> None:
        try:
            work()
        except BaseException as exc:  # noqa: BLE001 - re-raised in the consumer's thread
            errors.append(exc)

    thread = threading.Thread(target=target, name="build")
    thread.start()
    while thread.is_alive():
        consumer.keep_alive(1)
        thread.join(timeout=0)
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
    except Exception:  # noqa: BLE001 - the purge must not stop the builds
        log.exception("retention purge failed")
        return
    RETENTION_DELETED.labels("sessions").inc(forgotten.sessions)
    RETENTION_DELETED.labels("links").inc(forgotten.links)
    RETENTION_DELETED.labels("captures").inc(deleted.captures)
    RETENTION_DELETED.labels("files").inc(deleted.files)
    if deleted.captures:
        lists.changed_everywhere()
    log.info(
        "retention purge: %d captures, %d files, %d sessions, %d links",
        deleted.captures,
        deleted.files,
        forgotten.sessions,
        forgotten.links,
    )
