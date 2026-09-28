"""Large-value listing step-up (PDF §48 "Large-value listing … require step-up authentication";
the ₹5,000 threshold is the owner's value, D-064 item 6, from the versioned ``listing.step_up``
policy). General tests raise the threshold above the price ceiling; these restore the seeded
value and check the boundary and the adjacent prices at create, at a price change and at publish.
"""

from __future__ import annotations

import pytest

from strading.listings.policies import STEP_UP_KEY
from tests.integration.auth_helpers import Account
from tests.integration.conftest import DbUrls
from tests.integration.listing_helpers import seed_product, user_id
from tests.integration.order_helpers import P6Env, fund_capacity, owner_sql, p6_env
from tests.integration.product_helpers import publish

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

THRESHOLD = 500_000  # ₹5,000, the seeded owner value


async def _seller(env: P6Env, name: str) -> Account:
    await publish(env.db_urls, STEP_UP_KEY, {"threshold_paise": THRESHOLD})
    seller = await env.member(name)
    await fund_capacity(env, seller, 1_000_000)
    return seller


async def _create(env: P6Env, seller: Account, price: int) -> tuple[int, dict[str, object]]:
    product = await seed_product(env.db_urls, await user_id(env.db_urls, seller.public_id))
    response = await env.api.original(seller, product, price)
    return response.status_code, response.json()


async def _expire_step_up(env: P6Env, seller: Account) -> None:
    await owner_sql(
        env.db_urls,
        "UPDATE core.user_sessions SET step_up_at = now() - interval '1 day' "
        "WHERE user_id = (SELECT id FROM core.users WHERE public_id = :p)",
        {"p": seller.public_id},
    )


async def test_the_threshold_and_its_neighbours_at_create(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await _seller(env, "stepcreate")
        below, _ = await _create(env, seller, THRESHOLD - 1)
        assert below == 201  # ₹4,999.99 needs no step-up
        for price in (THRESHOLD, THRESHOLD + 1):
            status, body = await _create(env, seller, price)
            assert status == 403, (price, body)
            assert body["error"]["code"] == "STEP_UP_REQUIRED"  # type: ignore[index]
        await env.api.step_up(seller)
        for price in (THRESHOLD, THRESHOLD + 1):
            status, body = await _create(env, seller, price)
            assert status == 201, (price, body)


async def test_a_price_change_and_publication_check_again(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await _seller(env, "stepedit")
        status, body = await _create(env, seller, THRESHOLD - 1)
        assert status == 201
        listing = str(body["data"]["listing_id"])  # type: ignore[index]
        raised = await env.api.call(
            "PATCH", f"/v1/listings/{listing}", seller, json={"price_paise": THRESHOLD}, key=True
        )
        assert raised.status_code == 403
        assert raised.json()["error"]["code"] == "STEP_UP_REQUIRED"
        assert (await env.api.publish(seller, listing)).status_code == 200  # still ₹4,999.99

        # A large listing created under a fresh step-up still needs one when it goes live.
        await env.api.step_up(seller)
        status, body = await _create(env, seller, THRESHOLD)
        assert status == 201
        large = str(body["data"]["listing_id"])  # type: ignore[index]
        await _expire_step_up(env, seller)
        stale = await env.api.publish(seller, large)
        assert stale.status_code == 403
        assert stale.json()["error"]["code"] == "STEP_UP_REQUIRED"
        await env.api.step_up(seller)
        assert (await env.api.publish(seller, large)).status_code == 200


async def test_a_missing_step_up_policy_fails_closed(db_urls: DbUrls) -> None:
    from tests.integration.product_helpers import withdraw_policy  # noqa: PLC0415

    async with p6_env(db_urls) as env:
        seller = await env.member("stepnopolicy")
        await fund_capacity(env, seller, 1_000_000)
        await withdraw_policy(db_urls, STEP_UP_KEY)
        status, _ = await _create(env, seller, 10_100)
        assert status == 503  # never falls back to a value held in code
