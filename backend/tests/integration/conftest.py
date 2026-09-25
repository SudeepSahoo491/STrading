"""Integration fixtures: real PostgreSQL 16 and Redis 7 via testcontainers (never SQLite).

Without a reachable Docker engine these tests are skipped with an explicit reason.
CI sets ``STRADING_REQUIRE_INTEGRATION=1``, which turns that skip into a failure.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import docker
import pytest
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

POSTGRES_IMAGE = "postgres:16.15-alpine"
REDIS_IMAGE = "redis:7.2.11-alpine"


def _docker_available() -> bool:
    try:
        docker.from_env(timeout=15).ping()
    except Exception:  # any failure means "no usable Docker engine"
        return False
    return True


@pytest.fixture(scope="session")
def docker_engine() -> None:
    if _docker_available():
        return
    if os.environ.get("STRADING_REQUIRE_INTEGRATION") == "1":
        pytest.fail("Docker is required for integration tests (STRADING_REQUIRE_INTEGRATION=1).")
    pytest.skip("Docker engine not reachable; integration tests skipped.")


@pytest.fixture(scope="session")
def postgres_url(docker_engine: None) -> Iterator[str]:
    with PostgresContainer(POSTGRES_IMAGE, driver="asyncpg") as container:
        yield container.get_connection_url()


@pytest.fixture(scope="session")
def redis_url(docker_engine: None) -> Iterator[str]:
    with RedisContainer(REDIS_IMAGE) as container:
        host = container.get_container_host_ip()
        port = container.get_exposed_port(6379)
        yield f"redis://{host}:{port}/0"
