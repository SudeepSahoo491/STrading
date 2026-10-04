"""P9 support tickets, messages, revisions and attachments (PDF §32; owner decisions D-078;
engineering specifics D-079), on real PostgreSQL through the consumer API and the staff service
layer."""

from __future__ import annotations

import pytest

from strading.core.errors import AppError
from strading.support import staff as support_staff
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import expect_sqlstate, set_user_status
from tests.integration.listing_helpers import seed_product, user_id
from tests.integration.order_helpers import create_order, listing_for_sale
from tests.integration.p8_helpers import (
    ADMIN,
    SUPER,
    admin_session,
    awaiting_seller,
    to_floor,
    uid_of,
    under_review,
)
from tests.integration.p9_helpers import (
    SUPER2,
    attachment_upload,
    one,
    open_ticket,
    p9_env,
    process_upload,
    upload_id,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_a_user_opens_lists_and_reads_their_own_ticket(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("ticketowner")
        ticket = await open_ticket(env, user, category="REWARD")
        assert ticket["status"] == "OPEN"
        assert ticket["priority"] == "NORMAL"  # server-set, never the client's
        assert ticket["category"] == "REWARD"
        assert [m["author"] for m in ticket["messages"]] == ["USER"]
        listed = await env.api.get("/v1/support/tickets", user)
        assert [t["ticket_id"] for t in listed.json()["data"]["items"]] == [ticket["ticket_id"]]
        detail = await env.api.get(f"/v1/support/tickets/{ticket['ticket_id']}", user)
        assert detail.status_code == 200
        audit = await one(
            db_urls,
            "SELECT count(*) FROM audit.audit_logs WHERE action = 'support.ticket_created' "
            "AND resource_id = :t",
            {"t": ticket["ticket_id"]},
        )
        assert audit == 1


async def test_another_users_ticket_is_not_found_and_cannot_be_written(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        owner = await env.member("owner1")
        intruder = await env.member("intruder1")
        ticket = await open_ticket(env, owner)
        path = f"/v1/support/tickets/{ticket['ticket_id']}"
        assert (await env.api.get(path, intruder)).status_code == 404
        posted = await env.api.post(f"{path}/messages", intruder, {"message": "let me in"})
        assert posted.status_code == 404
        listed = await env.api.get("/v1/support/tickets", intruder)
        assert listed.json()["data"]["items"] == []


async def test_client_cannot_set_priority_status_or_owner(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("massassign")
        response = await env.api.post(
            "/v1/support/tickets",
            user,
            {
                "category": "OTHER",
                "subject": "x",
                "message": "y",
                "priority": "URGENT",
                "status": "RESOLVED",
            },
        )
        assert response.status_code == 422


async def test_related_order_must_be_the_callers_own(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        seller = await env.member("relseller")
        buyer = await env.member("relbuyer")
        stranger = await env.member("relstranger")
        listing = await listing_for_sale(env, seller)
        order_id = str((await create_order(env, buyer, listing))["order_id"])
        ticket = await open_ticket(env, buyer, related_order_id=order_id)
        assert ticket["related_order_id"] == order_id
        refused = await env.api.post(
            "/v1/support/tickets",
            stranger,
            {"category": "PAYMENT", "subject": "s", "message": "m", "related_order_id": order_id},
        )
        assert refused.status_code == 404


async def test_ticket_creation_is_idempotent(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("idemticket")
        headers = {"Idempotency-Key": "8f14e45f-ceea-467a-9575-000000000001"}
        body = {"category": "ACCOUNT", "subject": "s", "message": "m"}
        first = await env.api.client.post(
            "/v1/support/tickets", json=body, headers={**headers, **_bearer(user)}
        )
        second = await env.api.client.post(
            "/v1/support/tickets", json=body, headers={**headers, **_bearer(user)}
        )
        assert first.status_code == second.status_code == 201
        assert second.headers.get("Idempotent-Replayed") == "true"
        assert first.json()["data"]["ticket_id"] == second.json()["data"]["ticket_id"]
        assert await one(db_urls, "SELECT count(*) FROM core.support_tickets") == 1


def _bearer(account: object) -> dict[str, str]:
    return {"Authorization": f"Bearer {account.access_token}"}  # type: ignore[attr-defined]


async def test_restricted_users_keep_support_and_message_box_access(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("restricted1")
        await set_user_status(db_urls.migrator, "FROZEN", user_id=await uid_of(env, user))
        ticket = await open_ticket(env, user, category="ACCOUNT")
        assert ticket["status"] == "OPEN"
        path = f"/v1/support/tickets/{ticket['ticket_id']}/messages"
        assert (await env.api.post(path, user, {"message": "still here"})).status_code == 201
        assert (await env.api.get("/v1/notifications", user)).status_code == 200
        assert (await env.api.get("/v1/rewards/summary", user)).status_code == 200
        assert (await env.api.get("/v1/behaviour/history", user)).status_code == 200


async def test_staff_reply_revision_lifecycle(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("revisions")
        ticket = await open_ticket(env, user, category="SALE")
        async with admin_session(db_urls) as session:
            message_id = await support_staff.reply(
                session, SUPER, ticket_public_id=ticket["ticket_id"], body="Original reply."
            )
        view = (await env.api.get(f"/v1/support/tickets/{ticket['ticket_id']}", user)).json()
        assert view["data"]["status"] == "AWAITING_USER"
        reply = view["data"]["messages"][-1]
        assert reply == {**reply, "author": "CUSTOMER_CARE", "body": "Original reply."}
        assert reply["edited"] is False
        assert "STF-" not in str(view)  # staff identities never reach users

        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):  # only the author edits their reply
                await support_staff.edit_reply(
                    session, SUPER2, message_public_id=message_id, body="x", reason="y"
                )
        async with admin_session(db_urls) as session:
            assert (
                await support_staff.edit_reply(
                    session,
                    SUPER,
                    message_public_id=message_id,
                    body="Corrected reply.",
                    reason="Typo in the amount",
                )
                == 2
            )
        view = (await env.api.get(f"/v1/support/tickets/{ticket['ticket_id']}", user)).json()
        reply = view["data"]["messages"][-1]
        assert reply["body"] == "Corrected reply."
        assert reply["edited"] is True
        async with admin_session(db_urls) as session:
            history = await support_staff.staff_messages(
                session, SUPER, ticket_public_id=ticket["ticket_id"]
            )
        revisions = [r.body for r in history[-1].revisions]
        assert revisions == ["Original reply.", "Corrected reply."]  # the original stays

        # A user message on a ticket waiting for them reopens it.
        path = f"/v1/support/tickets/{ticket['ticket_id']}/messages"
        after = await env.api.post(path, user, {"message": "Thanks, one more question."})
        assert after.json()["data"]["status"] == "OPEN"
        async with admin_session(db_urls) as session:
            await support_staff.set_status(
                session, SUPER, ticket_public_id=ticket["ticket_id"], status="CLOSED", reason="done"
            )
        closed = await env.api.post(path, user, {"message": "again"})
        assert closed.status_code == 409


async def test_staff_role_scopes(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("scopes")
        other = await open_ticket(env, user, category="LICENCE")
        payment = await open_ticket(env, user, category="PAYMENT")
        for ticket in (other, payment):  # SUPER_ADMIN answers every category (D-080)
            async with admin_session(db_urls) as session:
                await support_staff.reply(
                    session, SUPER, ticket_public_id=ticket["ticket_id"], body="hi"
                )
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):  # ADMIN has no permission yet (D-080)
                await support_staff.reply(
                    session, ADMIN, ticket_public_id=payment["ticket_id"], body="hi"
                )
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):  # a consumer identity is never staff
                await support_staff.set_priority(
                    session,
                    object(),
                    ticket_public_id=payment["ticket_id"],
                    priority="HIGH",
                    reason="x",
                )
            await support_staff.set_priority(
                session,
                SUPER,
                ticket_public_id=payment["ticket_id"],
                priority="HIGH",
                reason="Payment blocked",
            )
        view = await env.api.get(f"/v1/support/tickets/{payment['ticket_id']}", user)
        assert view.json()["data"]["priority"] == "HIGH"


async def test_attachments_bind_once_to_the_owners_message(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("attacher")
        other = await env.member("attacher2")
        first = await upload_id(env, user)
        ticket = await open_ticket(env, user, attachments=[first])
        files = ticket["messages"][0]["attachments"]
        assert [f["status"] for f in files] == ["PROCESSING"]
        await process_upload(db_urls, first)
        view = (await env.api.get(f"/v1/support/tickets/{ticket['ticket_id']}", user)).json()
        assert view["data"]["messages"][0]["attachments"][0]["status"] == "ACCEPTED"
        assert "object_key" not in str(view)
        assert "bucket" not in str(view)
        path = f"/v1/support/tickets/{ticket['ticket_id']}/messages"
        # The same upload cannot be bound twice.
        reused = await env.api.post(path, user, {"message": "m", "attachment_upload_ids": [first]})
        assert reused.status_code == 409
        # Another user's upload is not found.
        foreign = await upload_id(env, other)
        stolen = await env.api.post(
            path, user, {"message": "m", "attachment_upload_ids": [foreign]}
        )
        assert stolen.status_code == 404
        # At most five per message.
        six = [await upload_id(env, user) for _ in range(6)]
        too_many = await env.api.post(path, user, {"message": "m", "attachment_upload_ids": six})
        assert too_many.status_code == 422
        five = await env.api.post(path, user, {"message": "m", "attachment_upload_ids": six[:5]})
        assert five.status_code == 201
        events = await one(
            db_urls,
            "SELECT count(*) FROM ops.outbox_events WHERE event_type = 'upload.received' "
            "AND payload->>'target' = 'SUPPORT_ATTACHMENT'",
        )
        assert events == 6


@pytest.mark.parametrize(
    ("content_type", "file_name", "size", "reason"),
    [
        ("image/gif", "a.gif", 100, "TYPE_NOT_ALLOWED"),
        ("application/zip", "a.zip", 100, "TYPE_NOT_ALLOWED"),
        ("image/png", "a.jpg", 100, "EXTENSION_MISMATCH"),
        ("image/png", "a.png", 9 * 1024 * 1024, "SIZE_EXCEEDED"),
        ("application/pdf", "a.pdf", 16 * 1024 * 1024, "SIZE_EXCEEDED"),
    ],
)
async def test_attachment_grants_enforce_the_v1_allowlist(
    db_urls: DbUrls, content_type: str, file_name: str, size: int, reason: str
) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("grants")
        response = await attachment_upload(
            env, user, content_type=content_type, file_name=file_name, size_bytes=size
        )
        assert response.status_code == 422, response.text
        assert reason in response.text


async def test_svg_and_pdf_attachments_are_accepted_for_upload(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        user = await env.member("svgpdf")
        for content_type, name in (("image/svg+xml", "a.svg"), ("application/pdf", "a.pdf")):
            response = await attachment_upload(env, user, content_type=content_type, file_name=name)
            assert response.status_code == 201, response.text


async def test_database_guards_protect_tickets_and_revisions(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        owner = await env.member("guardowner")
        intruder = await env.member("guardintruder")
        ticket = await open_ticket(env, owner)
        intruder_id = await uid_of(env, intruder)
        # The consumer role cannot write as another user on someone else's ticket.
        await expect_sqlstate(
            db_urls.app,
            "INSERT INTO core.support_messages (id, public_id, ticket_id, author_type, "
            "author_user_id, body) SELECT gen_random_uuid(), 'MSG-000000000001', t.id, 'USER', "
            f"'{intruder_id}', 'hijack' FROM core.support_tickets t "
            f"WHERE t.public_id = '{ticket['ticket_id']}'",
            "23514",
        )
        # Messages are append-only; a user message has no revisions.
        await expect_sqlstate(
            db_urls.admin, "UPDATE core.support_messages SET body = 'changed'", "42501"
        )
        await expect_sqlstate(
            db_urls.admin,
            "INSERT INTO core.support_message_revisions (id, message_id, revision_no, body, "
            "edited_by_staff_id, reason) SELECT gen_random_uuid(), id, 2, 'x', 'STF-X', 'y' "
            "FROM core.support_messages LIMIT 1",
            "23514",
        )
        # The owner and category never change; tickets are never deleted.
        await expect_sqlstate(
            db_urls.admin, "UPDATE core.support_tickets SET category = 'OTHER'", "42501"
        )
        await expect_sqlstate(db_urls.admin, "DELETE FROM core.support_tickets", "42501")
        # The consumer role cannot rewrite priority.
        await expect_sqlstate(
            db_urls.app, "UPDATE core.support_tickets SET priority = 'URGENT'", "42501"
        )


async def test_a_payment_help_request_opens_one_linked_ticket(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        buyer = await env.member("helpbuyer")
        order_id = await under_review(env, buyer)  # the buyer asked for help (D-068)
        tickets = (await env.api.get("/v1/support/tickets", buyer)).json()["data"]["items"]
        assert len(tickets) == 1
        assert tickets[0]["category"] == "PAYMENT"
        assert tickets[0]["related_order_id"] == order_id
        # Asking again joins the same open ticket.
        again = await env.api.post(f"/v1/orders/{order_id}/verification/request", buyer)
        assert again.status_code == 200
        source = await one(
            db_urls,
            "SELECT count(*) FROM core.support_tickets WHERE source = 'PAYMENT_HELP_REQUEST' "
            "AND source_ref = :r",
            {"r": f"{order_id}:BUYER"},
        )
        assert source == 1


async def test_a_restricted_users_case_help_request_opens_a_ticket(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        seller, _, order_uuid = await awaiting_seller(env)
        await to_floor(env, order_uuid)  # 4.0: restricted, intervention case open (D-076)
        helped = await env.api.post("/v1/behaviour/help-request", seller, key=False)
        assert helped.status_code == 200, helped.text
        tickets = (await env.api.get("/v1/support/tickets", seller)).json()["data"]["items"]
        assert [t["category"] for t in tickets] == ["ACCOUNT"]
        assert tickets[0]["related_case_id"].startswith("CASE-")
        again = await env.api.post("/v1/behaviour/help-request", seller, key=False)
        assert again.status_code == 200
        listed = (await env.api.get("/v1/support/tickets", seller)).json()["data"]["items"]
        assert len(listed) == 1


async def test_report_attachments_bind_to_the_reporters_report(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        creator = await env.member("rptcreator")
        reporter = await env.member("rptreporter")
        other = await env.member("rptother")
        product = await seed_product(db_urls, await user_id(db_urls, creator.public_id))
        path = f"/v1/products/{product.public_id}/report"
        base = {"category": "STOLEN_CONTENT", "reason": "My photo"}
        foreign = await upload_id(env, other)
        stolen = await env.api.post(
            path, reporter, {**base, "attachment_upload_ids": [foreign]}, key=False
        )
        assert stolen.status_code == 404
        first = [await upload_id(env, reporter) for _ in range(3)]
        reported = await env.api.post(
            path, reporter, {**base, "attachment_upload_ids": first}, key=False
        )
        assert reported.status_code == 200, reported.text
        # Repeating the open report adds files to it, up to five in total.
        more = [await upload_id(env, reporter) for _ in range(3)]
        over = await env.api.post(
            path, reporter, {**base, "attachment_upload_ids": more}, key=False
        )
        assert over.status_code == 409  # the database guard allows five per report
        two = await env.api.post(
            path, reporter, {**base, "attachment_upload_ids": more[:2]}, key=False
        )
        assert two.status_code == 200
        assert two.json()["data"]["report_id"] == reported.json()["data"]["report_id"]
        count = await one(
            db_urls,
            "SELECT count(*) FROM core.support_attachments a JOIN core.content_reports r "
            "ON r.id = a.report_id WHERE r.public_id = :r",
            {"r": reported.json()["data"]["report_id"]},
        )
        assert count == 5
