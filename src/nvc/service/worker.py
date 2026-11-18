"""Build worker: takes the oldest queued job, builds the package, stores the result.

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
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import insert, select, update
from sqlalchemy.engine import Connection, Engine

from nvc.service.bundle import BundleError, BundleFiles, extract
from nvc.service.db import (
    artifact_kinds,
    artifacts,
    captures,
    job_checks,
    job_metrics,
    job_warnings,
    jobs,
    now,
)
from nvc.service.retention import purge_expired
from nvc.service.settings import Settings
from nvc.service.storage import LocalStore

log = logging.getLogger("nvc.worker")

PACKAGE = ("map.glb", "collision.glb", "manifest.json", "bounds.json", "report.json")

MAX_ATTEMPTS = 2
MEMORY_LIMIT_BYTES = 6 * 1024**3
# Jobs of a worker that died are looked for this often, the retention purge runs daily.
REQUEUE_EVERY_SEC = 60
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


def claim(engine: Engine) -> str | None:
    """Mark the oldest queued job as running; concurrent workers skip locked rows."""
    with engine.begin() as conn:
        row = conn.execute(
            select(jobs.c.id)
            .where(jobs.c.status == "queued")
            .order_by(jobs.c.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).first()
        if row is None:
            return None
        conn.execute(
            update(jobs)
            .where(jobs.c.id == row.id)
            .values(status="running", started_at=now(), attempts=jobs.c.attempts + 1)
        )
        return row.id


def requeue_stale(engine: Engine, older_than_sec: int) -> int:
    """Jobs left running by a dead worker go back to the queue, or fail after MAX_ATTEMPTS."""
    stale = (jobs.c.status == "running") & (
        jobs.c.started_at < now() - timedelta(seconds=older_than_sec)
    )
    with engine.begin() as conn:
        conn.execute(
            update(jobs)
            .where(stale, jobs.c.attempts >= MAX_ATTEMPTS)
            .values(
                status="fail",
                failure_code=SERVICE_ERROR,
                detail="worker stopped during the build twice",
                finished_at=now(),
            )
        )
        result = conn.execute(
            update(jobs)
            .where(stale, jobs.c.attempts < MAX_ATTEMPTS)
            .values(status="queued", started_at=None)
        )
        return result.rowcount


def _finish(conn: Connection, job_id: str, **values: Any) -> None:
    if values.get("detail"):
        values["detail"] = values["detail"][:MAX_DETAIL]
    conn.execute(update(jobs).where(jobs.c.id == job_id).values(finished_at=now(), **values))


def fail(engine: Engine, job_id: str, code: str, detail: str, method: str | None = None) -> None:
    with engine.begin() as conn:
        _finish(conn, job_id, status="fail", failure_code=code, detail=detail, method=method)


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


def _save_checks(conn: Connection, job_id: str, results: Any) -> None:
    rows = [
        {"job_id": job_id, "check_code": item.code, "passed": item.passed, "detail": item.detail}
        for item in results
        if item.applicable
    ]
    if rows:
        conn.execute(insert(job_checks), rows)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_job(engine: Engine, store: LocalStore, job_id: str, build: Builder) -> str:
    """Build one claimed job and record its outcome. Returns the final status."""
    from nvc.quality import evaluate_package

    with engine.begin() as conn:
        capture_key = conn.execute(
            select(captures.c.storage_key)
            .select_from(jobs.join(captures, jobs.c.capture_id == captures.c.id))
            .where(jobs.c.id == job_id)
        ).scalar_one()
        kinds = set(conn.execute(select(artifact_kinds.c.name)).scalars())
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
            with engine.begin() as conn:
                _save_checks(conn, job_id, quality.results)
                _finish(
                    conn,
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
            with engine.begin() as conn:
                conn.execute(insert(job_metrics).values(job_id=job_id, **metrics))
                if warnings:
                    conn.execute(
                        insert(job_warnings),
                        [
                            {"job_id": job_id, "position": index, "message": text}
                            for index, text in enumerate(warnings)
                        ],
                    )
                _save_checks(conn, job_id, quality.results)
                conn.execute(insert(artifacts), stored)
                _finish(conn, job_id, status="success", method=method)
        except Exception:
            # The job was erased or purged while it was being built, or the database failed:
            # no row points at these files, so they must not stay in the store.
            store.delete_prefix(f"packages/{job_id}")
            raise
        return "success"


def run_forever(settings: Settings, engine: Engine, poll_sec: float = 2.0) -> None:
    store = LocalStore(settings.storage_dir / "objects")
    build = subprocess_builder(settings.job_timeout_sec)
    log.info("worker ready")
    next_requeue = next_purge = time.monotonic()
    while True:
        moment = time.monotonic()
        if moment >= next_requeue:
            stale = requeue_stale(engine, settings.stale_job_sec)
            if stale:
                log.warning("requeued %d stale jobs", stale)
            next_requeue = moment + REQUEUE_EVERY_SEC
        if moment >= next_purge:
            _purge(engine, store, settings.retention_days)
            next_purge = moment + PURGE_EVERY_SEC
        job_id = claim(engine)
        if job_id is None:
            time.sleep(poll_sec)
            continue
        log.info("building %s", job_id)
        started = time.monotonic()
        try:
            status = run_job(engine, store, job_id, build)
        except Exception as exc:  # noqa: BLE001 - a broken bundle must not stop the worker
            log.exception("job %s could not be built", job_id)
            fail(engine, job_id, SERVICE_ERROR, str(exc))
            status = "fail"
        log.info("%s %s in %.0f s", job_id, status, time.monotonic() - started)


def _purge(engine: Engine, store: LocalStore, retention_days: int) -> None:
    """The daily retention purge; a failure is logged and tried again the next day."""
    try:
        deleted = purge_expired(engine, store, retention_days)
    except Exception:  # noqa: BLE001 - the purge must not stop the builds
        log.exception("retention purge failed")
        return
    log.info("retention purge: %d captures, %d files", deleted.captures, deleted.files)
