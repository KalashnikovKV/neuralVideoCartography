from __future__ import annotations

import io
import json
import zipfile
from datetime import timedelta
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
import logging  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from helpers import next_queued  # noqa: E402
from sqlalchemy import select, text, update  # noqa: E402
from sqlalchemy.engine import Engine  # noqa: E402

from nvc.quality import CriterionResult, QualityReport  # noqa: E402
from nvc.service import bundle, worker  # noqa: E402
from nvc.service.api import SESSION_COOKIE  # noqa: E402
from nvc.service.bundle import missing_parts  # noqa: E402
from nvc.service.cli import main  # noqa: E402
from nvc.service.db import connect, jobs, links, now  # noqa: E402
from nvc.service.domain import access, builds  # noqa: E402
from nvc.service.domain.jobs import BEING_BUILT  # noqa: E402
from nvc.service.logs import JsonFormatter, job_context, redact_link_token  # noqa: E402
from nvc.service.repositories import units_of_work  # noqa: E402
from nvc.service.settings import Settings  # noqa: E402
from nvc.service.storage import LocalStore  # noqa: E402


def bundle_bytes(*, depth: bool = True, folder: str = "", salt: str = "") -> bytes:
    """The same arguments give the same bytes: every entry has a fixed date, not the current time
    (two zips made across a 2-second boundary would otherwise differ and look like new captures)."""
    buffer = io.BytesIO()

    def entry(name: str, data: str | bytes) -> None:
        archive.writestr(zipfile.ZipInfo(f"{folder}{name}", date_time=(2026, 1, 1, 0, 0, 0)), data)

    with zipfile.ZipFile(buffer, "w") as archive:
        entry("video.mp4", b"video" + salt.encode())
        entry("poses.json", "{}")
        entry("metadata.json", "{}")
        if depth:
            entry("depth/index.json", "{}")
    return buffer.getvalue()


def device(client: TestClient) -> dict[str, str]:
    key = client.post("/api/devices").json()["device_key"]
    return {"Authorization": f"Bearer {key}"}


def link_token(settings: Settings, phone: dict[str, str]) -> str:
    """A one-time link as the service team issues it (`nvc-service login-link`)."""
    with units_of_work(connect(settings.database_url)).begin() as db:
        owner = access.owner_for_device_key(db, phone["Authorization"].split(" ", 1)[1])
        assert owner is not None
        return access.create_login_link(db, owner, settings.login_link_ttl_sec)


def redeem(client: TestClient, token: str):  # noqa: ANN201
    return client.post("/api/auth/redeem", json={"token": token})


def browser(client: TestClient, phone: dict[str, str]) -> TestClient:
    """Sign the test client's browser in by pairing it with the phone, as a user does."""
    code = client.post("/api/pairings").json()["code"]
    assert (
        client.post("/api/pairings/approve", json={"code": code}, headers=phone).status_code == 204
    )
    assert client.post("/api/pairings/claim").json() == {"status": "connected"}
    return client


def upload(client: TestClient, data: bytes, headers: dict[str, str] | None = None):  # noqa: ANN201
    return client.post(
        "/api/jobs", files={"bundle": ("capture.zip", data, "application/zip")}, headers=headers
    )


def test_missing_parts_reads_root_or_one_folder() -> None:
    def names(data: bytes) -> list[str]:
        return zipfile.ZipFile(io.BytesIO(data)).namelist()

    assert missing_parts(names(bundle_bytes())) == []
    assert missing_parts(names(bundle_bytes(folder="capture/"))) == []
    assert missing_parts(names(bundle_bytes(depth=False))) == ["LiDAR depth"]


def test_capture_info_keeps_only_values_the_table_accepts(tmp_path: Path) -> None:
    def info(metadata: object, depth_files: int = 2) -> dict:
        path = tmp_path / "capture.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("capture/metadata.json", json.dumps(metadata))
            archive.writestr("capture/depth/index.json", "{}")
            for index in range(depth_files):
                archive.writestr(f"capture/depth/{index:06d}.depth", b"x")
        return bundle.read_bundle(path).info

    good = {"duration_sec": 18.456, "video_width": 1920, "video_height": 1440}
    assert info(good) == {
        "duration_sec": 18.46,
        "video_width": 1920,
        "video_height": 1440,
        "depth_frames": 2,
    }
    odd = {"duration_sec": 9999.999, "video_width": True, "video_height": "1440"}
    assert info(odd, 0) == {
        "duration_sec": None,
        "video_width": None,
        "video_height": None,
        "depth_frames": 0,
    }
    assert info(["not", "an", "object"])["duration_sec"] is None


def test_health_answers_without_session(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_upload_rejects_incomplete_bundle(client: TestClient) -> None:
    response = upload(client, bundle_bytes(depth=False), device(client))
    assert response.status_code == 400
    assert response.json()["detail"]["missing"] == ["LiDAR depth"]


def test_same_capture_returns_the_existing_job(client: TestClient) -> None:
    phone = device(client)
    first = upload(client, bundle_bytes(), phone)
    again = upload(client, bundle_bytes(), phone)
    assert first.status_code == 201 and first.json()["status"] == "queued"
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]


def test_same_capture_after_a_failure_is_built_again(
    client: TestClient, settings: Settings
) -> None:
    phone = device(client)
    job_id = upload(client, bundle_bytes(), phone).json()["id"]

    def crash(*_: object) -> builds.BuildOutcome:
        return builds.BuildOutcome("crash", "build process exited with code -9 without an outcome")

    assert run_queued(settings, crash) == "fail"

    again = upload(client, bundle_bytes(), phone)
    assert again.status_code == 201
    assert again.json()["id"] == job_id
    assert again.json()["status"] == "queued" and again.json()["reason"] is None
    engine = connect(settings.database_url)
    assert next_queued(engine) == job_id
    assert worker.claim(engine, job_id)


def test_a_capture_keeps_the_version_of_the_terms_its_sender_accepted(
    client: TestClient, settings: Settings
) -> None:
    phone = device(client)
    agreed = client.post(
        "/api/jobs",
        files={"bundle": ("capture.zip", bundle_bytes(), "application/zip")},
        data={"terms": "2026-11-26"},
        headers=phone,
    ).json()["id"]
    unknown = upload(client, bundle_bytes(salt="before the terms"), phone).json()["id"]
    with connect(settings.database_url).begin() as conn:
        rows = conn.execute(
            text("SELECT j.id, c.terms_version FROM jobs j JOIN captures c ON c.id = j.capture_id")
        ).all()
    assert {row.id: row.terms_version for row in rows} == {agreed: "2026-11-26", unknown: None}


def test_one_time_link_signs_in_once_and_only_by_post(
    client: TestClient, settings: Settings
) -> None:
    phone = device(client)
    upload(client, bundle_bytes(), phone)
    token = link_token(settings, phone)
    assert client.get(f"/auth/{token}").status_code == 404  # opening the link signs nothing in
    assert redeem(client, token).status_code == 204
    assert client.cookies.get(SESSION_COOKIE)
    assert [job["status"] for job in client.get("/api/jobs").json()] == ["queued"]
    client.cookies.clear()
    assert redeem(client, token).status_code == 410
    assert client.get("/api/jobs").status_code == 401


def test_expired_link_does_not_sign_in(client: TestClient, settings: Settings) -> None:
    token = link_token(settings, device(client))
    engine = connect(settings.database_url)
    with engine.begin() as conn:
        issued = now() - timedelta(minutes=11)
        conn.execute(
            update(links).values(created_at=issued, expires_at=issued + timedelta(minutes=10))
        )
    assert redeem(client, token).status_code == 410


def test_other_owner_job_is_not_found(client: TestClient) -> None:
    job_id = upload(client, bundle_bytes(), device(client)).json()["id"]
    browser(client, device(client))
    assert client.get(f"/api/jobs/{job_id}").status_code == 404
    assert client.get(f"/api/jobs/{job_id}/files/map.glb").status_code == 404


def test_reviewer_builds_a_sample_capture_in_a_private_workspace(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    phone_app = TestClient(client.app, follow_redirects=False)
    phone = device(phone_app)
    private = upload(phone_app, bundle_bytes(salt="private"), phone).json()["id"]
    engine = connect(settings.database_url)
    with units_of_work(engine).begin() as db:
        old = access.replace_test_link(db)
        private_capture = db.execute(
            select(jobs.c.capture_id).where(jobs.c.id == private)
        ).scalar_one()
    sample_zip = Path(settings.storage_dir / "S1.zip")
    sample_zip.write_bytes(bundle_bytes(salt="sample"))
    monkeypatch.setenv("NVC_DATABASE_URL", settings.database_url)
    monkeypatch.setenv("NVC_STORAGE_DIR", str(settings.storage_dir))
    label, note = "S1 · Desk corner", "A good capture: the service builds a walkable map."
    assert main(["add-reference", str(sample_zip), "--label", label, "--note", note]) == 0

    reviewer = client
    assert reviewer.get(f"/t/{old}").headers["location"] == "/maps"
    assert reviewer.get("/api/session").json() == {"kind": "guest", "can_upload": False}
    # A reviewer builds only our samples: an own capture is refused, whatever the page shows.
    refused = upload(reviewer, bundle_bytes(salt="reviewer"))
    assert refused.status_code == 403
    assert refused.json()["detail"] == "Captures are added from the NVC Maps app on a phone."
    assert reviewer.get("/api/jobs").json() == []
    samples = reviewer.get("/api/samples").json()
    assert [(item["label"], item["note"], item["job_id"]) for item in samples] == [
        (label, note, None)
    ]

    built = reviewer.post(f"/api/samples/{samples[0]['id']}/build")
    assert built.status_code == 201
    job = built.json()
    assert job["status"] == "queued" and job["label"] == label
    again = reviewer.post(f"/api/samples/{samples[0]['id']}/build")
    assert again.status_code == 200 and again.json()["id"] == job["id"]
    assert reviewer.get("/api/samples").json()[0]["job_id"] == job["id"]
    assert [item["id"] for item in reviewer.get("/api/jobs").json()] == [job["id"]]
    copied = LocalStore(settings.storage_dir / "objects").root / f"captures/{job['id']}.zip"
    assert copied.read_bytes() == sample_zip.read_bytes()

    # Only sample captures can be built this way: never a phone owner's private capture.
    assert reviewer.post(f"/api/samples/{private_capture}/build").status_code == 404
    assert reviewer.get(f"/api/jobs/{private}").status_code == 404
    # Phone owners do not see the samples; another reviewer has an own empty workspace.
    assert phone_app.get("/api/samples", headers=phone).status_code == 403
    other = TestClient(client.app, follow_redirects=False)
    other.get(f"/t/{old}")
    assert other.get("/api/samples").json()[0]["job_id"] is None
    assert other.get(f"/api/jobs/{job['id']}").status_code == 404

    # A new reviewer link ends every reviewer session; the old link no longer opens anything.
    with units_of_work(engine).begin() as db:
        new = access.replace_test_link(db)
    assert reviewer.get("/api/jobs").status_code == 401
    assert other.get("/api/jobs").status_code == 401
    fresh = TestClient(client.app, follow_redirects=False)
    assert fresh.get(f"/t/{old}").headers["location"] == "/login?link=expired"
    assert fresh.get(f"/t/{new}").headers["location"] == "/maps"


def test_cross_site_post_is_rejected(client: TestClient, settings: Settings) -> None:
    token = link_token(settings, device(client))
    response = client.post(
        "/api/auth/redeem", json={"token": token}, headers={"Origin": "https://evil.example"}
    )
    assert response.status_code == 403
    assert redeem(client, token).status_code == 204


def test_oversized_body_is_rejected_before_parsing(client: TestClient, settings: Settings) -> None:
    phone = device(client)
    too_big = str(settings.max_upload_bytes + 2 * 1024 * 1024)
    response = client.post("/api/jobs", content=b"x", headers={**phone, "Content-Length": too_big})
    assert response.status_code == 413
    assert "The capture file is larger than 400 MB" in response.text


def test_zip_bomb_is_rejected(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bundle, "MAX_UNPACKED_BYTES", 1024)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("video.mp4", b"\0" * 4096)
    response = upload(client, buffer.getvalue(), device(client))
    assert response.status_code == 400
    assert "2 GB" in response.json()["detail"]["message"]


def test_device_registration_is_rate_limited(client: TestClient) -> None:
    codes = [client.post("/api/devices").status_code for _ in range(11)]
    assert codes[:10] == [201] * 10 and codes[10] == 429


def test_active_jobs_are_capped_per_device(client: TestClient) -> None:
    phone = device(client)
    codes = [upload(client, bundle_bytes(salt=str(i)), phone).status_code for i in range(4)]
    assert codes == [201, 201, 201, 429]


def test_security_headers(client: TestClient) -> None:
    response = client.post("/api/devices")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert client.get("/api/docs").status_code == 404


def test_link_tokens_are_kept_out_of_logs() -> None:
    assert redact_link_token("/t/secret") == "/t/***"
    assert redact_link_token("/auth/one-time-token") == "/auth/***"
    assert redact_link_token("/api/jobs/job_1") == "/api/jobs/job_1"


def test_log_lines_are_json_with_the_job_and_extra_fields() -> None:
    record = logging.LogRecord("nvc.worker", logging.INFO, "", 0, "%s done", ("job_1",), None)
    record.duration_ms = 812
    with job_context("job_1"):
        line = json.loads(JsonFormatter().format(record))
    assert line["level"] == "info" and line["logger"] == "nvc.worker"
    assert line["message"] == "job_1 done"
    assert line["job_id"] == "job_1" and line["duration_ms"] == 812
    assert line["time"].endswith("Z")
    assert "request_id" not in line


def test_every_answer_carries_a_request_id_and_one_log_line(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="nvc.api"):
        answer = client.get("/t/secret-token")
    generated = answer.headers["x-request-id"]
    assert len(generated) == 32
    request_lines = [record for record in caplog.records if record.getMessage() == "request"]
    assert len(request_lines) == 1
    line = json.loads(JsonFormatter().format(request_lines[0]))
    assert line["path"] == "/t/***" and line["method"] == "GET"
    assert line["status"] == answer.status_code
    # The test client (httpx) logs its own request; the service's lines never hold the token.
    service_lines = [
        JsonFormatter().format(record) for record in caplog.records if record.name.startswith("nvc")
    ]
    assert service_lines and not any("secret-token" in text for text in service_lines)

    # nginx passes its own id, so one request can be followed through both.
    passed = client.get("/api/health", headers={"X-Request-ID": "nginx-0123456789abcdef"})
    assert passed.headers["x-request-id"] == "nginx-0123456789abcdef"
    odd = client.get("/api/health", headers={"X-Request-ID": "bad id\n"})
    assert odd.headers["x-request-id"] != "bad id\n"


def test_an_unexpected_error_is_a_json_500_with_the_request_id(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*_: object) -> None:
        raise RuntimeError("database driver exploded")

    monkeypatch.setattr(access, "owner_for_device_key", broken)
    with caplog.at_level(logging.ERROR, logger="nvc.api"):
        answer = client.get("/api/jobs", headers={"Authorization": "Bearer some-key"})
    assert answer.status_code == 500
    assert answer.json() == {"detail": "Something went wrong on our side. Try again in a moment."}
    assert "database driver exploded" not in answer.text
    [failure] = [record for record in caplog.records if record.getMessage() == "unhandled error"]
    assert failure.exc_info is not None


def fake_package(out: Path) -> None:
    import trimesh

    out.mkdir(parents=True)
    trimesh.creation.box((0.8, 0.1, 0.8)).export(out / "map.glb")
    trimesh.creation.box((0.8, 0.1, 0.8)).export(out / "collision.glb")
    bounds = {"min": [-0.4, -0.05, -0.4], "max": [0.4, 0.05, 0.4]}
    (out / "bounds.json").write_text(json.dumps(bounds))
    (out / "manifest.json").write_text(json.dumps({"reconstruction_method": "metric_depth_fusion"}))
    (out / "report.json").write_text(json.dumps({"status": "success", "coverage": 0.9}))


# What the quality checks report for the package of fake_package: two boxes of 12 triangles.
QUALITY_OK = QualityReport(
    results=(CriterionResult("Q2", True, True, "12 triangles"),),
    visual_faces=12,
    collision_faces=12,
)


def backdate_start(engine: Engine, job_id: str, hours: int = 1) -> None:
    """The job was taken by a worker that died long ago."""
    with engine.begin() as conn:
        conn.execute(
            update(jobs)
            .where(jobs.c.id == job_id)
            .values(started_at=now() - timedelta(hours=hours))
        )


def run_queued(settings: Settings, builder) -> str:  # noqa: ANN001
    engine = connect(settings.database_url)
    store = LocalStore(settings.storage_dir / "objects")
    job_id = next_queued(engine)
    assert job_id is not None
    assert worker.claim(engine, job_id)
    return worker.run_job(engine, store, job_id, builder).status


def test_worker_success_serves_package(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    phone = device(client)
    job_id = upload(client, bundle_bytes(), phone).json()["id"]

    def builder(_: bundle.BundleFiles, out: Path) -> builds.BuildOutcome:
        fake_package(out)
        return builds.BuildOutcome()

    import nvc.quality

    monkeypatch.setattr(nvc.quality, "evaluate_package", lambda _: QUALITY_OK)
    assert run_queued(settings, builder) == "success"
    assert next_queued(connect(settings.database_url)) is None

    browser(client, phone)
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "success" and job["method"] == "metric_depth_fusion"
    assert job["metrics"]["visual_triangles"] == 12
    assert job["metrics"]["zone_m"] == [0.8, 0.8]
    package = client.get(f"/api/jobs/{job_id}/files/package.zip")
    assert package.status_code == 200
    assert sorted(zipfile.ZipFile(io.BytesIO(package.content)).namelist()) == sorted(worker.PACKAGE)
    assert client.get(f"/api/jobs/{job_id}/files/map.glb").status_code == 200


def test_the_phone_deletes_its_map_with_every_file(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    phone_app = new_client(client)
    phone = device(phone_app)
    job_id = upload(phone_app, bundle_bytes(), phone).json()["id"]

    def builder(_: bundle.BundleFiles, out: Path) -> builds.BuildOutcome:
        fake_package(out)
        return builds.BuildOutcome()

    import nvc.quality

    monkeypatch.setattr(nvc.quality, "evaluate_package", lambda _: QUALITY_OK)
    assert run_queued(settings, builder) == "success"
    objects = settings.storage_dir / "objects"
    capture, package = objects / "captures" / f"{job_id}.zip", objects / "packages" / job_id
    assert capture.is_file() and any(package.iterdir())

    computer = browser(client, phone)
    assert [job["id"] for job in computer.get("/api/jobs").json()] == [job_id]
    url = f"/api/jobs/{job_id}"
    assert computer.delete(url).status_code == 403  # a connected computer cannot delete
    assert new_client(client).delete(url).status_code == 401
    assert phone_app.delete(url, headers=device(new_client(client))).status_code == 404

    assert phone_app.delete(url, headers=phone).status_code == 204
    assert not capture.exists() and not package.exists()
    assert computer.get("/api/jobs").json() == []  # the cached list went with it
    assert phone_app.get(url, headers=phone).status_code == 404
    assert phone_app.delete(url, headers=phone).status_code == 404
    again = upload(phone_app, bundle_bytes(), phone)
    assert again.status_code == 201 and again.json()["id"] != job_id


def test_a_map_being_built_is_not_deleted_and_a_queued_one_is_not_built(
    client: TestClient, settings: Settings
) -> None:
    phone = device(client)
    engine = connect(settings.database_url)
    building = upload(client, bundle_bytes(), phone).json()["id"]
    assert worker.claim(engine, building)
    answer = client.delete(f"/api/jobs/{building}", headers=phone)
    assert answer.status_code == 409 and answer.json() == {"detail": BEING_BUILT}
    assert client.get(f"/api/jobs/{building}", headers=phone).json()["status"] == "running"

    queued = upload(client, bundle_bytes(salt="2"), phone).json()["id"]
    assert client.delete(f"/api/jobs/{queued}", headers=phone).status_code == 204
    assert worker.claim(engine, queued) is None  # its message in the queue is skipped


def test_worker_fail_has_reason_and_no_package(client: TestClient, settings: Settings) -> None:
    phone = device(client)
    job_id = upload(client, bundle_bytes(), phone).json()["id"]

    def builder(*_: object) -> builds.BuildOutcome:
        return builds.BuildOutcome(
            "PoseValidationError", "pose timestamps do not cover the video", code="bad_poses"
        )

    assert run_queued(settings, builder) == "fail"
    browser(client, phone)
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "fail" and len(job["reason"]) <= 120
    assert "camera poses" in job["reason"]
    assert client.get(f"/api/jobs/{job_id}/files/package.zip").status_code == 409
    assert upload(client, bundle_bytes(), phone).json()["status"] == "fail"


def test_worker_timeout_fails_with_reason(client: TestClient, settings: Settings) -> None:
    phone = device(client)
    job_id = upload(client, bundle_bytes(), phone).json()["id"]
    assert run_queued(settings, lambda *_: builds.BuildOutcome("timeout", "killed")) == "fail"
    browser(client, phone)
    reason = client.get(f"/api/jobs/{job_id}").json()["reason"]
    assert reason.startswith("The build took too long")


def test_stale_job_is_retried_once_then_failed(client: TestClient, settings: Settings) -> None:
    job_id = upload(client, bundle_bytes(), device(client)).json()["id"]
    engine = connect(settings.database_url)

    def die_mid_build() -> None:
        assert worker.claim(engine, job_id)
        with engine.begin() as conn:
            conn.execute(update(jobs).values(started_at=now() - timedelta(hours=1)))

    die_mid_build()
    assert worker.requeue_stale(engine, older_than_sec=60) == 1
    die_mid_build()
    assert worker.requeue_stale(engine, older_than_sec=60) == 0
    with engine.begin() as conn:
        row = conn.execute(jobs.select().where(jobs.c.id == job_id)).one()
    assert row.status == "fail" and row.attempts == builds.MAX_ATTEMPTS


def test_build_job_child_reports_the_exception_class(tmp_path: Path) -> None:
    from nvc.service import build_job

    outcome = tmp_path / "outcome.json"
    missing = tmp_path / "missing.mp4"
    build_job.main([str(missing), str(missing), str(missing), str(tmp_path / "out"), str(outcome)])
    assert json.loads(outcome.read_text())["error"] is not None


# --- Connecting a computer: QR code or typed code, approved on the phone -----------------

MAC_CHROME = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def new_client(client: TestClient) -> TestClient:
    """Another device on the same service: its own cookie jar."""
    return TestClient(client.app, follow_redirects=False)


def test_pairing_by_code_signs_in_only_the_browser_that_asked(client: TestClient) -> None:
    computer, phone_app, stranger = client, new_client(client), new_client(client)
    phone = device(phone_app)
    job_id = upload(phone_app, bundle_bytes(), phone).json()["id"]

    started = computer.post("/api/pairings", headers={"User-Agent": MAC_CHROME}).json()
    assert started["qr"].startswith("nvcmaps://pair?s=") and len(started["code"]) == 9
    assert computer.post("/api/pairings/claim").json() == {"status": "pending"}

    asked = phone_app.post("/api/pairings/inspect", json={"code": started["code"]}, headers=phone)
    assert asked.json()["browser"] == "Chrome on macOS"
    # Seeing the code is not enough: the stranger has no cookie of the computer.
    assert stranger.post("/api/pairings/claim").json() == {"status": "expired"}
    approved = phone_app.post(
        "/api/pairings/approve", json={"code": started["code"]}, headers=phone
    )
    assert approved.status_code == 204
    assert stranger.post("/api/pairings/claim").json() == {"status": "expired"}
    assert stranger.get("/api/jobs").status_code == 401

    assert computer.post("/api/pairings/claim").json() == {"status": "connected"}
    assert [job["id"] for job in computer.get("/api/jobs").json()] == [job_id]
    # The session is handed out once; the code cannot be approved again.
    assert computer.post("/api/pairings/claim").json() == {"status": "expired"}
    again = phone_app.post("/api/pairings/approve", json={"code": started["code"]}, headers=phone)
    assert again.status_code == 404


def test_pairing_by_qr_code(client: TestClient) -> None:
    computer, phone_app = client, new_client(client)
    phone = device(phone_app)
    qr = computer.post("/api/pairings").json()["qr"]
    assert (
        phone_app.post("/api/pairings/approve", json={"qr": qr}, headers=phone).status_code == 204
    )
    assert computer.post("/api/pairings/claim").json() == {"status": "connected"}
    assert computer.get("/api/session").json()["kind"] == "device"


def test_pairing_rejects_wrong_expired_and_foreign_codes(
    client: TestClient, settings: Settings
) -> None:
    computer, phone_app = client, new_client(client)
    phone = device(phone_app)
    code = computer.post("/api/pairings").json()["code"]

    def approve(**key: str) -> int:
        return phone_app.post("/api/pairings/approve", json=key, headers=phone).status_code

    assert approve(code="not-a-code") == 400
    assert approve(qr="https://evil.example/pair?s=" + "a" * 43) == 400
    assert approve(code="ABCD-EFGH") == 404
    assert phone_app.post("/api/pairings/approve", json={}, headers=phone).status_code == 400
    # Only the phone app approves: a signed-in browser cannot connect other computers.
    browser(new_client(client), device(new_client(client)))
    signed_in = new_client(client)
    browser(signed_in, device(new_client(client)))
    assert signed_in.post("/api/pairings/approve", json={"code": code}).status_code == 403
    # The browser is refused before its body is read: a malformed body gets 403 too, not 422.
    assert signed_in.post("/api/pairings/inspect", json={"code": 5}).status_code == 403

    with connect(settings.database_url).begin() as conn:
        conn.execute(
            text(
                "UPDATE pairings SET created_at = created_at - interval '10 minutes', "
                "expires_at = expires_at - interval '10 minutes'"
            )
        )
    assert approve(code=code) == 404
    assert computer.post("/api/pairings/claim").json() == {"status": "expired"}


def test_guessing_codes_is_rate_limited(client: TestClient) -> None:
    phone = device(client)
    codes = [
        client.post("/api/pairings/inspect", json={"code": "ABCD-EFGH"}, headers=phone).status_code
        for _ in range(21)
    ]
    assert codes[:20] == [404] * 20 and codes[20] == 429


def test_phone_lists_and_disconnects_computers(client: TestClient) -> None:
    computer, phone_app = client, new_client(client)
    phone = device(phone_app)
    code = computer.post("/api/pairings", headers={"User-Agent": MAC_CHROME}).json()["code"]
    phone_app.post("/api/pairings/approve", json={"code": code}, headers=phone)
    computer.post("/api/pairings/claim")

    listed = phone_app.get("/api/computers", headers=phone).json()
    assert [item["browser"] for item in listed] == ["Chrome on macOS"]
    other_phone = device(new_client(client))
    gone = phone_app.delete(f"/api/computers/{listed[0]['id']}", headers=other_phone)
    assert gone.status_code == 404  # another phone cannot disconnect it
    gone = phone_app.delete(f"/api/computers/{listed[0]['id']}", headers=phone)
    assert gone.status_code == 204
    assert computer.get("/api/jobs").status_code == 401
    assert phone_app.get("/api/computers", headers=phone).json() == []


def test_sign_out_ends_the_browser_session(client: TestClient) -> None:
    browser(client, device(new_client(client)))
    assert client.get("/api/jobs").status_code == 200
    assert client.delete("/api/session").status_code == 204
    assert client.get("/api/jobs").status_code == 401
    assert client.delete("/api/session").status_code == 204  # signing out twice is fine


def test_codes_qr_texts_and_browsers_are_read_strictly() -> None:
    from nvc.service.domain import pairing

    assert pairing.read_code(" kq7p-4xhm ") == "KQ7P4XHM"
    assert pairing.read_code("KQ7P-4XH0") is None  # 0 and O are not in the alphabet
    assert pairing.read_code("KQ7P4XHMX") is None
    secret = "A" * 43
    assert pairing.read_qr(f"nvcmaps://pair?s={secret}") == secret
    assert pairing.read_qr(f"nvcmaps://pair?s={secret}&s={secret}") is None
    assert pairing.read_qr(f"https://pair?s={secret}") is None
    assert pairing.describe_browser("") == "A browser"
    safari = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Version/18.0 Safari/605.1"
    assert pairing.describe_browser(safari) == "Safari on iOS"
    assert pairing.show_code("KQ7P4XHM") == "KQ7P-4XHM"


# --- Hardening from the security review ---------------------------------------------------


def test_small_requests_are_capped_before_parsing(client: TestClient) -> None:
    # 400 MB of JSON would be parsed into gigabytes before the route and its rate limit run.
    response = client.post(
        "/api/auth/redeem",
        content=b"{}",
        headers={"Content-Type": "application/json", "Content-Length": str(64 * 1024 + 1)},
    )
    assert response.status_code == 413
    assert response.json() == {"detail": "The request is too large."}
    # A body that comes in pieces is counted as it arrives.
    streamed = client.post(
        "/api/auth/redeem",
        content=iter([b'{"token": "', b"x" * (64 * 1024), b'"}']),
        headers={"Content-Type": "application/json"},
    )
    assert streamed.status_code == 413
    assert client.post("/api/auth/redeem", json={"token": "x" * 201}).status_code == 422


def test_anonymous_upload_is_refused_before_it_is_read(client: TestClient) -> None:
    response = upload(client, bundle_bytes())
    assert response.status_code == 401
    assert response.json() == {"detail": "Sign in to add a capture."}
    # A credential only gets the upload as far as the route, which still checks it.
    forged = upload(client, bundle_bytes(), {"Authorization": "Bearer not-a-key"})
    assert forged.status_code == 401
    client.cookies.set(SESSION_COOKIE, "not-a-session")
    assert upload(client, bundle_bytes()).status_code == 401


def test_huge_zip_directory_is_refused_before_zipfile_reads_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "capture.zip"
    path.write_bytes(bundle_bytes())
    assert bundle.read_bundle(path)  # within the bounds

    monkeypatch.setattr(bundle, "MAX_RAW_ENTRIES", 3)
    opened: list[Path] = []
    monkeypatch.setattr(bundle.zipfile, "ZipFile", lambda *args, **kw: opened.append(args[0]))
    with pytest.raises(bundle.BundleError, match="more than 5000 files"):
        bundle.read_bundle(path)
    assert opened == []


def test_zip64_directory_counts_are_read_from_the_zip64_record(tmp_path: Path) -> None:
    import struct

    # Only directory records, as a zip of millions of empty entries would end.
    zip64_record = b"PK\x06\x06" + struct.pack("<QHHIIQQQQ", 44, 45, 45, 0, 0, 30_000, 30_000, 1, 0)
    locator = b"PK\x06\x07" + struct.pack("<IQI", 0, 0, 1)
    end = b"PK\x05\x06" + struct.pack("<HHHHIIH", 0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0)
    path = tmp_path / "huge.zip"
    path.write_bytes(zip64_record + locator + end)

    with pytest.raises(bundle.BundleError, match="more than 5000 files"):
        bundle.read_bundle(path)


def test_a_file_that_is_not_a_zip_is_still_named_so(tmp_path: Path) -> None:
    path = tmp_path / "notes.zip"
    path.write_bytes(b"plain text")
    with pytest.raises(bundle.BundleError, match="not a zip archive"):
        bundle.read_bundle(path)


def test_rate_limiter_forgets_idle_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    from nvc.service import security

    clock = [1000.0]
    monkeypatch.setattr(security.time, "monotonic", lambda: clock[0])
    limiter = security.RateLimiter(limit=1, window_sec=60)
    for host in range(500):
        assert limiter.allow(f"10.0.0.{host}")
    assert not limiter.allow("10.0.0.1")
    assert len(limiter) == 500

    clock[0] += 61
    assert limiter.allow("10.0.0.1")
    assert len(limiter) == 1


def test_ipv6_clients_are_limited_per_64_network() -> None:
    from nvc.service.security import client_key

    assert client_key("2001:db8:1:2:aaaa::1") == client_key("2001:db8:1:2:bbbb::9")
    assert client_key("2001:db8:1:2:aaaa::1") == "2001:db8:1:2::/64"
    assert client_key("2001:db8:1:3::1") != client_key("2001:db8:1:2::1")
    assert client_key("203.0.113.7") == "203.0.113.7"
    assert client_key("testclient") == "testclient"
    assert client_key(None) == "unknown"


def test_the_build_gets_no_service_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NVC_DATABASE_URL", "postgresql://nvc_app:secret@db/nvc")
    monkeypatch.setenv("PATH", "/usr/bin")
    env = worker._child_env()
    assert "NVC_DATABASE_URL" not in env
    assert env["PATH"] == "/usr/bin"


def test_build_job_writes_the_capture_photo_after_the_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import nvc.export.capture_frame
    import nvc.pipeline
    from nvc.service import build_job

    calls: list[str] = []
    monkeypatch.setattr(nvc.pipeline, "build_map", lambda *a, **kw: calls.append("package"))
    monkeypatch.setattr(
        nvc.export.capture_frame,
        "write_capture_frame",
        lambda video, poses, metadata, out: calls.append(f"photo {out.name}"),
    )
    outcome = tmp_path / "outcome.json"
    files = [str(tmp_path / name) for name in ("v.mp4", "p.json", "m.json", "out")]
    build_job.main([*files, str(outcome)])

    assert calls == ["package", "photo out"]
    assert json.loads(outcome.read_text()) == {"error": None}


def test_package_files_go_when_the_job_cannot_be_recorded(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = upload(client, bundle_bytes(), device(client)).json()["id"]

    def builder(_: bundle.BundleFiles, out: Path) -> builds.BuildOutcome:
        fake_package(out)
        return builds.BuildOutcome()

    import nvc.quality

    monkeypatch.setattr(nvc.quality, "evaluate_package", lambda _: QUALITY_OK)

    def erased_meanwhile(*_: object, **__: object) -> None:
        raise RuntimeError("the job row is gone")

    monkeypatch.setattr(worker, "_finish", erased_meanwhile)
    with pytest.raises(RuntimeError):
        run_queued(settings, builder)
    assert not (settings.storage_dir / "objects" / "packages" / job_id).exists()


def test_demo_data_is_refused_on_a_real_address(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NVC_DATABASE_URL", database_url)
    monkeypatch.setenv("NVC_PUBLIC_URL", "https://maps.example.com")
    with pytest.raises(SystemExit) as stopped:
        main(["seed-demo"])
    assert stopped.value.code == 2


def test_active_job_cap_holds_for_requests_that_arrive_together(
    client: TestClient, settings: Settings
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    phone = device(client)
    bundles = [bundle_bytes(salt=str(index)) for index in range(6)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = sorted(pool.map(lambda data: upload(client, data, phone).status_code, bundles))
    assert codes.count(201) == 3
    assert codes.count(429) == 3
    with connect(settings.database_url).begin() as conn:
        queued = conn.execute(select(jobs.c.id).where(jobs.c.status == "queued")).all()
    assert len(queued) == 3


def test_the_broker_client_logs_only_its_warnings() -> None:
    from nvc.service.logs import configure_logging

    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    try:
        configure_logging()
        assert not logging.getLogger("pika.connection").isEnabledFor(logging.INFO)
        assert logging.getLogger("pika.connection").isEnabledFor(logging.WARNING)
        assert logging.getLogger("nvc.worker").isEnabledFor(logging.INFO)
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
        logging.getLogger("pika").setLevel(logging.NOTSET)


def test_access_that_works_no_more_is_forgotten(client: TestClient, settings: Settings) -> None:
    from nvc.service.db import sessions
    from nvc.service.domain.retention import forget_expired_access

    engine = connect(settings.database_url)
    phone = device(client)
    browser(client, phone)  # a connected computer: a pair link with a live session
    spent = link_token(settings, phone)
    redeem(TestClient(client.app), spent)  # used once; its session ends below
    unused = link_token(settings, phone)  # still valid: kept
    with units_of_work(engine).begin() as db:
        reviewer_link = access.replace_test_link(db)
        access.replace_test_link(db)  # the first test link is now revoked
    with engine.begin() as conn:
        conn.execute(
            update(sessions)
            .where(sessions.c.link_hash == access.token_hash(spent))
            .values(created_at=now() - timedelta(hours=2), expires_at=now() - timedelta(minutes=1))
        )

    forgotten = forget_expired_access(engine)

    assert (forgotten.sessions, forgotten.links) == (1, 2)
    with engine.begin() as conn:
        kept = {row.kind for row in conn.execute(select(links.c.kind))}
        hashes = set(conn.execute(select(links.c.token_hash)).scalars())
    assert kept == {"once", "pair", "test"}
    assert access.token_hash(unused) in hashes
    assert access.token_hash(spent) not in hashes
    assert access.token_hash(reviewer_link) not in hashes
    # The connected computer still works.
    assert client.get("/api/session").json()["kind"] == "device"


def test_reviewer_link_keeps_a_browser_that_is_signed_in(
    client: TestClient, settings: Settings
) -> None:
    with units_of_work(connect(settings.database_url)).begin() as db:
        token = access.replace_test_link(db)

    # A computer connected to a phone follows a reviewer link: it stays the phone's.
    phone_browser = TestClient(client.app, follow_redirects=False)
    browser(phone_browser, device(client))
    assert phone_browser.get(f"/t/{token}").headers["location"] == "/maps"
    assert phone_browser.get("/api/session").json()["kind"] == "device"

    # A reviewer opening the link again keeps the workspace and what was built in it.
    reviewer = TestClient(client.app, follow_redirects=False)
    reviewer.get(f"/t/{token}")
    first = reviewer.cookies.get(SESSION_COOKIE)
    assert reviewer.get(f"/t/{token}").headers["location"] == "/maps"
    assert reviewer.cookies.get(SESSION_COOKIE) == first
