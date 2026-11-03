"""Build worker: takes the oldest queued job, builds the package, stores the result.

A rejected capture ends as ``fail`` with a one-phrase reason and no package. A
package that misses the quality budgets is also a ``fail``: it is never handed out
as a map. Each build runs in a child process with a time and memory limit; a job that
took the worker down twice is failed instead of being retried forever.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import select, update
from sqlalchemy.engine import Engine

from nvc.service.bundle import BundleError, BundleFiles, extract
from nvc.service.db import jobs, now
from nvc.service.settings import Settings
from nvc.service.storage import LocalStore

log = logging.getLogger("nvc.worker")

PACKAGE = ("map.glb", "collision.glb", "manifest.json", "bounds.json", "report.json")

MAX_ATTEMPTS = 2
MEMORY_LIMIT_BYTES = 6 * 1024**3

REASONS = {
    "PosesRequiredError": "В съёмке нет поз камеры: пересними участок.",
    "PoseValidationError": "Позы камеры повреждены или не совпадают с видео: пересними участок.",
    "DepthBundleError": "Кадры глубины LiDAR повреждены или не совпадают с видео.",
    "ZoneCropError": "Зона 80×80 см не найдена в съёмке: обойди участок ещё раз.",
    "ReconstructionError": "Не удалось восстановить поверхность: пересними участок медленнее.",
}
INTERNAL_REASON = "Сборка прервалась из-за ошибки сервиса. Отправь съёмку ещё раз позже."
TIMEOUT_REASON = "Сборка не уложилась в отведённое время: пересними участок короче."


@dataclass(frozen=True)
class BuildOutcome:
    """``error`` is the pipeline exception class name, ``timeout`` or None on success."""

    error: str | None = None
    message: str = ""


Builder = Callable[[BundleFiles, Path], BuildOutcome]


def _limit_memory() -> None:
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT_BYTES, MEMORY_LIMIT_BYTES))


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
                reason=INTERNAL_REASON,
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


def _finish(engine: Engine, job_id: str, **values: Any) -> None:
    with engine.begin() as conn:
        conn.execute(update(jobs).where(jobs.c.id == job_id).values(finished_at=now(), **values))


def _triangles(path: Path) -> int:
    import trimesh

    mesh = trimesh.load(path, force="mesh")
    assert isinstance(mesh, trimesh.Trimesh)
    return len(mesh.faces)


def _metrics(out: Path) -> dict[str, Any]:
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    bounds = json.loads((out / "bounds.json").read_text(encoding="utf-8"))
    size = [hi - lo for lo, hi in zip(bounds["min"], bounds["max"])]
    return {
        "visual_triangles": _triangles(out / "map.glb"),
        "collision_triangles": _triangles(out / "collision.glb"),
        "map_bytes": (out / "map.glb").stat().st_size,
        "collision_bytes": (out / "collision.glb").stat().st_size,
        "zone_m": [round(size[0], 3), round(size[2], 3)],
        "height_m": round(size[1], 3),
        "coverage": report.get("coverage"),
        "frame_count": report.get("frame_count"),
        "warnings": report.get("warnings", []),
    }


def _upright_turn(poses: Path) -> int | None:
    """cv2 rotate code that turns the sensor-landscape frame upright, from the middle pose.

    ARKit writes frames in sensor orientation whatever way the phone was held; world up
    projected on the camera x/y axes tells which image edge is the top.
    """
    import cv2

    from nvc.reconstruct.poses import load_pose_bundle

    try:
        frames = load_pose_bundle(poses).frames
    except Exception:  # noqa: BLE001 - the photo is a convenience, not part of the package
        return None
    if not frames:
        return None
    transform = frames[len(frames) // 2].transform
    right, up = transform[1, 0], transform[1, 1]
    if abs(up) >= abs(right):
        return None if up > 0 else cv2.ROTATE_180
    return cv2.ROTATE_90_COUNTERCLOCKWISE if right > 0 else cv2.ROTATE_90_CLOCKWISE


def _frame(video: Path, poses: Path, target: Path) -> bool:
    """Middle frame of the clip, upright, for the photo next to the walk."""
    try:
        import cv2
    except ImportError:
        return False
    capture = cv2.VideoCapture(str(video))
    total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    capture.set(cv2.CAP_PROP_POS_FRAMES, max(total // 2, 0))
    ok, image = capture.read()
    capture.release()
    if not ok:
        return False
    turn = _upright_turn(poses)
    if turn is not None:
        image = cv2.rotate(image, turn)
    height, width = image.shape[:2]
    if width > 960:
        image = cv2.resize(image, (960, round(height * 960 / width)))
    return bool(cv2.imwrite(str(target), image, [cv2.IMWRITE_JPEG_QUALITY, 85]))


def _reason(outcome: BuildOutcome) -> str:
    if outcome.error == "timeout":
        return TIMEOUT_REASON
    return REASONS.get(outcome.error or "", INTERNAL_REASON)


def run_job(engine: Engine, store: LocalStore, job_id: str, build: Builder) -> str:
    """Build one claimed job and record its outcome. Returns the final status."""
    from nvc.quality import evaluate_package

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        capture = work / "capture.zip"
        store.fetch(f"captures/{job_id}.zip", capture)
        try:
            files = extract(capture, work / "bundle")
        except (BundleError, FileNotFoundError) as exc:
            _finish(engine, job_id, status="fail", reason=INTERNAL_REASON, detail=str(exc))
            return "fail"
        out = work / "package"
        outcome = build(files, out)
        if outcome.error is not None:
            if outcome.error not in REASONS:
                log.error("job %s: %s %s", job_id, outcome.error, outcome.message)
            _finish(
                engine,
                job_id,
                status="fail",
                reason=_reason(outcome),
                detail=f"{outcome.error}: {outcome.message}",
            )
            return "fail"

        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        method = manifest.get("reconstruction_method")
        report = json.loads((out / "report.json").read_text(encoding="utf-8"))
        if report.get("status") == "fail":
            detail = "; ".join(report.get("errors", [])) or "report status is fail"
            _finish(
                engine,
                job_id,
                status="fail",
                method=method,
                reason="Съёмка не дала проходимой поверхности: пересними участок.",
                detail=detail,
            )
            return "fail"

        quality = evaluate_package(out)
        if not quality.ok:
            failures = "; ".join(f"{item.code}: {item.detail}" for item in quality.failures())
            _finish(
                engine,
                job_id,
                status="fail",
                method=method,
                reason="Карта не уложилась в игровой бюджет, пакет не выдан.",
                detail=failures,
            )
            return "fail"

        metrics = _metrics(out)
        _frame(files.video, files.poses, out / "frame.jpg")
        with zipfile.ZipFile(out / "package.zip", "w", zipfile.ZIP_DEFLATED) as package:
            for name in PACKAGE:
                package.write(out / name, name)
        for path in out.iterdir():
            if path.is_file():
                store.put(f"packages/{job_id}/{path.name}", path)
        _finish(engine, job_id, status="success", method=method, metrics=metrics)
        return "success"


def run_forever(settings: Settings, engine: Engine, poll_sec: float = 2.0) -> None:
    store = LocalStore(settings.storage_dir / "objects")
    build = subprocess_builder(settings.job_timeout_sec)
    stale = requeue_stale(engine, settings.stale_job_sec)
    if stale:
        log.warning("requeued %d stale jobs", stale)
    log.info("worker ready")
    while True:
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
            _finish(engine, job_id, status="fail", reason=INTERNAL_REASON, detail=str(exc))
            status = "fail"
        log.info("%s %s in %.0f s", job_id, status, time.monotonic() - started)
