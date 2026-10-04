"""P9 automatic amount-mismatch review (owner decisions D-078 item 3, D-080 items 6 and 7):
the same UTR and the same amount from both parties, evidence that agrees, but a paid amount that
differs from the order amount. Nothing completes and no money, reward, licence or capacity
changes automatically; the seller-side settlement (the full order amount) is frozen at once and a
review case opens with the paid amount.

* Overpayment: SUPER_ADMIN decides the resolution.
* Underpayment: the payment fails; the buyer pays the remaining amount and sends its evidence
  through the case; only after the full amount is verified does the order complete, normally.
"""

from __future__ import annotations

import secrets
from typing import Any

import pytest

from strading.core.errors import AppError
from strading.payments import review
from tests.integration.conftest import DbUrls
from tests.integration.order_helpers import (
    create_order,
    listing_for_sale,
    order_row,
    submit_evidence,
)
from tests.integration.p8_helpers import SUPER, admin_session, uid_of
from tests.integration.p9_helpers import (
    PRICE,
    RecordingSender,
    notifications,
    one,
    p9_env,
    process_upload,
    run_notifier,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def _ledger_snapshot(
    db_urls: DbUrls, order_uuid: object, seller_uuid: object
) -> tuple[object, ...]:
    return tuple(
        await one(
            db_urls,
            "SELECT ARRAY[(SELECT count(*) FROM core.payments WHERE order_id = :o), "
            "(SELECT count(*) FROM ledger.reward_ledger WHERE source_order_id = :o), "
            "(SELECT count(*) FROM core.licenses WHERE original_order_id = :o), "
            "(SELECT count(*) FROM ledger.resale_capacity_lots WHERE source_order_id = :o), "
            "(SELECT count(*) FROM ledger.resale_capacity_adjustments WHERE user_id = :s), "
            "(SELECT count(*) FROM ledger.resale_capacity_consumptions WHERE user_id = :s)]",
            {"o": order_uuid, "s": seller_uuid},
        )
    )


async def _mismatched(env: Any, paid: int) -> dict[str, Any]:
    seller = await env.member(f"ams{secrets.token_hex(3)}")
    buyer = await env.member(f"amb{secrets.token_hex(3)}")
    listing = await listing_for_sale(env, seller)
    order_id = str((await create_order(env, buyer, listing))["order_id"])
    await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=paid)
    row = await order_row(env, order_id)
    seller_uuid = await uid_of(env, seller)
    before = await _ledger_snapshot(env.db_urls, row["id"], seller_uuid)
    await submit_evidence(env, seller, order_id, "SELLER", amount_paise=paid)
    row = await order_row(env, order_id)
    case = await one(
        env.db_urls,
        "SELECT ARRAY[public_id, status, CAST(reasons AS text), requested_party, "
        "CAST(detected_paid_amount_paise AS text), CAST(payment_shortfall_paise AS text)] "
        "FROM core.payment_review_cases WHERE order_id = :o",
        {"o": row["id"]},
    )
    settlement = await one(
        env.db_urls, "SELECT status FROM ledger.settlements WHERE order_id = :o", {"o": row["id"]}
    )
    return {
        "seller": seller,
        "buyer": buyer,
        "order_id": order_id,
        "row": row,
        "seller_uuid": seller_uuid,
        "before": before,
        "case": case,
        "settlement": settlement,
    }


@pytest.mark.parametrize("paid", [PRICE + 50_000, PRICE - 50_000])
async def test_agreed_amount_different_from_the_order_opens_review_and_freezes_the_settlement(
    db_urls: DbUrls, paid: int
) -> None:
    async with p9_env(db_urls) as env:
        found = await _mismatched(env, paid)
        assert found["row"]["status"] == "UNDER_REVIEW"  # no help request was needed
        _, status, reasons, _, detected, _ = found["case"]
        assert status in {"OPEN", "AWAITING_EVIDENCE"}
        assert "AMOUNT_MISMATCH_AUTO_REVIEW" in reasons
        assert ("OVERPAYMENT" if paid > PRICE else "UNDERPAYMENT") in reasons
        assert int(detected) == paid  # the actual paid amount is recorded
        # The full seller-side settlement is frozen at once (D-080 items 6 and 7).
        assert found["settlement"] == "FROZEN"
        # Nothing added, deducted, issued or completed automatically.
        assert (
            await _ledger_snapshot(db_urls, found["row"]["id"], found["seller_uuid"])
            == (found["before"])
        )
        audit = await one(
            db_urls,
            "SELECT count(*) FROM audit.audit_logs WHERE action = "
            "'payment.review_opened_automatically' AND resource_id = :o",
            {"o": found["order_id"]},
        )
        assert audit == 1
        # The seller's other activity stays possible: another listing still publishes.
        assert await listing_for_sale(env, found["seller"])


async def test_an_overpayment_is_resolved_by_super_admin(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        paid = PRICE + 50_000
        found = await _mismatched(env, paid)
        _, status, _, requested, _, shortfall = found["case"]
        assert (status, requested, shortfall) == ("OPEN", None, None)
        view = (await env.api.get(f"/v1/orders/{found['order_id']}", found["buyer"])).json()
        assert view["data"]["next_action"] == "WAIT_FOR_VERIFICATION"
        assert view["data"]["payment_shortfall"] is None
        async with admin_session(db_urls) as session:
            await review.approve_payment(
                session,
                SUPER,
                order_public_id=found["order_id"],
                amount_received_paise=paid,
                reason="Paid more; the excess is recorded",
            )
        row = await order_row(env, found["order_id"])
        assert row["status"] == "COMPLETED"
        received = await one(
            db_urls,
            "SELECT amount_received_paise FROM core.payments WHERE order_id = :o",
            {"o": row["id"]},
        )
        assert received == paid  # recorded, and nothing deducted automatically (D-066)
        deductions = await one(
            db_urls,
            "SELECT count(*) FROM ledger.resale_capacity_adjustments WHERE user_id = :s "
            "AND source_type = 'SELLER_OVERPAYMENT'",
            {"s": found["seller_uuid"]},
        )
        assert deductions == 0


async def test_an_underpayment_fails_until_the_remaining_amount_is_verified(
    db_urls: DbUrls,
) -> None:
    async with p9_env(db_urls) as env:
        paid = PRICE - 50_000
        found = await _mismatched(env, paid)
        buyer, seller, order_id = found["buyer"], found["seller"], found["order_id"]
        case_id, status, _, requested, _, shortfall = found["case"]
        assert (status, requested, int(shortfall)) == ("AWAITING_EVIDENCE", "BUYER", 50_000)
        # The buyer is told the payment failed and what remains; the seller only waits.
        view = (await env.api.get(f"/v1/orders/{order_id}", buyer)).json()["data"]
        assert view["next_action"] == "PAY_REMAINING_AMOUNT"
        assert view["payment_shortfall"]["amount_paise"] == 50_000
        assert view["message"].startswith("Payment failed")
        assert view["instruction"]["upi_vpa"] is not None  # the same details, to pay the rest
        seller_view = (await env.api.get(f"/v1/orders/{order_id}", seller)).json()["data"]
        assert seller_view["payment_shortfall"] is None
        assert seller_view["next_action"] == "WAIT_FOR_VERIFICATION"
        await run_notifier(db_urls, RecordingSender())
        notice = [
            r for r in await notifications(db_urls, buyer) if r["template"] == "PAYMENT_UNDERPAID"
        ]
        assert len(notice) == 1
        assert notice[0]["push"] is True  # a "payment failed" notification (§80)
        # No partial entitlement: the order cannot be approved for less than the price.
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):
                await review.approve_payment(
                    session,
                    SUPER,
                    order_public_id=order_id,
                    amount_received_paise=paid,
                    reason="partial",
                )
        # The buyer pays the remaining amount and sends its evidence through the case.
        grant = await env.api.post(
            f"/v1/payment-review-cases/{case_id}/evidence-uploads",
            buyer,
            {"content_type": "image/png", "file_name": "rest.png", "size_bytes": 1000},
        )
        assert grant.status_code == 201, grant.text
        upload = grant.json()["data"]["upload_id"]
        sent = await env.api.post(
            f"/v1/payment-review-cases/{case_id}/additional-evidence",
            buyer,
            {"upload_ids": [upload], "utr": "512345678933", "note": "Remaining ₹500 paid"},
        )
        assert sent.status_code == 201, sent.text
        await process_upload(db_urls, upload)
        assert (await order_row(env, order_id))["status"] == "UNDER_REVIEW"  # never automatic
        # After the full amount is verified, the order completes normally.
        async with admin_session(db_urls) as session:
            await review.approve_payment(
                session,
                SUPER,
                order_public_id=order_id,
                amount_received_paise=PRICE,
                reason="Original payment plus the remaining amount verified",
            )
        row = await order_row(env, order_id)
        assert row["status"] == "COMPLETED"
        state = await one(
            db_urls,
            "SELECT ARRAY[(SELECT status FROM ledger.settlements WHERE order_id = :o), "
            "(SELECT status FROM core.licenses WHERE original_order_id = :o), "
            "(SELECT CAST(count(*) AS text) FROM ledger.reward_ledger WHERE source_order_id = :o "
            "AND entry_type = 'PURCHASE_REWARD')]",
            {"o": row["id"]},
        )
        assert state == ["COMPLETED", "ACTIVE", "1"]


async def test_other_mismatches_still_wait_for_a_help_request(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        seller = await env.member("heldseller")
        buyer = await env.member("heldbuyer")
        listing = await listing_for_sale(env, seller)
        order_id = str((await create_order(env, buyer, listing))["order_id"])
        await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=PRICE + 100)
        await submit_evidence(env, seller, order_id, "SELLER", amount_paise=PRICE + 200)
        row = await order_row(env, order_id)
        assert row["status"] == "VERIFYING"  # D-068 unchanged for every other case
        cases = await one(
            db_urls,
            "SELECT count(*) FROM core.payment_review_cases WHERE order_id = :o",
            {"o": row["id"]},
        )
        assert cases == 0


async def test_an_exact_match_still_completes(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        seller = await env.member("exactseller")
        buyer = await env.member("exactbuyer")
        listing = await listing_for_sale(env, seller)
        order_id = str((await create_order(env, buyer, listing))["order_id"])
        await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=PRICE)
        await submit_evidence(env, seller, order_id, "SELLER", amount_paise=PRICE)
        assert (await order_row(env, order_id))["status"] == "COMPLETED"
