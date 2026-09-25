"""The response envelope (PDF §60) on success and on every error path."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from strading.core.envelope import ErrorEnvelope, SuccessEnvelope, success


def test_success_envelope_has_exactly_the_contract_keys(client: TestClient) -> None:
    response = client.get("/health/live")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"success", "data", "request_id"}
    assert body["success"] is True
    assert body["data"] == {"status": "alive"}


@pytest.mark.parametrize(
    ("method", "path", "status", "code"),
    [
        ("get", "/does-not-exist", 404, "NOT_FOUND"),
        ("post", "/health/live", 405, "METHOD_NOT_ALLOWED"),
        ("get", "/__test__/app-error", 409, "CONFLICT_STATE"),
        ("get", "/__test__/http-exception", 403, "FORBIDDEN"),
        ("get", "/__test__/runtime-error", 500, "INTERNAL_ERROR"),
    ],
)
def test_error_envelope_shape(
    client: TestClient, method: str, path: str, status: int, code: str
) -> None:
    response = client.request(method, path)

    assert response.status_code == status
    body = response.json()
    assert set(body) == {"success", "error", "request_id"}
    assert body["success"] is False
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str)
    assert body["error"]["message"]
    assert "data" not in body
    ErrorEnvelope.model_validate(body)


def test_app_error_keeps_its_user_safe_message(client: TestClient) -> None:
    body = client.get("/__test__/app-error").json()

    assert body["error"] == {
        "code": "CONFLICT_STATE",
        "message": "This item cannot change right now.",
    }


def test_method_not_allowed_keeps_allow_header(client: TestClient) -> None:
    response = client.post("/health/live")

    assert response.headers.get("allow") == "GET"


def test_success_payload_round_trips_through_model(client: TestClient) -> None:
    response = client.post("/__test__/echo", json={"name": "ok", "quantity": 2})

    assert response.status_code == 200
    parsed = SuccessEnvelope[dict[str, object]].model_validate(response.json())
    assert parsed.data == {"name": "ok", "quantity": 2}


def test_success_helper_outside_a_request_still_has_a_request_id() -> None:
    envelope = success({"a": 1})

    assert envelope.request_id.startswith("REQ-")
    assert envelope.success is True
