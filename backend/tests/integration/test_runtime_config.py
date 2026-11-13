"""Runtime configuration: versioned history, audit, capacity-model rules, concurrency."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import DBAPIError

from strading.audit.writer import Actor
from strading.runtime_config import (
    CAPACITY_MODEL_KEY,
    EXTERNAL_PAYMENT_FLAG,
    POOLED_CAPACITY_FLAG,
    RuntimeConfigError,
    get_current_policy,
    get_flag,
    get_remote_config,
    publish_policy_version,
    set_flag,
    set_remote_config,
)
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

SUPER_ADMIN = Actor("ADMIN", "ADM-ROOT")


async def test_seeded_flags_are_off(db_urls: DbUrls) -> None:
    async with database(db_urls.app) as db, db.transaction() as session:
        assert await get_flag(session, POOLED_CAPACITY_FLAG) is False
        assert await get_flag(session, EXTERNAL_PAYMENT_FLAG) is False
        assert await get_flag(session, "FEATURE_FLAG_DOES_NOT_EXIST") is False  # fail closed
        assert await get_remote_config(session, CAPACITY_MODEL_KEY) == "ITEM_BOUND"


async def test_a_change_appends_a_version_and_an_audit_entry(db_urls: DbUrls) -> None:
    async with database(db_urls.admin) as db, db.transaction() as session:
        version = await set_flag(
            session,
            key=EXTERNAL_PAYMENT_FLAG,
            value=True,
            actor=SUPER_ADMIN,
            reason="staging test",
            environment="staging",
        )
    assert version == 2
    history = await execute(
        db_urls.readonly,
        f"SELECT version, value FROM core.feature_flags WHERE key = '{EXTERNAL_PAYMENT_FLAG}' "
        "ORDER BY version",
    )
    assert history == [(1, False), (2, True)]
    audit = await execute(
        db_urls.readonly,
        "SELECT actor_id, before_snapshot, after_snapshot, reason FROM audit.audit_logs "
        f"WHERE resource_id = '{EXTERNAL_PAYMENT_FLAG}' ORDER BY chain_position DESC LIMIT 1",
    )
    assert audit[0][0] == "ADM-ROOT"
    assert audit[0][1] == {"value": False}
    assert audit[0][2]["value"] is True
    assert audit[0][3] == "staging test"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"key": "FEATURE_FLAG_UNKNOWN", "value": True, "reason": "x"}, "Unknown feature flag"),
        ({"key": EXTERNAL_PAYMENT_FLAG, "value": True, "reason": "  "}, "reason is required"),
    ],
)
async def test_invalid_flag_changes_are_rejected(
    db_urls: DbUrls, kwargs: dict[str, object], message: str
) -> None:
    async with database(db_urls.admin) as db, db.transaction() as session:
        with pytest.raises(RuntimeConfigError, match=message):
            await set_flag(session, actor=SUPER_ADMIN, environment="dev", **kwargs)  # type: ignore[arg-type]


async def test_pooled_capacity_in_prod_needs_a_legal_approval_reference(db_urls: DbUrls) -> None:
    async with database(db_urls.admin) as db:
        async with db.transaction() as session:
            with pytest.raises(RuntimeConfigError, match="legal-approval"):
                await set_flag(
                    session,
                    key=POOLED_CAPACITY_FLAG,
                    value=True,
                    actor=SUPER_ADMIN,
                    reason="launch",
                    environment="prod",
                )
        async with db.transaction() as session:
            version = await set_flag(
                session,
                key=POOLED_CAPACITY_FLAG,
                value=True,
                actor=SUPER_ADMIN,
                reason="launch",
                environment="prod",
                legal_approval_ref="COUNSEL-2026-014",
            )
    assert version == 2


async def test_capacity_model_cannot_silently_become_pooled(db_urls: DbUrls) -> None:
    async with database(db_urls.admin) as db:
        async with db.transaction() as session:
            with pytest.raises(RuntimeConfigError, match="requires FEATURE_FLAG_POOLED"):
                await set_remote_config(
                    session, key=CAPACITY_MODEL_KEY, value="POOLED", actor=SUPER_ADMIN, reason="x"
                )
        async with db.transaction() as session:
            with pytest.raises(RuntimeConfigError, match="ITEM_BOUND or POOLED"):
                await set_remote_config(
                    session, key=CAPACITY_MODEL_KEY, value="SHARED", actor=SUPER_ADMIN, reason="x"
                )
        async with db.transaction() as session:
            await set_flag(
                session,
                key=POOLED_CAPACITY_FLAG,
                value=True,
                actor=SUPER_ADMIN,
                reason="legal approval received",
                environment="staging",
            )
            await set_remote_config(
                session, key=CAPACITY_MODEL_KEY, value="POOLED", actor=SUPER_ADMIN, reason="test"
            )
        async with db.transaction() as session:
            with pytest.raises(RuntimeConfigError, match="back to ITEM_BOUND"):
                await set_flag(
                    session,
                    key=POOLED_CAPACITY_FLAG,
                    value=False,
                    actor=SUPER_ADMIN,
                    reason="rollback",
                    environment="staging",
                )
        async with db.transaction() as session:
            assert await get_remote_config(session, CAPACITY_MODEL_KEY) == "POOLED"


async def test_future_versions_do_not_apply_early(db_urls: DbUrls) -> None:
    async with database(db_urls.admin) as db:
        async with db.transaction() as session:
            await publish_policy_version(
                session,
                policy_key="reward.default",
                params={"rate_bps": 620, "fixed_paise": 500},
                effective_from=datetime.now(UTC) - timedelta(minutes=1),
                actor=SUPER_ADMIN,
                reason="PDF §9 defaults",
            )
            await publish_policy_version(
                session,
                policy_key="reward.default",
                params={"rate_bps": 700, "fixed_paise": 500},
                effective_from=datetime.now(UTC) + timedelta(days=7),
                actor=SUPER_ADMIN,
                reason="scheduled change",
            )
        async with db.transaction() as session:
            assert await get_current_policy(session, "reward.default") == (
                1,
                {"rate_bps": 620, "fixed_paise": 500},
            )


async def test_concurrent_changes_never_collide_on_version(db_urls: DbUrls) -> None:
    async with database(db_urls.admin, pool_size=10) as db:

        async def toggle(n: int) -> int:
            async with db.transaction() as session:
                return await set_flag(
                    session,
                    key=EXTERNAL_PAYMENT_FLAG,
                    value=n % 2 == 0,
                    actor=SUPER_ADMIN,
                    reason=f"race {n}",
                    environment="dev",
                )

        versions = await asyncio.gather(*(toggle(n) for n in range(10)))
    assert sorted(versions) == list(range(2, 12))


async def test_consumer_api_role_cannot_change_configuration(db_urls: DbUrls) -> None:
    async with database(db_urls.app) as db:
        with pytest.raises(DBAPIError) as caught:
            async with db.transaction() as session:
                await set_flag(
                    session,
                    key=POOLED_CAPACITY_FLAG,
                    value=True,
                    actor=Actor("USER", "USR-MALLORY"),
                    reason="please",
                    environment="dev",
                )
    assert getattr(caught.value.orig, "sqlstate", None) == "42501"
