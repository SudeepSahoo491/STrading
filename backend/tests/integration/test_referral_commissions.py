"""Referral commissions (PDF §20, §21, §29; owner decisions D-065, D-069, D-080 item 5).

0.5 % of a referred user's completed purchase, rounded down, one level only, credited to the
referrer **immediately** in the purchase's finalization transaction together with the
referrer's capacity credit (the 7-day waiting period is removed, D-080 item 5); reversed only
with new rows. Never cash, never a wallet.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from strading.audit.writer import Actor
from strading.referrals import commissions
from tests.integration.auth_helpers import Account, bearer
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import (
    PERMISSION_DENIED,
    database,
    execute,
    expect_sqlstate,
    set_user_status,
)
from tests.integration.listing_helpers import user_id
from tests.integration.order_helpers import RUPEE, P6Env, p6_env, run_jobs, scalar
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


async def test_a_referred_purchase_credits_the_commission_at_once_one_level_only(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        grandparent = await env.member("levelzero")
        referrer = await referred_member(env, grandparent, "levelone")
        buyer = await referred_member(env, referrer, "leveltwo")
        seller = await env.member("anyseller")
        await completed_purchase(env, seller, buyer, price=PRICE)
        # Level A: the buyer's own referrer earns 0.5 %, rounded down, credited at once.
        assert await _commissions(env, referrer) == [(1_064, 50, "CONFIRMED", PRICE)]
        assert await _credits(env, referrer) == [("REFERRAL_COMMISSION", 1_064)]
        # Level B: the referrer's referrer earns nothing, ever (§19).
        assert await _commissions(env, grandparent) == []
        waited = await scalar(
            env,
            "SELECT extract(epoch FROM confirm_after - created_at) "
            "FROM ledger.referral_commissions",
        )
        assert float(waited) <= 0  # no waiting period (owner D-080 item 5)
        policy_version = await scalar(
            env, "SELECT commission_policy_version FROM ledger.referral_commissions"
        )
        assert policy_version == 2  # the policy version without the delay


async def test_no_commission_without_a_referrer_and_none_twice(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("plainseller")
        buyer = await env.member("plainbuyer")
        await completed_purchase(env, seller, buyer, price=PRICE)
        assert await scalar(env, "SELECT count(*) FROM ledger.referral_commissions") == 0
        await run_jobs(db_urls)
        assert await scalar(env, "SELECT count(*) FROM ledger.referral_commissions") == 0


async def test_the_commission_and_its_credit_are_written_once(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("confirmer")
        buyer = await referred_member(env, referrer, "confirmbuyer")
        seller = await env.member("confirmseller")
        await completed_purchase(env, seller, buyer, price=PRICE)
        await run_jobs(db_urls)  # no worker adds anything later
        assert await _credits(env, referrer) == [("REFERRAL_COMMISSION", 1_064)]
        actions = await execute(
            db_urls.migrator,
            "SELECT action FROM audit.audit_logs WHERE action LIKE 'referral.commission%' "
            "ORDER BY created_at",
        )
        assert [a[0] for a in actions] == ["referral.commission_confirmed"]


async def test_a_restricted_referrer_is_still_credited_but_cannot_list(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("heldref")
        buyer = await referred_member(env, referrer, "heldbuyer")
        seller = await env.member("heldseller")
        referrer_id = await user_id(db_urls, referrer.public_id)
        await set_user_status(db_urls.migrator, "FROZEN", user_id=referrer_id)
        await completed_purchase(env, seller, buyer, price=PRICE)
        # D-080 item 5: credited when the purchase completes; a frozen account has no can_sell,
        # so the capacity cannot be used until the account is restored (D-076 item 3).
        assert await _commissions(env, referrer) == [(1_064, 50, "CONFIRMED", PRICE)]
        assert await _credits(env, referrer) == [("REFERRAL_COMMISSION", 1_064)]


async def test_a_refund_reversal_adds_rows_only(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("reverser")
        buyer = await referred_member(env, referrer, "reversebuyer")
        seller = await env.member("revseller")
        _, reversed_order = await completed_purchase(env, seller, buyer, price=PRICE)
        before = await execute(
            db_urls.migrator,
            "SELECT id, commission_amount_paise, confirm_after FROM ledger.referral_commissions",
        )
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            status = await commissions.cancel_or_reverse_for_order(
                session, order_id=reversed_order, reason="Refund", actor=ACTOR
            )
            again = await commissions.cancel_or_reverse_for_order(
                session, order_id=reversed_order, reason="again", actor=ACTOR
            )
        assert status == "REVERSED"
        assert again is None
        assert [row[2] for row in await _commissions(env, referrer)] == ["REVERSED"]
        assert await _credits(env, referrer) == [
            ("REFERRAL_COMMISSION", 1_064),
            ("REFERRAL_COMMISSION_REVERSAL", -1_064),
        ]
        after = await execute(
            db_urls.migrator,
            "SELECT id, commission_amount_paise, confirm_after FROM ledger.referral_commissions",
        )
        assert after == before  # the commission row itself never changes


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

        # PENDING only first; confirmed once; never confirmed and cancelled.
        await expect_sqlstate(db_urls.admin, event("PENDING"), CHECK_VIOLATION)
        await expect_sqlstate(db_urls.admin, event("CONFIRMED"), UNIQUE_VIOLATION)
        await expect_sqlstate(db_urls.admin, event("CANCELLED"), UNIQUE_VIOLATION)
        # A second commission for the same order, or a wrong amount, is refused.
        insert = (
            "INSERT INTO ledger.referral_commissions (id, public_id, referral_id, "
            "referrer_user_id, referred_user_id, source_order_id, gross_transaction_value_paise, "
            "commission_rate_bps, commission_amount_paise, commission_policy_version, "
            f"confirm_after) VALUES (gen_random_uuid(), 'COM-7F42K91QXM3A', '{referral_id}', "
            f"'{referrer_id}', '{buyer_id}', '{order_uuid}', {PRICE}, 50, {{amount}}, 2, now())"
        )
        await expect_sqlstate(db_urls.admin, insert.format(amount=1_064), UNIQUE_VIOLATION)
        await expect_sqlstate(db_urls.admin, insert.format(amount=1_065), CHECK_VIOLATION)
        # The consumer API role never writes commissions or their events.
        await expect_sqlstate(db_urls.app, insert.format(amount=1_064), PERMISSION_DENIED)
        await expect_sqlstate(db_urls.app, event("CONFIRMED"), PERMISSION_DENIED)
        # And no commission capacity credit exists without its confirmed commission.
        await expect_sqlstate(
            db_urls.admin,
            "INSERT INTO ledger.resale_capacity_adjustments (id, public_id, user_id, "
            "amount_paise, adjustment_kind, reason, actor_type, source_type, source_ref) VALUES "
            f"(gen_random_uuid(), 'ADJ-7F42K91QXM3A', '{referrer_id}', 1064, 'DELTA', 'probe', "
            "'SYSTEM', 'REFERRAL_COMMISSION', gen_random_uuid())",
            CHECK_VIOLATION,
        )


async def test_the_team_tab_shows_level_a_fully_and_level_b_masked(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("teamlead")
        direct = await referred_member(env, referrer, "directbuyer")
        await referred_member(env, direct, "secondlevel")
        seller = await env.member("teamseller")
        await completed_purchase(env, seller, direct, price=PRICE)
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
        assert team["dashboard"]["label"] == "Referral commission"  # owner wording, D-124
        # Change request #15: the published Level A rate (the seeded 0.5 %) for the Team page.
        assert team["dashboard"]["commission_rate_bps"] == 50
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
