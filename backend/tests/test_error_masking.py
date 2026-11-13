"""No internals leave the API (PDF §49, §60): no stack traces, SQL, exception text or input."""

from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient

from tests.conftest import FAKE_PASSWORD, FAKE_SQL, LEAK_MARKERS, strading_handler


@pytest.mark.parametrize(
    "path",
    ["/__test__/runtime-error", "/__test__/db-error", "/__test__/http-exception"],
)
def test_error_body_never_contains_internals(client: TestClient, path: str) -> None:
    response = client.get(path)

    text = response.text
    for marker in LEAK_MARKERS:
        assert marker not in text, f"{marker!r} leaked in {path}"
    assert "10.1.2.3" not in text
    assert "admin note" not in text


def test_unhandled_error_is_generic_internal_error(client: TestClient) -> None:
    response = client.get("/__test__/runtime-error")

    assert response.status_code == 500
    assert response.json()["error"] == {
        "code": "INTERNAL_ERROR",
        "message": "An unexpected error occurred. Please try again later.",
    }


def test_database_error_is_generic_internal_error(client: TestClient) -> None:
    response = client.get("/__test__/db-error")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"


def test_unhandled_error_is_logged_server_side_masked_with_request_id(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="strading.request"):
        response = client.get("/__test__/runtime-error")

    records = [r for r in caplog.records if r.getMessage() == "unhandled_exception"]
    assert len(records) == 1
    assert records[0].exc_info is not None
    assert getattr(records[0], "request_id", None) == response.headers["x-request-id"]

    handler = strading_handler()
    rendered = handler.format(records[0])
    payload = json.loads(rendered)
    assert "Traceback" in payload["exception"]  # full detail stays server-side...
    assert FAKE_PASSWORD not in rendered  # ...but secrets inside it are masked
    assert payload["request_id"] == response.headers["x-request-id"]


def test_validation_error_lists_locations_without_echoing_input(client: TestClient) -> None:
    secret_like = "SECRET-VALUE-" + "123456789"
    response = client.post("/__test__/echo", json={"name": secret_like, "quantity": "many"})

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    locations = {detail["loc"] for detail in body["error"]["details"]}
    assert locations == {"body.name", "body.quantity"}
    assert secret_like not in response.text
    assert "many" not in response.text


def test_unknown_fields_are_rejected(client: TestClient) -> None:
    response = client.post(
        "/__test__/echo", json={"name": "ok", "quantity": 1, "verified": True, "price": 1}
    )

    assert response.status_code == 422
    details = response.json()["error"]["details"]
    assert {d["type"] for d in details} == {"extra_forbidden"}
    assert {d["loc"] for d in details} == {"body.verified", "body.price"}


def test_malformed_json_is_a_validation_error(client: TestClient) -> None:
    response = client.post(
        "/__test__/echo", content=b'{"name": ', headers={"content-type": "application/json"}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_validation_details_are_bounded(client: TestClient) -> None:
    oversized = {f"extra_field_{i:03d}_" + "x" * 100: i for i in range(60)}
    response = client.post("/__test__/echo", json={"name": "ok", "quantity": 1, **oversized})

    details = response.json()["error"]["details"]
    assert len(details) <= 20
    assert all(len(d["loc"]) <= 64 for d in details)


def test_sql_text_is_absent_even_in_headers(client: TestClient) -> None:
    response = client.get("/__test__/db-error")

    assert FAKE_SQL not in str(response.headers)
