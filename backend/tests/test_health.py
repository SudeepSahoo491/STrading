"""Liveness/readiness endpoints: envelope, dependency failures and no detail leakage."""

from __future__ import annotations

import asyncio
import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from strading.api.main import create_api_app
from strading.core.config import Settings
from strading.core.health import ReadinessCheck, build_readiness_checks, failed_checks
from strading.db.engine import Database
from tests.conftest import make_settings

LEAKY_ERROR = "could not connect to server at 10.9.8.7 as user app_role"


async def _ok() -> None:
    return None


async def _broken() -> None:
    raise ConnectionError(LEAKY_ERROR)


async def _hangs() -> None:
    await asyncio.sleep(30)


def test_live_is_always_ok(client: TestClient) -> None:
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json()["data"] == {"status": "alive"}


def test_ready_without_configured_dependencies(client: TestClient) -> None:
    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json()["data"] == {"status": "ready"}


def test_ready_with_passing_checks(app: FastAPI, client: TestClient) -> None:
    app.state.readiness_checks = [ReadinessCheck("database", _ok), ReadinessCheck("redis", _ok)]

    assert client.get("/health/ready").status_code == 200


def test_ready_fails_closed_without_leaking_details(
    app: FastAPI, client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    app.state.readiness_checks = [ReadinessCheck("database", _broken), ReadinessCheck("redis", _ok)]

    with caplog.at_level(logging.WARNING, logger="strading.core.health"):
        response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert "10.9.8.7" not in response.text
    assert "database" not in response.text
    failures = [r for r in caplog.records if r.getMessage() == "readiness_check_failed"]
    assert [(r.check, r.error_type) for r in failures] == [  # type: ignore[attr-defined]
        ("database", "ConnectionError")
    ]


def test_ready_times_out_slow_dependencies(settings: Settings) -> None:
    fast = settings.model_copy(update={"readiness_timeout_seconds": 0.05})
    app = create_api_app(fast)
    with TestClient(app, raise_server_exceptions=False) as client:
        app.state.readiness_checks = [ReadinessCheck("redis", _hangs)]
        response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"


def test_checks_are_built_only_for_configured_dependencies() -> None:
    none, _ = build_readiness_checks(Settings(env="test", database_url=None, redis_url=None), None)
    db = Database("postgresql+asyncpg://strading@localhost:5432/strading")
    both, closers = build_readiness_checks(
        Settings(env="test", redis_url="redis://localhost:6379/0"),  # type: ignore[arg-type]
        db,
    )

    assert none == []
    assert [c.name for c in both] == ["database", "redis"]
    assert len(closers) == 1  # the shared Database is disposed by the app lifespan

    async def close_all() -> None:
        for close in closers:
            await close()

    asyncio.run(close_all())
    asyncio.run(db.dispose())


# ---- F2 (2026-11-16): readiness proves STRADING_TRUSTED_PROXY_HOPS matches the real path --------
@pytest.mark.parametrize(
    ("hops", "forwarded", "expected"),
    [
        (1, "203.0.113.9", 200),  # Cloud Run reached directly: one Google-appended entry
        (2, "203.0.113.9, 34.120.0.1", 200),  # behind the external load balancer: two
        (2, "203.0.113.9", 503),  # configured for a load balancer that is not there (STAGING bug)
        (1, None, 503),  # no proxy header at all where one is required
        (1, "not-an-ip", 503),
    ],
)
def test_ready_refuses_a_hop_count_that_cannot_resolve_the_client(
    caplog: pytest.LogCaptureFixture, hops: int, forwarded: str | None, expected: int
) -> None:
    settings = make_settings(trusted_proxy_hops=hops)
    app = create_api_app(settings)
    headers = {} if forwarded is None else {"X-Forwarded-For": forwarded}
    with TestClient(app) as client, caplog.at_level(logging.WARNING):
        response = client.get("/health/ready", headers=headers)
    assert response.status_code == expected
    failures = [r for r in caplog.records if r.getMessage() == "readiness_check_failed"]
    if expected == 503:
        assert [getattr(r, "check", None) for r in failures] == ["client_ip"]
        assert "203.0.113.9" not in response.text  # nothing about the request is echoed
        assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    else:
        assert failures == []


def test_ready_skips_the_hop_check_when_no_proxy_is_configured() -> None:
    """Local and test (hops 0): the socket peer is the client; no header is needed."""
    with TestClient(create_api_app(make_settings())) as client:
        assert client.get("/health/ready").status_code == 200


@pytest.mark.anyio
async def test_a_slow_probe_is_not_cancelled_by_the_time_limit() -> None:
    """2026-11-19: cancelling the probe broke the Cloud SQL connector's shared key setup."""

    finished = asyncio.Event()

    async def slow_setup() -> None:
        await asyncio.sleep(0.2)
        finished.set()

    assert await failed_checks([ReadinessCheck("database", slow_setup)], 0.05) == ["database"]
    await asyncio.wait_for(finished.wait(), timeout=2)  # it completed in the background


@pytest.mark.anyio
async def test_a_probe_that_was_cancelled_elsewhere_means_not_ready() -> None:
    async def cancelled() -> None:
        raise asyncio.CancelledError

    assert await failed_checks([ReadinessCheck("database", cancelled)], 1.0) == ["database"]
