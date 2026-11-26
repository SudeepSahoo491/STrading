"""Owner change requests of 2026-11-26 (D-155): the third buyer cancellation ends a listing, the
one-hour time for sale restarts when a listing comes back, an automatic approval message opens
nothing, the tutorial (text and videos) and the Customer Care community link."""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest

from strading.ops.outbox import enqueue_event
from strading.owned.content_store import ContentUnavailableError, StoredObject
from strading.runtime_config import RuntimeConfigError, set_remote_config
from strading.runtime_config.service import COMMUNITY_LINK_KEY
from strading.support.tutorials import DEFAULT_COMMUNITY_URL
from tests.integration.admin_helpers import super_admin
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute
from tests.integration.listing_helpers import seed_product, user_id
from tests.integration.order_helpers import (
    P6Env,
    create_order,
    listing_for_sale,
    owner_sql,
    p6_env,
    run_jobs,
)
from tests.integration.p8_helpers import SUPER
from tests.integration.p9_helpers import notifications, run_notifier

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

TUTORIAL_BUCKET = "it-tutorials"
MP4_HEAD = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 20


async def _status(db_urls: DbUrls, listing: str) -> str:
    rows = await execute(
        db_urls.migrator, "SELECT status FROM core.listings WHERE public_id = :l", {"l": listing}
    )
    return str(rows[0][0])


async def _closures(db_urls: DbUrls, listing: str) -> list[tuple[str, str]]:
    rows = await execute(
        db_urls.migrator,
        "SELECT c.kind, c.reason FROM ledger.resale_capacity_reservation_closures c "
        "JOIN ledger.resale_capacity_reservations r ON r.id = c.reservation_id "
        "JOIN core.listings l ON l.id = r.listing_id WHERE l.public_id = :l",
        {"l": listing},
    )
    return [(str(kind), str(reason)) for kind, reason in rows]


async def _cancel(env: P6Env, listing: str, name: str, reason: str) -> None:
    buyer = await env.member(name)
    order = await create_order(env, buyer, listing)
    response = await env.api.cancel(buyer, str(order["order_id"]), reason)
    assert response.status_code == 200, response.text


async def _bodies(db_urls: DbUrls, template: str) -> list[str]:
    rows = await execute(
        db_urls.migrator,
        "SELECT body FROM core.notifications WHERE template_code = :t ORDER BY created_at",
        {"t": template},
    )
    return [str(row[0]) for row in rows]


# ---- request #24: the third buyer cancellation ----------------------------------------------
async def test_the_third_buyer_cancellation_ends_the_listing_and_tells_the_seller(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("cxseller")
        listing = await listing_for_sale(env, seller)
        await _cancel(env, listing, "cxbuyer1", "DESTINATION_NOT_WORKING")
        await _cancel(env, listing, "cxbuyer2", "CHANGED_MIND")
        # Two cancellations: the listing is back in BUY each time.
        assert await _status(db_urls, listing) == "PUBLISHED"
        assert await _closures(db_urls, listing) == []
        await _cancel(env, listing, "cxbuyer3", "DESTINATION_NOT_WORKING")
        assert await _status(db_urls, listing) == "CANCELLED"
        assert await _closures(db_urls, listing) == [("RELEASED", "BUYER_CANCELLATIONS")]
        await run_notifier(db_urls)
        rows = await notifications(db_urls, seller)
        # D-156: the listing's own product ended with it.
        ended = [row for row in rows if row["template"] == "LISTING_ENDED_CANCELLATIONS_DELETED"]
        assert len(ended) == 1
        assert ended[0]["target"] == listing
        (body,) = await _bodies(db_urls, "LISTING_ENDED_CANCELLATIONS_DELETED")
        assert body.endswith("Reason: Payment details not working")


async def test_when_no_reason_leads_the_seller_sees_every_reason(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("cyseller")
        listing = await listing_for_sale(env, seller)
        await _cancel(env, listing, "cybuyer1", "CHANGED_MIND")
        await _cancel(env, listing, "cybuyer2", "OTHER")
        await _cancel(env, listing, "cybuyer3", "DESTINATION_NOT_WORKING")
        assert await _status(db_urls, listing) == "CANCELLED"
        await run_notifier(db_urls)
        (body,) = await _bodies(db_urls, "LISTING_ENDED_CANCELLATIONS_DELETED")
        assert body.endswith(
            "Reason: The buyer changed their mind; Other reason; Payment details not working"
        )


# ---- the one-hour time for sale --------------------------------------------------------------
async def _for_sale_since_ago(db_urls: DbUrls, listing: str, minutes: int) -> None:
    await owner_sql(
        db_urls,
        "UPDATE core.listings SET published_at = now() - make_interval(mins => :m), "
        "for_sale_since = now() - make_interval(mins => :m) WHERE public_id = :l",
        {"m": minutes, "l": listing},
    )


async def test_an_unsold_listing_ends_after_one_hour_and_the_hour_restarts_after_a_cancel(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        old = await listing_for_sale(env, await env.member("hrold"))
        fresh = await listing_for_sale(env, await env.member("hrfresh"))
        returned = await listing_for_sale(env, await env.member("hrback"))
        await _for_sale_since_ago(db_urls, old, 61)
        await _for_sale_since_ago(db_urls, fresh, 59)
        await _for_sale_since_ago(db_urls, returned, 90)
        # A buyer locks the 90-minute listing, then cancels: it comes back with a fresh hour.
        await _cancel(env, returned, "hrbuyer", "CHANGED_MIND")
        counts = await run_jobs(db_urls)
        assert counts["listings_ended"] == 1
        assert await _status(db_urls, old) == "CANCELLED"
        assert await _closures(db_urls, old) == [("RELEASED", "UNSOLD_TIMEOUT")]
        assert await _status(db_urls, fresh) == "PUBLISHED"
        assert await _status(db_urls, returned) == "PUBLISHED"


async def test_a_listing_locked_for_a_buyer_never_ends_under_them(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        listing = await listing_for_sale(env, await env.member("lkseller"))
        await create_order(env, await env.member("lkbuyer"), listing)
        await _for_sale_since_ago(db_urls, listing, 120)
        assert (await run_jobs(db_urls))["listings_ended"] == 0
        assert await _status(db_urls, listing) == "LOCKED"


# ---- request #22: an automatic approval opens nothing -----------------------------------------
async def test_an_automatic_approval_message_has_no_link(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("apseller")
        seller_id = await user_id(db_urls, seller.public_id)
        automatic = await seed_product(db_urls, seller_id, title="Automatic")
        reviewed = await seed_product(db_urls, seller_id, title="Reviewed")
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            for product, flag in ((automatic, True), (reviewed, False)):
                payload: dict[str, Any] = {"product_id": product.public_id, "decision": "APPROVED"}
                if flag:
                    payload["automatic"] = True
                await enqueue_event(
                    session,
                    aggregate_type="product",
                    aggregate_id=product.public_id,
                    event_type="product.moderated",
                    payload=payload,
                )
        await run_notifier(db_urls)
        approved = [
            row
            for row in await notifications(db_urls, seller)
            if row["template"] == "LISTING_APPROVED"
        ]
        assert {(row["target_type"], row["target"]) for row in approved} == {
            (None, None),
            ("PRODUCT", reviewed.public_id),
        }


# ---- requests #20 and #21: help resources and tutorial videos ----------------------------------
class MemoryStore:
    """The tutorials bucket in memory (stat, first bytes, delete)."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.deleted: list[str] = []

    async def stat(self, bucket: str, key: str) -> StoredObject:
        assert bucket == TUTORIAL_BUCKET
        if key not in self.files:
            raise ContentUnavailableError("missing")
        return StoredObject(len(self.files[key]), 1)

    async def read(
        self, bucket: str, key: str, obj: StoredObject, start: int, end: int
    ) -> AsyncIterator[bytes]:
        yield self.files[key][start : end + 1]

    async def delete(self, bucket: str, key: str) -> bool:
        self.deleted.append(key)
        return self.files.pop(key, None) is not None


def _with_tutorial_bucket(app: Any) -> None:
    storage = app.state.storage_services
    app.state.storage_services = dataclasses.replace(
        storage, buckets=dataclasses.replace(storage.buckets, tutorials=TUTORIAL_BUCKET)
    )


def _idem() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


async def test_super_admin_manages_the_tutorials_and_members_see_them(  # noqa: PLR0915 - one story
    db_urls: DbUrls,
) -> None:
    async with super_admin(db_urls) as (env, client, _creds):
        _with_tutorial_bucket(env.app)
        store = MemoryStore()
        env.app.state.tutorial_store = store
        slots = await client.ok("get", "/v1/admin/tutorials")
        assert [item["heading"] for item in slots["items"]] == [None, None, None]
        assert slots["available"] is True

        # A slot needs a text or a video.
        empty = await client.post(
            "/v1/admin/tutorials/2", {"heading": "Nothing yet"}, headers=_idem()
        )
        assert empty.status_code == 422, empty.text
        # Text only.
        texted = await client.ok(
            "post",
            "/v1/admin/tutorials/2",
            {"heading": "Selling rules", "body": "  List only what you own.  "},
            headers=_idem(),
        )
        assert texted["items"][1]["body"] == "List only what you own."
        assert texted["items"][1]["has_video"] is False

        grant = await client.ok(
            "post",
            "/v1/admin/tutorials/1/uploads",
            {"content_type": "video/mp4", "size_bytes": 1000},
            status=201,
            headers=_idem(),
        )
        assert grant["method"] == "PUT"
        assert grant["signed_put_url"].startswith("http")
        upload_id = grant["upload_id"]
        key = f"tutorials/slot1/{upload_id}.mp4"

        missing = await client.post(
            "/v1/admin/tutorials/1",
            {"upload_id": upload_id, "heading": "How to buy"},
            headers=_idem(),
        )
        assert missing.status_code == 422, missing.text

        store.files[key] = b"not a video at all, just text"
        wrong = await client.post(
            "/v1/admin/tutorials/1",
            {"upload_id": upload_id, "heading": "How to buy"},
            headers=_idem(),
        )
        assert wrong.status_code == 422, wrong.text
        assert key in store.deleted

        store.files[key] = MP4_HEAD
        shown = await client.ok(
            "post",
            "/v1/admin/tutorials/1",
            {"upload_id": upload_id, "heading": "How to buy", "body": "Tap Buy, then pay."},
            headers=_idem(),
        )
        assert shown["items"][0]["heading"] == "How to buy"
        assert shown["items"][0]["preview_url"]

        # Replacing the video deletes the old file; saving the text alone keeps the video.
        second = await client.ok(
            "post",
            "/v1/admin/tutorials/1/uploads",
            {"content_type": "video/mp4", "size_bytes": 1000},
            status=201,
            headers=_idem(),
        )
        second_key = f"tutorials/slot1/{second['upload_id']}.mp4"
        store.files[second_key] = MP4_HEAD
        await client.ok(
            "post",
            "/v1/admin/tutorials/1",
            {"upload_id": second["upload_id"], "heading": "How to buy"},
            headers=_idem(),
        )
        assert key not in store.files
        assert second_key in store.files
        renamed = await client.ok(
            "post",
            "/v1/admin/tutorials/1",
            {"heading": "Buying, step by step", "body": "Tap Buy, then pay."},
            headers=_idem(),
        )
        assert renamed["items"][0]["heading"] == "Buying, step by step"
        assert renamed["items"][0]["has_video"] is True

        async with p6_env(db_urls) as members:
            _with_tutorial_bucket(members.app)
            member = await members.member("tutorialfan")
            resources = (await members.api.get("/v1/support/help-resources", member)).json()["data"]
            assert resources["community_url"] == DEFAULT_COMMUNITY_URL
            assert [(t["slot"], t["heading"], t["body"]) for t in resources["tutorials"]] == [
                (1, "Buying, step by step", "Tap Buy, then pay."),
                (2, "Selling rules", "List only what you own."),
            ]
            assert resources["tutorials"][0]["video_url"].startswith("http")
            assert resources["tutorials"][1]["video_url"] is None
            first_version = resources["content_version"]
            assert first_version
            anonymous = await members.api.client.get("/v1/support/help-resources")
            assert anonymous.status_code == 401

            await client.ok("post", "/v1/admin/tutorials/1/remove-video", headers=_idem())
            assert second_key in store.deleted
            after = (await members.api.get("/v1/support/help-resources", member)).json()["data"]
            assert after["tutorials"][0]["video_url"] is None
            assert after["content_version"] != first_version

        removed = await client.ok("post", "/v1/admin/tutorials/2/remove", headers=_idem())
        assert removed["items"][1]["heading"] is None

        audit = await execute(
            db_urls.migrator,
            "SELECT action FROM audit.audit_logs WHERE resource_type = 'tutorial' "
            "ORDER BY created_at",
        )
        actions = [row[0] for row in audit]
        for action in (
            "tutorial.upload_issued",
            "tutorial.saved",
            "tutorial.video_removed",
            "tutorial.removed",
        ):
            assert action in actions


async def test_tutorial_changes_need_a_fresh_step_up_and_only_mp4(db_urls: DbUrls) -> None:
    async with super_admin(db_urls) as (env, client, _creds):
        _with_tutorial_bucket(env.app)
        wrong_type = await client.post(
            "/v1/admin/tutorials/2/uploads",
            {"content_type": "video/x-matroska", "size_bytes": 1000},
            headers=_idem(),
        )
        assert wrong_type.status_code == 422
        too_big = await client.post(
            "/v1/admin/tutorials/2/uploads",
            {"content_type": "video/mp4", "size_bytes": 301 * 1024 * 1024},
            headers=_idem(),
        )
        assert too_big.status_code == 422
        no_slot = await client.post(
            "/v1/admin/tutorials/4/uploads",
            {"content_type": "video/mp4", "size_bytes": 10},
            headers=_idem(),
        )
        assert no_slot.status_code == 422
        env.clock.advance(seconds=3600)
        stale = await client.post(
            "/v1/admin/tutorials/2/uploads",
            {"content_type": "video/mp4", "size_bytes": 10},
            headers=_idem(),
        )
        assert stale.status_code in {401, 403}


async def test_the_community_link_follows_the_super_admin_setting(db_urls: DbUrls) -> None:
    async with database(db_urls.admin) as admin, admin.transaction() as session:
        with pytest.raises(RuntimeConfigError):
            await set_remote_config(
                session,
                key=COMMUNITY_LINK_KEY,
                value="https://evil.example/join",
                actor=SUPER.actor,
                reason="test",
            )
    async with database(db_urls.admin) as admin, admin.transaction() as session:
        await set_remote_config(
            session,
            key=COMMUNITY_LINK_KEY,
            value="https://t.me/+NewLink123",
            actor=SUPER.actor,
            reason="test",
        )
    async with p6_env(db_urls) as env:
        member = await env.member("communityfan")
        data = (await env.api.get("/v1/support/help-resources", member)).json()["data"]
        assert data["community_url"] == "https://t.me/+NewLink123"
        assert data["tutorials"] == []
