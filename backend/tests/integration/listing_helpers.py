"""Helpers for the P5 integration tests.

**Test fixtures, never production paths.** P5 application code creates no licence and no
capacity lot (D-049 items 7 and 13). To exercise the RESALE gate and the capacity ledger, the
tests insert approved products and licences directly as the migrator (table owner), exactly
like P4 tests publish test policies, and issue lots through the real P6 interface
(``issue_lot_for_completed_purchase``) on the admin role. P8 control results are recorded only
through the P8 interface (``record_control_result``) on the admin role.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
from fastapi import FastAPI
from sqlalchemy import text

from strading.audit.writer import Actor
from strading.auth.staff import StaffPrincipal
from strading.core.ids import new_public_id, uuid7
from strading.db.engine import Database
from strading.listings import lifecycle
from strading.listings.capacity import CompletedPurchase, issue_lot_for_completed_purchase
from strading.listings.controls import P8_CONTROLS
from strading.listings.policies import STEP_UP_KEY
from strading.runtime_config import (
    CAPACITY_MODEL_KEY,
    POOLED_CAPACITY_FLAG,
    set_flag,
    set_remote_config,
)
from tests.integration.auth_helpers import Account, AuthApi, api_client, bearer, build_app
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute
from tests.integration.product_helpers import (
    CONSENT_POLICY,
    idem,
    publish,
    publish_test_policies,
)

ADMIN_ACTOR = Actor("ADMIN", "ADM-TEST")
# D-080 item 1: SUPER_ADMIN acts; ADMIN has no permission yet.
SUPER = StaffPrincipal("ADM-SUPER0000001", frozenset({"SUPER_ADMIN"}))
ADMIN = StaffPrincipal("ADM-ADMIN0000001", frozenset({"ADMIN"}))
RUPEE = 100


def sha(seed: str) -> str:
    return hashlib.sha256(seed.encode()).hexdigest()


async def user_id(db_urls: DbUrls, public_id: str) -> uuid.UUID:
    rows = await execute(
        db_urls.migrator, "SELECT id FROM core.users WHERE public_id = :p", {"p": public_id}
    )
    return uuid.UUID(str(rows[0][0]))


@dataclass(frozen=True)
class SeededProduct:
    product_id: uuid.UUID
    public_id: str
    version_id: uuid.UUID
    version_public_id: str


async def seed_product(
    db_urls: DbUrls,
    creator: uuid.UUID,
    *,
    status: str = "APPROVED",
    product_type: str = "PHOTO",
    origin: str = "ORIGINAL_CREATION",
    title: str = "Sunset over the ghats",
    open_case: bool = False,
) -> SeededProduct:
    """An approved (or pending) product with a READY version, a clean original and preview."""
    product_id, version_id, upload_id = uuid7(), uuid7(), uuid7()
    public_id, version_public_id = new_public_id("PRD"), new_public_id("VER")
    accepted = status in {"APPROVED", "FROZEN", "SUSPENDED"}
    statements: list[tuple[str, dict[str, Any]]] = [
        (
            "INSERT INTO core.products (id, public_id, creator_user_id, title, description, "
            "category, product_type) VALUES (:id, :pid, :creator, :title, 'Made by me.', :t, :t)",
            {
                "id": product_id,
                "pid": public_id,
                "creator": creator,
                "title": title,
                "t": product_type,
            },
        ),
        (
            "INSERT INTO core.rights_provenance (id, product_id, creator_user_id, "
            "current_rights_holder_user_id, origin_type, verification_status) VALUES "
            "(:id, :product, :creator, :creator, :origin, :verification)",
            {
                "id": uuid7(),
                "product": product_id,
                "creator": creator,
                "origin": origin,
                "verification": "ACCEPTED" if accepted else "PENDING",
            },
        ),
        (
            "INSERT INTO core.uploads (id, public_id, user_id, purpose, product_id, "
            "declared_content_type, declared_size_bytes, object_key, uploads_policy_version, "
            "status, expires_at, claimed_at) VALUES (:id, :pid, :creator, 'PRODUCT_FILE', "
            ":product, 'image/png', 1000, :key, 1, 'CLEAN', now() + interval '1 hour', now())",
            {
                "id": upload_id,
                "pid": new_public_id("UPL"),
                "creator": creator,
                "product": product_id,
                "key": f"q/{upload_id}",
            },
        ),
        (
            "INSERT INTO core.product_versions (id, public_id, product_id, version_no, "
            "upload_id, status, file_hash_sha256) VALUES (:id, :pid, :product, 1, :upload, "
            "'READY', :hash)",
            {
                "id": version_id,
                "pid": version_public_id,
                "product": product_id,
                "upload": upload_id,
                "hash": sha(str(version_id)),
            },
        ),
        (
            "INSERT INTO core.product_files (id, product_version_id, role, upload_id, bucket, "
            "object_key, mime_type_detected, size_bytes, sha256, status, scan_status) VALUES "
            "(:id, :version, 'ORIGINAL', :upload, 'test-uploads-approved', :key, 'image/png', "
            "1000, :hash, 'CLEAN', 'CLEAN')",
            {
                "id": uuid7(),
                "version": version_id,
                "upload": upload_id,
                "key": f"a/{version_id}",
                "hash": sha(str(version_id)),
            },
        ),
        (
            "INSERT INTO core.product_files (id, product_version_id, role, bucket, object_key, "
            "mime_type_detected, size_bytes, sha256, status, scan_status) VALUES (:id, "
            ":version, 'PREVIEW', 'test-product-previews', :key, 'image/jpeg', 100, :hash, "
            "'CLEAN', 'CLEAN')",
            {
                "id": uuid7(),
                "version": version_id,
                "key": f"p/{version_id}.jpg",
                "hash": sha(f"p{version_id}"),
            },
        ),
    ]
    moderation = {"APPROVED": "APPROVED", "PENDING_MODERATION": "PENDING"}.get(status, "APPROVED")
    statements.append(
        (
            "UPDATE core.products SET current_version_id = :version, status = :status, "
            "moderation_status = :moderation WHERE id = :id",
            {"version": version_id, "status": status, "moderation": moderation, "id": product_id},
        )
    )
    if open_case or status == "PENDING_MODERATION":
        statements.append(
            (
                "INSERT INTO core.moderation_cases (id, public_id, subject_type, product_id, "
                "reason) VALUES (:id, :pid, 'PRODUCT', :product, 'PRE_PUBLICATION_REVIEW')",
                {"id": uuid7(), "pid": new_public_id("CASE"), "product": product_id},
            )
        )
    async with database(db_urls.migrator) as db, db.transaction() as session:
        for sql, params in statements:
            await session.execute(text(sql), params)
    return SeededProduct(product_id, public_id, version_id, version_public_id)


async def stub_order(
    db_urls: DbUrls,
    *,
    buyer: uuid.UUID,
    seller: uuid.UUID,
    product: SeededProduct,
    status: str = "COMPLETED",
    amount_paise: int = 10_100,
) -> uuid.UUID:
    """A bare order row for P5 fixtures that need a real ``core.orders`` reference (the foreign
    keys added by migration 0008). Test fixture only: written as the table owner with triggers
    and foreign-key checks off (``session_replication_role = replica``), never a P6 path."""
    order_id = uuid7()
    async with database(db_urls.migrator) as db, db.transaction() as session:
        await session.execute(text("SET LOCAL session_replication_role = replica"))
        await session.execute(
            text(
                "INSERT INTO core.orders (id, public_id, buyer_user_id, seller_user_id, "
                "listing_id, product_id, product_version_id, listing_type, amount_paise, "
                "payment_route, status, hold_token, licence_type_code, "
                "licence_type_policy_version, reward_config_snapshot, reward_policy_version, "
                "purchase_reward_paise, seller_bonus_paise, order_policy_version, "
                "consent_policy_version, fee_policy_version, lock_expires_at) VALUES (:id, "
                ":pid, :buyer, :seller, :listing, :product, :version, 'ORIGINAL', :amount, "
                "'UPI', :status, gen_random_uuid(), 'PERSONAL_RESALE', 1, '{}'::jsonb, 1, 0, "
                "0, 1, 1, 1, "
                "now() + interval '1 hour')"
            ),
            {
                "id": order_id,
                "pid": new_public_id("ORD"),
                "buyer": buyer,
                "seller": seller,
                "listing": uuid7(),
                "product": product.product_id,
                "version": product.version_id,
                "amount": amount_paise,
                "status": status,
            },
        )
    return order_id


@dataclass(frozen=True)
class SeededLicence:
    licence_id: uuid.UUID
    public_id: str
    order_id: uuid.UUID


async def seed_licence(
    db_urls: DbUrls,
    grantee: uuid.UUID,
    product: SeededProduct,
    *,
    grantor: uuid.UUID,
    code: str = "PERSONAL_RESALE",
    status: str = "ACTIVE",
) -> SeededLicence:
    """A platform licence as P6 finalization would issue it (test fixture only)."""
    resale = code == "PERSONAL_RESALE"
    licence_id, public_id = uuid7(), new_public_id("LIC")
    order_id = await stub_order(db_urls, buyer=grantee, seller=grantor, product=product)
    await execute(
        db_urls.migrator,
        "INSERT INTO core.licenses (id, public_id, product_id, product_version_id, "
        "grantor_user_id, grantee_user_id, original_order_id, licence_type_code, "
        "licence_type_policy_version, permitted_actions, resale_allowed, transfer_allowed, "
        "derivative_creation_allowed, derivative_resale_allowed, status) VALUES (:id, :pid, "
        ":product, :version, :grantor, :grantee, :order, :code, 1, CAST(:actions AS jsonb), "
        ":resale, :resale, false, false, :status)",
        {
            "id": licence_id,
            "pid": public_id,
            "product": product.product_id,
            "version": product.version_id,
            "grantor": grantor,
            "grantee": grantee,
            "order": order_id,
            "code": code,
            "actions": json.dumps(["VIEW_IN_APP", "PERSONAL_USE"]),
            "resale": resale,
            "status": status,
        },
    )
    return SeededLicence(licence_id, public_id, order_id)


async def issue_lot(
    db_urls: DbUrls,
    buyer: uuid.UUID,
    licence: SeededLicence,
    *,
    principal_paise: int,
    reward_paise: int,
    order_status: str = "COMPLETED",
) -> str | None:
    """Issue a lot through the real P6 interface, on the admin role."""
    async with database(db_urls.admin) as db, db.transaction() as session:
        return await issue_lot_for_completed_purchase(
            session,
            CompletedPurchase(
                order_id=licence.order_id,
                order_status=order_status,
                buyer_user_id=buyer,
                license_id=licence.licence_id,
                purchase_amount_paise=principal_paise,
                reward_paise=reward_paise,
            ),
            actor=ADMIN_ACTOR,
        )


# General tests stay below the large-value step-up (owner, D-064 item 6); the seeded
# Rs 5,000 threshold is restored and covered by test_listing_step_up.py.
GENERAL_TEST_STEP_UP_THRESHOLD = 1_000_001


async def raise_step_up_threshold(db_urls: DbUrls) -> None:
    await publish(db_urls, STEP_UP_KEY, {"threshold_paise": GENERAL_TEST_STEP_UP_THRESHOLD})


async def enable_pooled(db_urls: DbUrls) -> None:
    """Pooled capacity through the real P2 configuration rules (flag first, then the model)."""
    async with database(db_urls.admin) as db, db.transaction() as session:
        await set_flag(
            session,
            key=POOLED_CAPACITY_FLAG,
            value=True,
            actor=ADMIN_ACTOR,
            reason="integration test",
            environment="test",
        )
        await set_remote_config(
            session, key=CAPACITY_MODEL_KEY, value="POOLED", actor=ADMIN_ACTOR, reason="test"
        )


async def pass_p8_controls(db_urls: DbUrls, listing_public_id: str) -> str:
    """Stand-in for P8: record every P8 control as passed through the P8 interface."""
    status = ""
    async with database(db_urls.admin) as db, db.transaction() as session:
        listing_id: uuid.UUID = (
            await session.execute(
                text("SELECT id FROM core.listings WHERE public_id = :p"), {"p": listing_public_id}
            )
        ).scalar_one()
        for code in P8_CONTROLS:
            status = await lifecycle.record_control_result(
                session,
                listing_id=listing_id,
                control_code=code,
                result="PASSED",
                source="TEST_P8",
                actor=ADMIN_ACTOR,
            )
    return status


async def listing_uuid(db_urls: DbUrls, public_id: str) -> uuid.UUID:
    rows = await execute(
        db_urls.migrator, "SELECT id FROM core.listings WHERE public_id = :p", {"p": public_id}
    )
    return uuid.UUID(str(rows[0][0]))


def later(minutes: int = 15) -> datetime:
    return datetime.now(UTC) + timedelta(minutes=minutes)


class ListingsApi:
    def __init__(self, auth: AuthApi) -> None:
        self.auth = auth
        self.client = auth.client

    async def member(self, phone: str, username: str) -> Account:
        """A signed-up account that accepted the test consent documents (can_sell, can_buy)."""
        account = await self.auth.sign_up(phone, username)
        for document, version in CONSENT_POLICY["documents"].items():
            response = await self.client.post(
                "/v1/consents",
                json={"document_type": document, "version": version},
                headers=bearer(account.access_token),
            )
            assert response.status_code == 200, response.text
        return account

    async def call(
        self, method: str, path: str, account: Account, *, json: Any = None, key: bool = False
    ) -> httpx2.Response:
        headers = {**bearer(account.access_token), **(idem() if key else {})}
        return await self.client.request(method, path, json=json, headers=headers)

    async def create(self, account: Account, body: dict[str, Any]) -> httpx2.Response:
        return await self.call("POST", "/v1/listings", account, json=body, key=True)

    async def original(
        self, account: Account, product: SeededProduct, price: int, **extra: Any
    ) -> httpx2.Response:
        body = {
            "listing_type": "ORIGINAL",
            "product_id": product.public_id,
            "licence_type_code": "PERSONAL_RESALE",
            "price_paise": price,
            **extra,
        }
        return await self.create(account, body)

    async def resale(self, account: Account, licence: SeededLicence, price: int) -> httpx2.Response:
        body = {
            "listing_type": "RESALE",
            "source_license_id": licence.public_id,
            "price_paise": price,
        }
        return await self.create(account, body)

    async def publish(self, account: Account, listing_id: str) -> httpx2.Response:
        return await self.call("POST", f"/v1/listings/{listing_id}/publish", account, key=True)

    async def cancel(self, account: Account, listing_id: str) -> httpx2.Response:
        return await self.call("POST", f"/v1/listings/{listing_id}/cancel", account, key=True)

    async def preview(self, account: Account, body: dict[str, Any]) -> httpx2.Response:
        return await self.call("POST", "/v1/listings/resale-preview", account, json=body)

    async def discover(self, account: Account, query: str = "") -> httpx2.Response:
        return await self.call("GET", f"/v1/listings{query}", account)


@dataclass
class P5Env:
    api: ListingsApi
    app: FastAPI
    db: Database
    db_urls: DbUrls


@asynccontextmanager
async def p5_env(db_urls: DbUrls, *, consent: bool = True) -> AsyncIterator[P5Env]:
    await publish_test_policies(db_urls, consent=consent, uploads=False)
    await raise_step_up_threshold(db_urls)
    async with database(db_urls.app, pool_size=20) as db:
        app = build_app(db)
        async with api_client(app) as auth:
            yield P5Env(ListingsApi(auth), app, db, db_urls)
