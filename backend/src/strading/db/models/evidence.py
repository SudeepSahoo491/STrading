"""Payment evidence, its analysis, verification and the verified-payment record (PDF §15–§17,
§56; owner decisions D-058, D-059, D-060).

* ``evidence_files``, ``evidence_ocr_results`` and ``evidence_integrity_results`` are written
  **only by the media-processor**, after authentication, type and size validation, malware
  scanning, binding and hashing (§16). OCR and integrity results are risk and consistency
  signals, never proof (D-060).
* ``payment_evidence_submissions`` hold the typed fields (UTR, amount, route) as submitted;
  they never change (a correction is a new version, §16 step 9).
* ``transaction_verification_records`` record every verification outcome (``MATCHED``,
  ``MISMATCHED``, ``INCONCLUSIVE``, ``UNDER_REVIEW``, ``REJECTED``, ``VERIFIED``).
* ``payments`` is written only inside the §56 finalization transaction; a UTR backs at most one
  completed order, and an underpayment can never be recorded.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base

EVIDENCE_PURPOSES = (
    "PAYMENT_EVIDENCE",
    "ADDITIONAL_EVIDENCE",
    "PAYMENT_QR",
    "SUPPORT_ATTACHMENT",  # P9 (D-078)
    "REFUND_EVIDENCE",  # P9 (D-078)
)
FILE_STATUSES = ("CLEAN", "REJECTED", "FAILED")
PARTIES = ("BUYER", "SELLER")
SUBMISSION_STATUSES = ("SUBMITTED", "ACCEPTED", "REJECTED", "SUPERSEDED")
OCR_STATUSES = ("READ", "PARTIAL", "UNREADABLE", "FAILED")
INTEGRITY_STATUSES = ("CLEAN", "SUSPICIOUS", "INCONCLUSIVE", "FAILED")
ADAPTERS = ("EVIDENCE_MATCH", "MANUAL_REVIEW")
VERIFICATION_RESULTS = (
    "MATCHED",
    "MISMATCHED",
    "INCONCLUSIVE",
    "UNDER_REVIEW",
    "REJECTED",
    "VERIFIED",
)
REVIEW_STATUSES = (
    "OPEN",
    "AWAITING_EVIDENCE",
    "RESOLVED_VERIFIED",
    "RESOLVED_REJECTED",
    "CLOSED_CANCELLED",
)
OPEN_REVIEW_STATUSES = frozenset({"OPEN", "AWAITING_EVIDENCE"})
VERIFIED_BY = ("SYSTEM_MATCH", "STAFF")
ACCESS_STATUSES = ("ACTIVE", "REVOKED", "SUSPENDED", "TRANSFERRED")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class EvidenceRetentionEvent(Base):
    """Append-only record of a payment screenshot deleted from storage (D-118)."""

    __tablename__ = "evidence_retention_events"
    __table_args__ = (
        CheckConstraint(_in("event_type", ("DELETED", "DELETE_FAILED")), name="event_type"),
        CheckConstraint("attempt_no >= 1", name="attempt_positive"),
        CheckConstraint(
            "(event_type = 'DELETE_FAILED') = (error IS NOT NULL)", name="failure_has_error"
        ),
        Index(
            "uq_evidence_retention_events_deleted",
            "evidence_file_id",
            unique=True,
            postgresql_where=text("event_type = 'DELETED'"),
        ),
        Index("ix_evidence_retention_events_evidence_file_id", "evidence_file_id"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    evidence_file_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.evidence_files.id")
    )
    event_type: Mapped[str] = mapped_column(String(16))
    attempt_no: Mapped[int] = mapped_column(SmallInteger)
    error: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EvidenceFile(Base):
    __tablename__ = "evidence_files"
    __table_args__ = (
        CheckConstraint(_in("purpose", EVIDENCE_PURPOSES), name="purpose"),
        CheckConstraint(_in("status", FILE_STATUSES), name="status"),
        CheckConstraint("sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'", name="sha256_format"),
        CheckConstraint(
            "status <> 'CLEAN' OR (scan_status = 'CLEAN' AND rejection_reason IS NULL "
            "AND sha256 IS NOT NULL)",
            name="clean_is_scanned",
        ),
        Index("ix_evidence_files_sha256", "sha256"),
        Index("ix_evidence_files_phash", "phash"),
        Index("ix_evidence_files_order_id", "order_id"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    upload_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.uploads.id"), unique=True
    )
    purpose: Mapped[str] = mapped_column(String(24))
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id")
    )
    uploader_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    bucket: Mapped[str] = mapped_column(String(63))
    object_key: Mapped[str] = mapped_column(String(256))
    mime_type_detected: Mapped[str | None] = mapped_column(String(100))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(String(64))
    # The 64-bit perceptual hash, stored signed (reuse and near-duplicate detection).
    phash: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16))
    scan_status: Mapped[str] = mapped_column(String(16))
    rejection_reason: Mapped[str | None] = mapped_column(String(32))
    # Internal only (scanner names); the consumer API and reporting cannot read it.
    scan_detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class PaymentEvidenceSubmission(Base):
    __tablename__ = "payment_evidence_submissions"
    __table_args__ = (
        CheckConstraint(_in("role", PARTIES), name="role"),
        CheckConstraint(_in("status", SUBMISSION_STATUSES), name="status"),
        CheckConstraint("amount_claimed_paise > 0", name="amount_positive"),
        CheckConstraint(
            "role = 'SELLER' OR amount_claimed_paise IS NOT NULL", name="buyer_amount_required"
        ),
        UniqueConstraint(
            "order_id",
            "role",
            "version_no",
            name="uq_payment_evidence_submissions_order_id_role_version_no",
        ),
        Index("ix_payment_evidence_submissions_utr_normalized", "utr_normalized"),
        Index(
            "ix_payment_evidence_submissions_utr_trgm",
            "utr_normalized",
            postgresql_using="gin",
            postgresql_ops={"utr_normalized": "gin_trgm_ops"},
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.orders.id"))
    submitted_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    role: Mapped[str] = mapped_column(String(8))
    version_no: Mapped[int] = mapped_column(Integer)
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "core.payment_evidence_submissions.id",
            name="fk_payment_evidence_submissions_supersedes",
        ),
    )
    payment_route: Mapped[str] = mapped_column(String(8))
    # Empty for a seller since D-111: their amount is read from the screenshot.
    amount_claimed_paise: Mapped[int | None] = mapped_column(BigInteger)
    utr_reference: Mapped[str] = mapped_column(String(40))
    utr_normalized: Mapped[str] = mapped_column(String(35))
    upload_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.uploads.id"), unique=True
    )
    status: Mapped[str] = mapped_column(String(16), server_default="SUBMITTED")
    rejection_reason: Mapped[str | None] = mapped_column(String(32))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


class EvidenceOcrResult(Base):
    """``*_OCR_*`` values, kept apart from the typed values and never replacing them."""

    __tablename__ = "evidence_ocr_results"
    __table_args__ = (
        CheckConstraint(_in("status", OCR_STATUSES), name="status"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    evidence_file_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.evidence_files.id"), unique=True
    )
    engine: Mapped[str] = mapped_column(String(32))
    engine_version: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    utr_value: Mapped[str | None] = mapped_column(String(40))
    utr_confidence: Mapped[int | None] = mapped_column(SmallInteger)
    amount_paise: Mapped[int | None] = mapped_column(BigInteger)
    amount_confidence: Mapped[int | None] = mapped_column(SmallInteger)
    route_value: Mapped[str | None] = mapped_column(String(8))
    route_confidence: Mapped[int | None] = mapped_column(SmallInteger)
    provider: Mapped[str | None] = mapped_column(String(32))
    txn_datetime_text: Mapped[str | None] = mapped_column(String(40))
    payee_text: Mapped[str | None] = mapped_column(String(120))
    payee_confidence: Mapped[int | None] = mapped_column(SmallInteger)
    # Owner D-080 item 4 (migration 0012): more fields, read where the screenshot shows them.
    txn_date: Mapped[date | None] = mapped_column(Date)
    txn_time: Mapped[time | None] = mapped_column(Time)
    datetime_confidence: Mapped[int | None] = mapped_column(SmallInteger)
    payer_name: Mapped[str | None] = mapped_column(String(120))
    payer_name_confidence: Mapped[int | None] = mapped_column(SmallInteger)
    payer_vpa: Mapped[str | None] = mapped_column(String(255))
    payer_account_last4: Mapped[str | None] = mapped_column(String(4))
    payer_identifier_confidence: Mapped[int | None] = mapped_column(SmallInteger)
    payee_name: Mapped[str | None] = mapped_column(String(120))
    payee_name_confidence: Mapped[int | None] = mapped_column(SmallInteger)
    payee_vpa: Mapped[str | None] = mapped_column(String(255))
    payee_account_last4: Mapped[str | None] = mapped_column(String(4))
    payee_ifsc: Mapped[str | None] = mapped_column(String(11))
    payee_identifier_confidence: Mapped[int | None] = mapped_column(SmallInteger)
    transaction_status: Mapped[str | None] = mapped_column(String(16))
    transaction_status_confidence: Mapped[int | None] = mapped_column(SmallInteger)
    mean_confidence: Mapped[int | None] = mapped_column(SmallInteger)
    fields_detected: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    created_at: Mapped[datetime] = _now()


class EvidenceIntegrityResult(Base):
    """Risk signals of possible editing; never a legal finding that an image is fake."""

    __tablename__ = "evidence_integrity_results"
    __table_args__ = (
        CheckConstraint(_in("status", INTEGRITY_STATUSES), name="status"),
        CheckConstraint("risk_score BETWEEN 0 AND 100", name="risk_score"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    evidence_file_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.evidence_files.id"), unique=True
    )
    analysis_version: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    risk_score: Mapped[int] = mapped_column(SmallInteger)
    signals: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    created_at: Mapped[datetime] = _now()


class TransactionVerificationRecord(Base):
    __tablename__ = "transaction_verification_records"
    __table_args__ = (
        CheckConstraint(_in("adapter", ADAPTERS), name="adapter"),
        CheckConstraint(_in("result", VERIFICATION_RESULTS), name="result"),
        Index("ix_transaction_verification_records_order_id_created_at", "order_id", "created_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.orders.id"))
    adapter: Mapped[str] = mapped_column(String(24))
    result: Mapped[str] = mapped_column(String(16))
    matcher_version: Mapped[str | None] = mapped_column(String(16))
    # Internal only: which controls passed, failed or were uncertain (never shown to users).
    checks: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    review_reasons: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    amount_received_paise: Mapped[int | None] = mapped_column(BigInteger)
    decided_by_staff_id: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = _now()


class PaymentVerificationEvent(Base):
    __tablename__ = "payment_verification_events"
    __table_args__ = (
        Index("ix_payment_verification_events_order_id_created_at", "order_id", "created_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.orders.id"))
    event_type: Mapped[str] = mapped_column(String(40))
    actor: Mapped[str] = mapped_column(String(64))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = _now()


class PaymentReviewCase(Base):
    __tablename__ = "payment_review_cases"
    __table_args__ = (
        CheckConstraint(_in("status", REVIEW_STATUSES), name="status"),
        Index(
            "uq_payment_review_cases_order_id_open",
            "order_id",
            unique=True,
            postgresql_where=text("status IN ('OPEN', 'AWAITING_EVIDENCE')"),
        ),
        Index(
            "ix_payment_review_cases_status_priority_opened_at", "status", "priority", "opened_at"
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.orders.id"))
    status: Mapped[str] = mapped_column(String(24), server_default="OPEN")
    priority: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    reasons: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    requested_party: Mapped[str | None] = mapped_column(String(8))
    request_note: Mapped[str | None] = mapped_column(String(500))
    assigned_staff_id: Mapped[str | None] = mapped_column(String(32))
    opened_at: Mapped[datetime] = _now()
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_reason: Mapped[str | None] = mapped_column(String(500))
    # Owner D-080 items 6 and 7 (migration 0012): the amount the matching evidence shows was
    # paid, and for an underpayment what the buyer still has to pay.
    detected_paid_amount_paise: Mapped[int | None] = mapped_column(BigInteger)
    payment_shortfall_paise: Mapped[int | None] = mapped_column(BigInteger)


class ReviewCaseEvidence(Base):
    """Stronger evidence a party sends when staff ask for it (§15)."""

    __tablename__ = "review_case_evidence"
    __table_args__ = ({"schema": "core"},)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.payment_review_cases.id")
    )
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.orders.id"))
    submitted_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    upload_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.uploads.id"), unique=True
    )
    utr_reference: Mapped[str | None] = mapped_column(String(40))
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = _now()


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("amount_paise > 0", name="amount_positive"),
        CheckConstraint("amount_received_paise >= amount_paise", name="received_covers_amount"),
        CheckConstraint(_in("verified_by", VERIFIED_BY), name="verified_by"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id"), unique=True
    )
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    amount_received_paise: Mapped[int] = mapped_column(BigInteger)
    utr_normalized: Mapped[str] = mapped_column(String(35), unique=True)
    verification_record_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "core.transaction_verification_records.id", name="fk_payments_verification_record"
        ),
    )
    verified_by: Mapped[str] = mapped_column(String(16))
    verified_by_staff_id: Mapped[str | None] = mapped_column(String(32))
    verified_at: Mapped[datetime] = _now()


class OwnedItem(Base):
    """The buyer's Owned Thing (§0A, §30), created only by finalization. Access is P7."""

    __tablename__ = "owned_items"
    __table_args__ = (
        CheckConstraint(_in("access_status", ACCESS_STATUSES), name="access_status"),
        Index("ix_owned_items_user_id_access_status", "user_id", "access_status"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.products.id")
    )
    product_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.product_versions.id")
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id"), unique=True
    )
    license_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.licenses.id")
    )
    access_status: Mapped[str] = mapped_column(String(16), server_default="ACTIVE")
    content_version_hash: Mapped[str | None] = mapped_column(String(64))
    last_authorization_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
