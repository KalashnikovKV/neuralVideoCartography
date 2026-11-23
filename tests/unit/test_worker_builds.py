"""The build worker: the build process, the rules of an outcome, a job built twice at once."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402
from helpers import MemoryCache  # noqa: E402
from pika.exceptions import AMQPConnectionError  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.engine import Engine  # noqa: E402
from test_service import (  # noqa: E402
    QUALITY_OK,
    browser,
    bundle_bytes,
    device,
    fake_package,
    run_queued,
    upload,
)

from nvc.checksum import SizeExceeded, sha256_file, sha256_stream  # noqa: E402
from nvc.quality import CriterionResult, QualityReport  # noqa: E402
from nvc.service import build_job, queue, worker  # noqa: E402
from nvc.service.bundle import BundleFiles  # noqa: E402
from nvc.service.cache import JobLists  # noqa: E402
from nvc.service.db import artifacts, captures, connect, jobs  # noqa: E402
from nvc.service.domain import builds  # noqa: E402
from nvc.service.logs import JsonFormatter, job_context  # noqa: E402
from nvc.service.repositories import units_of_work  # noqa: E402
from nvc.service.settings import Settings  # noqa: E402
from nvc.service.storage import LocalStore  # noqa: E402

FILES = BundleFiles(Path("video.mp4"), Path("poses.json"), Path("metadata.json"))


def build_ok(_: BundleFiles, out: Path) -> builds.BuildOutcome:
    fake_package(out)
    return builds.BuildOutcome()


@pytest.fixture()
def quality_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    import nvc.quality

    monkeypatch.setattr(nvc.quality, "evaluate_package", lambda _: QUALITY_OK)


def owner_of(engine: Engine, job_id: str) -> str:
    with engine.begin() as conn:
        return conn.execute(
            select(captures.c.owner_id)
            .select_from(jobs.join(captures, jobs.c.capture_id == captures.c.id))
            .where(jobs.c.id == job_id)
        ).scalar_one()


def status_of(engine: Engine, job_id: str) -> str:
    with engine.begin() as conn:
        return conn.execute(select(jobs.c.status).where(jobs.c.id == job_id)).scalar_one()


# --- The rules of an outcome (domain/builds.py) --------------------------------------------


def test_a_failure_is_named_by_its_code_not_by_its_class() -> None:
    rejected = builds.BuildOutcome("PoseValidationError", "no pose", code="bad_poses")
    assert builds.reason(rejected) == "bad_poses"
    # Without a code, or with a code the service does not know: the service's fault.
    assert builds.reason(builds.BuildOutcome("PoseValidationError", "no pose")) == "service_error"
    assert builds.reason(builds.BuildOutcome("NewError", "x", code="made_up")) == "service_error"
    assert builds.reason(builds.BuildOutcome("timeout", "killed")) == "timeout"
    assert builds.reason(builds.BuildOutcome("crash", "exited")) == "service_error"
    assert builds.capture_rejected(rejected)
    assert builds.detail("x" * 5000) == "x" * builds.MAX_DETAIL


def test_a_package_is_refused_by_its_report_or_by_its_budgets() -> None:
    assert builds.not_walkable({"status": "success"}) is None
    assert builds.not_walkable({"status": "fail", "errors": ["low coverage", "no floor"]}) == (
        "low coverage; no floor"
    )
    assert builds.not_walkable({"status": "fail"}) == "report status is fail"
    assert builds.over_budget(QUALITY_OK) is None
    failed = QualityReport(results=(CriterionResult("Q2", False, True, "61204 triangles"),))
    assert builds.over_budget(failed) == "Q2: 61204 triangles"


def test_metrics_come_from_the_meshes_the_checks_loaded() -> None:
    bounds = {"min": [-0.4, 0.0, -0.39], "max": [0.4, 0.12, 0.39]}
    report = {"coverage": 0.91234, "frame_count": 48, "warnings": ["uneven floor", ""]}
    row, warnings = builds.metrics(report, bounds, QUALITY_OK, map_bytes=10, collision_bytes=5)
    assert (row["visual_triangles"], row["collision_triangles"]) == (12, 12)
    assert (row["zone_x_m"], row["zone_z_m"], row["height_m"]) == (0.8, 0.78, 0.12)
    assert (row["map_bytes"], row["coverage"], warnings) == (10, 0.912, ["uneven floor"])
    with pytest.raises(ValueError, match="did not load"):
        builds.metrics(report, bounds, QualityReport(results=()), map_bytes=1, collision_bytes=1)


# --- The build process (build_job.py) ------------------------------------------------------


def run_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, build_map: Callable[..., Any], *extra: str
) -> dict[str, Any]:
    import nvc.pipeline

    monkeypatch.setattr(nvc.pipeline, "build_map", build_map)
    outcome = tmp_path / "outcome.json"
    files = [str(tmp_path / name) for name in ("v.mp4", "p.json", "m.json", "out")]
    build_job.main([*files, str(outcome), *extra])
    return json.loads(outcome.read_text())


@pytest.fixture()
def no_photo(monkeypatch: pytest.MonkeyPatch) -> None:
    import nvc.service.capture_frame

    monkeypatch.setattr(nvc.service.capture_frame, "write_capture_frame", lambda *_: True)


def test_the_build_process_reports_the_reason_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_photo: None
) -> None:
    from nvc.reconstruct.poses import PoseValidationError

    def rejected(*_: object, **__: object) -> None:
        raise PoseValidationError("No pose within 0.25s")

    def broken(*_: object, **__: object) -> None:
        raise MemoryError("out of memory")

    assert run_child(tmp_path, monkeypatch, rejected) == {
        "error": "PoseValidationError",
        "code": "bad_poses",
        "message": "No pose within 0.25s",
    }
    assert run_child(tmp_path, monkeypatch, broken) == {
        "error": "MemoryError",
        "message": "out of memory",
    }


def test_a_photo_that_fails_does_not_fail_the_map(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import nvc.service.capture_frame

    def broken_photo(*_: object) -> bool:
        raise RuntimeError("cannot decode the middle frame")

    monkeypatch.setattr(nvc.service.capture_frame, "write_capture_frame", broken_photo)
    assert run_child(tmp_path, monkeypatch, lambda *_, **__: None) == {"error": None}
    assert "capture photo skipped: RuntimeError: cannot decode" in capsys.readouterr().err


def test_the_memory_limit_is_set_before_the_pipeline_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_photo: None
) -> None:
    import resource

    calls: list[object] = []
    monkeypatch.setattr(build_job.sys, "platform", "linux")
    monkeypatch.setattr(resource, "setrlimit", lambda kind, limits: calls.append((kind, limits)))
    run_child(tmp_path, monkeypatch, lambda *_, **__: calls.append("build"), "1024")
    assert calls == [(resource.RLIMIT_AS, (1024, 1024)), "build"]

    calls.clear()
    run_child(tmp_path, monkeypatch, lambda *_, **__: calls.append("build"))
    assert calls == ["build"]  # no limit given (the command line of a local build)


def fake_run(
    monkeypatch: pytest.MonkeyPatch,
    *,
    returncode: int = 0,
    output: bytes = b"",
    outcome: dict[str, Any] | None = None,
    timeout: bool = False,
) -> list[list[str]]:
    """subprocess.run of the worker, without a process."""
    commands: list[list[str]] = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        commands.append(command)
        assert "preexec_fn" not in kwargs and kwargs["stderr"] == subprocess.STDOUT
        assert not any(key.startswith("NVC_") for key in kwargs["env"])
        if timeout:
            raise subprocess.TimeoutExpired(command, kwargs["timeout"], output=output)
        if outcome is not None:
            Path(command[-2]).write_text(json.dumps(outcome))
        return subprocess.CompletedProcess(command, returncode, stdout=output)

    monkeypatch.setattr(worker.subprocess, "run", run)
    return commands


def test_the_build_process_gets_its_memory_limit_and_a_success_logs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    commands = fake_run(monkeypatch, outcome={"error": None}, output=b"building\n")
    build = worker.subprocess_builder(60, memory_limit_bytes=1234)
    with caplog.at_level(logging.WARNING, logger="nvc.worker"):
        assert build(FILES, tmp_path / "package") == builds.BuildOutcome()
    assert commands[0][-2:] == [str(tmp_path / "outcome.json"), "1234"]
    assert caplog.records == []


def test_a_failed_build_logs_the_end_of_its_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    lines = b"".join(f"line {index}\n".encode() for index in range(50))
    build = worker.subprocess_builder(60)
    caplog.set_level(logging.WARNING, logger="nvc.worker")

    fake_run(monkeypatch, returncode=-9, output=lines)
    assert build(FILES, tmp_path / "crash" / "package") == builds.BuildOutcome(
        "crash", "build process exited with code -9 without an outcome"
    )
    [record] = caplog.records
    assert record.__dict__["output"].splitlines() == [f"line {i}" for i in range(30, 50)]

    caplog.clear()
    fake_run(monkeypatch, timeout=True, output=lines)
    assert build(FILES, tmp_path / "timeout" / "package").error == "timeout"
    assert caplog.records[0].__dict__["output"].endswith("line 49")

    caplog.clear()
    rejected = {"error": "ZoneCropError", "code": "no_zone", "message": "empty"}
    (tmp_path / "rejected").mkdir()
    fake_run(monkeypatch, outcome=rejected, output=lines)
    assert build(FILES, tmp_path / "rejected" / "package") == builds.BuildOutcome(
        "ZoneCropError", "empty", "no_zone"
    )
    assert len(caplog.records) == 1


def test_a_real_build_process_reports_a_capture_it_cannot_read(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    files = BundleFiles(missing / "video.mp4", missing / "poses.json", missing / "metadata.json")
    outcome = worker.subprocess_builder(120)(files, tmp_path / "package")
    assert outcome.error is not None and outcome.error not in ("crash", "timeout")


# --- The consumer loop ----------------------------------------------------------------------


class Heartbeats:
    """A broker connection that answers heartbeats, or fails after ``fail_after`` of them."""

    def __init__(self, fail_after: int | None = None) -> None:
        self.fail_after = fail_after
        self.calls = 0

    def keep_alive(self, seconds: int) -> None:
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            raise AMQPConnectionError("connection reset by the broker")
        time.sleep(0.01)


def test_a_lost_broker_waits_for_the_build_before_it_reconnects() -> None:
    finished = threading.Event()

    def build() -> None:
        time.sleep(0.2)
        finished.set()

    with pytest.raises(AMQPConnectionError):
        worker._while_alive(Heartbeats(fail_after=1), build)  # type: ignore[arg-type]
    # The worker reconnects only after this: a second build of the job cannot start beside it.
    assert finished.is_set()


def test_lines_logged_during_a_build_carry_the_job_id() -> None:
    lines: list[dict[str, Any]] = []

    class Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            # Formatted where it is logged, in the build thread, as the JSON handler does.
            lines.append(json.loads(JsonFormatter().format(record)))

    logger = logging.getLogger("nvc.worker")
    handler, level = Collect(), logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        with job_context("job_0123456789ab"):
            build = lambda: logger.info("inside the build")  # noqa: E731
            worker._while_alive(Heartbeats(), build)  # type: ignore[arg-type]
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
    assert [line.get("job_id") for line in lines] == ["job_0123456789ab"]


# --- Claims: a live build is never doubled ------------------------------------------------


def test_a_claim_names_the_owner_and_leaves_a_live_build_alone(
    client: TestClient, settings: Settings
) -> None:
    job_id = upload(client, bundle_bytes(), device(client)).json()["id"]
    engine = connect(settings.database_url)
    owner = owner_of(engine, job_id)
    lists = JobLists(MemoryCache())

    assert worker.claim(engine, job_id) == owner
    # The broker gives the message again while the build may still be alive: left alone.
    assert worker.claim(engine, job_id, redelivered=True, lists=lists) is None
    assert status_of(engine, job_id) == "running"
    # Once it has been running longer than the stale time, it is built again ...
    assert worker.claim(engine, job_id, redelivered=True, stale_sec=0) == owner
    # ... and after MAX_ATTEMPTS it fails, but only once that build is stale too.
    assert worker.claim(engine, job_id, redelivered=True, lists=lists) is None
    assert status_of(engine, job_id) == "running"
    assert worker.claim(engine, job_id, redelivered=True, stale_sec=0, lists=lists) is None
    assert status_of(engine, job_id) == "fail"
    assert lists.cache.get_many([f"nvc:jobs:version:{owner}"]) == ["1"]


def test_a_build_that_ends_after_another_stored_the_job_keeps_its_files(
    client: TestClient, settings: Settings, quality_passes: None
) -> None:
    phone = device(client)
    job_id = upload(client, bundle_bytes(), phone).json()["id"]
    engine = connect(settings.database_url)
    store = LocalStore(settings.storage_dir / "objects")
    assert worker.handle(engine, store, job_id, build_ok) == "success"

    # A build of the same job that ran beside it ends now: it cannot record the result again
    # and must not delete the files the first build's rows point at.
    assert worker.run_job(engine, store, job_id, build_ok) == builds.Finished("success")
    assert status_of(engine, job_id) == "success"
    browser(client, phone)
    assert client.get(f"/api/jobs/{job_id}/files/map.glb").status_code == 200


def test_a_success_loads_no_mesh_and_takes_checksums_from_the_manifest(
    client: TestClient, settings: Settings, quality_passes: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    import trimesh

    job_id = upload(client, bundle_bytes(), device(client)).json()["id"]

    def builder(_: BundleFiles, out: Path) -> builds.BuildOutcome:
        fake_package(out)
        manifest = json.loads((out / "manifest.json").read_text())
        manifest["checksums"] = {"map.glb": "a" * 64}
        (out / "manifest.json").write_text(json.dumps(manifest))
        return builds.BuildOutcome()

    def no_loading(*_: object, **__: object) -> None:
        raise AssertionError("the meshes were loaded again")

    monkeypatch.setattr(trimesh, "load", no_loading)
    assert run_queued(settings, builder) == "success"
    with connect(settings.database_url).begin() as conn:
        rows = conn.execute(
            select(artifacts.c.kind, artifacts.c.sha256).where(artifacts.c.job_id == job_id)
        ).all()
    checksums = {kind: sha for kind, sha in rows}
    store = LocalStore(settings.storage_dir / "objects")
    assert checksums["map.glb"] == "a" * 64  # as the manifest states it
    collision = store.path(f"packages/{job_id}/collision.glb")
    assert checksums["collision.glb"] == sha256_file(collision)  # not in the manifest: hashed


# --- Small parts --------------------------------------------------------------------------


def test_one_checksum_for_files_and_streams(tmp_path: Path) -> None:
    data = os.urandom(3 * 1024 * 1024 + 5)
    path = tmp_path / "capture.zip"
    path.write_bytes(data)
    assert sha256_file(path) == hashlib.sha256(data).hexdigest()

    copy = io.BytesIO()
    assert sha256_stream(io.BytesIO(data), copy_to=copy) == (
        hashlib.sha256(data).hexdigest(),
        len(data),
    )
    assert copy.getvalue() == data
    with pytest.raises(SizeExceeded):
        sha256_stream(io.BytesIO(data), max_bytes=len(data) - 1)


def test_the_broker_connection_gives_up_within_seconds() -> None:
    url = "amqp://user:secret@localhost/%2F"
    parameters = queue.connection_parameters(url)
    assert parameters.socket_timeout == parameters.stack_timeout == 5
    assert parameters.blocked_connection_timeout == 5
    assert queue.RabbitQueue(url).parameters.blocked_connection_timeout == 5
    assert queue.Consumer(url).parameters.socket_timeout == 5


def test_a_session_factory_is_made_once_per_engine(settings: Settings) -> None:
    engine = connect(settings.database_url)
    assert units_of_work(engine) is units_of_work(engine)


def failure_of(settings: Settings, job_id: str) -> tuple[str, str | None]:
    with connect(settings.database_url).begin() as conn:
        row = conn.execute(select(jobs).where(jobs.c.id == job_id)).one()
    return row.status, row.failure_code


def test_a_package_that_fails_its_report_or_its_budgets_is_no_map(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import nvc.quality

    phone = device(client)
    walk = upload(client, bundle_bytes(salt="walk"), phone).json()["id"]

    def not_walkable(_: BundleFiles, out: Path) -> builds.BuildOutcome:
        fake_package(out)
        (out / "report.json").write_text(json.dumps({"status": "fail", "errors": ["no floor"]}))
        return builds.BuildOutcome()

    assert run_queued(settings, not_walkable) == "fail"
    assert failure_of(settings, walk) == ("fail", "not_walkable")

    heavy = upload(client, bundle_bytes(salt="heavy"), phone).json()["id"]
    failed = QualityReport(results=(CriterionResult("Q2", False, True, "61204 triangles"),))
    monkeypatch.setattr(nvc.quality, "evaluate_package", lambda _: failed)
    assert run_queued(settings, build_ok) == "fail"
    assert failure_of(settings, heavy) == ("fail", "over_budget")


def test_a_capture_missing_from_the_store_is_a_service_error(
    client: TestClient, settings: Settings
) -> None:
    job_id = upload(client, bundle_bytes(), device(client)).json()["id"]
    LocalStore(settings.storage_dir / "objects").delete_prefix(f"captures/{job_id}.zip")
    assert run_queued(settings, build_ok) == "fail"
    assert failure_of(settings, job_id) == ("fail", "service_error")
