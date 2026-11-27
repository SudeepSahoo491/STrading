"""Process one ``upload.received`` event end to end (D-034; D-047 items 6 to 10, 22).

1. Load the upload and its target (a product version or a rights-evidence record).
2. Apply the ``uploads.rules`` version recorded at issuance.
3. Download from quarantine into a private temporary directory and analyze (``pipeline``).
4. Clean: copy the original to the approved bucket and the preview to the preview bucket,
   then record files, fingerprints, match signals and statuses **in the transaction that
   completes the claim**, and delete the quarantine object.
5. Rejected: record the public reason (the internal detail stays in ``scan_detail``); the
   object stays in quarantine for investigation. Security-relevant rejections are audited
   and written to the security log.
6. Transient failure: retry with backoff; after the maximum attempts the file is ``FAILED``.

Processing never makes anything sellable: approved files wait for moderation (P10).

**P6 evidence targets** (``PAYMENT_EVIDENCE``, ``ADDITIONAL_EVIDENCE``, ``PAYMENT_QR``; P9 adds
``SUPPORT_ATTACHMENT`` and ``REFUND_EVIDENCE``, D-078): the same
validation, scan and hash, then the perceptual hash and, for payment screenshots, OCR and the
integrity analysis (D-060). The results go to ``evidence_files``, ``evidence_ocr_results`` and
``evidence_integrity_results`` in the transaction that completes the claim; the media role can
write nothing else about an order. OCR and integrity are signals for the matcher, never proof.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.auth.security_log import security_event
from strading.core.ids import uuid7
from strading.db.engine import Database
from strading.db.models.evidence import (
    EvidenceFile,
    EvidenceIntegrityResult,
    EvidenceOcrResult,
    PaymentEvidenceSubmission,
    ReviewCaseEvidence,
)
from strading.db.models.identity import User
from strading.db.models.orders import PayoutDestination
from strading.db.models.products import (
    ContentMatchSignal,
    FingerprintBand,
    Product,
    ProductFile,
    ProductFingerprint,
    ProductVersion,
    RightsEvidence,
    Upload,
)
from strading.db.models.refunds import RefundEvidence
from strading.db.models.support import SupportAttachment
from strading.media.clamav import MalwareScanner
from strading.media.consumer import Claim, EventConsumer
from strading.media.errors import SECURITY_RELEVANT, Rejection, TransientError
from strading.media.fingerprints import Fingerprint, image_fingerprint, sha256_file, to_signed64
from strading.media.integrity import ANALYSIS_VERSION, IntegrityReport
from strading.media.integrity import analyze as analyze_integrity
from strading.media.objects import ObjectStore
from strading.media.ocr import ENGINE as OCR_ENGINE
from strading.media.ocr import EvidenceOcrService, OcrExtraction
from strading.media.pipeline import Analysis, FileContext, analyze
from strading.media.previews import PREVIEW_MIME
from strading.media.registry import FORMATS
from strading.media.tools import ToolRunner
from strading.ops.outbox import enqueue_event
from strading.products.policies import upload_rules_version

logger = logging.getLogger(__name__)
ACTOR = Actor.system("media-processor")
EVIDENCE_TARGETS = frozenset(
    {
        "PAYMENT_EVIDENCE",
        "ADDITIONAL_EVIDENCE",
        "PAYMENT_QR",
        "SUPPORT_ATTACHMENT",
        "REFUND_EVIDENCE",
    }
)
# P9 (D-078): every outcome of these uploads is audited (attachment processing).
AUDITED_TARGETS = frozenset({"SUPPORT_ATTACHMENT", "REFUND_EVIDENCE"})
_FOLDERS = {
    "PAYMENT_QR": "payment-qr",
    "SUPPORT_ATTACHMENT": "support-attachments",
    "REFUND_EVIDENCE": "refund-evidence",
}
SCREENSHOT_TARGETS = frozenset({"PAYMENT_EVIDENCE", "ADDITIONAL_EVIDENCE"})


def _ocr_detail(ocr: OcrExtraction) -> dict[str, object]:
    """The D-080 item 4 columns: date, time, payer, payee and transaction status."""
    payer, payee = ocr.payer, ocr.payee_party
    return {
        "txn_date": ocr.txn_date,
        "txn_time": ocr.txn_time,
        "datetime_confidence": ocr.datetime_confidence,
        "payer_name": None if payer is None else payer.name,
        "payer_name_confidence": None if payer is None else payer.name_confidence,
        "payer_vpa": None if payer is None else payer.vpa,
        "payer_account_last4": None if payer is None else payer.account_last4,
        "payer_identifier_confidence": None if payer is None else payer.identifier_confidence,
        "payee_name": None if payee is None else payee.name,
        "payee_name_confidence": None if payee is None else payee.name_confidence,
        "payee_vpa": None if payee is None else payee.vpa,
        "payee_account_last4": None if payee is None else payee.account_last4,
        "payee_ifsc": None if payee is None else payee.ifsc,
        "payee_identifier_confidence": None if payee is None else payee.identifier_confidence,
        "transaction_status": ocr.transaction_status,
        "transaction_status_confidence": ocr.transaction_status_confidence,
    }


_NEAR_MATCHES = text(
    """
    SELECT fp.product_file_id, p.creator_user_id,
           min(bit_count(CAST((fp.value_int # :value) AS bit(64)))) AS distance
    FROM core.product_fingerprints fp
    JOIN core.fingerprint_bands b ON b.fingerprint_id = fp.id
    JOIN core.product_files f ON f.id = fp.product_file_id
    JOIN core.product_versions v ON v.id = f.product_version_id
    JOIN core.products p ON p.id = v.product_id
    WHERE fp.kind = :kind AND fp.product_file_id <> :file
      AND f.status = 'CLEAN'
      AND (b.band_no, b.band_value) IN (
          (0, :b0), (1, :b1), (2, :b2), (3, :b3), (4, :b4), (5, :b5), (6, :b6), (7, :b7))
    GROUP BY fp.product_file_id, p.creator_user_id
    HAVING min(bit_count(CAST((fp.value_int # :value) AS bit(64)))) <= :max_distance
    """
)


@dataclass(frozen=True, slots=True)
class Job:
    upload_id: uuid.UUID
    upload_public_id: str
    user_id: uuid.UUID
    user_public_id: str
    purpose: str
    status: str
    declared_type: str
    declared_extension: str | None
    declared_size: int
    object_key: str
    policy_version: int
    product_id: uuid.UUID | None
    product_public_id: str | None
    creator_user_id: uuid.UUID | None
    product_type: str | None
    order_id: uuid.UUID | None
    target: str
    target_id: uuid.UUID
    target_public_id: str


@dataclass(frozen=True, slots=True)
class EvidenceAnalysis:
    phash: int | None
    ocr_version: str | None
    ocr: OcrExtraction | None
    integrity: IntegrityReport | None


@dataclass(frozen=True, slots=True)
class MediaConfig:
    quarantine: str
    approved: str
    previews: str
    temp_dir: Path | None
    max_attempts: int
    max_file_bytes: int
    max_image_pixels: int
    near_duplicate_max_distance: int


class MediaProcessor:
    def __init__(
        self,
        db: Database,
        consumer: EventConsumer,
        store: ObjectStore,
        scanner: MalwareScanner,
        tools: ToolRunner,
        config: MediaConfig,
        ocr: EvidenceOcrService | None = None,
    ) -> None:
        self._db = db
        self._consumer = consumer
        self._store = store
        self._scanner = scanner
        self._tools = tools
        self._config = config
        self._ocr = ocr or EvidenceOcrService(tools)

    async def handle(self, claim: Claim) -> str:
        """Process one claimed event. Returns the outcome (for logs and tests)."""
        job = await self._load_job(claim)
        if job is None or job.status != "ISSUED":
            async with self._db.transaction() as session:
                if await self._consumer.holds(session, claim):
                    await self._consumer.finish(session, claim)
            return "SKIPPED"
        try:
            return await self._process(claim, job)
        except TransientError as exc:
            return await self._transient(claim, job, str(exc))
        except Exception as exc:
            logger.exception("media_processing_error", extra={"upload_id": job.upload_public_id})
            return await self._transient(claim, job, type(exc).__name__)

    # ---- orchestration --------------------------------------------------------------
    async def _process(self, claim: Claim, job: Job) -> str:
        async with self._db.transaction() as session:
            rules = await upload_rules_version(
                session, job.policy_version, max_file_bytes=self._config.max_file_bytes
            )
        if rules is None:
            await self._finalize_failure(claim, job, "policy version unavailable or invalid")
            return "FAILED"
        context = FileContext(
            purpose=job.purpose,
            product_type=job.product_type or "",
            declared_type=job.declared_type,
            allowed=rules.allowed(job.purpose, job.product_type or ""),
            archives=rules.archives,
            codecs=rules.codecs,
            declared_extension=job.declared_extension,
        )
        timings: dict[str, float] = {}
        started = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="media-", dir=self._config.temp_dir) as tmp:
            workdir = Path(tmp)
            original = workdir / "original"
            try:
                step = time.perf_counter()
                generation = await self._store.download(
                    self._config.quarantine, job.object_key, original, max_bytes=job.declared_size
                )
                timings["download"] = time.perf_counter() - step
                analysis = await analyze(
                    original,
                    context,
                    workdir=workdir,
                    scanner=self._scanner,
                    tools=self._tools,
                    max_pixels=self._config.max_image_pixels,
                    timings=timings,
                )
            except Rejection as rejection:
                await self._finalize_rejection(claim, job, rejection)
                _log_timings(job, f"REJECTED:{rejection.code}", timings, started)
                return f"REJECTED:{rejection.code}"
            evidence = None
            if job.target in EVIDENCE_TARGETS:
                step = time.perf_counter()
                evidence = await self._analyze_evidence(job, original, analysis.mime, workdir)
                timings["evidence"] = time.perf_counter() - step
            step = time.perf_counter()
            keys = await self._store_outputs(job, original, analysis)
            timings["store"] = time.perf_counter() - step
            step = time.perf_counter()
            if not await self._finalize_clean(claim, job, analysis, keys, evidence):
                return "LEASE_LOST"
            timings["finalize"] = time.perf_counter() - step
        if not await self._store.delete(
            self._config.quarantine, job.object_key, generation=generation
        ):
            logger.warning("quarantine_delete_failed", extra={"upload_id": job.upload_public_id})
        _log_timings(job, "CLEAN", timings, started)
        return "CLEAN"

    async def _analyze_evidence(
        self, job: Job, original: Path, mime: str, workdir: Path
    ) -> EvidenceAnalysis:
        """Perceptual hash, and for payment screenshots OCR and integrity (D-060)."""
        if FORMATS.get(mime) is None or FORMATS[mime].kind != "image":  # never SVG or video
            return EvidenceAnalysis(None, None, None, None)
        try:
            fingerprint = image_fingerprint(original)
            phash = None if fingerprint.value_int is None else to_signed64(fingerprint.value_int)
        except (Rejection, OSError, ValueError):
            phash = None
        if job.target not in SCREENSHOT_TARGETS:
            return EvidenceAnalysis(phash, None, None, None)
        version, extraction = await self._ocr.read(original, workdir)
        integrity = analyze_integrity(original, mime)
        return EvidenceAnalysis(phash, version, extraction, integrity)

    async def _store_outputs(self, job: Job, original: Path, analysis: Analysis) -> dict[str, str]:
        if job.target in EVIDENCE_TARGETS:
            folder = _FOLDERS.get(job.target, "payment-evidence")
            keys = {"original": f"{folder}/{job.upload_public_id}/original"}
            await self._store.upload(
                self._config.approved, keys["original"], original, content_type=analysis.mime
            )
            return keys
        if job.target == "PRODUCT_VERSION":
            base = f"products/{job.product_public_id}/{job.target_public_id}"
        else:
            base = f"rights-evidence/{job.product_public_id}/{job.target_public_id}"
        keys = {"original": f"{base}/original"}
        uploads = [
            self._store.upload(
                self._config.approved, keys["original"], original, content_type=analysis.mime
            )
        ]
        if analysis.preview is not None:
            keys["preview"] = f"products/{job.product_public_id}/{job.target_public_id}/preview.jpg"
            uploads.append(
                self._store.upload(
                    self._config.previews,
                    keys["preview"],
                    analysis.preview,
                    content_type=PREVIEW_MIME,
                )
            )
        await asyncio.gather(*uploads)  # the original and its preview go up together
        return keys

    async def _transient(self, claim: Claim, job: Job, reason: str) -> str:
        if claim.attempts >= self._config.max_attempts:
            await self._finalize_failure(claim, job, reason)
            return "FAILED"
        delay = timedelta(seconds=min(300, 5 * 2 ** (claim.attempts - 1)))
        await self._consumer.retry_later(claim, delay=delay, error_type=reason[:64])
        logger.warning(
            "media_processing_retry",
            extra={
                "upload_id": job.upload_public_id,
                "attempt": claim.attempts,
                "error": reason[:120],
            },
        )
        return "RETRY"

    # ---- loading --------------------------------------------------------------------
    async def _load_job(self, claim: Claim) -> Job | None:
        try:
            upload_id = uuid.UUID(str(claim.payload["upload_id"]))
            target = str(claim.payload["target"])
            target_id = uuid.UUID(str(claim.payload["target_id"]))
        except (KeyError, ValueError):
            logger.error(  # noqa: TRY400 - no traceback: the payload is not logged
                "media_event_malformed", extra={"event_id": str(claim.event_id)}
            )
            return None
        async with self._db.transaction() as session:
            row = (
                await session.execute(
                    select(
                        Upload.id, Upload.public_id, Upload.user_id, Upload.purpose, Upload.status,
                        Upload.declared_content_type, Upload.declared_extension,
                        Upload.declared_size_bytes, Upload.object_key,
                        Upload.uploads_policy_version, Upload.order_id,
                        Product.id.label("product_id"),
                        Product.public_id.label("product_public_id"), Product.creator_user_id,
                        Product.product_type, User.public_id.label("user_public_id"),
                    )
                    .join(Product, Product.id == Upload.product_id, isouter=True)
                    .join(User, User.id == Upload.user_id)
                    .where(Upload.id == upload_id)
                )
            ).one_or_none()  # fmt: skip
            if row is None:
                return None
            if target == "PRODUCT_VERSION":
                target_public_id = (
                    await session.execute(
                        select(ProductVersion.public_id).where(
                            ProductVersion.id == target_id, ProductVersion.upload_id == upload_id
                        )
                    )
                ).scalar_one_or_none()
            elif target == "RIGHTS_EVIDENCE":
                target_public_id = (
                    await session.execute(
                        select(RightsEvidence.public_id).where(
                            RightsEvidence.id == target_id, RightsEvidence.upload_id == upload_id
                        )
                    )
                ).scalar_one_or_none()
            elif target in EVIDENCE_TARGETS:
                target_public_id = await self._evidence_target(
                    session, target, target_id, upload_id
                )
            else:
                target_public_id = None
        if target_public_id is None:
            logger.error("media_event_target_missing", extra={"event_id": str(claim.event_id)})
            return None
        return Job(
            upload_id=row.id,
            upload_public_id=row.public_id,
            user_id=row.user_id,
            user_public_id=row.user_public_id,
            purpose=row.purpose,
            status=row.status,
            declared_type=row.declared_content_type,
            declared_extension=row.declared_extension,
            declared_size=row.declared_size_bytes,
            object_key=row.object_key,
            policy_version=row.uploads_policy_version,
            product_id=row.product_id,
            product_public_id=row.product_public_id,
            creator_user_id=row.creator_user_id,
            product_type=row.product_type,
            order_id=row.order_id,
            target=target,
            target_id=target_id,
            target_public_id=target_public_id,
        )

    @staticmethod
    async def _evidence_target(
        session: AsyncSession, target: str, target_id: uuid.UUID, upload_id: uuid.UUID
    ) -> str | None:
        """The evidence record this upload belongs to (the media role reads only its IDs)."""
        if target == "PAYMENT_EVIDENCE":
            statement = select(PaymentEvidenceSubmission.id).where(
                PaymentEvidenceSubmission.id == target_id,
                PaymentEvidenceSubmission.upload_id == upload_id,
            )
        elif target == "ADDITIONAL_EVIDENCE":
            statement = select(ReviewCaseEvidence.id).where(
                ReviewCaseEvidence.id == target_id, ReviewCaseEvidence.upload_id == upload_id
            )
        elif target == "SUPPORT_ATTACHMENT":
            statement = select(SupportAttachment.id).where(
                SupportAttachment.id == target_id, SupportAttachment.upload_id == upload_id
            )
        elif target == "REFUND_EVIDENCE":
            statement = select(RefundEvidence.id).where(
                RefundEvidence.id == target_id, RefundEvidence.upload_id == upload_id
            )
        else:
            statement = select(PayoutDestination.id).where(
                PayoutDestination.id == target_id, PayoutDestination.qr_upload_id == upload_id
            )
        found = (await session.execute(statement)).scalar_one_or_none()
        return None if found is None else str(found)

    # ---- results --------------------------------------------------------------------
    async def _record_evidence(
        self,
        session: AsyncSession,
        job: Job,
        analysis: Analysis,
        keys: dict[str, str],
        evidence: EvidenceAnalysis | None,
    ) -> None:
        file_id = uuid7()
        await session.execute(
            pg_insert(EvidenceFile).values(
                id=file_id,
                upload_id=job.upload_id,
                purpose=job.purpose,
                order_id=job.order_id,
                uploader_user_id=job.user_id,
                bucket=self._config.approved,
                object_key=keys["original"],
                mime_type_detected=analysis.mime,
                size_bytes=analysis.size_bytes,
                sha256=analysis.sha256,
                phash=None if evidence is None else evidence.phash,
                status="CLEAN",
                scan_status="CLEAN",
                scan_detail=analysis.scan_engine,
            )
        )
        if evidence is None:
            return
        if evidence.ocr is not None:
            ocr = evidence.ocr
            await session.execute(
                pg_insert(EvidenceOcrResult).values(
                    id=uuid7(),
                    evidence_file_id=file_id,
                    engine=OCR_ENGINE,
                    engine_version=evidence.ocr_version or "unknown",
                    status=ocr.status,
                    utr_value=ocr.utr,
                    utr_confidence=ocr.utr_confidence,
                    amount_paise=ocr.amount_paise,
                    amount_confidence=ocr.amount_confidence,
                    route_value=ocr.route,
                    route_confidence=ocr.route_confidence,
                    provider=ocr.provider,
                    txn_datetime_text=ocr.datetime_text,
                    payee_text=ocr.payee,
                    payee_confidence=ocr.payee_confidence,
                    mean_confidence=ocr.mean_confidence,
                    fields_detected=ocr.fields,
                    **_ocr_detail(ocr),
                )
            )
        if evidence.integrity is not None:
            await session.execute(
                pg_insert(EvidenceIntegrityResult).values(
                    id=uuid7(),
                    evidence_file_id=file_id,
                    analysis_version=ANALYSIS_VERSION,
                    status=evidence.integrity.status,
                    risk_score=evidence.integrity.risk_score,
                    signals=evidence.integrity.signals,
                )
            )

    async def _finalize_clean(
        self,
        claim: Claim,
        job: Job,
        analysis: Analysis,
        keys: dict[str, str],
        evidence: EvidenceAnalysis | None = None,
    ) -> bool:
        async with self._db.transaction() as session:
            if not await self._consumer.holds(session, claim):
                return False
            if job.target in EVIDENCE_TARGETS:
                await self._record_evidence(session, job, analysis, keys, evidence)
                if job.target in AUDITED_TARGETS:
                    await self._audit_attachment(session, job, "CLEAN", None, analysis.sha256)
            elif job.target == "PRODUCT_VERSION":
                file_id = uuid7()
                await session.execute(
                    pg_insert(ProductFile).values(
                        id=file_id,
                        product_version_id=job.target_id,
                        role="ORIGINAL",
                        upload_id=job.upload_id,
                        bucket=self._config.approved,
                        object_key=keys["original"],
                        mime_type_detected=analysis.mime,
                        size_bytes=analysis.size_bytes,
                        sha256=analysis.sha256,
                        status="CLEAN",
                        scan_status="CLEAN",
                        scan_detail=analysis.scan_engine,
                    )
                )
                await self._record_fingerprints(session, file_id, analysis.fingerprints)
                if "preview" in keys and analysis.preview is not None:
                    await session.execute(
                        pg_insert(ProductFile).values(
                            id=uuid7(),
                            product_version_id=job.target_id,
                            role="PREVIEW",
                            bucket=self._config.previews,
                            object_key=keys["preview"],
                            mime_type_detected=PREVIEW_MIME,
                            size_bytes=analysis.preview.stat().st_size,
                            sha256=sha256_file(analysis.preview),
                            status="CLEAN",
                            scan_status="CLEAN",
                            scan_detail="derived from a clean original",
                        )
                    )
                signals = await self._record_signals(session, job, file_id, analysis)
                await session.execute(
                    update(ProductVersion)
                    .where(
                        ProductVersion.id == job.target_id, ProductVersion.status == "PROCESSING"
                    )
                    .values(
                        status="READY", file_hash_sha256=analysis.sha256, processed_at=func.now()
                    )
                )
                if signals and job.product_public_id is not None:
                    await enqueue_event(
                        session,
                        aggregate_type="product",
                        aggregate_id=job.product_public_id,
                        event_type="content.match_signal",
                        payload={"product_id": job.product_public_id, "signals": signals},
                    )
            else:
                await session.execute(
                    update(RightsEvidence)
                    .where(RightsEvidence.id == job.target_id, RightsEvidence.status == "PENDING")
                    .values(
                        bucket=self._config.approved,
                        object_key=keys["original"],
                        mime_type_detected=analysis.mime,
                        size_bytes=analysis.size_bytes,
                        sha256=analysis.sha256,
                        status="CLEAN",
                        scan_status="CLEAN",
                        scan_detail=analysis.scan_engine,
                        processed_at=func.now(),
                    )
                )
            await self._mark_upload(session, job, status="CLEAN", reason=None)
            await self._consumer.finish(session, claim)
        logger.info(
            "media_processed", extra={"upload_id": job.upload_public_id, "outcome": "CLEAN"}
        )
        return True

    async def _record_fingerprints(
        self, session: AsyncSession, file_id: uuid.UUID, prints: list[Fingerprint]
    ) -> None:
        for fingerprint in prints:
            fingerprint_id = uuid7()
            await session.execute(
                pg_insert(ProductFingerprint).values(
                    id=fingerprint_id,
                    product_file_id=file_id,
                    kind=fingerprint.kind,
                    value=fingerprint.value,
                    value_int=fingerprint.value_int,
                    frame_index=fingerprint.frame_index,
                    detail=fingerprint.detail,
                )
            )
            for band_no, band_value in enumerate(fingerprint.bands()):
                await session.execute(
                    pg_insert(FingerprintBand).values(
                        fingerprint_id=fingerprint_id, band_no=band_no, band_value=band_value
                    )
                )

    async def _record_signals(
        self, session: AsyncSession, job: Job, file_id: uuid.UUID, analysis: Analysis
    ) -> int:
        """Risk signals only (§5, §6): never a rejection, never shown to consumers."""
        matches: dict[tuple[uuid.UUID, str], tuple[int, bool]] = {}
        exact = (
            await session.execute(
                select(ProductFile.id, Product.creator_user_id)
                .join(ProductVersion, ProductVersion.id == ProductFile.product_version_id)
                .join(Product, Product.id == ProductVersion.product_id)
                .where(
                    ProductFile.sha256 == analysis.sha256,
                    ProductFile.role == "ORIGINAL",
                    ProductFile.status == "CLEAN",
                    ProductFile.id != file_id,
                )
            )
        ).all()
        for other, creator in exact:
            matches[(other, "EXACT_SHA256")] = (0, creator == job.creator_user_id)
        for fingerprint in analysis.fingerprints:
            if fingerprint.kind == "AUDIO_CHROMAPRINT":
                rows = (
                    await session.execute(
                        select(ProductFingerprint.product_file_id, Product.creator_user_id)
                        .join(ProductFile, ProductFile.id == ProductFingerprint.product_file_id)
                        .join(ProductVersion, ProductVersion.id == ProductFile.product_version_id)
                        .join(Product, Product.id == ProductVersion.product_id)
                        .where(
                            ProductFingerprint.kind == "AUDIO_CHROMAPRINT",
                            ProductFingerprint.value == fingerprint.value,
                            ProductFingerprint.product_file_id != file_id,
                            ProductFile.status == "CLEAN",
                        )
                    )
                ).all()
                for other, creator in rows:
                    matches[(other, "EXACT_AUDIO")] = (0, creator == job.creator_user_id)
            elif fingerprint.value_int is not None:
                kind = "NEAR_PHASH" if fingerprint.kind == "PHASH" else "NEAR_VIDEO_FRAME"
                bands = fingerprint.bands()
                params: dict[str, Any] = {f"b{i}": bands[i] for i in range(8)}
                params.update(
                    value=fingerprint.value_int,
                    kind=fingerprint.kind,
                    file=file_id,
                    max_distance=self._config.near_duplicate_max_distance,
                )
                for other, creator, distance in (
                    await session.execute(_NEAR_MATCHES, params)
                ).all():
                    key = (other, kind)
                    best = matches.get(key)
                    if best is None or distance < best[0]:
                        matches[key] = (int(distance), creator == job.creator_user_id)
        for (other, kind), (distance, same_creator) in matches.items():
            await session.execute(
                pg_insert(ContentMatchSignal)
                .values(
                    id=uuid7(),
                    product_file_id=file_id,
                    matched_product_file_id=other,
                    kind=kind,
                    distance=distance,
                    same_creator=same_creator,
                )
                .on_conflict_do_nothing()
            )
        return len(matches)

    @staticmethod
    async def _audit_attachment(
        session: AsyncSession, job: Job, status: str, reason: str | None, sha256: str | None
    ) -> None:
        await record_audit(
            session,
            actor=ACTOR,
            action="upload.attachment_processed",
            resource_type="upload",
            resource_id=job.upload_public_id,
            after={
                "purpose": job.purpose,
                "status": status,
                "reason": reason,
                "sha256": sha256,
                "user": job.user_public_id,
            },
        )

    async def _mark_upload(
        self, session: AsyncSession, job: Job, *, status: str, reason: str | None
    ) -> None:
        await session.execute(
            update(Upload)
            .where(Upload.id == job.upload_id, Upload.status == "ISSUED")
            .values(status=status, rejection_reason=reason, processed_at=func.now())
        )
        await enqueue_event(
            session,
            aggregate_type="upload",
            aggregate_id=str(job.upload_id),
            event_type="upload.processed",
            payload={"upload_id": job.upload_public_id, "status": status, "reason": reason},
        )

    async def _finalize_rejection(self, claim: Claim, job: Job, rejection: Rejection) -> None:
        scan_status = (
            "INFECTED"
            if rejection.code == "MALWARE_DETECTED"
            else ("CLEAN" if rejection.scanned else "NOT_SCANNED")
        )
        await self._write_unsuccessful(
            claim,
            job,
            status="REJECTED",
            scan_status=scan_status,
            reason=rejection.code,
            detail=rejection.detail,
        )
        if rejection.code in SECURITY_RELEVANT:
            security_event(
                "media.upload_rejected",
                level=logging.WARNING,
                reason=rejection.code,
                upload_id=job.upload_public_id,
                user_public_id=job.user_public_id,
            )

    async def _finalize_failure(self, claim: Claim, job: Job, detail: str) -> None:
        await self._write_unsuccessful(
            claim,
            job,
            status="FAILED",
            scan_status="ERROR",
            reason="PROCESSING_FAILED",
            detail=detail,
            final="FAILED",
        )

    async def _write_unsuccessful(
        self,
        claim: Claim,
        job: Job,
        *,
        status: str,
        scan_status: str,
        reason: str,
        detail: str,
        final: str = "DONE",
    ) -> None:
        async with self._db.transaction() as session:
            if not await self._consumer.holds(session, claim):
                return
            if job.target in EVIDENCE_TARGETS:
                await session.execute(
                    pg_insert(EvidenceFile).values(
                        id=uuid7(),
                        upload_id=job.upload_id,
                        purpose=job.purpose,
                        order_id=job.order_id,
                        uploader_user_id=job.user_id,
                        bucket=self._config.quarantine,
                        object_key=job.object_key,
                        status=status,
                        scan_status=scan_status,
                        rejection_reason=reason,
                        scan_detail=detail[:500],
                    )
                )
            elif job.target == "PRODUCT_VERSION":
                await session.execute(
                    pg_insert(ProductFile).values(
                        id=uuid7(),
                        product_version_id=job.target_id,
                        role="ORIGINAL",
                        upload_id=job.upload_id,
                        bucket=self._config.quarantine,
                        object_key=job.object_key,
                        status=status,
                        scan_status=scan_status,
                        rejection_reason=reason,
                        scan_detail=detail[:500],
                    )
                )
                await session.execute(
                    update(ProductVersion)
                    .where(
                        ProductVersion.id == job.target_id, ProductVersion.status == "PROCESSING"
                    )
                    .values(status=status, rejection_reason=reason, processed_at=func.now())
                )
            else:
                await session.execute(
                    update(RightsEvidence)
                    .where(RightsEvidence.id == job.target_id, RightsEvidence.status == "PENDING")
                    .values(
                        status=status,
                        scan_status=scan_status,
                        rejection_reason=reason,
                        scan_detail=detail[:500],
                        processed_at=func.now(),
                    )
                )
            await self._mark_upload(session, job, status=status, reason=reason)
            if job.target in AUDITED_TARGETS and reason not in SECURITY_RELEVANT:
                await self._audit_attachment(session, job, status, reason, None)
            if reason in SECURITY_RELEVANT:
                await record_audit(
                    session,
                    actor=ACTOR,
                    action="upload.rejected",
                    resource_type="upload",
                    resource_id=job.upload_public_id,
                    after={
                        "reason": reason,
                        "user": job.user_public_id,
                        "product": job.product_public_id,
                        "purpose": job.purpose,
                    },
                )
            await self._consumer.finish(
                session, claim, status=final, error_type=None if final == "DONE" else reason
            )
        logger.info(
            "media_processed",
            extra={"upload_id": job.upload_public_id, "outcome": status, "reason": reason},
        )


def _log_timings(job: Job, outcome: str, timings: dict[str, float], started: float) -> None:
    """One line per processed file: how long each step took, in milliseconds (no content)."""
    steps = {name: round(seconds * 1000) for name, seconds in timings.items()}
    logger.info(
        "media_timings",
        extra={
            "upload_id": job.upload_public_id,
            "outcome": outcome,
            "total_ms": round((time.perf_counter() - started) * 1000),
            "steps_ms": steps,
        },
    )
