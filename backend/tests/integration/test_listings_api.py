"""P5 listings API against real PostgreSQL (PDF §6–§8, §12, §13, §25–§28, §76–§79; D-049,
D-051, D-052): the rights gate, server-side price limits, the PENDING_CONTROL rule and
discovery."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from strading.domain.money import purchase_reward_paise
from strading.listings import lifecycle
from strading.listings.staff import freeze_listing
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute, set_user_status
from tests.integration.listing_helpers import (
    ADMIN_ACTOR,
    RUPEE,
    SUPER,
    P5Env,
    SeededLicence,
    enable_pooled,
    issue_lot,
    later,
    listing_uuid,
    p5_env,
    pass_p8_controls,
    seed_licence,
    seed_product,
    user_id,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

PHONES = [f"+9198765432{n:02d}" for n in range(10, 40)]


async def capacity_for(
    env: P5Env, owner_public_id: str, creator_public_id: str, *, principal: int, reward: int
) -> SeededLicence:
    """Give ``owner`` capacity as an eligible completed purchase would (P6 interface)."""
    owner = await user_id(env.db_urls, owner_public_id)
    creator = await user_id(env.db_urls, creator_public_id)
    bought = await seed_product(env.db_urls, creator, title="Bought item")
    licence = await seed_licence(env.db_urls, owner, bought, grantor=creator)
    assert await issue_lot(
        env.db_urls, owner, licence, principal_paise=principal, reward_paise=reward
    )
    return licence


def code(response: object) -> str:
    return str(response.json()["error"]["code"])  # type: ignore[attr-defined]


# ---- the ORIGINAL lifecycle and PENDING_CONTROL -------------------------------------------
async def test_original_listing_waits_for_p8_controls_then_is_published(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[0], "alice")
        bob = await env.api.member(PHONES[1], "bob")
        # §78: a ₹2,000 purchase with the approved formula (D-040) gives ₹2,129 of capacity.
        reward = purchase_reward_paise(2_000 * RUPEE)
        assert reward == 12_900
        await capacity_for(env, alice.public_id, bob.public_id, principal=200_000, reward=reward)
        product = await seed_product(db_urls, await user_id(db_urls, alice.public_id))

        preview = await env.api.preview(
            alice,
            {"listing_type": "ORIGINAL", "product_id": product.public_id, "price_paise": 212_900},
        )
        assert preview.status_code == 200, preview.text
        limit = preview.json()["data"]
        assert limit["max_allowed"] == {"amount_paise": 212_900, "display": "₹2,129"}
        assert limit["min_allowed"]["amount_paise"] == 10_100
        assert limit["within_limit"] is True
        assert "balance" not in limit["explanation"].replace("not a balance", "")

        created = await env.api.original(alice, product, 212_900)
        assert created.status_code == 201, created.text
        listing = created.json()["data"]
        assert listing["status"] == "DRAFT"
        listing_id = listing["listing_id"]

        published = await env.api.publish(alice, listing_id)
        assert published.status_code == 200, published.text
        data = published.json()["data"]
        # Q-046: P8 controls are pending, never passed, so the listing is not published.
        assert data["status"] == "PENDING_CONTROLS"
        assert data["available_to_buyers"] is False
        pending = {c["control_code"] for c in data["controls"] if c["result"] == "PENDING_CONTROL"}
        assert pending == {"BEHAVIOUR_RESTRICTIONS", "FRAUD_RISK", "BLOCKING_CASES"}
        assert data["max_allowed_at_publish"]["amount_paise"] == 212_900
        assert (await env.api.discover(bob)).json()["data"]["items"] == []
        assert (await env.api.call("GET", f"/v1/listings/{listing_id}", bob)).status_code == 404

        # Only an authoritative P8 result (through the P8 interface) publishes it.
        assert await pass_p8_controls(db_urls, listing_id) == "PUBLISHED"
        cards = (await env.api.discover(bob)).json()["data"]["items"]
        assert [c["listing_id"] for c in cards] == [listing_id]
        card = cards[0]
        assert card["purchase_reward"] == {
            "amount_paise": 13_699,  # D-053: ₹136.998 rounds down to ₹136.99
            "display": "₹136.99",
            "label": "₹136.99 (6.2% + ₹5)",
        }
        assert card["licence"] == {
            "code": "PERSONAL_RESALE",
            "name": "Personal use, resellable",
            "resale_allowed": True,
            "transferable": True,
        }
        assert card["preview_url"]
        assert "X-Goog-Signature" in card["preview_url"]
        detail = await env.api.call("GET", f"/v1/listings/{listing_id}", bob)
        assert detail.status_code == 200
        public = detail.json()["data"]
        assert public["reward_disclaimer"].startswith("Purchase reward is a promotional")
        assert public["file_info"] == {"content_type": "image/png", "size_bytes": 1000}
        # §42: no seller identity anywhere in the public view.
        for forbidden in ("seller", "username", "display_name", "creator", alice.public_id):
            assert forbidden not in detail.text


# ---- server-side price limits (§8, §76, §78; D-049 item 12) ------------------------------
async def test_price_ceiling_follows_capacity_and_the_policy(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[2], "alice")
        bob = await env.api.member(PHONES[3], "bob")
        await capacity_for(env, alice.public_id, bob.public_id, principal=200_000, reward=12_900)
        product = await seed_product(db_urls, await user_id(db_urls, alice.public_id))

        # §78: with ₹2,129 available, ₹2,000, ₹2,100 and ₹2,129 are fine; ₹2,130 is not.
        for price in (200_000, 210_000, 212_900):
            assert (await env.api.original(alice, product, price)).status_code == 201
        refused = await env.api.original(alice, product, 213_000)
        assert refused.status_code == 422
        error = refused.json()["error"]
        assert error["code"] == "PRICE_LIMIT_EXCEEDED"
        assert error["max_allowed"] == {"amount_paise": 212_900, "display": "₹2,129"}

        # ₹101 minimum (D-049 item 12): ₹100 is refused with the minimum.
        low = await env.api.original(alice, product, 10_000)
        assert low.status_code == 422
        assert low.json()["error"]["code"] == "PRICE_BELOW_MINIMUM"
        assert low.json()["error"]["min_allowed"]["amount_paise"] == 10_100
        assert (await env.api.original(alice, product, 10_100)).status_code == 201

        # More capacity raises the ceiling, up to the ₹10,000 policy maximum.
        await capacity_for(env, alice.public_id, bob.public_id, principal=2_000_000, reward=0)
        assert (await env.api.original(alice, product, 1_000_000)).status_code == 201
        over = await env.api.original(alice, product, 1_000_001)
        assert over.json()["error"]["max_allowed"]["amount_paise"] == 1_000_000


async def test_client_supplied_limits_rights_and_flags_are_refused(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[4], "alice")
        product = await seed_product(db_urls, await user_id(db_urls, alice.public_id))
        base = {
            "listing_type": "ORIGINAL",
            "product_id": product.public_id,
            "licence_type_code": "PERSONAL_RESALE",
            "price_paise": 20_000,
        }
        forged: list[dict[str, Any]] = [
            {"max_price_paise": 9_999_999},
            {"max_allowed_paise": 9_999_999},
            {"capacity_paise": 9_999_999},
            {"verified": True},
            {"approved": True},
            {"resale_allowed": True},
            {"moderation_passed": True},
            {"role": "ADMIN"},
            {"status": "PUBLISHED"},
            {"reward_paise": 1},
        ]
        for extra in forged:
            response = await env.api.create(alice, {**base, **extra})
            assert response.status_code == 422, extra
        for bad_price in (True, 200.5, "20000", 0, -1):
            response = await env.api.create(alice, {**base, "price_paise": bad_price})
            assert response.status_code == 422, bad_price
        preview = await env.api.preview(
            alice,
            {"listing_type": "ORIGINAL", "product_id": product.public_id, "max_allowed": 9_999_999},
        )
        assert preview.status_code == 422


async def test_zero_capacity_means_no_sellable_listing(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[5], "alice")
        product = await seed_product(db_urls, await user_id(db_urls, alice.public_id))
        preview = await env.api.preview(
            alice, {"listing_type": "ORIGINAL", "product_id": product.public_id}
        )
        assert preview.json()["data"]["max_allowed"]["amount_paise"] == 0
        refused = await env.api.original(alice, product, 10_100)
        assert refused.json()["error"]["code"] == "PRICE_LIMIT_EXCEEDED"
        assert refused.json()["error"]["max_allowed"]["amount_paise"] == 0


async def test_pooled_capacity_is_unavailable_while_the_flag_is_off(db_urls: DbUrls) -> None:
    # Seeded configuration: ITEM_BOUND and the pooled flag off (P2, §12 legal gate).
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[6], "alice")
        bob = await env.api.member(PHONES[7], "bob")
        first = await capacity_for(
            env, alice.public_id, bob.public_id, principal=200_000, reward=12_900
        )
        await capacity_for(env, alice.public_id, bob.public_id, principal=70_000, reward=4_840)
        product = await seed_product(db_urls, await user_id(db_urls, alice.public_id))

        # ORIGINAL: no purchased-item lot under ITEM_BOUND, so nothing may be listed.
        original = await env.api.preview(
            alice, {"listing_type": "ORIGINAL", "product_id": product.public_id}
        )
        assert original.json()["data"]["max_allowed"]["amount_paise"] == 0
        # RESALE: bounded by that licence's own lot, never by the pooled total (₹2,877.40).
        resale = await env.api.preview(
            alice, {"listing_type": "RESALE", "source_license_id": first.public_id}
        )
        assert resale.json()["data"]["max_allowed"]["amount_paise"] == 212_900

        # Defence in depth: POOLED configured without the flag grants nothing (never ITEM_BOUND).
        await execute(
            db_urls.migrator,
            "INSERT INTO core.remote_configs (key, version, value, config_class, changed_by, "
            "reason) VALUES ('resale_capacity.model', 99, '\"POOLED\"', 'ECONOMIC', 'test', "
            "'test')",
        )
        forced = await env.api.preview(
            alice, {"listing_type": "RESALE", "source_license_id": first.public_id}
        )
        assert forced.json()["data"]["max_allowed"]["amount_paise"] == 0


# ---- the rights gate (§6, §28; D-049 item 6; owner rule A) --------------------------------
async def test_resale_gate_needs_an_active_resellable_licence(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[8], "alice")
        bob = await env.api.member(PHONES[9], "bob")
        carol = await env.api.member(PHONES[10], "carol")
        alice_id = await user_id(db_urls, alice.public_id)
        bob_id = await user_id(db_urls, bob.public_id)
        carol_id = await user_id(db_urls, carol.public_id)
        product = await seed_product(db_urls, alice_id)
        await capacity_for(env, bob.public_id, alice.public_id, principal=300_000, reward=0)

        personal = await seed_licence(
            db_urls, bob_id, product, grantor=alice_id, code="PERSONAL_NO_RESALE"
        )
        assert code(await env.api.resale(bob, personal, 20_000)) == "RESALE_NOT_PERMITTED"
        revoked = await seed_licence(db_urls, bob_id, product, grantor=alice_id, status="REVOKED")
        assert code(await env.api.resale(bob, revoked, 20_000)) == "RESALE_NOT_PERMITTED"
        carols = await seed_licence(db_urls, carol_id, product, grantor=alice_id)
        assert (await env.api.resale(bob, carols, 20_000)).status_code == 404  # IDOR

        # RESALE of an authorized product: no second content moderation (D-049 item 6).
        good = await seed_licence(db_urls, bob_id, product, grantor=alice_id)
        created = await env.api.resale(bob, good, 20_000)
        assert created.status_code == 201, created.text
        assert created.json()["data"]["licence"]["code"] == "PERSONAL_RESALE"
        # One open listing per licence (one copy).
        assert code(await env.api.resale(bob, good, 25_000)) == "CONFLICT_STATE"

        # A frozen product can no longer be resold.
        await execute(
            db_urls.migrator,
            "UPDATE core.products SET status = 'FROZEN' WHERE id = :p",
            {"p": product.product_id},
        )
        other = await seed_licence(db_urls, bob_id, product, grantor=alice_id)
        assert code(await env.api.resale(bob, other, 20_000)) == "RESALE_NOT_PERMITTED"


async def test_original_gate_needs_approved_own_original_creation(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[11], "alice")
        bob = await env.api.member(PHONES[12], "bob")
        alice_id, bob_id = (
            await user_id(db_urls, alice.public_id),
            await user_id(db_urls, bob.public_id),
        )
        await capacity_for(env, alice.public_id, bob.public_id, principal=300_000, reward=0)

        pending = await seed_product(db_urls, alice_id, status="PENDING_MODERATION")
        assert code(await env.api.original(alice, pending, 20_000)) == "RIGHTS_NOT_VERIFIED"
        licensed = await seed_product(db_urls, alice_id, origin="LICENSED_RESALE")
        assert code(await env.api.original(alice, licensed, 20_000)) == "RIGHTS_NOT_VERIFIED"
        with_case = await seed_product(db_urls, alice_id, open_case=True)
        assert code(await env.api.original(alice, with_case, 20_000)) == "RIGHTS_NOT_VERIFIED"
        bobs = await seed_product(db_urls, bob_id)
        assert (await env.api.original(alice, bobs, 20_000)).status_code == 404  # IDOR

        approved = await seed_product(db_urls, alice_id)
        unknown = await env.api.original(
            alice, approved, 20_000, licence_type_code="COMMERCIAL_RESALE"
        )
        assert unknown.status_code == 422  # D-051: only the two V1 codes exist
        mixed = await env.api.create(
            alice,
            {
                "listing_type": "ORIGINAL",
                "product_id": approved.public_id,
                "source_license_id": "LIC-000000000000",
                "licence_type_code": "PERSONAL_RESALE",
                "price_paise": 20_000,
            },
        )
        assert mixed.status_code == 422


# ---- metadata edits never swap content (D-049 item 6) --------------------------------------
async def test_metadata_edits_never_change_the_content(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[13], "alice")
        bob = await env.api.member(PHONES[14], "bob")
        await capacity_for(env, alice.public_id, bob.public_id, principal=300_000, reward=0)
        alice_id = await user_id(db_urls, alice.public_id)
        product = await seed_product(db_urls, alice_id)
        other = await seed_product(db_urls, alice_id, title="Another")
        listing = (await env.api.original(alice, product, 20_000)).json()["data"]
        path = f"/v1/listings/{listing['listing_id']}"

        edited = await env.api.call(
            "PATCH",
            path,
            alice,
            json={"display_title": "Golden hour", "price_paise": 25_000},
            key=True,
        )
        assert edited.status_code == 200, edited.text
        assert edited.json()["data"]["title"] == "Golden hour"
        for field, value in (
            ("product_id", other.public_id),
            ("product_version_id", other.version_public_id),
            ("version_id", other.version_public_id),
            ("source_license_id", "LIC-000000000000"),
            ("licence_type_code", "PERSONAL_NO_RESALE"),
            ("status", "PUBLISHED"),
        ):
            response = await env.api.call("PATCH", path, alice, json={field: value}, key=True)
            assert response.status_code == 422, field

        assert (await env.api.publish(alice, listing["listing_id"])).status_code == 200
        late = await env.api.call("PATCH", path, alice, json={"price_paise": 30_000}, key=True)
        assert code(late) == "CONFLICT_STATE"
        still = await env.api.call(
            "PATCH", path, alice, json={"display_description": "New"}, key=True
        )
        assert still.status_code == 200
        assert still.json()["data"]["version_id"] == product.version_public_id
        assert still.json()["data"]["price"]["amount_paise"] == 25_000


# ---- discovery (D-049 item 3) ------------------------------------------------------------
async def test_discovery_bands_sorting_paging_and_availability(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[15], "alice")
        bob = await env.api.member(PHONES[16], "bob")
        await capacity_for(env, alice.public_id, bob.public_id, principal=10_000_000, reward=0)
        alice_id = await user_id(db_urls, alice.public_id)
        prices = [15_000, 50_000, 120_000, 199_900, 199_950, 250_000, 1_000_000]
        ids: dict[int, str] = {}
        for price in prices:
            product = await seed_product(db_urls, alice_id)
            listing = (await env.api.original(alice, product, price)).json()["data"]["listing_id"]
            assert (await env.api.publish(alice, listing)).status_code == 200
            assert await pass_p8_controls(db_urls, listing) == "PUBLISHED"
            ids[price] = listing

        async def listed(query: str) -> list[int]:
            response = await env.api.discover(bob, query)
            assert response.status_code == 200, response.text
            return [c["price"]["amount_paise"] for c in response.json()["data"]["items"]]

        body = (await env.api.discover(bob)).json()["data"]
        assert [b["band_id"] for b in body["price_bands"]] == ["100_500", "500_1999", "2000_10000"]
        assert body["sort"] == "newest"
        assert [c["price"]["amount_paise"] for c in body["items"]] == prices[::-1]
        # Bands exactly as written, inclusive at both ends (a ₹500 listing is in both).
        assert await listed("?price_band=100_500&sort=price_asc") == [15_000, 50_000]
        assert await listed("?price_band=500_1999&sort=price_asc") == [50_000, 120_000, 199_900]
        assert await listed("?price_band=2000_10000&sort=price_desc") == [1_000_000, 250_000]
        # ₹1,999.50 is in no band but still listed without a filter.
        assert 199_950 in await listed("?sort=price_asc")
        assert await listed("?sort=price_asc") == sorted(prices)
        assert await listed("?sort=price_desc") == sorted(prices, reverse=True)
        assert (await env.api.discover(bob, "?price_band=100_30000")).status_code == 422
        assert (await env.api.discover(bob, "?sort=random")).status_code == 422
        assert await listed("?q=nothing-has-this-title") == []  # the title search (D-124)

        # Paging with a server cursor.
        page1 = (await env.api.discover(bob, "?sort=price_asc&limit=3")).json()["data"]
        page2 = (
            await env.api.discover(bob, f"?sort=price_asc&limit=3&cursor={page1['next_cursor']}")
        ).json()["data"]
        got = [c["price"]["amount_paise"] for c in page1["items"] + page2["items"]]
        assert got == sorted(prices)[:6]
        wrong = await env.api.discover(bob, f"?sort=price_desc&cursor={page1['next_cursor']}")
        assert wrong.status_code == 422

        # A buyer's hold removes the listing at once; releasing it brings it back.
        bob_id = await user_id(db_urls, bob.public_id)
        held_id = await listing_uuid(db_urls, ids[50_000])
        async with env.db.transaction() as session:
            grant = await lifecycle.hold_listing(
                session,
                listing_id=held_id,
                buyer_user_id=bob_id,
                hold_reference=held_id,
                expires_at=later(),
                actor=ADMIN_ACTOR,
            )
        assert 50_000 not in await listed("?sort=price_asc")
        async with env.db.transaction() as session:
            await lifecycle.release_hold(
                session,
                listing_id=held_id,
                hold_token=grant.hold_token,
                reason="ORDER_CANCELLED",
                actor=ADMIN_ACTOR,
            )
        assert 50_000 in await listed("?sort=price_asc")

        # Frozen listing, frozen product and a suspended seller are never shown.
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            await freeze_listing(session, SUPER, listing_public_id=ids[120_000], reason="report")
        await execute(
            db_urls.migrator,
            "UPDATE core.products SET status = 'FROZEN' WHERE id = "
            "(SELECT product_id FROM core.listings WHERE public_id = :p)",
            {"p": ids[250_000]},
        )
        assert await listed("?sort=price_asc") == [15_000, 50_000, 199_900, 199_950, 1_000_000]
        assert (await env.api.call("GET", f"/v1/listings/{ids[120_000]}", bob)).status_code == 404
        await set_user_status(db_urls.migrator, "SUSPENDED", user_id=alice_id)
        assert await listed("") == []


async def test_discovery_searches_by_product_title(db_urls: DbUrls) -> None:
    """Owner D-124: the Buy tab searches available listings by product title, case-insensitive,
    with % and _ matched literally, together with the band and sort."""
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[15], "alice")
        bob = await env.api.member(PHONES[16], "bob")
        await capacity_for(env, alice.public_id, bob.public_id, principal=10_000_000, reward=0)
        alice_id = await user_id(db_urls, alice.public_id)
        for title, price in (
            ("Sunset over Goa", 15_000),
            ("Mountain SUNSET pack", 250_000),
            ("City lights", 50_000),
            ("100% pure_art", 60_000),
        ):
            product = await seed_product(db_urls, alice_id, title=title)
            listing = (await env.api.original(alice, product, price)).json()["data"]["listing_id"]
            assert (await env.api.publish(alice, listing)).status_code == 200
            assert await pass_p8_controls(db_urls, listing) == "PUBLISHED"

        async def titles(query: str) -> list[str]:
            response = await env.api.discover(bob, query)
            assert response.status_code == 200, response.text
            return [c["title"] for c in response.json()["data"]["items"]]

        assert await titles("?q=sunset&sort=price_asc") == [
            "Sunset over Goa",
            "Mountain SUNSET pack",
        ]
        assert await titles("?q=%20%20SunSet%20&sort=price_asc") == [
            "Sunset over Goa",
            "Mountain SUNSET pack",
        ]
        assert await titles("?q=sunset&price_band=2000_10000") == ["Mountain SUNSET pack"]
        assert await titles("?q=100%25") == ["100% pure_art"]
        assert await titles("?q=e_a") == ["100% pure_art"]  # _ is literal, not a wildcard
        assert await titles("?q=%25%25") == []
        echoed = (await env.api.discover(bob, "?q=%20city%20%20lights")).json()["data"]
        assert echoed["query"] == "city lights"
        assert [c["title"] for c in echoed["items"]] == ["City lights"]
        too_long = await env.api.discover(bob, "?q=" + "x" * 61)
        assert too_long.status_code == 422
        assert (await env.api.discover(bob, "?q=a")).status_code == 422  # two characters at least
        assert (await env.api.discover(bob, "?q=%20a%20")).status_code == 422  # after trimming


async def test_draft_pending_and_cancelled_listings_are_never_discoverable(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[17], "alice")
        bob = await env.api.member(PHONES[18], "bob")
        await capacity_for(env, alice.public_id, bob.public_id, principal=1_000_000, reward=0)
        alice_id = await user_id(db_urls, alice.public_id)
        draft = (
            await env.api.original(alice, await seed_product(db_urls, alice_id), 20_000)
        ).json()["data"]
        pending = (
            await env.api.original(alice, await seed_product(db_urls, alice_id), 21_000)
        ).json()["data"]
        await env.api.publish(alice, pending["listing_id"])
        gone = (
            await env.api.original(alice, await seed_product(db_urls, alice_id), 22_000)
        ).json()["data"]
        await env.api.publish(alice, gone["listing_id"])
        await pass_p8_controls(db_urls, gone["listing_id"])
        assert len((await env.api.discover(bob)).json()["data"]["items"]) == 1
        assert (await env.api.cancel(alice, gone["listing_id"])).json()["data"][
            "status"
        ] == "CANCELLED"
        assert (await env.api.discover(bob)).json()["data"]["items"] == []
        for listing in (draft, pending, gone):
            response = await env.api.call("GET", f"/v1/listings/{listing['listing_id']}", bob)
            assert response.status_code == 404
            own = await env.api.call("GET", f"/v1/listings/{listing['listing_id']}", alice)
            assert own.status_code == 200
            assert "controls" in own.json()["data"]


# ---- capacity release, idempotency, capabilities ------------------------------------------
async def test_cancel_returns_the_reserved_capacity(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[19], "alice")
        bob = await env.api.member(PHONES[20], "bob")
        await capacity_for(env, alice.public_id, bob.public_id, principal=100_000, reward=0)
        product = await seed_product(db_urls, await user_id(db_urls, alice.public_id))
        probe = {"listing_type": "ORIGINAL", "product_id": product.public_id}

        listing = (await env.api.original(alice, product, 80_000)).json()["data"]["listing_id"]
        assert (await env.api.preview(alice, probe)).json()["data"]["max_allowed"][
            "amount_paise"
        ] == 100_000
        await env.api.publish(alice, listing)
        assert (await env.api.preview(alice, probe)).json()["data"]["max_allowed"][
            "amount_paise"
        ] == 20_000
        await env.api.cancel(alice, listing)
        # D-156: the seller's cancel deletes the product, so it cannot be listed again; the
        # released capacity is the seller's and shows on any other product.
        assert (await env.api.preview(alice, probe)).status_code == 409
        other = await seed_product(db_urls, await user_id(db_urls, alice.public_id))
        again = {"listing_type": "ORIGINAL", "product_id": other.public_id}
        assert (await env.api.preview(alice, again)).json()["data"]["max_allowed"][
            "amount_paise"
        ] == 100_000
        closures = await execute(
            db_urls.migrator,
            "SELECT kind, reason FROM ledger.resale_capacity_reservation_closures",
        )
        assert closures == [("RELEASED", "SELLER_CANCELLED")]


async def test_publish_is_idempotent_and_happens_once(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[21], "alice")
        bob = await env.api.member(PHONES[22], "bob")
        await capacity_for(env, alice.public_id, bob.public_id, principal=100_000, reward=0)
        product = await seed_product(db_urls, await user_id(db_urls, alice.public_id))
        listing = (await env.api.original(alice, product, 50_000)).json()["data"]["listing_id"]
        headers = {
            "Authorization": f"Bearer {alice.access_token}",
            "Idempotency-Key": str(uuid.uuid4()),
        }
        first = await env.api.client.post(f"/v1/listings/{listing}/publish", headers=headers)
        again = await env.api.client.post(f"/v1/listings/{listing}/publish", headers=headers)
        assert first.status_code == again.status_code == 200
        assert first.json()["data"] == again.json()["data"]
        assert code(await env.api.publish(alice, listing)) == "CONFLICT_STATE"
        reservations = await execute(
            db_urls.migrator, "SELECT count(*) FROM ledger.resale_capacity_reservations"
        )
        assert reservations == [(1,)]


async def test_selling_needs_the_can_sell_capability(db_urls: DbUrls) -> None:
    async with p5_env(db_urls, consent=False) as env:
        alice = await env.api.auth.sign_up(PHONES[23], "alice")
        body = {"listing_type": "ORIGINAL", "product_id": "PRD-000000000000", "price_paise": 20_000}
        response = await env.api.preview(alice, body)
        assert response.status_code == 503  # Q-040: no consent policy, no capability
