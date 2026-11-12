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
from sqlalchemy import update  # noqa: E402

from nvc.service import access, bundle, worker  # noqa: E402
from nvc.service.api import SESSION_COOKIE, create_app  # noqa: E402
from nvc.service.bundle import missing_parts  # noqa: E402
from nvc.service.cli import main  # noqa: E402
from nvc.service.db import connect, jobs, links, now  # noqa: E402
from nvc.service.security import RedactLinkTokens  # noqa: E402
from nvc.service.settings import Settings  # noqa: E402
from nvc.service.storage import LocalStore  # noqa: E402


def bundle_bytes(*, depth: bool = True, folder: str = "", salt: str = "") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(f"{folder}video.mp4", b"video" + salt.encode())
        archive.writestr(f"{folder}poses.json", "{}")
        archive.writestr(f"{folder}metadata.json", "{}")
        if depth:
            archive.writestr(f"{folder}depth/index.json", "{}")
    return buffer.getvalue()


@pytest.fixture()
def settings(tmp_path: Path, database_url: str) -> Settings:
    return Settings(
        database_url=database_url,
        storage_dir=tmp_path / "storage",
        public_url="http://test",
        web_dir=None,
        secure_cookies=False,
    )


@pytest.fixture()
def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings), follow_redirects=False)


def device(client: TestClient) -> dict[str, str]:
    key = client.post("/api/devices").json()["device_key"]
    return {"Authorization": f"Bearer {key}"}


def link_token(client: TestClient, phone: dict[str, str]) -> str:
    url = client.post("/api/links", headers=phone).json()["url"]
    assert url.startswith("http://test/auth/")
    return url.rsplit("/", 1)[1]


def redeem(client: TestClient, token: str):  # noqa: ANN201
    return client.post("/api/auth/redeem", json={"token": token})


def browser(client: TestClient, phone: dict[str, str]) -> TestClient:
    assert redeem(client, link_token(client, phone)).status_code == 204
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
    assert missing_parts(names(bundle_bytes(depth=False))) == ["глубина LiDAR"]


def test_capture_info_keeps_only_values_the_table_accepts(tmp_path: Path) -> None:
    def info(metadata: object, depth_files: int = 2) -> dict:
        path = tmp_path / "capture.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("capture/metadata.json", json.dumps(metadata))
            archive.writestr("capture/depth/index.json", "{}")
            for index in range(depth_files):
                archive.writestr(f"capture/depth/{index:06d}.depth", b"x")
        return bundle.capture_info(path)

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
    assert response.json()["detail"]["missing"] == ["глубина LiDAR"]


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

    def crash(*_: object) -> worker.BuildOutcome:
        return worker.BuildOutcome("crash", "build process exited without an outcome")

    assert run_queued(settings, crash) == "fail"

    again = upload(client, bundle_bytes(), phone)
    assert again.status_code == 201
    assert again.json()["id"] == job_id
    assert again.json()["status"] == "queued" and again.json()["reason"] is None
    assert worker.claim(connect(settings.database_url)) == job_id


def test_one_time_link_signs_in_once_and_only_by_post(client: TestClient) -> None:
    phone = device(client)
    upload(client, bundle_bytes(), phone)
    token = link_token(client, phone)
    assert client.get(f"/auth/{token}").status_code == 404  # opening the link signs nothing in
    assert redeem(client, token).status_code == 204
    assert client.cookies.get(SESSION_COOKIE)
    assert [job["status"] for job in client.get("/api/jobs").json()] == ["queued"]
    client.cookies.clear()
    assert redeem(client, token).status_code == 410
    assert client.get("/api/jobs").status_code == 401


def test_expired_link_does_not_sign_in(client: TestClient, settings: Settings) -> None:
    token = link_token(client, device(client))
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


def test_test_link_shows_only_reference_jobs_and_can_be_replaced(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload(client, bundle_bytes(), device(client))
    engine = connect(settings.database_url)
    with engine.begin() as conn:
        owner = access.reference_owner(conn)
        old = access.replace_test_link(conn)
    reference = Path(settings.storage_dir / "ref.zip")
    reference.write_bytes(bundle_bytes(salt="ref"))
    monkeypatch.setenv("NVC_DATABASE_URL", settings.database_url)
    monkeypatch.setenv("NVC_STORAGE_DIR", str(settings.storage_dir))
    assert main(["add-reference", str(reference), "--label", "S1"]) == 0

    assert client.get(f"/t/{old}").status_code == 303
    listed = client.get("/api/jobs").json()
    assert [job["label"] for job in listed] == ["S1"]
    assert client.get("/api/session").json() == {"kind": "reference", "can_upload": False}
    assert upload(client, bundle_bytes(salt="x")).status_code == 403

    with engine.begin() as conn:
        new = access.replace_test_link(conn)
        assert access.reference_owner(conn) == owner
    assert client.get("/api/jobs").status_code == 401
    client.cookies.clear()
    assert client.get(f"/t/{old}").headers["location"] == "/login?expired=1"
    assert client.get(f"/t/{new}").status_code == 303


def test_cross_site_post_is_rejected(client: TestClient) -> None:
    token = link_token(client, device(client))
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
    assert "Файл съёмки больше 400 МБ" in response.text


def test_zip_bomb_is_rejected(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bundle, "MAX_UNPACKED_BYTES", 1024)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("video.mp4", b"\0" * 4096)
    response = upload(client, buffer.getvalue(), device(client))
    assert response.status_code == 400
    assert "2 ГБ" in response.json()["detail"]["message"]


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


def test_access_log_hides_link_tokens() -> None:
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 0, '%s - "%s %s"', ("1.2.3.4", "GET", "/t/secret"), None
    )
    RedactLinkTokens().filter(record)
    assert record.getMessage() == '1.2.3.4 - "GET /t/***"'


def fake_package(out: Path) -> None:
    import trimesh

    out.mkdir(parents=True)
    trimesh.creation.box((0.8, 0.1, 0.8)).export(out / "map.glb")
    trimesh.creation.box((0.8, 0.1, 0.8)).export(out / "collision.glb")
    bounds = {"min": [-0.4, -0.05, -0.4], "max": [0.4, 0.05, 0.4]}
    (out / "bounds.json").write_text(json.dumps(bounds))
    (out / "manifest.json").write_text(json.dumps({"reconstruction_method": "metric_depth_fusion"}))
    (out / "report.json").write_text(json.dumps({"status": "success", "coverage": 0.9}))


def run_queued(settings: Settings, builder) -> str:  # noqa: ANN001
    engine = connect(settings.database_url)
    store = LocalStore(settings.storage_dir / "objects")
    job_id = worker.claim(engine)
    assert job_id is not None
    return worker.run_job(engine, store, job_id, builder)


def test_worker_success_serves_package(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    phone = device(client)
    job_id = upload(client, bundle_bytes(), phone).json()["id"]

    def builder(_: bundle.BundleFiles, out: Path) -> worker.BuildOutcome:
        fake_package(out)
        return worker.BuildOutcome()

    import nvc.quality
    from nvc.quality import CriterionResult, QualityReport

    checked = QualityReport(results=(CriterionResult("Q2", True, True, "12 triangles"),))
    monkeypatch.setattr(nvc.quality, "evaluate_package", lambda _: checked)
    assert run_queued(settings, builder) == "success"
    assert worker.claim(connect(settings.database_url)) is None

    browser(client, phone)
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "success" and job["method"] == "metric_depth_fusion"
    assert job["metrics"]["visual_triangles"] == 12
    assert job["metrics"]["zone_m"] == [0.8, 0.8]
    package = client.get(f"/api/jobs/{job_id}/files/package.zip")
    assert package.status_code == 200
    assert sorted(zipfile.ZipFile(io.BytesIO(package.content)).namelist()) == sorted(worker.PACKAGE)
    assert client.get(f"/api/jobs/{job_id}/files/map.glb").status_code == 200


def test_worker_fail_has_reason_and_no_package(client: TestClient, settings: Settings) -> None:
    phone = device(client)
    job_id = upload(client, bundle_bytes(), phone).json()["id"]

    def builder(*_: object) -> worker.BuildOutcome:
        return worker.BuildOutcome("PoseValidationError", "pose timestamps do not cover the video")

    assert run_queued(settings, builder) == "fail"
    browser(client, phone)
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "fail" and len(job["reason"]) <= 120
    assert "Позы камеры" in job["reason"]
    assert client.get(f"/api/jobs/{job_id}/files/package.zip").status_code == 409
    assert upload(client, bundle_bytes(), phone).json()["status"] == "fail"


def test_worker_timeout_fails_with_reason(client: TestClient, settings: Settings) -> None:
    phone = device(client)
    job_id = upload(client, bundle_bytes(), phone).json()["id"]
    assert run_queued(settings, lambda *_: worker.BuildOutcome("timeout", "killed")) == "fail"
    browser(client, phone)
    reason = client.get(f"/api/jobs/{job_id}").json()["reason"]
    assert reason.startswith("Сборка не уложилась в отведённое время")


def test_stale_job_is_retried_once_then_failed(client: TestClient, settings: Settings) -> None:
    job_id = upload(client, bundle_bytes(), device(client)).json()["id"]
    engine = connect(settings.database_url)

    def die_mid_build() -> None:
        assert worker.claim(engine) == job_id
        with engine.begin() as conn:
            conn.execute(update(jobs).values(started_at=now() - timedelta(hours=1)))

    die_mid_build()
    assert worker.requeue_stale(engine, older_than_sec=60) == 1
    die_mid_build()
    assert worker.requeue_stale(engine, older_than_sec=60) == 0
    with engine.begin() as conn:
        row = conn.execute(jobs.select().where(jobs.c.id == job_id)).one()
    assert row.status == "fail" and row.attempts == worker.MAX_ATTEMPTS


def test_build_job_child_reports_the_exception_class(tmp_path: Path) -> None:
    from nvc.service import build_job

    outcome = tmp_path / "outcome.json"
    missing = tmp_path / "missing.mp4"
    build_job.main([str(missing), str(missing), str(missing), str(tmp_path / "out"), str(outcome)])
    assert json.loads(outcome.read_text())["error"] is not None
