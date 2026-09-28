"""Database guards behind the listing use cases (migration 0007): transitions, the
PENDING_CONTROL rule, P8 result protection, grants and the staff-only paths."""

from __future__ import annotations

import pytest

from strading.core.errors import AppError
from strading.listings.controls import P8_CONTROLS
from strading.listings.staff import decide_product_moderation, freeze_listing
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import (
    PERMISSION_DENIED,
    database,
    execute,
    expect_sqlstate,
)
from tests.integration.listing_helpers import (
    MODERATOR,
    SUPPORT,
    enable_pooled,
    issue_lot,
    listing_uuid,
    p5_env,
    seed_licence,
    seed_product,
    user_id,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CHECK_VIOLATION = "23514"
PHONES = [f"+9198765434{n:02d}" for n in range(10, 40)]


async def pending_listing(db_urls: DbUrls, env: object, phone_a: str, phone_b: str) -> str:
    """A published request waiting for P8 controls (PENDING_CONTROLS)."""
    api = env.api  # type: ignore[attr-defined]
    alice = await api.member(phone_a, "alice")
    bob = await api.member(phone_b, "bob")
    alice_id, bob_id = (
        await user_id(db_urls, alice.public_id),
        await user_id(db_urls, bob.public_id),
    )
    bought = await seed_product(db_urls, bob_id)
    licence = await seed_licence(db_urls, alice_id, bought, grantor=bob_id)
    assert await issue_lot(db_urls, alice_id, licence, principal_paise=100_000, reward_paise=0)
    product = await seed_product(db_urls, alice_id)
    listing = (await api.original(alice, product, 50_000)).json()["data"]["listing_id"]
    assert (await api.publish(alice, listing)).json()["data"]["status"] == "PENDING_CONTROLS"
    return str(listing)


async def test_pending_control_can_never_be_published(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        listing = await pending_listing(db_urls, env, PHONES[0], PHONES[1])
    listing_id = await listing_uuid(db_urls, listing)
    publish = f"UPDATE core.listings SET status = 'PUBLISHED' WHERE id = '{listing_id}'"
    # Not by the consumer API, not by the admin role, not even by the table owner.
    for url in (db_urls.app, db_urls.admin, db_urls.migrator):
        message = await expect_sqlstate(url, publish, CHECK_VIOLATION)
        assert "controls that have not passed" in message
    # The consumer API can never decide a P8 control, only mark it pending.
    for code in P8_CONTROLS:
        await expect_sqlstate(
            db_urls.app,
            "INSERT INTO core.listing_control_results (id, listing_id, control_code, result, "
            f"source, recorded_by) VALUES (gen_random_uuid(), '{listing_id}', '{code}', "
            "'PASSED', 'FAKE', 'USR-X')",
            PERMISSION_DENIED,
        )
    # A FAILED P5 control also blocks publication, even with every P8 control passed.
    admin_rows = ", ".join(
        f"(gen_random_uuid(), '{listing_id}', '{code}', 'PASSED', 'TEST', 'ADM')"
        for code in P8_CONTROLS
    )
    await execute(
        db_urls.admin,
        "INSERT INTO core.listing_control_results (id, listing_id, control_code, result, "
        f"source, recorded_by) VALUES {admin_rows}, "
        f"(gen_random_uuid(), '{listing_id}', 'CAPACITY', 'FAILED', 'TEST', 'ADM')",
    )
    await expect_sqlstate(db_urls.admin, publish, CHECK_VIOLATION)


async def test_listing_transitions_and_columns_are_guarded(db_urls: DbUrls) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        listing = await pending_listing(db_urls, env, PHONES[2], PHONES[3])
    listing_id = await listing_uuid(db_urls, listing)
    where = f"WHERE id = '{listing_id}'"
    # The consumer API can never set SOLD, FROZEN or REMOVED.
    for status in ("SOLD", "FROZEN", "REMOVED"):
        await expect_sqlstate(
            db_urls.app, f"UPDATE core.listings SET status = '{status}' {where}", PERMISSION_DENIED
        )
    # The content columns have no update grant: a listing cannot swap its product or version.
    for column in ("product_id", "product_version_id", "seller_user_id", "source_license_id"):
        await expect_sqlstate(
            db_urls.app, f"UPDATE core.listings SET {column} = NULL {where}", PERMISSION_DENIED
        )
    # The price is fixed once the listing left DRAFT (its reservation is sized to it).
    await expect_sqlstate(
        db_urls.app, f"UPDATE core.listings SET price_paise = 1 {where}", CHECK_VIOLATION
    )
    # A listing always starts as DRAFT, whoever inserts it.
    await expect_sqlstate(
        db_urls.migrator,
        "INSERT INTO core.listings (id, public_id, seller_user_id, product_id, "
        "product_version_id, listing_type, licence_type_code, licence_type_policy_version, "
        "price_paise, price_policy_version, status) SELECT gen_random_uuid(), 'LST-000000000001', "
        "seller_user_id, product_id, product_version_id, 'ORIGINAL', 'PERSONAL_RESALE', 1, "
        f"100, 1, 'PUBLISHED' FROM core.listings {where}",
        CHECK_VIOLATION,
    )
    # Closed listings never reopen.
    await execute(db_urls.app, f"UPDATE core.listings SET status = 'CANCELLED' {where}")
    await expect_sqlstate(
        db_urls.admin, f"UPDATE core.listings SET status = 'FROZEN' {where}", CHECK_VIOLATION
    )


async def test_only_p6_and_staff_write_licences_lots_and_adjustments(db_urls: DbUrls) -> None:
    for table in (
        "core.licenses",
        "ledger.resale_capacity_lots",
        "ledger.resale_capacity_adjustments",
    ):
        await expect_sqlstate(
            db_urls.app, f"INSERT INTO {table} (id) VALUES (gen_random_uuid())", PERMISSION_DENIED
        )
    # P6 (migration 0008) gave the admin role the licence writer grant for the §56
    # finalization transaction (D-049 item 7): the insert now reaches the table's constraints.
    await expect_sqlstate(
        db_urls.admin,
        "INSERT INTO core.licenses (id) VALUES (gen_random_uuid())",
        "23502",  # not_null_violation: permitted, but a bare row is refused
    )
    await expect_sqlstate(
        db_urls.admin, "UPDATE core.licenses SET grantee_user_id = NULL", PERMISSION_DENIED
    )
    for table in ("core.listings", "ledger.resale_capacity_reservations"):
        await expect_sqlstate(db_urls.readonly, f"DELETE FROM {table}", PERMISSION_DENIED)
    required = await execute(db_urls.app, "SELECT core.listing_required_controls()")
    assert tuple(required[0][0]) == P8_CONTROLS


async def test_staff_moderation_is_a_service_layer_use_case_for_moderators(db_urls: DbUrls) -> None:
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[4], "alice")
        alice_id = await user_id(db_urls, alice.public_id)
        pending = await seed_product(db_urls, alice_id, status="PENDING_MODERATION")

        async with database(db_urls.admin) as admin:
            for principal in (SUPPORT, None, object()):
                with pytest.raises(AppError) as refused:
                    async with admin.transaction() as session:
                        await decide_product_moderation(
                            session,
                            principal,
                            product_public_id=pending.public_id,
                            decision="APPROVED",
                            reason="looks fine",
                        )
                assert refused.value.code.value == "FORBIDDEN"
            async with admin.transaction() as session:
                status = await decide_product_moderation(
                    session,
                    MODERATOR,
                    product_public_id=pending.public_id,
                    decision="APPROVED",
                    reason="original work, evidence reviewed",
                )
            assert status == "APPROVED"
            with pytest.raises(AppError):  # decided once
                async with admin.transaction() as session:
                    await decide_product_moderation(
                        session,
                        MODERATOR,
                        product_public_id=pending.public_id,
                        decision="REJECTED",
                        reason="again",
                    )
        state = await execute(
            db_urls.migrator,
            "SELECT p.status, rp.verification_status, c.status, c.decision, c.assigned_admin_id "
            "FROM core.products p JOIN core.rights_provenance rp ON rp.product_id = p.id "
            "JOIN core.moderation_cases c ON c.product_id = p.id WHERE p.id = :p",
            {"p": pending.product_id},
        )
        assert state == [("APPROVED", "ACCEPTED", "CLOSED", "APPROVED", MODERATOR.staff_id)]
        audit = await execute(
            db_urls.migrator,
            "SELECT actor_type, actor_id FROM audit.audit_logs "
            "WHERE action = 'product.moderation_decided'",
        )
        assert audit == [("ADMIN", MODERATOR.staff_id)]
        # The consumer API role has no way to do the same write.
        await expect_sqlstate(
            db_urls.app,
            "UPDATE core.rights_provenance SET verification_status = 'ACCEPTED'",
            PERMISSION_DENIED,
        )


async def test_rejected_products_cannot_be_listed_and_frozen_listings_cannot_be_held(
    db_urls: DbUrls,
) -> None:
    await enable_pooled(db_urls)
    async with p5_env(db_urls) as env:
        alice = await env.api.member(PHONES[5], "alice")
        bob = await env.api.member(PHONES[6], "bob")
        alice_id, bob_id = (
            await user_id(db_urls, alice.public_id),
            await user_id(db_urls, bob.public_id),
        )
        bought = await seed_product(db_urls, bob_id)
        licence = await seed_licence(db_urls, alice_id, bought, grantor=bob_id)
        assert await issue_lot(db_urls, alice_id, licence, principal_paise=100_000, reward_paise=0)
        pending = await seed_product(db_urls, alice_id, status="PENDING_MODERATION")
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            await decide_product_moderation(
                session,
                MODERATOR,
                product_public_id=pending.public_id,
                decision="REJECTED",
                reason="copied",
            )
        refused = await env.api.original(alice, pending, 20_000)
        assert refused.json()["error"]["code"] == "RIGHTS_NOT_VERIFIED"

        product = await seed_product(db_urls, alice_id)
        listing = (await env.api.original(alice, product, 20_000)).json()["data"]["listing_id"]
        async with database(db_urls.admin) as admin:
            with pytest.raises(AppError):
                async with admin.transaction() as session:
                    await freeze_listing(session, SUPPORT, listing_public_id=listing, reason="x")
            async with admin.transaction() as session:
                await freeze_listing(session, MODERATOR, listing_public_id=listing, reason="report")
        frozen = await env.api.call("GET", f"/v1/listings/{listing}", alice)
        assert frozen.json()["data"]["status"] == "FROZEN"
        assert (await env.api.publish(alice, listing)).json()["error"]["code"] == "CONFLICT_STATE"
