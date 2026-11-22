"""D-060 automatic matching, the problem path and the §56 finalization, on real PostgreSQL.

* All controls pass → exactly one finalization: VERIFIED then COMPLETED in the history, one
  payment, one licence, one owned item, the buyer's 6.2% + ₹5 (rounded down) and the seller's
  ₹5, the buyer's capacity lot, the settlement VERIFIED → COMPLETED with the zero fee, the
  listing SOLD.
* Any failed or uncertain control → the order is **held** in VERIFYING (owner, D-068): the
  mismatch is recorded, nothing completes, no money or capacity moves and no staff case opens.
* A party's explicit help request (or staff acting on one) opens the review case and moves the
  order to UNDER_REVIEW. Staff decide (approve → the same finalization; reject; request
  evidence); never an automatic rejection.
"""

from __future__ import annotations

import asyncio
import secrets
import uuid
from datetime import datetime
from typing import Any

import pytest
from sqlalchemy import text

from strading.auth.staff import StaffPrincipal
from strading.core.errors import AppError
from strading.payments import jobs, review
from strading.payments.verification import TransactionVerificationService
from tests.integration.auth_helpers import Account
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute, set_user_status
from tests.integration.listing_helpers import user_id
from tests.integration.order_helpers import (
    RUPEE,
    UTR,
    OcrStub,
    P6Env,
    create_order,
    listing_for_sale,
    order_row,
    p6_env,
    run_jobs,
    scalar,
    submit_evidence,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

PRICE = 2129 * RUPEE
# D-080 item 1: SUPER_ADMIN decides; ADMIN has no permission yet.
SUPER = StaffPrincipal("ADM-SUPER0000001", frozenset({"SUPER_ADMIN"}))
ADMIN = StaffPrincipal("ADM-ADMIN0000001", frozenset({"ADMIN"}))


async def _ready_order(env: P6Env, **listing: Any) -> tuple[Account, Account, str, str]:
    seller = await env.member(f"sel{secrets.token_hex(3)}")
    buyer = await env.member(f"buy{secrets.token_hex(3)}")
    listing_id = await listing_for_sale(env, seller, **listing)
    order = await create_order(env, buyer, listing_id)
    return seller, buyer, listing_id, str(order["order_id"])


async def _both_evidence(
    env: P6Env,
    seller: Account,
    buyer: Account,
    order_id: str,
    *,
    buyer_kwargs: dict[str, Any] | None = None,
    seller_kwargs: dict[str, Any] | None = None,
) -> None:
    await submit_evidence(
        env,
        buyer,
        order_id,
        "BUYER",
        **{"amount_paise": PRICE, **(buyer_kwargs or {})},
    )
    assert (await order_row(env, order_id))["status"] == "AWAITING_SELLER_EVIDENCE"
    await submit_evidence(
        env,
        seller,
        order_id,
        "SELLER",
        **{"amount_paise": PRICE, **(seller_kwargs or {})},
    )


async def _history(env: P6Env, order_uuid: uuid.UUID) -> list[tuple[str | None, str]]:
    rows = await execute(
        env.db_urls.migrator,
        "SELECT from_status, to_status FROM core.order_status_history WHERE order_id = :o "
        "ORDER BY created_at, id",
        {"o": order_uuid},
    )
    return [(row[0], row[1]) for row in rows]


async def _held_reasons(env: P6Env, order_uuid: uuid.UUID) -> list[str]:
    """The reasons recorded by the latest verification of a held order (D-068)."""
    reasons = await scalar(
        env,
        "SELECT review_reasons FROM core.transaction_verification_records WHERE order_id = :o "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        {"o": order_uuid},
    )
    return list(reasons or [])


async def _assert_held(env: P6Env, order_uuid: uuid.UUID) -> None:
    """Held: VERIFYING, no staff case, no payment, reward, owned item or capacity change."""
    row = await execute(
        env.db_urls.migrator, "SELECT status FROM core.orders WHERE id = :o", {"o": order_uuid}
    )
    assert row == [("VERIFYING",)]
    for sql in (
        "SELECT count(*) FROM core.payment_review_cases WHERE order_id = :o",
        "SELECT count(*) FROM core.payments WHERE order_id = :o",
        "SELECT count(*) FROM core.owned_items WHERE order_id = :o",
        "SELECT count(*) FROM ledger.reward_ledger WHERE source_order_id = :o",
        "SELECT count(*) FROM ledger.resale_capacity_adjustments WHERE source_ref = :o",
        "SELECT count(*) FROM ledger.resale_capacity_lots WHERE source_order_id = :o",
    ):
        assert await scalar(env, sql, {"o": order_uuid}) == 0, sql


async def _review_reasons(env: P6Env, order_uuid: uuid.UUID) -> list[str]:
    reasons = await scalar(
        env,
        "SELECT reasons FROM core.payment_review_cases WHERE order_id = :o "
        "AND status IN ('OPEN', 'AWAITING_EVIDENCE')",
        {"o": order_uuid},
    )
    return list(reasons or [])


# ---- the automatic path ---------------------------------------------------------------------
async def test_matching_evidence_completes_exactly_once(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer, listing_id, order_id = await _ready_order(env)
        await _both_evidence(env, seller, buyer, order_id)
        row = await order_row(env, order_id)
        assert row["status"] == "COMPLETED"
        order_uuid = row["id"]
        assert await _history(env, order_uuid) == [
            (None, "AWAITING_BUYER_EVIDENCE"),
            ("AWAITING_BUYER_EVIDENCE", "AWAITING_SELLER_EVIDENCE"),
            ("AWAITING_SELLER_EVIDENCE", "VERIFYING"),
            ("VERIFYING", "VERIFIED"),
            ("VERIFIED", "COMPLETED"),
        ]
        payment = await execute(
            db_urls.migrator,
            "SELECT amount_paise, amount_received_paise, utr_normalized, verified_by "
            "FROM core.payments WHERE order_id = :o",
            {"o": order_uuid},
        )
        assert payment == [(PRICE, PRICE, UTR, "SYSTEM_MATCH")]
        buyer_id = await user_id(db_urls, buyer.public_id)
        seller_id = await user_id(db_urls, seller.public_id)
        licence = await execute(
            db_urls.migrator,
            "SELECT grantor_user_id, grantee_user_id, licence_type_code, resale_allowed, status, "
            "licence_hash IS NOT NULL FROM core.licenses WHERE original_order_id = :o",
            {"o": order_uuid},
        )
        assert licence == [(seller_id, buyer_id, "PERSONAL_RESALE", True, "ACTIVE", True)]
        owned = await execute(
            db_urls.migrator,
            "SELECT user_id, access_status FROM core.owned_items WHERE order_id = :o",
            {"o": order_uuid},
        )
        assert owned == [(buyer_id, "ACTIVE")]
        rewards = await execute(
            db_urls.migrator,
            "SELECT user_id, entry_type, amount_paise, rate_bps, fixed_paise, rounding "
            "FROM ledger.reward_ledger WHERE source_order_id = :o ORDER BY entry_type",
            {"o": order_uuid},
        )
        assert rewards == [
            (buyer_id, "PURCHASE_REWARD", 13_699, 620, 500, "DOWN_PAISE"),  # ₹136.99 (D-053)
            (seller_id, "SELLER_EVIDENCE_REWARD", 500, None, 500, "DOWN_PAISE"),  # D-062 item 1
        ]
        lot = await execute(
            db_urls.migrator,
            "SELECT user_id, principal_value_paise, reward_value_paise, total_capacity_paise "
            "FROM ledger.resale_capacity_lots WHERE source_order_id = :o",
            {"o": order_uuid},
        )
        assert lot == [(buyer_id, PRICE, 13_699, PRICE + 13_699)]  # §12: ₹2,129 + ₹136.99
        settlement = await execute(
            db_urls.migrator,
            "SELECT status, gross_entitlement_paise, platform_fee_paise, "
            "system_payment_charge_paise, net_entitlement_paise FROM ledger.settlements "
            "WHERE order_id = :o",
            {"o": order_uuid},
        )
        assert settlement == [("COMPLETED", PRICE, 0, 0, PRICE)]  # D-057, D-061
        events = await execute(
            db_urls.migrator,
            "SELECT e.to_status FROM ledger.settlement_events e JOIN ledger.settlements s "
            "ON s.id = e.settlement_id WHERE s.order_id = :o ORDER BY e.created_at, e.id",
            {"o": order_uuid},
        )
        assert [e[0] for e in events] == [
            "PENDING_BUYER_EVIDENCE",
            "PENDING_SELLER_EVIDENCE",
            "VERIFYING",
            "VERIFIED",
            "COMPLETED",
        ]
        listing = await scalar(
            env,
            "SELECT status FROM core.listings WHERE public_id = :p",
            {"p": listing_id},
        )
        assert listing == "SOLD"
        # A second pass changes nothing (idempotent).
        await run_jobs(db_urls)
        assert (
            await scalar(
                env, "SELECT count(*) FROM core.payments WHERE order_id = :o", {"o": order_uuid}
            )
            == 1
        )
        # The buyer sees the completed order; never a "successful" message before COMPLETED.
        view = await env.api.get(f"/v1/orders/{order_id}", buyer)
        assert view.json()["data"]["status"] == "COMPLETED"
        assert view.json()["data"]["pending"]["licence"] is False


async def test_a_personal_no_resale_purchase_creates_no_capacity_lot(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer, _, order_id = await _ready_order(env, licence_type="PERSONAL_NO_RESALE")
        await _both_evidence(env, seller, buyer, order_id)
        row = await order_row(env, order_id)
        assert row["status"] == "COMPLETED"
        assert (
            await scalar(
                env,
                "SELECT count(*) FROM ledger.resale_capacity_lots WHERE source_order_id = :o",
                {"o": row["id"]},
            )
            == 0
        )  # §0A: buying never grants resale rights by itself


# ---- the problem path -------------------------------------------------------------------
@pytest.mark.parametrize(
    ("buyer_kwargs", "seller_kwargs", "reason"),
    [
        (
            {},
            {"utr": "499999999999", "ocr": OcrStub(utr="499999999999", amount_paise=PRICE)},
            "UTR_MATCH_FAILED",
        ),
        # D-151: one readable screenshot with the UTR is enough; the buyer's screenshot amount
        # never blocks the typed amount; the seller's own screenshot amount still protects.
        ({}, {"ocr": OcrStub(status="UNREADABLE", utr=None, amount_paise=None)}, None),
        ({"ocr": OcrStub(utr_confidence=20, amount_paise=PRICE)}, {}, None),
        (
            {"ocr": OcrStub(utr_confidence=20, amount_paise=PRICE)},
            {"ocr": OcrStub(utr_confidence=20, amount_paise=PRICE)},
            "OCR_UTR_UNREADABLE",
        ),
        ({"ocr": OcrStub(utr="412345678999", amount_paise=PRICE)}, {}, "OCR_UTR_MISMATCH"),
        ({"ocr": OcrStub(amount_paise=PRICE - 100)}, {}, None),
        ({}, {"ocr": OcrStub(amount_paise=PRICE - 100)}, "OCR_AMOUNT_MISMATCH"),
        ({"integrity": ("SUSPICIOUS", 60)}, {}, "INTEGRITY_SUSPICIOUS_BUYER"),
        ({}, {"integrity": ("INCONCLUSIVE", 20)}, "INTEGRITY_UNCERTAIN_SELLER"),
        ({"route": "BANK", "ocr": OcrStub(route="BANK", amount_paise=PRICE)}, {}, "ROUTE_MISMATCH"),
        ({}, {"sha256": "ab" * 32}, None),  # distinct files are fine
    ],
)
async def test_any_problem_goes_to_review_never_to_rejection(
    db_urls: DbUrls,
    buyer_kwargs: dict[str, Any],
    seller_kwargs: dict[str, Any],
    reason: str | None,
) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer, _, order_id = await _ready_order(env)
        await _both_evidence(
            env, seller, buyer, order_id, buyer_kwargs=buyer_kwargs, seller_kwargs=seller_kwargs
        )
        row = await order_row(env, order_id)
        if reason is None:
            assert row["status"] == "COMPLETED"
            return
        await _assert_held(env, row["id"])
        assert reason in await _held_reasons(env, row["id"])


async def test_underpayment_and_overpayment_never_complete_automatically(db_urls: DbUrls) -> None:
    """D-066: never completed, added or deducted automatically. P9 (owner D-078 item 3,
    changing D-068 for this case): with the same UTR and matching evidence, an amount that
    differs from the order amount opens staff review by itself."""
    async with p6_env(db_urls) as env:
        for amount, reason, utr in (
            (PRICE - 1000, "UNDERPAYMENT", "412345678911"),
            # A fresh UTR: reusing the first order's would fail the reuse control and hold it.
            (PRICE + 5000, "OVERPAYMENT", "412345678922"),
        ):
            seller, buyer, _, order_id = await _ready_order(env)
            await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=amount, utr=utr)
            await submit_evidence(env, seller, order_id, "SELLER", amount_paise=amount, utr=utr)
            row = await order_row(env, order_id)
            assert row["status"] == "UNDER_REVIEW"
            assert reason in await _held_reasons(env, row["id"])
            assert {reason, "AMOUNT_MISMATCH_AUTO_REVIEW"} <= set(
                await _review_reasons(env, row["id"])
            )
            for sql in (
                "SELECT count(*) FROM core.payments WHERE order_id = :o",
                "SELECT count(*) FROM core.owned_items WHERE order_id = :o",
                "SELECT count(*) FROM ledger.reward_ledger WHERE source_order_id = :o",
                "SELECT count(*) FROM ledger.resale_capacity_adjustments WHERE source_ref = :o",
                "SELECT count(*) FROM ledger.resale_capacity_lots WHERE source_order_id = :o",
            ):
                assert await scalar(env, sql, {"o": row["id"]}) == 0, sql


async def test_reused_and_identical_evidence_go_to_review(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer, _, first = await _ready_order(env)
        await _both_evidence(env, seller, buyer, first)
        assert (await order_row(env, first))["status"] == "COMPLETED"
        first_sha = await scalar(
            env,
            "SELECT f.sha256 FROM core.evidence_files f JOIN core.orders o ON o.id = f.order_id "
            "WHERE o.public_id = :p ORDER BY f.created_at LIMIT 1",
            {"p": first},
        )
        # The same screenshot again on another order, and the same UTR again.
        seller2, buyer2, _, second = await _ready_order(env)
        await _both_evidence(env, seller2, buyer2, second, buyer_kwargs={"sha256": first_sha})
        row = await order_row(env, second)
        await _assert_held(env, row["id"])
        reasons = await _held_reasons(env, row["id"])
        assert {"EVIDENCE_REUSED", "UTR_REUSED"} <= set(reasons)
        # Buyer and seller sending the identical file.
        seller3, buyer3, _, third = await _ready_order(env)
        await _both_evidence(
            env,
            seller3,
            buyer3,
            third,
            buyer_kwargs={"utr": "412345678555", "sha256": "cd" * 32, "phash": 12345},
            seller_kwargs={"utr": "412345678555", "sha256": "cd" * 32, "phash": 12345},
        )
        row = await order_row(env, third)
        assert "IDENTICAL_EVIDENCE" in await _held_reasons(env, row["id"])


async def test_a_seller_statement_of_non_receipt_blocks_completion(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer, _, order_id = await _ready_order(env)
        await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=PRICE)
        statement = await env.api.post(
            f"/v1/orders/{order_id}/payment-not-received",
            seller,
            {"note": "Nothing arrived"},
        )
        assert statement.status_code == 200, statement.text
        row = await order_row(env, order_id)
        # A signal only (D-059 e): no state change, the evidence is still required.
        assert row["status"] == "AWAITING_SELLER_EVIDENCE"
        await submit_evidence(env, seller, order_id, "SELLER", amount_paise=PRICE)
        row = await order_row(env, order_id)
        # Held (D-068). The seller's explicit statement itself opened a case (D-059 e): an
        # explicit signal, unlike a mismatch.
        assert row["status"] == "VERIFYING"
        assert "SELLER_REPORTED_NOT_RECEIVED" in await _review_reasons(env, row["id"])


async def test_related_accounts_go_to_review(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer, _, order_id = await _ready_order(env)
        buyer_id = await user_id(db_urls, buyer.public_id)
        seller_id = await user_id(db_urls, seller.public_id)
        # The buyer's device fingerprint also belongs to the seller (a §41 related-account signal).
        await execute(
            db_urls.migrator,
            "INSERT INTO core.devices (id, user_id, device_fingerprint_hash, platform, "
            "app_version) "
            "SELECT gen_random_uuid(), :seller, device_fingerprint_hash, platform, app_version "
            "FROM core.devices WHERE user_id = :buyer LIMIT 1",
            {"seller": seller_id, "buyer": buyer_id},
        )
        await _both_evidence(env, seller, buyer, order_id)
        row = await order_row(env, order_id)
        await _assert_held(env, row["id"])
        assert "SHARED_DEVICE" in await _held_reasons(env, row["id"])
        signal = await execute(
            db_urls.migrator,
            "SELECT signal_code, blocking FROM core.fraud_signals WHERE order_id = :o "
            "AND signal_code = 'SHARED_DEVICE'",
            {"o": row["id"]},
        )
        assert signal == [("SHARED_DEVICE", True)]


async def test_reciprocal_trading_is_recorded_but_completes(db_urls: DbUrls) -> None:
    """D-151 (owner, 2026-11-23): an occasional trade back between the same two accounts is not
    blocked; the signal is recorded for staff (the daily pair limit applies at Buy)."""
    async with p6_env(db_urls) as env:
        alice = await env.member("alicerec")
        bob = await env.member("bobrec")
        first_listing = await listing_for_sale(env, alice)
        first = str((await create_order(env, bob, first_listing))["order_id"])
        await _both_evidence(env, alice, bob, first)
        assert (await order_row(env, first))["status"] == "COMPLETED"
        second_listing = await listing_for_sale(env, bob)
        second = str((await create_order(env, alice, second_listing))["order_id"])
        await _both_evidence(
            env,
            bob,
            alice,
            second,
            buyer_kwargs={"utr": "598765432109"},
            seller_kwargs={"utr": "598765432109"},
        )
        row = await order_row(env, second)
        assert row["status"] == "COMPLETED", await _held_reasons(env, row["id"])
        signal = await execute(
            db_urls.migrator,
            "SELECT signal_code, blocking FROM core.fraud_signals WHERE order_id = :o "
            "AND signal_code = 'RECIPROCAL_TRADE'",
            {"o": row["id"]},
        )
        assert signal == [("RECIPROCAL_TRADE", False)]


async def test_the_same_two_accounts_place_at_most_two_orders_a_day(db_urls: DbUrls) -> None:
    """D-151: a third order between the same two accounts on one day is refused at Buy, in
    either direction; a cancelled order does not count; other members are not affected."""
    async with p6_env(db_urls) as env:
        alice = await env.member("alicepair")
        bob = await env.member("bobpair")
        carol = await env.member("carolpair")
        first = str((await create_order(env, bob, await listing_for_sale(env, alice)))["order_id"])
        cancelled = await env.api.cancel(bob, first)
        assert cancelled.status_code == 200, cancelled.text  # does not count
        await create_order(env, bob, await listing_for_sale(env, alice))
        await create_order(env, alice, await listing_for_sale(env, bob))  # the other direction
        third = await env.api.order(bob, await listing_for_sale(env, alice))
        assert third.status_code == 409, third.text
        assert third.json()["error"]["code"] == "PAIR_DAILY_LIMIT_REACHED"
        assert "2 times a day" in third.json()["error"]["message"]
        reverse = await env.api.order(alice, await listing_for_sale(env, bob))
        assert reverse.json()["error"]["code"] == "PAIR_DAILY_LIMIT_REACHED"
        # Another member still buys from alice.
        await create_order(env, carol, await listing_for_sale(env, alice))


async def test_concurrent_buys_between_one_pair_respect_the_daily_limit(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        alice = await env.member("aliceconc")
        bob = await env.member("bobconc")
        await create_order(env, bob, await listing_for_sale(env, alice))
        listings = [await listing_for_sale(env, alice) for _ in range(3)]
        responses = await asyncio.gather(*(env.api.order(bob, item) for item in listings))
        codes = sorted(r.status_code for r in responses)
        assert codes == [201, 409, 409], [r.text for r in responses]


# ---- concurrency ----------------------------------------------------------------------------
async def test_concurrent_verification_finalizes_once(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer, _, order_id = await _ready_order(env)
        await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=PRICE)
        await submit_evidence(env, seller, order_id, "SELLER", amount_paise=PRICE, accept=False)
        # Accept the seller's evidence only, then race two verifications of the same order.
        async with database(db_urls.admin, pool_size=10) as admin:
            await jobs.accept_evidence(admin)
            row = await order_row(env, order_id)
            assert row["status"] == "VERIFYING"
            service = TransactionVerificationService()

            async def verify() -> str:
                async with admin.transaction() as session:
                    now: datetime = (await session.execute(text("SELECT now()"))).scalar_one()
                    return await service.verify_order(session, row["id"], now)

            outcomes = await asyncio.gather(*(verify() for _ in range(5)))
        assert sorted(outcomes).count("COMPLETED") == 1
        assert set(outcomes) <= {"COMPLETED", "SKIPPED"}
        for table in ("core.payments", "core.licenses", "core.owned_items"):
            column = "original_order_id" if table == "core.licenses" else "order_id"
            assert (
                await scalar(
                    env, f"SELECT count(*) FROM {table} WHERE {column} = :o", {"o": row["id"]}
                )
                == 1
            )
        assert (
            await scalar(
                env,
                "SELECT count(*) FROM ledger.reward_ledger WHERE source_order_id = :o",
                {"o": row["id"]},
            )
            == 2
        )


# ---- staff decisions --------------------------------------------------------------------------
async def _under_review(env: P6Env, amount: int = PRICE) -> tuple[Account, Account, str, str]:
    seller, buyer, listing_id, order_id = await _ready_order(env)
    await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=amount)
    await submit_evidence(
        env, seller, order_id, "SELLER", amount_paise=amount, integrity=("INCONCLUSIVE", 20)
    )
    assert (await order_row(env, order_id))["status"] == "VERIFYING"  # held (D-068)
    helped = await env.api.post(f"/v1/orders/{order_id}/verification/request", buyer)
    assert helped.status_code == 200, helped.text
    await run_jobs(env.db_urls)  # the order-jobs worker opens the requested review
    assert (await order_row(env, order_id))["status"] == "UNDER_REVIEW"
    return seller, buyer, listing_id, order_id


async def test_staff_roles_and_approval(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        _, _, listing_id, order_id = await _under_review(env)
        async with database(db_urls.admin) as admin:
            for principal in (ADMIN, object()):
                with pytest.raises(AppError) as denied:
                    async with admin.transaction() as session:
                        await review.approve_payment(
                            session,
                            principal,
                            order_public_id=order_id,
                            amount_received_paise=PRICE,
                            reason="checked",
                        )
                assert denied.value.code.value == "FORBIDDEN"
            async with admin.transaction() as session:
                outcome = await review.approve_payment(
                    session,
                    SUPER,
                    order_public_id=order_id,
                    amount_received_paise=PRICE,
                    reason="Bank statement checked",
                )
            # A replayed approval changes nothing.
            with pytest.raises(AppError):
                async with admin.transaction() as session:
                    await review.approve_payment(
                        session,
                        SUPER,
                        order_public_id=order_id,
                        amount_received_paise=PRICE,
                        reason="again",
                    )
        row = await order_row(env, order_id)
        assert row["status"] == "COMPLETED"
        assert outcome.overpayment_paise == 0
        assert (
            await scalar(
                env,
                "SELECT verified_by || ':' || verified_by_staff_id FROM core.payments "
                "WHERE order_id = :o",
                {"o": row["id"]},
            )
            == "STAFF:ADM-SUPER0000001"
        )
        assert (
            await scalar(
                env, "SELECT status FROM core.listings WHERE public_id = :p", {"p": listing_id}
            )
            == "SOLD"
        )
        assert (
            await scalar(
                env,
                "SELECT status FROM core.payment_review_cases WHERE order_id = :o",
                {"o": row["id"]},
            )
            == "RESOLVED_VERIFIED"
        )


async def test_an_underpayment_is_never_approved_and_an_overpayment_is_never_deducted(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        seller, _, _, order_id = await _under_review(env, amount=PRICE + 5000)
        async with database(db_urls.admin) as admin:
            with pytest.raises(AppError) as refused:
                async with admin.transaction() as session:
                    await review.approve_payment(
                        session,
                        SUPER,
                        order_public_id=order_id,
                        amount_received_paise=PRICE - 1,
                        reason="short",
                    )
            assert refused.value.code.value == "CONFLICT_STATE"
            async with admin.transaction() as session:
                outcome = await review.approve_payment(
                    session,
                    SUPER,
                    order_public_id=order_id,
                    amount_received_paise=PRICE + 5000,
                    reason="Received ₹50 extra",
                )
        assert outcome.overpayment_paise == 5000
        row = await order_row(env, order_id)
        seller_id = await user_id(db_urls, seller.public_id)
        deduction = await execute(
            db_urls.migrator,
            "SELECT amount_paise, actor_type, source_type FROM ledger.resale_capacity_adjustments "
            "WHERE user_id = :u AND source_ref = :o ORDER BY source_type",
            {"u": seller_id, "o": row["id"]},
        )
        # D-066 (owner): an over- or underpayment never adds or deducts anything automatically;
        # the excess is only recorded. The seller's ₹5 sale reward is credited once (D-065).
        assert deduction == [(500, "SYSTEM", "SELLER_SALE_REWARD")]
        deficits = await execute(
            db_urls.migrator,
            "SELECT count(*) FROM audit.audit_logs WHERE action IN "
            "('capacity.overpayment_deducted', 'capacity.deficit_recorded')",
        )
        assert deficits == [(0,)]
        assert (
            await scalar(
                env,
                "SELECT amount_received_paise FROM core.payments WHERE order_id = :o",
                {"o": row["id"]},
            )
            == PRICE + 5000
        )


async def test_staff_rejection_releases_the_listing(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        _, _, listing_id, order_id = await _under_review(env)
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            await review.reject_payment(
                session, SUPER, order_public_id=order_id, reason="Payment not found"
            )
        row = await order_row(env, order_id)
        assert row["status"] == "REJECTED"
        assert (
            await scalar(
                env, "SELECT status FROM core.listings WHERE public_id = :p", {"p": listing_id}
            )
            == "PUBLISHED"
        )
        assert (
            await scalar(
                env, "SELECT status FROM ledger.settlements WHERE order_id = :o", {"o": row["id"]}
            )
            == "REJECTED"
        )
        for table, column in (
            ("core.licenses", "original_order_id"),
            ("core.owned_items", "order_id"),
            ("ledger.reward_ledger", "source_order_id"),
            ("ledger.resale_capacity_lots", "source_order_id"),
            ("core.payments", "order_id"),
        ):
            assert (
                await scalar(
                    env, f"SELECT count(*) FROM {table} WHERE {column} = :o", {"o": row["id"]}
                )
                == 0
            )


async def test_super_admin_requests_evidence_and_admin_is_refused(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        _, buyer, _, order_id = await _under_review(env)
        async with database(db_urls.admin) as admin:
            async with admin.transaction() as session:
                case_id = await review.request_additional_evidence(
                    session,
                    SUPER,
                    order_public_id=order_id,
                    party="BUYER",
                    note="Please send a video of the transaction history.",
                )
            with pytest.raises(AppError):
                async with admin.transaction() as session:
                    await review.reject_payment(
                        session, ADMIN, order_public_id=order_id, reason="no"
                    )
        view = await env.api.get(f"/v1/orders/{order_id}", buyer)
        assert view.json()["data"]["next_action"] == "SUBMIT_ADDITIONAL_EVIDENCE"
        assert (await order_row(env, order_id))["status"] == "UNDER_REVIEW"
        grant = await env.api.post(
            f"/v1/payment-review-cases/{case_id}/evidence-uploads",
            buyer,
            {"content_type": "image/png", "file_name": "more.png", "size_bytes": 2000},
        )
        assert grant.status_code == 201, grant.text
        sent = await env.api.post(
            f"/v1/payment-review-cases/{case_id}/additional-evidence",
            buyer,
            {"upload_ids": [grant.json()["data"]["upload_id"]], "note": "Video attached"},
        )
        assert sent.status_code == 201, sent.text
        assert (await order_row(env, order_id))["status"] == "UNDER_REVIEW"


async def test_freeze_and_unfreeze_keep_a_frozen_settlement_frozen(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        _, _, _, order_id = await _under_review(env)
        async with database(db_urls.admin) as admin:
            async with admin.transaction() as session:
                await review.freeze_order(
                    session, SUPER, order_public_id=order_id, reason="fraud check"
                )
            row = await order_row(env, order_id)
            assert (row["status"], row["frozen_from_status"]) == ("FROZEN", "UNDER_REVIEW")
            async with admin.transaction() as session:
                back = await review.unfreeze_order(
                    session, SUPER, order_public_id=order_id, reason="cleared"
                )
        assert back == "UNDER_REVIEW"
        row = await order_row(env, order_id)
        assert (
            await scalar(
                env, "SELECT status FROM ledger.settlements WHERE order_id = :o", {"o": row["id"]}
            )
            == "FROZEN"
        )  # D-061 item d: no automatic unfreeze


async def test_a_blocked_account_cannot_complete_automatically(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer, _, order_id = await _ready_order(env)
        await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=PRICE)
        await submit_evidence(env, seller, order_id, "SELLER", amount_paise=PRICE, accept=False)
        seller_id = await user_id(db_urls, seller.public_id)
        await set_user_status(db_urls.migrator, "SUSPENDED", user_id=seller_id)
        await run_jobs(db_urls)
        row = await order_row(env, order_id)
        await _assert_held(env, row["id"])
        assert "ACCOUNT_RESTRICTED" in await _held_reasons(env, row["id"])


# ---- D-068: a mismatch is held; staff review opens only on an explicit request ------------
@pytest.mark.parametrize(
    ("buyer_kwargs", "seller_kwargs", "reason"),
    [
        ({"utr": "412345678901"}, {"utr": "412345678902"}, "UTR_MATCH_FAILED"),
        ({"amount_paise": PRICE}, {"amount_paise": PRICE - 100}, "AMOUNTS_MATCH_FAILED"),
    ],
    ids=["utr-differs", "amount-differs"],
)
async def test_a_mismatch_is_held_without_staff_work_or_money_changes(
    db_urls: DbUrls, buyer_kwargs: dict[str, Any], seller_kwargs: dict[str, Any], reason: str
) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer, _, order_id = await _ready_order(env)
        await _both_evidence(
            env, seller, buyer, order_id, buyer_kwargs=buyer_kwargs, seller_kwargs=seller_kwargs
        )
        row = await order_row(env, order_id)
        await _assert_held(env, row["id"])
        held = await _held_reasons(env, row["id"])
        assert any(reason in r for r in held), held
        # Verified once: a later job pass records nothing new and still opens no case.
        await run_jobs(db_urls)
        records = await scalar(
            env,
            "SELECT count(*) FROM core.transaction_verification_records WHERE order_id = :o",
            {"o": row["id"]},
        )
        assert records == 1
        await _assert_held(env, row["id"])
        for party in (buyer, seller):
            view = (await env.api.get(f"/v1/orders/{order_id}", party)).json()["data"]
            assert view["next_action"] == "REQUEST_HELP"
            assert "did not match" in view["message"]
            assert "UTR" not in view["message"]  # no check or signal leaves the backend


async def test_an_explicit_help_request_opens_review(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer, _, order_id = await _ready_order(env)
        await _both_evidence(env, seller, buyer, order_id, seller_kwargs={"utr": "412345678909"})
        row = await order_row(env, order_id)
        await _assert_held(env, row["id"])
        stranger = await env.member("helpstranger")
        hidden = await env.api.post(f"/v1/orders/{order_id}/verification/request", stranger)
        assert hidden.status_code == 404  # IDOR: not a party
        asked = await env.api.post(f"/v1/orders/{order_id}/verification/request", seller)
        assert asked.status_code == 200, asked.text
        data = asked.json()["data"]
        assert data["status"] == "VERIFYING"  # recorded; the worker opens the review
        assert data["message"] == "Help requested. Staff will review the payment details."
        await _assert_held(env, row["id"])  # the consumer API never moves the order itself
        opened = await run_jobs(db_urls)
        assert opened["reviews_opened"] == 1
        assert (await order_row(env, order_id))["status"] == "UNDER_REVIEW"
        reasons = await _review_reasons(env, row["id"])
        assert "HELP_REQUESTED_BY_SELLER" in reasons
        assert any("UTR" in r for r in reasons)  # the recorded mismatch reaches staff
        again = await env.api.post(f"/v1/orders/{order_id}/verification/request", buyer)
        assert again.status_code == 200  # already under review: nothing more to do
        assert again.json()["data"]["status"] == "UNDER_REVIEW"
        assert (await run_jobs(db_urls))["reviews_opened"] == 0
        cases = await scalar(
            env,
            "SELECT count(*) FROM core.payment_review_cases WHERE order_id = :o",
            {"o": row["id"]},
        )
        assert cases == 1
        # Still no money or capacity movement until staff decide (D-066).
        adjustments = await scalar(
            env,
            "SELECT count(*) FROM ledger.resale_capacity_adjustments WHERE source_ref = :o",
            {"o": row["id"]},
        )
        assert adjustments == 0


async def test_help_is_only_for_held_orders(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer, _, waiting = await _ready_order(env)
        early = await env.api.post(f"/v1/orders/{waiting}/verification/request", buyer)
        assert early.status_code == 409  # evidence not submitted yet: nothing to review
        await _both_evidence(env, seller, buyer, waiting)
        assert (await order_row(env, waiting))["status"] == "COMPLETED"
        done = await env.api.post(f"/v1/orders/{waiting}/verification/request", buyer)
        assert done.status_code == 409  # an exact match completed: nothing to review


async def test_staff_open_review_on_a_customer_request(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer, _, order_id = await _ready_order(env)
        await _both_evidence(
            env, seller, buyer, order_id, seller_kwargs={"amount_paise": PRICE - 100}
        )
        await _assert_held(env, (await order_row(env, order_id))["id"])
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            case_id = await review.open_review_on_request(
                session,
                SUPER,
                order_public_id=order_id,
                reason="Buyer called customer care",
            )
        assert case_id.startswith("CASE-")
        row = await order_row(env, order_id)
        assert row["status"] == "UNDER_REVIEW"
        assert "HELP_REQUESTED_BY_STAFF" in await _review_reasons(env, row["id"])
