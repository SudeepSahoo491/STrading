"""Owner decisions D-118: screenshots leave the server 12 hours after the order ended; nobody is
held for buying or selling quickly."""

from __future__ import annotations

import pytest

from strading.payments.evidence_retention import evidence_retention_pass
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database
from tests.integration.order_helpers import RUPEE, owner_sql, p6_env, scalar
from tests.integration.referral_helpers import completed_purchase

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

PRICE = 1000 * RUPEE


class RecordingStore:
    def __init__(self) -> None:
        self.deleted: list[str] = []

    async def delete(self, bucket: str, key: str) -> bool:
        self.deleted.append(key)
        return True


async def _pass(db_urls: DbUrls, store: RecordingStore) -> dict[str, int]:
    async with database(db_urls.admin) as db:
        return await evidence_retention_pass(db, store)


async def _ended_hours_ago(db_urls: DbUrls, order_id: str, hours: int) -> None:
    await owner_sql(
        db_urls,
        "UPDATE core.orders SET completed_at = now() - make_interval(hours => :h) "
        "WHERE public_id = :o",
        {"h": hours, "o": order_id},
    )


async def test_a_screenshot_leaves_12_hours_after_the_order_ended(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer = await env.member("keepseller"), await env.member("keepbuyer")
        order, _ = await completed_purchase(env, seller, buyer, price=PRICE)
        store = RecordingStore()

        await _ended_hours_ago(db_urls, order, 11)
        assert (await _pass(db_urls, store))["evidence_deleted"] == 0

        await _ended_hours_ago(db_urls, order, 13)
        assert (await _pass(db_urls, store))["evidence_deleted"] == 2  # both parties' screenshots
        assert len(store.deleted) == 2

        # Once only, and the UTR and the file's hash stay for reuse checks.
        assert (await _pass(db_urls, store))["evidence_deleted"] == 0
        kept = await scalar(
            env,
            "SELECT count(*) FROM core.evidence_files f JOIN core.orders o ON o.id = f.order_id "
            "WHERE o.public_id = :o AND f.sha256 IS NOT NULL",
            {"o": order},
        )
        assert kept == 2


async def test_an_open_order_keeps_its_screenshot_however_long_it_takes(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer = await env.member("openseller"), await env.member("openbuyer")
        order, _ = await completed_purchase(env, seller, buyer, price=PRICE)
        await owner_sql(
            db_urls,
            "UPDATE core.orders SET status = 'VERIFYING', completed_at = NULL, "
            "created_at = now() - interval '30 days' WHERE public_id = :o",
            {"o": order},
        )
        assert (await _pass(db_urls, RecordingStore()))["evidence_deleted"] == 0


async def test_buying_and_reselling_at_once_is_not_held(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer = await env.member("fastseller"), await env.member("fastbuyer")
        await completed_purchase(env, seller, buyer, price=PRICE)
        licence = (await env.api.get("/v1/licenses", buyer)).json()["data"]["items"][0]
        created = await env.api.create(
            buyer,
            {
                "listing_type": "RESALE",
                "source_license_id": licence["license_id"],
                "price_paise": PRICE,
            },
        )
        assert created.status_code == 201, created.text
        rows = await scalar(
            env,
            "SELECT count(*) FROM core.fraud_signals "
            "WHERE signal_code IN ('RAPID_RESALE', 'ROLE_SWITCHING', 'RAPID_RELIST')",
        )
        assert rows == 0
