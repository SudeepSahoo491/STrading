"""Owned Things (PDF §30, §45; owner decisions D-071, D-099).

The server stays authoritative: every open and every byte re-checks the licence, the owned
item, the account and the product; a content session lives minutes and is bound to the user
**and** backend session (no device binding); the bytes come from the API itself with
``no-store`` and never as a storage URL; revocation shows up on sync. Since D-099 the session is
the one-time delivery into the app's encrypted store: the app confirms it with the recorded
SHA-256, the item then opens offline on the device and is not delivered again, and the server
copy of the original is kept while sales, owed deliveries or resale may still need it.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import google.cloud.storage as storage  # noqa: PLR0402 - typed namespace (D-127)
import pytest
from google.auth.credentials import AnonymousCredentials

from strading.owned.content_store import (
    ContentUnavailableError,
    GcsContentStore,
    StoredObject,
)
from strading.owned.retention import StorageDeleteError, retention_pass
from tests.integration.auth_helpers import Account, bearer
from tests.integration.conftest import DbUrls, GcsEmulator
from tests.integration.db_helpers import database, execute, expect_sqlstate, set_user_status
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
        assert item["delivery_status"] == "PENDING"
        assert library["viewer"] == {
            "online_authorization_required": False,
            "offline_viewing_allowed": True,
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
        # The trusted hash recorded when the file was checked (D-099).
        recorded = await execute(
            db_urls.migrator, "SELECT sha256 FROM core.product_files WHERE role = 'ORIGINAL'"
        )
        assert file["sha256"] in {r[0] for r in recorded}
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


# ---------------------------------------------------------------- D-099 device delivery
async def _receipt(
    env: P6Env, account: Account, licence: str, session_id: str, files: list[dict[str, Any]]
) -> Any:
    return await env.api.client.post(
        f"/v1/owned-items/{licence}/delivery-receipt",
        headers=bearer(account.access_token),
        json={"session_id": session_id, "files": files},
    )


async def _deliver(env: P6Env, buyer: Account, licence: str) -> dict[str, Any]:
    session: dict[str, Any] = (await _open(env, buyer, licence)).json()["data"]
    confirmed = await _receipt(
        env,
        buyer,
        licence,
        session["session_id"],
        [{"index": f["index"], "sha256": f["sha256"]} for f in session["files"]],
    )
    assert confirmed.status_code == 200, confirmed.text
    return session


async def _events(db_urls: DbUrls) -> list[str]:
    rows = await execute(
        db_urls.migrator,
        "SELECT event_type FROM core.owned_item_access_events ORDER BY created_at, id",
    )
    return [r[0] for r in rows]


async def test_a_verified_delivery_is_recorded_once_and_not_repeated(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        env.app.state.content_store = FakeStore()
        _, buyer, licence = await _owned(env)
        session = (await _open(env, buyer, licence)).json()["data"]
        [file] = session["files"]
        body = await env.api.client.get(file["content_url"], headers=bearer(buyer.access_token))
        assert body.status_code == 200
        receipt = [{"index": 1, "sha256": file["sha256"]}]

        confirmed = await _receipt(env, buyer, licence, session["session_id"], receipt)
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["data"]["delivery_status"] == "DELIVERED"
        # A retry (lost answer, duplicate callback) changes nothing.
        again = await _receipt(env, buyer, licence, session["session_id"], receipt)
        assert again.status_code == 200
        library = await env.api.client.get("/v1/owned-items", headers=bearer(buyer.access_token))
        assert library.json()["data"]["items"][0]["delivery_status"] == "DELIVERED"
        assert await scalar(env, "SELECT count(*) FROM core.owned_item_deliveries") == 1

        # The item now opens on the device only: no new session, no more bytes.
        reopened = await _open(env, buyer, licence)
        assert reopened.status_code == 409
        assert reopened.json()["error"]["message"] == "This item is already on your device."
        bytes_again = await env.api.client.get(
            file["content_url"], headers=bearer(buyer.access_token)
        )
        assert bytes_again.status_code == 409
        assert (await _events(db_urls)).count("DELIVERY_CONFIRMED") == 1
        assert "REDELIVERY_DENIED" in await _events(db_urls)
        # The record is append-only.
        await expect_sqlstate(
            db_urls.app, "DELETE FROM core.owned_item_deliveries", sqlstate="42501"
        )


async def test_a_corrupt_or_incomplete_receipt_is_rejected_and_stays_retryable(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        env.app.state.content_store = FakeStore()
        _, buyer, licence = await _owned(env)
        session = (await _open(env, buyer, licence)).json()["data"]
        good = session["files"][0]["sha256"]
        bad = ("0" if good[0] != "0" else "1") + good[1:]
        for files in (
            [{"index": 1, "sha256": bad}],  # corrupt bytes
            [{"index": 2, "sha256": good}],  # the wrong file
            [{"index": 1, "sha256": good}, {"index": 1, "sha256": good}],  # duplicated
        ):
            refused = await _receipt(env, buyer, licence, session["session_id"], files)
            assert refused.status_code == 409, refused.text
            assert refused.json()["error"]["code"] == "CONFLICT_STATE"
        malformed = await _receipt(
            env, buyer, licence, session["session_id"], [{"index": 1, "sha256": "x"}]
        )
        assert malformed.status_code == 422
        library = await env.api.client.get("/v1/owned-items", headers=bearer(buyer.access_token))
        assert library.json()["data"]["items"][0]["delivery_status"] == "PENDING"
        assert await scalar(env, "SELECT count(*) FROM core.owned_item_deliveries") == 0
        assert "DELIVERY_REJECTED" in await _events(db_urls)
        # The interrupted delivery is retried: a fresh session, then a good receipt.
        retry = await _deliver(env, buyer, licence)
        assert retry["session_id"] != session["session_id"]


async def test_only_the_buyer_after_a_delivery_session_can_confirm(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        env.app.state.content_store = FakeStore()
        seller, buyer, licence = await _owned(env)
        hash_ = await scalar(env, "SELECT sha256 FROM core.product_files WHERE role = 'ORIGINAL'")
        # No session was ever issued for this item.
        no_session = await _receipt(
            env, buyer, licence, "CSN-AAAAAAAAAAAA", [{"index": 1, "sha256": hash_}]
        )
        assert no_session.status_code == 409
        session = (await _open(env, buyer, licence)).json()["data"]
        # Someone else (the seller) cannot confirm the buyer's item.
        foreign = await _receipt(
            env, seller, licence, session["session_id"], [{"index": 1, "sha256": hash_}]
        )
        assert foreign.status_code == 404
        # A revoked licence cannot be confirmed either.
        await owner_sql(
            db_urls,
            "UPDATE core.licenses SET status = 'REVOKED' WHERE public_id = :p",
            {"p": licence},
        )
        revoked = await _receipt(
            env, buyer, licence, session["session_id"], [{"index": 1, "sha256": hash_}]
        )
        assert revoked.status_code == 403
        assert revoked.json()["error"]["code"] == "LICENSE_INACTIVE"


class RecordingStore:
    """The retention pass's storage: records deletions, or fails while ``fail`` is set."""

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


_BOUGHT = "(SELECT product_id FROM core.licenses WHERE public_id = :p)"


async def _set_product(db_urls: DbUrls, licence: str, status: str) -> None:
    await owner_sql(
        db_urls,
        f"UPDATE core.products SET status = :s WHERE id = {_BOUGHT}",
        {"p": licence, "s": status},
    )


async def _end_product_and_resale(db_urls: DbUrls, licence: str) -> None:
    await _set_product(db_urls, licence, "REMOVED")
    await owner_sql(db_urls, "UPDATE core.licenses SET resale_allowed = false")


async def test_the_server_copy_stays_while_sales_deliveries_or_resale_need_it(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        env.app.state.content_store = FakeStore()
        _, buyer, licence = await _owned(env)
        store = RecordingStore()
        # The product can still be listed again: kept.
        assert (await _retention(db_urls, store))["originals_deleted"] == 0
        # Ended, but the buyer has not received it yet ("keep until delivered"): kept.
        await _end_product_and_resale(db_urls, licence)
        assert (await _retention(db_urls, store))["originals_deleted"] == 0
        # Delivered, but the licence permits resale (the next buyer needs the copy): kept.
        await _set_product(db_urls, licence, "APPROVED")
        await owner_sql(db_urls, "UPDATE core.licenses SET resale_allowed = true")
        await _deliver(env, buyer, licence)
        await _set_product(db_urls, licence, "REMOVED")
        assert (await _retention(db_urls, store))["originals_deleted"] == 0
        # An open listing of the same version also keeps it.
        await owner_sql(db_urls, "UPDATE core.licenses SET resale_allowed = false")
        await owner_sql(db_urls, "UPDATE core.listings SET status = 'PUBLISHED'")
        assert (await _retention(db_urls, store))["originals_deleted"] == 0
        assert store.deleted == []
        assert await scalar(env, "SELECT count(*) FROM core.product_file_retention_events") == 0


async def test_an_ended_product_loses_only_its_original_after_the_last_delivery(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        env.app.state.content_store = FakeStore()
        _, buyer, licence = await _owned(env)
        await _deliver(env, buyer, licence)
        await _end_product_and_resale(db_urls, licence)
        store = RecordingStore()
        store.fail = True
        failed = await _retention(db_urls, store)
        assert failed == {
            "originals_deleted": 0,
            "originals_delete_failed": 1,
            "previews_deleted": 0,
            "previews_delete_failed": 0,
        }
        assert await execute(
            db_urls.migrator,
            "SELECT event_type, attempt_no, error FROM core.product_file_retention_events",
        ) == [("DELETE_FAILED", 1, "STORAGE_ERROR")]

        store.fail = False
        done = await _retention(db_urls, store)
        assert done == {
            "originals_deleted": 1,
            "originals_delete_failed": 0,
            "previews_deleted": 0,
            "previews_delete_failed": 0,
        }
        [(bucket, key)] = store.deleted
        assert bucket == APPROVED_BUCKET
        assert key.startswith("a/")
        assert await execute(
            db_urls.migrator,
            "SELECT e.event_type, e.attempt_no, e.error, f.role, f.sha256 IS NOT NULL "
            "FROM core.product_file_retention_events e "
            "JOIN core.product_files f ON f.id = e.product_file_id ORDER BY e.attempt_no",
        ) == [
            ("DELETE_FAILED", 1, "STORAGE_ERROR", "ORIGINAL", True),
            ("DELETED", 2, None, "ORIGINAL", True),
        ]
        # The preview, the product, its version and files, the hash and the business records
        # remain; nothing was rewritten.
        for table in (
            "core.products",
            "core.product_versions",
            "core.product_files",
            "core.licenses",
            "core.orders",
        ):
            assert await scalar(env, f"SELECT count(*) FROM {table}") >= 1
        assert (
            await scalar(
                env,
                "SELECT count(*) FROM audit.audit_logs "
                "WHERE action = 'product_file.original_deleted'",
            )
            == 1
        )
        # Nothing is left to do: a further pass changes nothing.
        assert (await _retention(db_urls, store))["originals_deleted"] == 0
        # A preview never gets a retention event, and a deletion is final.
        preview = await scalar(env, "SELECT id FROM core.product_files WHERE role = 'PREVIEW'")
        await expect_sqlstate(
            db_urls.admin,
            "INSERT INTO core.product_file_retention_events (id, product_file_id, event_type, "
            f"attempt_no) VALUES (gen_random_uuid(), '{preview}', 'DELETED', 1)",
            sqlstate="23514",
        )
        original = await scalar(
            env,
            "SELECT product_file_id FROM core.product_file_retention_events "
            "WHERE event_type = 'DELETED'",
        )
        await expect_sqlstate(
            db_urls.admin,
            "INSERT INTO core.product_file_retention_events (id, product_file_id, event_type, "
            f"attempt_no, error) VALUES (gen_random_uuid(), '{original}', 'DELETE_FAILED', 3, "
            "'STORAGE_ERROR')",
            sqlstate="23514",
        )
        await expect_sqlstate(
            db_urls.admin, "DELETE FROM core.product_file_retention_events", sqlstate="42501"
        )
