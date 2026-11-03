"""EvidenceService: buyer and seller payment evidence, the seller's "payment not received"
statement and stronger evidence for review cases (PDF §15–§18; owner decisions D-055, D-056,
D-059, D-060).

* **Collection (D-060).** Buyer: UTR, amount paid, route and a screenshot. Seller: UTR, amount
  received, route and a screenshot. The typed fields are stored as submitted and never
  overwritten (a correction is a new version, §16 step 9); the screenshot goes through a signed
  upload bound to this order, this user and this role.
* **Acceptance is not submission.** The media pipeline (type, size, malware scan, hash, OCR,
  integrity) processes the screenshot; the verification worker accepts the evidence only when
  it is clean. For the buyer the whole process, upload to acceptance, must finish within the
  29-minute order lock (D-056); a submission after it is refused (``EVIDENCE_WINDOW_CLOSED``).
* **Order of evidence (D-055 item a).** The seller's evidence is refused until the buyer's has
  been accepted.
* **Late seller evidence (owner, D-119).** Before the 12-hour deadline the seller sends evidence
  as usual. After it, nothing is accepted until the late window opens (16 h); the window stays
  open 48 hours (to 64 h). Late evidence always goes to SUPER_ADMIN review, never completes by
  itself. After the window, staff resolve the order.
* **"Payment not received" (D-059 item e).** A seller statement and review signal only: it is
  not the required evidence, does not stop the seller timeout, does not verify or reject, and
  changes no order state. It opens a staff review case.
* **Stronger evidence (§15).** When staff request it, the requested party sends extra files and
  an optional note through the review case; the order state does not change.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime
from typing import Final

from sqlalchemy import Row, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import record_audit
from strading.auth.context import AuthContext
from strading.auth.services import AuthServices
from strading.core.config import Settings
from strading.core.envelope import ErrorDetail, MoneyOut
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.db.models.evidence import (
    PaymentEvidenceSubmission,
    PaymentReviewCase,
    PaymentVerificationEvent,
    ReviewCaseEvidence,
)
from strading.db.models.orders import Order, SellerPaymentStatement
from strading.db.models.products import Upload
from strading.db.public_ids import insert_with_public_id
from strading.domain.money import money_json
from strading.ops.outbox import enqueue_event
from strading.orders.policies import SELLER_TIMEOUTS_KEY, SellerTimeoutPolicy, required
from strading.orders.service import order_for_party, public_id, role_of, user_actor
from strading.orders.views import (
    MESSAGE_SUBMITTED,
    EvidenceSubmissionOut,
    ReviewEvidenceOut,
    StatementOut,
)
from strading.payments.matching import IST
from strading.products.policies import check_upload_request, current_upload_rules
from strading.products.views import UploadOut
from strading.storage.services import StorageServices

logger = logging.getLogger(__name__)

_HOUR: Final = 3600
UPLOAD_RECEIVED: Final = "upload.received"
MAX_ADDITIONAL_FILES: Final = 5
_UTR_STRIP = re.compile(r"[\s\-/.]")
UTR_PATTERN: Final = re.compile(r"^[A-Z0-9]{6,35}$")


def normalize_utr(raw: str) -> str:
    """Canonical UTR/reference: spaces, dashes, slashes and dots removed, upper case (D-018)."""
    value = _UTR_STRIP.sub("", raw).upper()
    if not UTR_PATTERN.fullmatch(value):
        raise AppError(
            ErrorCode.VALIDATION_ERROR, details=[ErrorDetail(loc="body.utr", type="invalid_utr")]
        )
    return value


def _seller_may_submit(order: Order) -> bool:
    return order.status == "AWAITING_SELLER_EVIDENCE" or (
        order.status == "FROZEN" and order.frozen_from_status == "AWAITING_SELLER_EVIDENCE"
    )


async def check_seller_window(session: AsyncSession, order: Order, now: datetime) -> None:
    """The seller's evidence is refused between the deadline and the late window, and after the
    late window has closed (owner, D-119). Staff then resolve the order."""
    clock = order.seller_evidence_clock_started_at
    if clock is None:
        return
    timeouts = await required(session, SELLER_TIMEOUTS_KEY, SellerTimeoutPolicy)
    window = timeouts.value.seller_window(clock, now)
    if window.state == "NOT_YET" and window.opens_at is not None:
        raise AppError(
            ErrorCode.CONFLICT_STATE,
            "The deadline has passed. You can send late evidence from "
            f"{window.opens_at.astimezone(IST):%d %b %Y, %H:%M} IST.",
        )
    if window.state == "CLOSED":
        raise AppError(
            ErrorCode.EVIDENCE_WINDOW_CLOSED,
            "The time to send evidence for this sale has ended. Our team will review the order.",
        )


async def verification_event(
    session: AsyncSession,
    order_id: uuid.UUID,
    event_type: str,
    *,
    actor: str,
    detail: dict[str, object] | None = None,
) -> None:
    await session.execute(
        pg_insert(PaymentVerificationEvent).values(
            id=uuid7(),
            order_id=order_id,
            event_type=event_type,
            actor=actor[:64],
            detail=detail or {},
        )
    )


class EvidenceService:
    def __init__(
        self,
        auth_services: AuthServices,
        storage: StorageServices | None,
        settings: Settings,
    ) -> None:
        self._auth = auth_services
        self._storage = storage
        self._settings = settings

    async def _limit(self, auth: AuthContext) -> None:
        await self._auth.rate_limiter.hit(
            "evidence.user",
            auth.user_public_id,
            limit=self._settings.evidence_limit_per_user_per_hour,
            window_seconds=_HOUR,
        )

    def _now(self) -> datetime:
        return self._auth.clock()

    # ---- uploads ---------------------------------------------------------------------------
    async def _issue(
        self,
        session: AsyncSession,
        auth: AuthContext,
        *,
        purpose: str,
        order_id: uuid.UUID,
        content_type: str,
        file_name: str,
        size_bytes: int,
    ) -> UploadOut:
        if self._storage is None:
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        storage = self._storage
        rules = await current_upload_rules(
            session, max_file_bytes=self._settings.media_max_file_bytes
        )
        if rules is None:
            logger.error("upload_rules_unavailable")
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        allowed = rules.rules.allowed(purpose, "")
        extension = check_upload_request(
            allowed, content_type=content_type, file_name=file_name, size_bytes=size_bytes
        )
        object_key = f"q/{uuid7()}"
        expires_at = self._now() + storage.upload_ttl
        upload_public_id = await insert_with_public_id(
            session,
            "UPL",
            lambda pid: pg_insert(Upload).values(
                id=uuid7(),
                public_id=pid,
                user_id=auth.user_id,
                purpose=purpose,
                order_id=order_id,
                declared_content_type=content_type,
                declared_extension=extension,
                declared_size_bytes=size_bytes,
                object_key=object_key,
                uploads_policy_version=rules.version,
                expires_at=expires_at,
            ),
            constraint="uq_uploads_public_id",
        )
        signed = storage.signer.signed_put(
            bucket=storage.buckets.quarantine,
            key=object_key,
            content_type=content_type,
            max_bytes=size_bytes,
            ttl=storage.upload_ttl,
        )
        return UploadOut(
            upload_id=upload_public_id,
            method="PUT",
            signed_put_url=signed.url,
            required_headers=signed.headers,
            expires_at=expires_at,
        )

    async def issue_evidence_upload(
        self,
        session: AsyncSession,
        auth: AuthContext,
        order_public_id: str,
        *,
        content_type: str,
        file_name: str,
        size_bytes: int,
    ) -> UploadOut:
        order = await order_for_party(session, auth, order_public_id)
        await self._limit(auth)
        if role_of(order, auth) == "BUYER":
            self._check_buyer_can_submit(order)
        elif not _seller_may_submit(order):
            raise AppError(
                ErrorCode.CONFLICT_STATE,
                "Seller evidence is accepted only after the buyer's payment evidence.",
            )
        else:
            await check_seller_window(session, order, self._now())
        return await self._issue(
            session,
            auth,
            purpose="PAYMENT_EVIDENCE",
            order_id=order.id,
            content_type=content_type,
            file_name=file_name,
            size_bytes=size_bytes,
        )

    async def _claim(
        self,
        session: AsyncSession,
        auth: AuthContext,
        *,
        upload_public_id: str,
        purpose: str,
        order_id: uuid.UUID,
    ) -> uuid.UUID:
        """Claim an upload exactly once: same user, order and purpose, unexpired."""
        row = (
            await session.execute(
                select(
                    Upload.id,
                    Upload.purpose,
                    Upload.order_id,
                    Upload.claimed_at,
                    Upload.expires_at,
                    Upload.status,
                )
                .where(
                    Upload.public_id == public_id(upload_public_id, "UPL"),
                    Upload.user_id == auth.user_id,
                )
                .with_for_update()
            )
        ).one_or_none()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND)
        if (
            row.purpose != purpose
            or row.order_id != order_id
            or row.claimed_at is not None
            or row.status != "ISSUED"
            or row.expires_at <= self._now()
        ):
            raise AppError(
                ErrorCode.CONFLICT_STATE, "This upload cannot be used here. Please upload again."
            )
        await session.execute(
            update(Upload).where(Upload.id == row.id).values(claimed_at=func.now())
        )
        return uuid.UUID(str(row.id))

    # ---- submissions -----------------------------------------------------------------------
    def _check_buyer_can_submit(self, order: Order) -> None:
        if order.status == "EXPIRED" or (
            order.status == "AWAITING_BUYER_EVIDENCE" and self._now() >= order.lock_expires_at
        ):
            raise AppError(ErrorCode.EVIDENCE_WINDOW_CLOSED)
        if order.status != "AWAITING_BUYER_EVIDENCE":
            raise AppError(ErrorCode.CONFLICT_STATE, "Payment evidence is not expected now.")
        if order.buyer_evidence_status == "SUBMITTED":
            raise AppError(ErrorCode.CONFLICT_STATE, "Your evidence is still being checked.")
        if order.buyer_evidence_status == "ACCEPTED":
            raise AppError(ErrorCode.CONFLICT_STATE, "Your evidence has already been accepted.")

    async def submit(
        self,
        session: AsyncSession,
        auth: AuthContext,
        order_public_id: str,
        *,
        role: str,
        utr: str,
        amount_paise: int | None,
        payment_route: str,
        upload_public_id: str,
    ) -> EvidenceSubmissionOut:
        order = await order_for_party(session, auth, order_public_id, lock=True)
        if role_of(order, auth) != role:
            raise AppError(ErrorCode.FORBIDDEN)
        await self._limit(auth)
        if role == "BUYER":
            self._check_buyer_can_submit(order)
            status_column = "buyer_evidence_status"
        else:
            if not _seller_may_submit(order):
                # D-055 item a: the seller's evidence only after the buyer's is accepted.
                raise AppError(
                    ErrorCode.CONFLICT_STATE,
                    "Seller evidence is accepted only after the buyer's payment evidence.",
                )
            if order.seller_evidence_status == "SUBMITTED":
                raise AppError(ErrorCode.CONFLICT_STATE, "Your evidence is still being checked.")
            if order.seller_evidence_status == "ACCEPTED":
                raise AppError(ErrorCode.CONFLICT_STATE, "Your evidence has already been accepted.")
            await check_seller_window(session, order, self._now())
            status_column = "seller_evidence_status"
        utr_normalized = normalize_utr(utr)
        upload_id = await self._claim(
            session,
            auth,
            upload_public_id=upload_public_id,
            purpose="PAYMENT_EVIDENCE",
            order_id=order.id,
        )
        previous = (
            await session.execute(
                select(PaymentEvidenceSubmission.id, PaymentEvidenceSubmission.version_no)
                .where(
                    PaymentEvidenceSubmission.order_id == order.id,
                    PaymentEvidenceSubmission.role == role,
                )
                .order_by(PaymentEvidenceSubmission.version_no.desc())
                .limit(1)
            )
        ).one_or_none()
        version_no = 1 if previous is None else int(previous.version_no) + 1
        submission_id = uuid7()
        submission_public_id = await insert_with_public_id(
            session,
            "EVS",
            lambda pid: pg_insert(PaymentEvidenceSubmission).values(
                id=submission_id,
                public_id=pid,
                order_id=order.id,
                submitted_by_user_id=auth.user_id,
                role=role,
                version_no=version_no,
                supersedes_id=None if previous is None else previous.id,
                payment_route=payment_route,
                amount_claimed_paise=amount_paise,
                utr_reference=utr.strip()[:40],
                utr_normalized=utr_normalized,
                upload_id=upload_id,
            ),
            constraint="uq_payment_evidence_submissions_public_id",
        )
        await session.execute(
            update(Order)
            .where(Order.id == order.id)
            .values({status_column: "SUBMITTED", "updated_at": func.now()})
        )
        await verification_event(
            session,
            order.id,
            "EVIDENCE_SUBMITTED",
            actor=auth.user_public_id,
            detail={"role": role, "version_no": version_no},
        )
        await enqueue_event(
            session,
            aggregate_type="upload",
            aggregate_id=str(upload_id),
            event_type=UPLOAD_RECEIVED,
            payload={
                "upload_id": str(upload_id),
                "target": "PAYMENT_EVIDENCE",
                "target_id": str(submission_id),
            },
        )
        await record_audit(
            session,
            actor=user_actor(auth),
            action="payment_evidence.submitted",
            resource_type="order",
            resource_id=order.public_id,
            after={"role": role, "version_no": version_no, "payment_route": payment_route},
        )
        row = (
            await session.execute(
                select(PaymentEvidenceSubmission.created_at).where(
                    PaymentEvidenceSubmission.id == submission_id
                )
            )
        ).scalar_one()
        return EvidenceSubmissionOut(
            submission_id=submission_public_id,
            order_id=order.public_id,
            role=role,  # type: ignore[arg-type]
            version_no=version_no,
            status="SUBMITTED",
            payment_route=payment_route,  # type: ignore[arg-type]
            amount=None if amount_paise is None else MoneyOut(**money_json(amount_paise)),
            created_at=row,
            message=MESSAGE_SUBMITTED,
        )

    # ---- "payment not received" (D-059 item e) -----------------------------------------------
    async def payment_not_received(
        self, session: AsyncSession, auth: AuthContext, order_public_id: str, *, note: str | None
    ) -> StatementOut:
        order = await order_for_party(session, auth, order_public_id, lock=True)
        if role_of(order, auth) != "SELLER":
            raise AppError(ErrorCode.FORBIDDEN)
        if order.status not in {"AWAITING_SELLER_EVIDENCE", "VERIFYING", "UNDER_REVIEW", "FROZEN"}:
            raise AppError(ErrorCode.CONFLICT_STATE, "This statement is not expected now.")
        await self._limit(auth)
        await session.execute(
            pg_insert(SellerPaymentStatement).values(
                id=uuid7(),
                order_id=order.id,
                seller_user_id=auth.user_id,
                statement="PAYMENT_NOT_RECEIVED",
                note=note,
            )
        )
        await verification_event(
            session, order.id, "SELLER_REPORTED_NOT_RECEIVED", actor=auth.user_public_id
        )
        open_case = (
            await session.execute(
                select(PaymentReviewCase.id).where(
                    PaymentReviewCase.order_id == order.id,
                    PaymentReviewCase.status.in_(("OPEN", "AWAITING_EVIDENCE")),
                )
            )
        ).scalar_one_or_none()
        if open_case is None:
            await insert_with_public_id(
                session,
                "CASE",
                lambda pid: pg_insert(PaymentReviewCase).values(
                    id=uuid7(),
                    public_id=pid,
                    order_id=order.id,
                    priority=50,
                    reasons=["SELLER_REPORTED_NOT_RECEIVED"],
                ),
                constraint="uq_payment_review_cases_public_id",
            )
        await record_audit(
            session,
            actor=user_actor(auth),
            action="payment.seller_reported_not_received",
            resource_type="order",
            resource_id=order.public_id,
            after={"status": order.status},
        )
        await enqueue_event(
            session,
            aggregate_type="order",
            aggregate_id=order.public_id,
            event_type="order.seller_reported_not_received",
            payload={"order_id": order.public_id},
        )
        return StatementOut(
            order_id=order.public_id,
            statement="PAYMENT_NOT_RECEIVED",
            message=(
                "Thank you. Our team will review this order. Your payment evidence is still "
                "required if you received the payment."
            ),
        )

    # ---- stronger evidence for a review case (§15) ---------------------------------------------
    async def _case_for_party(
        self, session: AsyncSession, auth: AuthContext, case_public_id: str
    ) -> tuple[Row[uuid.UUID, str, uuid.UUID, str, str | None], Order]:
        # The consumer API role may read only these review-case columns (migration 0008).
        case = (
            await session.execute(
                select(
                    PaymentReviewCase.id,
                    PaymentReviewCase.public_id,
                    PaymentReviewCase.order_id,
                    PaymentReviewCase.status,
                    PaymentReviewCase.requested_party,
                ).where(PaymentReviewCase.public_id == public_id(case_public_id, "CASE"))
            )
        ).one_or_none()
        if case is None:
            raise AppError(ErrorCode.NOT_FOUND)
        order = (await session.execute(select(Order).where(Order.id == case.order_id))).scalar_one()
        if auth.user_id not in {order.buyer_user_id, order.seller_user_id}:
            raise AppError(ErrorCode.NOT_FOUND)
        if case.status != "AWAITING_EVIDENCE" or case.requested_party != role_of(order, auth):
            raise AppError(
                ErrorCode.CONFLICT_STATE, "No additional evidence is requested from you."
            )
        return case, order

    async def issue_additional_upload(
        self,
        session: AsyncSession,
        auth: AuthContext,
        case_public_id: str,
        *,
        content_type: str,
        file_name: str,
        size_bytes: int,
    ) -> UploadOut:
        _, order = await self._case_for_party(session, auth, case_public_id)
        await self._limit(auth)
        return await self._issue(
            session,
            auth,
            purpose="ADDITIONAL_EVIDENCE",
            order_id=order.id,
            content_type=content_type,
            file_name=file_name,
            size_bytes=size_bytes,
        )

    async def submit_additional(
        self,
        session: AsyncSession,
        auth: AuthContext,
        case_public_id: str,
        *,
        upload_public_ids: list[str],
        utr: str | None,
        note: str | None,
    ) -> ReviewEvidenceOut:
        case, order = await self._case_for_party(session, auth, case_public_id)
        if not 1 <= len(upload_public_ids) <= MAX_ADDITIONAL_FILES:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                details=[ErrorDetail(loc="body.upload_ids", type="invalid")],
            )
        await self._limit(auth)
        for upload_public_id in upload_public_ids:
            upload_id = await self._claim(
                session,
                auth,
                upload_public_id=upload_public_id,
                purpose="ADDITIONAL_EVIDENCE",
                order_id=order.id,
            )
            evidence_id = uuid7()
            await session.execute(
                pg_insert(ReviewCaseEvidence).values(
                    id=evidence_id,
                    case_id=case.id,
                    order_id=order.id,
                    submitted_by_user_id=auth.user_id,
                    upload_id=upload_id,
                    utr_reference=None if utr is None else utr.strip()[:40],
                    note=note,
                )
            )
            await enqueue_event(
                session,
                aggregate_type="upload",
                aggregate_id=str(upload_id),
                event_type=UPLOAD_RECEIVED,
                payload={
                    "upload_id": str(upload_id),
                    "target": "ADDITIONAL_EVIDENCE",
                    "target_id": str(evidence_id),
                },
            )
        await verification_event(
            session,
            order.id,
            "ADDITIONAL_EVIDENCE_SUBMITTED",
            actor=auth.user_public_id,
            detail={"files": len(upload_public_ids)},
        )
        await record_audit(
            session,
            actor=user_actor(auth),
            action="payment_review.additional_evidence_submitted",
            resource_type="payment_review_case",
            resource_id=case.public_id,
            after={"files": len(upload_public_ids)},
        )
        return ReviewEvidenceOut(
            case_id=case.public_id,
            order_id=order.public_id,
            received=len(upload_public_ids),
            message="Thank you. Our team will review the additional evidence.",
        )
