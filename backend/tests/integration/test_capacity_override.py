"""The secret SUPER_ADMIN capacity override (owner decision D-080 item 3, resolved Q-058; D-081).

SUPER_ADMIN alone may set or change a selected user's internal capacity. The override is hidden:
no ledger, history, report, ADMIN or user view shows it, and it writes no ordinary ledger entry.
It is never untraceable: each override has exactly one tamper-evident security record, in its own
hash chain, readable only through the SUPER_ADMIN security area, and the database refuses an
override without it. The records cannot be changed or deleted by any role.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from sqlalchemy import text

from strading.adjustments import override
from strading.core.errors import AppError
from strading.listings import capacity
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import (
    PERMISSION_DENIED,
    RAISE_EXCEPTION,
    database,
    expect_sqlstate,
)
from tests.integration.order_helpers import P6Env, owner_sql
from tests.integration.p8_helpers import ADMIN, SUPER, admin_session, uid_of
from tests.integration.p9_helpers import one, p9_env

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CHECK_VIOLATION = "23514"


async def _counts(db_urls: DbUrls) -> tuple[Any, ...]:
    """Every ordinary ledger, history and audit table an override must never touch."""
    rows = await one(
        db_urls,
        "SELECT ARRAY[(SELECT count(*) FROM ledger.resale_capacity_adjustments), "
        "(SELECT count(*) FROM ledger.adjustments), "
        "(SELECT count(*) FROM ledger.reward_ledger), "
        "(SELECT count(*) FROM ledger.referral_commissions), "
        "(SELECT count(*) FROM audit.audit_logs), "
        "(SELECT count(*) FROM ops.outbox_events)]",
    )
    return tuple(rows)


async def _total(db_urls: DbUrls, user_id: uuid.UUID) -> int:
    async with database(db_urls.app) as db, db.transaction() as session:
        return await capacity.pooled_total(session, user_id)


async def _views(env: P6Env, account: Any) -> list[Any]:
    paths = (
        "/v1/balance-history",
        "/v1/rewards/history",
        "/v1/rewards/summary",
        "/v1/referral/commission-history",
        "/v1/referral/dashboard",
    )
    return [(await env.api.get(path, account)).json()["data"] for path in paths]


async def _override(db_urls: DbUrls, principal: object, user: Any, **values: Any) -> Any:
    async with admin_session(db_urls) as session:
        return await override.override_capacity(
            session,
            principal,
            user_public_id=user.public_id,
            reason=values.pop("reason", "Selected account"),
            request_key=values.pop("request_key", uuid.uuid4()),
            **values,
        )


async def test_super_admin_overrides_and_one_security_record_is_written(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("overridden")
        user_id = await uid_of(env, user)
        before_views = await _views(env, user)
        before_counts = await _counts(db_urls)
        assert await _total(db_urls, user_id) == 0
        done = await _override(
            db_urls, SUPER, user, kind="SET_TO_TARGET", amount_paise=500_000, reason="Selected"
        )
        assert (done.previous_total_paise, done.new_total_paise) == (0, 500_000)
        changed = await _override(db_urls, SUPER, user, kind="DELTA", amount_paise=-120_000)
        assert (changed.previous_total_paise, changed.new_total_paise) == (500_000, 380_000)
        # The capacity value changes, with no calculation shown anywhere.
        assert await _total(db_urls, user_id) == 380_000
        # No ordinary ledger, history, general audit or outbox row was written.
        assert await _counts(db_urls) == before_counts
        # The user's histories and summaries are exactly as before.
        assert await _views(env, user) == before_views
        # Exactly one tamper-evident record per override, readable by SUPER_ADMIN only.
        async with admin_session(db_urls) as session:
            records = await override.override_audit_records(session, SUPER)
            verified = await override.verify_override_chain(session, SUPER)
        assert [(r.override_id, r.previous_total_paise, r.new_total_paise) for r in records] == [
            (changed.override_id, 500_000, 380_000),
            (done.override_id, 0, 500_000),
        ]
        assert {r.actor_staff_id for r in records} == {SUPER.staff_id}
        assert {r.user_id for r in records} == {user.public_id}
        assert records[1].reason == "Selected"
        assert all(len(r.row_hash) == 64 for r in records)
        assert verified.ok
        assert verified.rows_checked == 2


async def test_admin_and_consumers_can_neither_override_nor_read_the_records(
    db_urls: DbUrls,
) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("protected")
        await _override(db_urls, SUPER, user, kind="DELTA", amount_paise=10_000)
        for principal in (ADMIN, object(), None):
            with pytest.raises(AppError) as denied:
                await _override(db_urls, principal, user, kind="DELTA", amount_paise=10_000)
            assert denied.value.code.value == "FORBIDDEN"
            async with admin_session(db_urls) as session:
                with pytest.raises(AppError):
                    await override.override_audit_records(session, principal)
        assert await one(db_urls, "SELECT count(*) FROM ledger.capacity_overrides") == 1
        # Normal reports (the reporting role) and the consumer API see neither table.
        for url in (db_urls.readonly, db_urls.app):
            for table in ("ledger.capacity_overrides", "audit.capacity_override_audit"):
                await expect_sqlstate(url, f"SELECT count(*) FROM {table}", PERMISSION_DENIED)


async def test_the_security_record_is_tamper_evident_and_cannot_be_removed(
    db_urls: DbUrls,
) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("tamperproof")
        await _override(db_urls, SUPER, user, kind="DELTA", amount_paise=25_000)
        await _override(db_urls, SUPER, user, kind="DELTA", amount_paise=5_000)
        # No role, not even the table owner, may change or delete a record or an override.
        for table in ("audit.capacity_override_audit", "ledger.capacity_overrides"):
            await expect_sqlstate(db_urls.migrator, f"DELETE FROM {table}", RAISE_EXCEPTION)
            await expect_sqlstate(
                db_urls.migrator, f"UPDATE {table} SET reason = 'x'", RAISE_EXCEPTION
            )
            await expect_sqlstate(db_urls.admin, f"DELETE FROM {table}", PERMISSION_DENIED)
        # A superuser who bypasses the triggers and edits a record is detected.
        await owner_sql(
            db_urls,
            "UPDATE audit.capacity_override_audit SET new_total_paise = 999 "
            "WHERE chain_position = 1",
        )
        async with admin_session(db_urls) as session:
            verified = await override.verify_override_chain(session, SUPER)
        assert (verified.ok, verified.first_bad_position, verified.problem) == (
            False,
            1,
            "content altered",
        )


async def test_an_override_cannot_commit_without_its_security_record(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("unaudited")
        user_id = await uid_of(env, user)
        await expect_sqlstate(
            db_urls.admin,
            "INSERT INTO ledger.capacity_overrides (id, public_id, request_key, user_id, kind, "
            "amount_paise, previous_total_paise, new_total_paise, staff_id, reason) VALUES "
            f"(gen_random_uuid(), 'OVR-7F42K91QXM3A', gen_random_uuid(), '{user_id}', 'DELTA', "
            "100, 0, 100, 'STF-SUPER', 'no record')",
            CHECK_VIOLATION,
        )
        # A record must repeat its override exactly; it cannot be forged for another value.
        done = await _override(db_urls, SUPER, user, kind="DELTA", amount_paise=100)
        override_id = await one(
            db_urls,
            "SELECT id FROM ledger.capacity_overrides WHERE public_id = :p",
            {"p": done.override_id},
        )
        async with database(db_urls.admin) as db:
            with pytest.raises(Exception, match="repeats its override exactly"):
                async with db.transaction() as session:
                    await session.execute(
                        text(
                            "INSERT INTO audit.capacity_override_audit (id, chain_position, "
                            "override_id, override_public_id, actor_staff_id, target_user_id, "
                            "target_user_public_id, previous_total_paise, new_total_paise, "
                            "amount_paise, kind, reason, prev_hash, row_hash) VALUES "
                            "(gen_random_uuid(), 0, :o, :p, 'STF-SUPER', :u, :up, 0, 1, 1, "
                            "'DELTA', 'forged', '', '')"
                        ),
                        {
                            "o": override_id,
                            "p": done.override_id,
                            "u": user_id,
                            "up": user.public_id,
                        },
                    )
        assert await _total(db_urls, user_id) == 100


async def test_overrides_are_idempotent_and_serialized(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("idempotent")
        user_id = await uid_of(env, user)
        key = uuid.uuid4()
        first = await _override(
            db_urls, SUPER, user, kind="SET_TO_TARGET", amount_paise=70_000, request_key=key
        )
        again = await _override(
            db_urls, SUPER, user, kind="SET_TO_TARGET", amount_paise=70_000, request_key=key
        )
        assert (again.override_id, again.replayed) == (first.override_id, True)
        with pytest.raises(AppError):  # another request under the same key
            await _override(
                db_urls, SUPER, user, kind="SET_TO_TARGET", amount_paise=80_000, request_key=key
            )
        with pytest.raises(AppError):  # an override must change the value
            await _override(db_urls, SUPER, user, kind="SET_TO_TARGET", amount_paise=70_000)
        # Concurrent changes take the user's capacity lock one after another.
        results = await asyncio.gather(
            *(_override(db_urls, SUPER, user, kind="DELTA", amount_paise=1_000) for _ in range(5))
        )
        assert sorted(r.new_total_paise for r in results) == [
            71_000,
            72_000,
            73_000,
            74_000,
            75_000,
        ]
        assert await _total(db_urls, user_id) == 75_000
        assert await one(db_urls, "SELECT count(*) FROM audit.capacity_override_audit") == 6
        async with admin_session(db_urls) as session:
            assert (await override.verify_override_chain(session, SUPER)).ok
