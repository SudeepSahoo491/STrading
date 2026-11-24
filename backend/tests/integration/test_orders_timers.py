"""Seller-evidence timers, behaviour points and the red flag (§0A, §17, §18, §21A; D-056,
D-062 item 5): 12 h freeze and -2, 48 h -2, every further 24 h -2, floor 4, a case at 4. The late
window (owner, D-119): evidence from 16 h to 64 h, always reviewed; a case when it closes."""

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


async def _clock_back_minutes(env: P6Env, order_uuid: object, minutes: int) -> None:
    await owner_sql(
        env.db_urls,
        "UPDATE core.orders SET seller_evidence_clock_started_at = "
        "now() - make_interval(mins => :m), "
        "buyer_evidence_accepted_at = now() - make_interval(mins => :m) WHERE id = :o",
        {"m": minutes, "o": order_uuid},
    )


async def _cases(env: P6Env, order_uuid: object) -> list[tuple[str, list[str]]]:
    rows = await execute(
        env.db_urls.migrator,
        "SELECT status, reasons FROM core.payment_review_cases WHERE order_id = :o",
        {"o": order_uuid},
    )
    return [(row[0], list(row[1])) for row in rows]


async def test_late_evidence_goes_to_super_admin_and_the_settlement_stays_frozen(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        seller, _, order_id, row = await _awaiting_seller(env)
        await _clock_back(env, row["id"], 17)
        await run_jobs(db_urls)  # the 12 h step: freeze and -2
        await submit_evidence(env, seller, order_id, "SELLER", amount_paise=PRICE)
        row = await order_row(env, order_id)
        # D-119: late evidence never completes by itself; a case opens at once, without anyone
        # asking for help. D-056 item d: the settlement is not unfrozen by it.
        assert row["status"] == "UNDER_REVIEW"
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
        cases = await _cases(env, row["id"])
        assert len(cases) == 1
        assert cases[0][0] == "OPEN"
        assert "LATE_SELLER_EVIDENCE" in cases[0][1]
        # No purchase reward, licence or sale was written (§56).
        licences = await scalar(
            env, "SELECT count(*) FROM core.licenses WHERE original_order_id = :o", {"o": row["id"]}
        )
        assert licences == 0


@pytest.mark.parametrize(
    ("minutes", "allowed"),
    [
        (12 * 60 - 1, True),  # just before the deadline
        (12 * 60, False),  # the deadline
        (12 * 60 + 1, False),
        (16 * 60 - 1, False),  # just before the late window
        (16 * 60, True),  # it opens
        (16 * 60 + 1, True),
        (64 * 60 - 1, True),  # just before it closes
        (64 * 60, False),  # it closes
        (64 * 60 + 1, False),
    ],
)
async def test_the_seller_window_boundaries(db_urls: DbUrls, minutes: int, allowed: bool) -> None:
    async with p6_env(db_urls) as env:
        seller, _, order_id, row = await _awaiting_seller(env)
        await _clock_back_minutes(env, row["id"], minutes)
        grant = await env.api.evidence_upload(seller, order_id)
        assert (grant.status_code == 201) is allowed, grant.text
        if not allowed:
            code = grant.json()["error"]["code"]
            assert code == ("EVIDENCE_WINDOW_CLOSED" if minutes >= 64 * 60 else "CONFLICT_STATE")


async def test_the_backend_refuses_a_submission_outside_the_window(db_urls: DbUrls) -> None:
    # The upload grant was issued in time; the submission itself is checked again.
    async with p6_env(db_urls) as env:
        seller, _, order_id, row = await _awaiting_seller(env)
        grant = await env.api.evidence_upload(seller, order_id)
        upload_id = str(grant.json()["data"]["upload_id"])
        await _clock_back(env, row["id"], 13)
        submitted = await env.api.submit(
            seller, order_id, "SELLER", upload_id=upload_id, amount_paise=PRICE
        )
        assert submitted.status_code == 409
        assert "late evidence" in submitted.json()["error"]["message"]


async def test_the_seller_sees_when_late_evidence_opens(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer, order_id, row = await _awaiting_seller(env)
        await _clock_back(env, row["id"], 13)
        data = (await env.api.get(f"/v1/orders/{order_id}", seller)).json()["data"]
        assert data["next_action"] == "WAIT_FOR_LATE_WINDOW"
        assert data["seller_late_window"]["state"] == "NOT_YET"
        await _clock_back(env, row["id"], 20)
        data = (await env.api.get(f"/v1/orders/{order_id}", seller)).json()["data"]
        assert (data["next_action"], data["seller_late_window"]["state"]) == (
            "SUBMIT_EVIDENCE",
            "LATE",
        )
        await _clock_back(env, row["id"], 65)
        data = (await env.api.get(f"/v1/orders/{order_id}", seller)).json()["data"]
        assert (data["next_action"], data["seller_late_window"]["state"]) == (
            "WAIT_FOR_VERIFICATION",
            "CLOSED",
        )
        # The buyer never sees the seller's window.
        buyer_view = (await env.api.get(f"/v1/orders/{order_id}", buyer)).json()["data"]
        assert buyer_view["seller_late_window"] is None


async def test_a_closed_window_opens_one_case_and_the_steps_continue(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, _, order_id, row = await _awaiting_seller(env)
        seller_id = await user_id(db_urls, seller.public_id)
        await _clock_back(env, row["id"], 65)
        await run_jobs(db_urls)
        cases = await _cases(env, row["id"])
        assert cases == [("OPEN", ["SELLER_EVIDENCE_WINDOW_CLOSED"])]
        await run_jobs(db_urls)  # retried: still one case
        assert len(await _cases(env, row["id"])) == 1
        # The penalty steps are unchanged (D-059): 12 h and 48 h are due at 65 h.
        assert [event[0] for event in await _events(env, seller_id)] == [
            "SELLER_EVIDENCE_12H",
            "SELLER_EVIDENCE_48H",
        ]
        assert (await order_row(env, order_id))["status"] == "AWAITING_SELLER_EVIDENCE"
        notices = await execute(
            db_urls.migrator,
            "SELECT event_type FROM ops.outbox_events "
            "WHERE event_type = 'seller.late_window_closed' AND aggregate_id = :o",
            {"o": order_id},
        )
        assert len(notices) == 1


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


# ---- D-153 (owner): SUPER_ADMIN decides an order whose seller window closed ---------------------


async def test_super_admin_completes_an_order_after_the_window_closed(db_urls: DbUrls) -> None:
    from strading.auth.staff import StaffPrincipal  # noqa: PLC0415
    from strading.payments import review  # noqa: PLC0415
    from tests.integration.db_helpers import database  # noqa: PLC0415

    async with p6_env(db_urls) as env:
        seller, buyer, order_id, row = await _awaiting_seller(env)
        seller_id = await user_id(db_urls, seller.public_id)
        buyer_id = await user_id(db_urls, buyer.public_id)
        await _clock_back(env, row["id"], 65)
        await run_jobs(db_urls)
        assert await _cases(env, row["id"]) == [("OPEN", ["SELLER_EVIDENCE_WINDOW_CLOSED"])]
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            outcome = await review.approve_payment(
                session,
                StaffPrincipal("ADM-SUPER0000001", frozenset({"SUPER_ADMIN"})),
                order_public_id=order_id,
                amount_received_paise=PRICE,
                reason="Buyer paid; seller never answered",
            )
        assert outcome.seller_bonus_paise == 0
        assert (await order_row(env, order_id))["status"] == "COMPLETED"
        assert await _cases(env, row["id"]) == [
            ("RESOLVED_VERIFIED", ["SELLER_EVIDENCE_WINDOW_CLOSED"])
        ]
        settlement = await scalar(
            env, "SELECT status FROM ledger.settlements WHERE order_id = :o", {"o": row["id"]}
        )
        assert settlement == "COMPLETED"
        licences = await scalar(
            env,
            "SELECT count(*) FROM core.licenses "
            "WHERE original_order_id = :o AND grantee_user_id = :b",
            {"o": row["id"], "b": buyer_id},
        )
        assert licences == 1
        # The buyer gets the purchase reward; the seller no sale reward and no recovery.
        entries = await execute(
            db_urls.migrator,
            "SELECT user_id, entry_type FROM ledger.reward_ledger WHERE source_order_id = :o",
            {"o": row["id"]},
        )
        assert [(r[0], r[1]) for r in entries] == [(buyer_id, "PURCHASE_REWARD")]
        rules = [event[0] for event in await _events(env, seller_id)]
        assert "RECOVERY_SALE" not in rules
        assert rules[:2] == ["SELLER_EVIDENCE_12H", "SELLER_EVIDENCE_48H"]  # penalties kept
        audit = await scalar(
            env,
            "SELECT after_snapshot->>'seller_evidence_waived' FROM audit.audit_logs "
            "WHERE action = 'payment.approved_by_staff' AND resource_id = :o",
            {"o": order_id},
        )
        assert audit == "true"


async def test_before_the_window_closes_an_order_cannot_be_approved(db_urls: DbUrls) -> None:
    from strading.auth.staff import StaffPrincipal  # noqa: PLC0415
    from strading.core.errors import AppError  # noqa: PLC0415
    from strading.payments import review  # noqa: PLC0415
    from tests.integration.db_helpers import database  # noqa: PLC0415

    async with p6_env(db_urls) as env:
        _, _, order_id, row = await _awaiting_seller(env)
        await _clock_back(env, row["id"], 20)  # late window still open
        await run_jobs(db_urls)
        with pytest.raises(AppError):
            async with database(db_urls.admin) as admin, admin.transaction() as session:
                await review.approve_payment(
                    session,
                    StaffPrincipal("ADM-SUPER0000001", frozenset({"SUPER_ADMIN"})),
                    order_public_id=order_id,
                    amount_received_paise=PRICE,
                    reason="Too early",
                )
        assert (await order_row(env, order_id))["status"] == "AWAITING_SELLER_EVIDENCE"


async def test_super_admin_can_reject_an_order_after_the_window_closed(db_urls: DbUrls) -> None:
    from strading.auth.staff import StaffPrincipal  # noqa: PLC0415
    from strading.payments import review  # noqa: PLC0415
    from tests.integration.db_helpers import database  # noqa: PLC0415

    async with p6_env(db_urls) as env:
        _, _, order_id, row = await _awaiting_seller(env)
        await _clock_back(env, row["id"], 65)
        await run_jobs(db_urls)
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            await review.reject_payment(
                session,
                StaffPrincipal("ADM-SUPER0000001", frozenset({"SUPER_ADMIN"})),
                order_public_id=order_id,
                reason="No payment proof",
            )
        assert (await order_row(env, order_id))["status"] == "REJECTED"
        assert await _cases(env, row["id"]) == [
            ("RESOLVED_REJECTED", ["SELLER_EVIDENCE_WINDOW_CLOSED"])
        ]
