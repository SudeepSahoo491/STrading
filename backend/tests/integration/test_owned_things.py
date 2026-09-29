"""Owned Things (PDF §30, §45; owner decision D-071).

The server stays authoritative: every open and every byte re-checks the licence, the owned
item, the account and the product; a content session lives minutes and is bound to the user
**and** backend session (no device binding); the bytes come from the API itself with
``no-store`` and never as a storage URL; revocation shows up on sync. No offline access exists.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import storage

from strading.owned.content_store import (
    ContentUnavailableError,
    GcsContentStore,
    StoredObject,
)
from tests.integration.auth_helpers import Account, bearer
from tests.integration.conftest import DbUrls, GcsEmulator
from tests.integration.db_helpers import execute, expect_sqlstate, set_user_status
from tests.integration.listing_helpers import user_id
from tests.integration.order_helpers import RUPEE, P6Env, owner_sql, p6_env, scalar
from tests.integration.referral_helpers import completed_purchase

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CHECK_VIOLATION = "23514"
CONTENT = bytes(range(256)) * 4  # 1,024 bytes
APPROVED_BUCKET = "test-uploads-approved"  # where the seeded product files live


class FakeStore:
    """Stands in for the storage emulator (one test below uses the real one)."""

    def __init__(self, data: bytes = CONTENT) -> None:
        self.data = data
        self.calls: list[tuple[str, str]] = []

    async def stat(self, bucket: str, key: str) -> StoredObject:
        self.calls.append((bucket, key))
        if not self.data:
            raise ContentUnavailableError("missing")
        return StoredObject(len(self.data), 1)

    async def read(
        self, bucket: str, key: str, obj: StoredObject, start: int, end: int
    ) -> AsyncIterator[bytes]:
        yield self.data[start : end + 1]


async def _owned(env: P6Env) -> tuple[Account, Account, str]:
    seller = await env.member("ownseller")
    buyer = await env.member("ownbuyer")
    await completed_purchase(env, seller, buyer, price=500 * RUPEE)
    library = await env.api.client.get("/v1/owned-items", headers=bearer(buyer.access_token))
    assert library.status_code == 200, library.text
    [item] = library.json()["data"]["items"]
    return seller, buyer, str(item["license_id"])


async def _open(env: P6Env, account: Account, licence: str) -> Any:
    return await env.api.client.post(
        f"/v1/owned-items/{licence}/open-session", headers=bearer(account.access_token)
    )


async def test_the_library_and_a_session_bound_stream(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        store = FakeStore()
        env.app.state.content_store = store
        _, buyer, licence = await _owned(env)
        library = (
            await env.api.client.get("/v1/owned-items", headers=bearer(buyer.access_token))
        ).json()["data"]
        item = library["items"][0]
        assert item["access_status"] == "ACTIVE"
        assert item["licence_status"] == "ACTIVE"
        assert item["can_open"] is True
        assert library["viewer"] == {
            "online_authorization_required": True,
            "offline_viewing_allowed": False,
            "screenshots_allowed": False,
            "screen_recording_allowed": False,
            "download_allowed": False,
            "share_allowed": False,
            "export_allowed": False,
            "open_with_allowed": False,
        }
        opened = await _open(env, buyer, licence)
        assert opened.status_code == 200, opened.text
        session = opened.json()["data"]
        [file] = session["files"]
        assert file["content_url"] == f"/v1/content-sessions/{session['session_id']}/files/1"
        # No bucket, object key or storage URL ever reaches the client.
        text = json.dumps([library, session])
        for leak in (APPROVED_BUCKET, "storage.googleapis", "X-Goog", "a/", "http"):
            assert leak not in text

        whole = await env.api.client.get(file["content_url"], headers=bearer(buyer.access_token))
        assert whole.status_code == 200
        assert whole.content == CONTENT
        assert whole.headers["cache-control"] == "no-store, private"
        assert whole.headers["content-disposition"] == "inline"
        assert whole.headers["x-content-type-options"] == "nosniff"
        assert store.calls[0][0] == APPROVED_BUCKET
        part = await env.api.client.get(
            file["content_url"],
            headers={**bearer(buyer.access_token), "Range": "bytes=10-19"},
        )
        assert part.status_code == 206
        assert part.content == CONTENT[10:20]
        assert part.headers["content-range"] == f"bytes 10-19/{len(CONTENT)}"
        beyond = await env.api.client.get(
            file["content_url"],
            headers={**bearer(buyer.access_token), "Range": "bytes=5000-"},
        )
        assert beyond.status_code == 416
        missing = await env.api.client.get(
            f"/v1/content-sessions/{session['session_id']}/files/2",
            headers=bearer(buyer.access_token),
        )
        assert missing.status_code == 404
        events = await execute(
            db_urls.migrator,
            "SELECT event_type FROM core.owned_item_access_events ORDER BY created_at",
        )
        assert [e[0] for e in events] == ["OPEN_SESSION_ISSUED", "CONTENT_SERVED"]


async def test_a_session_belongs_to_one_user_and_one_backend_session(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        env.app.state.content_store = FakeStore()
        seller, buyer, licence = await _owned(env)
        url = (await _open(env, buyer, licence)).json()["data"]["files"][0]["content_url"]
        # Another user (even the seller) sees nothing: not the item, not the session.
        assert (await _open(env, seller, licence)).status_code == 404
        assert (
            await env.api.client.get(url, headers=bearer(seller.access_token))
        ).status_code == 404
        assert (
            await env.api.client.get(
                f"/v1/owned-items/{licence}", headers=bearer(seller.access_token)
            )
        ).status_code == 404
        # The same user on another backend session: no reuse (tied to the app session, D-071).
        # Signing in again replaces the old session (one per account, D-076), which ends it.
        other = await env.api.auth.sign_in(buyer.phone)
        other_headers = bearer(other["tokens"]["access_token"])
        assert (await env.api.client.get(url, headers=other_headers)).status_code == 404
        assert (
            await env.api.client.get(url, headers=bearer(buyer.access_token))
        ).status_code == 401
        # Log-out ends access immediately.
        await env.api.client.post("/v1/auth/logout", headers=other_headers)
        assert (await env.api.client.get(url, headers=other_headers)).status_code == 401
        assert (await env.api.client.get(url)).status_code == 401


async def test_an_expired_session_must_be_opened_again(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        env.app.state.content_store = FakeStore()
        _, buyer, licence = await _owned(env)
        session = (await _open(env, buyer, licence)).json()["data"]
        await owner_sql(
            db_urls,
            "UPDATE core.content_sessions SET created_at = now() - interval '1 hour', "
            "expires_at = now() - interval '30 minutes'",
        )
        expired = await env.api.client.get(
            session["files"][0]["content_url"], headers=bearer(buyer.access_token)
        )
        assert expired.status_code == 403
        assert expired.json()["error"]["code"] == "ACCESS_GRANT_EXPIRED"
        assert (await _open(env, buyer, licence)).status_code == 200  # online re-authorization


async def test_revocation_denies_access_and_asks_for_a_purge(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        env.app.state.content_store = FakeStore()
        _, buyer, licence = await _owned(env)
        url = (await _open(env, buyer, licence)).json()["data"]["files"][0]["content_url"]
        synced = await env.api.client.post(
            f"/v1/owned-items/{licence}/sync-access", headers=bearer(buyer.access_token)
        )
        assert synced.json()["data"]["purge_required"] is False
        await owner_sql(
            db_urls,
            "UPDATE core.licenses SET status = 'REVOKED' WHERE public_id = :p",
            {"p": licence},
        )
        denied = await _open(env, buyer, licence)
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "LICENSE_INACTIVE"
        # An already-issued session stops working too: every request re-checks.
        stale = await env.api.client.get(url, headers=bearer(buyer.access_token))
        assert stale.status_code == 403
        synced = (
            await env.api.client.post(
                f"/v1/owned-items/{licence}/sync-access", headers=bearer(buyer.access_token)
            )
        ).json()["data"]
        assert synced["licence_status"] == "REVOKED"
        assert synced["purge_required"] is True
        reason = await scalar(
            env,
            "SELECT reason FROM core.owned_item_access_events WHERE event_type = 'OPEN_DENIED'",
        )
        assert reason == "LICENCE_INACTIVE"


async def test_a_restricted_account_or_product_cannot_open(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        env.app.state.content_store = FakeStore()
        _, buyer, licence = await _owned(env)
        buyer_id = await user_id(db_urls, buyer.public_id)
        await set_user_status(db_urls.migrator, "FROZEN", user_id=buyer_id)
        frozen = await _open(env, buyer, licence)
        assert frozen.status_code == 403
        assert frozen.json()["error"]["code"] == "ACCOUNT_RESTRICTED"
        await set_user_status(db_urls.migrator, "ACTIVE", user_id=buyer_id)
        await owner_sql(
            db_urls,
            "UPDATE core.products SET status = 'REMOVED' WHERE id = "
            "(SELECT product_id FROM core.licenses WHERE public_id = :p)",
            {"p": licence},
        )
        removed = await _open(env, buyer, licence)
        assert removed.status_code == 403
        assert removed.json()["error"]["code"] == "CONTENT_ACCESS_DENIED"


async def test_content_fails_closed_without_storage(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        env.app.state.content_store = None
        _, buyer, licence = await _owned(env)
        url = (await _open(env, buyer, licence)).json()["data"]["files"][0]["content_url"]
        assert (
            await env.api.client.get(url, headers=bearer(buyer.access_token))
        ).status_code == 503


async def test_the_database_binds_content_sessions(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer, licence = await _owned(env)
        rows = await execute(
            db_urls.migrator,
            "SELECT o.id, l.id, l.product_version_id FROM core.owned_items o "
            "JOIN core.licenses l ON l.id = o.license_id WHERE l.public_id = :p",
            {"p": licence},
        )
        owned_id, licence_id, version_id = rows[0]
        seller_id = await user_id(db_urls, seller.public_id)
        buyer_id = await user_id(db_urls, buyer.public_id)
        seller_session = await scalar(
            env, "SELECT id FROM core.user_sessions WHERE user_id = :u LIMIT 1", {"u": seller_id}
        )
        buyer_session = await scalar(
            env, "SELECT id FROM core.user_sessions WHERE user_id = :u LIMIT 1", {"u": buyer_id}
        )

        def insert(user: Any, session: Any, minutes: int) -> str:
            return (
                "INSERT INTO core.content_sessions (id, public_id, owned_item_id, user_id, "
                "user_session_id, license_id, product_version_id, expires_at) VALUES "
                f"(gen_random_uuid(), 'CSN-7F42K91QXM3A', '{owned_id}', '{user}', '{session}', "
                f"'{licence_id}', '{version_id}', now() + interval '{minutes} minutes')"
            )

        # Someone else's item, a session of another user, or a long-lived grant: refused.
        await expect_sqlstate(db_urls.app, insert(seller_id, seller_session, 5), CHECK_VIOLATION)
        await expect_sqlstate(db_urls.app, insert(buyer_id, seller_session, 5), CHECK_VIOLATION)
        await expect_sqlstate(db_urls.app, insert(buyer_id, buyer_session, 60), CHECK_VIOLATION)


async def test_content_streams_from_the_storage_emulator(
    db_urls: DbUrls, gcs_emulator: GcsEmulator
) -> None:
    async with p6_env(db_urls) as env:
        client = storage.Client(
            project="local",
            credentials=AnonymousCredentials(),  # type: ignore[no-untyped-call]
            client_options={"api_endpoint": gcs_emulator.endpoint},
        )
        bucket = client.bucket(APPROVED_BUCKET)
        if not bucket.exists():
            client.create_bucket(APPROVED_BUCKET)
        env.app.state.content_store = GcsContentStore(emulator_host=gcs_emulator.endpoint)
        _, buyer, licence = await _owned(env)
        key = await scalar(
            env,
            "SELECT f.object_key FROM core.product_files f JOIN core.licenses l "
            "ON l.product_version_id = f.product_version_id "
            "WHERE l.public_id = :p AND f.role = 'ORIGINAL'",
            {"p": licence},
        )
        payload = b"\x89PNG" + bytes(3000)
        client.bucket(APPROVED_BUCKET).blob(key).upload_from_string(payload)
        url = (await _open(env, buyer, licence)).json()["data"]["files"][0]["content_url"]
        whole = await env.api.client.get(url, headers=bearer(buyer.access_token))
        assert whole.status_code == 200
        assert whole.content == payload
        tail = await env.api.client.get(
            url, headers={**bearer(buyer.access_token), "Range": "bytes=-4"}
        )
        assert tail.status_code == 206
        assert tail.content == payload[-4:]
