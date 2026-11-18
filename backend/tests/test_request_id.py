"""request_id generation and propagation (PDF §86): header, envelope and log records."""

from __future__ import annotations

import logging
import re

import pytest
from fastapi.testclient import TestClient

from strading.core.ids import REQUEST_ID_PATTERN
from strading.core.request_context import get_request_id
from tests.conftest import strading_handler

PATHS = [
    ("get", "/health/live"),
    ("get", "/does-not-exist"),
    ("post", "/__test__/echo"),  # empty body -> 422
    ("get", "/__test__/runtime-error"),
    ("get", "/__test__/app-error"),
]


@pytest.mark.parametrize(("method", "path"), PATHS)
def test_header_and_envelope_carry_the_same_request_id(
    client: TestClient, method: str, path: str
) -> None:
    response = client.request(method, path)

    header = response.headers.get("x-request-id")
    assert header is not None
    assert re.fullmatch(REQUEST_ID_PATTERN, header)
    assert response.json()["request_id"] == header


def test_request_ids_are_unique(client: TestClient) -> None:
    ids = {client.get("/health/live").headers["x-request-id"] for _ in range(50)}

    assert len(ids) == 50


def test_client_supplied_request_id_is_not_trusted(client: TestClient) -> None:
    forged = "REQ-FORGED-BY-CLIENT"
    response = client.get("/health/live", headers={"X-Request-ID": forged})

    assert response.headers["x-request-id"] != forged
    assert response.json()["request_id"] != forged
    assert forged not in response.text


def test_logs_emitted_during_a_request_carry_its_request_id(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        response = client.get("/__test__/log")

    request_id = response.headers["x-request-id"]
    handler = strading_handler()
    inside = [r for r in caplog.records if r.getMessage() == "inside_request"]
    access = [r for r in caplog.records if r.getMessage() == "request_completed"]
    assert len(inside) == 1
    assert access
    for record in (inside[0], access[-1]):
        handler.filter(record)
        assert record.request_id == request_id  # type: ignore[attr-defined]


def test_access_log_has_path_but_never_the_query_string(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="strading.request"):
        client.get("/health/live?token=abc123&otp=654321")

    access = [r for r in caplog.records if r.getMessage() == "request_completed"][-1]
    assert access.path == "/health/live"  # type: ignore[attr-defined]
    assert access.status == 200  # type: ignore[attr-defined]
    handler = strading_handler()
    rendered = handler.format(access)
    assert "abc123" not in rendered
    assert "654321" not in rendered


def test_request_context_is_cleared_after_the_request(client: TestClient) -> None:
    client.get("/health/live")

    assert get_request_id() is None


def test_access_log_names_the_error_code_of_a_refused_request(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Phase 13: a 4xx line says which refusal it was (the code, never the message)."""
    with caplog.at_level(logging.INFO, logger="strading.request"):
        client.get("/does-not-exist")
        client.post("/__test__/echo")
        client.get("/health/live")

    lines = [r for r in caplog.records if r.getMessage() == "request_completed"][-3:]
    assert lines[0].status == 404  # type: ignore[attr-defined]
    assert lines[0].error_code == "NOT_FOUND"  # type: ignore[attr-defined]
    assert lines[1].status == 422  # type: ignore[attr-defined]
    assert lines[1].error_code == "VALIDATION_ERROR"  # type: ignore[attr-defined]
    assert lines[2].status == 200  # type: ignore[attr-defined]
    assert not hasattr(lines[2], "error_code")
