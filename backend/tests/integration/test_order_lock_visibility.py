"""What other customers see while an order holds a listing (owner, D-109), and the order fields
the app reads (D-3, D-4)."""

from __future__ import annotations

from typing import Any

import pytest

from tests.integration.conftest import DbUrls
from tests.integration.order_helpers import (
    OcrStub,
    create_order,
    listing_for_sale,
    p6_env,
    run_jobs,
    submit_evidence,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def _ids(response: object) -> list[str]:
    return [item["listing_id"] for item in response.json()["data"]["items"]]  # type: ignore[attr-defined]


async def test_a_locked_listing_leaves_buy_and_answers_order_already_locked(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("locksel")
        buyer = await env.member("lockbuy")
        other = await env.member("lockother")
        listing = await listing_for_sale(env, seller)
        assert listing in await _ids(await env.api.discover(other))

        order = await create_order(env, buyer, listing)

        assert listing not in await _ids(await env.api.discover(other))
        stale = await env.api.get(f"/v1/listings/{listing}", other)
        assert stale.status_code == 409
        assert stale.json()["error"]["code"] == "ORDER_ALREADY_LOCKED"
        assert stale.json()["error"]["message"] == "Order already locked."
        lost = await env.api.order(other, listing)
        assert lost.status_code == 409
        assert lost.json()["error"]["code"] == "ORDER_ALREADY_LOCKED"

        cancelled = await env.api.cancel(buyer, order["order_id"])
        assert cancelled.status_code == 200, cancelled.text
        assert listing in await _ids(await env.api.discover(other))
        assert (await env.api.get(f"/v1/listings/{listing}", other)).status_code == 200


async def test_order_rows_carry_what_the_app_needs(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("rowsel")
        buyer = await env.member("rowbuy")
        listing = await listing_for_sale(env, seller)
        order = await create_order(env, buyer, listing)
        order_id = order["order_id"]

        row = (await env.api.get("/v1/orders?role=BUYER", buyer)).json()["data"]["items"][0]
        assert row["next_action"] == "PAY_AND_SUBMIT_EVIDENCE"
        assert row["lock_expires_at"] == order["lock_expires_at"]
        assert row["settlement_status"] is None, "a buyer never sees the seller's settlement"
        assert row["seller_evidence_deadline"] is None

        sold = (await env.api.get("/v1/orders?role=SELLER", seller)).json()["data"]["items"][0]
        assert sold["next_action"] == "WAIT_FOR_BUYER"
        assert sold["settlement_status"] is not None

        await submit_evidence(
            env, buyer, order_id, "BUYER", amount_paise=order["amount"]["amount_paise"]
        )
        waiting = (await env.api.get(f"/v1/orders/{order_id}", seller)).json()["data"]
        assert waiting["next_action"] == "SUBMIT_EVIDENCE"
        assert waiting["seller_evidence_deadline"] is not None
        assert (await env.api.get(f"/v1/orders/{order_id}", buyer)).json()["data"][
            "seller_evidence_deadline"
        ] is None


async def test_the_legal_texts_reach_the_app_word_for_word(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        member = await env.member("legalreader")
        for kind, title in (("TERMS", "Terms & Conditions"), ("PRIVACY", "Privacy Policy")):
            response = await env.api.get(f"/v1/legal-documents/{kind}", member)
            assert response.status_code == 200, response.text
            data = response.json()["data"]
            assert data["title"] == title
            assert data["version"] == "2026-11-01"
            assert data["body"].startswith("**Last updated: 1 November 2026**")
            assert "[Name and Contact Details]" in data["body"]
        assert (await env.api.get("/v1/legal-documents/SELLER_TERMS", member)).status_code == 404
        anonymous = await env.api.client.get("/v1/legal-documents/TERMS")
        assert anonymous.status_code == 401


async def test_a_seller_types_no_amount_and_ocr_supplies_it(db_urls: DbUrls) -> None:
    """D-111: a confident reading completes; the buyer's typed amount is still required."""
    async with p6_env(db_urls) as env:
        seller = await env.member("ocrsel")
        buyer = await env.member("ocrbuy")
        listing = await listing_for_sale(env, seller)
        order = await create_order(env, buyer, listing)
        order_id = order["order_id"]
        amount = order["amount"]["amount_paise"]
        refused = await env.api.post(
            f"/v1/orders/{order_id}/buyer-payment-evidence",
            buyer,
            {"utr": "123456789012", "payment_route": "UPI", "upload_id": "UPL-0000000000AA"},
        )
        assert refused.status_code == 422
        await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=amount)
        await submit_evidence(
            env,
            seller,
            order_id,
            "SELLER",
            amount_paise=None,
            ocr=OcrStub(amount_paise=amount),
            sha256="a" * 64,
        )
        await run_jobs(env.db_urls)
        done = (await env.api.get(f"/v1/orders/{order_id}", buyer)).json()["data"]
        assert done["status"] == "COMPLETED", done
        assert "Owned Things" in done["message"]
        sale = (await env.api.get(f"/v1/orders/{order_id}", seller)).json()["data"]
        assert sale["message"] == "Payment verified. Your sale is complete."


async def test_an_unreadable_seller_amount_does_not_block_the_utr(db_urls: DbUrls) -> None:
    """D-151 (owner, superseding D-111's hold): the UTR both parties typed and the screenshots
    show, the buyer's typed amount and the date decide; an unreadable seller amount is only a
    note, so the order completes."""
    async with p6_env(db_urls) as env:
        seller = await env.member("blursel")
        buyer = await env.member("blurbuy")
        listing = await listing_for_sale(env, seller)
        order = await create_order(env, buyer, listing)
        order_id = order["order_id"]
        amount = order["amount"]["amount_paise"]
        await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=amount)
        await submit_evidence(
            env,
            seller,
            order_id,
            "SELLER",
            amount_paise=None,
            ocr=OcrStub(amount_paise=amount, amount_confidence=10),
            sha256="b" * 64,
        )
        await run_jobs(env.db_urls)
        done = (await env.api.get(f"/v1/orders/{order_id}", buyer)).json()["data"]
        assert done["status"] == "COMPLETED"
        owned = await env.api.get("/v1/owned-items", buyer)
        assert len(owned.json()["data"]["items"]) == 1


async def _match_with_screenshot_amount(
    db_urls: DbUrls, tag: str, shortfall: int
) -> dict[str, Any]:
    async with p6_env(db_urls) as env:
        seller = await env.member(f"{tag}sel")
        buyer = await env.member(f"{tag}buy")
        listing = await listing_for_sale(env, seller)
        order = await create_order(env, buyer, listing)
        order_id = order["order_id"]
        amount = order["amount"]["amount_paise"]
        await submit_evidence(
            env,
            buyer,
            order_id,
            "BUYER",
            amount_paise=amount,
            ocr=OcrStub(amount_paise=amount - shortfall),
        )
        await submit_evidence(
            env,
            seller,
            order_id,
            "SELLER",
            amount_paise=None,
            ocr=OcrStub(amount_paise=amount - shortfall),
            sha256="c" * 64,
        )
        await run_jobs(env.db_urls)
        data: dict[str, Any] = (await env.api.get(f"/v1/orders/{order_id}", buyer)).json()["data"]
        return data


async def test_a_payment_app_charge_under_one_rupee_still_matches(db_urls: DbUrls) -> None:
    """D-112: ₹499.34 on a ₹500 order passes; every other control still applies."""
    assert (await _match_with_screenshot_amount(db_urls, "cut", 66))["status"] == "COMPLETED"


async def test_one_full_rupee_short_does_not_match(db_urls: DbUrls) -> None:
    """D-112: the allowance ends below one rupee."""
    held = await _match_with_screenshot_amount(db_urls, "rup", 100)
    assert held["status"] != "COMPLETED"
