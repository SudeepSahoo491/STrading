"""Helpers for the P6 integration tests (orders, evidence, verification, timers).

**Test fixtures, never production paths:**

* the consent and ``uploads.rules`` policies below are test values (the owner publishes the
  real ones; payment uploads fail closed until then);
* ``simulate_media`` writes exactly what the media-processor writes for a payment screenshot
  (evidence file, OCR and integrity rows, the upload status), **on the media role**, so the
  tests exercise the real grants; the real processor runs in ``test_evidence_pipeline``;
* ``owner_sql`` moves clocks back as the table owner with triggers off (time travel), because
  order facts such as ``lock_expires_at`` are immutable for every role by design.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx2
from fastapi import FastAPI
from sqlalchemy import text

from strading.auth.capabilities import CONSENT_POLICY_KEY
from strading.core.ids import new_public_id, uuid7
from strading.db.engine import Database
from strading.payments import jobs
from strading.products.policies import UPLOAD_RULES_KEY
from tests.integration.auth_helpers import (
    INTEGRITY,
    Account,
    api_client,
    bearer,
    build_app,
    emulator_token,
)
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute
from tests.integration.listing_helpers import (
    ListingsApi,
    enable_pooled,
    issue_lot,
    pass_p8_controls,
    raise_step_up_threshold,
    seed_licence,
    seed_product,
    user_id,
)
from tests.integration.product_helpers import CONSENT_POLICY, UPLOAD_RULES, idem, publish

MB = 1024 * 1024
RUPEE = 100
P6_UPLOAD_RULES: dict[str, Any] = {
    **UPLOAD_RULES,
    "payment_evidence": {"image/png": 5 * MB, "image/jpeg": 5 * MB},
    "payment_qr": {"image/png": 2 * MB},
    "additional_evidence": {"image/png": 5 * MB, "application/pdf": 5 * MB},
}
UTR = "412345678901"


def phone(n: int) -> str:
    return f"+91987654{n:04d}"


async def publish_p6_policies(db_urls: DbUrls) -> None:
    await publish(db_urls, CONSENT_POLICY_KEY, CONSENT_POLICY)
    await publish(db_urls, UPLOAD_RULES_KEY, P6_UPLOAD_RULES)


async def owner_sql(db_urls: DbUrls, sql: str, params: dict[str, Any] | None = None) -> None:
    """Run ``sql`` as the table owner with triggers off (test time travel only)."""
    async with database(db_urls.migrator) as db, db.transaction() as session:
        await session.execute(text("SET LOCAL session_replication_role = replica"))
        await session.execute(text(sql), params or {})


async def seed_user(db_urls: DbUrls, username: str) -> uuid.UUID:
    """A bare user row (for capacity fixtures that need a third party)."""
    uid = uuid7()
    await execute(
        db_urls.migrator,
        "INSERT INTO core.users (id, public_id, username, phone_encrypted, phone_key_version, "
        "phone_lookup_hash, phone_hmac_key_version, phone_last4) VALUES (:id, :pid, :u, '\\x00', "
        "1, :h, 1, '0000')",
        {"id": uid, "pid": new_public_id("USR"), "u": username, "h": secrets.token_bytes(16)},
    )
    return uid


async def run_jobs(db_urls: DbUrls) -> dict[str, object]:
    async with database(db_urls.admin) as admin:
        return await jobs.run_once(admin)


@dataclass(frozen=True)
class OcrStub:
    status: str = "READ"
    utr: str | None = UTR
    utr_confidence: int | None = 92
    amount_paise: int | None = None  # defaults to the typed amount
    amount_confidence: int | None = 90
    route: str | None = "UPI"
    route_confidence: int | None = 85


async def simulate_media(
    db_urls: DbUrls,
    upload_public_id: str,
    *,
    status: str = "CLEAN",
    rejection: str = "MALWARE_DETECTED",
    ocr: OcrStub | None = None,
    integrity: tuple[str, int] = ("CLEAN", 0),
    sha256: str | None = None,
    phash: int | None = None,
) -> uuid.UUID:
    """What the media-processor writes for one payment screenshot, on the media role."""
    upload = (
        await execute(
            db_urls.media,
            "SELECT id, user_id, order_id, purpose FROM core.uploads WHERE public_id = :p",
            {"p": upload_public_id},
        )
    )[0]
    file_id = uuid7()
    async with database(db_urls.media) as db, db.transaction() as session:
        if status == "CLEAN":
            await session.execute(
                text(
                    "INSERT INTO core.evidence_files (id, upload_id, purpose, order_id, "
                    "uploader_user_id, bucket, object_key, mime_type_detected, size_bytes, sha256, "
                    "phash, status, scan_status, scan_detail) VALUES (:id, :upload, :purpose, "
                    ":order, :user, 'it-uploads-approved', :key, 'image/png', 1000, :sha, :phash, "
                    "'CLEAN', 'CLEAN', 'test')"
                ),
                {
                    "id": file_id,
                    "upload": upload[0],
                    "purpose": upload[3],
                    "order": upload[2],
                    "user": upload[1],
                    "key": f"payment-evidence/{upload_public_id}/original",
                    "sha": sha256 or hashlib.sha256(upload_public_id.encode()).hexdigest(),
                    "phash": phash if phash is not None else secrets.randbits(62),
                },
            )
            if ocr is not None:
                await session.execute(
                    text(
                        "INSERT INTO core.evidence_ocr_results (id, evidence_file_id, engine, "
                        "engine_version, status, utr_value, utr_confidence, amount_paise, "
                        "amount_confidence, route_value, route_confidence, mean_confidence) VALUES "
                        "(:id, :file, 'tesseract', 'tesseract 5.3.0', :status, :utr, :utr_c, "
                        ":amount, :amount_c, :route, :route_c, 88)"
                    ),
                    {
                        "id": uuid7(),
                        "file": file_id,
                        "status": ocr.status,
                        "utr": ocr.utr,
                        "utr_c": ocr.utr_confidence,
                        "amount": ocr.amount_paise,
                        "amount_c": ocr.amount_confidence,
                        "route": ocr.route,
                        "route_c": ocr.route_confidence,
                    },
                )
            await session.execute(
                text(
                    "INSERT INTO core.evidence_integrity_results (id, evidence_file_id, "
                    "analysis_version, status, risk_score) VALUES (:id, :file, '1', :s, :score)"
                ),
                {"id": uuid7(), "file": file_id, "s": integrity[0], "score": integrity[1]},
            )
        else:
            await session.execute(
                text(
                    "INSERT INTO core.evidence_files (id, upload_id, purpose, order_id, "
                    "uploader_user_id, bucket, object_key, status, scan_status, rejection_reason) "
                    "VALUES (:id, :upload, :purpose, :order, :user, 'it-uploads-quarantine', "
                    "'q/x', "
                    ":status, :scan, :reason)"
                ),
                {
                    "id": file_id,
                    "upload": upload[0],
                    "purpose": upload[3],
                    "order": upload[2],
                    "user": upload[1],
                    "status": status,
                    "scan": "INFECTED" if rejection == "MALWARE_DETECTED" else "NOT_SCANNED",
                    "reason": rejection,
                },
            )
        await session.execute(
            text(
                "UPDATE core.uploads SET status = :status, rejection_reason = :reason, "
                "processed_at = now() WHERE id = :id"
            ),
            {
                "status": status,
                "reason": None if status == "CLEAN" else rejection,
                "id": upload[0],
            },
        )
    return file_id


class OrdersApi(ListingsApi):
    async def step_up(self, account: Account) -> None:
        response = await self.client.post(
            "/v1/auth/step-up",
            json={"firebase_id_token": emulator_token(account.phone)},
            headers={**bearer(account.access_token), **INTEGRITY},
        )
        assert response.status_code == 200, response.text

    async def post(
        self, path: str, account: Account, body: Any = None, *, key: bool = True
    ) -> httpx2.Response:
        headers = {**bearer(account.access_token), **INTEGRITY, **(idem() if key else {})}
        return await self.client.post(path, json=body, headers=headers)

    async def get(self, path: str, account: Account) -> httpx2.Response:
        return await self.client.get(path, headers=bearer(account.access_token))

    async def patch(self, path: str, account: Account, body: Any = None) -> httpx2.Response:
        headers = {**bearer(account.access_token), **INTEGRITY, **idem()}
        return await self.client.patch(path, json=body, headers=headers)

    async def destination(self, account: Account, body: dict[str, Any]) -> httpx2.Response:
        # D-130: no step-up; the seller's own session is the proof.
        return await self.post("/v1/payment-destinations", account, body)

    async def attach(
        self, account: Account, listing_id: str, destination_ids: list[str]
    ) -> httpx2.Response:
        headers = {**bearer(account.access_token), **idem()}
        return await self.client.put(
            f"/v1/listings/{listing_id}/payment-destinations",
            json={"destination_ids": destination_ids},
            headers=headers,
        )

    async def order(self, account: Account, listing_id: str, route: str = "UPI") -> httpx2.Response:
        return await self.post(
            "/v1/orders", account, {"listing_id": listing_id, "payment_route": route}
        )

    async def evidence_upload(self, account: Account, order_id: str) -> httpx2.Response:
        return await self.post(
            f"/v1/orders/{order_id}/evidence-uploads",
            account,
            {"content_type": "image/png", "file_name": "payment.png", "size_bytes": 1000},
        )

    async def submit(
        self,
        account: Account,
        order_id: str,
        role: str,
        *,
        upload_id: str,
        utr: str = UTR,
        amount_paise: int | None,
        route: str = "UPI",
    ) -> httpx2.Response:
        path = "buyer-payment-evidence" if role == "BUYER" else "seller-payment-evidence"
        return await self.post(
            f"/v1/orders/{order_id}/{path}",
            account,
            {
                "utr": utr,
                "amount_paise": amount_paise,
                "payment_route": route,
                "upload_id": upload_id,
            },
        )

    async def cancel(
        self, account: Account, order_id: str, reason: str = "CHANGED_MIND"
    ) -> httpx2.Response:
        return await self.post(f"/v1/orders/{order_id}/cancel", account, {"reason_code": reason})


@dataclass
class P6Env:
    api: OrdersApi
    app: FastAPI
    db: Database
    db_urls: DbUrls
    counter: list[int] = field(default_factory=lambda: [0])

    def next_phone(self) -> str:
        self.counter[0] += 1
        return phone(self.counter[0])

    async def member(self, name: str) -> Account:
        return await self.api.member(self.next_phone(), name)


async def open_promotion(db_urls: DbUrls) -> None:
    """Reopen the first-1000 campaign with all 1000 slots (test fixture, owner path with
    triggers off). The template database starts with it closed (``conftest``)."""
    await owner_sql(
        db_urls,
        "UPDATE core.promotion_campaigns SET remaining_slots = total_slots, status = 'OPEN', "
        "starts_at = now() - interval '1 day' WHERE code = 'FIRST_1000'",
    )


@asynccontextmanager
async def p6_env(db_urls: DbUrls, *, promotion: bool = False) -> AsyncIterator[P6Env]:
    await publish_p6_policies(db_urls)
    await raise_step_up_threshold(db_urls)
    await enable_pooled(db_urls)
    if promotion:
        await open_promotion(db_urls)
    async with database(db_urls.app, pool_size=20) as db:
        app = build_app(db)
        async with api_client(app) as auth:
            yield P6Env(OrdersApi(auth), app, db, db_urls)


async def fund_capacity(env: P6Env, seller: Account, amount_paise: int) -> None:
    """Resale capacity for the seller's ORIGINAL listings (POOLED), from a third party."""
    seller_id = await user_id(env.db_urls, seller.public_id)
    mint = await seed_user(env.db_urls, f"mint{secrets.token_hex(3)}")
    product = await seed_product(env.db_urls, mint, title="Capacity source")
    licence = await seed_licence(env.db_urls, seller_id, product, grantor=mint)
    assert await issue_lot(
        env.db_urls, seller_id, licence, principal_paise=amount_paise, reward_paise=0
    )


async def upi_destination(env: P6Env, seller: Account, vpa: str | None = None) -> str:
    vpa = vpa or f"seller{secrets.token_hex(3)}@okaxis"
    response = await env.api.destination(seller, {"type": "UPI", "upi_vpa": vpa})
    assert response.status_code == 201, response.text
    return str(response.json()["data"]["destination_id"])


async def listing_for_sale(
    env: P6Env,
    seller: Account,
    *,
    price: int = 2129 * RUPEE,
    destinations: list[str] | None = None,
    licence_type: str = "PERSONAL_RESALE",
) -> str:
    """A published ORIGINAL listing with at least one payment destination attached."""
    await fund_capacity(env, seller, price)
    seller_id = await user_id(env.db_urls, seller.public_id)
    product = await seed_product(env.db_urls, seller_id)
    created = await env.api.original(seller, product, price, licence_type_code=licence_type)
    assert created.status_code == 201, created.text
    listing = str(created.json()["data"]["listing_id"])
    assert (await env.api.publish(seller, listing)).status_code == 200
    assert await pass_p8_controls(env.db_urls, listing) == "PUBLISHED"
    ids = destinations or [await upi_destination(env, seller)]
    attached = await env.api.attach(seller, listing, ids)
    assert attached.status_code == 200, attached.text
    return listing


async def create_order(
    env: P6Env, buyer: Account, listing: str, route: str = "UPI"
) -> dict[str, Any]:
    response = await env.api.order(buyer, listing, route)
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()["data"]
    return data


async def submit_evidence(
    env: P6Env,
    account: Account,
    order_id: str,
    role: str,
    *,
    amount_paise: int | None,
    utr: str = UTR,
    route: str = "UPI",
    ocr: OcrStub | None = None,
    integrity: tuple[str, int] = ("CLEAN", 0),
    media_status: str = "CLEAN",
    sha256: str | None = None,
    phash: int | None = None,
    accept: bool = True,
) -> str:
    """Upload grant → submission (API) → media output (media role) → acceptance job."""
    grant = await env.api.evidence_upload(account, order_id)
    assert grant.status_code == 201, grant.text
    upload_id = str(grant.json()["data"]["upload_id"])
    submitted = await env.api.submit(
        account,
        order_id,
        role,
        upload_id=upload_id,
        utr=utr,
        amount_paise=amount_paise,
        route=route,
    )
    assert submitted.status_code == 201, submitted.text
    stub = ocr if ocr is not None else OcrStub(utr=utr, amount_paise=amount_paise)
    if stub.amount_paise is None and ocr is None:
        stub = OcrStub(utr=utr, amount_paise=amount_paise)
    await simulate_media(
        env.db_urls,
        upload_id,
        status=media_status,
        ocr=stub,
        integrity=integrity,
        sha256=sha256,
        phash=phash,
    )
    if accept:
        await run_jobs(env.db_urls)
    return upload_id


async def order_row(env: P6Env, order_public_id: str) -> dict[str, Any]:
    rows = await execute(
        env.db_urls.migrator,
        "SELECT id, status, buyer_evidence_status, seller_evidence_status, frozen_from_status, "
        "listing_id, seller_evidence_clock_started_at FROM core.orders WHERE public_id = :p",
        {"p": order_public_id},
    )
    keys = (
        "id",
        "status",
        "buyer_evidence_status",
        "seller_evidence_status",
        "frozen_from_status",
        "listing_id",
        "clock",
    )
    return dict(zip(keys, rows[0], strict=True))


async def scalar(env: P6Env, sql: str, params: dict[str, Any] | None = None) -> Any:
    rows = await execute(env.db_urls.migrator, sql, params)
    return rows[0][0] if rows else None
