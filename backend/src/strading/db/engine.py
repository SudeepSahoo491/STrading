"""Async engine and session factory (SQLAlchemy 2, asyncpg).

One ``Database`` per process, created in the app lifespan and shared by request handlers,
readiness checks and workers. Transactions are explicit: ``async with db.transaction() as s``
commits on success and rolls back on any exception.

**Cloud SQL (D-022, D-127).** With ``cloudsql_instance`` set, connections go through the Cloud SQL
Python Connector to the instance's **private IP** with **IAM database authentication**: the
service logs in as its own service-account identity (the user part of the URL, e.g.
``api@strading-dev-uniqueid.iam``), with a short-lived token instead of a password, over a
mutually authenticated TLS channel. No database password exists for any service.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from strading.ops.wakeup import WakeNotifier, take_outbox_types

CLOUDSQL_INSTANCE_PATTERN = (
    r"^[a-z][a-z0-9-]{4,28}[a-z0-9]:[a-z]+-[a-z]+[0-9]:[a-z][a-z0-9-]{0,96}$"
)


class CloudSqlConnections:
    """Creates IAM-authenticated connections over the private IP (the connector is lazy)."""

    def __init__(self, url: str, instance: str) -> None:
        parsed = make_url(url)
        if not parsed.username or not parsed.database:
            raise ValueError("A Cloud SQL URL names a user and a database.")
        self._user, self._database, self._instance = parsed.username, parsed.database, instance
        # Services are IAM users (``…@<project>.iam``) and never have a password. The one
        # exception is the migration job's built-in ``postgres`` login (Secret Manager).
        self._iam = parsed.username.endswith(".iam")
        if self._iam == (parsed.password is not None):
            raise ValueError("IAM users have no password; only the migration login has one.")
        self._password = parsed.password
        self._connector: Any = None

    async def connect(self) -> Any:
        if self._connector is None:
            from google.cloud.sql.connector import (  # noqa: PLC0415 - cloud only
                IPTypes,
                create_async_connector,
            )

            self._connector = await create_async_connector(
                ip_type=IPTypes.PRIVATE, enable_iam_auth=self._iam, refresh_strategy="lazy"
            )
        extra = {} if self._iam else {"password": self._password}
        return await self._connector.connect_async(
            self._instance, "asyncpg", user=self._user, db=self._database, **extra
        )

    async def close(self) -> None:
        if self._connector is not None:
            await self._connector.close_async()
            self._connector = None


class Database:
    def __init__(
        self,
        url: str,
        *,
        pool_size: int = 5,
        max_overflow: int = 5,
        cloudsql_instance: str | None = None,
    ) -> None:
        options: dict[str, Any] = {}
        self._cloudsql: CloudSqlConnections | None = None
        if cloudsql_instance is not None:
            self._cloudsql = CloudSqlConnections(url, cloudsql_instance)
            creator: Callable[[], Awaitable[Any]] = self._cloudsql.connect
            options["async_creator"] = creator
        self.engine: AsyncEngine = create_async_engine(
            url,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_pre_ping=True,
            # READ COMMITTED + explicit row locks and constraints (DATABASE_MODEL §17).
            isolation_level="READ COMMITTED",
            **options,
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        # Wakes the cloud workers after a commit that wrote outbox events (D-127, F6).
        self.notifier: WakeNotifier | None = None

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncSession]:
        async with self.sessions() as session:
            async with session.begin():
                yield session
            # Only after a successful commit: a rolled-back event never wakes anyone.
            event_types = take_outbox_types(session)
        if event_types and self.notifier is not None:
            await self.notifier.notify(event_types)

    async def ping(self) -> None:
        async with self.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    async def dispose(self) -> None:
        await self.engine.dispose()
        if self._cloudsql is not None:
            await self._cloudsql.close()
