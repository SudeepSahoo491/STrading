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
import socket
import time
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
from testcontainers.core.container import DockerContainer

from strading.db import roles

POSTGRES_IMAGE = "postgres:16.15-alpine"
REDIS_IMAGE = "redis:7.2.11-alpine"
GCS_IMAGE = "fsouza/fake-gcs-server:1.56.1"
CLAMAV_IMAGE = "clamav/clamav:1.5.4"
CLAMD_CONF = Path(__file__).resolve().parents[3] / "infra" / "local" / "clamav" / "clamd.conf"
BACKEND_DIR = Path(__file__).resolve().parents[2]
TEMPLATE_DB = "strading_template"
LOGIN_ROLES = {
    "it_app": roles.APP,
    "it_admin": roles.ADMIN,
    "it_readonly": roles.READONLY,
    "it_media": roles.MEDIA,
    "it_staff": roles.STAFF,  # P10: the admin API (migration 0014)
}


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
    media: str
    staff: str


@pytest.fixture(scope="session")
def migrated_template(postgres_url: str) -> dict[str, str]:
    """Migrate the template database once and create the login users. Returns passwords."""
    execute_autocommit(postgres_url, f"CREATE DATABASE {TEMPLATE_DB}")
    command.upgrade(alembic_config(with_database(postgres_url, TEMPLATE_DB)), "head")
    # The first-1000 bonus is claimed whenever a new account accepts its final terms (D-074).
    # Tests that are not about it start with the campaign closed, so its random capacity credit
    # never changes their figures; the promotion tests reopen it (``open_promotion``).
    execute_autocommit(
        with_database(postgres_url, TEMPLATE_DB),
        "SET session_replication_role = replica",
        "UPDATE core.promotion_campaigns SET remaining_slots = 0, status = 'CLOSED' "
        "WHERE code = 'FIRST_1000'",
    )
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
            media=as_login(postgres_url, "it_media", migrated_template["it_media"], name),
            staff=as_login(postgres_url, "it_staff", migrated_template["it_staff"], name),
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


# ------------------------------------------------------------------ P4 media services
def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@dataclass(frozen=True, slots=True)
class GcsEmulator:
    endpoint: str  # used by clients for signed URLs and by the worker's storage client


@pytest.fixture(scope="session")
def gcs_emulator(docker_engine: None) -> Iterator[GcsEmulator]:
    """fake-gcs-server on a fixed host port, so signed URLs name a reachable host.

    It enforces no access control (Q-041): tests use it for I/O only, never as proof of
    bucket privacy.
    """
    port = _free_port()
    endpoint = f"http://127.0.0.1:{port}"
    container = (
        DockerContainer(GCS_IMAGE)
        .with_bind_ports(4443, port)
        .with_command(
            f"-scheme http -port 4443 -external-url {endpoint} -public-host 127.0.0.1:{port} "
            "-backend memory"
        )
    )
    with container:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=2):
                    break
            except OSError:
                time.sleep(0.5)
        yield GcsEmulator(endpoint=endpoint)


@dataclass(frozen=True, slots=True)
class Clamd:
    host: str
    port: int


def _clamd_ready(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=5) as connection:
            connection.sendall(b"zPING\0")
            return connection.recv(16).startswith(b"PONG")
    except OSError:
        return False


@pytest.fixture(scope="session")
def clamd(docker_engine: None) -> Iterator[Clamd]:
    """A real ClamAV with its bundled signatures; freshclam is off, so runs are offline."""
    container = (
        DockerContainer(CLAMAV_IMAGE)
        .with_exposed_ports(3310)
        .with_env("CLAMAV_NO_FRESHCLAMD", "true")
        .with_volume_mapping(str(CLAMD_CONF), "/etc/clamav/clamd.conf", "ro")
    )
    with container:
        host = container.get_container_host_ip()
        port = int(container.get_exposed_port(3310))
        deadline = time.monotonic() + 300
        while not _clamd_ready(host, port):
            if time.monotonic() > deadline:
                pytest.fail("ClamAV did not become ready within 300 s.")
            time.sleep(2)
        yield Clamd(host=host, port=port)
