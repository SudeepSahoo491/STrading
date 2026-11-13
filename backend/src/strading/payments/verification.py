"""TransactionVerificationService: adapter-based verification of one order (PDF §15, §16, §56;
owner decisions D-058 and D-060).

**Adapters.** The service runs one adapter per order:

* ``EvidenceMatchAdapter`` (the V1 default, D-060, an explicit owner exception to PDF §1/§15/
  §91): gathers the facts (typed fields, OCR readings, integrity results, reuse lookups, fraud
  signals, account states) and runs the deterministic ``PaymentMatchService``. It compares
  submitted evidence; **it never claims that money moved through a bank.**
* ``ManualReviewAdapter``: sends every order to staff (the D-058 fallback, used when matching
  cannot run, e.g. a missing matching policy).
* A future authorized bank/PSP/reconciliation adapter plugs in here only when legally and
  technically available, explicitly approved and enabled by configuration (D-058 item g).
  Consumer banking apps are never scraped.

**Outcome.** ``MATCHED`` → the §56 finalization runs in the same transaction, inside a savepoint
that re-checks everything. Anything else (``MISMATCHED``, ``INCONCLUSIVE``, or a finalization the
re-checks block) is **recorded and held** (owner, D-068): the order stays ``VERIFYING``, nothing
completes, no entitlement is granted, no money or capacity is added or deducted, and **no staff
case is opened automatically**. A held order goes to ``UNDER_REVIEW`` with a payment-review case
only when a party asks for help (``request_review``) or staff open it on a customer's request.
Each ``VERIFYING`` order is verified once: its evidence cannot change while it waits. The system
**never rejects automatically** (D-060): rejection is a staff decision.

Two exceptions open a case by themselves: an amount-only mismatch (D-078 item 3) and seller
evidence sent after the 12-hour deadline (owner, D-119).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Protocol

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.db.models.behaviour import AdminInterventionCase
from strading.db.models.evidence import (
    EvidenceFile,
    EvidenceIntegrityResult,
    EvidenceOcrResult,
    Payment,
    PaymentEvidenceSubmission,
    PaymentReviewCase,
    TransactionVerificationRecord,
)
from strading.db.models.identity import User
from strading.db.models.orders import ManualPaymentInstruction, Order, SellerPaymentStatement
from strading.db.models.rewards import Settlement
from strading.db.public_ids import insert_with_public_id
from strading.listings.capacity import CapacityError
from strading.ops.outbox import enqueue_event
from strading.orders.evidence import verification_event
from strading.orders.policies import (
    FRAUD_SIGNALS_KEY,
    MATCHING_KEY,
    SELLER_TIMEOUTS_KEY,
    FraudSignalPolicy,
    MatchingPolicy,
    SellerTimeoutPolicy,
    required,
)
from strading.orders.transitions import freeze_settlement, lock_order, move_order
from strading.payments.finalization import (
    FinalizationBlockedError,
    FinalizationRequest,
    finalize,
)
from strading.payments.fraud import FraudSignalService, Signal
from strading.payments.matching import (
    InstructionFacts,
    IntegrityFacts,
    MatchFacts,
    MatchResult,
    OcrFacts,
    SideEvidence,
    SignalFact,
    amount_only_mismatch,
    match,
)

logger = logging.getLogger(__name__)

ACTOR: Final = Actor.system("transaction-verification")


def _seller_amount(seller: _Side, ocr: OcrFacts | None, minimum: int) -> int | None:
    """The seller types no amount (D-111): it is what OCR read with confidence, otherwise
    nothing, and nothing can never complete an order."""
    if seller.amount_paise is not None:
        return seller.amount_paise
    if ocr is None or ocr.amount_paise is None or (ocr.amount_confidence or 0) < minimum:
        return None
    return ocr.amount_paise


@dataclass(frozen=True, slots=True)
class _Side:
    submission_id: uuid.UUID
    role: str
    utr: str
    amount_paise: int | None
    route: str
    created_at: datetime
    file_id: uuid.UUID | None
    sha256: str | None
    phash: int | None


class VerificationAdapter(Protocol):
    name: str

    async def verify(self, session: AsyncSession, order: Order, now: datetime) -> MatchResult: ...


class ManualReviewAdapter:
    """Every order goes to staff (D-058 fallback). Never returns ``MATCHED``."""

    name = "MANUAL_REVIEW"

    async def verify(self, session: AsyncSession, order: Order, now: datetime) -> MatchResult:
        return MatchResult("INCONCLUSIVE", ())


_REUSED_SHA = text(
    """
    SELECT 1 FROM core.evidence_files
    WHERE sha256 = :sha AND id <> :file AND (order_id IS DISTINCT FROM :order)
      AND purpose IN ('PAYMENT_EVIDENCE', 'ADDITIONAL_EVIDENCE') LIMIT 1
    """
)
# A screenshot whose OCR-read reference belongs to another order is a recycled screenshot, even
# when the typed UTR was changed (content reuse). Perceptual hashes are not used for this: in
# tuning, different payments made through the same app layout had a 64-bit pHash distance of 0,
# so a pixel-similarity test would flag genuine payments (engineering note, D-060).
_OCR_UTR_ELSEWHERE = text(
    """
    SELECT 1 FROM core.evidence_ocr_results r
    JOIN core.evidence_files f ON f.id = r.evidence_file_id
    WHERE r.utr_value = :utr AND r.utr_confidence >= :confidence
      AND (f.order_id IS DISTINCT FROM :order)
    UNION ALL
    SELECT 1 FROM core.payment_evidence_submissions
    WHERE utr_normalized = :utr AND order_id <> :order
    UNION ALL
    SELECT 1 FROM core.payments WHERE utr_normalized = :utr AND order_id <> :order
    LIMIT 1
    """
)
_UTR_ELSEWHERE = text(
    """
    SELECT 1 FROM core.payment_evidence_submissions
    WHERE utr_normalized = :utr AND order_id <> :order
    UNION ALL
    SELECT 1 FROM core.payments WHERE utr_normalized = :utr AND order_id <> :order
    LIMIT 1
    """
)


class EvidenceMatchAdapter:
    """D-060: automatic buyer ↔ seller evidence matching."""

    name = "EVIDENCE_MATCH"

    def __init__(self) -> None:
        self.signals: list[Signal] = []
        self.policy: MatchingPolicy | None = None
        # The amount both parties reported as paid (used only when it alone is the problem).
        self.agreed_amount_paise: int | None = None
        self.late_seller_evidence = False

    async def _side(self, session: AsyncSession, order_id: uuid.UUID, role: str) -> _Side | None:
        row = (
            await session.execute(
                select(
                    PaymentEvidenceSubmission,
                    EvidenceFile.id,
                    EvidenceFile.sha256,
                    EvidenceFile.phash,
                )
                .join(
                    EvidenceFile,
                    EvidenceFile.upload_id == PaymentEvidenceSubmission.upload_id,
                    isouter=True,
                )
                .where(
                    PaymentEvidenceSubmission.order_id == order_id,
                    PaymentEvidenceSubmission.role == role,
                    PaymentEvidenceSubmission.status == "ACCEPTED",
                )
                .order_by(PaymentEvidenceSubmission.version_no.desc())
                .limit(1)
            )
        ).one_or_none()
        if row is None:
            return None
        submission = row[0]
        return _Side(
            submission_id=submission.id,
            role=role,
            utr=submission.utr_normalized,
            amount_paise=submission.amount_claimed_paise,
            route=submission.payment_route,
            created_at=submission.created_at,
            file_id=row[1],
            sha256=row[2],
            phash=row[3],
        )

    @staticmethod
    async def _ocr(session: AsyncSession, file_id: uuid.UUID | None) -> OcrFacts | None:
        if file_id is None:
            return None
        row = (
            await session.execute(
                select(EvidenceOcrResult).where(EvidenceOcrResult.evidence_file_id == file_id)
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        return OcrFacts(
            status=row.status,
            utr=row.utr_value,
            utr_confidence=row.utr_confidence,
            amount_paise=row.amount_paise,
            amount_confidence=row.amount_confidence,
            route=row.route_value,
            route_confidence=row.route_confidence,
            txn_date=row.txn_date,
            txn_time=row.txn_time,
            datetime_confidence=row.datetime_confidence,
            payer_name=row.payer_name,
            payer_name_confidence=row.payer_name_confidence,
            payer_vpa=row.payer_vpa,
            payer_account_last4=row.payer_account_last4,
            payer_identifier_confidence=row.payer_identifier_confidence,
            payee_name=row.payee_name,
            payee_name_confidence=row.payee_name_confidence,
            payee_vpa=row.payee_vpa,
            payee_account_last4=row.payee_account_last4,
            payee_ifsc=row.payee_ifsc,
            payee_identifier_confidence=row.payee_identifier_confidence,
            transaction_status=row.transaction_status,
            transaction_status_confidence=row.transaction_status_confidence,
        )

    @staticmethod
    async def _integrity(session: AsyncSession, file_id: uuid.UUID | None) -> IntegrityFacts | None:
        if file_id is None:
            return None
        row = (
            await session.execute(
                select(EvidenceIntegrityResult.status, EvidenceIntegrityResult.risk_score).where(
                    EvidenceIntegrityResult.evidence_file_id == file_id
                )
            )
        ).one_or_none()
        return None if row is None else IntegrityFacts(row.status, int(row.risk_score))

    @staticmethod
    async def _reused(
        session: AsyncSession,
        side: _Side,
        order_id: uuid.UUID,
        ocr: OcrFacts | None,
        confidence: int,
    ) -> bool:
        """The same file (SHA-256) on another order, or a confidently read reference that
        belongs to another order."""
        if side.file_id is None:
            return False
        if (
            side.sha256 is not None
            and (
                await session.execute(
                    _REUSED_SHA, {"sha": side.sha256, "file": side.file_id, "order": order_id}
                )
            ).first()
        ):
            return True
        if ocr is not None and ocr.utr is not None and (ocr.utr_confidence or 0) >= confidence:
            found = await session.execute(
                _OCR_UTR_ELSEWHERE,
                {"utr": ocr.utr, "confidence": confidence, "order": order_id},
            )
            return found.first() is not None
        return False

    async def verify(self, session: AsyncSession, order: Order, now: datetime) -> MatchResult:
        policy = (await required(session, MATCHING_KEY, MatchingPolicy)).value
        self.policy = policy
        fraud_policy = (await required(session, FRAUD_SIGNALS_KEY, FraudSignalPolicy)).value
        timeouts = await required(session, SELLER_TIMEOUTS_KEY, SellerTimeoutPolicy)
        buyer = await self._side(session, order.id, "BUYER")
        seller = await self._side(session, order.id, "SELLER")
        if buyer is None or seller is None:
            return MatchResult("INCONCLUSIVE", ())
        instruction = (
            await session.execute(
                select(ManualPaymentInstruction).where(
                    ManualPaymentInstruction.order_id == order.id
                )
            )
        ).scalar_one()
        utr_elsewhere = (
            await session.execute(_UTR_ELSEWHERE, {"utr": buyer.utr, "order": order.id})
        ).first() is not None or (
            seller.utr != buyer.utr
            and (
                await session.execute(_UTR_ELSEWHERE, {"utr": seller.utr, "order": order.id})
            ).first()
            is not None
        )
        identical = bool(buyer.sha256 and buyer.sha256 == seller.sha256)
        self.signals = await FraudSignalService(fraud_policy).evaluate(
            session, order, utr=buyer.utr, now=now
        )
        standing = (
            await session.execute(
                select(func.count())
                .select_from(User)
                .where(
                    User.id.in_((order.buyer_user_id, order.seller_user_id)),
                    User.status == "ACTIVE",
                )
            )
        ).scalar_one() == 2
        red_flag = (
            await session.execute(
                select(AdminInterventionCase.id)
                .where(
                    AdminInterventionCase.user_id.in_((order.buyer_user_id, order.seller_user_id)),
                    AdminInterventionCase.status == "OPEN",
                )
                .limit(1)
            )
        ).first()
        settlement_status = (
            await session.execute(select(Settlement.status).where(Settlement.order_id == order.id))
        ).scalar_one()
        clock = order.seller_evidence_clock_started_at
        freeze_hours = timeouts.value.freeze_after_hours
        on_time = (
            settlement_status != "FROZEN"
            and clock is not None
            and seller.created_at < clock + timedelta(hours=freeze_hours)
        )
        # D-119: evidence sent after the deadline always goes to SUPER_ADMIN.
        self.late_seller_evidence = clock is not None and seller.created_at >= clock + timedelta(
            hours=freeze_hours
        )
        statement = (
            await session.execute(
                select(SellerPaymentStatement.id)
                .where(SellerPaymentStatement.order_id == order.id)
                .limit(1)
            )
        ).first()
        buyer_ocr = await self._ocr(session, buyer.file_id)
        seller_ocr = await self._ocr(session, seller.file_id)
        minimum = policy.ocr_min_confidence
        seller_amount = _seller_amount(seller, seller_ocr, minimum)
        if buyer.amount_paise == seller_amount:
            self.agreed_amount_paise = buyer.amount_paise
        facts = MatchFacts(
            order_amount_paise=order.amount_paise,
            instruction_route=instruction.route,
            buyer=SideEvidence(
                "BUYER",
                buyer.utr,
                buyer.amount_paise,
                buyer.route,
                buyer_ocr,
                await self._integrity(session, buyer.file_id),
            ),
            seller=SideEvidence(
                "SELLER",
                seller.utr,
                seller_amount,
                seller.route,
                seller_ocr,
                await self._integrity(session, seller.file_id),
            ),
            utr_used_elsewhere=utr_elsewhere,
            buyer_file_reused=await self._reused(session, buyer, order.id, buyer_ocr, minimum),
            seller_file_reused=await self._reused(session, seller, order.id, seller_ocr, minimum),
            identical_evidence=identical,
            signals=[SignalFact(s.code, s.blocking) for s in self.signals],
            accounts_in_good_standing=standing and red_flag is None,
            seller_evidence_on_time=on_time,
            not_received_statement=statement is not None,
            ocr_min_confidence=policy.ocr_min_confidence,
            amount_tolerance_paise=policy.amount_tolerance_paise,
            time_tolerance_minutes=policy.time_tolerance_minutes,
            integrity_block_score=policy.integrity_block_score,
            integrity_review_score=policy.integrity_review_score,
            instruction=InstructionFacts(
                beneficiary_name=instruction.beneficiary_name,
                account_last4=instruction.account_last4,
                ifsc=instruction.ifsc,
                vpa_masked=instruction.upi_vpa_masked,
            ),
            order_created_at=order.created_at,
            now=now,
        )
        result = match(facts)
        # The matcher's own findings are recorded as signals too, for staff and for P8.
        extra = {
            "UTR_REUSED": facts.utr_used_elsewhere,
            "EVIDENCE_REUSED": facts.buyer_file_reused or facts.seller_file_reused,
            "IDENTICAL_EVIDENCE": facts.identical_evidence,
        }
        for code, present in extra.items():
            if present:
                self.signals.append(
                    Signal(code, "HIGH", True, order.buyer_user_id, order.seller_user_id)
                )
        return result


def _priority(result: MatchResult, reasons: list[str]) -> int:
    serious = {
        "UTR_REUSED",
        "EVIDENCE_REUSED",
        "IDENTICAL_EVIDENCE",
        "SHARED_DEVICE",
        "SHARED_PAYOUT_DESTINATION",
        "CIRCULAR_TRADE",
        "RECIPROCAL_TRADE",
    }
    if any(reason in serious or reason.startswith("INTEGRITY_SUSPICIOUS") for reason in reasons):
        return 80
    return 60 if result.result == "MISMATCHED" else 40


async def open_review_case(
    session: AsyncSession, order: Order, *, reasons: list[str], priority: int
) -> str:
    """Open the order's payment-review case, or add the reasons to the open one."""
    existing = (
        await session.execute(
            select(PaymentReviewCase.id, PaymentReviewCase.public_id, PaymentReviewCase.reasons)
            .where(
                PaymentReviewCase.order_id == order.id,
                PaymentReviewCase.status.in_(("OPEN", "AWAITING_EVIDENCE")),
            )
            .with_for_update()
        )
    ).one_or_none()
    if existing is not None:
        merged = sorted({*existing.reasons, *reasons})
        await session.execute(
            update(PaymentReviewCase)
            .where(PaymentReviewCase.id == existing.id)
            .values(reasons=merged, priority=func.greatest(PaymentReviewCase.priority, priority))
        )
        return str(existing.public_id)
    return await insert_with_public_id(
        session,
        "CASE",
        lambda pid: pg_insert(PaymentReviewCase).values(
            id=uuid7(),
            public_id=pid,
            order_id=order.id,
            priority=priority,
            reasons=sorted(set(reasons)),
        ),
        constraint="uq_payment_review_cases_public_id",
    )


class TransactionVerificationService:
    def __init__(
        self,
        adapter_factory: type[EvidenceMatchAdapter]
        | type[ManualReviewAdapter] = EvidenceMatchAdapter,
    ) -> None:
        self._adapter_factory = adapter_factory

    async def verify_order(  # noqa: PLR0911 - one outcome per path
        self, session: AsyncSession, order_id: uuid.UUID, now: datetime
    ) -> str:
        """Verify one ``VERIFYING`` order. Returns the outcome (for logs and tests)."""
        order = await lock_order(session, order_id)
        if order.status != "VERIFYING":
            return "SKIPPED"
        already = await session.execute(select(Payment.id).where(Payment.order_id == order.id))
        if already.first() is not None:
            return "SKIPPED"
        if await latest_result(session, order.id) is not None:
            return "SKIPPED"  # already verified and held (D-068); its evidence cannot change
        adapter = self._adapter_factory()
        try:
            result = await adapter.verify(session, order, now)
        except AppError:
            # A matching policy is unavailable: fail closed to staff review (D-058).
            logger.error(  # noqa: TRY400 - an expected condition; no traceback
                "verification_matching_unavailable", extra={"order_id": order.public_id}
            )
            adapter, result = ManualReviewAdapter(), MatchResult("INCONCLUSIVE", ())
        policy = getattr(adapter, "policy", None)
        matcher_version = None if policy is None else policy.matcher_version
        signals = getattr(adapter, "signals", [])
        await FraudSignalService.record(session, order.id, signals)
        await session.execute(
            pg_insert(TransactionVerificationRecord).values(
                id=uuid7(),
                order_id=order.id,
                adapter=adapter.name,
                result=result.result,
                matcher_version=matcher_version,
                checks=result.as_json(),
                review_reasons=result.review_reasons,
            )
        )
        await verification_event(
            session, order.id, f"VERIFICATION_{result.result}", actor=ACTOR.actor_id or "system"
        )
        reasons = result.review_reasons or ["MANUAL_REVIEW"]
        if result.result == "MATCHED":
            try:
                async with session.begin_nested():
                    await finalize(
                        session,
                        order,
                        FinalizationRequest(
                            verified_by="SYSTEM_MATCH",
                            actor=ACTOR,
                            amount_received_paise=order.amount_paise,
                            adapter="EVIDENCE_MATCH",
                            matcher_version=matcher_version,
                        ),
                    )
            except FinalizationBlockedError as blocked:
                reasons = [f"FINALIZATION_{blocked.reason}"]
            except (CapacityError, AppError) as exc:
                logger.warning(
                    "finalization_failed",
                    extra={"order_id": order.public_id, "error": type(exc).__name__},
                )
                reasons = ["FINALIZATION_FAILED"]
            else:
                return "COMPLETED"
            await session.refresh(order)
        paid = getattr(adapter, "agreed_amount_paise", None)
        if getattr(adapter, "late_seller_evidence", False):
            await self._late_review(session, order, reasons)
            return "UNDER_REVIEW"
        if amount_only_mismatch(result) and paid is not None:
            await self._auto_review(session, order, reasons, paid)
            return "UNDERPAID" if paid < order.amount_paise else "UNDER_REVIEW"
        await self._hold(session, order, result, reasons)
        return "HELD"

    async def _auto_review(
        self, session: AsyncSession, order: Order, reasons: list[str], paid: int
    ) -> None:
        """The UTRs and the evidence agree and only the paid amount differs from the order amount
        (owner D-078 item 3, refined by D-080 items 6 and 7). Nothing completes and nothing is
        added, deducted or transferred; the seller-side settlement (the full order amount) is
        frozen at once and a review case opens, recording the paid amount.

        * **Overpayment** (paid > price): SUPER_ADMIN decides the resolution.
        * **Underpayment** (paid < price): the payment fails; the buyer is asked to pay the
          remaining amount to the same frozen instruction and send its evidence through the
          review case. The order can complete only after the full amount is evidenced and
          verified; there is never a partial entitlement."""
        underpaid = paid < order.amount_paise
        reason = "UNDERPAYMENT" if underpaid else "OVERPAYMENT"
        case_public_id = await open_review_case(
            session, order, reasons=[*reasons, reason, AMOUNT_MISMATCH_REVIEW], priority=60
        )
        shortfall = order.amount_paise - paid if underpaid else None
        await session.execute(
            update(PaymentReviewCase)
            .where(PaymentReviewCase.public_id == case_public_id)
            .values(
                detected_paid_amount_paise=paid,
                payment_shortfall_paise=shortfall,
                **(
                    {
                        "status": "AWAITING_EVIDENCE",
                        "requested_party": "BUYER",
                        "request_note": (
                            "The amount paid is less than the order price. Pay the remaining "
                            "amount to the same payment details and add its evidence here."
                        ),
                    }
                    if underpaid
                    else {}
                ),
            )
        )
        await move_order(
            session,
            order,
            "UNDER_REVIEW",
            actor=ACTOR,
            reason=AMOUNT_MISMATCH_REVIEW,
            mirror_settlement=False,
        )
        await freeze_settlement(session, order.id, actor=ACTOR, reason=reason)
        await verification_event(
            session,
            order.id,
            AMOUNT_MISMATCH_REVIEW,
            actor=ACTOR.actor_id or "system",
            detail={"kind": reason, "paid_paise": paid, "shortfall_paise": shortfall},
        )
        await record_audit(
            session,
            actor=ACTOR,
            action="payment.review_opened_automatically",
            resource_type="order",
            resource_id=order.public_id,
            after={
                "case_id": case_public_id,
                "reasons": reasons,
                "kind": reason,
                "paid_paise": paid,
                "order_paise": order.amount_paise,
                "settlement": "FROZEN",
            },
        )
        await enqueue_event(
            session,
            aggregate_type="order",
            aggregate_id=order.public_id,
            event_type="payment.underpaid" if underpaid else "payment.review_opened",
            payload={"order_id": order.public_id, "case_id": case_public_id},
        )

    async def _late_review(self, session: AsyncSession, order: Order, reasons: list[str]) -> None:
        """The seller sent evidence after the deadline (owner, D-119). It never completes by
        itself, and nobody has to ask for help first: a review case opens at once with both
        parties' evidence. The settlement stays frozen from the 12-hour step."""
        case_public_id = await open_review_case(
            session, order, reasons=[*reasons, LATE_SELLER_EVIDENCE], priority=60
        )
        await move_order(session, order, "UNDER_REVIEW", actor=ACTOR, reason=LATE_SELLER_EVIDENCE)
        await verification_event(
            session, order.id, LATE_SELLER_EVIDENCE, actor=ACTOR.actor_id or "system"
        )
        await record_audit(
            session,
            actor=ACTOR,
            action="payment.review_opened_automatically",
            resource_type="order",
            resource_id=order.public_id,
            after={"case_id": case_public_id, "reasons": reasons, "kind": LATE_SELLER_EVIDENCE},
        )
        await enqueue_event(
            session,
            aggregate_type="order",
            aggregate_id=order.public_id,
            event_type="payment.review_opened",
            payload={"order_id": order.public_id, "case_id": case_public_id},
        )

    async def _hold(
        self, session: AsyncSession, order: Order, result: MatchResult, reasons: list[str]
    ) -> None:
        """Record why the order did not complete, and leave it ``VERIFYING`` (D-068)."""
        if result.result == "MATCHED":  # matched, but a finalization re-check blocked it
            await session.execute(
                pg_insert(TransactionVerificationRecord).values(
                    id=uuid7(),
                    order_id=order.id,
                    adapter="EVIDENCE_MATCH",
                    result="INCONCLUSIVE",
                    review_reasons=reasons,
                )
            )
        await record_audit(
            session,
            actor=ACTOR,
            action="payment.verification_held",
            resource_type="order",
            resource_id=order.public_id,
            after={"result": result.result, "reasons": reasons},
        )
        # The parties are told only that the details did not match and that they can ask for
        # help; no check, score or signal leaves the backend (§16).
        await enqueue_event(
            session,
            aggregate_type="order",
            aggregate_id=order.public_id,
            event_type="payment.verification_held",
            payload={"order_id": order.public_id},
        )


HELD_RESULTS: Final = frozenset({"MISMATCHED", "INCONCLUSIVE"})
AMOUNT_MISMATCH_REVIEW: Final = "AMOUNT_MISMATCH_AUTO_REVIEW"
LATE_SELLER_EVIDENCE: Final = "LATE_SELLER_EVIDENCE"
SELLER_WINDOW_CLOSED: Final = "SELLER_EVIDENCE_WINDOW_CLOSED"


async def latest_verification(
    session: AsyncSession, order_id: uuid.UUID
) -> TransactionVerificationRecord | None:
    return (
        await session.execute(
            select(TransactionVerificationRecord)
            .where(TransactionVerificationRecord.order_id == order_id)
            .order_by(
                TransactionVerificationRecord.created_at.desc(),
                TransactionVerificationRecord.id.desc(),
            )
            .limit(1)
        )
    ).scalar_one_or_none()


async def latest_result(session: AsyncSession, order_id: uuid.UUID) -> str | None:
    """The latest verification result only: the one column the consumer API may read, never
    the checks or the reasons (§16)."""
    result: str | None = (
        await session.execute(
            select(TransactionVerificationRecord.result)
            .where(TransactionVerificationRecord.order_id == order_id)
            .order_by(
                TransactionVerificationRecord.created_at.desc(),
                TransactionVerificationRecord.id.desc(),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return result


async def verification_held(session: AsyncSession, order: Order) -> bool:
    """A ``VERIFYING`` order whose evidence did not match and that waits for a help request."""
    if order.status != "VERIFYING":
        return False
    return await latest_result(session, order.id) in HELD_RESULTS


async def record_help_request(
    session: AsyncSession, order: Order, *, requested_by: str, actor: Actor
) -> bool:
    """A party explicitly asks for help (owner, D-068), from the consumer API: recorded as a
    ``REVIEW_REQUESTED`` event, audited and announced. The order-jobs worker (admin role) then
    opens the review case and moves the order to ``UNDER_REVIEW`` (``open_requested_reviews``),
    so the consumer API role never moves an order forward. Returns False when review is
    already open (nothing to record); refuses when the order is not held."""
    if order.status == "UNDER_REVIEW":
        return False
    if not await verification_held(session, order):
        raise AppError(
            ErrorCode.CONFLICT_STATE,
            "Help can be requested when the payment details did not match automatically.",
        )
    await verification_event(
        session,
        order.id,
        REVIEW_REQUESTED,
        actor=actor.actor_id or "system",
        detail={"requested_by": requested_by},
    )
    await record_audit(
        session,
        actor=actor,
        action="payment.review_requested",
        resource_type="order",
        resource_id=order.public_id,
        after={"requested_by": requested_by},
    )
    await enqueue_event(
        session,
        aggregate_type="order",
        aggregate_id=order.public_id,
        event_type="payment.review_requested",
        payload={"order_id": order.public_id},
    )
    return True


REVIEW_REQUESTED: Final = "REVIEW_REQUESTED"


async def request_review(
    session: AsyncSession, order: Order, *, requested_by: str, actor: Actor, note: str | None
) -> str:
    """Open staff review of a held order because someone explicitly asked (owner, D-068): a
    recorded party request (the order-jobs worker) or staff acting on a customer's request.
    Admin role only (it reads the recorded reasons and moves the order); the caller holds the
    order row lock. Returns the case's public ID."""
    if order.status == "UNDER_REVIEW":
        return await open_review_case(
            session, order, reasons=[f"HELP_REQUESTED_BY_{requested_by}"], priority=50
        )
    latest = await latest_verification(session, order.id)
    if order.status != "VERIFYING" or latest is None or latest.result not in HELD_RESULTS:
        raise AppError(
            ErrorCode.CONFLICT_STATE,
            "Help can be requested when the payment details did not match automatically.",
        )
    reasons = [*(latest.review_reasons or []), f"HELP_REQUESTED_BY_{requested_by}"]
    held = MatchResult(latest.result, ())  # type: ignore[arg-type]
    case_public_id = await open_review_case(
        session, order, reasons=reasons, priority=_priority(held, reasons)
    )
    await move_order(session, order, "UNDER_REVIEW", actor=actor, reason="HELP_REQUESTED")
    await record_audit(
        session,
        actor=actor,
        action="payment.review_opened_on_request",
        resource_type="order",
        resource_id=order.public_id,
        after={"case_id": case_public_id, "requested_by": requested_by},
        reason=note,
    )
    await enqueue_event(
        session,
        aggregate_type="order",
        aggregate_id=order.public_id,
        event_type="payment.review_opened",
        payload={"order_id": order.public_id, "case_id": case_public_id},
    )
    return case_public_id
