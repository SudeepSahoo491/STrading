"""P4 → P5 end to end: a real upload through the media pipeline (storage emulator, real
ClamAV), the rights declaration, moderation by a staff use case, then an ORIGINAL listing that
waits for P8 controls before buyers can see it (D-049; owner P5 rules A, J, K)."""

from __future__ import annotations

import httpx2
import pytest

from strading.listings.staff import decide_product_moderation
from tests import media_samples as s
from tests.integration.conftest import Clamd, DbUrls, GcsEmulator
from tests.integration.db_helpers import database
from tests.integration.listing_helpers import (
    MODERATOR,
    ListingsApi,
    enable_pooled,
    issue_lot,
    pass_p8_controls,
    seed_licence,
    seed_product,
    user_id,
)
from tests.integration.product_helpers import p4_env, publish_test_policies

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ALICE, BOB = "+919876543501", "+919876543502"


async def test_an_uploaded_product_becomes_a_discoverable_listing(
    db_urls: DbUrls, gcs_emulator: GcsEmulator, clamd: Clamd
) -> None:
    await publish_test_policies(db_urls)
    await enable_pooled(db_urls)
    async with p4_env(db_urls, gcs_emulator, clamd) as env:
        listings = ListingsApi(env.api.auth)
        alice = await env.api.seller(ALICE, "alice")
        bob = await env.api.seller(BOB, "bob")
        alice_id = await user_id(db_urls, alice.account.public_id)
        bob_id = await user_id(db_urls, bob.account.public_id)
        # Alice's capacity comes from an earlier eligible purchase (the P6 interface).
        bought = await seed_product(db_urls, bob_id, title="Bought earlier")
        licence = await seed_licence(db_urls, alice_id, bought, grantor=bob_id)
        assert await issue_lot(
            db_urls, alice_id, licence, principal_paise=200_000, reward_paise=12_900
        )

        # P4: create, upload, process, declare, submit.
        product_id = await env.api.product_id(alice)
        image = s.smooth_image(seed=11)
        upload_id = await env.api.uploaded(alice, product_id, image, "image/png")
        assert (await env.api.add_version(alice, product_id, upload_id)).status_code == 201
        assert await env.run_worker() == 1
        declared = await env.api.declare(
            alice, product_id, {"origin_type": "ORIGINAL_CREATION", "declaration_version": 1}
        )
        assert declared.status_code == 200, declared.text
        assert (await env.api.submit(alice, product_id)).status_code == 200

        # Not listable before moderation (D-049 item 6).
        body = {
            "listing_type": "ORIGINAL",
            "product_id": product_id,
            "licence_type_code": "PERSONAL_RESALE",
            "price_paise": 150_000,
        }
        early = await listings.create(alice.account, body)
        assert early.json()["error"]["code"] == "RIGHTS_NOT_VERIFIED"

        # Moderation: a service-layer staff use case (no endpoint before P10).
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            await decide_product_moderation(
                session,
                MODERATOR,
                product_public_id=product_id,
                decision="APPROVED",
                reason="original photo",
            )

        created = await listings.create(alice.account, body)
        assert created.status_code == 201, created.text
        listing_id = created.json()["data"]["listing_id"]
        published = await listings.publish(alice.account, listing_id)
        assert published.json()["data"]["status"] == "PENDING_CONTROLS"
        assert (await listings.discover(bob.account)).json()["data"]["items"] == []

        assert await pass_p8_controls(db_urls, listing_id) == "PUBLISHED"
        cards = (await listings.discover(bob.account, "?price_band=500_1999")).json()["data"]
        assert [c["listing_id"] for c in cards["items"]] == [listing_id]
        preview = cards["items"][0]["preview_url"]
        async with httpx2.AsyncClient() as storage:
            fetched = await storage.get(preview)
        assert fetched.status_code == 200
        assert fetched.content[:3] == b"\xff\xd8\xff"  # the pipeline's EXIF-free JPEG preview
        detail = (await listings.call("GET", f"/v1/listings/{listing_id}", bob.account)).json()
        assert detail["data"]["file_info"]["content_type"] == "image/png"
