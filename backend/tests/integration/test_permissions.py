"""The database enforces least privilege and append-only rules itself (D-008).

First line of defence: GRANTs (the app role gets ``permission denied``). Second line: the
append-only triggers stop even the owning role.
"""

from __future__ import annotations

import pytest

from strading.audit.writer import Actor, record_audit
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import (
    PERMISSION_DENIED,
    RAISE_EXCEPTION,
    database,
    execute,
    expect_sqlstate,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

APPEND_ONLY_TABLES = [
    "audit.audit_logs",
    "core.feature_flags",
    "core.remote_configs",
    "core.policy_versions",
]


@pytest.mark.parametrize("table", APPEND_ONLY_TABLES)
async def test_app_role_cannot_update_delete_or_truncate(db_urls: DbUrls, table: str) -> None:
    await expect_sqlstate(db_urls.app, f"UPDATE {table} SET created_at = now()", PERMISSION_DENIED)
    await expect_sqlstate(db_urls.app, f"DELETE FROM {table}", PERMISSION_DENIED)
    await expect_sqlstate(db_urls.app, f"TRUNCATE {table}", PERMISSION_DENIED)


@pytest.mark.parametrize("table", APPEND_ONLY_TABLES)
async def test_admin_role_cannot_update_delete_or_truncate(db_urls: DbUrls, table: str) -> None:
    await expect_sqlstate(
        db_urls.admin, f"UPDATE {table} SET created_at = now()", PERMISSION_DENIED
    )
    await expect_sqlstate(db_urls.admin, f"DELETE FROM {table}", PERMISSION_DENIED)


@pytest.mark.parametrize("table", APPEND_ONLY_TABLES)
async def test_triggers_block_even_the_owner(db_urls: DbUrls, table: str) -> None:
    # Row triggers only fire on existing rows; make sure every table has one.
    await execute(
        db_urls.migrator,
        "INSERT INTO core.policy_versions (policy_key, version, params, effective_from, "
        "approved_by, reason) VALUES ('test.policy', 1, '{}', now(), 'test', 'fixture') "
        "ON CONFLICT DO NOTHING",
    )
    message = await expect_sqlstate(
        db_urls.migrator, f"UPDATE {table} SET created_at = now()", RAISE_EXCEPTION
    )
    assert "append-only" in message
    await expect_sqlstate(db_urls.migrator, f"DELETE FROM {table}", RAISE_EXCEPTION)
    await expect_sqlstate(db_urls.migrator, f"TRUNCATE {table}", RAISE_EXCEPTION)


async def test_app_role_can_append_but_not_read_audit_rows(db_urls: DbUrls) -> None:
    async with database(db_urls.app) as db, db.transaction() as session:
        await record_audit(
            session, actor=Actor.system("test"), action="probe", resource_type="probe"
        )
    await expect_sqlstate(db_urls.app, "SELECT * FROM audit.audit_logs", PERMISSION_DENIED)
    # Twenty-seven seed rows (0004, 0006, 0007, 0008, 0009, 0010, 0011) plus the probe.
    assert (await execute(db_urls.readonly, "SELECT count(*) FROM audit.audit_logs"))[0][0] == 28


async def test_app_role_reads_but_never_writes_configuration(db_urls: DbUrls) -> None:
    rows = await execute(db_urls.app, "SELECT key FROM core.feature_flags_current")
    assert len(rows) == 2
    await expect_sqlstate(
        db_urls.app,
        "INSERT INTO core.feature_flags (key, version, value, changed_by, reason) "
        "VALUES ('FEATURE_FLAG_POOLED_RESALE_CAPACITY', 2, true, 'attacker', 'x')",
        PERMISSION_DENIED,
    )


async def test_idempotency_fingerprint_and_outbox_payload_are_immutable(db_urls: DbUrls) -> None:
    await expect_sqlstate(
        db_urls.app,
        "UPDATE ops.idempotency_keys SET request_fingerprint = 'x'",
        PERMISSION_DENIED,
    )
    await expect_sqlstate(
        db_urls.app, "UPDATE ops.outbox_events SET payload = '{}'", PERMISSION_DENIED
    )
    # The bookkeeping columns the app legitimately updates are allowed.
    await execute(db_urls.app, "UPDATE ops.outbox_events SET attempts = attempts")
    await execute(db_urls.app, "UPDATE ops.idempotency_keys SET completed_at = completed_at")


async def test_nobody_but_the_owner_can_delete_operational_rows(db_urls: DbUrls) -> None:
    for url in (db_urls.app, db_urls.admin, db_urls.readonly):
        await expect_sqlstate(url, "DELETE FROM ops.idempotency_keys", PERMISSION_DENIED)
        await expect_sqlstate(url, "DELETE FROM ops.outbox_events", PERMISSION_DENIED)


async def test_readonly_role_reads_only_what_it_should(db_urls: DbUrls) -> None:
    await execute(db_urls.readonly, "SELECT count(*) FROM core.feature_flags")
    await execute(db_urls.readonly, "SELECT count(*) FROM ops.outbox_events")
    # Stored idempotent responses may contain personal data: no reporting access.
    await expect_sqlstate(db_urls.readonly, "SELECT * FROM ops.idempotency_keys", PERMISSION_DENIED)
    await expect_sqlstate(
        db_urls.readonly,
        "INSERT INTO audit.audit_logs (actor_type, action, resource_type) "
        "VALUES ('SYSTEM', 'x', 'x')",
        PERMISSION_DENIED,
    )


@pytest.mark.parametrize("url_attr", ["app", "admin", "readonly", "media"])
async def test_no_application_role_can_create_objects(db_urls: DbUrls, url_attr: str) -> None:
    url = getattr(db_urls, url_attr)
    for schema in ("core", "ledger", "audit", "ops", "public"):
        await expect_sqlstate(url, f"CREATE TABLE {schema}.evil (id int)", PERMISSION_DENIED)
