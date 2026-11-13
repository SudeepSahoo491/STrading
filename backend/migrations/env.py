"""Alembic environment (async, asyncpg).

The URL comes from ``config.attributes["database_url"]`` (tests/tools) or the environment
variable ``STRADING_MIGRATION_DATABASE_URL``. It is never written to ``alembic.ini``.
Migrations run as the migration login; objects are then owned by the NOLOGIN
``strading_migrator`` role (see ``strading.db.sql_helpers.owned_by_migrator``).
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

import strading.db.models  # noqa: F401 - registers every table on Base.metadata
from strading.db.base import Base
from strading.db.engine import CloudSqlConnections
from strading.db.roles import SCHEMAS

config = context.config
target_metadata = Base.metadata


def _database_url() -> str:
    url = config.attributes.get("database_url") or os.environ.get("STRADING_MIGRATION_DATABASE_URL")
    if not url:
        raise RuntimeError("Set STRADING_MIGRATION_DATABASE_URL to run migrations.")
    return str(url)


def include_object(
    obj: Any, name: str | None, type_: str, reflected: bool, compare_to: Any
) -> bool:
    """Only compare objects in STrading schemas (ignore alembic_version, test tables)."""
    if type_ == "table":
        return getattr(obj, "schema", None) in SCHEMAS
    return True


def _configure(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_schemas=True,
        include_object=include_object,
        compare_type=True,
        transaction_per_migration=True,
    )


def _run_sync(connection: Connection) -> None:
    _configure(connection)
    with context.begin_transaction():
        context.run_migrations()


async def _run_async() -> None:
    # In the cloud (D-127) the migration job reaches Cloud SQL through the connector on the
    # private IP (``STRADING_CLOUDSQL_INSTANCE``); locally the URL is used directly.
    instance = os.environ.get("STRADING_CLOUDSQL_INSTANCE")
    cloudsql = CloudSqlConnections(_database_url(), instance) if instance else None
    options: dict[str, Any] = {} if cloudsql is None else {"async_creator": cloudsql.connect}
    engine = create_async_engine(_database_url(), poolclass=NullPool, **options)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run_sync)
    finally:
        await engine.dispose()
        if cloudsql is not None:
            await cloudsql.close()


def run_migrations_offline() -> None:
    """Render SQL for review (``alembic upgrade head --sql``) without a database."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        include_schemas=True,
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(_run_async())
