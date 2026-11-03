"""Owner decisions D-119: screenshots stay while a case or a Customer Care ticket about the order
is open, and maintenance mode refuses new business while letting running orders finish."""

from __future__ import annotations

import pytest

from strading.audit.writer import Actor
from strading.core.ids import new_public_id, uuid7
from strading.maintenance import write_allowed
from strading.payments.evidence_retention import evidence_retention_pass
from strading.runtime_config import RuntimeConfigError, set_remote_config
from strading.runtime_config.service import MAINTENANCE_KEY
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database
from tests.integration.order_helpers import (
    RUPEE,
    P6Env,
    create_order,
    listing_for_sale,
    owner_sql,
    p6_env,
    scalar,
)
from tests.integration.referral_helpers import completed_purchase
from tests.integration.test_owner_rules_d118 import RecordingStore

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

PRICE = 1000 * RUPEE
SUPER = Actor("ADMIN", "ADM-SUPER0000001")


async def _pass(db_urls: DbUrls) -> dict[str, int]:
    async with database(db_urls.admin) as db:
        return await evidence_retention_pass(db, RecordingStore())


async def _ended_long_ago(db_urls: DbUrls, order_id: str) -> None:
    await owner_sql(
        db_urls,
        "UPDATE core.orders SET completed_at = now() - interval '2 days' WHERE public_id = :o",
        {"o": order_id},
    )


async def test_an_open_ticket_about_the_order_keeps_its_screenshots(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer = await env.member("tktseller"), await env.member("tktbuyer")
        order, _ = await completed_purchase(env, seller, buyer, price=PRICE)
        opened = await env.api.post(
            "/v1/support/tickets",
            buyer,
            {
                "category": "PAYMENT",
                "subject": "About my payment",
                "message": "I want to check this order.",
                "related_order_id": order,
            },
        )
        assert opened.status_code == 201, opened.text
        await _ended_long_ago(db_urls, order)
        assert (await _pass(db_urls))["evidence_deleted"] == 0
        await owner_sql(
            db_urls,
            "UPDATE core.support_tickets SET status = 'CLOSED', closed_at = now() "
            "WHERE related_order_id = "
            "(SELECT id FROM core.orders WHERE public_id = :o)",
            {"o": order},
        )
        assert (await _pass(db_urls))["evidence_deleted"] == 2


async def test_an_open_payment_case_keeps_its_screenshots(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer = await env.member("caseseller"), await env.member("casebuyer")
        order, _ = await completed_purchase(env, seller, buyer, price=PRICE)
        await owner_sql(
            db_urls,
            "INSERT INTO core.payment_review_cases (id, public_id, order_id, priority, reasons) "
            "SELECT :id, :pid, id, 50, '[\"TEST\"]'::jsonb FROM core.orders WHERE public_id = :o",
            {"id": uuid7(), "pid": new_public_id("CASE"), "o": order},
        )
        await _ended_long_ago(db_urls, order)
        assert (await _pass(db_urls))["evidence_deleted"] == 0


async def _maintenance(db_urls: DbUrls, env: P6Env, *, active: bool, message: str) -> None:
    async with database(db_urls.admin) as admin, admin.transaction() as session:
        await set_remote_config(
            session,
            key=MAINTENANCE_KEY,
            value={"active": active, "message": message},
            actor=SUPER,
            reason="test",
        )
    env.app.state.maintenance_cache.clear()


async def test_maintenance_refuses_new_business_and_lets_running_orders_finish(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer = await env.member("mtseller"), await env.member("mtbuyer")
        listing = await listing_for_sale(env, seller)
        order_id = str((await create_order(env, buyer, listing))["order_id"])
        await _maintenance(db_urls, env, active=True, message="Back at 3 am.")

        public = (await env.api.client.get("/v1/config/public")).json()["data"]["maintenance"]
        assert (public["active"], public["message"]) == (True, "Back at 3 am.")

        refused = await env.api.order(buyer, listing)
        assert refused.status_code == 503
        assert refused.json()["error"] == {
            **refused.json()["error"],
            "code": "MAINTENANCE_MODE",
            "message": "Back at 3 am.",
        }
        assert (await env.api.get("/v1/listings", buyer)).status_code == 200  # reads stay open
        # The running order can still be paid for: its 29 minutes do not stop.
        assert (await env.api.evidence_upload(buyer, order_id)).status_code == 201

        await _maintenance(db_urls, env, active=False, message="")
        public = (await env.api.client.get("/v1/config/public")).json()["data"]["maintenance"]
        assert public["active"] is False
        assert (await env.api.get(f"/v1/orders/{order_id}", buyer)).status_code == 200
        versions = await scalar(
            env,
            "SELECT count(*) FROM core.remote_configs WHERE key = 'platform.maintenance'",
        )
        assert versions == 2  # every change is a version, nothing is overwritten


async def test_maintenance_needs_a_message_to_switch_on(db_urls: DbUrls) -> None:
    async with database(db_urls.admin) as admin, admin.transaction() as session:
        with pytest.raises(RuntimeConfigError):
            await set_remote_config(
                session,
                key=MAINTENANCE_KEY,
                value={"active": True, "message": "  "},
                actor=SUPER,
                reason="test",
            )


@pytest.mark.parametrize(
    ("method", "path", "allowed"),
    [
        ("GET", "/v1/listings", True),
        ("POST", "/v1/orders", False),
        ("POST", "/v1/listings", False),
        ("POST", "/v1/products", False),
        ("POST", "/v1/uploads", False),
        ("POST", "/v1/payment-destinations", False),
        ("POST", "/v1/auth/register", False),
        ("POST", "/v1/referral/milestones/BOX_50/claim", False),
        ("POST", "/v1/auth/refresh", True),
        ("POST", "/v1/orders/ORD-ABC/buyer-payment-evidence", True),
        ("POST", "/v1/orders/ORD-ABC/seller-payment-evidence", True),
        ("POST", "/v1/orders/ORD-ABC/cancel", True),
        ("POST", "/v1/support/tickets", True),
        ("POST", "/v1/products/PRD-ABC/report", True),
        ("POST", "/v1/products/PRD-ABC/reviews", False),
    ],
)
def test_which_writes_stay_open(method: str, path: str, allowed: bool) -> None:
    assert write_allowed(method, path) is allowed
