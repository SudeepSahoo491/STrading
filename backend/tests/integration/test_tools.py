"""Command-line tools against a real database: local login users and the outbox dispatcher."""

from __future__ import annotations

import asyncio

import pytest

from strading.core.config import get_settings
from strading.ops import dispatch_outbox
from strading.ops.outbox import enqueue_event
from strading.tools.local_db_users import LOCAL_USERS, create_local_users
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute

pytestmark = pytest.mark.integration


@pytest.mark.anyio
async def test_local_users_are_created_once_with_group_membership(db_urls: DbUrls) -> None:
    # Roles are cluster-wide: drop them before and after, so no other test sees them.
    drop = (
        "DROP ROLE IF EXISTS strading_api, strading_admin_api, strading_reporting, "
        "strading_media_worker, strading_order_jobs"
    )
    await execute(db_urls.migrator, drop)
    try:
        await _check_local_users(db_urls)
    finally:
        await execute(db_urls.migrator, drop)


async def _check_local_users(db_urls: DbUrls) -> None:
    created = await create_local_users(db_urls.migrator)
    again = await create_local_users(db_urls.migrator)

    assert sorted(created) == sorted(LOCAL_USERS)
    assert again == []
    rows = await execute(
        db_urls.migrator,
        "SELECT r.rolname, g.rolname, r.rolcanlogin FROM pg_auth_members m "
        "JOIN pg_roles r ON r.oid = m.member JOIN pg_roles g ON g.oid = m.roleid "
        "WHERE r.rolname IN ('strading_api', 'strading_admin_api', 'strading_reporting', "
        "'strading_media_worker', 'strading_order_jobs')",
    )
    assert sorted(rows) == sorted((user, group, True) for user, group in LOCAL_USERS.items())


def test_dispatcher_cli_publishes_pending_events(
    db_urls: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def enqueue() -> None:
        async with database(db_urls.app) as db, db.transaction() as session:
            await enqueue_event(
                session, aggregate_type="probe", aggregate_id="PRB-1", event_type="x", payload={}
            )

    asyncio.run(enqueue())
    monkeypatch.setenv("STRADING_ENV", "test")
    monkeypatch.setenv("STRADING_DATABASE_URL", db_urls.app)
    get_settings.cache_clear()
    try:
        assert dispatch_outbox.main(["--once"]) == 0
    finally:
        get_settings.cache_clear()
    pending = asyncio.run(
        execute(
            db_urls.migrator, "SELECT count(*) FROM ops.outbox_events WHERE dispatched_at IS NULL"
        )
    )
    assert pending[0][0] == 0
