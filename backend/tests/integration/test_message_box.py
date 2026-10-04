"""P9 Message Box: notification projection, push deliveries, targeted alerts, broadcasts and
read state (PDF §80; owner decisions D-078; engineering specifics D-079)."""

from __future__ import annotations

import asyncio
import re

import pytest

from strading.core.errors import AppError
from strading.notifications import staff as notices
from strading.notifications.delivery import MAX_ATTEMPTS
from strading.reports import staff as report_staff
from strading.support import staff as support_staff
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import expect_sqlstate
from tests.integration.listing_helpers import seed_product, user_id
from tests.integration.order_helpers import owner_sql
from tests.integration.p8_helpers import ADMIN, SUPER, admin_session
from tests.integration.p9_helpers import (
    SUPER2,
    RecordingSender,
    notifications,
    one,
    open_ticket,
    p9_env,
    purchase,
    run_notifier,
    templates,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
_SENSITIVE = re.compile(r"₹|\d{4,}|UTR|@")


async def test_a_purchase_fills_both_message_boxes_and_pushes_only_section_80_events(
    db_urls: DbUrls,
) -> None:
    async with p9_env(db_urls) as env:
        seller, buyer, order_id, _ = await purchase(env)
        sender = RecordingSender()
        await run_notifier(db_urls, sender)
        buyer_rows = await notifications(db_urls, buyer)
        seller_rows = await notifications(db_urls, seller)
        assert {
            "PAYMENT_EVIDENCE_SUBMITTED_BUYER",
            "VERIFICATION_PENDING",
            "PAYMENT_VERIFIED",
            "PURCHASE_REWARD_ADDED",
        } <= set(templates(buyer_rows))
        assert {
            "PAYMENT_EVIDENCE_SUBMITTED_SELLER",
            "VERIFICATION_PENDING",
            "PRODUCT_SOLD",
            "SALE_REWARD_ADDED",
        } <= set(templates(seller_rows))
        assert all(
            row["target"] == order_id
            for row in buyer_rows
            if row["template"] in {"PAYMENT_VERIFIED", "VERIFICATION_PENDING"}
        )
        pushed = {message.template_code for message in sender.sent}
        assert pushed == {
            "PAYMENT_EVIDENCE_SUBMITTED_BUYER",
            "PAYMENT_EVIDENCE_SUBMITTED_SELLER",
            "PAYMENT_VERIFIED",
            "PRODUCT_SOLD",
        }
        for message in sender.sent:  # nothing sensitive ever reaches a push provider
            assert not _SENSITIVE.search(message.title + message.body), message
            assert order_id not in message.body
        # A second pass creates and sends nothing more (idempotent delivery).
        again = RecordingSender()
        counts = await run_notifier(db_urls, again)
        assert counts == {"notifications_created": 0, "push_sent": 0, "push_failed": 0}
        assert again.sent == []
        assert await notifications(db_urls, buyer) == buyer_rows
        sent = await one(
            db_urls,
            "SELECT count(*) FROM ops.notification_deliveries WHERE status = 'SENT'",
        )
        audited = await one(
            db_urls,
            "SELECT count(*) FROM audit.audit_logs WHERE action = 'notification.push_sent'",
        )
        assert sent == audited == 4


async def test_concurrent_notifier_passes_never_duplicate(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        _, buyer, _, _ = await purchase(env)
        senders = [RecordingSender(), RecordingSender(), RecordingSender()]
        await asyncio.gather(*(run_notifier(db_urls, sender) for sender in senders))
        rows = await notifications(db_urls, buyer)
        assert len(rows) == len({(row["template"], row["source"], row["target"]) for row in rows})
        sent = [message.notification_id for sender in senders for message in sender.sent]
        assert len(sent) == len(set(sent))


async def test_history_before_the_watermark_is_never_projected(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        _, buyer, _, _ = await purchase(env)
        await owner_sql(
            db_urls,
            "UPDATE ops.projection_watermarks SET starts_at = now() + interval '1 day'",
        )
        await run_notifier(db_urls)
        assert await notifications(db_urls, buyer) == []


async def test_failed_pushes_retry_then_stop(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        await purchase(env)
        for _ in range(MAX_ATTEMPTS):
            await run_notifier(db_urls, RecordingSender(fail=True))
            await owner_sql(
                db_urls, "UPDATE ops.notification_deliveries SET next_attempt_at = now()"
            )
        statuses = await one(
            db_urls,
            "SELECT string_agg(DISTINCT status, ',') FROM ops.notification_deliveries",
        )
        assert statuses == "DEAD"
        late = RecordingSender()
        await run_notifier(db_urls, late)
        assert late.sent == []
        # A delivered or dead row never changes again (database guard).
        await expect_sqlstate(
            db_urls.admin,
            "UPDATE ops.notification_deliveries SET status = 'SENT', sent_at = now()",
            "23514",
        )


async def test_mark_read_is_idempotent_and_owner_only(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        _, buyer, _, _ = await purchase(env)
        stranger = await env.member("nosy")
        await run_notifier(db_urls)
        box = (await env.api.get("/v1/notifications", buyer)).json()["data"]
        unread = box["unread_count"]
        assert unread == len(box["items"]) > 0
        item = box["items"][0]
        assert item["read_only"] is True
        path = f"/v1/notifications/{item['notification_id']}/read"
        assert (await env.api.post(path, stranger, key=False)).status_code == 404
        assert (await env.api.post(path, buyer, key=False)).status_code == 200
        assert (await env.api.post(path, buyer, key=False)).status_code == 200
        box = (await env.api.get("/v1/notifications", buyer)).json()["data"]
        assert box["unread_count"] == unread - 1
        payments = await env.api.get("/v1/notifications?category=PAYMENT&unread_only=true", buyer)
        assert all(i["category"] == "PAYMENT" for i in payments.json()["data"]["items"])
        # The consumer role only marks read; it never rewrites or deletes an item.
        await expect_sqlstate(db_urls.app, "UPDATE core.notifications SET body = 'x'", "42501")
        await expect_sqlstate(db_urls.app, "DELETE FROM core.notifications", "42501")
        await expect_sqlstate(
            db_urls.admin, "UPDATE core.notifications SET read_at = NULL", "42501"
        )


async def test_targeted_alerts_are_read_only_revisioned_and_audited(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("alerted")
        async with admin_session(db_urls) as session:
            alert_id = await notices.send_alert(
                session,
                SUPER,
                user_public_id=user.public_id,
                template_code="AMOUNT_DUE",
                params={"order_id": "ORD-7F42K91QXM3A", "amount_paise": 50_000},
                reason="Underpaid order",
            )
        rows = await notifications(db_urls, user)
        assert [(r["kind"], r["category"], r["push"]) for r in rows] == [("ALERT", "ALERT", False)]
        box = (await env.api.get("/v1/notifications", user)).json()["data"]["items"]
        assert "₹500" in box[0]["body"]
        assert box[0]["edited"] is False
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):  # only the author revises
                await notices.revise_alert(
                    session, SUPER2, alert_public_id=alert_id, params={}, reason="x"
                )
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):  # the template's required values stay required
                await notices.revise_alert(
                    session, SUPER, alert_public_id=alert_id, params={}, reason="x"
                )
        async with admin_session(db_urls) as session:
            await notices.revise_alert(
                session,
                SUPER,
                alert_public_id=alert_id,
                params={"order_id": "ORD-7F42K91QXM3A", "amount_paise": 60_000},
                reason="Corrected amount",
            )
        box = (await env.api.get("/v1/notifications", user)).json()["data"]["items"]
        assert "₹600" in box[0]["body"]
        assert box[0]["edited"] is True
        original = await one(
            db_urls, "SELECT body FROM core.admin_alerts WHERE public_id = :a", {"a": alert_id}
        )
        assert "₹500" in original  # the original stays for audit
        actions = await one(
            db_urls,
            "SELECT string_agg(action, ',' ORDER BY created_at) FROM audit.audit_logs "
            "WHERE resource_id = :a",
            {"a": alert_id},
        )
        assert actions == "notification.alert_sent,notification.alert_revised"
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):
                await notices.send_alert(
                    session,
                    SUPER,
                    user_public_id=user.public_id,
                    template_code="FREE_TEXT",
                    params={},
                    reason="x",
                )
            with pytest.raises(AppError):  # ADMIN has no permission yet (D-080)
                await notices.send_alert(
                    session,
                    ADMIN,
                    user_public_id=user.public_id,
                    template_code="GENERAL_NOTICE",
                    params={},
                    reason="x",
                )
        await expect_sqlstate(db_urls.admin, "UPDATE core.admin_alerts SET body = 'x'", "42501")


async def test_broadcasts_reach_all_users_or_an_explicit_list(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        first = await env.member("bcastone")
        second = await env.member("bcasttwo")
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):  # ADMIN has no permission yet (D-080)
                await notices.send_broadcast(
                    session,
                    ADMIN,
                    template_code="ANNOUNCEMENT",
                    title="t",
                    body="b",
                    reason="r",
                )
            _, everyone = await notices.send_broadcast(
                session,
                SUPER,
                template_code="NEW_VERSION",
                title="A new version is available",
                body="Please update the app.",
                reason="Release 1.1",
            )
        assert everyone >= 2
        for account in (first, second):
            rows = await notifications(db_urls, account)
            assert [(r["kind"], r["push"]) for r in rows] == [("ANNOUNCEMENT", False)]
        async with admin_session(db_urls) as session:
            _, listed = await notices.send_broadcast(
                session,
                SUPER,
                template_code="MAINTENANCE",
                title="Maintenance",
                body="Short maintenance tonight.",
                reason="Planned",
                user_public_ids=[first.public_id],
            )
        assert listed == 1
        assert len(await notifications(db_urls, first)) == 2
        assert len(await notifications(db_urls, second)) == 1
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):
                await notices.send_broadcast(
                    session,
                    SUPER,
                    template_code="MAINTENANCE",
                    title="t",
                    body="b",
                    reason="r",
                    user_public_ids=["USR-000000000000"],
                )


async def test_support_replies_and_report_outcomes_reach_the_message_box(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("replied")
        creator = await env.member("creatorx")
        ticket = await open_ticket(env, user, category="OTHER")
        async with admin_session(db_urls) as session:
            await support_staff.reply(
                session, SUPER, ticket_public_id=ticket["ticket_id"], body="We are on it."
            )
        product = await seed_product(db_urls, await user_id(db_urls, creator.public_id))
        product_public = product.public_id
        reported = await env.api.post(
            f"/v1/products/{product_public}/report",
            user,
            {"category": "COPYRIGHT_INFRINGEMENT", "reason": "Copied from my site"},
            key=False,
        )
        assert reported.status_code == 200, reported.text
        case = await one(
            db_urls,
            "SELECT c.public_id FROM core.risk_review_cases c JOIN core.content_reports r "
            "ON r.review_case_id = c.id WHERE r.public_id = :r",
            {"r": reported.json()["data"]["report_id"]},
        )
        async with admin_session(db_urls) as session:
            await report_staff.close(
                session, SUPER, case_public_id=case, outcome="RESOLVED", reason="Removed"
            )
        await run_notifier(db_urls)
        rows = await notifications(db_urls, user)
        by_template = {row["template"]: row for row in rows}
        assert by_template["SUPPORT_REPLY"]["push"] is False
        assert by_template["SUPPORT_REPLY"]["target"] == ticket["ticket_id"]
        assert by_template["REPORT_RECEIVED"]["category"] == "REPORT"
        assert by_template["REPORT_RESOLVED"]["category"] == "REPORT"
        report_section = await env.api.get("/v1/notifications?category=REPORT", user)
        assert len(report_section.json()["data"]["items"]) == 2
        assert templates(await notifications(db_urls, creator)) == []  # a report proves nothing
