"""P9 refunds: the manual, admin-controlled flow, seller holds, refund evidence, the seller refund
obligation and per-case reversals, all performed directly by SUPER_ADMIN with no approval
threshold (PDF §37, §38, §64; owner decisions Q-014 via D-078, D-080 items 1 and 2; engineering
specifics D-079, D-081)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from strading.core.errors import AppError
from strading.refunds import staff as refunds
from strading.refunds.reversals import Reversal
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, expect_sqlstate
from tests.integration.order_helpers import P6Env
from tests.integration.p8_helpers import ADMIN, admin_session, uid_of
from tests.integration.p9_helpers import (
    PRICE,
    SUPER,
    RecordingSender,
    notifications,
    one,
    open_ticket,
    p9_env,
    process_upload,
    purchase,
    run_notifier,
    templates,
)
from tests.integration.referral_helpers import completed_purchase, referred_member

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
REWARD = 13_699  # 6.2 % of ₹2,129 + ₹5, rounded down (D-053)
MAX_PRICE = 10_000 * 100


async def _ledger_counts(db_urls: DbUrls) -> tuple[Any, ...]:
    rows = await one(
        db_urls,
        "SELECT ARRAY[(SELECT count(*) FROM ledger.reward_ledger), "
        "(SELECT count(*) FROM ledger.resale_capacity_adjustments), "
        "(SELECT count(*) FROM ledger.settlement_events), "
        "(SELECT count(*) FROM core.license_status_events), "
        "(SELECT count(*) FROM ledger.adjustments)]",
    )
    return tuple(rows)


async def _open(env: P6Env, *, price: int = PRICE, staff: object = SUPER) -> dict[str, Any]:
    seller, buyer, order_id, order_uuid = await purchase(env, price=price)
    ticket = await open_ticket(env, buyer, category="PAYMENT", related_order_id=order_id)
    async with admin_session(env.db_urls) as session:
        refund_id = await refunds.open_case(
            session,
            staff,
            ticket_public_id=ticket["ticket_id"],
            order_public_id=order_id,
            reason="Buyer charged twice, proof attached",
        )
    return {
        "seller": seller,
        "buyer": buyer,
        "order_id": order_id,
        "order_uuid": order_uuid,
        "refund_id": refund_id,
        "ticket_id": ticket["ticket_id"],
    }


async def _instruct(env: P6Env, case: dict[str, Any], amount: int) -> None:
    async with admin_session(env.db_urls) as session:
        await refunds.place_hold(
            session, SUPER, refund_public_id=case["refund_id"], amount_paise=amount, reason="Hold"
        )
        await refunds.instruct_seller(
            session,
            SUPER,
            refund_public_id=case["refund_id"],
            amount_paise=amount,
            reason="Refund the buyer",
        )


async def _seller_evidence(env: P6Env, case: dict[str, Any]) -> None:
    grant = await env.api.post(
        f"/v1/refunds/{case['refund_id']}/evidence-uploads",
        case["seller"],
        {"content_type": "image/png", "file_name": "refund.png", "size_bytes": 1000},
    )
    assert grant.status_code == 201, grant.text
    upload = grant.json()["data"]["upload_id"]
    submitted = await env.api.post(
        f"/v1/refunds/{case['refund_id']}/evidence",
        case["seller"],
        {"upload_ids": [upload], "utr": "512345678901", "note": "Refunded by UPI"},
    )
    assert submitted.status_code == 201, submitted.text
    await process_upload(env.db_urls, upload)


async def test_opening_a_case_changes_nothing_automatically(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        seller, buyer, order_id, _ = await purchase(env)
        ticket = await open_ticket(env, buyer, related_order_id=order_id)
        before = await _ledger_counts(db_urls)
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):  # ADMIN has no permission yet (D-080)
                await refunds.open_case(
                    session,
                    ADMIN,
                    ticket_public_id=ticket["ticket_id"],
                    order_public_id=order_id,
                    reason="x",
                )
        async with admin_session(db_urls) as session:
            refund_id = await refunds.open_case(
                session,
                SUPER,
                ticket_public_id=ticket["ticket_id"],
                order_public_id=order_id,
                reason="Buyer proof",
            )
        assert await _ledger_counts(db_urls) == before
        view = await env.api.get(f"/v1/refunds/{refund_id}", buyer)
        assert view.json()["data"]["status"] == "INVESTIGATING"
        assert view.json()["data"]["role"] == "BUYER"
        seller_view = await env.api.get(f"/v1/refunds/{refund_id}", seller)
        assert seller_view.json()["data"]["role"] == "SELLER"
        # One open case per order.
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):
                await refunds.open_case(
                    session,
                    SUPER,
                    ticket_public_id=ticket["ticket_id"],
                    order_public_id=order_id,
                    reason="again",
                )
        # The case starts from the buyer's own ticket, never the seller's.
        seller_ticket = await open_ticket(env, seller, related_order_id=order_id)
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):
                await refunds.open_case(
                    session,
                    SUPER,
                    ticket_public_id=seller_ticket["ticket_id"],
                    order_public_id=order_id,
                    reason="x",
                )


async def test_full_refund_with_evidence_and_chosen_reversals(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        case = await _open(env)
        refund_id = case["refund_id"]
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):  # the seller-side amount is held first
                await refunds.instruct_seller(
                    session, SUPER, refund_public_id=refund_id, amount_paise=PRICE, reason="x"
                )
        await _instruct(env, case, PRICE)
        seller_view = (await env.api.get(f"/v1/refunds/{refund_id}", case["seller"])).json()
        assert seller_view["data"]["status"] == "AWAITING_SELLER_REFUND"
        assert seller_view["data"]["amount_on_hold"]["amount_paise"] == PRICE
        buyer_view = (await env.api.get(f"/v1/refunds/{refund_id}", case["buyer"])).json()
        assert buyer_view["data"]["amount_on_hold"] is None  # the seller's hold is theirs
        await _seller_evidence(env, case)
        purchase_reward = await one(
            db_urls,
            "SELECT id FROM ledger.reward_ledger WHERE source_order_id = :o "
            "AND entry_type = 'PURCHASE_REWARD'",
            {"o": case["order_uuid"]},
        )
        async with admin_session(db_urls) as session:
            assert (
                await refunds.verify_evidence(
                    session, SUPER, refund_public_id=refund_id, accept=True, reason="Matches"
                )
                == "REFUND_VERIFIED"
            )
            outcome = await refunds.complete(
                session,
                SUPER,
                refund_public_id=refund_id,
                reversals_chosen=[
                    Reversal("LICENCE"),
                    Reversal("PURCHASE_REWARD", REWARD),
                    Reversal("SELLER_SETTLEMENT", PRICE),
                    Reversal("SELLER_SALE_REWARD"),
                    Reversal("BUYER_CAPACITY", -(PRICE + REWARD)),
                ],
                reason="Refund verified",
            )
        assert outcome.refund_status == "RESOLVED"
        assert len(outcome.adjustments) == 5
        state = await one(
            db_urls,
            "SELECT ARRAY[(SELECT status FROM core.refund_cases WHERE public_id = :r), "
            "(SELECT status FROM core.licenses WHERE original_order_id = :o), "
            "(SELECT access_status FROM core.owned_items WHERE order_id = :o), "
            "(SELECT status FROM ledger.settlements WHERE order_id = :o), "
            "(SELECT h.status FROM ledger.seller_holds h JOIN core.refund_cases c "
            " ON c.id = h.refund_case_id WHERE c.public_id = :r)]",
            {"r": refund_id, "o": case["order_uuid"]},
        )
        assert state == ["RESOLVED", "REVOKED", "REVOKED", "REVERSED", "APPLIED"]
        # History is intact: the original reward is still there, with a new reversal.
        entries = await one(
            db_urls,
            "SELECT array_agg(entry_type || ':' || amount_paise ORDER BY created_at) "
            "FROM ledger.reward_ledger WHERE source_order_id = :o AND user_id = :u",
            {"o": case["order_uuid"], "u": await uid_of(env, case["buyer"])},
        )
        assert entries == [f"PURCHASE_REWARD:{REWARD}", f"REVERSAL:-{REWARD}"]
        assert purchase_reward is not None
        summary = (await env.api.get("/v1/rewards/summary", case["buyer"])).json()["data"]
        assert summary["total"]["purchase_rewards"]["amount_paise"] == 0
        # The Owned Thing no longer opens.
        items = (await env.api.get("/v1/owned-items", case["buyer"])).json()["data"]["items"]
        assert all(item["access_status"] == "REVOKED" for item in items)
        audit = await one(
            db_urls,
            "SELECT count(*) FROM audit.audit_logs WHERE resource_id = :r "
            "AND action LIKE 'refund.%'",
            {"r": refund_id},
        )
        assert audit >= 8
        await run_notifier(db_urls, RecordingSender())
        assert "REFUND_CASE_OPENED" in templates(await notifications(db_urls, case["buyer"]))
        assert "REFUND_CASE_RESOLVED" in templates(await notifications(db_urls, case["buyer"]))
        seller_rows = await notifications(db_urls, case["seller"])
        assert "REFUND_INSTRUCTION" in templates(seller_rows)
        assert "REFUND_CASE_RESOLVED" in templates(seller_rows)
        # Reversal records are append-only.
        await expect_sqlstate(db_urls.admin, "UPDATE ledger.adjustments SET reason = 'x'", "42501")


async def test_partial_refund_and_partial_reversals(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        case = await _open(env)
        await _instruct(env, case, 50_000)
        await _seller_evidence(env, case)
        async with admin_session(db_urls) as session:
            await refunds.verify_evidence(
                session, SUPER, refund_public_id=case["refund_id"], accept=True, reason="ok"
            )
            await refunds.complete(
                session,
                SUPER,
                refund_public_id=case["refund_id"],
                reversals_chosen=[
                    Reversal("PURCHASE_REWARD", 3_000),
                    Reversal("SELLER_SETTLEMENT", 50_000),
                ],
                reason="Partial refund",
            )
        state = await one(
            db_urls,
            "SELECT ARRAY[(SELECT status FROM core.licenses WHERE original_order_id = :o), "
            "(SELECT status FROM ledger.settlements WHERE order_id = :o), "
            "(SELECT string_agg(entry_type || ':' || amount_paise, ',' ORDER BY created_at) "
            " FROM ledger.reward_ledger WHERE source_order_id = :o "
            " AND entry_type IN ('ADJUSTMENT', 'REVERSAL'))]",
            {"o": case["order_uuid"]},
        )
        assert state == ["ACTIVE", "COMPLETED", "ADJUSTMENT:-3000"]
        settlement_adjustment = await one(
            db_urls,
            "SELECT amount_paise FROM ledger.adjustments WHERE adjustment_type = "
            "'SETTLEMENT_ADJUSTMENT'",
        )
        assert settlement_adjustment == -50_000


async def test_seller_default_records_a_separate_obligation(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        case = await _open(env)
        await _instruct(env, case, PRICE)
        seller_uuid = await uid_of(env, case["seller"])
        async with admin_session(db_urls) as session:
            outcome = await refunds.record_seller_default(
                session, SUPER, refund_public_id=case["refund_id"], reason="No refund in 7 days"
            )
        assert outcome.refund_status == "SELLER_DEFAULTED"
        balance = await one(
            db_urls,
            "SELECT balance FROM ledger.refund_obligation_balances WHERE user_id = :u",
            {"u": seller_uuid},
        )
        assert balance == -PRICE  # an obligation may be negative
        # Separate from the false-UTR penalty ledger, rewards and capacity.
        penalty = await one(
            db_urls,
            "SELECT count(*) FROM ledger.account_penalty_entries WHERE user_id = :u",
            {"u": seller_uuid},
        )
        assert penalty == 0
        async with admin_session(db_urls) as session:
            await refunds.complete(
                session,
                SUPER,
                refund_public_id=case["refund_id"],
                reversals_chosen=[Reversal("LICENCE")],
                reason="Resolved with obligation",
            )
        async with admin_session(db_urls) as session:
            await refunds.settle_obligation(
                session,
                SUPER,
                user_public_id=case["seller"].public_id,
                amount_paise=100_000,
                reason="Seller paid part, confirmed manually",
            )
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):  # never beyond what is owed
                await refunds.settle_obligation(
                    session,
                    SUPER,
                    user_public_id=case["seller"].public_id,
                    amount_paise=PRICE,
                    reason="too much",
                )
        balance = await one(
            db_urls,
            "SELECT balance FROM ledger.refund_obligation_balances WHERE user_id = :u",
            {"u": seller_uuid},
        )
        assert balance == -PRICE + 100_000
        await expect_sqlstate(
            db_urls.admin, "DELETE FROM ledger.refund_obligation_entries", "42501"
        )


async def test_reject_releases_the_hold_and_changes_nothing_else(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        case = await _open(env)
        before = await _ledger_counts(db_urls)
        async with admin_session(db_urls) as session:
            await refunds.place_hold(
                session, SUPER, refund_public_id=case["refund_id"], amount_paise=PRICE, reason="h"
            )
            await refunds.reject(
                session, SUPER, refund_public_id=case["refund_id"], reason="No payment found"
            )
        assert await _ledger_counts(db_urls) == before
        hold = await one(db_urls, "SELECT status FROM ledger.seller_holds")
        assert hold == "RELEASED"
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):
                await refunds.complete(
                    session,
                    SUPER,
                    refund_public_id=case["refund_id"],
                    reversals_chosen=[],
                    reason="x",
                )


async def test_refund_views_and_evidence_are_party_only(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        case = await _open(env)
        stranger = await env.member("refundstranger")
        path = f"/v1/refunds/{case['refund_id']}"
        assert (await env.api.get(path, stranger)).status_code == 404
        assert (await env.api.get("/v1/refunds", stranger)).json()["data"]["items"] == []
        body = {"content_type": "image/png", "file_name": "r.png", "size_bytes": 10}
        # Not instructed yet: no evidence is expected, from anyone.
        assert (
            await env.api.post(f"{path}/evidence-uploads", case["seller"], body)
        ).status_code == 409
        await _instruct(env, case, PRICE)
        assert (
            await env.api.post(f"{path}/evidence-uploads", case["buyer"], body)
        ).status_code == 409
        assert (await env.api.post(f"{path}/evidence-uploads", stranger, body)).status_code == 404
        # The client can never complete or approve a refund: no such endpoint exists.
        paths = set(env.app.openapi()["paths"])
        assert not any("approve" in p or "complete" in p for p in paths if "refund" in p)


async def test_super_admin_acts_directly_at_any_amount(db_urls: DbUrls) -> None:
    """D-080 item 2: there is no second-approval threshold, at ₹10,000 or anywhere else."""
    async with p9_env(db_urls) as env:
        case = await _open(env, price=MAX_PRICE)
        await _instruct(env, case, MAX_PRICE)
        await _seller_evidence(env, case)
        async with admin_session(db_urls) as session:
            await refunds.verify_evidence(
                session, SUPER, refund_public_id=case["refund_id"], accept=True, reason="ok"
            )
            done = await refunds.complete(
                session,
                SUPER,
                refund_public_id=case["refund_id"],
                reversals_chosen=[Reversal("LICENCE"), Reversal("SELLER_SETTLEMENT", MAX_PRICE)],
                reason="Full refund",
            )
        assert done.refund_status == "RESOLVED"
        assert len(done.adjustments) == 2
        assert await one(db_urls, "SELECT to_regclass('core.approval_requests')::text") is None


async def test_admin_has_no_refund_permission_yet(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        case = await _open(env)
        refund_id = case["refund_id"]
        before = await _ledger_counts(db_urls)
        for call in (
            lambda s: refunds.place_hold(
                s, ADMIN, refund_public_id=refund_id, amount_paise=PRICE, reason="h"
            ),
            lambda s: refunds.reject(s, ADMIN, refund_public_id=refund_id, reason="x"),
            lambda s: refunds.complete(
                s, ADMIN, refund_public_id=refund_id, reversals_chosen=[], reason="x"
            ),
        ):
            async with admin_session(db_urls) as session:
                with pytest.raises(AppError) as denied:
                    await call(session)
            assert denied.value.code.value == "FORBIDDEN"
        assert await _ledger_counts(db_urls) == before


async def _defaulted(env: P6Env) -> dict[str, Any]:
    case = await _open(env, price=MAX_PRICE)
    await _instruct(env, case, MAX_PRICE)
    async with admin_session(env.db_urls) as session:
        await refunds.record_seller_default(
            session, SUPER, refund_public_id=case["refund_id"], reason="No refund"
        )
    case["seller_uuid"] = await uid_of(env, case["seller"])
    return case


async def test_super_admin_settles_and_reverses_obligations_directly(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        balance_sql = "SELECT balance FROM ledger.refund_obligation_balances WHERE user_id = :u"
        settled = await _defaulted(env)
        seller = settled["seller"].public_id
        assert await one(db_urls, balance_sql, {"u": settled["seller_uuid"]}) == -MAX_PRICE
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):  # ADMIN has no permission yet (D-080)
                await refunds.settle_obligation(
                    session, ADMIN, user_public_id=seller, amount_paise=MAX_PRICE, reason="Paid"
                )
        async with admin_session(db_urls) as session:
            await refunds.settle_obligation(
                session, SUPER, user_public_id=seller, amount_paise=MAX_PRICE, reason="Paid"
            )
        assert await one(db_urls, balance_sql, {"u": settled["seller_uuid"]}) == 0

        reversed_case = await _defaulted(env)
        entry = await one(
            db_urls,
            "SELECT public_id FROM ledger.refund_obligation_entries WHERE user_id = :u",
            {"u": reversed_case["seller_uuid"]},
        )
        async with admin_session(db_urls) as session:
            await refunds.reverse_obligation(
                session, SUPER, entry_public_id=entry, reason="Recorded in error"
            )
        assert await one(db_urls, balance_sql, {"u": reversed_case["seller_uuid"]}) == 0


async def test_concurrent_completions_apply_the_reversals_once(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        case = await _open(env)
        await _instruct(env, case, PRICE)
        await _seller_evidence(env, case)
        async with admin_session(db_urls) as session:
            await refunds.verify_evidence(
                session, SUPER, refund_public_id=case["refund_id"], accept=True, reason="ok"
            )

        async def attempt() -> str:
            async with database(db_urls.admin) as db, db.transaction() as session:
                try:
                    await refunds.complete(
                        session,
                        SUPER,
                        refund_public_id=case["refund_id"],
                        reversals_chosen=[
                            Reversal("PURCHASE_REWARD", REWARD),
                            Reversal("SELLER_SETTLEMENT", PRICE),
                        ],
                        reason="Refund",
                    )
                except AppError:
                    return "REFUSED"
                return "APPLIED"

        results = await asyncio.gather(*(attempt() for _ in range(4)))
        assert sorted(results) == ["APPLIED", "REFUSED", "REFUSED", "REFUSED"]
        reversals = await one(
            db_urls,
            "SELECT count(*) FROM ledger.reward_ledger WHERE entry_type = 'REVERSAL'",
        )
        adjustments = await one(db_urls, "SELECT count(*) FROM ledger.adjustments")
        assert (reversals, adjustments) == (1, 2)


async def test_referral_commission_reversal(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        referrer = await env.member("refrefer")
        seller = await env.member("refseller")
        buyer = await referred_member(env, referrer, "refbuyer")
        order_id, order_uuid = await completed_purchase(env, seller, buyer, price=PRICE)
        ticket = await open_ticket(env, buyer, related_order_id=order_id)
        async with admin_session(db_urls) as session:
            refund_id = await refunds.open_case(
                session,
                SUPER,
                ticket_public_id=ticket["ticket_id"],
                order_public_id=order_id,
                reason="Refund",
            )
            await refunds.place_hold(
                session, SUPER, refund_public_id=refund_id, amount_paise=PRICE, reason="h"
            )
            await refunds.instruct_seller(
                session, SUPER, refund_public_id=refund_id, amount_paise=PRICE, reason="r"
            )
            await refunds.record_seller_default(
                session, SUPER, refund_public_id=refund_id, reason="no refund"
            )
            await refunds.complete(
                session,
                SUPER,
                refund_public_id=refund_id,
                reversals_chosen=[Reversal("REFERRAL_COMMISSION")],
                reason="Refund",
            )
        status = await one(
            db_urls,
            "SELECT s.status FROM ledger.referral_commission_statuses s "
            "JOIN ledger.referral_commissions c ON c.id = s.commission_id "
            "WHERE c.source_order_id = :o",
            {"o": order_uuid},
        )
        assert status == "REVERSED"  # credited at completion (D-080 item 5), so reversed
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):  # a closed case never changes
                await refunds.reject(session, SUPER, refund_public_id=refund_id, reason="x")
