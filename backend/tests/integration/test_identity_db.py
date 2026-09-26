"""Database-level guarantees for the P3 tables (D-008 pattern, D-027, D-043).

Even if application code were bypassed, PostgreSQL itself enforces: usernames follow D-043,
are unique case-insensitively and cannot be changed by the consumer API; one account per
phone lookup hash; consent records are append-only; secrets stay unreadable to reporting;
and no application role can delete identity rows.
"""

from __future__ import annotations

import uuid

import pytest

from strading.core.ids import new_public_id, uuid7
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import (
    PERMISSION_DENIED,
    RAISE_EXCEPTION,
    execute,
    expect_sqlstate,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CHECK_VIOLATION = "23514"
UNIQUE_VIOLATION = "23505"


def _insert_user(username: str, *, lookup: bytes | None = None) -> str:
    lookup_hex = (lookup or uuid.uuid4().bytes * 2).hex()
    return (
        "INSERT INTO core.users (id, public_id, username, phone_encrypted, phone_key_version, "
        "phone_lookup_hash, phone_hmac_key_version, phone_last4) VALUES "
        f"('{uuid7()}', '{new_public_id('USR')}', '{username}', '\\x00', 1, "
        f"'\\x{lookup_hex}', 1, '1234')"
    )


@pytest.mark.parametrize(
    "username",
    [
        "ab",
        "a" * 31,
        "1abc",
        "_abc",
        "ab-c",
        "ab c",
        "élodie",
        "\N{KELVIN SIGN}elvin",
        "\N{LATIN SMALL LETTER LONG S}am",
    ],
)
async def test_the_database_rejects_invalid_usernames(db_urls: DbUrls, username: str) -> None:
    await expect_sqlstate(db_urls.app, _insert_user(username), CHECK_VIOLATION)


async def test_usernames_are_unique_case_insensitively(db_urls: DbUrls) -> None:
    await execute(db_urls.app, _insert_user("SudeepDev"))
    await expect_sqlstate(db_urls.app, _insert_user("sudeepdev"), UNIQUE_VIOLATION)
    stored = await execute(db_urls.readonly, "SELECT username FROM core.users")
    assert stored == [("SudeepDev",)]  # stored as entered


async def test_one_account_per_phone_lookup_hash(db_urls: DbUrls) -> None:
    lookup = b"\x01" * 32
    await execute(db_urls.app, _insert_user("first", lookup=lookup))
    await expect_sqlstate(db_urls.app, _insert_user("second", lookup=lookup), UNIQUE_VIOLATION)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE core.users SET username = 'renamed'",
        "UPDATE core.users SET status = 'ACTIVE'",
        "UPDATE core.users SET phone_lookup_hash = '\\x00'",
        "DELETE FROM core.users",
        "DELETE FROM core.user_sessions",
        "DELETE FROM core.refresh_tokens",
        "UPDATE core.refresh_tokens SET token_hash = '\\x00'",
        "UPDATE core.refresh_tokens SET expires_at = now()",
        "UPDATE core.user_sessions SET user_id = gen_random_uuid()",
        "UPDATE core.auth_challenges SET expires_at = now()",
        "UPDATE core.consent_records SET document_version = 'x'",
        "DELETE FROM core.consent_records",
    ],
)
async def test_the_consumer_api_role_cannot_rewrite_identity(
    db_urls: DbUrls, statement: str
) -> None:
    await execute(db_urls.app, _insert_user("alice"))
    await expect_sqlstate(db_urls.app, statement, PERMISSION_DENIED)


async def test_only_the_admin_role_can_rename(db_urls: DbUrls) -> None:
    await execute(db_urls.app, _insert_user("alice"))
    await execute(db_urls.admin, "UPDATE core.users SET username = 'alice_renamed'")
    # Renames still obey D-043 and case-insensitive uniqueness.
    await expect_sqlstate(db_urls.admin, "UPDATE core.users SET username = '9bad'", CHECK_VIOLATION)
    assert await execute(db_urls.readonly, "SELECT username FROM core.users") == [
        ("alice_renamed",)
    ]


async def test_consent_records_are_append_only_even_for_the_owner(db_urls: DbUrls) -> None:
    await execute(db_urls.app, _insert_user("alice"))
    await execute(
        db_urls.app,
        "INSERT INTO core.consent_records (id, user_id, document_type, document_version) "
        f"SELECT '{uuid7()}', id, 'TERMS', 't-1' FROM core.users",
    )
    await expect_sqlstate(
        db_urls.migrator, "UPDATE core.consent_records SET document_version = 'x'", RAISE_EXCEPTION
    )
    await expect_sqlstate(db_urls.migrator, "DELETE FROM core.consent_records", RAISE_EXCEPTION)


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT phone_encrypted FROM core.users",
        "SELECT phone_lookup_hash FROM core.users",
        "SELECT token_hash FROM core.refresh_tokens",
        "SELECT secret_hash FROM core.auth_challenges",
        "SELECT device_fingerprint_hash FROM core.devices",
    ],
)
async def test_reporting_cannot_read_protected_columns(db_urls: DbUrls, statement: str) -> None:
    await expect_sqlstate(db_urls.readonly, statement, PERMISSION_DENIED)


async def test_the_admin_role_cannot_read_refresh_tokens_or_challenges(db_urls: DbUrls) -> None:
    await expect_sqlstate(db_urls.admin, "SELECT 1 FROM core.refresh_tokens", PERMISSION_DENIED)
    await expect_sqlstate(db_urls.admin, "SELECT 1 FROM core.auth_challenges", PERMISSION_DENIED)


async def test_a_signup_ticket_row_must_carry_the_encrypted_phone(db_urls: DbUrls) -> None:
    await expect_sqlstate(
        db_urls.app,
        "INSERT INTO core.auth_challenges (id, kind, secret_hash, phone_lookup_hash, "
        f"phone_hmac_key_version, expires_at) VALUES ('{uuid7()}', 'SIGNUP_TICKET', '\\x01', "
        "'\\x02', 1, now())",
        CHECK_VIOLATION,
    )
