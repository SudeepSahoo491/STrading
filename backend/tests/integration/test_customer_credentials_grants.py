"""Database privileges for customer website passwords (owner D-131 as amended by D-133): only the
consumer API can read password hashes; the staff (Super Admin) and admin roles cannot read them
at all, and reporting sees only when a password was set."""

from __future__ import annotations

import pytest

from strading.db import roles
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import execute

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def _can(db_urls: DbUrls, role: str, table: str, column: str, privilege: str) -> bool:
    rows = await execute(
        db_urls.migrator,
        "SELECT has_column_privilege(:role, :table, :column, :privilege)",
        {"role": role, "table": table, "column": column, "privilege": privilege},
    )
    return bool(rows[0][0])


async def test_only_the_consumer_api_reads_password_hashes(db_urls: DbUrls) -> None:
    hashes = ("core.user_passwords", "password_hash")
    assert await _can(db_urls, roles.APP, *hashes, "SELECT")
    assert await _can(db_urls, roles.APP, *hashes, "UPDATE")
    for role in (roles.STAFF, roles.ADMIN, roles.READONLY, roles.MEDIA):
        assert not await _can(db_urls, role, *hashes, "SELECT"), role
        assert not await _can(db_urls, role, *hashes, "UPDATE"), role
    assert await _can(db_urls, roles.READONLY, "core.user_passwords", "set_at", "SELECT")


async def test_no_msg91_era_tables_exist(db_urls: DbUrls) -> None:
    rows = await execute(
        db_urls.migrator,
        "SELECT to_regclass('core.phone_otp_challenges') IS NULL "
        "AND to_regclass('core.sms_spend_counters') IS NULL",
        {},
    )
    assert rows[0][0] is True


STAFF_IDENTITY = (
    "admin_users",
    "admin_sessions",
    "admin_session_tokens",
    "admin_devices",
    "admin_auth_flows",
    "admin_totp_factors",
    "admin_bootstrap_tokens",
    "admin_recovery_requests",
    "admin_invitations",
)


async def test_the_consumer_api_still_cannot_touch_staff_identity_tables(db_urls: DbUrls) -> None:
    for table in STAFF_IDENTITY:
        rows = await execute(
            db_urls.migrator,
            "SELECT to_regclass(:t) IS NOT NULL AND has_table_privilege(:role, :t, "
            "'SELECT, INSERT, UPDATE, DELETE')",
            {"t": f"core.{table}", "role": roles.APP},
        )
        assert rows[0][0] is False, table
