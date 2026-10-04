"""Seller-evidence timers, behaviour points and the red flag (§0A, §17, §18, §21A; D-056,
D-062 item 5): 12 h freeze and -2, 48 h -2, every further 24 h -2, floor 4, a case at 4."""

from __future__ import annotations

import secrets

import pytest

from tests.integration.auth_helpers import Account
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import execute
from tests.integration.listing_helpers import user_id
from tests.integration.order_helpers import (
    RUPEE,
    P6Env,
    create_order,
    listing_for_sale,
    order_row,
    owner_sql,
    p6_env,
    run_jobs,
    scalar,
    submit_evidence,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

PRICE = 2129 * RUPEE


async def _awaiting_seller(env: P6Env) -> tuple[Account, Account, str, dict[str, object]]:
    seller = await env.member(f"sel{secrets.token_hex(3)}")
    buyer = await env.member(f"buy{secrets.token_hex(3)}")
    listing = await listing_for_sale(env, seller)
    order_id = str((await create_order(env, buyer, listing))["order_id"])
    await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=PRICE)
    row = await order_row(env, order_id)
    assert row["status"] == "AWAITING_SELLER_EVIDENCE"
    return seller, buyer, order_id, row


async def _clock_back(env: P6Env, order_uuid: object, hours: int) -> None:
    await owner_sql(
        env.db_urls,
        "UPDATE core.orders SET seller_evidence_clock_started_at = "
        "now() - make_interval(hours => :h), "
        "buyer_evidence_accepted_at = now() - make_interval(hours => :h) WHERE id = :o",
        {"h": hours, "o": order_uuid},
    )


async def _events(env: P6Env, seller_id: object) -> list[tuple[str, int, int, int, bool]]:
    rows = await execute(
        env.db_urls.migrator,
        "SELECT rule_code, step_no, points_change_tenths, points_after_tenths, floor_applied "
        "FROM ledger.behaviour_events WHERE user_id = :u ORDER BY created_at, id",
        {"u": seller_id},
    )
    return [tuple(row) for row in rows]


async def test_the_pdf_schedule_with_the_floor_and_the_red_flag(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, _, _, row = await _awaiting_seller(env)
        seller_id = await user_id(db_urls, seller.public_id)
        await _clock_back(env, row["id"], 11)
        assert (await run_jobs(db_urls))["timer_steps"] == 0
        await _clock_back(env, row["id"], 12)
        assert (await run_jobs(db_urls))["timer_steps"] == 1
        assert (
            await scalar(
                env, "SELECT status FROM ledger.settlements WHERE order_id = :o", {"o": row["id"]}
            )
            == "FROZEN"
        )  # §0A: frozen at 12 h
        await _clock_back(env, row["id"], 48)
        await run_jobs(db_urls)
        await _clock_back(env, row["id"], 120)  # 72 h, 96 h and 120 h are due too
        await run_jobs(db_urls)
        assert await _events(env, seller_id) == [
            ("SELLER_EVIDENCE_12H", 1, -20, 80, False),
            ("SELLER_EVIDENCE_48H", 1, -20, 60, False),
            ("SELLER_EVIDENCE_24H_STEP", 1, -20, 40, False),  # 72 h: 4 points
            ("SELLER_EVIDENCE_24H_STEP", 2, 0, 40, True),  # the floor (D-062 item 5)
            ("SELLER_EVIDENCE_24H_STEP", 3, 0, 40, True),
        ]
        cases = await execute(
            db_urls.migrator,
            "SELECT status, points_at_trigger_tenths FROM core.admin_intervention_cases "
            "WHERE user_id = :u",
            {"u": seller_id},
        )
        assert cases == [("OPEN", 40)]  # one red-flag case, not one per step
        # Retrying changes nothing (idempotent, §17).
        assert (await run_jobs(db_urls))["timer_steps"] == 0
        assert len(await _events(env, seller_id)) == 5
        # The order itself did not change state (D-055: the timer freezes the settlement).
        assert (
            await order_row(
                env,
                str(
                    await scalar(
                        env, "SELECT public_id FROM core.orders WHERE id = :o", {"o": row["id"]}
                    )
                ),
            )
        )["status"] == "AWAITING_SELLER_EVIDENCE"


async def test_no_deduction_once_the_evidence_is_accepted(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, _, order_id, row = await _awaiting_seller(env)
        seller_id = await user_id(db_urls, seller.public_id)
        await submit_evidence(env, seller, order_id, "SELLER", amount_paise=PRICE)
        await _clock_back(env, row["id"], 60)
        await run_jobs(db_urls)
        assert await _events(env, seller_id) == []


async def test_evidence_submitted_in_time_but_still_being_checked_is_not_penalized(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        seller, _, order_id, row = await _awaiting_seller(env)
        seller_id = await user_id(db_urls, seller.public_id)
        upload = await submit_evidence(
            env, seller, order_id, "SELLER", amount_paise=PRICE, accept=False
        )
        # The submission was made 11 hours after T+0, and processing finished only now at 13 h.
        await _clock_back(env, row["id"], 13)
        await owner_sql(
            db_urls,
            "UPDATE core.payment_evidence_submissions SET created_at = now() - interval '2 hours' "
            "WHERE order_id = :o AND role = 'SELLER'",
            {"o": row["id"]},
        )
        assert upload
        await run_jobs(db_urls)  # accepts the evidence, then the timer finds nothing due
        assert await _events(env, seller_id) == []


async def test_late_evidence_proceeds_but_the_frozen_settlement_stays_frozen(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        seller, _, order_id, row = await _awaiting_seller(env)
        await _clock_back(env, row["id"], 13)
        await run_jobs(db_urls)  # the 12 h step: freeze and -2
        await submit_evidence(env, seller, order_id, "SELLER", amount_paise=PRICE)
        row = await order_row(env, order_id)
        # D-056 item d: late evidence goes on to verification, never completes automatically,
        # and the settlement is not unfrozen by it. D-068: the failed check is held in
        # VERIFYING (no staff case) until someone asks for help.
        assert row["status"] == "VERIFYING"
        assert (
            await scalar(
                env, "SELECT status FROM ledger.settlements WHERE order_id = :o", {"o": row["id"]}
            )
            == "FROZEN"
        )
        reasons = await scalar(
            env,
            "SELECT review_reasons FROM core.transaction_verification_records "
            "WHERE order_id = :o ORDER BY created_at DESC, id DESC LIMIT 1",
            {"o": row["id"]},
        )
        assert "SELLER_EVIDENCE_LATE" in reasons
        cases = await scalar(
            env,
            "SELECT count(*) FROM core.payment_review_cases WHERE order_id = :o",
            {"o": row["id"]},
        )
        assert cases == 0


async def test_a_staff_cancellation_stops_the_timer(db_urls: DbUrls) -> None:
    from strading.auth.staff import StaffPrincipal  # noqa: PLC0415
    from strading.payments import review  # noqa: PLC0415
    from tests.integration.db_helpers import database  # noqa: PLC0415

    async with p6_env(db_urls) as env:
        seller, _, order_id, row = await _awaiting_seller(env)
        seller_id = await user_id(db_urls, seller.public_id)
        await _clock_back(env, row["id"], 13)
        await run_jobs(db_urls)
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            await review.cancel_order(
                session,
                StaffPrincipal("ADM-SUPER0000001", frozenset({"SUPER_ADMIN"})),
                order_public_id=order_id,
                reason_code="SELLER_EVIDENCE_MISSING",
                reason="Seller did not respond",
            )
        await _clock_back(env, row["id"], 100)
        await run_jobs(db_urls)
        assert len(await _events(env, seller_id)) == 1  # only the 12 h step
        assert (
            await scalar(
                env, "SELECT status FROM ledger.settlements WHERE order_id = :o", {"o": row["id"]}
            )
            == "REJECTED"
        )
