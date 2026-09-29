"""Referral commissions (PDF §20, §21, §29; owner decisions D-064 item 6, D-065, D-069).

0.5 % of a referred user's completed purchase, rounded down, one level only; ``PENDING`` until
7 days after completion, then ``CONFIRMED`` by the worker with the referrer's capacity credit;
cancelled or reversed only with new rows. Never cash, never a wallet.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from strading.audit.writer import Actor
from strading.db.engine import Database
from strading.referrals import commissions
from tests.integration.auth_helpers import Account, bearer
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import PERMISSION_DENIED, database, execute, expect_sqlstate
from tests.integration.listing_helpers import user_id
from tests.integration.order_helpers import RUPEE, P6Env, owner_sql, p6_env, run_jobs, scalar
from tests.integration.referral_helpers import completed_purchase, referred_member

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CHECK_VIOLATION = "23514"
UNIQUE_VIOLATION = "23505"
PRICE = 2129 * RUPEE  # 0.5 % = 1,064.5 paise → ₹10.64 (rounded down, D-053)
ACTOR = Actor.system("test")


async def _commissions(env: P6Env, referrer: Account) -> list[tuple[Any, ...]]:
    rows = await execute(
        env.db_urls.migrator,
        "SELECT c.commission_amount_paise, c.commission_rate_bps, s.status, "
        "c.gross_transaction_value_paise FROM ledger.referral_commissions c "
        "JOIN ledger.referral_commission_statuses s ON s.commission_id = c.id "
        "JOIN core.users u ON u.id = c.referrer_user_id WHERE u.public_id = :p "
        "ORDER BY c.created_at",
        {"p": referrer.public_id},
    )
    return [tuple(row) for row in rows]


async def _credits(env: P6Env, account: Account) -> list[tuple[Any, ...]]:
    rows = await execute(
        env.db_urls.migrator,
        "SELECT a.source_type, a.amount_paise FROM ledger.resale_capacity_adjustments a "
        "JOIN core.users u ON u.id = a.user_id WHERE u.public_id = :p "
        "AND a.source_type LIKE 'REFERRAL_COMMISSION%' ORDER BY a.created_at",
        {"p": account.public_id},
    )
    return [tuple(row) for row in rows]


async def _make_due(env: P6Env) -> None:
    """Time travel: the 7-day delay has passed (commission facts are immutable by design)."""
    await owner_sql(
        env.db_urls,
        "UPDATE ledger.referral_commissions SET confirm_after = now() - interval '1 minute'",
    )


async def _confirm(db_urls: DbUrls) -> int:
    async with database(db_urls.admin) as admin:
        return await commissions.confirm_due(admin, actor=ACTOR)


async def test_a_referred_purchase_earns_a_pending_commission_one_level_only(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        grandparent = await env.member("levelzero")
        referrer = await referred_member(env, grandparent, "levelone")
        buyer = await referred_member(env, referrer, "leveltwo")
        seller = await env.member("anyseller")
        await completed_purchase(env, seller, buyer, price=PRICE)
        # Level A: the buyer's own referrer earns 0.5 %, rounded down, pending for 7 days.
        assert await _commissions(env, referrer) == [(1_064, 50, "PENDING", PRICE)]
        # Level B: the referrer's referrer earns nothing, ever (§19).
        assert await _commissions(env, grandparent) == []
        # Nothing counts before confirmation.
        assert await _credits(env, referrer) == []
        due_in = await scalar(
            env,
            "SELECT extract(epoch FROM confirm_after - created_at) "
            "FROM ledger.referral_commissions",
        )
        assert round(float(due_in)) == 7 * 24 * 3600  # owner D-064: 7 days
        policy_version = await scalar(
            env, "SELECT commission_policy_version FROM ledger.referral_commissions"
        )
        assert policy_version == 1


async def test_no_commission_without_a_referrer_and_none_twice(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("plainseller")
        buyer = await env.member("plainbuyer")
        await completed_purchase(env, seller, buyer, price=PRICE)
        assert await scalar(env, "SELECT count(*) FROM ledger.referral_commissions") == 0
        await run_jobs(db_urls)
        assert await scalar(env, "SELECT count(*) FROM ledger.referral_commissions") == 0


async def test_confirmation_after_seven_days_credits_capacity_once(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("confirmer")
        buyer = await referred_member(env, referrer, "confirmbuyer")
        seller = await env.member("confirmseller")
        await completed_purchase(env, seller, buyer, price=PRICE)
        assert await _confirm(db_urls) == 0  # not due yet
        await _make_due(env)
        assert await _confirm(db_urls) == 1
        assert await _commissions(env, referrer) == [(1_064, 50, "CONFIRMED", PRICE)]
        assert await _credits(env, referrer) == [("REFERRAL_COMMISSION", 1_064)]
        assert await _confirm(db_urls) == 0  # never twice
        await run_jobs(db_urls)
        assert await _credits(env, referrer) == [("REFERRAL_COMMISSION", 1_064)]
        actions = await execute(
            db_urls.migrator,
            "SELECT action FROM audit.audit_logs WHERE action LIKE 'referral.commission%' "
            "ORDER BY created_at",
        )
        assert [a[0] for a in actions] == [
            "referral.commission_pending",
            "referral.commission_confirmed",
        ]


async def test_confirmation_waits_for_an_active_referrer_and_a_clean_order(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("heldref")
        buyer = await referred_member(env, referrer, "heldbuyer")
        seller = await env.member("heldseller")
        _, order_uuid = await completed_purchase(env, seller, buyer, price=PRICE)
        await _make_due(env)
        referrer_id = await user_id(db_urls, referrer.public_id)
        await owner_sql(
            db_urls, "UPDATE core.users SET status = 'FROZEN' WHERE id = :u", {"u": referrer_id}
        )
        assert await _confirm(db_urls) == 0
        await owner_sql(
            db_urls, "UPDATE core.users SET status = 'ACTIVE' WHERE id = :u", {"u": referrer_id}
        )
        await owner_sql(
            db_urls,
            "INSERT INTO core.fraud_signals (id, order_id, user_id, signal_code, severity, "
            "blocking, score) VALUES (gen_random_uuid(), :o, :u, 'TEST_SIGNAL', 'HIGH', true, 90)",
            {"o": order_uuid, "u": referrer_id},
        )
        assert await _confirm(db_urls) == 0  # §20: a flagged transaction is not paid
        assert await _commissions(env, referrer) == [(1_064, 50, "PENDING", PRICE)]


async def test_cancel_before_and_reverse_after_confirmation_add_rows_only(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("reverser")
        first_buyer = await referred_member(env, referrer, "cancelbuyer")
        second_buyer = await referred_member(env, referrer, "reversebuyer")
        seller = await env.member("revseller")
        _, cancelled_order = await completed_purchase(env, seller, first_buyer, price=PRICE)
        _, reversed_order = await completed_purchase(env, seller, second_buyer, price=PRICE)
        before = await execute(
            db_urls.migrator,
            "SELECT id, commission_amount_paise, confirm_after FROM ledger.referral_commissions "
            "ORDER BY id",
        )
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            status = await commissions.cancel_or_reverse_for_order(
                session, order_id=cancelled_order, reason="Refund before confirmation", actor=ACTOR
            )
        assert status == "CANCELLED"
        await _make_due(env)
        assert await _confirm(db_urls) == 1  # only the other one
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            status = await commissions.cancel_or_reverse_for_order(
                session, order_id=reversed_order, reason="Refund after confirmation", actor=ACTOR
            )
            again = await commissions.cancel_or_reverse_for_order(
                session, order_id=reversed_order, reason="again", actor=ACTOR
            )
        assert status == "REVERSED"
        assert again is None
        assert sorted(row[2] for row in await _commissions(env, referrer)) == [
            "CANCELLED",
            "REVERSED",
        ]
        assert await _credits(env, referrer) == [
            ("REFERRAL_COMMISSION", 1_064),
            ("REFERRAL_COMMISSION_REVERSAL", -1_064),
        ]
        # The commission rows themselves never changed (only the time-travel fixture above).
        after = await execute(
            db_urls.migrator,
            "SELECT id, commission_amount_paise FROM ledger.referral_commissions ORDER BY id",
        )
        assert [(r[0], r[1]) for r in after] == [(r[0], r[1]) for r in before]


async def test_the_database_guards_commissions(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("guardref")
        buyer = await referred_member(env, referrer, "guardbuyer")
        seller = await env.member("guardseller")
        _, order_uuid = await completed_purchase(env, seller, buyer, price=PRICE)
        commission_id = await scalar(env, "SELECT id FROM ledger.referral_commissions")
        referral_id = await scalar(env, "SELECT id FROM core.referrals")
        referrer_id = await user_id(db_urls, referrer.public_id)
        buyer_id = await user_id(db_urls, buyer.public_id)

        def event(status: str) -> str:
            return (
                "INSERT INTO ledger.referral_commission_events (id, commission_id, to_status, "
                f"reason, actor) VALUES (gen_random_uuid(), '{commission_id}', '{status}', 'x', "
                "'test')"
            )

        # Not before the delay; never confirmed and cancelled; no reversal without confirmation.
        await expect_sqlstate(db_urls.admin, event("CONFIRMED"), CHECK_VIOLATION)
        await expect_sqlstate(db_urls.admin, event("REVERSED"), CHECK_VIOLATION)
        await expect_sqlstate(db_urls.admin, event("PENDING"), CHECK_VIOLATION)
        await execute(db_urls.admin, event("CANCELLED"))
        await _make_due(env)
        await expect_sqlstate(db_urls.admin, event("CONFIRMED"), UNIQUE_VIOLATION)
        # A second commission for the same order, or a wrong amount, is refused.
        insert = (
            "INSERT INTO ledger.referral_commissions (id, public_id, referral_id, "
            "referrer_user_id, referred_user_id, source_order_id, gross_transaction_value_paise, "
            "commission_rate_bps, commission_amount_paise, commission_policy_version, "
            f"confirm_after) VALUES (gen_random_uuid(), 'COM-7F42K91QXM3A', '{referral_id}', "
            f"'{referrer_id}', '{buyer_id}', '{order_uuid}', {PRICE}, 50, {{amount}}, 1, "
            "now() + interval '7 days')"
        )
        await expect_sqlstate(db_urls.admin, insert.format(amount=1_064), UNIQUE_VIOLATION)
        await expect_sqlstate(db_urls.admin, insert.format(amount=1_065), CHECK_VIOLATION)
        # The consumer API role never writes commissions or their events.
        await expect_sqlstate(db_urls.app, insert.format(amount=1_064), PERMISSION_DENIED)
        await expect_sqlstate(db_urls.app, event("CONFIRMED"), PERMISSION_DENIED)
        # And no commission capacity credit exists without a confirmed commission.
        await expect_sqlstate(
            db_urls.admin,
            "INSERT INTO ledger.resale_capacity_adjustments (id, public_id, user_id, "
            "amount_paise, adjustment_kind, reason, actor_type, source_type, source_ref) VALUES "
            f"(gen_random_uuid(), 'ADJ-7F42K91QXM3A', '{referrer_id}', 1064, 'DELTA', 'probe', "
            f"'SYSTEM', 'REFERRAL_COMMISSION', '{commission_id}')",
            CHECK_VIOLATION,
        )


async def test_concurrent_confirmations_credit_once(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("racecomm")
        buyer = await referred_member(env, referrer, "racebuyer")
        seller = await env.member("raceseller")
        await completed_purchase(env, seller, buyer, price=PRICE)
        await _make_due(env)
        async with database(db_urls.admin, pool_size=8) as admin:

            async def confirm(db: Database) -> int:
                return await commissions.confirm_due(db, actor=ACTOR)

            results = await asyncio.gather(*(confirm(admin) for _ in range(6)))
        assert sum(results) == 1
        assert await _credits(env, referrer) == [("REFERRAL_COMMISSION", 1_064)]


async def test_the_team_tab_shows_level_a_fully_and_level_b_masked(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("teamlead")
        direct = await referred_member(env, referrer, "directbuyer")
        await referred_member(env, direct, "secondlevel")
        seller = await env.member("teamseller")
        await completed_purchase(env, seller, direct, price=PRICE)
        await _make_due(env)
        await _confirm(db_urls)
        headers = bearer(referrer.access_token)
        client = env.api.client

        level_a = (await client.get("/v1/referral/level-a", headers=headers)).json()["data"]
        assert level_a["items"] == [
            {
                "username": "directbuyer",  # the full username (PDF §29, D-069)
                "sequence_no": 1,
                "joined_at": level_a["items"][0]["joined_at"],
                "eligible_purchase_count": 1,
                "commission_earned": {"amount_paise": 1_064, "display": "₹10.64"},
            }
        ]
        level_b = (await client.get("/v1/referral/level-b", headers=headers)).json()["data"]
        assert level_b == {
            "items": [{"masked_username": "se***l"}],
            "total_count": 1,
            "next_cursor": None,
        }
        team = (await client.get("/v1/team", headers=headers)).json()["data"]
        assert team["dashboard"]["total_direct_referrals"] == 1
        assert team["dashboard"]["commission_earned_total"]["amount_paise"] == 1_064
        assert team["dashboard"]["commission_earned_today"]["amount_paise"] == 1_064
        assert "Not cash" in team["dashboard"]["label"]
        history = (await client.get("/v1/referral/commission-history", headers=headers)).json()[
            "data"
        ]
        assert [(i["status"], i["amount"]["amount_paise"]) for i in history["items"]] == [
            ("CONFIRMED", 1_064)
        ]
        # Nothing sensitive leaks from any referral view.
        text = json.dumps([level_a, level_b, team, history])
        for secret in (direct.phone, direct.phone[-10:], "secondlevel", "phone"):
            assert secret not in text
        # The level-B user's own view shows nothing about the top referrer's commission.
        mid_view = (
            await client.get("/v1/referral/level-b", headers=bearer(direct.access_token))
        ).json()["data"]
        assert mid_view["total_count"] == 0


async def test_referral_reads_are_scoped_to_the_caller(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("scoped")
        await referred_member(env, referrer, "scopedkid")
        stranger = await env.member("stranger")
        data = (
            await env.api.client.get("/v1/referral/level-a", headers=bearer(stranger.access_token))
        ).json()["data"]
        assert data["items"] == []
        unauthenticated = await env.api.client.get("/v1/referral/level-a")
        assert unauthenticated.status_code == 401
        bad_cursor = await env.api.client.get(
            "/v1/referral/level-b?cursor=bm90LWEtY3Vyc29y", headers=bearer(referrer.access_token)
        )
        assert bad_cursor.status_code == 422
