"""Orders and payment destinations through the consumer API (§14, §17, §50, §57; D-055,
D-056, D-057, D-062): creation, IDOR, forged fields, the cancellation limit, destination health
and the frozen instruction."""

from __future__ import annotations

import asyncio
import secrets
from typing import Any

import pytest

from strading.auth.staff import StaffPrincipal
from strading.listings.policies import BUYER_CANCELLATIONS_KEY
from strading.payments import review
from tests.integration.auth_helpers import INTEGRITY, Account, bearer
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute, expect_sqlstate
from tests.integration.listing_helpers import user_id
from tests.integration.order_helpers import (
    RUPEE,
    P6Env,
    create_order,
    listing_for_sale,
    order_row,
    p6_env,
    scalar,
    submit_evidence,
    upi_destination,
)
from tests.integration.product_helpers import idem, publish

CHECK_VIOLATION = "23514"

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def _keep_listing_after_cancellations(db_urls: DbUrls) -> None:
    """These tests cancel more than three times on one listing to test other rules; D-155 would
    end the listing at the third cancellation (tested in ``test_owner_requests_d155``)."""
    await publish(db_urls, BUYER_CANCELLATIONS_KEY, {"ends_after": 100})


PRICE = 2129 * RUPEE
# D-080 item 1: SUPER_ADMIN decides; ADMIN has no permission yet.
SUPER = StaffPrincipal("ADM-SUPER0000001", frozenset({"SUPER_ADMIN"}))


async def _pair(env: P6Env) -> tuple[Account, Account]:
    return await env.member(f"sel{secrets.token_hex(3)}"), await env.member(
        f"buy{secrets.token_hex(3)}"
    )


async def test_creating_an_order_freezes_everything_on_the_server(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer = await _pair(env)
        vpa = "rahul.sharma@okaxis"
        destination = await upi_destination(env, seller, vpa)
        listing = await listing_for_sale(env, seller, destinations=[destination])
        response = await env.api.order(buyer, listing)
        assert response.status_code == 201, response.text
        data = response.json()["data"]
        assert data["status"] == "AWAITING_BUYER_EVIDENCE"
        assert data["amount"] == {"amount_paise": PRICE, "display": "₹2,129"}
        assert data["purchase_reward"]["amount_paise"] == 13_699  # the snapshot, pending
        assert data["pending"] == {
            "product_access": True,
            "licence": True,
            "reward": True,
            "resale_capacity": True,
        }
        instruction = data["instruction"]
        assert instruction["route"] == "UPI"
        assert instruction["upi_vpa"] == vpa  # the buyer sees it while paying (§14)
        assert instruction["amount"]["amount_paise"] == PRICE
        assert instruction["order_id"] == data["order_id"]
        row = await order_row(env, data["order_id"])
        # One listing hold for 29 minutes (D-056), one instruction, a provisional settlement.
        lock = await execute(
            db_urls.migrator,
            "SELECT extract(epoch FROM lock_expires_at - locked_at)::int FROM core.orders "
            "WHERE id = :o",
            {"o": row["id"]},
        )
        assert 1735 <= lock[0][0] <= 1745
        assert (
            await scalar(
                env, "SELECT status FROM core.listings WHERE public_id = :p", {"p": listing}
            )
            == "LOCKED"
        )
        assert (
            await scalar(
                env,
                "SELECT status || ':' || platform_fee_paise || ':' || net_entitlement_paise "
                "FROM ledger.settlements WHERE order_id = :o",
                {"o": row["id"]},
            )
            == f"PENDING_BUYER_EVIDENCE:0:{PRICE}"
        )
        # Nothing is finalized at order creation (§0A, §56).
        for table, column in (
            ("core.licenses", "original_order_id"),
            ("ledger.reward_ledger", "source_order_id"),
            ("ledger.resale_capacity_lots", "source_order_id"),
            ("core.owned_items", "order_id"),
            ("core.payments", "order_id"),
        ):
            assert (
                await scalar(
                    env, f"SELECT count(*) FROM {table} WHERE {column} = :o", {"o": row["id"]}
                )
                == 0
            )
        # The account number and UPI ID are stored encrypted only.
        raw = await execute(
            db_urls.migrator,
            "SELECT position(convert_to(:v, 'UTF8') in upi_vpa_encrypted) FROM "
            "core.manual_payment_instructions WHERE order_id = :o",
            {"v": vpa, "o": row["id"]},
        )
        assert raw == [(0,)]


async def test_forged_fields_are_rejected(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer = await _pair(env)
        listing = await listing_for_sale(env, seller)
        for extra in (
            {"amount_paise": 1},
            {"verified": True},
            {"status": "COMPLETED"},
            {"reward_paise": 99_999},
            {"destination_id": "DST-000000000000"},
        ):
            response = await env.api.post(
                "/v1/orders",
                buyer,
                {"listing_id": listing, "payment_route": "UPI", **extra},
            )
            assert response.status_code == 422, (extra, response.text)
        buyer_id = await user_id(db_urls, buyer.public_id)
        assert (
            await scalar(
                env, "SELECT count(*) FROM core.orders WHERE buyer_user_id = :u", {"u": buyer_id}
            )
            == 0
        )


async def test_order_idor_and_masking(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer = await _pair(env)
        stranger = await env.member("stranger1")
        listing = await listing_for_sale(env, seller)
        order_id = (await create_order(env, buyer, listing))["order_id"]
        for path in (
            f"/v1/orders/{order_id}",
            f"/v1/orders/{order_id}/verification-status",
            f"/v1/transaction-verification/{order_id}",
        ):
            assert (await env.api.get(path, stranger)).status_code == 404
        cancel = await env.api.cancel(stranger, order_id)
        assert cancel.status_code == 404
        seller_view = (await env.api.get(f"/v1/orders/{order_id}", seller)).json()["data"]
        assert seller_view["role"] == "SELLER"
        assert seller_view["instruction"]["upi_vpa"] is None  # masked for the seller
        assert seller_view["instruction"]["upi_vpa_masked"]
        assert seller_view["purchase_reward"] is None
        assert seller_view["seller_bonus"]["amount_paise"] == 500
        listed = (await env.api.get("/v1/orders?role=BUYER", stranger)).json()["data"]
        assert listed["items"] == []


async def test_two_buyers_racing_for_one_listing(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("racesel")
        buyers = [await env.member(f"racer{n}") for n in range(4)]
        listing = await listing_for_sale(env, seller)
        responses = await asyncio.gather(*(env.api.order(b, listing) for b in buyers))
        codes = sorted(r.status_code for r in responses)
        assert codes.count(201) == 1, [r.text for r in responses]
        assert all(code == 409 for code in codes if code != 201)
        assert (
            await scalar(
                env,
                "SELECT count(*) FROM core.orders WHERE listing_id = "
                "(SELECT id FROM core.listings WHERE public_id = :p)",
                {"p": listing},
            )
            == 1
        )


async def test_the_seller_cannot_buy_their_own_listing_and_routes_must_exist(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer = await _pair(env)
        listing = await listing_for_sale(env, seller)
        own = await env.api.order(seller, listing)
        assert own.status_code == 409
        bank = await env.api.order(buyer, listing, "BANK")
        assert bank.status_code == 409
        assert bank.json()["error"]["code"] == "PAYMENT_ROUTE_UNAVAILABLE"
        detail = (await env.api.get(f"/v1/listings/{listing}", buyer)).json()["data"]
        assert detail["payment_routes"] == ["UPI"]


async def test_orders_fail_closed_if_the_external_provider_flag_is_switched_on(
    db_urls: DbUrls,
) -> None:
    from strading.runtime_config.service import EXTERNAL_PAYMENT_FLAG, set_flag  # noqa: PLC0415
    from tests.integration.listing_helpers import ADMIN_ACTOR  # noqa: PLC0415

    async with p6_env(db_urls) as env:
        seller, buyer = await _pair(env)
        listing = await listing_for_sale(env, seller)
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            await set_flag(
                session,
                key=EXTERNAL_PAYMENT_FLAG,
                value=True,
                actor=ADMIN_ACTOR,
                reason="integration test",
                environment="test",
            )
        refused = await env.api.order(buyer, listing)
        # §90: there is no provider to route to, so nothing falls back silently (D-063).
        assert refused.status_code == 503
        assert (
            await scalar(
                env, "SELECT status FROM core.listings WHERE public_id = :p", {"p": listing}
            )
            == "PUBLISHED"
        )
        buyer_id = await user_id(db_urls, buyer.public_id)
        assert (
            await scalar(
                env, "SELECT count(*) FROM core.orders WHERE buyer_user_id = :u", {"u": buyer_id}
            )
            == 0
        )


async def test_buyer_cancellation_rules(db_urls: DbUrls) -> None:
    await _keep_listing_after_cancellations(db_urls)
    async with p6_env(db_urls) as env:
        seller, buyer = await _pair(env)
        listing = await listing_for_sale(env, seller)
        for _ in range(4):
            order_id = (await create_order(env, buyer, listing))["order_id"]
            cancelled = await env.api.cancel(buyer, order_id)
            assert cancelled.status_code == 200, cancelled.text
            assert cancelled.json()["data"]["status"] == "CANCELLED"
            assert (
                await scalar(
                    env, "SELECT status FROM core.listings WHERE public_id = :p", {"p": listing}
                )
                == "PUBLISHED"
            )
        order_id = (await create_order(env, buyer, listing))["order_id"]
        fifth = await env.api.cancel(buyer, order_id)
        assert fifth.status_code == 429  # §17: no more than 4 per hour
        assert fifth.json()["error"]["code"] == "CANCEL_LIMIT_REACHED"
        # The seller cannot cancel; staff can, and a staff cancellation never counts (D-059).
        assert (await env.api.cancel(seller, order_id)).status_code == 403
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            await review.cancel_order(
                session,
                SUPER,
                order_public_id=order_id,
                reason_code="STAFF_DECISION",
                reason="Customer support request",
            )
        buyer_id = await user_id(db_urls, buyer.public_id)
        counted = await scalar(
            env,
            "SELECT count(*) FROM core.order_cancellations WHERE buyer_user_id = :u "
            "AND actor_type = 'BUYER'",
            {"u": buyer_id},
        )
        assert counted == 4


async def test_cancellation_is_refused_after_the_buyers_evidence(db_urls: DbUrls) -> None:
    from tests.integration.order_helpers import submit_evidence  # noqa: PLC0415

    async with p6_env(db_urls) as env:
        seller, buyer = await _pair(env)
        listing = await listing_for_sale(env, seller)
        order_id = (await create_order(env, buyer, listing))["order_id"]
        await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=PRICE)
        refused = await env.api.cancel(buyer, order_id)
        assert refused.status_code == 409  # D-055 item b: staff handling only


async def test_a_destination_three_buyers_report_is_paused_and_orders_move_on(
    db_urls: DbUrls,
) -> None:
    await _keep_listing_after_cancellations(db_urls)
    async with p6_env(db_urls) as env:
        seller = await env.member("healthsel")
        first = await upi_destination(env, seller, "first.upi@okaxis")
        second = await upi_destination(env, seller, "second.upi@okaxis")
        listing = await listing_for_sale(env, seller, destinations=[first, second])
        for n in range(3):
            buyer = await env.member(f"reporter{n}")
            order = await create_order(env, buyer, listing)
            assert order["instruction"]["upi_vpa"] == "first.upi@okaxis"
            cancelled = await env.api.cancel(buyer, order["order_id"], "DESTINATION_NOT_WORKING")
            assert cancelled.status_code == 200, cancelled.text
        status = await scalar(
            env, "SELECT status FROM core.payout_destinations WHERE public_id = :p", {"p": first}
        )
        assert status == "UNAVAILABLE"  # D-062 item 3
        buyer = await env.member("afterpause")
        order = await create_order(env, buyer, listing)
        assert order["instruction"]["upi_vpa"] == "second.upi@okaxis"  # another destination
        # The seller re-activates with step-up; the count restarts.
        await env.api.step_up(seller)
        reactivated = await env.api.post(f"/v1/payment-destinations/{first}/reactivate", seller)
        assert reactivated.status_code == 200, reactivated.text
        assert reactivated.json()["data"]["status"] == "ACTIVE"


async def test_no_healthy_destination_means_no_order(db_urls: DbUrls) -> None:
    await _keep_listing_after_cancellations(db_urls)
    async with p6_env(db_urls) as env:
        seller = await env.member("onlyone")
        only = await upi_destination(env, seller, "only.upi@okaxis")
        listing = await listing_for_sale(env, seller, destinations=[only])
        for n in range(3):
            buyer = await env.member(f"rep{n}x")
            order = await create_order(env, buyer, listing)
            await env.api.cancel(buyer, order["order_id"], "DESTINATION_NOT_WORKING")
        late = await env.member("toolate")
        refused = await env.api.order(late, listing)
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "PAYMENT_ROUTE_UNAVAILABLE"


async def _remove(env: P6Env, seller: Account, destination: str) -> Any:
    await env.api.step_up(seller)
    return await env.api.client.delete(
        f"/v1/payment-destinations/{destination}",
        headers={**bearer(seller.access_token), **INTEGRITY, **idem()},
    )


async def test_a_destination_an_open_order_uses_cannot_be_removed(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer = await _pair(env)
        destination = await upi_destination(env, seller, "frozen.upi@okaxis")
        listing = await listing_for_sale(env, seller, destinations=[destination])
        order_id = (await create_order(env, buyer, listing))["order_id"]
        refused = await _remove(env, seller, destination)
        # D-064 item 2e: refused while the open order's frozen instruction uses it.
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "DESTINATION_IN_USE"
        view = (await env.api.get(f"/v1/orders/{order_id}", buyer)).json()["data"]
        assert view["instruction"]["upi_vpa"] == "frozen.upi@okaxis"  # §13: never silently changed
        assert (
            await scalar(
                env,
                "SELECT status FROM core.payout_destinations WHERE public_id = :d",
                {"d": destination},
            )
            == "ACTIVE"
        )
        # Once the order has ended, the destination may go; the ended order keeps its snapshot.
        assert (await env.api.cancel(buyer, order_id)).status_code == 200
        removed = await _remove(env, seller, destination)
        assert removed.status_code == 200, removed.text
        assert removed.json()["data"]["status"] == "REMOVED"
        view = (await env.api.get(f"/v1/orders/{order_id}", buyer)).json()["data"]
        assert view["status"] == "CANCELLED"


async def test_the_database_refuses_removing_a_destination_in_use(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer = await _pair(env)
        destination = await upi_destination(env, seller, "guarded.upi@okaxis")
        listing = await listing_for_sale(env, seller, destinations=[destination])
        await create_order(env, buyer, listing)
        # The consumer API role (which may update the status) and the admin role both hit the
        # guard: it is enforced for every role, not only in the service.
        for url in (db_urls.app, db_urls.admin):
            await expect_sqlstate(
                url,
                f"UPDATE core.payout_destinations SET status = 'REMOVED' "
                f"WHERE public_id = '{destination}'",
                CHECK_VIOLATION,
            )


async def test_removal_racing_order_creation_never_strands_an_order(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        outcomes: set[tuple[int, int]] = set()
        for n in range(4):
            seller = await env.member(f"racesel{n}")
            buyer = await env.member(f"racebuy{n}")
            destination = await upi_destination(env, seller, f"race{n}.upi@okaxis")
            listing = await listing_for_sale(env, seller, destinations=[destination])
            await env.api.step_up(seller)
            order, removal = await asyncio.gather(
                env.api.order(buyer, listing),
                env.api.client.delete(
                    f"/v1/payment-destinations/{destination}",
                    headers={**bearer(seller.access_token), **INTEGRITY, **idem()},
                ),
            )
            pair = (order.status_code, removal.status_code)
            # Exactly one wins: the order froze the destination (and the removal is refused),
            # or the removal came first (and no order is created on a removed destination).
            assert pair in {(201, 409), (409, 200)}, (pair, order.text, removal.text)
            outcomes.add(pair)
        stranded = await execute(
            db_urls.migrator,
            "SELECT o.public_id FROM core.orders o "
            "JOIN core.manual_payment_instructions i ON i.order_id = o.id "
            "JOIN core.payout_destinations d ON d.id = i.destination_id "
            "WHERE d.status = 'REMOVED' AND o.status IN ('AWAITING_BUYER_EVIDENCE', "
            "'AWAITING_SELLER_EVIDENCE', 'VERIFYING', 'UNDER_REVIEW', 'FROZEN')",
        )
        assert stranded == []
        assert outcomes  # at least one race ran to a decision


async def test_destination_rules(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("destrules")
        # D-130: no SMS step-up, but only the seller's own authenticated session.
        anonymous = await env.api.client.post(
            "/v1/payment-destinations", json={"type": "UPI", "upi_vpa": "x.y@okaxis"}
        )
        assert anonymous.status_code == 401
        no_step_up = await env.api.post(
            "/v1/payment-destinations", seller, {"type": "UPI", "upi_vpa": "a.b@okaxis"}
        )
        assert no_step_up.status_code == 201, no_step_up.text
        bank = await env.api.destination(
            seller,
            {
                "type": "BANK",
                "beneficiary_name": "Rahul Sharma",
                "account_number": "123456789012",
                "ifsc": "HDFC0001234",
            },
        )
        assert bank.status_code == 201, bank.text
        data = bank.json()["data"]
        assert data["account_last4"] == "9012"
        # D-155: the seller sees their own destination in full, and may name it.
        assert data["account_number"] == "123456789012"
        assert data["label"] is None
        renamed = await env.api.patch(
            f"/v1/payment-destinations/{data['destination_id']}", seller, {"label": " SBI account "}
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["data"]["label"] == "SBI account"
        stranger = await env.member("destination_stranger")
        foreign = await env.api.patch(
            f"/v1/payment-destinations/{data['destination_id']}", stranger, {"label": "Mine"}
        )
        assert foreign.status_code in {403, 404}
        upi = (await env.api.get("/v1/payment-destinations", seller)).json()["data"]["items"][0]
        assert upi["upi_vpa"] == "a.b@okaxis"
        duplicate = await env.api.destination(
            seller,
            {
                "type": "BANK",
                "beneficiary_name": "Rahul Sharma",
                "account_number": "1234 5678 9012",
                "ifsc": "hdfc0001234",
            },
        )
        assert duplicate.status_code == 409
        bad = await env.api.destination(seller, {"type": "UPI", "upi_vpa": "not-a-vpa"})
        assert bad.status_code == 422
        for n in range(3):  # with the UPI and bank destinations above: five in all
            assert (
                await env.api.destination(seller, {"type": "UPI", "upi_vpa": f"u{n}@okaxis"})
            ).status_code == 201
        sixth = await env.api.destination(seller, {"type": "UPI", "upi_vpa": "sixth@okaxis"})
        assert sixth.status_code == 409
        assert sixth.json()["error"]["code"] == "DESTINATION_LIMIT_REACHED"
        listed = (await env.api.get("/v1/payment-destinations", seller)).json()["data"]
        assert len(listed["items"]) == 5


async def test_an_order_in_progress_keeps_the_terms_it_started_under(db_urls: DbUrls) -> None:
    """Q-040 (D-067): a newer terms version never strands an order already in progress; new
    orders need the new version (a snapshot per order, not a global loosening)."""
    from tests.integration.product_helpers import CONSENT_POLICY, publish  # noqa: PLC0415

    async with p6_env(db_urls) as env:
        seller, buyer = await _pair(env)
        listing = await listing_for_sale(env, seller, price=2000 * RUPEE)
        second = await listing_for_sale(env, seller, price=2000 * RUPEE)  # before new terms
        order = await create_order(env, buyer, listing)
        order_id = str(order["order_id"])
        started_under = await scalar(
            env,
            "SELECT consent_policy_version FROM core.orders WHERE public_id = :o",
            {"o": order_id},
        )
        current = await scalar(
            env,
            "SELECT max(version) FROM core.policy_versions "
            "WHERE policy_key = 'consent.requirements'",
        )
        assert started_under == current
        # The marketplace publishes new terms while the order is in progress.
        newer = {**CONSENT_POLICY, "documents": {"TERMS": "t-2", "PRIVACY": "p-1"}}
        await publish(db_urls, "consent.requirements", newer)
        # Both parties can still finish the order they started (evidence under version N).
        await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=2000 * RUPEE)
        await submit_evidence(env, seller, order_id, "SELLER", amount_paise=2000 * RUPEE)
        assert (await order_row(env, order_id))["status"] == "COMPLETED"
        # A newly started transaction needs version N+1.
        refused = await env.api.order(buyer, second)
        assert refused.status_code == 403
        assert refused.json()["error"]["code"] == "TERMS_NOT_ACCEPTED"
        accepted = await env.api.client.post(
            "/v1/consents",
            json={"document_type": "TERMS", "version": "t-2"},
            headers=bearer(buyer.access_token),
        )
        assert accepted.status_code == 200, accepted.text
        created = await create_order(env, buyer, second)
        assert (
            await scalar(
                env,
                "SELECT consent_policy_version FROM core.orders WHERE public_id = :o",
                {"o": created["order_id"]},
            )
            == started_under + 1
        )
