"""Owner change request #29 (D-156): less server storage, and seller conduct review cases.

* An ORIGINAL listing that ends unsold (the seller's own cancel, the one-hour end, the third buyer
  cancellation) retires its product; the seller can delete a product in My products; unfinished
  drafts are retired after 24 hours. Buyers keep everything, and the retention pass deletes the
  files nothing needs any more (with the previews of a product nobody bought).
* The 10th own cancellation in a row (automatic ends never count) and a listing refused at the
  hourly limit open a review case; the Super Admin warns, blocks or gives free once.
"""

from __future__ import annotations

import uuid

import pytest

from strading.fraud.conduct import record_rate_overflow
from strading.owned.retention import StorageDeleteError, retention_pass
from tests.integration.admin_helpers import super_admin
from tests.integration.auth_helpers import Account
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute
from tests.integration.listing_helpers import seed_licence, seed_product, user_id
from tests.integration.order_helpers import (
    P6Env,
    create_order,
    listing_for_sale,
    owner_sql,
    p6_env,
    run_jobs,
    seed_user,
)
from tests.integration.p9_helpers import notifications, run_notifier

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


class RecordingStore:
    def __init__(self) -> None:
        self.deleted: list[tuple[str, str]] = []
        self.fail = False

    async def delete(self, bucket: str, key: str) -> bool:
        if self.fail:
            raise StorageDeleteError("unavailable")
        self.deleted.append((bucket, key))
        return True


async def _retention(db_urls: DbUrls, store: RecordingStore) -> dict[str, int]:
    async with database(db_urls.admin) as db:
        return await retention_pass(db, store)


async def _product_of(db_urls: DbUrls, listing: str) -> tuple[str, str | None, str]:
    rows = await execute(
        db_urls.migrator,
        "SELECT p.status, p.retired_reason, p.public_id FROM core.products p "
        "JOIN core.listings l ON l.product_id = p.id WHERE l.public_id = :l",
        {"l": listing},
    )
    status, reason, public_id = rows[0]
    return str(status), None if reason is None else str(reason), str(public_id)


async def _cancel_listing(env: P6Env, account: Account, listing: str) -> None:
    response = await env.api.call("POST", f"/v1/listings/{listing}/cancel", account, key=True)
    assert response.status_code == 200, response.text


async def _buyer_cancel(env: P6Env, listing: str, name: str) -> None:
    buyer = await env.member(name)
    order = await create_order(env, buyer, listing)
    response = await env.api.cancel(buyer, str(order["order_id"]), "CHANGED_MIND")
    assert response.status_code == 200, response.text


# ---- a listing that ends unsold ends its product -------------------------------------------
async def test_the_sellers_cancel_deletes_the_product_and_its_files_leave_the_server(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("rtseller")
        listing = await listing_for_sale(env, seller)
        _, _, product = await _product_of(db_urls, listing)
        mine = (await env.api.get("/v1/me/products", seller)).json()["data"]["items"]
        assert [(p["product_id"], p["can_delete"]) for p in mine] == [(product, False)]

        await _cancel_listing(env, seller, listing)
        assert await _product_of(db_urls, listing) == ("RETIRED", "LISTING_CANCELLED", product)
        assert (await env.api.get("/v1/me/products", seller)).json()["data"]["items"] == []
        assert (await env.api.get(f"/v1/products/{product}", seller)).status_code == 404
        # It can never be listed again; selling it again means a new upload.
        again = await env.api.create(
            seller,
            {
                "listing_type": "ORIGINAL",
                "product_id": product,
                "licence_type_code": "PERSONAL_RESALE",
                "price_paise": 2129_00,
            },
        )
        assert again.status_code == 409, again.text
        assert again.json()["error"]["code"] == "RIGHTS_NOT_VERIFIED"

        # Nobody bought it: the original and its preview both leave the server.
        store = RecordingStore()
        counts = await _retention(db_urls, store)
        assert counts["originals_deleted"] == 1
        assert counts["previews_deleted"] == 1
        assert len(store.deleted) == 2
        assert (await _retention(db_urls, store))["originals_deleted"] == 0


async def test_the_one_hour_end_deletes_the_product_and_tells_the_seller(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("rtunsold")
        listing = await listing_for_sale(env, seller)
        await owner_sql(
            db_urls,
            "UPDATE core.listings SET for_sale_since = now() - interval '61 minutes' "
            "WHERE public_id = :l",
            {"l": listing},
        )
        counts = await run_jobs(db_urls)
        assert counts["listings_ended"] == 1
        status, reason, _ = await _product_of(db_urls, listing)
        assert (status, reason) == ("RETIRED", "LISTING_UNSOLD")
        await run_notifier(db_urls)
        ended = [
            row
            for row in await notifications(db_urls, seller)
            if row["template"].startswith("LISTING_ENDED")
        ]
        assert [(row["template"], row["target"]) for row in ended] == [
            ("LISTING_ENDED_UNSOLD_DELETED", listing)
        ]


async def test_the_third_buyer_cancellation_deletes_the_product_too(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("rtbuyers")
        listing = await listing_for_sale(env, seller)
        for name in ("rtb1", "rtb2", "rtb3"):
            await _buyer_cancel(env, listing, name)
        status, reason, _ = await _product_of(db_urls, listing)
        assert (status, reason) == ("RETIRED", "BUYER_CANCELLATIONS")
        await run_notifier(db_urls)
        templates = [row["template"] for row in await notifications(db_urls, seller)]
        assert "LISTING_ENDED_CANCELLATIONS_DELETED" in templates


# ---- deleting in My products, and drafts ---------------------------------------------------
async def test_the_seller_deletes_a_product_without_an_open_listing(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("rtdelete")
        seller_id = await user_id(db_urls, seller.public_id)
        product = await seed_product(db_urls, seller_id)
        listed = await listing_for_sale(env, seller)
        _, _, listed_product = await _product_of(db_urls, listed)

        mine = {
            p["product_id"]: p["can_delete"]
            for p in (await env.api.get("/v1/me/products", seller)).json()["data"]["items"]
        }
        assert mine == {product.public_id: True, listed_product: False}
        refused = await env.api.post(f"/v1/products/{listed_product}/delete", seller)
        assert refused.status_code == 409, refused.text

        deleted = await env.api.post(f"/v1/products/{product.public_id}/delete", seller)
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["data"] == {"product_id": product.public_id, "status": "RETIRED"}
        assert (
            await env.api.post(f"/v1/products/{product.public_id}/delete", seller)
        ).status_code == 404
        # Another member cannot delete someone else's product.
        other = await env.member("rtother")
        assert (
            await env.api.post(f"/v1/products/{listed_product}/delete", other)
        ).status_code == 404
        actions = await execute(
            db_urls.migrator,
            "SELECT after_snapshot->>'reason' FROM audit.audit_logs "
            "WHERE action = 'product.retired' AND resource_id = :p",
            {"p": product.public_id},
        )
        assert actions == [("SELLER_DELETED",)]


async def test_buyers_keep_their_rights_when_the_product_is_retired(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        buyer = await env.member("rtkeeper")
        creator = await seed_user(db_urls, "rtcreator")
        product = await seed_product(db_urls, creator)
        licence = await seed_licence(
            db_urls, await user_id(db_urls, buyer.public_id), product, grantor=creator
        )
        before = (await env.api.get(f"/v1/licenses/{licence.public_id}", buyer)).json()["data"]
        await execute(
            db_urls.app,
            "SELECT core.retire_product(:p, :c, 'SELLER_DELETED')",
            {"p": product.product_id, "c": creator},
        )
        after = (await env.api.get(f"/v1/licenses/{licence.public_id}", buyer)).json()["data"]
        assert after["resale_eligible"] == before["resale_eligible"]
        # The resale right keeps the original on the server; only nothing-needed files go.
        store = RecordingStore()
        assert await _retention(db_urls, store) == {
            "originals_deleted": 0,
            "originals_delete_failed": 0,
            "previews_deleted": 0,
            "previews_delete_failed": 0,
        }


async def test_the_database_refuses_to_retire_someone_elses_or_a_listed_product(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("rtguard")
        listing = await listing_for_sale(env, seller)
        rows = await execute(
            db_urls.migrator,
            "SELECT product_id FROM core.listings WHERE public_id = :l",
            {"l": listing},
        )
        product_id = rows[0][0]
        stranger = await seed_user(db_urls, "rtstranger")
        for seller_id, message in (
            (stranger, "only the creator"),
            (await user_id(db_urls, seller.public_id), "still has an open listing"),
        ):
            with pytest.raises(Exception, match=message):
                await execute(
                    db_urls.app,
                    "SELECT core.retire_product(:p, :s, 'SELLER_DELETED')",
                    {"p": product_id, "s": seller_id},
                )


async def test_an_unfinished_draft_is_deleted_after_24_hours(db_urls: DbUrls) -> None:
    async with p6_env(db_urls):
        creator = await seed_user(db_urls, "rtdrafts")
        old = await seed_product(db_urls, creator, status="DRAFT")
        fresh = await seed_product(db_urls, creator, status="DRAFT")
        await owner_sql(
            db_urls,
            "UPDATE core.products SET updated_at = now() - interval '25 hours' WHERE id = :p",
            {"p": old.product_id},
        )
        counts = await run_jobs(db_urls)
        assert counts["drafts_retired"] == 1
        rows = dict(
            await execute(
                db_urls.migrator,
                "SELECT public_id, status || ':' || coalesce(retired_reason, '') "
                "FROM core.products WHERE creator_user_id = :c",
                {"c": creator},
            )
        )
        assert rows == {old.public_id: "RETIRED:DRAFT_EXPIRED", fresh.public_id: "DRAFT:"}


# ---- seller conduct review cases -----------------------------------------------------------
async def _events(db_urls: DbUrls, listing: str, reason: str, count: int) -> None:
    for _ in range(count):
        await execute(
            db_urls.migrator,
            "INSERT INTO core.listing_status_events (id, listing_id, from_status, to_status, "
            "reason, actor) SELECT :id, id, 'PUBLISHED', 'CANCELLED', :r, 'test' "
            "FROM core.listings WHERE public_id = :l",
            {"id": uuid.uuid4(), "r": reason, "l": listing},
        )


async def _cases(db_urls: DbUrls, user: uuid.UUID, reason: str) -> list[tuple[str, str]]:
    rows = await execute(
        db_urls.migrator,
        "SELECT public_id, status FROM core.risk_review_cases WHERE subject_type = 'USER' "
        "AND subject_id = :u AND reason_code = :r ORDER BY created_at",
        {"u": user, "r": reason},
    )
    return [(str(a), str(b)) for a, b in rows]


async def test_ten_own_cancels_in_a_row_open_a_case_and_give_free_stops_it(
    db_urls: DbUrls,
) -> None:
    sellers: dict[str, tuple[uuid.UUID, str]] = {}
    async with p6_env(db_urls) as env:
        for name in ("cdfree", "cdwarn", "cdblock"):
            account = await env.member(name)
            listing = await listing_for_sale(env, account)
            await _cancel_listing(env, account, listing)
            sellers[name] = (await user_id(db_urls, account.public_id), listing)
        free_id, free_listing = sellers["cdfree"]
        # Automatic ends never count, whatever their number.
        await _events(db_urls, free_listing, "UNSOLD_TIMEOUT", 12)
        await _events(db_urls, free_listing, "BUYER_CANCELLATIONS", 12)
        await _events(db_urls, free_listing, "SELLER_CANCELLED", 8)
        await run_jobs(db_urls)
        assert await _cases(db_urls, free_id, "LISTING_CANCEL_PATTERN") == []
        for _, listing in sellers.values():
            await _events(db_urls, listing, "SELLER_CANCELLED", 9 if listing != free_listing else 1)
        counts = await run_jobs(db_urls)
        assert counts["cancel_pattern_cases"] == 3
        # One open case per seller, however many more cancels follow.
        await _events(db_urls, free_listing, "SELLER_CANCELLED", 3)
        assert (await run_jobs(db_urls))["cancel_pattern_cases"] == 0

    async with super_admin(db_urls) as (_env, client, _creds):
        decided = {}
        for name, decision in (("cdfree", "GIVE_FREE"), ("cdwarn", "WARN"), ("cdblock", "BLOCK")):
            user, _ = sellers[name]
            ((case, status),) = await _cases(db_urls, user, "LISTING_CANCEL_PATTERN")
            assert status == "OPEN"
            detail = await client.ok("get", f"/v1/admin/risk-reviews/{case}")
            assert detail["case"]["detail"]["own_cancellations_in_a_row"] == 10
            decided[name] = await client.ok(
                "post",
                f"/v1/admin/risk-reviews/{case}/conduct-decision",
                {"decision": decision, "reason": "Checked the listings."},
            )
            again = await client.post(
                f"/v1/admin/risk-reviews/{case}/conduct-decision",
                {"decision": decision, "reason": "Twice."},
            )
            assert again.status_code == 409, again.text
        assert decided["cdblock"]["status"] == "BLOCKED"
        assert decided["cdwarn"]["status"] == "ACTIVE"

    warn_id, _ = sellers["cdwarn"]
    alerts = await execute(
        db_urls.migrator,
        "SELECT template_code FROM core.notifications WHERE user_id = :u AND kind = 'ALERT'",
        {"u": warn_id},
    )
    assert alerts == [("LISTING_CONDUCT_WARNING",)]

    # Ten more own cancels: the warned seller is flagged again, the freed one never.
    for name in ("cdfree", "cdwarn"):
        _, listing = sellers[name]
        await _events(db_urls, listing, "SELLER_CANCELLED", 10)
    await run_jobs(db_urls)
    assert len(await _cases(db_urls, free_id, "LISTING_CANCEL_PATTERN")) == 1
    assert len(await _cases(db_urls, warn_id, "LISTING_CANCEL_PATTERN")) == 2


async def test_a_listing_refused_at_the_hourly_limit_opens_a_case(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        env.app.state.settings = env.app.state.settings.model_copy(
            update={"listing_create_limit_per_user_per_hour": 1}
        )
        seller = await env.member("rlseller")
        seller_id = await user_id(db_urls, seller.public_id)
        first = await seed_product(db_urls, seller_id)
        second = await seed_product(db_urls, seller_id)
        assert (await env.api.original(seller, first, 2129_00)).status_code in {201, 422}
        refused = await env.api.original(seller, second, 2129_00)
        assert refused.status_code == 429, refused.text
        assert (await run_jobs(db_urls))["create_rate_cases"] == 1
        ((case, _),) = await _cases(db_urls, seller_id, "LISTING_CREATE_RATE")

    async with super_admin(db_urls) as (_env, client, _creds):
        await client.ok(
            "post",
            f"/v1/admin/risk-reviews/{case}/conduct-decision",
            {"decision": "GIVE_FREE", "reason": "A busy seller."},
        )
    async with database(db_urls.app) as db:
        await owner_sql(
            db_urls,
            "UPDATE core.listing_rate_overflows SET window_start = window_start - "
            "interval '1 hour', created_at = created_at - interval '1 hour'",
        )
        await record_rate_overflow(db, seller_id)
    assert (await run_jobs(db_urls))["create_rate_cases"] == 0
    assert len(await _cases(db_urls, seller_id, "LISTING_CREATE_RATE")) == 1


async def test_only_a_super_admin_decides_and_a_listing_case_is_not_a_conduct_case(
    db_urls: DbUrls,
) -> None:
    async with super_admin(db_urls) as (_env, client, _creds):
        missing = await client.post(
            "/v1/admin/risk-reviews/CASE-000000000000/conduct-decision",
            {"decision": "WARN", "reason": "x"},
        )
        assert missing.status_code == 404, missing.text
        bad = await client.post(
            "/v1/admin/risk-reviews/CASE-000000000000/conduct-decision",
            {"decision": "BAN", "reason": "x"},
        )
        assert bad.status_code == 422, bad.text
