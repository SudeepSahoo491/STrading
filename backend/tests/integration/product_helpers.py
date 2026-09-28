"""Helpers for the P4 integration tests: explicit test policies, a product API client, real
signed-URL uploads to the storage emulator and an in-process media worker.

The policies below are **test fixtures**, not proposed production values: uploads.rules and
the consent mapping are owner decisions (D-048 item 3, Q-040) and are never seeded.
"""

from __future__ import annotations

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
from strading.auth.capabilities import CONSENT_POLICY_KEY
from strading.db.engine import Database
from strading.media.clamav import ClamdScanner, MalwareScanner
from strading.media.consumer import EventConsumer
from strading.media.objects import ObjectStore
from strading.media.processor import MediaConfig, MediaProcessor
from strading.media.tools import ToolRunner
from strading.media.worker import process_pending
from strading.products.policies import UPLOAD_RULES_KEY
from strading.runtime_config import publish_policy_version
from tests.integration.auth_helpers import Account, AuthApi, api_client, bearer, build_app
from tests.integration.conftest import Clamd, DbUrls, GcsEmulator
from tests.integration.db_helpers import database

BUCKETS = {
    "storage_bucket_quarantine": "it-uploads-quarantine",
    "storage_bucket_approved": "it-uploads-approved",
    "storage_bucket_previews": "it-product-previews",
}
CONSENT_POLICY: dict[str, Any] = {
    "documents": {"TERMS": "t-1", "PRIVACY": "p-1"},
    "capabilities": {
        "can_buy": ["TERMS", "PRIVACY"],
        "can_sell": ["TERMS", "PRIVACY"],
        "can_create": ["TERMS", "PRIVACY"],
    },
}
MB = 1024 * 1024
# D-067: V1 formats only (no archives); SOFTWARE, 3D_ASSET and OTHER allow nothing.
UPLOAD_RULES: dict[str, Any] = {
    "product_files": {
        "PHOTO": {"image/png": 5 * MB, "image/jpeg": 5 * MB},
        "GRAPHIC": {"image/png": 5 * MB, "image/svg+xml": 5 * MB},
        "PDF": {"application/pdf": 5 * MB},
        "EBOOK": {"application/pdf": 5 * MB},
        "VIDEO": {"video/mp4": 20 * MB, "video/x-matroska": 20 * MB},
        "MUSIC": {"audio/mpeg": 20 * MB},
    },
    "rights_evidence": {"application/pdf": 5 * MB, "image/png": 5 * MB},
    # D-065, D-067: every allowed video format needs a codec rule (probed, never trusted).
    "codecs": {
        "video/mp4": {"video": ["h264"], "audio": ["aac"]},
        "video/x-matroska": {"video": ["h264"], "audio": ["aac"]},
    },
}
_FILE_NAMES = {
    "image/png": "upload.png",
    "image/jpeg": "upload.jpg",
    "image/webp": "upload.webp",
    "image/svg+xml": "upload.svg",
    "application/pdf": "upload.pdf",
    "video/mp4": "upload.mp4",
    "video/x-matroska": "upload.mkv",
    "audio/mpeg": "upload.mp3",
}


def file_name_for(content_type: str) -> str:
    """A file name whose extension matches ``content_type`` (D-067); ``upload.bin`` otherwise."""
    return _FILE_NAMES.get(content_type, "upload.bin")


DECLARATION_TEXTS = {
    "ORIGINAL_CREATION": (
        "I confirm that I created this content myself and own or control the rights "
        "necessary to sell and distribute it through this marketplace."
    ),
    "LICENSED_RESALE": (
        "I acquired a licence that explicitly permits resale/redistribution/transfer."
    ),
}


async def withdraw_policy(db_urls: DbUrls, key: str) -> None:
    """Remove every version of a policy (test only: triggers off, as the table owner),
    to prove a missing policy fails closed now that migrations seed some (D-065)."""
    async with database(db_urls.migrator) as db, db.transaction() as session:
        await session.execute(text("SET LOCAL session_replication_role = replica"))
        await session.execute(
            text("DELETE FROM core.policy_versions WHERE policy_key = :k"), {"k": key}
        )


async def publish(db_urls: DbUrls, key: str, params: dict[str, Any]) -> None:
    async with database(db_urls.admin) as db, db.transaction() as session:
        await publish_policy_version(
            session,
            policy_key=key,
            params=params,
            effective_from=datetime.now(UTC) - timedelta(seconds=1),
            actor=Actor("ADMIN", "ADM-TEST"),
            reason="integration test policy",
        )


async def publish_test_policies(
    db_urls: DbUrls, *, consent: bool = True, uploads: bool = True
) -> None:
    if consent:
        await publish(db_urls, CONSENT_POLICY_KEY, CONSENT_POLICY)
    if uploads:
        await publish(db_urls, UPLOAD_RULES_KEY, UPLOAD_RULES)


def idem() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


@dataclass
class Seller:
    account: Account
    api: ProductsApi

    @property
    def headers(self) -> dict[str, str]:
        return bearer(self.account.access_token)


class ProductsApi:
    def __init__(self, auth: AuthApi) -> None:
        self.auth = auth
        self.client = auth.client
        self.responses: list[httpx2.Response] = []

    async def _call(
        self,
        method: str,
        path: str,
        token: str,
        *,
        json: Any = None,
        key: bool = False,
        headers: dict[str, str] | None = None,
    ) -> httpx2.Response:
        all_headers = {**bearer(token), **(idem() if key else {}), **(headers or {})}
        response = await self.client.request(method, path, json=json, headers=all_headers)
        self.responses.append(response)
        return response

    async def seller(self, phone: str, username: str) -> Seller:
        account = await self.auth.sign_up(phone, username)
        for document, version in CONSENT_POLICY["documents"].items():
            response = await self.client.post(
                "/v1/consents",
                json={"document_type": document, "version": version},
                headers=bearer(account.access_token),
            )
            assert response.status_code == 200, response.text
        return Seller(account, self)

    async def create(
        self, seller: Seller, product_type: str = "PHOTO", **extra: Any
    ) -> httpx2.Response:
        body = {
            "title": f"A {product_type.lower()}",
            "description": "Made by me.",
            "product_type": product_type,
            **extra,
        }
        return await self._call(
            "POST", "/v1/products", seller.account.access_token, json=body, key=True
        )

    async def product_id(self, seller: Seller, product_type: str = "PHOTO") -> str:
        response = await self.create(seller, product_type)
        assert response.status_code == 201, response.text
        return str(response.json()["data"]["product_id"])

    async def upload(
        self,
        seller: Seller,
        product_id: str,
        content_type: str,
        size: int,
        purpose: str = "PRODUCT_FILE",
        file_name: str | None = None,
    ) -> httpx2.Response:
        body = {
            "purpose": purpose,
            "product_id": product_id,
            "content_type": content_type,
            "file_name": file_name or file_name_for(content_type),
            "size_bytes": size,
        }
        return await self._call(
            "POST", "/v1/uploads", seller.account.access_token, json=body, key=True
        )

    async def put_bytes(self, grant: dict[str, Any], data: bytes) -> httpx2.Response:
        async with httpx2.AsyncClient(timeout=30) as storage:
            return await storage.put(
                grant["signed_put_url"], content=data, headers=grant["required_headers"]
            )

    async def uploaded(
        self,
        seller: Seller,
        product_id: str,
        data: bytes,
        content_type: str,
        *,
        purpose: str = "PRODUCT_FILE",
        declared: int | None = None,
    ) -> str:
        response = await self.upload(
            seller, product_id, content_type, declared or len(data), purpose
        )
        assert response.status_code == 201, response.text
        grant = response.json()["data"]
        stored = await self.put_bytes(grant, data)
        assert stored.status_code == 200, stored.text
        return str(grant["upload_id"])

    async def add_version(self, seller: Seller, product_id: str, upload_id: str) -> httpx2.Response:
        return await self._call(
            "POST",
            f"/v1/products/{product_id}/versions",
            seller.account.access_token,
            json={"upload_id": upload_id},
            key=True,
        )

    async def declare(
        self, seller: Seller, product_id: str, body: dict[str, Any]
    ) -> httpx2.Response:
        return await self._call(
            "POST",
            f"/v1/products/{product_id}/rights-declaration",
            seller.account.access_token,
            json=body,
            key=True,
        )

    async def evidence(
        self, seller: Seller, product_id: str, body: dict[str, Any]
    ) -> httpx2.Response:
        return await self._call(
            "POST",
            f"/v1/products/{product_id}/rights-evidence",
            seller.account.access_token,
            json=body,
            key=True,
        )

    async def submit(self, seller: Seller, product_id: str) -> httpx2.Response:
        return await self._call(
            "POST", f"/v1/products/{product_id}/submit", seller.account.access_token, key=True
        )

    async def get(self, seller: Seller, path: str) -> httpx2.Response:
        return await self._call("GET", path, seller.account.access_token)


def media_processor(
    db: Database,
    gcs: GcsEmulator,
    scanner: MalwareScanner,
    *,
    max_attempts: int = 3,
    lease: timedelta = timedelta(minutes=10),
) -> tuple[MediaProcessor, EventConsumer]:
    consumer = EventConsumer(db, lease=lease)
    processor = MediaProcessor(
        db,
        consumer,
        ObjectStore(emulator_host=gcs.endpoint),
        scanner,
        ToolRunner(timeout_seconds=120),
        MediaConfig(
            quarantine=BUCKETS["storage_bucket_quarantine"],
            approved=BUCKETS["storage_bucket_approved"],
            previews=BUCKETS["storage_bucket_previews"],
            temp_dir=None,
            max_attempts=max_attempts,
            max_file_bytes=2 * 1024**3,
            max_image_pixels=100_000_000,
            near_duplicate_max_distance=6,
        ),
    )
    return processor, consumer


@dataclass
class P4Env:
    api: ProductsApi
    app: FastAPI
    db_urls: DbUrls
    gcs: GcsEmulator
    clamd: Clamd
    media_db: Database

    async def run_worker(self, scanner: MalwareScanner | None = None, **kwargs: Any) -> int:
        processor, consumer = media_processor(
            self.media_db,
            self.gcs,
            scanner or ClamdScanner(self.clamd.host, self.clamd.port),
            **kwargs,
        )
        return await process_pending(processor, consumer)


@asynccontextmanager
async def p4_env(
    db_urls: DbUrls, gcs: GcsEmulator, clamd: Clamd, **settings: Any
) -> AsyncIterator[P4Env]:
    await ObjectStore(emulator_host=gcs.endpoint).ensure_buckets(list(BUCKETS.values()))
    async with database(db_urls.app, pool_size=10) as db, database(db_urls.media) as media_db:
        app = build_app(db, storage_public_endpoint=gcs.endpoint, **{**BUCKETS, **settings})
        async with api_client(app) as auth:
            yield P4Env(ProductsApi(auth), app, db_urls, gcs, clamd, media_db)
