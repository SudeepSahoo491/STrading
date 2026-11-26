"""Migrations: up/down on a fresh database, per-step reversibility, model drift, seeds."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

import strading.db.models  # noqa: F401 - registers tables
from strading.audit.verify import verify_audit_chain
from strading.db import roles
from strading.db.base import Base
from tests.integration.conftest import DbUrls, alembic_config

pytestmark = pytest.mark.integration

SCHEMAS_SQL = (
    "SELECT nspname FROM pg_namespace WHERE nspname IN ('core', 'ledger', 'audit', 'ops') "
    "ORDER BY nspname"
)


async def _fetch(url: str, sql: str) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            return list((await connection.execute(text(sql))).all())
    finally:
        await engine.dispose()


def fetch(url: str, sql: str) -> list[Any]:
    return asyncio.run(_fetch(url, sql))


def test_upgrade_downgrade_upgrade_on_a_fresh_database(empty_database_url: str) -> None:
    config = alembic_config(empty_database_url)

    command.upgrade(config, "head")
    assert [r[0] for r in fetch(empty_database_url, SCHEMAS_SQL)] == [
        "audit",
        "core",
        "ledger",
        "ops",
    ]

    command.downgrade(config, "base")
    assert fetch(empty_database_url, SCHEMAS_SQL) == []

    command.upgrade(config, "head")  # roles already exist: must be idempotent
    assert len(fetch(empty_database_url, SCHEMAS_SQL)) == 4


def test_every_revision_is_reversible(empty_database_url: str) -> None:
    config = alembic_config(empty_database_url)
    revisions = [
        r.revision for r in reversed(list(ScriptDirectory.from_config(config).walk_revisions()))
    ]
    assert revisions == [
        "0001_roles_and_schemas",
        "0002_audit_log",
        "0003_ops_idempotency_outbox",
        "0004_runtime_config",
        "0005_identity_and_sessions",
        "0006_products_and_rights",
        "0007_listings_and_capacity",
        "0008_orders_payments",
        "0009_referrals_promotions_access",
        "0010_behaviour_fraud_controls",
        "0011_support_refunds_notices",
        "0012_final_p9_rules",
        "0013_private_override_actions",
        "0014_staff_identity",
        "0015_device_delivery_sessions",
        "0016_android_admin_sessions",
        "0017_legal_documents",
        "0018_seller_amount_from_ocr",
        "0019_time_tolerance",
        "0020_ocr_amount_alternative",
        "0021_drop_ocr_alternative",
        "0022_evidence_retention",
        "0023_approve_original_product",
        "0024_seller_late_window",
        "0025_recovery_methods",
        "0026_action_password",
        "0027_listing_lifetime",
        "0028_bonus_claim_rules",
        "0029_customer_credentials",
        "0030_web_password_recovery",
        "0031_device_keys",
        "0032_purchase_reward_capacity",
        "0033_purchase_price_capacity",
        "0034_adjustment_user_note",
        "0035_owner_requests_nov26",
        "0036_storage_cleanup",
    ]
    for revision in revisions:
        command.upgrade(config, revision)
        command.downgrade(config, "-1")
        command.upgrade(config, revision)


def test_orm_models_match_the_migrated_schema(db_urls: DbUrls) -> None:
    def diff(connection: Connection) -> list[Any]:
        context = MigrationContext.configure(
            connection,
            opts={
                "include_schemas": True,
                "compare_type": True,
                "include_object": lambda obj, name, type_, reflected, compare_to: (
                    type_ != "table" or getattr(obj, "schema", None) in roles.SCHEMAS
                ),
            },
        )
        return list(compare_metadata(context, Base.metadata))

    async def run() -> list[Any]:
        engine = create_async_engine(db_urls.migrator)
        try:
            async with engine.connect() as connection:
                return await connection.run_sync(diff)
        finally:
            await engine.dispose()

    assert asyncio.run(run()) == []


def test_group_roles_exist_and_cannot_log_in(db_urls: DbUrls) -> None:
    rows = fetch(
        db_urls.migrator,
        "SELECT rolname, rolcanlogin FROM pg_roles WHERE rolname LIKE 'strading\\_%' ORDER BY 1",
    )
    assert rows == [(role, False) for role in sorted(roles.ALL_GROUP_ROLES)]


def test_objects_are_owned_by_the_migrator_role(db_urls: DbUrls) -> None:
    owners = fetch(
        db_urls.migrator,
        "SELECT DISTINCT tableowner FROM pg_tables "
        "WHERE schemaname IN ('core', 'ledger', 'audit', 'ops')",
    )
    assert owners == [(roles.MIGRATOR,)]


def test_seeded_defaults(db_urls: DbUrls) -> None:
    flags = fetch(db_urls.migrator, "SELECT key, value FROM core.feature_flags_current ORDER BY 1")
    model = fetch(db_urls.migrator, "SELECT value FROM core.remote_configs_current")
    assert flags == [
        ("FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER", False),
        ("FEATURE_FLAG_POOLED_RESALE_CAPACITY", False),
    ]
    assert model == [("ITEM_BOUND",)]


@pytest.mark.anyio
async def test_seed_audit_rows_form_a_valid_chain(db_urls: DbUrls) -> None:
    engine = create_async_engine(db_urls.admin)
    try:
        async with engine.connect() as connection, AsyncSession(connection) as session:
            result = await verify_audit_chain(session)
    finally:
        await engine.dispose()

    assert result.ok
    # Two feature flags and the capacity model (0004), the declaration policy V1 (0006), the
    # listing price rules, discovery price bands and licence types V1 (0007), the nine P6
    # policies (0008), the referral commission policy and the first-1000 campaign (0009), and
    # the behaviour recovery, referral accountability and fraud risk policies (0010), upload
    # rules version 2 (0011) and referral commission version 2 without the delay (0012, D-080).
    assert result.rows_checked == 28  # + the D-124 terms change (0028)
