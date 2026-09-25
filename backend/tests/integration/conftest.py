"""Integration fixtures: real PostgreSQL 16 and Redis 7 via testcontainers (never SQLite).

Without a reachable Docker engine these tests are skipped with an explicit reason.
CI sets ``STRADING_REQUIRE_INTEGRATION=1``, which turns that skip into a failure.

Database layout per test session:
* one PostgreSQL container;
* ``strading_template``: a database migrated to head once;
* per test, ``db_urls`` clones the template into a fresh database (fast) and provides URLs
  for the migrator (container superuser) and for login users that belong to the app, admin
  and read-only group roles. Their passwords are random per run and never stored.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import docker
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from strading.db import roles

POSTGRES_IMAGE = "postgres:16.15-alpine"
REDIS_IMAGE = "redis:7.2.11-alpine"
BACKEND_DIR = Path(__file__).resolve().parents[2]
TEMPLATE_DB = "strading_template"
LOGIN_ROLES = {"it_app": roles.APP, "it_admin": roles.ADMIN, "it_readonly": roles.READONLY}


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


# ---------------------------------------------------------------------------- helpers
def with_database(url: str, database: str) -> str:
    return make_url(url).set(database=database).render_as_string(hide_password=False)


def as_login(url: str, user: str, password: str, database: str) -> str:
    return (
        make_url(url)
        .set(username=user, password=password, database=database)
        .render_as_string(hide_password=False)
    )


async def _execute_autocommit(url: str, *statements: str) -> None:
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            for statement in statements:
                await connection.execute(text(statement))
    finally:
        await engine.dispose()


def execute_autocommit(url: str, *statements: str) -> None:
    asyncio.run(_execute_autocommit(url, *statements))


def alembic_config(url: str) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.attributes["database_url"] = url
    return config


@dataclass(frozen=True, slots=True)
class DbUrls:
    database: str
    migrator: str
    app: str
    admin: str
    readonly: str


@pytest.fixture(scope="session")
def migrated_template(postgres_url: str) -> dict[str, str]:
    """Migrate the template database once and create the login users. Returns passwords."""
    execute_autocommit(postgres_url, f"CREATE DATABASE {TEMPLATE_DB}")
    command.upgrade(alembic_config(with_database(postgres_url, TEMPLATE_DB)), "head")
    passwords = {user: secrets.token_urlsafe(24) for user in LOGIN_ROLES}
    execute_autocommit(
        postgres_url,
        *(
            f"CREATE ROLE {user} LOGIN PASSWORD '{passwords[user]}' IN ROLE {group}"
            for user, group in LOGIN_ROLES.items()
        ),
    )
    return passwords


@pytest.fixture
def db_urls(postgres_url: str, migrated_template: dict[str, str]) -> Iterator[DbUrls]:
    name = f"t_{uuid.uuid4().hex[:12]}"
    execute_autocommit(postgres_url, f"CREATE DATABASE {name} TEMPLATE {TEMPLATE_DB}")
    try:
        yield DbUrls(
            database=name,
            migrator=with_database(postgres_url, name),
            app=as_login(postgres_url, "it_app", migrated_template["it_app"], name),
            admin=as_login(postgres_url, "it_admin", migrated_template["it_admin"], name),
            readonly=as_login(postgres_url, "it_readonly", migrated_template["it_readonly"], name),
        )
    finally:
        execute_autocommit(postgres_url, f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture
def empty_database_url(postgres_url: str) -> Iterator[str]:
    """A brand-new, unmigrated database (for migration up/down tests)."""
    name = f"m_{uuid.uuid4().hex[:12]}"
    execute_autocommit(postgres_url, f"CREATE DATABASE {name}")
    try:
        yield with_database(postgres_url, name)
    finally:
        execute_autocommit(postgres_url, f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
