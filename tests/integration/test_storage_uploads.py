"""The object store and the way captures reach it: written once, renamed whole, linked."""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select, update  # noqa: E402
from test_service import QUALITY_OK, browser, bundle_bytes, device, run_queued, upload  # noqa: E402
from test_worker_builds import build_ok, owner_of, status_of  # noqa: E402

from nvc.service import bundle, storage  # noqa: E402
from nvc.service.api import create_app  # noqa: E402
from nvc.service.cli import main  # noqa: E402
from nvc.service.db import connect, jobs, now  # noqa: E402
from nvc.service.domain import builds  # noqa: E402
from nvc.service.domain import jobs as domain  # noqa: E402
from nvc.service.domain.errors import TooMany  # noqa: E402
from nvc.service.settings import Settings  # noqa: E402
from nvc.service.storage import INCOMING, LocalStore  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


def crash(*_: object) -> builds.BuildOutcome:
    return builds.BuildOutcome("crash", "build process exited with code -9 without an outcome")


@pytest.fixture()
def restore_logging() -> Iterator[None]:
    """``main`` configures the root logger for a real process; the next test gets it back."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)
    logging.getLogger("pika").setLevel(logging.NOTSET)


# --- The store ------------------------------------------------------------------------------


def test_an_object_appears_whole_or_not_at_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = LocalStore(tmp_path / "objects")
    source = tmp_path / "map.glb"
    source.write_bytes(b"x" * 10)
    store.put("packages/job_1/map.glb", source)
    assert store.path("packages/job_1/map.glb").read_bytes() == b"x" * 10

    def broken_copy(_: Path, target: Path) -> None:
        target.write_bytes(b"half")
        raise OSError("no space left on device")

    monkeypatch.setattr(storage.shutil, "copyfile", broken_copy)
    with pytest.raises(OSError):
        store.put("packages/job_1/collision.glb", source)
    assert not store.path("packages/job_1/collision.glb").exists()
    assert list((store.root / INCOMING).iterdir()) == []
    with pytest.raises(ValueError, match="escapes"):
        store.path("../outside.zip")


def test_a_sample_in_a_workspace_is_a_link_to_the_stored_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = LocalStore(tmp_path / "objects")
    source = tmp_path / "S1.zip"
    source.write_bytes(b"sample capture")
    store.put("captures/sample.zip", source)

    store.copy("captures/sample.zip", "captures/job_a.zip")
    linked = store.path("captures/job_a.zip")
    assert linked.stat().st_ino == store.path("captures/sample.zip").stat().st_ino

    def no_links(*_: object) -> None:
        raise OSError("this volume has no hard links")

    monkeypatch.setattr(storage.os, "link", no_links)
    store.copy("captures/sample.zip", "captures/job_b.zip")
    copied = store.path("captures/job_b.zip")
    assert copied.read_bytes() == b"sample capture"
    assert copied.stat().st_ino != linked.stat().st_ino


# --- Uploads ----------------------------------------------------------------------------


def test_an_upload_is_written_once_on_the_stores_volume(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[Path] = []
    real_open = bundle._open
    monkeypatch.setattr(bundle, "_open", lambda path: opened.append(path) or real_open(path))
    store = LocalStore(settings.storage_dir / "objects")
    phone = device(client)

    job_id = upload(client, bundle_bytes(), phone).json()["id"]

    assert len(opened) == 1  # the zip's directory is read once
    assert opened[0].parent == store.root / INCOMING  # received beside the keys, then renamed
    assert store.path(f"captures/{job_id}.zip").read_bytes() == bundle_bytes()
    assert list((store.root / INCOMING).iterdir()) == []
    # A refused upload leaves nothing behind.
    assert upload(client, bundle_bytes(depth=False, salt="x"), phone).status_code == 400
    assert list((store.root / INCOMING).iterdir()) == []
    assert [path.name for path in (store.root / "captures").iterdir()] == [f"{job_id}.zip"]


def test_the_size_limit_in_the_answer_follows_the_setting(settings: Settings) -> None:
    small = TestClient(create_app(replace(settings, max_upload_bytes=1024 * 1024)))
    phone = device(small)
    answer = {"detail": "The capture file is larger than 1 MB."}

    declared = small.post(
        "/api/jobs", content=b"x", headers={**phone, "Content-Length": str(3 * 1024 * 1024)}
    )
    assert declared.status_code == 413 and declared.json() == answer
    streamed = upload(small, b"\0" * (1024 * 1024 + 10), phone)
    assert streamed.status_code == 413 and streamed.json() == answer
    assert domain.TOO_LARGE == "The capture file is larger than 400 MB."


def test_opening_a_job_restarts_its_retention_at_most_once_an_hour(
    client: TestClient, settings: Settings
) -> None:
    phone = device(client)
    job_id = upload(client, bundle_bytes(), phone).json()["id"]
    engine = connect(settings.database_url)

    def opened(ago: timedelta | None = None) -> object:
        with engine.begin() as conn:
            if ago is not None:
                conn.execute(update(jobs).values(last_opened_at=now() - ago))
            return conn.execute(select(jobs.c.last_opened_at)).scalar_one()

    recent = opened(timedelta(minutes=30))
    assert client.get(f"/api/jobs/{job_id}", headers=phone).status_code == 200
    assert opened() == recent  # a page that polls does not write each time
    opened(timedelta(hours=2))
    client.get(f"/api/jobs/{job_id}", headers=phone)
    assert opened() > now() - timedelta(minutes=1)  # type: ignore[operator]


def test_a_capture_sent_again_is_queued_once_and_within_the_cap(
    client: TestClient, settings: Settings
) -> None:
    phone = device(client)
    job_id = upload(client, bundle_bytes(), phone).json()["id"]
    assert run_queued(settings, crash) == "fail"
    engine = connect(settings.database_url)
    owner = owner_of(engine, job_id)
    service = client.app.state.context.jobs  # type: ignore[attr-defined]

    first = service._queue_again(owner, job_id)
    assert first.created and first.job.status == "queued"
    # A second request that found the job failed a moment ago: it is queued already.
    second = service._queue_again(owner, job_id)
    assert not second.created and second.job.status == "queued"

    # Failed again while the phone filled its three places: no room for it.
    assert run_queued(settings, crash) == "fail"
    for salt in ("a", "b", "c"):
        assert upload(client, bundle_bytes(salt=salt), phone).status_code == 201
    with pytest.raises(TooMany):
        service._queue_again(owner, job_id)
    assert status_of(engine, job_id) == "fail"


# --- Package files --------------------------------------------------------------------------


def test_package_zip_is_an_attachment_named_after_the_job(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import nvc.quality

    monkeypatch.setattr(nvc.quality, "evaluate_package", lambda _: QUALITY_OK)
    phone = device(client)
    job_id = upload(client, bundle_bytes(), phone).json()["id"]
    assert run_queued(settings, build_ok) == "success"
    browser(client, phone)

    package = client.get(f"/api/jobs/{job_id}/files/package.zip")
    assert package.headers["content-type"] == "application/zip"
    disposition = package.headers["content-disposition"]
    assert disposition.startswith("attachment") and f'filename="{job_id}.zip"' in disposition
    glb = client.get(f"/api/jobs/{job_id}/files/map.glb")
    assert glb.headers["content-type"] == "model/gltf-binary"
    assert "content-disposition" not in glb.headers


# --- The service team's commands ------------------------------------------------------------


def test_the_openapi_command_prints_the_committed_document(
    capsys: pytest.CaptureFixture[str], restore_logging: None
) -> None:
    from nvc.service.apidoc import REFERENCE_DIR, SPEC_FILE

    assert main(["openapi"]) == 0
    committed = (ROOT / REFERENCE_DIR / SPEC_FILE).read_text(encoding="utf-8")
    assert capsys.readouterr().out == committed


def test_a_reference_that_cannot_be_recorded_leaves_no_file(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restore_logging: None
) -> None:
    from nvc.service.repositories import Jobs

    sample = tmp_path / "S1.zip"
    sample.write_bytes(bundle_bytes(salt="reference"))
    monkeypatch.setenv("NVC_DATABASE_URL", settings.database_url)
    monkeypatch.setenv("NVC_STORAGE_DIR", str(settings.storage_dir))

    def database_gone(*_: object, **__: object) -> None:
        raise RuntimeError("the database went away")

    monkeypatch.setattr(Jobs, "add", database_gone)
    with pytest.raises(RuntimeError):
        main(["add-reference", str(sample), "--label", "S1"])
    stored = settings.storage_dir / "objects" / "captures"
    assert not stored.exists() or list(stored.iterdir()) == []


def test_files_an_interrupted_upload_left_are_swept_after_a_day(tmp_path: Path) -> None:
    store = LocalStore(tmp_path / "objects")
    assert store.sweep_incoming(60) == 0  # no incoming folder yet
    folder = tmp_path / "objects" / INCOMING
    folder.mkdir()
    old, fresh = folder / "old", folder / "fresh"
    old.write_bytes(b"half a capture")
    fresh.write_bytes(b"still arriving")
    day = 24 * 3600
    moment = 10 * day
    os.utime(old, (moment - 2 * day, moment - 2 * day))
    os.utime(fresh, (moment - 60, moment - 60))

    assert store.sweep_incoming(day, now=moment) == 1
    assert not old.exists() and fresh.exists()


def test_the_daily_purge_sweeps_stray_uploads(
    tmp_path: Path, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    from nvc.service import worker
    from nvc.service.cache import JobLists, NoCache

    store = LocalStore(settings.storage_dir / "objects")
    stray = store.root / INCOMING / "stray"
    stray.parent.mkdir(parents=True, exist_ok=True)
    stray.write_bytes(b"left by a crashed upload")
    long_ago = 0
    os.utime(stray, (long_ago, long_ago))
    with caplog.at_level(logging.INFO, logger="nvc.worker"):
        worker._purge(connect(settings.database_url), store, 90, JobLists(NoCache()))
    assert not stray.exists()
    assert "1 stray uploads" in caplog.text
