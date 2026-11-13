"""The private SUPER_ADMIN balance override, "Method 2" (owner decisions D-080 item 3, resolved
Q-058, and D-084; D-081).

SUPER_ADMIN alone may add a positive or negative amount to a selected user's effective capacity.
The override is private: no ledger, history, report, ADMIN or user view shows it, and it writes no
ordinary ledger entry. It is never untraceable: each override has exactly one tamper-evident
security record, in its own hash chain, readable only through the SUPER_ADMIN Private Balance
Overrides section, and the database refuses an override without it. SUPER_ADMIN may hide and
unhide a record (visibility only) and revoke and reinstate an override (its effect only); every
such action is itself recorded in an append-only hash chain, and nothing is ever deleted.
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
from tests.integration.order_helpers import RUPEE, P6Env, fund_capacity, owner_sql
from tests.integration.p8_helpers import ADMIN, SUPER, admin_session, uid_of
from tests.integration.p9_helpers import one, p9_env

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CHECK_VIOLATION = "23514"
ACTIONS = (
    override.hide_override,
    override.unhide_override,
    override.revoke_override,
    override.reinstate_override,
)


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
        "/v1/balance-record?side=INCOME",
        "/v1/balance-record?side=EXPENSE",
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


async def _act(db_urls: DbUrls, function: Any, override_id: str, **values: Any) -> Any:
    async with admin_session(db_urls) as session:
        return await function(
            session,
            values.pop("principal", SUPER),
            override_public_id=override_id,
            reason=values.pop("reason", "Owner decision"),
            request_key=values.pop("request_key", uuid.uuid4()),
        )


async def _records(db_urls: DbUrls, *, include_hidden: bool = False) -> list[Any]:
    async with admin_session(db_urls) as session:
        return await override.override_audit_records(session, SUPER, include_hidden=include_hidden)


async def test_super_admin_overrides_and_one_security_record_is_written(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("overridden")
        user_id = await uid_of(env, user)
        await fund_capacity(env, user, 5000 * RUPEE)
        before_views = await _views(env, user)
        before_counts = await _counts(db_urls)
        # The owner's example: normal capacity 5,000, then +999 and -777.
        added = await _override(db_urls, SUPER, user, amount_paise=999 * RUPEE, reason="Selected")
        assert (added.previous_total_paise, added.new_total_paise) == (500_000, 599_900)
        taken = await _override(db_urls, SUPER, user, amount_paise=-777 * RUPEE)
        assert (taken.previous_total_paise, taken.new_total_paise) == (599_900, 522_200)
        # The capacity value changes, with no calculation shown anywhere.
        assert await _total(db_urls, user_id) == 5222 * RUPEE
        # No ordinary ledger, history, general audit or outbox row was written.
        assert await _counts(db_urls) == before_counts
        # The user's histories, Balance Record and summaries are exactly as before.
        assert await _views(env, user) == before_views
        # Exactly one tamper-evident record per override, readable by SUPER_ADMIN only.
        async with admin_session(db_urls) as session:
            verified = await override.verify_override_chain(session, SUPER)
        records = await _records(db_urls)
        assert [(r.override_id, r.amount_paise, r.new_total_paise) for r in records] == [
            (taken.override_id, -77_700, 522_200),
            (added.override_id, 99_900, 599_900),
        ]
        assert {r.kind for r in records} == {"DELTA"}
        assert {r.actor_staff_id for r in records} == {SUPER.staff_id}
        assert {r.user_id for r in records} == {user.public_id}
        assert {(r.hidden, r.active) for r in records} == {(False, True)}
        assert records[1].reason == "Selected"
        assert all(len(r.row_hash) == 64 for r in records)
        assert verified.ok
        assert verified.rows_checked == 2


async def test_the_private_override_is_delta_only(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("deltaonly")
        user_id = await uid_of(env, user)
        # SET_TO_TARGET is refused by the database, whatever the caller.
        await expect_sqlstate(
            db_urls.admin,
            "INSERT INTO ledger.capacity_overrides (id, public_id, request_key, user_id, kind, "
            "amount_paise, previous_total_paise, new_total_paise, staff_id, reason) VALUES "
            f"(gen_random_uuid(), 'OVR-7F42K91QXM3A', gen_random_uuid(), '{user_id}', "
            "'SET_TO_TARGET', 100, 0, 100, 'STF-SUPER', 'target')",
            CHECK_VIOLATION,
        )
        for bad in (0, True, 1.5):
            with pytest.raises(AppError):
                await _override(db_urls, SUPER, user, amount_paise=bad)
        with pytest.raises(TypeError):
            await _override(db_urls, SUPER, user, kind="SET_TO_TARGET", amount_paise=100)


async def test_revoke_and_reinstate_change_only_the_effect(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("revoked")
        user_id = await uid_of(env, user)
        await fund_capacity(env, user, 5000 * RUPEE)
        added = await _override(db_urls, SUPER, user, amount_paise=999 * RUPEE)
        await _override(db_urls, SUPER, user, amount_paise=-777 * RUPEE)
        before_counts = await _counts(db_urls)
        revoked = await _act(db_urls, override.revoke_override, added.override_id)
        assert (revoked.action, revoked.active, revoked.hidden) == ("REVOKE", False, False)
        assert await _total(db_urls, user_id) == 4223 * RUPEE  # 5,000 - 777
        with pytest.raises(AppError) as again:
            await _act(db_urls, override.revoke_override, added.override_id)
        assert again.value.code.value == "CONFLICT_STATE"
        # The override and its security record are kept, marked inactive.
        records = {r.override_id: r for r in await _records(db_urls)}
        assert records[added.override_id].active is False
        assert records[added.override_id].amount_paise == 99_900
        restored = await _act(db_urls, override.reinstate_override, added.override_id)
        assert restored.active is True
        assert await _total(db_urls, user_id) == 5222 * RUPEE
        with pytest.raises(AppError):
            await _act(db_urls, override.reinstate_override, added.override_id)
        async with admin_session(db_urls) as session:
            history = await override.override_action_records(
                session, SUPER, override_public_id=added.override_id
            )
            verified = await override.verify_override_chain(session, SUPER)
        assert [row.action for row in history] == ["REVOKE", "REINSTATE"]
        assert {row.actor_staff_id for row in history} == {SUPER.staff_id}
        assert (verified.ok, verified.rows_checked) == (True, 4)
        assert await one(db_urls, "SELECT count(*) FROM audit.capacity_override_audit") == 2
        # Still nothing in any ordinary ledger, history, general audit or outbox table.
        assert await _counts(db_urls) == before_counts


async def test_hide_and_unhide_change_only_the_visibility(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("hidden")
        user_id = await uid_of(env, user)
        first = await _override(db_urls, SUPER, user, amount_paise=40_000)
        second = await _override(db_urls, SUPER, user, amount_paise=-10_000)
        hidden = await _act(db_urls, override.hide_override, first.override_id)
        assert (hidden.hidden, hidden.active) == (True, True)
        # Gone from the normal list, still there when asked for, still effective.
        assert [r.override_id for r in await _records(db_urls)] == [second.override_id]
        everything = await _records(db_urls, include_hidden=True)
        assert [(r.override_id, r.hidden) for r in everything] == [
            (second.override_id, False),
            (first.override_id, True),
        ]
        assert await _total(db_urls, user_id) == 30_000
        with pytest.raises(AppError):
            await _act(db_urls, override.hide_override, first.override_id)
        await _act(db_urls, override.unhide_override, first.override_id)
        assert [r.override_id for r in await _records(db_urls)] == [
            second.override_id,
            first.override_id,
        ]
        with pytest.raises(AppError):
            await _act(db_urls, override.unhide_override, first.override_id)
        # The underlying security records never changed.
        assert await one(db_urls, "SELECT count(*) FROM audit.capacity_override_audit") == 2


async def test_admin_and_consumers_can_neither_override_nor_read_the_records(
    db_urls: DbUrls,
) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("protected")
        done = await _override(db_urls, SUPER, user, amount_paise=10_000)
        for principal in (ADMIN, object(), None):
            with pytest.raises(AppError) as denied:
                await _override(db_urls, principal, user, amount_paise=10_000)
            assert denied.value.code.value == "FORBIDDEN"
            for function in ACTIONS:
                with pytest.raises(AppError) as refused:
                    await _act(db_urls, function, done.override_id, principal=principal)
                assert refused.value.code.value == "FORBIDDEN"
            async with admin_session(db_urls) as session:
                with pytest.raises(AppError):
                    await override.override_audit_records(session, principal)
                with pytest.raises(AppError):
                    await override.override_action_records(
                        session, principal, override_public_id=done.override_id
                    )
        assert await one(db_urls, "SELECT count(*) FROM ledger.capacity_overrides") == 1
        assert await one(db_urls, "SELECT count(*) FROM audit.capacity_override_actions") == 0
        # Normal reports (the reporting role) and the consumer API see none of the tables.
        for url in (db_urls.readonly, db_urls.app):
            for table in (
                "ledger.capacity_overrides",
                "audit.capacity_override_audit",
                "audit.capacity_override_actions",
            ):
                await expect_sqlstate(url, f"SELECT count(*) FROM {table}", PERMISSION_DENIED)


async def test_the_security_records_are_tamper_evident_and_cannot_be_removed(
    db_urls: DbUrls,
) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("tamperproof")
        first = await _override(db_urls, SUPER, user, amount_paise=25_000)
        await _override(db_urls, SUPER, user, amount_paise=5_000)
        await _act(db_urls, override.hide_override, first.override_id)
        # No role, not even the table owner, may change or delete a record, action or override.
        for table in (
            "audit.capacity_override_audit",
            "audit.capacity_override_actions",
            "ledger.capacity_overrides",
        ):
            await expect_sqlstate(db_urls.migrator, f"DELETE FROM {table}", RAISE_EXCEPTION)
            await expect_sqlstate(
                db_urls.migrator, f"UPDATE {table} SET reason = 'x'", RAISE_EXCEPTION
            )
            await expect_sqlstate(db_urls.admin, f"DELETE FROM {table}", PERMISSION_DENIED)
        # A superuser who bypasses the triggers and edits an action is detected ...
        await owner_sql(
            db_urls,
            "UPDATE audit.capacity_override_actions SET action = 'UNHIDE' WHERE chain_position = 1",
        )
        async with admin_session(db_urls) as session:
            verified = await override.verify_override_chain(session, SUPER)
        assert (verified.ok, verified.first_bad_position, verified.problem) == (
            False,
            1,
            "action chain: content altered",
        )
        # ... and so is an edited override record.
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
        done = await _override(db_urls, SUPER, user, amount_paise=100)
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
            # The database also refuses an action that is not a valid change of state.
            with pytest.raises(Exception, match="not allowed in its current state"):
                async with db.transaction() as session:
                    await session.execute(
                        text(
                            "INSERT INTO audit.capacity_override_actions (id, chain_position, "
                            "request_key, override_id, override_public_id, action, "
                            "actor_staff_id, reason, prev_hash, row_hash) VALUES "
                            "(gen_random_uuid(), 0, gen_random_uuid(), :o, :p, 'REINSTATE', "
                            "'STF-SUPER', 'not revoked', '', '')"
                        ),
                        {"o": override_id, "p": done.override_id},
                    )
        assert await _total(db_urls, user_id) == 100


async def test_overrides_and_actions_are_idempotent_and_serialized(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("idempotent")
        user_id = await uid_of(env, user)
        key = uuid.uuid4()
        first = await _override(db_urls, SUPER, user, amount_paise=70_000, request_key=key)
        again = await _override(db_urls, SUPER, user, amount_paise=70_000, request_key=key)
        assert (again.override_id, again.replayed) == (first.override_id, True)
        with pytest.raises(AppError):  # another request under the same key
            await _override(db_urls, SUPER, user, amount_paise=80_000, request_key=key)
        action_key = uuid.uuid4()
        revoked = await _act(
            db_urls, override.revoke_override, first.override_id, request_key=action_key
        )
        replay = await _act(
            db_urls, override.revoke_override, first.override_id, request_key=action_key
        )
        assert (replay.replayed, replay.active) == (True, False)
        assert not revoked.replayed
        with pytest.raises(AppError):  # another action under the same key
            await _act(db_urls, override.hide_override, first.override_id, request_key=action_key)
        assert await one(db_urls, "SELECT count(*) FROM audit.capacity_override_actions") == 1
        # Concurrent changes take the user's capacity lock one after another.
        results = await asyncio.gather(
            *(_override(db_urls, SUPER, user, amount_paise=1_000) for _ in range(5))
        )
        assert sorted(r.new_total_paise for r in results) == [1_000, 2_000, 3_000, 4_000, 5_000]
        assert await _total(db_urls, user_id) == 5_000
        assert await one(db_urls, "SELECT count(*) FROM audit.capacity_override_audit") == 6
        async with admin_session(db_urls) as session:
            assert (await override.verify_override_chain(session, SUPER)).ok
