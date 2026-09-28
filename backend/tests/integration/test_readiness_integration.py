"""Readiness against real PostgreSQL 16 and Redis, and against unreachable ones."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from strading.api.main import create_api_app
from strading.core.config import Settings
from tests.conftest import make_settings

pytestmark = pytest.mark.integration


def _settings(database_url: str, redis_url: str) -> Settings:
    return make_settings(
        database_url=database_url, redis_url=redis_url, readiness_timeout_seconds=3
    )


def test_ready_with_real_postgres_and_redis(postgres_url: str, redis_url: str) -> None:
    app = create_api_app(_settings(postgres_url, redis_url))

    with TestClient(app) as client:
        response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json()["data"] == {"status": "ready"}
    assert [c.name for c in app.state.readiness_checks] == [
        "database",
        "redis",
        "auth",
        "storage",
        "payment_data",
    ]


def test_postgres_is_version_16(postgres_url: str) -> None:
    async def server_version() -> str:
        engine = create_async_engine(postgres_url)
        try:
            async with engine.connect() as connection:
                return str((await connection.execute(text("SHOW server_version"))).scalar_one())
        finally:
            await engine.dispose()

    assert asyncio.run(server_version()).startswith("16.")


def test_not_ready_when_dependencies_are_unreachable(docker_engine: None) -> None:
    # Port 1 on localhost refuses connections: both probes must fail closed.
    app = create_api_app(
        _settings(
            "postgresql+asyncpg://nobody@127.0.0.1:1/none",
            "redis://127.0.0.1:1/0",
        )
    )

    with TestClient(app) as client:
        response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert "127.0.0.1" not in response.text
