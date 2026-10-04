"""P9 product reviews: eligibility, self-review, duplicates, moderation and farming signals
(PDF §74; owner decisions D-078; engineering specifics D-079)."""

from __future__ import annotations

import pytest

from strading.core.errors import AppError
from strading.refunds import staff as refunds
from strading.reviews import staff as review_staff
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import expect_sqlstate
from tests.integration.listing_helpers import seed_product, stub_order
from tests.integration.order_helpers import create_order, listing_for_sale
from tests.integration.p8_helpers import ADMIN, admin_session, uid_of
from tests.integration.p9_helpers import PRICE, SUPER, one, open_ticket, p9_env, purchase

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def _product_of(db_urls: DbUrls, order_uuid: object) -> str:
    value = await one(
        db_urls,
        "SELECT p.public_id FROM core.orders o JOIN core.products p ON p.id = o.product_id "
        "WHERE o.id = :o",
        {"o": order_uuid},
    )
    return str(value)


async def test_the_buyer_of_a_completed_purchase_reviews_once(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        seller, buyer, order_id, order_uuid = await purchase(env)
        product = await _product_of(db_urls, order_uuid)
        path = f"/v1/products/{product}/reviews"
        body = {"order_id": order_id, "rating": 2, "text": "Blurry and overpriced."}
        posted = await env.api.post(path, buyer, body)
        assert posted.status_code == 201, posted.text
        again = await env.api.post(path, buyer, {**body, "rating": 5})
        assert again.status_code == 409  # no repeated reviews
        # The seller (here also the creator) cannot review their own product.
        own = await env.api.post(path, seller, {"order_id": order_id, "rating": 5})
        assert own.status_code == 404  # not their purchase
        listed = (await env.api.get(path, seller)).json()["data"]
        assert listed["summary"] == {"count": 1, "average_rating": "2.0"}
        item = listed["items"][0]
        assert item["text"] == "Blurry and overpriced."
        assert buyer.username not in str(listed)  # masked
        # A posted review is final: its content never changes.
        await expect_sqlstate(db_urls.admin, "UPDATE core.product_reviews SET rating = 5", "42501")
        await expect_sqlstate(db_urls.app, "UPDATE core.product_reviews SET body = 'x'", "42501")


async def test_no_review_without_a_completed_purchase(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        seller = await env.member("pendseller")
        buyer = await env.member("pendbuyer")
        stranger = await env.member("pendstranger")
        listing = await listing_for_sale(env, seller)
        order = await create_order(env, buyer, listing)
        product = await one(
            db_urls,
            "SELECT p.public_id FROM core.orders o JOIN core.products p ON p.id = o.product_id "
            "WHERE o.public_id = :o",
            {"o": order["order_id"]},
        )
        path = f"/v1/products/{product}/reviews"
        pending = await env.api.post(path, buyer, {"order_id": order["order_id"], "rating": 4})
        assert pending.status_code == 409
        foreign = await env.api.post(path, stranger, {"order_id": order["order_id"], "rating": 4})
        assert foreign.status_code == 404
        await expect_sqlstate(
            db_urls.app,
            "INSERT INTO core.product_reviews (id, public_id, product_id, order_id, listing_id, "
            "reviewer_user_id, seller_user_id, rating) SELECT gen_random_uuid(), "
            "'REV-000000000001', product_id, id, listing_id, buyer_user_id, seller_user_id, 5 "
            f"FROM core.orders WHERE public_id = '{order['order_id']}'",
            "23514",
        )


async def test_the_creator_and_seller_cannot_review_their_own_product(db_urls: DbUrls) -> None:
    """Even writing directly as the consumer role, the product's creator (here also the order's
    seller) cannot review it: the database refuses."""
    async with p9_env(db_urls) as env:
        _, _, _, order_uuid = await purchase(env)
        await expect_sqlstate(
            db_urls.app,
            "INSERT INTO core.product_reviews (id, public_id, product_id, order_id, listing_id, "
            "reviewer_user_id, seller_user_id, rating) SELECT gen_random_uuid(), "
            "'REV-000000000002', o.product_id, o.id, o.listing_id, p.creator_user_id, "
            "o.seller_user_id, 5 FROM core.orders o JOIN core.products p ON p.id = o.product_id "
            f"WHERE o.id = '{order_uuid}'",
            "23514",
        )


async def test_moderation_hides_without_deleting_and_never_for_negativity(
    db_urls: DbUrls,
) -> None:
    async with p9_env(db_urls) as env:
        _, buyer, order_id, order_uuid = await purchase(env)
        product = await _product_of(db_urls, order_uuid)
        path = f"/v1/products/{product}/reviews"
        posted = await env.api.post(path, buyer, {"order_id": order_id, "rating": 1, "text": "Bad"})
        review_id = posted.json()["data"]["review_id"]
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):  # support agents do not moderate
                await review_staff.hide_review(
                    session, ADMIN, review_public_id=review_id, reason_code="SPAM", reason="x"
                )
            with pytest.raises(AppError):  # "negative" is not a reason
                await review_staff.hide_review(
                    session,
                    SUPER,
                    review_public_id=review_id,
                    reason_code="NEGATIVE",  # type: ignore[arg-type]
                    reason="Criticizes the product",
                )
        async with admin_session(db_urls) as session:
            await review_staff.hide_review(
                session,
                SUPER,
                review_public_id=review_id,
                reason_code="PERSONAL_DATA",
                reason="Contains a phone number",
            )
        listed = (await env.api.get(path, buyer)).json()["data"]
        assert listed["items"] == []
        assert listed["summary"]["count"] == 0
        stored = await one(
            db_urls,
            "SELECT ARRAY[status, body] FROM core.product_reviews WHERE public_id = :r",
            {"r": review_id},
        )
        assert stored == ["HIDDEN", "Bad"]  # kept, never deleted
        async with admin_session(db_urls) as session:
            await review_staff.unhide_review(
                session, SUPER, review_public_id=review_id, reason="Reviewed again"
            )
        assert (await env.api.get(path, buyer)).json()["data"]["summary"]["count"] == 1
        events = await one(
            db_urls,
            "SELECT string_agg(action, ',' ORDER BY created_at) FROM core.review_moderation_events",
        )
        assert events == "HIDE,UNHIDE"
        await expect_sqlstate(db_urls.admin, "DELETE FROM core.product_reviews", "42501")


async def test_a_refunded_purchase_cannot_be_reviewed(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        _, buyer, order_id, order_uuid = await purchase(env)
        ticket = await open_ticket(env, buyer, related_order_id=order_id)
        async with admin_session(db_urls) as session:
            refund_id = await refunds.open_case(
                session,
                SUPER,
                ticket_public_id=ticket["ticket_id"],
                order_public_id=order_id,
                reason="r",
            )
            await refunds.place_hold(
                session, SUPER, refund_public_id=refund_id, amount_paise=PRICE, reason="h"
            )
            await refunds.instruct_seller(
                session, SUPER, refund_public_id=refund_id, amount_paise=PRICE, reason="i"
            )
            await refunds.record_seller_default(
                session, SUPER, refund_public_id=refund_id, reason="d"
            )
            await refunds.complete(
                session, SUPER, refund_public_id=refund_id, reversals_chosen=[], reason="done"
            )
        product = await _product_of(db_urls, order_uuid)
        refused = await env.api.post(
            f"/v1/products/{product}/reviews", buyer, {"order_id": order_id, "rating": 5}
        )
        assert refused.status_code == 409


async def test_reciprocal_trading_partners_raise_a_farming_signal(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        seller, buyer, order_id, order_uuid = await purchase(env)
        # An earlier completed sale in the other direction (the buyer sold to this seller).
        # P6 itself refuses to auto-complete a reciprocal trade, so it is seeded directly.
        product = await seed_product(db_urls, await uid_of(env, buyer))
        await stub_order(
            db_urls,
            buyer=await uid_of(env, seller),
            seller=await uid_of(env, buyer),
            product=product,
        )
        reviewed = await _product_of(db_urls, order_uuid)
        posted = await env.api.post(
            f"/v1/products/{reviewed}/reviews", buyer, {"order_id": order_id, "rating": 5}
        )
        assert posted.status_code == 201, posted.text
        signal = await one(
            db_urls,
            "SELECT severity FROM core.fraud_signals WHERE signal_code = 'REVIEW_RECIPROCAL_TRADE'",
        )
        assert signal == "LOW"  # a signal for staff; the review stays visible
        listed = await env.api.get(f"/v1/products/{reviewed}/reviews", buyer)
        assert listed.json()["data"]["summary"]["count"] == 1
