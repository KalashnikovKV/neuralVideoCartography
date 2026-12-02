"""The service team's commands (`nvc-service`) and the web client served by the API itself."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import update  # noqa: E402
from test_service import bundle_bytes, device, run_queued, upload  # noqa: E402

from nvc.service.api import SESSION_COOKIE, create_app  # noqa: E402
from nvc.service.api.routes.web import web_router  # noqa: E402
from nvc.service.cli import main  # noqa: E402
from nvc.service.db import connect, jobs, now  # noqa: E402
from nvc.service.domain import builds  # noqa: E402
from nvc.service.security import SPA_CSP  # noqa: E402
from nvc.service.settings import Settings  # noqa: E402


@pytest.fixture()
def cli(settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):  # noqa: ANN201
    """Run `nvc-service` on the test database and store; returns what it printed."""
    monkeypatch.setenv("NVC_DATABASE_URL", settings.database_url)
    monkeypatch.setenv("NVC_STORAGE_DIR", str(settings.storage_dir))
    monkeypatch.setenv("NVC_PUBLIC_URL", "http://test")
    for name in ("NVC_REDIS_URL", "NVC_RABBITMQ_URL"):
        monkeypatch.delenv(name, raising=False)

    def run(*argv: str) -> str:
        capsys.readouterr()
        assert main(list(argv)) == 0
        return capsys.readouterr().out

    return run


def test_an_erasure_request_by_e_mail_deletes_the_job_with_its_files(
    client: TestClient, settings: Settings, cli, capsys: pytest.CaptureFixture[str]
) -> None:
    phone = device(client)
    job_id = upload(client, bundle_bytes(), phone).json()["id"]
    capture = settings.storage_dir / "objects" / "captures" / f"{job_id}.zip"
    assert capture.is_file()

    added = cli("erasure-add", "--email", " kirill@example.com ", "--job", job_id)
    request = re.fullmatch(r"erasure request (\d+): answer within 30 days\n", added)
    assert request is not None
    listed = cli("erasure-list").split("\t")
    assert listed[:4] == [request[1], "open", "k***@e***.com", job_id]

    assert cli("erasure-run", request[1]) == "deleted 1 captures and 1 files\n"
    assert not capture.exists()
    assert client.get(f"/api/jobs/{job_id}", headers=phone).status_code == 404
    assert cli("erasure-list").split("\t")[1] == "done"

    # A request is carried out once; running it again is refused with the database's reason.
    with pytest.raises(SystemExit) as refused:
        main(["erasure-run", request[1]])
    assert refused.value.code == 2
    assert "was done" in capsys.readouterr().err


def test_purge_deletes_what_was_not_opened_for_the_retention_period(
    client: TestClient, settings: Settings, cli
) -> None:
    phone = device(client)
    old = upload(client, bundle_bytes(), phone).json()["id"]
    assert run_queued(settings, lambda *_: builds.BuildOutcome("timeout", "killed")) == "fail"
    recent = upload(client, bundle_bytes(salt="recent"), phone).json()["id"]
    with connect(settings.database_url).begin() as conn:
        conn.execute(
            update(jobs).where(jobs.c.id == old).values(last_opened_at=now() - timedelta(days=91))
        )

    assert cli("purge") == "deleted 1 captures and 1 files\n"
    listed = [job["id"] for job in client.get("/api/jobs", headers=phone).json()]
    assert listed == [recent]  # the queued one stays, whatever its age
    assert cli("purge") == "deleted 0 captures and 0 files\n"


def test_login_links_sign_in_a_new_or_an_existing_device_once(
    client: TestClient, cli, capsys: pytest.CaptureFixture[str]
) -> None:
    printed = cli("login-link").splitlines()
    key = printed[0].removeprefix("device key: ")
    assert len(key) >= 43 and printed[1].startswith("http://test/auth/")
    first = printed[1].removeprefix("http://test/auth/")
    # A key may start with "-" (1 in 64): only --key=KEY keeps argparse from reading it as a flag.
    again = cli("login-link", f"--key={key}").strip().removeprefix("http://test/auth/")

    for token in (first, again):
        assert client.post("/api/auth/redeem", json={"token": token}).status_code == 204
        assert client.get("/api/session").json()["kind"] == "device"
        assert client.post("/api/auth/redeem", json={"token": token}).status_code == 410

    with pytest.raises(SystemExit):
        main(["login-link", "--key", "not-a-key"])
    assert "unknown device key" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["login-link", "--key=-not-a-key"])
    assert "unknown device key" in capsys.readouterr().err


def test_a_new_test_link_stops_the_previous_one(client: TestClient, cli) -> None:
    first = cli("test-link").strip().removeprefix("http://test")
    second = cli("test-link").strip().removeprefix("http://test")
    assert first.startswith("/t/") and first != second

    refused = client.get(first)
    assert refused.status_code == 303 and refused.headers["location"] == "/login?link=expired"
    opened = client.get(second)
    assert opened.status_code == 303 and opened.headers["location"] == "/maps"
    assert SESSION_COOKIE in opened.cookies


def test_the_printing_commands_need_no_running_service(cli) -> None:
    assert '"openapi": "3.1' in cli("openapi")
    assert "CREATE FUNCTION delete_phone_job" in cli("schema-sql")
    assert "erasure_requests" in cli("data-dictionary")


# --- The web client served by the API ------------------------------------------------------


@pytest.fixture()
def web(tmp_path: Path, settings: Settings) -> TestClient:
    folder = tmp_path / "web"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text("<!doctype html><title>NVC Maps</title>")
    (folder / "assets" / "app.js").write_text("console.log('app')")
    (tmp_path / "secret.txt").write_text("not for the web")
    (folder / "link.txt").symlink_to(tmp_path / "secret.txt")
    return TestClient(create_app(replace(settings, web_dir=folder)), follow_redirects=False)


def test_the_web_client_is_served_with_its_routes(web: TestClient) -> None:
    page = web.get("/")
    assert page.status_code == 200 and "NVC Maps" in page.text
    assert page.headers["content-security-policy"] == SPA_CSP
    assert web.get("/assets/app.js").text == "console.log('app')"
    # A route of the single-page app is the page itself.
    route = web.get("/maps/job_0123456789ab")
    assert route.status_code == 200 and "NVC Maps" in route.text


def test_the_web_client_never_serves_a_file_outside_its_folder(
    web: TestClient, tmp_path: Path
) -> None:
    # A link inside the folder that points out of it gives the page, not the file.
    answer = web.get("/link.txt")
    assert answer.status_code == 200
    assert "not for the web" not in answer.text and "NVC Maps" in answer.text
    # The path as the route receives it after the server decoded %2e%2e: the page again.
    serve = web_router(tmp_path / "web").routes[0].endpoint  # type: ignore[attr-defined]
    for path in ("../secret.txt", "assets/../../secret.txt", str(tmp_path / "secret.txt")):
        assert Path(serve(path).path) == (tmp_path / "web" / "index.html").resolve()
    assert Path(serve("assets/app.js").path) == (tmp_path / "web" / "assets" / "app.js").resolve()


def test_an_unknown_api_path_is_a_404_not_the_page(web: TestClient) -> None:
    answer = web.get("/api/no-such-thing")
    assert answer.status_code == 404 and "NVC Maps" not in answer.text
