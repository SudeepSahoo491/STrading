"""P10 admin operations end to end on real PostgreSQL: the two capacity mechanisms through the
admin API with the user's Balance Record (D-084), the reward configuration (D-085), payment
review decisions, freezes, refunds, Customer Care and the Message Box, audit, configuration and
system health. The P6–P9 semantics are unchanged; these tests drive them through ``/v1/admin``.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

import pytest

from strading.core.ids import new_public_id
from strading.listings import capacity
from tests.integration.admin_helpers import AdminClient, AdminEnv, Credentials, super_admin
from tests.integration.auth_helpers import Account
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute
from tests.integration.order_helpers import (
    RUPEE,
    P6Env,
    create_order,
    fund_capacity,
    listing_for_sale,
    order_row,
)
from tests.integration.p8_helpers import uid_of, under_review
from tests.integration.p9_helpers import (
    PRICE,
    one,
    open_ticket,
    p9_env,
    process_upload,
    purchase,
    upload_id,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@asynccontextmanager
async def both(
    db_urls: DbUrls,
) -> AsyncIterator[tuple[P6Env, AdminEnv, AdminClient, Credentials]]:
    async with p9_env(db_urls) as consumer, super_admin(db_urls) as (env, boss, creds):
        # One phone vault for both services, as in a real deployment (same keys).
        env.app.state.staff_services.vault = consumer.app.state.auth_services.vault
        env.app.state.payment_vault = consumer.app.state.payment_vault
        yield consumer, env, boss, creds


def _key() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


async def _record(consumer: P6Env, account: Account, query: str) -> dict[str, Any]:
    response = await consumer.api.get(f"/v1/balance-record?{query}", account)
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


async def _effective(db_urls: DbUrls, user_id: uuid.UUID) -> int:
    async with database(db_urls.app) as db, db.transaction() as session:
        return await capacity.pooled_total(session, user_id)


async def _adjust(boss: AdminClient, user: Account, kind: str, amount: int) -> dict[str, Any]:
    data: dict[str, Any] = await boss.ok(
        "post",
        "/v1/admin/adjustments",
        {
            "user_id": user.public_id,
            "kind": kind,
            "amount_paise": amount,
            "case_id": new_public_id("TKT"),
            "reason": "Verified support case",
        },
        status=201,
        headers=_key(),
    )
    return data


# ---- Method 1 (D-084) ---------------------------------------------------------------------------
async def test_method_1_through_the_admin_api_reconstructs_the_owner_example(
    db_urls: DbUrls,
) -> None:
    async with both(db_urls) as (consumer, _env, boss, creds):
        user = await consumer.member("method1")
        await _adjust(boss, user, "SET_TO_TARGET", 5000 * RUPEE)
        for amount in (-299 * RUPEE, 1000 * RUPEE, -889 * RUPEE):
            created = await _adjust(boss, user, "DELTA", amount)
        assert created["recorded_total"]["amount_paise"] == 4812 * RUPEE
        # The user's Balance Record shows each event with the remaining selling capacity.
        expense = await _record(consumer, user, "side=EXPENSE&category=SYSTEM")
        assert _rows(expense) == [
            ("CAPACITY_CORRECTION", -889 * RUPEE, 4812 * RUPEE),
            ("CAPACITY_CORRECTION", -299 * RUPEE, 4701 * RUPEE),
        ]
        income = await _record(consumer, user, "side=INCOME&category=SYSTEM")
        assert _rows(income) == [
            ("CAPACITY_CORRECTION", 1000 * RUPEE, 5701 * RUPEE),
            ("CAPACITY_CORRECTION", 5000 * RUPEE, 5000 * RUPEE),
        ]
        # The admin sees the same record for the user, and the history one row per adjustment.
        admin_view = await boss.ok(
            "get", f"/v1/admin/users/{user.public_id}/balance-record?side=EXPENSE&category=SYSTEM"
        )
        assert admin_view["items"] == expense["items"]
        history = await boss.ok("get", f"/v1/admin/adjustments?user_id={user.public_id}")
        assert [
            (row["kind"], row["new_derived"]["capacity_total_paise"]) for row in history["items"]
        ] == [
            ("DELTA", 4812 * RUPEE),
            ("DELTA", 5701 * RUPEE),
            ("DELTA", 4701 * RUPEE),
            ("SET_TO_TARGET", 5000 * RUPEE),
        ]
        # Hiding one removes it from the normal admin view only; the user still sees it.
        hidden_id = history["items"][0]["adjustment_id"]
        await boss.ok(
            "post", f"/v1/admin/adjustments/{hidden_id}/hide", {"reason": "Duplicate view"}
        )
        again = await boss.post(f"/v1/admin/adjustments/{hidden_id}/hide", {"reason": "Twice"})
        assert again.status_code == 409
        visible = await boss.ok("get", f"/v1/admin/adjustments?user_id={user.public_id}")
        assert hidden_id not in [row["adjustment_id"] for row in visible["items"]]
        everything = await boss.ok(
            "get", f"/v1/admin/adjustments?user_id={user.public_id}&include_hidden=true"
        )
        assert everything["items"][0]["hidden"] is True
        assert _rows(await _record(consumer, user, "side=EXPENSE&category=SYSTEM"))[0][1] == (
            -889 * RUPEE
        )
        await boss.ok(
            "post", f"/v1/admin/adjustments/{hidden_id}/unhide", {"reason": "Restore view"}
        )
        detail = await boss.ok("get", f"/v1/admin/users/{user.public_id}")
        assert detail["capacity"]["recorded_total"]["amount_paise"] == 4812 * RUPEE
        assert creds.username
    rows = await execute(
        db_urls.migrator,
        "SELECT action FROM audit.adjustment_visibility_events ORDER BY seq",
    )
    assert [row[0] for row in rows] == ["HIDE", "UNHIDE"]


async def test_concurrent_method_1_adjustments_serialize(db_urls: DbUrls) -> None:
    import asyncio  # noqa: PLC0415 - local to the race test

    async with both(db_urls) as (consumer, env, boss, _creds):
        user = await consumer.member("racer")
        async with env.client() as second:
            second.http.cookies = boss.http.cookies
            second.csrf = boss.csrf
            results = await asyncio.gather(
                *(_adjust(c, user, "DELTA", 100 * RUPEE) for c in (boss, second, boss, second))
            )
        assert sorted(r["recorded_total"]["amount_paise"] for r in results) == [
            100 * RUPEE,
            200 * RUPEE,
            300 * RUPEE,
            400 * RUPEE,
        ]


# ---- Method 2 (D-084) ---------------------------------------------------------------------------
async def test_method_2_changes_real_capacity_but_no_history(db_urls: DbUrls) -> None:
    async with both(db_urls) as (consumer, _env, boss, _creds):
        user = await consumer.member("method2")
        user_id = await uid_of(consumer, user)
        await fund_capacity(consumer, user, 5000 * RUPEE)
        before = {s: await _record(consumer, user, f"side={s}") for s in ("INCOME", "EXPENSE")}
        history_before = await boss.ok("get", f"/v1/admin/adjustments?user_id={user.public_id}")
        key = _key()
        created = await boss.ok(
            "post",
            "/v1/admin/private-overrides",
            {"user_id": user.public_id, "amount_paise": 999 * RUPEE, "reason": "Selected"},
            status=201,
            headers=key,
        )
        assert created["new_total"]["amount_paise"] - created["previous_total"]["amount_paise"] == (
            999 * RUPEE
        )
        replay = await boss.ok(
            "post",
            "/v1/admin/private-overrides",
            {"user_id": user.public_id, "amount_paise": 999 * RUPEE, "reason": "Selected"},
            status=201,
            headers=key,
        )
        assert replay["replayed"] is True
        assert replay["override_id"] == created["override_id"]
        negative = await boss.ok(
            "post",
            "/v1/admin/private-overrides",
            {"user_id": user.public_id, "amount_paise": -777 * RUPEE, "reason": "Selected"},
            status=201,
            headers=_key(),
        )
        # Never SET_TO_TARGET: the request has no such field.
        refused = await boss.post(
            "/v1/admin/private-overrides",
            {"user_id": user.public_id, "amount_paise": 1, "reason": "x", "kind": "SET_TO_TARGET"},
            headers=_key(),
        )
        assert refused.status_code == 422
        missing_key = await boss.post(
            "/v1/admin/private-overrides",
            {"user_id": user.public_id, "amount_paise": 1, "reason": "x"},
        )
        assert missing_key.status_code == 422
        # The real selling capacity moved: 5,000 + 999 - 777 = 5,222.
        assert await _effective(db_urls, user_id) == 5222 * RUPEE
        private = await boss.ok(
            "get", f"/v1/admin/private-overrides/users/{user.public_id}/capacity"
        )
        assert private["effective_total"]["amount_paise"] == 5222 * RUPEE
        assert private["recorded_total"]["amount_paise"] == 5000 * RUPEE
        # Nowhere else: not in the user's Balance Record, the admin history or the user detail.
        after = {s: await _record(consumer, user, f"side={s}") for s in ("INCOME", "EXPENSE")}
        assert after == before
        assert (
            await boss.ok("get", f"/v1/admin/adjustments?user_id={user.public_id}")
        ) == history_before
        detail = await boss.ok("get", f"/v1/admin/users/{user.public_id}")
        assert detail["capacity"]["recorded_total"]["amount_paise"] == 5000 * RUPEE
        # Hide/unhide changes the list only; revoke/reinstate changes the effect.
        oid = negative["override_id"]
        hide = await boss.ok(
            "post", f"/v1/admin/private-overrides/{oid}/hide", {"reason": "Tidy"}, headers=_key()
        )
        assert hide == {
            "override_id": oid,
            "action": "HIDE",
            "hidden": True,
            "active": True,
            "replayed": False,
        }
        listed = await boss.ok("get", "/v1/admin/private-overrides")
        assert oid not in [item["override_id"] for item in listed["items"]]
        hidden_too = await boss.ok("get", "/v1/admin/private-overrides?include_hidden=true")
        assert oid in [item["override_id"] for item in hidden_too["items"]]
        await boss.ok(
            "post",
            f"/v1/admin/private-overrides/{oid}/revoke",
            {"reason": "Undo the decrease"},
            headers=_key(),
        )
        assert await _effective(db_urls, user_id) == 5999 * RUPEE
        await boss.ok(
            "post",
            f"/v1/admin/private-overrides/{oid}/reinstate",
            {"reason": "Apply again"},
            headers=_key(),
        )
        assert await _effective(db_urls, user_id) == 5222 * RUPEE
        actions = await boss.ok("get", f"/v1/admin/private-overrides/{oid}/actions")
        assert [a["action"] for a in actions["items"]] == ["HIDE", "REVOKE", "REINSTATE"]
        chain = await boss.ok("get", "/v1/admin/private-overrides/verify")
        assert chain["ok"] is True
    # The security evidence can never be deleted or rewritten, not even by the staff role.
    for statement in (
        "DELETE FROM ledger.capacity_overrides",
        "DELETE FROM audit.capacity_override_audit",
        "UPDATE audit.capacity_override_actions SET reason = 'x'",
    ):
        with pytest.raises(Exception):  # noqa: B017, PT011 - refused
            await execute(db_urls.staff, statement)
    assert await one(db_urls, "SELECT count(*) FROM ledger.capacity_overrides") == 2


# ---- reward configuration (D-085) ---------------------------------------------------------------
async def test_global_reward_rate_versions_and_snapshots(db_urls: DbUrls) -> None:
    async with both(db_urls) as (consumer, env, boss, _creds):
        seller = await consumer.member("rwseller")
        buyer = await consumer.member("rwbuyer")
        listing = await listing_for_sale(consumer, seller)
        before = await create_order(consumer, buyer, listing)
        policy = await boss.ok("get", "/v1/admin/reward-policy")
        assert policy["versions"][0]["params"]["purchase_rate_bps"] == 620
        assert policy["fixed_policies"]["referrals.commission"]["rate_bps"] == 50
        assert policy["fixed_policies"]["marketplace.fee"]["platform_fee_bps"] == 0
        body = {
            "purchase_rate_bps": 500,
            "purchase_fixed_paise": 300,
            "effective_from": env.clock.now.isoformat(),
            "reason": "Owner's new global rate",
        }
        backdated = await boss.post(
            "/v1/admin/reward-policy",
            {**body, "effective_from": (env.clock.now - timedelta(days=1)).isoformat()},
            headers=_key(),
        )
        assert backdated.status_code == 422
        no_reason = await boss.post(
            "/v1/admin/reward-policy", {**body, "reason": ""}, headers=_key()
        )
        assert no_reason.status_code == 422
        published = await boss.ok(
            "post", "/v1/admin/reward-policy", body, status=201, headers=_key()
        )
        assert published["version"] == 2
        # The earlier order keeps its snapshot; a new order takes the new version.
        snapshot_before = await one(
            db_urls,
            "SELECT reward_config_snapshot FROM core.orders WHERE public_id = :p",
            {"p": before["order_id"]},
        )
        assert snapshot_before["purchase_rate_bps"] == 620
        other_seller = await consumer.member("rwseller2")
        after = await create_order(
            consumer,
            await consumer.member("rwbuyer2"),
            await listing_for_sale(consumer, other_seller),
        )
        snapshot_after = await one(
            db_urls,
            "SELECT reward_config_snapshot FROM core.orders WHERE public_id = :p",
            {"p": after["order_id"]},
        )
        assert (snapshot_after["purchase_rate_bps"], snapshot_after["purchase_fixed_paise"]) == (
            500,
            300,
        )
        assert snapshot_after["seller_evidence_reward_paise"] == 500  # the ₹5 stays
        # The commission and the fee are not editable from the panel.
        for key in ("referrals.commission", "marketplace.fee", "rewards.config"):
            refused = await boss.post(
                "/v1/admin/config",
                {"key": key, "value": {"rate_bps": 100}, "reason": "Try"},
                headers=_key(),
            )
            assert refused.status_code == 422, key
    audit = await execute(
        db_urls.migrator,
        "SELECT before_snapshot, after_snapshot FROM audit.audit_logs "
        "WHERE action = 'reward_policy.changed'",
    )
    assert audit[0][0]["purchase_rate_bps"] == 620
    assert audit[0][1]["purchase_rate_bps"] == 500


async def test_reward_overrides_never_exceed_the_global_maximum(db_urls: DbUrls) -> None:
    async with both(db_urls) as (consumer, env, boss, _creds):
        seller = await consumer.member("ovseller")
        listing = await listing_for_sale(consumer, seller)
        base = {"target_type": "LISTING", "target_id": listing, "reason": "Report case"}
        for rate, fixed in ((621, 500), (620, 501), (10_000, 0)):
            above = await boss.post(
                "/v1/admin/reward-overrides",
                {**base, "rate_bps": rate, "fixed_paise": fixed},
                headers=_key(),
            )
            assert above.status_code == 409, (rate, fixed)
        created = await boss.ok(
            "post",
            "/v1/admin/reward-overrides",
            {**base, "rate_bps": 600, "fixed_paise": 500},
            status=201,
            headers=_key(),
        )
        # The global rate is lowered below the override: new orders take the lower values.
        await boss.ok(
            "post",
            "/v1/admin/reward-policy",
            {
                "purchase_rate_bps": 400,
                "purchase_fixed_paise": 200,
                "effective_from": env.clock.now.isoformat(),
                "reason": "Lower the global rate",
            },
            status=201,
            headers=_key(),
        )
        order = await create_order(consumer, await consumer.member("ovbuyer"), listing)
        snapshot = await one(
            db_urls,
            "SELECT reward_config_snapshot FROM core.orders WHERE public_id = :p",
            {"p": order["order_id"]},
        )
        assert (snapshot["purchase_rate_bps"], snapshot["purchase_fixed_paise"]) == (400, 200)
        listed = await boss.ok("get", "/v1/admin/reward-overrides")
        assert listed["items"][0]["override_id"] == created["override_id"]
        await boss.ok(
            "post",
            f"/v1/admin/reward-overrides/{created['override_id']}/revoke",
            {"reason": "Ended"},
            headers=_key(),
        )
        assert (await boss.ok("get", "/v1/admin/reward-overrides"))["items"][0]["revoked"] is True
    # The database refuses an override above the policy in force, whoever writes it.
    with pytest.raises(Exception):  # noqa: B017, PT011 - the ceiling trigger
        await execute(
            db_urls.migrator,
            "INSERT INTO core.reward_overrides (id, default_rate_bps, override_rate_bps, "
            "fixed_component_paise, reason, admin_id, starts_at, target_listing_id) "
            "SELECT gen_random_uuid(), 400, 900, 0, 'x', 'STF-X', now(), id FROM core.listings "
            "LIMIT 1",
        )


# ---- payments (D-055 to D-080) -----------------------------------------------------------------
async def test_payment_review_decisions_through_the_admin_api(db_urls: DbUrls) -> None:
    async with both(db_urls) as (consumer, _env, boss, _creds):
        buyer = await consumer.member("paybuyer")
        order_id = await under_review(consumer, buyer)
        queue = await boss.ok("get", "/v1/admin/verification")
        case = next(item for item in queue["items"] if item["order_id"] == order_id)
        detail = await boss.ok("get", f"/v1/admin/payment-review-cases/{case['case_id']}")
        roles = {e["role"] for e in detail["order"]["evidence"]}
        assert roles == {"BUYER", "SELLER"}
        assert all(e["ocr"] is not None for e in detail["order"]["evidence"])
        # D-121: what the buyer was told to pay, masked, and IDs that open their records.
        instruction = detail["order"]["payment_instruction"]
        assert instruction["destination_id"].startswith("DST-")
        # D-123: SUPER_ADMIN sees the full UPI ID or account number, and the view is audited.
        full = instruction["upi_vpa"] or instruction["account_number"]
        assert full
        assert "***" not in full
        assert detail["order"]["product_id"].startswith("PRD-")
        assert detail["order"]["listing_id"].startswith("LST-")
        # Never below the order amount (D-058 item e, D-080 item 7).
        key = _key()
        low = await boss.post(
            f"/v1/admin/payment-review-cases/{case['case_id']}/decision",
            {"decision": "VERIFY", "amount_received_paise": PRICE - 1, "reason": "Short"},
            headers=key,
        )
        assert low.status_code in {409, 422}
        assert (await order_row(consumer, order_id))["status"] == "UNDER_REVIEW"
        key = _key()
        verified = await boss.ok(
            "post",
            f"/v1/admin/payment-review-cases/{case['case_id']}/decision",
            {"decision": "VERIFY", "amount_received_paise": PRICE, "reason": "Bank checked"},
            headers=key,
        )
        assert verified["order_status"] == "COMPLETED"
        replay = await boss.post(
            f"/v1/admin/payment-review-cases/{case['case_id']}/decision",
            {"decision": "VERIFY", "amount_received_paise": PRICE, "reason": "Bank checked"},
            headers=key,
        )
        assert replay.headers.get("idempotent-replayed") == "true"
        reused = await boss.post(
            f"/v1/admin/payment-review-cases/{case['case_id']}/decision",
            {"decision": "REJECT", "reason": "Different"},
            headers=key,
        )
        assert reused.status_code == 422
        # A second order is rejected; its listing is released (D-055).
        other = await under_review(consumer, await consumer.member("paybuyer2"))
        other_case = next(
            item
            for item in (await boss.ok("get", "/v1/admin/verification?status=OPEN"))["items"]
            if item["order_id"] == other
        )
        rejected = await boss.ok(
            "post",
            f"/v1/admin/payment-review-cases/{other_case['case_id']}/decision",
            {"decision": "REJECT", "reason": "Evidence does not match"},
            headers=_key(),
        )
        assert rejected["order_status"] == "REJECTED"
        await _order_views(consumer, boss, buyer, order_id, other)
        order = await boss.ok("get", f"/v1/admin/orders/{order_id}")
        assert order["payment"]["amount_received"]["amount_paise"] == PRICE
    count = await one(
        db_urls, "SELECT count(*) FROM core.payments WHERE verified_by_staff_id LIKE 'STF-%'"
    )
    assert count == 1
    viewed = await one(
        db_urls, "SELECT count(*) FROM audit.audit_logs WHERE action = 'payment_details.viewed'"
    )
    assert viewed >= 1


async def _order_views(
    consumer: P6Env, boss: AdminClient, buyer: Account, order_id: str, other: str
) -> None:
    # D-122: a locked order that did not succeed is marked and listed apart; one order is
    # found by its ID, with the listing item the buyer saw.
    failed = await boss.ok("get", "/v1/admin/orders?attention=true")
    assert [x["order_id"] for x in failed["items"]] == [other]
    assert failed["items"][0]["needs_attention"] is True
    rest = await boss.ok("get", "/v1/admin/orders?attention=false")
    assert other not in [x["order_id"] for x in rest["items"]]
    found = await boss.ok("get", f"/v1/admin/orders?order_id={other}")
    assert [x["order_id"] for x in found["items"]] == [other]
    # D-122 item 1: the buyer's help ticket points to the order with both parties' evidence.
    ticket = await open_ticket(consumer, buyer, related_order_id=order_id)
    shown = await boss.ok("get", f"/v1/admin/support/tickets/{ticket['ticket_id']}")
    assert shown["related_order_id"] == order_id
    detail_other = await boss.ok("get", f"/v1/admin/orders/{other}")
    assert detail_other["item"]["listing_id"].startswith("LST-")
    assert detail_other["item"]["title"]
    assert detail_other["item"]["price"]["amount_paise"] == PRICE


async def test_freezes_are_reversible(db_urls: DbUrls) -> None:
    async with both(db_urls) as (consumer, _env, boss, _creds):
        user = await consumer.member("freezeme")

        async def act(action: str) -> dict[str, Any]:
            data: dict[str, Any] = await boss.ok(
                "post",
                "/v1/admin/freezes",
                {
                    "subject_type": "USER",
                    "subject_id": user.public_id,
                    "action": action,
                    "reason": "Support case",
                },
                headers=_key(),
            )
            return data

        assert (await act("FREEZE"))["status"] == "FROZEN"
        assert (await act("UNFREEZE"))["status"] == "ACTIVE"
        assert (await act("BLOCK"))["status"] == "BLOCKED"
        assert (await act("UNBLOCK"))["status"] == "ACTIVE"
        wrong = await boss.post(
            "/v1/admin/freezes",
            {
                "subject_type": "LISTING",
                "subject_id": "LST-AAAAAAAAAAAA",
                "action": "BLOCK",
                "reason": "x",
            },
            headers=_key(),
        )
        assert wrong.status_code == 422


# ---- refunds (D-078) -----------------------------------------------------------------------------
async def test_refund_case_with_seller_default_and_obligation(db_urls: DbUrls) -> None:
    async with both(db_urls) as (consumer, _env, boss, _creds):
        seller, buyer, order_id, _ = await purchase(consumer)
        ticket = await open_ticket(consumer, buyer, category="PAYMENT", related_order_id=order_id)
        opened = await boss.ok(
            "post",
            "/v1/admin/refunds",
            {"ticket_id": ticket["ticket_id"], "order_id": order_id, "reason": "Charged twice"},
            status=201,
            headers=_key(),
        )
        refund_id = opened["refund_id"]
        held = await boss.ok(
            "post",
            f"/v1/admin/refunds/{refund_id}/hold",
            {"amount_paise": 500 * RUPEE, "reason": "Hold the seller-side amount"},
            headers=_key(),
        )
        assert held["holds"][0]["status"]
        await boss.ok(
            "post",
            f"/v1/admin/refunds/{refund_id}/instruct",
            {"amount_paise": 500 * RUPEE, "reason": "Refund the duplicate"},
            headers=_key(),
        )
        defaulted = await boss.ok(
            "post",
            f"/v1/admin/refunds/{refund_id}/seller-default",
            {"reason": "Seller did not refund"},
            headers=_key(),
        )
        assert defaulted["status"]
        obligations = await boss.ok(
            "get", f"/v1/admin/refund-obligations?user_id={seller.public_id}"
        )
        assert obligations["balance"]["amount_paise"] == -500 * RUPEE  # owed (P9 convention)
        settled = await boss.ok(
            "post",
            "/v1/admin/refund-obligations/settle",
            {"user_id": seller.public_id, "amount_paise": 500 * RUPEE, "reason": "Paid"},
            headers=_key(),
        )
        assert settled["entry_id"]
        after = await boss.ok("get", f"/v1/admin/refund-obligations?user_id={seller.public_id}")
        assert after["balance"]["amount_paise"] == 0
        detail = await boss.ok("get", f"/v1/admin/refunds/{refund_id}")
        assert detail["events"]


# ---- Customer Care, Message Box, users ---------------------------------------------------------
async def test_support_alerts_broadcasts_and_user_actions(db_urls: DbUrls) -> None:
    async with both(db_urls) as (consumer, _env, boss, _creds):
        user = await consumer.member("helpme")
        ticket = await open_ticket(consumer, user, category="ACCOUNT")
        queue = await boss.ok("get", "/v1/admin/support?status=OPEN")
        assert ticket["ticket_id"] in [t["ticket_id"] for t in queue["items"]]
        replied = await boss.ok(
            "post",
            f"/v1/admin/support/tickets/{ticket['ticket_id']}/messages",
            {"body": "We are checking."},
            status=201,
        )
        staff_message = next(m for m in replied["messages"] if m["author_type"] == "STAFF")
        edited = await boss.ok(
            "patch",
            f"/v1/admin/support/tickets/{ticket['ticket_id']}/messages/{staff_message['message_id']}",
            {"body": "We are checking it now.", "reason": "Clarify"},
        )
        revisions = next(
            m for m in edited["messages"] if m["message_id"] == staff_message["message_id"]
        )["revisions"]
        assert len(revisions) == 2  # the original is kept (D-010)
        alert = await boss.ok(
            "post",
            "/v1/admin/alerts",
            {"user_id": user.public_id, "template_code": "ACCOUNT_NOTICE", "reason": "FYI"},
            status=201,
        )
        markup = await boss.post(
            "/v1/admin/alerts",
            {
                "user_id": user.public_id,
                "template_code": "GENERAL_NOTICE",
                "params": {"note": "<script>alert(1)</script>", "html": "<b>x</b>"},
                "reason": "XSS attempt",
            },
        )
        assert markup.status_code in {409, 422}  # never free-form markup
        revised = await boss.ok(
            "patch",
            f"/v1/admin/alerts/{alert['alert_id']}",
            {"params": {"note": "Updated"}, "reason": "Add a note"},
        )
        assert len(revised["revisions"]) >= 1
        broadcast = await boss.ok(
            "post",
            "/v1/admin/broadcasts",
            {
                "template_code": "ANNOUNCEMENT",
                "title": "Scheduled maintenance",
                "body": "Short maintenance tonight.",
                "reason": "Ops",
                "user_ids": [user.public_id],
            },
            status=201,
        )
        assert broadcast["recipient_count"] == 1
        # Phone reveal is explicit, step-up and audited; lists show the last four digits.
        listed = await boss.ok("get", f"/v1/admin/users?q={user.username}")
        assert listed["items"][0]["phone_last4"] == user.phone[-4:]
        revealed = await boss.ok(
            "post", f"/v1/admin/users/{user.public_id}/reveal-phone", {"reason": "Verify caller"}
        )
        assert revealed["phone"] == user.phone
        renamed = await boss.ok(
            "post",
            f"/v1/admin/users/{user.public_id}/username",
            {"new_username": "helped_user", "reason": "User request"},
        )
        assert renamed["username"] == "helped_user"
        reserved = await boss.post(
            f"/v1/admin/users/{user.public_id}/username",
            {"new_username": "strading_admin", "reason": "Try"},
        )
        assert reserved.status_code == 409
    actions = {
        row[0] for row in await execute(db_urls.migrator, "SELECT action FROM audit.audit_logs")
    }
    assert {"user.phone_revealed", "user.username_renamed"} <= actions


# ---- audit, configuration, dashboard, health -----------------------------------------------------
async def test_audit_config_dashboard_and_health(db_urls: DbUrls) -> None:
    async with both(db_urls) as (_consumer, _env, boss, _creds):
        audit = await boss.ok("get", "/v1/admin/audit?action=admin.login")
        assert audit["items"]
        assert all(item["action"] == "admin.login" for item in audit["items"])
        assert (await boss.ok("get", "/v1/admin/audit/verify"))["ok"] is True
        dashboard = await boss.ok("get", "/v1/admin/dashboard")
        assert dashboard["first_1000_status"] == "CLOSED"
        health = await boss.ok("get", "/v1/admin/system-health")
        # Readiness probes are registered at startup (the lifespan, not run in-process here).
        assert isinstance(health["outbox_pending"], int)
        assert health["audit_chain_head"] >= 1
        config = await boss.ok("get", "/v1/admin/config")
        flags = {f["key"]: f["value"] for f in config["feature_flags"]}
        assert flags["FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER"] is False
        # The pooled-capacity legal gate stays enforced by the configuration service.
        turn_off = await boss.post(
            "/v1/admin/feature-flags",
            {"key": "FEATURE_FLAG_POOLED_RESALE_CAPACITY", "value": False, "reason": "Try"},
            headers=_key(),
        )
        assert turn_off.status_code == 409  # the model is POOLED: switch it back first
        unknown = await boss.post(
            "/v1/admin/feature-flags",
            {"key": "FEATURE_FLAG_ANYTHING", "value": True, "reason": "Try"},
            headers=_key(),
        )
        assert unknown.status_code == 422
        back = await boss.ok(
            "post",
            "/v1/admin/config",
            {"key": "resale_capacity.model", "value": "ITEM_BOUND", "reason": "Legal hold"},
            headers=_key(),
        )
        assert back["version"] >= 1
    # Audit rows can never be rewritten or deleted, even by the admin API's role.
    for statement in ("UPDATE audit.audit_logs SET reason = 'x'", "DELETE FROM audit.audit_logs"):
        with pytest.raises(Exception):  # noqa: B017, PT011 - append-only
            await execute(db_urls.staff, statement)


async def test_report_detail_shows_what_super_admin_needs(db_urls: DbUrls) -> None:
    """D-121: a report opens with its reporter, files, product, listings (price and masked
    payment destinations), the product's orders and the other reports; a file opens through a
    short-lived, audited URL."""
    async with both(db_urls) as (consumer, _env, boss, _creds):
        seller = await consumer.member("rptseller")
        listing = await listing_for_sale(consumer, seller)
        product = (await consumer.api.get(f"/v1/listings/{listing}", seller)).json()["data"][
            "product_id"
        ]
        buyer = await consumer.member("rptbuyer")
        order = await create_order(consumer, buyer, listing)
        reporter = await consumer.member("rptreporter")
        upload = await upload_id(consumer, reporter)
        sent = await consumer.api.post(
            f"/v1/products/{product}/report",
            reporter,
            {
                "category": "COPYRIGHT_INFRINGEMENT",
                "reason": "This is my photo.",
                "listing_id": listing,
                "attachment_upload_ids": [upload],
            },
        )
        assert sent.status_code == 200, sent.text
        report_id = sent.json()["data"]["report_id"]
        await process_upload(db_urls, upload)  # the scan runs after the file is attached
        other = await consumer.member("rptother")
        assert (
            await consumer.api.post(
                f"/v1/products/{product}/report", other, {"category": "PIRACY", "reason": "Fake."}
            )
        ).status_code == 200
        detail = await boss.ok("get", f"/v1/admin/reports/{report_id}")
        assert detail["reporter"]["user_id"] == reporter.public_id
        assert detail["reported_listing_id"] == listing
        assert detail["product"]["product_id"] == product
        assert detail["product"]["creator"]["user_id"] == seller.public_id
        [row] = detail["listings"]
        assert row["listing_id"] == listing
        assert row["seller"]["user_id"] == seller.public_id
        assert row["price"]["amount_paise"] > 0
        assert row["payment_destinations"]
        for destination in row["payment_destinations"]:
            # D-123: shown in full to SUPER_ADMIN.
            full = destination["upi_vpa"] or destination["account_number"]
            assert full
            assert "***" not in full
        [sold] = detail["orders"]
        assert sold["order_id"] == order["order_id"]
        assert sold["buyer"]["user_id"] == buyer.public_id
        assert sold["destination_id"] is not None
        assert [r["reporter"]["user_id"] for r in detail["other_reports"]] == [other.public_id]
        # The report's case links back to the report and offers no listing decision.
        case = await boss.ok("get", f"/v1/admin/risk-reviews/{detail['case_id']}")
        assert report_id in case["reports"]
        assert len(case["reports"]) == 2  # the second reporter joined the same case
        assert [x["listing_id"] for x in case["listings"]] == [listing]
        assert case["listings"][0]["payment_destinations"]
        assert [x["order_id"] for x in case["orders"]] == [order["order_id"]]
        assert case["case"]["subject_type"] == "PRODUCT"
        assert case["product"]["product_id"] == product
        [attachment] = detail["attachments"]
        assert attachment["status"] == "ACCEPTED"
        file = await boss.ok("get", f"/v1/admin/attachments/{attachment['attachment_id']}/file")
        assert file["url"].startswith("http")
        assert (await boss.get("/v1/admin/reports/RPT-ZZZZZZZZZZZZ")).status_code == 404
        assert (await boss.get("/v1/admin/attachments/ATT-ZZZZZZZZZZZZ/file")).status_code == 404
    viewed = await one(
        db_urls, "SELECT count(*) FROM audit.audit_logs WHERE action = 'attachment.viewed'"
    )
    assert viewed == 1


async def test_method_1_without_a_case_and_with_an_optional_message(db_urls: DbUrls) -> None:
    """D-153 (owner): the case ID and the message are optional. A message is shown to the user
    with that row; without one the row shows only the standard description and the amount."""
    async with both(db_urls) as (consumer, _env, boss, _creds):
        user = await consumer.member("nocase")
        silent = {"user_id": user.public_id, "kind": "DELTA", "amount_paise": 700 * RUPEE}
        await boss.ok("post", "/v1/admin/adjustments", silent, status=201, headers=_key())
        noted = {**silent, "amount_paise": 300 * RUPEE, "reason": "Payment stuck; added back"}
        await boss.ok("post", "/v1/admin/adjustments", noted, status=201, headers=_key())
        income = await _record(consumer, user, "side=INCOME&category=SYSTEM")
        assert [(row["description"], row["amount"]["amount_paise"]) for row in income["items"]] == [
            ("Update from STrading: Payment stuck; added back", 300 * RUPEE),
            ("Selling-capacity correction", 700 * RUPEE),
        ]
        history = await boss.ok("get", f"/v1/admin/adjustments?user_id={user.public_id}")
        assert [row["case_ref"] for row in history["items"]] == [None, None]
        # A case, when given, must still be a real case or ticket reference.
        bad = {**silent, "case_id": "XYZ-123456789012"}
        refused = await boss.post("/v1/admin/adjustments", bad, headers=_key())
        assert refused.status_code == 422
