"""The real media pipeline on payment screenshots (D-060), end to end on real PostgreSQL and the
storage emulator: signed upload → claim → ``MediaProcessor`` (type, size, scan, SHA-256,
perceptual hash, integrity, OCR) → acceptance → matching.

The scanner is a stub here (the real ClamAV runs in the P4 tests and the media E2E job); OCR
uses the real PP-OCRv6 Medium engine wherever PaddleOCR is installed (the media image; with
``STRADING_REQUIRE_MEDIA_TOOLS=1`` it is required),
and a deterministic stand-in otherwise, so the pipeline and its grants are always exercised.
"""

from __future__ import annotations

import importlib.util
import os
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import httpx2
import pytest

from strading.media.clamav import ScanResult
from strading.media.errors import Rejection
from strading.media.objects import ObjectStore
from strading.media.ocr import ENGINE as OCR_ENGINE
from strading.media.ocr import EvidenceOcrService, OcrExtraction
from strading.media.tools import ToolRunner
from strading.media.worker import process_pending
from strading.payments.matching import IST
from tests.evidence_images import jpeg_bytes, payment_screenshot, png_bytes
from tests.integration.auth_helpers import Account, api_client, build_app
from tests.integration.conftest import DbUrls, GcsEmulator
from tests.integration.db_helpers import database, execute
from tests.integration.listing_helpers import enable_pooled
from tests.integration.order_helpers import (
    RUPEE,
    UTR,
    OrdersApi,
    P6Env,
    create_order,
    listing_for_sale,
    order_row,
    publish_p6_policies,
    run_jobs,
    upi_destination,
)
from tests.integration.product_helpers import BUCKETS, file_name_for, media_processor

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

PRICE = 2129 * RUPEE
EICAR_MARKER = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
REQUIRE_TOOLS = os.environ.get("STRADING_REQUIRE_MEDIA_TOOLS") == "1"


class StubScanner:
    async def scan(self, path: Path) -> ScanResult:
        if b"EICAR-STANDARD" in path.read_bytes():  # noqa: ASYNC240 - a small test file
            raise Rejection("MALWARE_DETECTED", "stub: eicar")
        return ScanResult(engine="stub")

    async def ping(self) -> None:
        return None


class StandInOcr(EvidenceOcrService):
    """Used only where PaddleOCR is not installed: reads what the generator drew."""

    def __init__(self) -> None:
        super().__init__(ToolRunner(timeout_seconds=5))

    async def read(self, path: Path, workdir: Path) -> tuple[str, OcrExtraction]:
        return "stand-in", OcrExtraction(
            status="READ",
            utr=UTR,
            utr_confidence=90,
            amount_paise=PRICE,
            amount_confidence=90,
            route="UPI",
            route_confidence=80,
            fields=["UTR", "AMOUNT", "ROUTE"],
        )


def _ocr_service() -> EvidenceOcrService | None:
    if importlib.util.find_spec("paddleocr") is not None:
        return None  # the processor's real EvidenceOcrService
    if REQUIRE_TOOLS:
        pytest.fail("PaddleOCR is required (STRADING_REQUIRE_MEDIA_TOOLS=1).")
    return StandInOcr()


@dataclass
class PipelineEnv(P6Env):
    gcs: GcsEmulator | None = None

    async def process(self) -> int:
        assert self.gcs is not None
        async with database(self.db_urls.media) as media_db:
            processor, consumer = media_processor(media_db, self.gcs, StubScanner())
            ocr = _ocr_service()
            if ocr is not None:
                processor._ocr = ocr
            return await process_pending(processor, consumer)


@asynccontextmanager
async def pipeline_env(db_urls: DbUrls, gcs: GcsEmulator) -> AsyncIterator[PipelineEnv]:
    await ObjectStore(emulator_host=gcs.endpoint).ensure_buckets(list(BUCKETS.values()))
    await publish_p6_policies(db_urls)
    await enable_pooled(db_urls)
    async with database(db_urls.app, pool_size=10) as db:
        app = build_app(db, storage_public_endpoint=gcs.endpoint, **BUCKETS)
        async with api_client(app) as auth:
            yield PipelineEnv(OrdersApi(auth), app, db, db_urls, gcs=gcs)


async def _upload(env: PipelineEnv, account: Account, order_id: str, data: bytes, mime: str) -> str:
    grant = await env.api.post(
        f"/v1/orders/{order_id}/evidence-uploads",
        account,
        {"content_type": mime, "file_name": file_name_for(mime), "size_bytes": len(data)},
    )
    assert grant.status_code == 201, grant.text
    body = grant.json()["data"]
    async with httpx2.AsyncClient(timeout=30) as storage:
        stored = await storage.put(
            body["signed_put_url"], content=data, headers=body["required_headers"]
        )
    assert stored.status_code == 200, stored.text
    return str(body["upload_id"])


def _shown_time(moment: datetime) -> str:
    """As a UPI app shows it, e.g. ``4 Oct 2026, 11:07 am``."""
    return f"{moment.day} {moment:%b %Y, %I:%M} {moment.strftime('%p').lower()}"


async def test_a_screenshot_goes_through_the_whole_pipeline(
    db_urls: DbUrls, gcs_emulator: GcsEmulator
) -> None:
    async with pipeline_env(db_urls, gcs_emulator) as env:
        seller = await env.member(f"ps{secrets.token_hex(3)}")
        buyer = await env.member(f"pb{secrets.token_hex(3)}")
        # The screenshots must agree with the frozen instruction and the order's time (D-080
        # item 4): the seller's own UPI ID, paid after the order was created.
        vpa = f"rahul{secrets.token_hex(3)}@okaxis"
        destination = await upi_destination(env, seller, vpa)
        listing = await listing_for_sale(env, seller, destinations=[destination])
        order_id = str((await create_order(env, buyer, listing))["order_id"])
        paid_at = _shown_time(datetime.now(IST))
        shot = payment_screenshot(payee_vpa=vpa, paid_at=paid_at, seed=11)
        upload = await _upload(env, buyer, order_id, png_bytes(shot), "image/png")
        submitted = await env.api.submit(
            buyer, order_id, "BUYER", upload_id=upload, amount_paise=PRICE
        )
        assert submitted.status_code == 201, submitted.text
        assert await env.process() == 1
        stored = await execute(
            db_urls.migrator,
            "SELECT f.status, f.sha256 IS NOT NULL, f.phash IS NOT NULL, o.engine, o.status, "
            "o.utr_value, o.amount_paise, i.status FROM core.evidence_files f "
            "JOIN core.uploads u ON u.id = f.upload_id "
            "JOIN core.evidence_ocr_results o ON o.evidence_file_id = f.id "
            "JOIN core.evidence_integrity_results i ON i.evidence_file_id = f.id "
            "WHERE u.public_id = :p",
            {"p": upload},
        )
        assert len(stored) == 1
        status, hashed, phashed, engine, ocr_status, utr, amount, integrity = stored[0]
        assert (status, hashed, phashed, engine) == ("CLEAN", True, True, OCR_ENGINE)
        assert (ocr_status, utr, amount) == ("READ", UTR, PRICE)
        assert integrity == "CLEAN"
        await run_jobs(db_urls)
        assert (await order_row(env, order_id))["status"] == "AWAITING_SELLER_EVIDENCE"
        seller_shot = payment_screenshot(payee_vpa=vpa, paid_at=paid_at, seed=12)
        upload2 = await _upload(env, seller, order_id, jpeg_bytes(seller_shot, 92), "image/jpeg")
        await env.api.submit(seller, order_id, "SELLER", upload_id=upload2, amount_paise=PRICE)
        assert await env.process() == 1
        await run_jobs(db_urls)
        assert (await order_row(env, order_id))["status"] == "COMPLETED"


async def test_a_malicious_file_is_rejected_by_the_pipeline(
    db_urls: DbUrls, gcs_emulator: GcsEmulator
) -> None:
    async with pipeline_env(db_urls, gcs_emulator) as env:
        seller = await env.member(f"ms{secrets.token_hex(3)}")
        buyer = await env.member(f"mb{secrets.token_hex(3)}")
        listing = await listing_for_sale(env, seller)
        order_id = str((await create_order(env, buyer, listing))["order_id"])
        data = png_bytes(payment_screenshot(seed=13)) + EICAR_MARKER
        upload = await _upload(env, buyer, order_id, data, "image/png")
        await env.api.submit(buyer, order_id, "BUYER", upload_id=upload, amount_paise=PRICE)
        await env.process()
        rows = await execute(
            db_urls.migrator,
            "SELECT f.status, f.rejection_reason FROM core.evidence_files f "
            "JOIN core.uploads u ON u.id = f.upload_id WHERE u.public_id = :p",
            {"p": upload},
        )
        assert rows
        assert rows[0][0] == "REJECTED"
        await run_jobs(db_urls)
        row = await order_row(env, order_id)
        assert (row["status"], row["buyer_evidence_status"]) == (
            "AWAITING_BUYER_EVIDENCE",
            "REJECTED",
        )
