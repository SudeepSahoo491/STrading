"""Small async helpers shared by the database integration tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from strading.db.engine import Database

PERMISSION_DENIED = "42501"
RAISE_EXCEPTION = "P0001"


@asynccontextmanager
async def database(url: str, *, pool_size: int = 5) -> AsyncIterator[Database]:
    db = Database(url, pool_size=pool_size, max_overflow=pool_size)
    try:
        yield db
    finally:
        await db.dispose()


async def execute(url: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(text(sql), params or {})
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


async def set_user_status(url: str, status: str, *, user_id: object | None = None) -> None:
    """Change account statuses the only allowed way: ``core.change_user_status`` writes the
    status event with the status (P8, D-076). Runs no application hooks. ``url`` is the
    migrator URL; without ``user_id`` every account changes."""
    where = "WHERE id = :u" if user_id is not None else ""
    await execute(
        url,
        "SELECT core.change_user_status(id, :s, 'TEST_STATUS', 'Set by a test', 'SYSTEM', "
        f"'system:test', NULL) FROM core.users {where}",
        {"s": status, "u": user_id},
    )


async def expect_sqlstate(url: str, sql: str, sqlstate: str) -> str:
    """Run ``sql`` and assert it fails with ``sqlstate``; returns the error message."""
    with pytest.raises(DBAPIError) as caught:
        await execute(url, sql)
    assert getattr(caught.value.orig, "sqlstate", None) == sqlstate, caught.value
    return str(caught.value.orig)
