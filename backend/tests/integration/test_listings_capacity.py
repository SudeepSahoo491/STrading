"""The resale-capacity ledger and listing holds under concurrency, against real PostgreSQL
(PDF §12, §54, §77, §78; D-015, D-049; owner P5 rules D, F, H, I and P).

The worked examples come in two forms, never mixed:

* **Formula-derived** lots use the approved reward (D-040, C-001): ₹700 → ₹48.40, ₹2,000 →
  ₹129, so the lots are ₹748.40 and ₹2,129.
* **The PDF's §12 lot table** is used as given input values (₹700 + ₹47 = ₹747 and
  ₹2,000 + ₹125 = ₹2,125) to check the FIFO arithmetic the PDF shows: an ₹800 sale takes ₹747
  from LOT-001 and ₹53 from LOT-002, leaving ₹2,072.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from strading.core.errors import AppError
from strading.core.ids import new_public_id
from strading.domain.money import purchase_reward_paise
from strading.listings import capacity, lifecycle
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import (
    PERMISSION_DENIED,
    RAISE_EXCEPTION,
    database,
    execute,
    expect_sqlstate,
)
from tests.integration.listing_helpers import (
    ADMIN_ACTOR,
    RUPEE,
    P5Env,
    SeededProduct,
    enable_pooled,
    issue_lot,
    later,
    listing_uuid,
    p5_env,
    pass_p8_controls,
    seed_licence,
    seed_product,
    stub_order,
    user_id,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

UNIQUE_VIOLATION = "23505"
PHONES = [f"+9198765433{n:02d}" for n in range(10, 60)]


async def lot(
    env: P5Env, owner: uuid.UUID, creator: uuid.UUID, principal: int, reward: int
) -> None:
    product = await seed_product(env.db_urls, creator, title="Bought item")
    licence = await seed_licence(env.db_urls, owner, product, grantor=creator)
    assert await issue_lot(
        env.db_urls, owner, licence, principal_paise=principal, reward_paise=reward
    )


async def published_listing(env: P5Env, seller: object, seller_id: uuid.UUID, price: int) -> str:
    product = await seed_product(env.db_urls, seller_id)
    created = await env.api.original(seller, product, price)  # type: ignore[arg-type]
    assert created.status_code == 201, created.text
    listing = str(created.json()["data"]["listing_id"])
    assert (await env.api.publish(seller, listing)).status_code == 200  # type: ignore[arg-type]
    assert await pass_p8_controls(env.db_urls, listing) == "PUBLISHED"
    return listing


async def sell(env: P5Env, listing: str, buyer_id: uuid.UUID) -> list[capacity.Allocation]:
    """A buyer hold (P6 order creation) then the verified sale (P6 finalization)."""
    listing_id = await listing_uuid(env.db_urls, listing)
    async with env.db.transaction() as session:
        grant = await lifecycle.hold_listing(
            session,
            listing_id=listing_id,
            buyer_user_id=buyer_id,
            hold_reference=uuid.uuid4(),
            expires_at=later(),
            actor=ADMIN_ACTOR,
        )
    row = (
        await execute(
            env.db_urls.migrator,
            "SELECT seller_user_id, product_id, product_version_id FROM core.listings "
            "WHERE id = :l",
            {"l": listing_id},
        )
    )[0]
    sale_order = await stub_order(
        env.db_urls,
        buyer=buyer_id,
        seller=row[0],
        product=SeededProduct(row[1], "", row[2], ""),
    )
    async with database(env.db_urls.admin) as admin, admin.transaction() as session:
        return await lifecycle.complete_sale(
            session,
            listing_id=listing_id,
            hold_token=grant.hold_token,
            sale_order_id=sale_order,
            actor=ADMIN_ACTOR,
        )


async def lot_remaining(db_urls: DbUrls, owner: uuid.UUID) -> list[int]:
    rows = await execute(
        db_urls.migrator,
        "SELECT remaining_paise FROM ledger.resale_capacity_lot_balances WHERE user_id = :u "
        "ORDER BY created_at, lot_id",
        {"u": owner},
    )
    return [int(r[0]) for r in rows]


# ---- worked examples -----------------------------------------------------------------------
async def test_formula_worked_example_pools_and_consumes_fifo(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[0], "alice")
        bob = await env.api.member(PHONES[1], "bob")
        alice_id, bob_id = (
            await user_id(db_urls, alice.public_id),
            await user_id(db_urls, bob.public_id),
        )
        reward_700, reward_2000 = (
            purchase_reward_paise(700 * RUPEE),
            purchase_reward_paise(2_000 * RUPEE),
        )
        assert (reward_700, reward_2000) == (4_840, 12_900)
        await lot(env, alice_id, bob_id, 70_000, reward_700)  # LOT-001: ₹748.40
        await lot(env, alice_id, bob_id, 200_000, reward_2000)  # LOT-002: ₹2,129
        async with env.db.transaction() as session:
            assert await capacity.pooled_available(session, alice_id) == 287_740  # ₹2,877.40

        listing = await published_listing(env, alice, alice_id, 80_000)
        allocations = await sell(env, listing, bob_id)
        assert [a.amount_paise for a in allocations] == [74_840, 5_160]
        assert await lot_remaining(db_urls, alice_id) == [0, 207_740]  # ₹2,077.40


async def test_pdf_lot_table_fifo_example(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[2], "alice")
        bob = await env.api.member(PHONES[3], "bob")
        alice_id, bob_id = (
            await user_id(db_urls, alice.public_id),
            await user_id(db_urls, bob.public_id),
        )
        await lot(env, alice_id, bob_id, 70_000, 4_700)  # PDF LOT-001 as given: ₹747
        await lot(env, alice_id, bob_id, 200_000, 12_500)  # PDF LOT-002 as given: ₹2,125
        async with env.db.transaction() as session:
            assert await capacity.pooled_available(session, alice_id) == 287_200  # ₹2,872

        listing = await published_listing(env, alice, alice_id, 80_000)
        allocations = await sell(env, listing, bob_id)
        assert [a.amount_paise for a in allocations] == [74_700, 5_300]  # ₹747 + ₹53
        assert await lot_remaining(db_urls, alice_id) == [0, 207_200]  # ₹2,072
        consumptions = await execute(
            db_urls.migrator,
            "SELECT consumed_amount_paise FROM ledger.resale_capacity_consumptions ORDER BY id",
        )
        assert consumptions == [(74_700,), (5_300,)]
        # Nothing was rewritten: the lots still hold their original values.
        totals = await execute(
            db_urls.migrator,
            "SELECT total_capacity_paise FROM ledger.resale_capacity_lots ORDER BY created_at, id",
        )
        assert totals == [(74_700,), (212_500,)]


async def test_fifo_allocation_is_deterministic(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[4], "alice")
        bob = await env.api.member(PHONES[5], "bob")
        alice_id, bob_id = (
            await user_id(db_urls, alice.public_id),
            await user_id(db_urls, bob.public_id),
        )
        for principal in (30_000, 30_000, 30_000):
            await lot(env, alice_id, bob_id, principal, 0)
        lots = await execute(
            db_urls.migrator,
            "SELECT id FROM ledger.resale_capacity_lots WHERE user_id = :u ORDER BY created_at, id",
            {"u": alice_id},
        )
        for price in (40_000, 35_000):
            listing = await published_listing(env, alice, alice_id, price)
            await sell(env, listing, bob_id)
        rows = await execute(
            db_urls.migrator,
            "SELECT lot_id, consumed_amount_paise FROM ledger.resale_capacity_consumptions "
            "ORDER BY created_at, id",
        )
        oldest, middle, newest = (r[0] for r in lots)
        assert rows == [
            (oldest, 30_000),
            (middle, 10_000),
            (middle, 20_000),
            (newest, 15_000),
        ]


# ---- races (owner rule P) ----------------------------------------------------------------
async def test_concurrent_publications_never_exceed_pooled_capacity(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[6], "alice")
        bob = await env.api.member(PHONES[7], "bob")
        alice_id, bob_id = (
            await user_id(db_urls, alice.public_id),
            await user_id(db_urls, bob.public_id),
        )
        await lot(env, alice_id, bob_id, 100_000, 0)
        drafts = []
        for _ in range(6):
            product = await seed_product(db_urls, alice_id)
            created = await env.api.original(alice, product, 30_000)
            assert created.status_code == 201  # each draft fits on its own
            drafts.append(created.json()["data"]["listing_id"])

        results = await asyncio.gather(*(env.api.publish(alice, d) for d in drafts))
        statuses = sorted(r.status_code for r in results)
        assert statuses == [200, 200, 200, 422, 422, 422]
        assert {r.json()["error"]["code"] for r in results if r.status_code == 422} == {
            "PRICE_LIMIT_EXCEEDED"
        }
        reserved = await execute(
            db_urls.migrator,
            "SELECT COALESCE(SUM(reserved_paise), 0) FROM ledger.resale_capacity_reservations",
        )
        assert reserved == [(90_000,)]
        async with env.db.transaction() as session:
            assert await capacity.pooled_available(session, alice_id) == 10_000


async def test_concurrent_buyers_get_exactly_one_hold(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[8], "alice")
        alice_id = await user_id(db_urls, alice.public_id)
        buyers = []
        for index in range(8):
            buyer = await env.api.member(PHONES[9 + index], f"buyer{index}")
            buyers.append(await user_id(db_urls, buyer.public_id))
        await lot(env, alice_id, buyers[0], 100_000, 0)
        listing = await published_listing(env, alice, alice_id, 50_000)
        listing_id = await listing_uuid(db_urls, listing)

        async def try_hold(buyer: uuid.UUID) -> str:
            try:
                async with env.db.transaction() as session:
                    await lifecycle.hold_listing(
                        session,
                        listing_id=listing_id,
                        buyer_user_id=buyer,
                        hold_reference=uuid.uuid4(),
                        expires_at=later(),
                        actor=ADMIN_ACTOR,
                    )
                return "held"
            except AppError as exc:
                return exc.code.value

        outcomes = await asyncio.gather(*(try_hold(b) for b in buyers))
        assert sorted(outcomes) == ["LISTING_UNAVAILABLE"] * 7 + ["held"]
        assert (await env.api.discover(alice)).json()["data"]["items"] == []
        # The seller can never hold their own listing.
        with pytest.raises(AppError):
            async with env.db.transaction() as session:
                await lifecycle.hold_listing(
                    session,
                    listing_id=listing_id,
                    buyer_user_id=alice_id,
                    hold_reference=uuid.uuid4(),
                    expires_at=later(),
                    actor=ADMIN_ACTOR,
                )


async def test_a_stale_hold_cannot_overwrite_a_newer_one(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[20], "alice")
        bob = await env.api.member(PHONES[21], "bob")
        carol = await env.api.member(PHONES[22], "carol")
        alice_id, bob_id, carol_id = (
            await user_id(db_urls, alice.public_id),
            await user_id(db_urls, bob.public_id),
            await user_id(db_urls, carol.public_id),
        )
        await lot(env, alice_id, bob_id, 100_000, 0)
        listing = await published_listing(env, alice, alice_id, 50_000)
        listing_id = await listing_uuid(db_urls, listing)

        async with env.db.transaction() as session:
            stale = await lifecycle.hold_listing(
                session,
                listing_id=listing_id,
                buyer_user_id=bob_id,
                hold_reference=uuid.uuid4(),
                expires_at=later(),
                actor=ADMIN_ACTOR,
            )
        # Bob's hold expires (the P6 timer decides when; here it is moved into the past).
        await execute(
            db_urls.migrator,
            "UPDATE core.listings SET hold_expires_at = now() - interval '1 minute' WHERE id = :l",
            {"l": listing_id},
        )
        assert listing in [
            c["listing_id"] for c in (await env.api.discover(alice)).json()["data"]["items"]
        ]
        async with env.db.transaction() as session:
            fresh = await lifecycle.hold_listing(
                session,
                listing_id=listing_id,
                buyer_user_id=carol_id,
                hold_reference=uuid.uuid4(),
                expires_at=later(),
                actor=ADMIN_ACTOR,
            )
        assert fresh.hold_token != stale.hold_token
        with pytest.raises(AppError) as released:
            async with env.db.transaction() as session:
                await lifecycle.release_hold(
                    session,
                    listing_id=listing_id,
                    hold_token=stale.hold_token,
                    reason="LATE",
                    actor=ADMIN_ACTOR,
                )
        assert released.value.code.value == "CONFLICT_STATE"
        with pytest.raises(AppError):
            async with database(db_urls.admin) as admin, admin.transaction() as session:
                await lifecycle.complete_sale(
                    session,
                    listing_id=listing_id,
                    hold_token=stale.hold_token,
                    sale_order_id=uuid.uuid4(),
                    actor=ADMIN_ACTOR,
                )
        holder = await execute(
            db_urls.migrator,
            "SELECT hold_buyer_user_id FROM core.listings WHERE id = :l",
            {"l": listing_id},
        )
        assert holder == [(carol_id,)]
        # The seller cannot cancel while a live hold exists.
        assert (await env.api.cancel(alice, listing)).json()["error"]["code"] == "CONFLICT_STATE"


async def test_release_and_expiry_restore_availability_and_a_sale_ends_it(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[23], "alice")
        bob = await env.api.member(PHONES[24], "bob")
        alice_id, bob_id = (
            await user_id(db_urls, alice.public_id),
            await user_id(db_urls, bob.public_id),
        )
        await lot(env, alice_id, bob_id, 100_000, 0)
        listing = await published_listing(env, alice, alice_id, 50_000)
        listing_id = await listing_uuid(db_urls, listing)

        async with env.db.transaction() as session:
            await lifecycle.hold_listing(
                session,
                listing_id=listing_id,
                buyer_user_id=bob_id,
                hold_reference=uuid.uuid4(),
                expires_at=later(),
                actor=ADMIN_ACTOR,
            )
        await execute(
            db_urls.migrator,
            "UPDATE core.listings SET hold_expires_at = now() - interval '1 second' WHERE id = :l",
            {"l": listing_id},
        )
        async with env.db.transaction() as session:
            assert await lifecycle.expire_holds(session, actor=ADMIN_ACTOR) == 1
        assert (
            await execute(
                db_urls.migrator,
                "SELECT status FROM core.listings WHERE id = :l",
                {"l": listing_id},
            )
        ) == [("PUBLISHED",)]
        # Releasing a hold never returns the seller's capacity: the listing is available again.
        async with env.db.transaction() as session:
            assert await capacity.pooled_available(session, alice_id) == 50_000

        await sell(env, listing, bob_id)
        status = await execute(
            db_urls.migrator,
            "SELECT status, sale_order_id IS NOT NULL FROM core.listings WHERE id = :l",
            {"l": listing_id},
        )
        assert status == [("SOLD", True)]
        with pytest.raises(AppError) as again:
            async with env.db.transaction() as session:
                await lifecycle.hold_listing(
                    session,
                    listing_id=listing_id,
                    buyer_user_id=bob_id,
                    hold_reference=uuid.uuid4(),
                    expires_at=later(),
                    actor=ADMIN_ACTOR,
                )
        assert again.value.code.value == "LISTING_UNAVAILABLE"
        assert (await env.api.cancel(alice, listing)).json()["error"]["code"] == "CONFLICT_STATE"
        closure = await execute(
            db_urls.migrator, "SELECT kind FROM ledger.resale_capacity_reservation_closures"
        )
        assert closure == [("CONSUMED",)]


# ---- admin adjustments: deficits carry forward, credits are consumable (owner, D-054) -------
async def adjust(db_urls: DbUrls, user: uuid.UUID, amount_paise: int) -> None:
    """A staff adjustment not tied to a lot (the P10 admin API will write these)."""
    await execute(
        db_urls.admin,
        "INSERT INTO ledger.resale_capacity_adjustments (id, public_id, user_id, amount_paise, "
        "adjustment_kind, reason, admin_id) VALUES (gen_random_uuid(), :pid, :u, :amount, "
        "'DELTA', 'support case: payment sent twice', 'ADM-TEST')",
        {"pid": new_public_id("ADJ"), "u": user, "amount": amount_paise},
    )


async def test_an_admin_deduction_leaves_a_deficit_that_later_purchases_offset(
    db_urls: DbUrls,
) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[30], "alice")
        bob = await env.api.member(PHONES[31], "bob")
        alice_id, bob_id = (
            await user_id(db_urls, alice.public_id),
            await user_id(db_urls, bob.public_id),
        )
        await lot(env, alice_id, bob_id, 100_000, 0)
        await adjust(db_urls, alice_id, -150_000)  # the admin deducts more than she has
        async with env.db.transaction() as session:
            assert await capacity.pooled_total(session, alice_id) == -50_000  # never clamped
            assert await capacity.pooled_available(session, alice_id) == 0
        product = await seed_product(db_urls, alice_id)
        refused = await env.api.original(alice, product, 10_100)
        assert refused.json()["error"]["max_allowed"]["amount_paise"] == 0

        # A later eligible purchase first offsets the deficit (₹800 - ₹500 = ₹300 usable).
        await lot(env, alice_id, bob_id, 80_000, 0)
        async with env.db.transaction() as session:
            assert await capacity.pooled_total(session, alice_id) == 30_000
        listing = await published_listing(env, alice, alice_id, 30_000)
        allocations = await sell(env, listing, bob_id)
        assert [a.amount_paise for a in allocations] == [30_000]  # FIFO: the oldest lot
        async with env.db.transaction() as session:
            assert await capacity.pooled_total(session, alice_id) == 0
        adjustments = await execute(
            db_urls.migrator, "SELECT amount_paise FROM ledger.resale_capacity_adjustments"
        )
        assert adjustments == [(-150_000,)]  # the correction stays in the ledger


async def test_an_admin_credit_is_consumable_after_the_lots(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[32], "alice")
        bob = await env.api.member(PHONES[33], "bob")
        alice_id, bob_id = (
            await user_id(db_urls, alice.public_id),
            await user_id(db_urls, bob.public_id),
        )
        await lot(env, alice_id, bob_id, 20_000, 0)
        await adjust(db_urls, alice_id, 30_000)  # e.g. §35: support raises the value
        listing = await published_listing(env, alice, alice_id, 40_000)
        allocations = await sell(env, listing, bob_id)
        assert [(a.lot_id is None, a.amount_paise) for a in allocations] == [
            (False, 20_000),
            (True, 20_000),
        ]
        async with env.db.transaction() as session:
            assert await capacity.pooled_total(session, alice_id) == 10_000
        rows = await execute(
            db_urls.migrator,
            "SELECT lot_id IS NULL, consumed_amount_paise FROM ledger.resale_capacity_consumptions "
            "ORDER BY lot_id IS NULL, id",
        )
        assert rows == [(False, 20_000), (True, 20_000)]


async def test_over_committed_listings_still_sell_and_the_extra_is_deducted(
    db_urls: DbUrls,
) -> None:
    # Owner (D-054): two ₹500 listings against capacity that fell to ₹500 must still sell; the
    # extra ₹500 the seller gets is identified and deducted automatically as a deficit.
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[34], "alice")
        bob = await env.api.member(PHONES[35], "bob")
        alice_id, bob_id = (
            await user_id(db_urls, alice.public_id),
            await user_id(db_urls, bob.public_id),
        )
        await lot(env, alice_id, bob_id, 100_000, 0)
        first = await published_listing(env, alice, alice_id, 50_000)
        second = await published_listing(env, alice, alice_id, 50_000)
        # After both were published, a correction takes ₹500 from the lot itself.
        lot_id = (await execute(db_urls.migrator, "SELECT id FROM ledger.resale_capacity_lots"))[0][
            0
        ]
        await execute(
            db_urls.admin,
            "INSERT INTO ledger.resale_capacity_adjustments (id, public_id, user_id, lot_id, "
            "amount_paise, adjustment_kind, reason, admin_id) VALUES (gen_random_uuid(), :pid, "
            ":u, :lot, -50000, 'DELTA', 'correction', 'ADM-TEST')",
            {"pid": new_public_id("ADJ"), "u": alice_id, "lot": lot_id},
        )
        async with env.db.transaction() as session:
            before = await capacity.position(session, alice_id)
        assert (before.total_paise, before.reserved_paise, before.over_committed_paise) == (
            -50_000,
            100_000,
            50_000,
        )

        assert [a.amount_paise for a in await sell(env, first, bob_id)] == [50_000]
        second_sale = await sell(env, second, bob_id)  # completes; never fails
        assert [(a.lot_id is None, a.amount_paise) for a in second_sale] == [(True, 50_000)]
        async with env.db.transaction() as session:
            assert await capacity.pooled_total(session, alice_id) == -50_000  # deducted
        events = await execute(
            db_urls.migrator,
            "SELECT payload->>'amount_paise', payload->>'cause' FROM ops.outbox_events "
            "WHERE event_type = 'capacity.deficit_recorded'",
        )
        assert events == [("50000", "SALE_OVER_COMMITTED")]
        audit = await execute(
            db_urls.migrator,
            "SELECT actor_type FROM audit.audit_logs WHERE action = 'capacity.deficit_recorded'",
        )
        assert audit == [("SYSTEM",)]
        # The next eligible purchase offsets the deficit first.
        await lot(env, alice_id, bob_id, 80_000, 0)
        async with env.db.transaction() as session:
            assert await capacity.pooled_total(session, alice_id) == 30_000


async def test_a_seller_overpayment_is_deducted_once_per_order(db_urls: DbUrls) -> None:
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[36], "alice")
        bob = await env.api.member(PHONES[37], "bob")
        alice_id, bob_id = (
            await user_id(db_urls, alice.public_id),
            await user_id(db_urls, bob.public_id),
        )
        await lot(env, alice_id, bob_id, 100_000, 0)
        first_order, second_order = uuid.uuid4(), uuid.uuid4()
        async with database(db_urls.admin) as admin:
            async with admin.transaction() as session:
                adjustment = await capacity.deduct_seller_overpayment(
                    session,
                    seller_user_id=alice_id,
                    order_id=first_order,
                    overpaid_paise=30_000,
                    reason="buyer paid ₹300 too much",
                )
            assert adjustment is not None
            assert adjustment.startswith("ADJ-")
            async with admin.transaction() as session:  # the same order never deducts twice
                again = await capacity.deduct_seller_overpayment(
                    session,
                    seller_user_id=alice_id,
                    order_id=first_order,
                    overpaid_paise=30_000,
                    reason="retry",
                )
            assert again is None
            async with admin.transaction() as session:
                assert await capacity.pooled_total(session, alice_id) == 70_000
                await capacity.deduct_seller_overpayment(
                    session,
                    seller_user_id=alice_id,
                    order_id=second_order,
                    overpaid_paise=90_000,
                    reason="paid twice",
                )
            async with admin.transaction() as session:
                assert await capacity.pooled_total(session, alice_id) == -20_000  # carried forward
        rows = await execute(
            db_urls.migrator,
            "SELECT actor_type, admin_id, source_type, amount_paise "
            "FROM ledger.resale_capacity_adjustments ORDER BY created_at",
        )
        assert rows == [
            ("SYSTEM", None, "SELLER_OVERPAYMENT", -30_000),
            ("SYSTEM", None, "SELLER_OVERPAYMENT", -90_000),
        ]
        flagged = await execute(
            db_urls.migrator,
            "SELECT payload->>'amount_paise', payload->>'cause' FROM ops.outbox_events "
            "WHERE event_type = 'capacity.deficit_recorded'",
        )
        assert flagged == [("20000", "SELLER_OVERPAYMENT")]
        # The consumer API role can never write capacity adjustments.
        await expect_sqlstate(
            db_urls.app,
            "INSERT INTO ledger.resale_capacity_adjustments (id) VALUES (gen_random_uuid())",
            PERMISSION_DENIED,
        )


# ---- the capacity-lot eligibility contract (D-049 item 13) ---------------------------------
async def test_only_eligible_completed_purchases_create_capacity(db_urls: DbUrls) -> None:
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[25], "alice")
        bob = await env.api.member(PHONES[26], "bob")
        alice_id, bob_id = (
            await user_id(db_urls, alice.public_id),
            await user_id(db_urls, bob.public_id),
        )
        product = await seed_product(db_urls, bob_id)

        personal = await seed_licence(
            db_urls, alice_id, product, grantor=bob_id, code="PERSONAL_NO_RESALE"
        )
        assert (
            await issue_lot(db_urls, alice_id, personal, principal_paise=50_000, reward_paise=3_600)
            is None
        )
        pending = await seed_licence(db_urls, alice_id, product, grantor=bob_id)
        assert (
            await issue_lot(
                db_urls,
                alice_id,
                pending,
                principal_paise=50_000,
                reward_paise=3_600,
                order_status="VERIFYING",
            )
            is None
        )
        revoked = await seed_licence(db_urls, alice_id, product, grantor=bob_id, status="REVOKED")
        assert (
            await issue_lot(db_urls, alice_id, revoked, principal_paise=50_000, reward_paise=3_600)
            is None
        )
        # A licence belonging to someone else never creates capacity for this buyer.
        bobs = await seed_licence(db_urls, bob_id, product, grantor=alice_id)
        assert (
            await issue_lot(db_urls, alice_id, bobs, principal_paise=50_000, reward_paise=3_600)
            is None
        )

        good = await seed_licence(db_urls, alice_id, product, grantor=bob_id)
        lot_id = await issue_lot(
            db_urls, alice_id, good, principal_paise=50_000, reward_paise=3_600
        )
        assert lot_id is not None
        assert lot_id.startswith("LOT-")
        with pytest.raises(IntegrityError, match="uq_resale_capacity_lots"):
            await issue_lot(db_urls, alice_id, good, principal_paise=50_000, reward_paise=3_600)

        frozen_product = await seed_product(db_urls, bob_id, status="FROZEN")
        frozen = await seed_licence(db_urls, alice_id, frozen_product, grantor=bob_id)
        assert (
            await issue_lot(db_urls, alice_id, frozen, principal_paise=50_000, reward_paise=3_600)
            is None
        )
        await execute(
            db_urls.migrator,
            "UPDATE core.users SET status = 'SUSPENDED' WHERE id = :u",
            {"u": alice_id},
        )
        another = await seed_licence(db_urls, alice_id, product, grantor=bob_id)
        assert (
            await issue_lot(db_urls, alice_id, another, principal_paise=50_000, reward_paise=3_600)
            is None
        )

        lots = await execute(
            db_urls.migrator, "SELECT total_capacity_paise FROM ledger.resale_capacity_lots"
        )
        assert lots == [(53_600,)]


async def test_the_capacity_ledger_is_append_only(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[27], "alice")
        bob = await env.api.member(PHONES[28], "bob")
        alice_id, bob_id = (
            await user_id(db_urls, alice.public_id),
            await user_id(db_urls, bob.public_id),
        )
        await lot(env, alice_id, bob_id, 100_000, 0)
        listing = await published_listing(env, alice, alice_id, 50_000)
        await sell(env, listing, bob_id)
    for table, column in (
        ("ledger.resale_capacity_lots", "total_capacity_paise"),
        ("ledger.resale_capacity_reservations", "reserved_paise"),
        ("ledger.resale_capacity_consumptions", "consumed_amount_paise"),
    ):
        update = f"UPDATE {table} SET {column} = {column} + 1"
        delete = f"DELETE FROM {table}"
        for url in (db_urls.admin, db_urls.app):  # no grant at all
            await expect_sqlstate(url, update, PERMISSION_DENIED)
            await expect_sqlstate(url, delete, PERMISSION_DENIED)
        # Even the owner is stopped by the append-only trigger (D-008).
        await expect_sqlstate(db_urls.migrator, update, RAISE_EXCEPTION)
        await expect_sqlstate(db_urls.migrator, delete, RAISE_EXCEPTION)
    # A reservation closes exactly once.
    await expect_sqlstate(
        db_urls.migrator,
        "INSERT INTO ledger.resale_capacity_reservation_closures (id, reservation_id, kind, "
        "reason) SELECT gen_random_uuid(), id, 'RELEASED', 'again' "
        "FROM ledger.resale_capacity_reservations",
        UNIQUE_VIOLATION,
    )
