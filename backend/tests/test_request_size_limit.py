"""Request-size limits (PDF §49; D-046): oversized bodies get the 413 error envelope."""

from __future__ import annotations

import json
from collections.abc import Iterator, MutableMapping
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from strading.api.main import create_api_app
from strading.core.config import Settings
from strading.core.middleware import REQUEST_ID_HEADER
from tests.conftest import _test_router, make_settings

LIMIT = 1_024


@pytest.fixture
def limited_app() -> FastAPI:
    application = create_api_app(make_settings(max_request_body_bytes=LIMIT))
    application.include_router(_test_router())
    return application


@pytest.fixture
def limited(limited_app: FastAPI) -> Iterator[TestClient]:
    with TestClient(limited_app, raise_server_exceptions=False) as client:
        yield client


def _assert_too_large(response: Any) -> None:
    assert response.status_code == 413
    body = response.json()
    assert body["success"] is False
    assert body["error"] == {"code": "PAYLOAD_TOO_LARGE", "message": "The request is too large."}
    assert body["request_id"] == response.headers[REQUEST_ID_HEADER]


def test_default_limit_is_64_kib() -> None:
    assert Settings(env="test").max_request_body_bytes == 65_536


def test_a_body_within_the_limit_is_accepted(limited: TestClient) -> None:
    response = limited.post("/__test__/echo", json={"name": "ok", "quantity": 1})
    assert response.status_code == 200


def test_a_declared_oversized_body_is_refused(limited: TestClient) -> None:
    payload = json.dumps({"name": "x", "quantity": 1, "pad": "a" * LIMIT})
    response = limited.post(
        "/__test__/echo", content=payload, headers={"Content-Type": "application/json"}
    )
    _assert_too_large(response)


def test_a_streamed_body_without_length_is_counted_and_refused(limited: TestClient) -> None:
    def chunks() -> Iterator[bytes]:
        yield b'{"name": "x", "quantity": 1, "pad": "'
        for _ in range(8):
            yield b"a" * 256
        yield b'"}'

    response = limited.post(
        "/__test__/echo", content=chunks(), headers={"Content-Type": "application/json"}
    )
    _assert_too_large(response)


def test_the_limit_applies_before_any_route_logic(limited: TestClient) -> None:
    # Without the limit this public route would answer 403 (no integrity token).
    response = limited.post("/v1/auth/start", content=b"{" + b" " * (LIMIT + 1) + b"}")
    _assert_too_large(response)


def test_requests_without_a_body_are_unaffected(limited: TestClient) -> None:
    assert limited.get("/health/live").status_code == 200


async def _raw_call(
    app: FastAPI, headers: list[tuple[bytes, bytes]], body: bytes
) -> tuple[int, dict[str, Any]]:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/__test__/echo",
        "raw_path": b"/__test__/echo",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"content-type", b"application/json"), *headers],
        "client": ("203.0.113.9", 1234),
        "server": ("test", 80),
        "state": {},
    }
    messages = [{"type": "http.request", "body": body, "more_body": False}]
    sent: list[MutableMapping[str, Any]] = []

    async def receive() -> MutableMapping[str, Any]:
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message)

    await app(scope, receive, send)
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    payload = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, json.loads(payload)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "headers",
    [
        [(b"content-length", b"abc")],
        [(b"content-length", b"-5")],
        [(b"content-length", b"10"), (b"content-length", b"10")],
    ],
)
async def test_malformed_or_repeated_content_length_is_rejected(
    limited_app: FastAPI, headers: list[tuple[bytes, bytes]]
) -> None:
    status, body = await _raw_call(limited_app, headers, b"{}")
    assert status == 400
    assert body["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.anyio
async def test_a_body_larger_than_its_declared_length_is_still_counted(
    limited_app: FastAPI,
) -> None:
    status, body = await _raw_call(limited_app, [(b"content-length", b"10")], b"a" * (LIMIT + 1))
    assert status == 413
    assert body["error"]["code"] == "PAYLOAD_TOO_LARGE"
