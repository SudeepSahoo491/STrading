"""Payment evidence and the buyer's 29-minute window (§15–§17; D-055 item a, D-056, D-060)."""

from __future__ import annotations

import secrets

import pytest

from tests.integration.auth_helpers import Account
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import execute
from tests.integration.order_helpers import (
    RUPEE,
    UTR,
    P6Env,
    create_order,
    listing_for_sale,
    order_row,
    owner_sql,
    p6_env,
    run_jobs,
    scalar,
    simulate_media,
    submit_evidence,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

PRICE = 2129 * RUPEE


async def _order(env: P6Env) -> tuple[Account, Account, str, str]:
    seller = await env.member(f"sel{secrets.token_hex(3)}")
    buyer = await env.member(f"buy{secrets.token_hex(3)}")
    listing = await listing_for_sale(env, seller)
    order = await create_order(env, buyer, listing)
    return seller, buyer, listing, str(order["order_id"])


async def test_buyer_evidence_is_accepted_after_processing(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        _, buyer, listing, order_id = await _order(env)
        grant = await env.api.evidence_upload(buyer, order_id)
        upload_id = grant.json()["data"]["upload_id"]
        submitted = await env.api.submit(
            buyer, order_id, "BUYER", upload_id=upload_id, amount_paise=PRICE
        )
        assert submitted.status_code == 201, submitted.text
        assert (
            submitted.json()["data"]["message"]
            == "Payment evidence submitted. Verification pending."
        )
        row = await order_row(env, order_id)
        assert (row["status"], row["buyer_evidence_status"]) == (
            "AWAITING_BUYER_EVIDENCE",
            "SUBMITTED",
        )
        await run_jobs(db_urls)  # not processed yet: nothing is decided
        assert (await order_row(env, order_id))["buyer_evidence_status"] == "SUBMITTED"
        await simulate_media(db_urls, upload_id, ocr=None)
        await run_jobs(db_urls)
        row = await order_row(env, order_id)
        assert (row["status"], row["buyer_evidence_status"]) == (
            "AWAITING_SELLER_EVIDENCE",
            "ACCEPTED",
        )
        assert row["clock"] is not None  # D-056: the seller's T+0
        # The listing hold no longer lapses (D-055 item d).
        years = await scalar(
            env,
            "SELECT extract(year FROM age(hold_expires_at, now())) FROM core.listings "
            "WHERE public_id = :p",
            {"p": listing},
        )
        assert years >= 99
        typed = await execute(
            db_urls.migrator,
            "SELECT role, utr_reference, utr_normalized, amount_claimed_paise, payment_route, "
            "status "
            "FROM core.payment_evidence_submissions WHERE order_id = :o",
            {"o": row["id"]},
        )
        assert typed == [("BUYER", UTR, UTR, PRICE, "UPI", "ACCEPTED")]


async def test_seller_evidence_is_refused_before_the_buyers(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer, _, order_id = await _order(env)
        early = await env.api.evidence_upload(seller, order_id)
        assert early.status_code == 409  # D-055 item a
        grant = await env.api.evidence_upload(buyer, order_id)
        upload_id = grant.json()["data"]["upload_id"]
        await env.api.submit(buyer, order_id, "BUYER", upload_id=upload_id, amount_paise=PRICE)
        # Still refused while the buyer's evidence is only submitted, not accepted.
        assert (await env.api.evidence_upload(seller, order_id)).status_code == 409
        # The seller cannot use the buyer's endpoint or the buyer's upload.
        wrong = await env.api.submit(
            seller, order_id, "BUYER", upload_id=upload_id, amount_paise=PRICE
        )
        assert wrong.status_code == 403


async def test_malware_is_rejected_and_the_buyer_may_try_again(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        _, buyer, _, order_id = await _order(env)
        await submit_evidence(
            env, buyer, order_id, "BUYER", amount_paise=PRICE, media_status="REJECTED"
        )
        row = await order_row(env, order_id)
        assert (row["status"], row["buyer_evidence_status"]) == (
            "AWAITING_BUYER_EVIDENCE",
            "REJECTED",
        )
        reason = await scalar(
            env,
            "SELECT rejection_reason FROM core.payment_evidence_submissions WHERE order_id = :o",
            {"o": row["id"]},
        )
        assert reason == "MALWARE_DETECTED"
        await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=PRICE)
        row = await order_row(env, order_id)
        assert row["status"] == "AWAITING_SELLER_EVIDENCE"
        versions = await execute(
            db_urls.migrator,
            "SELECT version_no, status, supersedes_id IS NOT NULL FROM "
            "core.payment_evidence_submissions WHERE order_id = :o ORDER BY version_no",
            {"o": row["id"]},
        )
        assert versions == [(1, "REJECTED", False), (2, "ACCEPTED", True)]


async def test_the_29_minute_window_expires_the_order(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        _, buyer, listing, order_id = await _order(env)
        row = await order_row(env, order_id)
        await owner_sql(
            db_urls,
            "UPDATE core.orders SET locked_at = now() - interval '31 minutes', "
            "lock_expires_at = now() - interval '2 minutes' WHERE id = :o",
            {"o": row["id"]},
        )
        late = await env.api.evidence_upload(buyer, order_id)
        assert late.status_code == 409
        assert late.json()["error"]["code"] == "EVIDENCE_WINDOW_CLOSED"
        counts = await run_jobs(db_urls)
        assert counts["expired"] == 1
        row = await order_row(env, order_id)
        assert row["status"] == "EXPIRED"
        assert (
            await scalar(
                env, "SELECT status FROM core.listings WHERE public_id = :p", {"p": listing}
            )
            == "PUBLISHED"
        )
        assert (
            await scalar(
                env, "SELECT status FROM ledger.settlements WHERE order_id = :o", {"o": row["id"]}
            )
            == "REJECTED"
        )
        again = await run_jobs(db_urls)
        assert again["expired"] == 0  # idempotent


async def test_evidence_processed_after_the_window_is_not_accepted(db_urls: DbUrls) -> None:
    # D-056: the 29 minutes cover the whole buyer process, including the malware scan.
    async with p6_env(db_urls) as env:
        _, buyer, _, order_id = await _order(env)
        grant = await env.api.evidence_upload(buyer, order_id)
        upload_id = grant.json()["data"]["upload_id"]
        await env.api.submit(buyer, order_id, "BUYER", upload_id=upload_id, amount_paise=PRICE)
        row = await order_row(env, order_id)
        await owner_sql(
            db_urls,
            "UPDATE core.orders SET locked_at = now() - interval '31 minutes', "
            "lock_expires_at = now() - interval '1 minute' WHERE id = :o",
            {"o": row["id"]},
        )
        await simulate_media(db_urls, upload_id)
        await run_jobs(db_urls)
        row = await order_row(env, order_id)
        assert row["status"] == "EXPIRED"
        assert (
            await scalar(
                env,
                "SELECT status || ':' || rejection_reason FROM core.payment_evidence_submissions "
                "WHERE order_id = :o",
                {"o": row["id"]},
            )
            == "REJECTED:WINDOW_CLOSED"
        )


async def test_an_upload_is_bound_to_its_order_and_user(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        _, buyer, _, order_id = await _order(env)
        _, other_buyer, _, other_order = await _order(env)
        grant = await env.api.evidence_upload(other_buyer, other_order)
        foreign = grant.json()["data"]["upload_id"]
        response = await env.api.submit(
            buyer, order_id, "BUYER", upload_id=foreign, amount_paise=PRICE
        )
        assert response.status_code == 404
        own_grant = await env.api.evidence_upload(buyer, order_id)
        own = own_grant.json()["data"]["upload_id"]
        first = await env.api.submit(buyer, order_id, "BUYER", upload_id=own, amount_paise=PRICE)
        assert first.status_code == 201
        # An upload is claimed once.
        grant2 = await env.api.evidence_upload(buyer, order_id)
        assert grant2.status_code == 409  # still being checked


async def test_submissions_are_idempotent(db_urls: DbUrls) -> None:
    from tests.integration.auth_helpers import INTEGRITY, bearer  # noqa: PLC0415
    from tests.integration.product_helpers import idem  # noqa: PLC0415

    async with p6_env(db_urls) as env:
        _, buyer, _, order_id = await _order(env)
        grant = await env.api.evidence_upload(buyer, order_id)
        body = {
            "utr": UTR,
            "amount_paise": PRICE,
            "payment_route": "UPI",
            "upload_id": grant.json()["data"]["upload_id"],
        }
        headers = {**bearer(buyer.access_token), **INTEGRITY, **idem()}
        path = f"/v1/orders/{order_id}/buyer-payment-evidence"
        first = await env.api.client.post(path, json=body, headers=headers)
        again = await env.api.client.post(path, json=body, headers=headers)
        assert first.status_code == again.status_code == 201
        assert again.headers.get("Idempotent-Replayed") == "true"
        row = await order_row(env, order_id)
        assert (
            await scalar(
                env,
                "SELECT count(*) FROM core.payment_evidence_submissions WHERE order_id = :o",
                {"o": row["id"]},
            )
            == 1
        )


async def test_invalid_utrs_and_amounts_are_rejected(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        _, buyer, _, order_id = await _order(env)
        grant = await env.api.evidence_upload(buyer, order_id)
        upload_id = grant.json()["data"]["upload_id"]
        for utr, amount in (("12#45678", PRICE), (UTR, 0), (UTR, 2129.0)):
            response = await env.api.post(
                f"/v1/orders/{order_id}/buyer-payment-evidence",
                buyer,
                {
                    "utr": utr,
                    "amount_paise": amount,
                    "payment_route": "UPI",
                    "upload_id": upload_id,
                },
            )
            assert response.status_code == 422, (utr, amount, response.text)
