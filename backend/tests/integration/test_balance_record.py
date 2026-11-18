"""The Balance Record (owner decision D-084): Income and Expense tabs with category chips, each
selling-capacity event with its signed amount, exact time and the remaining selling capacity
after it. Method 1 (recorded adjustments) appears event by event; Method 2 (the private
override) never appears and is excluded from the remaining values.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from strading.adjustments import capacity as adjustments
from strading.adjustments import override
from strading.core.ids import new_public_id
from strading.listings import capacity
from strading.runtime_config import CAPACITY_MODEL_KEY, set_remote_config
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database
from tests.integration.listing_helpers import ADMIN_ACTOR
from tests.integration.order_helpers import RUPEE, P6Env, fund_capacity, listing_for_sale
from tests.integration.p8_helpers import SUPER, admin_session, uid_of
from tests.integration.p9_helpers import one, p9_env, purchase

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def _record(env: P6Env, account: Any, query: str) -> dict[str, Any]:
    response = await env.api.get(f"/v1/balance-record?{query}", account)
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()["data"]
    return data


def _rows(data: dict[str, Any]) -> list[tuple[str, int, int | None]]:
    return [
        (
            row["type"],
            row["amount"]["amount_paise"],
            None
            if row["remaining_selling_capacity"] is None
            else row["remaining_selling_capacity"]["amount_paise"],
        )
        for row in data["items"]
    ]


async def _adjust(db_urls: DbUrls, user: Any, amount_paise: int) -> str:
    async with admin_session(db_urls) as session:
        return await adjustments.adjust_capacity(
            session,
            SUPER,
            user_public_id=user.public_id,
            kind="DELTA",
            amount_paise=amount_paise,
            case_ref=new_public_id("TKT"),
            reason="Verified support case",
        )


async def _total(db_urls: DbUrls, user_id: uuid.UUID) -> int:
    async with database(db_urls.app) as db, db.transaction() as session:
        return await capacity.pooled_total(session, user_id)


async def _latest_remaining(env: P6Env, account: Any) -> int:
    """The newest row's remaining value across both tabs."""
    newest: list[tuple[str, int]] = []
    for side in ("INCOME", "EXPENSE"):
        items = (await _record(env, account, f"side={side}&limit=1"))["items"]
        if items:
            row = items[0]
            newest.append((row["occurred_at"], row["remaining_selling_capacity"]["amount_paise"]))
    return max(newest)[1]


async def test_method_1_adjustments_appear_one_by_one_with_the_remaining_value(
    db_urls: DbUrls,
) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("record")
        user_id = await uid_of(env, user)
        await fund_capacity(env, user, 5000 * RUPEE)
        for amount in (-299 * RUPEE, 1000 * RUPEE, -889 * RUPEE):
            await _adjust(db_urls, user, amount)
        # The owner's example: 5,000 - 299 + 1,000 - 889 = 4,812, each event kept.
        expense = await _record(env, user, "side=EXPENSE&category=SYSTEM")
        assert _rows(expense) == [
            ("CAPACITY_CORRECTION", -889 * RUPEE, 4812 * RUPEE),
            ("CAPACITY_CORRECTION", -299 * RUPEE, 4701 * RUPEE),
        ]
        assert [row["signed_amount"][0] for row in expense["items"]] == ["-", "-"]
        income = await _record(env, user, "side=INCOME")
        assert _rows(income) == [
            ("CAPACITY_CORRECTION", 1000 * RUPEE, 5701 * RUPEE),
            ("BUY", 5000 * RUPEE, 5000 * RUPEE),
        ]
        assert income["items"][0]["signed_amount"].startswith("+")
        assert income["items"][0]["category"] == "SYSTEM"
        assert income["items"][1]["description"] == "Purchased Capacity source"
        assert income["remaining_label"] == "Remaining selling capacity"
        assert income["remaining_shown"] is True
        # Owner change request #17: a neutral note, no listing-limit explanation.
        assert income["label"] == "Your recorded account activity, newest first."
        # The admin side keeps each Method 1 adjustment with its derived values (§37).
        derived = await one(
            db_urls,
            "SELECT array_agg(ARRAY[old_derived_paise, new_derived_paise] ORDER BY created_at) "
            "FROM ledger.resale_capacity_adjustments WHERE user_id = :u AND actor_type = 'ADMIN'",
            {"u": user_id},
        )
        assert derived == [[500_000, 470_100], [470_100, 570_100], [570_100, 481_200]]
        assert (
            await one(
                db_urls,
                "SELECT count(*) FROM ledger.adjustments WHERE user_id = :u "
                "AND adjustment_type = 'RESALE_CAPACITY_ADJUSTMENT'",
                {"u": user_id},
            )
            == 3
        )
        assert await _total(db_urls, user_id) == 4812 * RUPEE


async def test_private_overrides_never_appear_and_are_excluded_from_the_values(
    db_urls: DbUrls,
) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("private")
        user_id = await uid_of(env, user)
        await fund_capacity(env, user, 5000 * RUPEE)
        before = {side: await _record(env, user, f"side={side}") for side in ("INCOME", "EXPENSE")}
        async with admin_session(db_urls) as session:
            for amount in (999 * RUPEE, -777 * RUPEE):
                await override.override_capacity(
                    session,
                    SUPER,
                    user_public_id=user.public_id,
                    amount_paise=amount,
                    reason="Selected account",
                    request_key=uuid.uuid4(),
                )
        # The effective capacity includes both overrides (5,000 + 999 - 777 = 5,222) ...
        assert await _total(db_urls, user_id) == 5222 * RUPEE
        # ... but the Balance Record is exactly as before: no row, no changed value.
        for side in ("INCOME", "EXPENSE"):
            assert await _record(env, user, f"side={side}") == before[side]
        # A later recorded event's value is reconstructed from recorded events only.
        await _adjust(db_urls, user, -100 * RUPEE)
        rows = _rows(await _record(env, user, "side=EXPENSE"))
        assert rows == [("CAPACITY_CORRECTION", -100 * RUPEE, 4900 * RUPEE)]
        assert await _total(db_urls, user_id) == 5122 * RUPEE


async def test_listing_reserves_under_sell_and_a_withdrawn_listing_returns(
    db_urls: DbUrls,
) -> None:
    async with p9_env(db_urls) as env:
        seller = await env.member("lister")
        seller_id = await uid_of(env, seller)
        listing = await listing_for_sale(env, seller, price=2129 * RUPEE)
        sell = await _record(env, seller, "side=EXPENSE&category=SELL")
        assert _rows(sell) == [("LISTED", -2129 * RUPEE, 0)]
        assert sell["items"][0]["reference"] == listing
        cancelled = await env.api.call("POST", f"/v1/listings/{listing}/cancel", seller, key=True)
        assert cancelled.status_code == 200, cancelled.text
        returned = await _record(env, seller, "side=INCOME&category=SYSTEM")
        assert _rows(returned) == [("LISTING_RETURNED", 2129 * RUPEE, 2129 * RUPEE)]
        assert await _latest_remaining(env, seller) == await _total(db_urls, seller_id)


async def test_a_completed_sale_reconciles_with_the_capacity_calculation(
    db_urls: DbUrls,
) -> None:
    async with p9_env(db_urls) as env:
        seller, buyer, _order, _ = await purchase(env)
        # The buyer: the purchase value and its reward, at the same instant, value first.
        income = _rows(await _record(env, buyer, "side=INCOME"))
        assert [kind for kind, _, _ in income] == ["PURCHASE_REWARD", "BUY"]
        assert income[1][2] is not None
        assert income[0][2] == income[1][2] + income[0][1]
        assert await _latest_remaining(env, buyer) == await _total(
            db_urls, await uid_of(env, buyer)
        )
        # The seller: listed (Sell), the sale adds no second row, the 5-rupee bonus is a reward.
        reward = _rows(await _record(env, seller, "side=INCOME&category=REWARD"))
        assert reward[0][:2] == ("SALE_REWARD", 5 * RUPEE)
        sells = _rows(await _record(env, seller, "side=EXPENSE&category=SELL"))
        assert [kind for kind, _, _ in sells] == ["LISTED"]
        assert await _latest_remaining(env, seller) == await _total(
            db_urls, await uid_of(env, seller)
        )


async def test_the_remaining_value_is_hidden_while_pooled_capacity_is_off(
    db_urls: DbUrls,
) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("gated")
        await fund_capacity(env, user, 1000 * RUPEE)
        async with database(db_urls.admin) as db, db.transaction() as session:
            await set_remote_config(
                session, key=CAPACITY_MODEL_KEY, value="ITEM_BOUND", actor=ADMIN_ACTOR, reason="t"
            )
        data = await _record(env, user, "side=INCOME")
        assert data["remaining_shown"] is False
        assert _rows(data) == [("BUY", 1000 * RUPEE, None)]


async def test_tabs_chips_empty_state_paging_and_isolation(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("paged")
        other = await env.member("stranger")
        refused = await env.api.get("/v1/balance-record?side=EXPENSE&category=BUY", user)
        assert refused.status_code == 422
        # The empty state: a chip with no records returns an empty list.
        assert (await _record(env, user, "side=EXPENSE&category=SYSTEM"))["items"] == []
        await fund_capacity(env, user, 1000 * RUPEE)
        for amount in (100 * RUPEE, 200 * RUPEE):
            await _adjust(db_urls, user, amount)
        first = await _record(env, user, "side=INCOME&limit=2")
        assert _rows(first) == [
            ("CAPACITY_CORRECTION", 200 * RUPEE, 1300 * RUPEE),
            ("CAPACITY_CORRECTION", 100 * RUPEE, 1100 * RUPEE),
        ]
        assert first["next_cursor"] is not None
        second = await _record(env, user, f"side=INCOME&limit=2&cursor={first['next_cursor']}")
        assert _rows(second) == [("BUY", 1000 * RUPEE, 1000 * RUPEE)]
        assert second["next_cursor"] is None
        # Another user sees none of it.
        assert (await _record(env, other, "side=INCOME"))["items"] == []
        assert (await env.api.client.get("/v1/balance-record")).status_code == 401
