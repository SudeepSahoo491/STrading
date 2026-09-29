"""Resale capacity from every eligible credit, and never as money (owner, D-065 on Q-050;
PDF §9, §12, §20, §21, §54, §79).

Capacity = the purchase value + its purchase reward (the lot) + confirmed referral commission
+ the ₹5 successful-sale reward. It is internal listing capacity, never cash, never a payment
balance: only the Sell/listing-price screen receives the total, from the backend.
"""

from __future__ import annotations

import asyncio
import secrets
import uuid
from typing import Any

import pytest
from sqlalchemy import text

from strading.audit.writer import Actor
from strading.core.ids import new_public_id, uuid7
from strading.listings import capacity
from strading.referrals import commissions
from tests.integration.auth_helpers import Account, bearer
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import PERMISSION_DENIED, database, execute, expect_sqlstate
from tests.integration.listing_helpers import seed_product, user_id
from tests.integration.order_helpers import (
    RUPEE,
    P6Env,
    create_order,
    listing_for_sale,
    order_row,
    p6_env,
    run_jobs,
    scalar,
    submit_evidence,
)
from tests.integration.referral_helpers import seed_confirmed_commission

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CHECK_VIOLATION = "23514"
PRICE = 2000 * RUPEE  # reward = ₹124 + ₹5 = ₹129 (D-053)


async def _completed_sale(
    env: P6Env, *, price: int = PRICE, utr: str = "412345678901"
) -> tuple[Account, Account, str, uuid.UUID]:
    seller = await env.member(f"cs{secrets.token_hex(3)}")
    buyer = await env.member(f"cb{secrets.token_hex(3)}")
    listing = await listing_for_sale(env, seller, price=price)
    order_id = str((await create_order(env, buyer, listing))["order_id"])
    await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=price, utr=utr)
    row = await order_row(env, order_id)
    assert row["status"] == "AWAITING_SELLER_EVIDENCE"
    # Nothing is credited before the order is COMPLETED (§56, D-037).
    assert await _credits(env, source_ref=row["id"]) == []
    await submit_evidence(env, seller, order_id, "SELLER", amount_paise=price, utr=utr)
    row = await order_row(env, order_id)
    assert row["status"] == "COMPLETED"
    return seller, buyer, order_id, row["id"]


async def _credits(env: P6Env, *, source_ref: Any) -> list[tuple[Any, ...]]:
    return [
        tuple(r)
        for r in await execute(
            env.db_urls.migrator,
            "SELECT source_type, amount_paise, actor_type FROM ledger.resale_capacity_adjustments "
            "WHERE source_ref = :r ORDER BY created_at, id",
            {"r": source_ref},
        )
    ]


async def _total(env: P6Env, account: Account) -> int:
    uid = await user_id(env.db_urls, account.public_id)
    async with database(env.db_urls.admin) as admin, admin.transaction() as session:
        return await capacity.pooled_total(session, uid)


async def _listing_limit(env: P6Env, account: Account) -> dict[str, Any]:
    """What the Sell/listing-price screen shows: the backend's figure only (§12, §79)."""
    product = await seed_product(env.db_urls, await user_id(env.db_urls, account.public_id))
    response = await env.api.preview(
        account, {"listing_type": "ORIGINAL", "product_id": product.public_id}
    )
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()["data"]
    return data


async def _admin(env: P6Env, call: Any) -> Any:
    async with database(env.db_urls.admin) as admin, admin.transaction() as session:
        return await call(session)


async def test_the_owner_formula_purchase_reward_commission_and_sale_reward(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer, _, order_uuid = await _completed_sale(env)
        buyer_id = await user_id(db_urls, buyer.public_id)
        # The purchase: ₹2,000 + ₹129 reward, one lot.
        assert await _total(env, buyer) == 212_900
        # The seller's ₹5 successful-sale reward: a reward-ledger entry and a capacity credit.
        assert await _credits(env, source_ref=order_uuid) == [("SELLER_SALE_REWARD", 500, "SYSTEM")]
        # A confirmed ₹20 commission (P7 calls this on CONFIRMED) and the buyer's own ₹5 from a
        # later successful sale, through the same interface. The commission is a real,
        # confirmed one: a database guard refuses a credit without it (D-074).
        commission, commission_order = await seed_confirmed_commission(db_urls, buyer_id, 2_000)
        await _admin(
            env,
            lambda s: capacity.credit_capacity(
                s,
                user_id=buyer_id,
                source="REFERRAL_COMMISSION",
                source_ref=commission,
                amount_paise=2_000,
                reason="confirmed commission",
            ),
        )
        await _admin(
            env,
            lambda s: capacity.credit_capacity(
                s,
                user_id=buyer_id,
                source="SELLER_SALE_REWARD",
                source_ref=uuid7(),
                amount_paise=500,
                reason="successful sale",
            ),
        )
        # ₹2,000 + ₹129 + ₹20 + ₹5 = ₹2,154, shown only as the listing limit.
        limit = await _listing_limit(env, buyer)
        assert limit["max_allowed"] == {"amount_paise": 215_400, "display": "₹2,154"}
        # A commission reversal is a compensating entry; the original row is untouched. P7
        # reverses through the commission (a REVERSED event first, then the capacity entry).
        reversal = await _admin(
            env,
            lambda s: commissions.cancel_or_reverse_for_order(
                s, order_id=commission_order, reason="refund", actor=Actor.system("test")
            ),
        )
        assert reversal == "REVERSED"
        assert await _credits(env, source_ref=commission) == [
            ("REFERRAL_COMMISSION", 2_000, "SYSTEM"),
            ("REFERRAL_COMMISSION_REVERSAL", -2_000, "SYSTEM"),
        ]
        assert (await _listing_limit(env, buyer))["max_allowed"]["amount_paise"] == 213_400
        # Reversing twice changes nothing.
        again = await _admin(
            env,
            lambda s: capacity.reverse_capacity_credit(
                s, source="REFERRAL_COMMISSION", source_ref=commission, reason="again"
            ),
        )
        assert again is None
        assert await _total(env, seller) > 0  # the seller's ₹5 counts toward their capacity


async def test_a_cancelled_commission_never_becomes_capacity(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        member = await env.member("nocommission")
        before = await _total(env, member)
        never_confirmed = uuid7()
        reversed_ = await _admin(
            env,
            lambda s: capacity.reverse_capacity_credit(
                s, source="REFERRAL_COMMISSION", source_ref=never_confirmed, reason="cancelled"
            ),
        )
        assert reversed_ is None
        assert await _credits(env, source_ref=never_confirmed) == []
        assert await _total(env, member) == before


async def test_the_sale_reward_is_credited_once(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, _, _, order_uuid = await _completed_sale(env)
        seller_id = await user_id(db_urls, seller.public_id)
        await run_jobs(db_urls)  # a repeated verification pass finalizes nothing twice
        repeat = await _admin(
            env,
            lambda s: capacity.credit_capacity(
                s,
                user_id=seller_id,
                source="SELLER_SALE_REWARD",
                source_ref=order_uuid,
                amount_paise=500,
                reason="repeat",
            ),
        )
        assert repeat is None
        assert await _credits(env, source_ref=order_uuid) == [("SELLER_SALE_REWARD", 500, "SYSTEM")]
        rewards = await execute(
            db_urls.migrator,
            "SELECT entry_type, amount_paise FROM ledger.reward_ledger "
            "WHERE source_order_id = :o AND user_id = :u",
            {"o": order_uuid, "u": seller_id},
        )
        assert rewards == [("SELLER_EVIDENCE_REWARD", 500)]


async def test_concurrent_credits_for_one_source_record_one(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        member = await env.member("racecredit")
        member_id = await user_id(db_urls, member.public_id)
        source, _ = await seed_confirmed_commission(db_urls, member_id, 1_000)

        async def credit() -> str | None:
            result: str | None = await _admin(
                env,
                lambda s: capacity.credit_capacity(
                    s,
                    user_id=member_id,
                    source="REFERRAL_COMMISSION",
                    source_ref=source,
                    amount_paise=1_000,
                    reason="race",
                ),
            )
            return result

        results = await asyncio.gather(*(credit() for _ in range(6)))
        assert sum(r is not None for r in results) == 1
        assert await _credits(env, source_ref=source) == [("REFERRAL_COMMISSION", 1_000, "SYSTEM")]


async def test_the_database_guards_capacity_credits(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        member = await env.member("guardcredit")
        member_id = await user_id(db_urls, member.public_id)

        def insert(source: str, amount: int, ref: uuid.UUID) -> str:
            return (
                "INSERT INTO ledger.resale_capacity_adjustments (id, public_id, user_id, "
                "amount_paise, adjustment_kind, reason, actor_type, source_type, source_ref) "
                f"VALUES ('{uuid7()}', '{new_public_id('ADJ')}', '{member_id}', "
                f"{amount}, 'DELTA', 'probe', 'SYSTEM', '{source}', '{ref}')"
            )

        ref, _ = await seed_confirmed_commission(db_urls, member_id, 100)
        # A credit is positive; a reversal needs its credit and must negate it exactly.
        await expect_sqlstate(
            db_urls.admin, insert("REFERRAL_COMMISSION", -100, ref), CHECK_VIOLATION
        )
        await expect_sqlstate(
            db_urls.admin, insert("REFERRAL_COMMISSION_REVERSAL", -100, ref), CHECK_VIOLATION
        )
        await execute(db_urls.admin, insert("REFERRAL_COMMISSION", 100, ref))
        await expect_sqlstate(
            db_urls.admin, insert("REFERRAL_COMMISSION_REVERSAL", -99, ref), CHECK_VIOLATION
        )
        await expect_sqlstate(
            db_urls.admin, insert("REFERRAL_COMMISSION_REVERSAL", 100, ref), CHECK_VIOLATION
        )
        # The consumer API can never write capacity (§8: the client is untrusted).
        await expect_sqlstate(
            db_urls.app, insert("SELLER_SALE_REWARD", 500, uuid7()), PERMISSION_DENIED
        )


async def test_a_reward_override_changes_only_its_own_product(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("overrides")
        listing_a = await listing_for_sale(env, seller, price=PRICE)
        listing_b = await listing_for_sale(env, seller, price=PRICE)
        product_a = await scalar(
            env, "SELECT product_id FROM core.listings WHERE public_id = :l", {"l": listing_a}
        )
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            await session.execute(
                text(
                    "INSERT INTO core.reward_overrides (id, default_rate_bps, override_rate_bps, "
                    "fixed_component_paise, reason, admin_id, starts_at, target_product_id) "
                    "VALUES (:id, 620, 320, 500, 'Reported as unusually high', 'ADM-SUPER', "
                    "now() - interval '1 minute', :p)"
                ),
                {"id": uuid7(), "p": product_a},
            )
        order_a = await create_order(env, await env.member("buyera"), listing_a)
        order_b = await create_order(env, await env.member("buyerb"), listing_b)
        rewards = {
            listing: await scalar(
                env,
                "SELECT purchase_reward_paise FROM core.orders WHERE public_id = :o",
                {"o": order["order_id"]},
            )
            for listing, order in ((listing_a, order_a), (listing_b, order_b))
        }
        # Product A: 3.2% of ₹2,000 + ₹5 = ₹69; product B of the same seller keeps 6.2% (₹129).
        assert rewards == {listing_a: 6_900, listing_b: 12_900}
        # The table has no user, seller or global target: one product or one listing only.
        columns = {
            r[0]
            for r in await execute(
                db_urls.migrator,
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'core' AND table_name = 'reward_overrides'",
            )
        }
        assert {c for c in columns if c.startswith("target_")} == {
            "target_product_id",
            "target_listing_id",
        }
        await expect_sqlstate(
            db_urls.admin,
            "INSERT INTO core.reward_overrides (id, default_rate_bps, override_rate_bps, "
            f"fixed_component_paise, reason, admin_id, starts_at) VALUES ('{uuid7()}', 620, 320, "
            "500, 'no target', 'ADM-SUPER', now())",
            CHECK_VIOLATION,
        )


_VALUE_WORDS = ("capacity", "balance", "wallet")


def _value_fields(value: Any) -> set[str]:
    """Fields named like a capacity, balance or wallet that carry a value. A boolean status
    flag (``pending.resale_capacity``: "a capacity lot is still pending") is not a total."""
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            named = any(word in str(key).lower() for word in _VALUE_WORDS)
            if named and not isinstance(item, bool):
                found.add(str(key))
            found |= _value_fields(item)
    elif isinstance(value, list):
        for item in value:
            found |= _value_fields(item)
    return found


async def test_home_never_shows_capacity_and_checkout_never_uses_it(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer, order_id, _ = await _completed_sale(env)
        # Home/account data and order views carry rewards, never the capacity total (§79).
        me = await env.api.client.get("/v1/me", headers=bearer(buyer.access_token))
        order_view = await env.api.get(f"/v1/orders/{order_id}", buyer)
        for response in (me, order_view):
            assert response.status_code == 200
            assert _value_fields(response.json()["data"]) == set()
        # Checkout: a buyer holding capacity still pays the full listing price externally, and
        # creating the order leaves their capacity untouched.
        listing = await listing_for_sale(env, seller, price=PRICE)
        before = await _total(env, buyer)
        refused = await env.api.post(
            "/v1/orders",
            buyer,
            {"listing_id": listing, "payment_route": "UPI", "use_capacity": True},
        )
        assert refused.status_code == 422  # no capacity (or any client amount) at checkout
        order = await create_order(env, buyer, listing)
        assert order["amount"]["amount_paise"] == PRICE
        assert order["instruction"]["amount"]["amount_paise"] == PRICE
        assert await _total(env, buyer) == before
        # The client cannot submit its own limit to the Sell screen either.
        product = await seed_product(db_urls, await user_id(db_urls, buyer.public_id))
        forged = await env.api.preview(
            buyer,
            {"listing_type": "ORIGINAL", "product_id": product.public_id, "max_allowed": 9_999_999},
        )
        assert forged.status_code == 422
