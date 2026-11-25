"""The API reference in docs/api/reference stays what the code generates, and says the truth."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from nvc.service import schemas
from nvc.service.apidoc import PAGE_FILE, REFERENCE_DIR, SPEC_FILE, document, page, spec_text

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def spec() -> dict[str, Any]:
    return document()


def _operations(spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        op["operationId"]: op
        for item in spec["paths"].values()
        for method, op in item.items()
        if method in ("get", "post", "put", "patch", "delete")
    }


def test_the_committed_reference_is_what_the_code_generates(spec: dict[str, Any]) -> None:
    folder = ROOT / REFERENCE_DIR
    hint = "the API changed: run `nvc-service api-docs` and commit docs/api/reference"
    assert (folder / SPEC_FILE).read_text(encoding="utf-8") == spec_text(spec), hint
    assert (folder / PAGE_FILE).read_text(encoding="utf-8") == page(spec), hint


def test_every_operation_says_who_may_call_it(spec: dict[str, Any]) -> None:
    access = {name: op.get("security") for name, op in _operations(spec).items()}
    phone = [{"deviceKey": []}]
    signed_in = [{"deviceKey": []}, {"browserSession": []}]

    assert access == {
        "register_device": [],
        "start_pairing": [],
        "claim_pairing": [{"pairingCookie": []}],
        "inspect_pairing": phone,
        "approve_pairing": phone,
        "list_computers": phone,
        "disconnect_computer": phone,
        "redeem_login_link": [],
        "session_info": signed_in,
        "sign_out": [{"browserSession": []}],
        "create_job": signed_in,
        "list_jobs": signed_in,
        "get_job": signed_in,
        "delete_job": phone,
        "job_file": signed_in,
        "list_samples": signed_in,
        "build_sample": signed_in,
        "health": [],
        "open_test_link": [],
    }


def test_every_operation_is_tagged_summarised_and_has_its_errors(spec: dict[str, Any]) -> None:
    tags = {tag["name"] for tag in spec["tags"]}
    for name, op in _operations(spec).items():
        assert op["summary"], name
        assert set(op["tags"]) <= tags, name
        if any("deviceKey" in requirement for requirement in op["security"]):
            assert "401" in op["responses"], name
        for status, response in op["responses"].items():
            if status.startswith(("4", "5")):
                media = response["content"]["application/json"]
                assert media.get("examples") or media.get("example"), (name, status)


@pytest.mark.parametrize(
    "model",
    [
        model
        for model in vars(schemas).values()
        if isinstance(model, type) and issubclass(model, BaseModel) and model is not BaseModel
    ],
)
def test_the_examples_of_a_model_are_valid_answers(model: type[BaseModel]) -> None:
    examples = model.model_json_schema().get("examples", [])
    for example in examples:
        assert model.model_validate(example).model_dump(mode="json", exclude_unset=True) == example


def test_a_validation_error_is_documented_only_where_a_request_can_fail_it(
    spec: dict[str, Any],
) -> None:
    # Free-text parameters cannot fail validation; numbers, the status filter and bodies can.
    can_fail = {name for name, op in _operations(spec).items() if "422" in op["responses"]}
    assert can_fail == {
        "inspect_pairing",
        "approve_pairing",
        "disconnect_computer",
        "redeem_login_link",
        "create_job",
        "list_jobs",
        "build_sample",
    }
