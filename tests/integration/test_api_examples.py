"""The 422 examples of the API document are the answers the service really gives."""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from test_service import device  # noqa: E402

from nvc.service.apidoc import document  # noqa: E402

# (operation, example) -> the request that makes that mistake; every documented example is here.
JSON = {"Content-Type": "application/json"}
MISTAKES: dict[tuple[str, str], tuple[str, str, dict[str, Any]]] = {
    ("inspect_pairing", "not_a_string"): ("POST", "/api/pairings/inspect", {"json": {"qr": 5}}),
    ("inspect_pairing", "not_json"): (
        "POST",
        "/api/pairings/inspect",
        {"content": "not json", "headers": JSON},
    ),
    ("approve_pairing", "not_a_string"): ("POST", "/api/pairings/approve", {"json": {"qr": 5}}),
    ("approve_pairing", "not_json"): (
        "POST",
        "/api/pairings/approve",
        {"content": "not json", "headers": JSON},
    ),
    ("disconnect_computer", "not_a_number"): ("DELETE", "/api/computers/abc", {}),
    ("redeem_login_link", "no_token"): ("POST", "/api/auth/redeem", {"json": {}}),
    ("create_job", "not_a_file"): ("POST", "/api/jobs", {"data": {"bundle": "a text field"}}),
    ("create_job", "bad_terms"): (
        "POST",
        "/api/jobs",
        {"data": {"terms": "yesterday"}, "files": {"bundle": ("capture.zip", b"zip")}},
    ),
    ("list_jobs", "unknown_status"): ("GET", "/api/jobs", {"params": {"status": "done"}}),
    ("build_sample", "not_a_number"): ("POST", "/api/samples/abc/build", {}),
}


def documented_examples() -> dict[tuple[str, str], Any]:
    found = {}
    for item in document()["paths"].values():
        for operation in item.values():
            answer = operation["responses"].get("422")
            if answer:
                for name, example in answer["content"]["application/json"]["examples"].items():
                    found[(operation["operationId"], name)] = example["value"]
    return found


def test_every_documented_validation_error_is_the_real_answer(client: TestClient) -> None:
    examples = documented_examples()
    assert set(examples) == set(MISTAKES), "a 422 example needs its request in MISTAKES"
    phone = device(client)
    for key, (method, path, options) in MISTAKES.items():
        headers = {**phone, **options.pop("headers", {})}
        answer = client.request(method, path, headers=headers, **options)
        assert answer.status_code == 422, key
        assert answer.json() == examples[key], key
