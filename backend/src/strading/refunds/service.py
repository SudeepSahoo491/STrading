"""Refund cases as the buyer and the seller see them (PDF §64; owner decisions D-078; D-079).

* ``GET /v1/refunds`` and ``GET /v1/refunds/{id}``: the caller's cases as buyer or seller
  (others get ``404``). Status and amounts are server values. No staff identity, reason or
  internal detail is shown.
* ``POST /v1/refunds/{id}/evidence-uploads`` and ``POST /v1/refunds/{id}/evidence``: the
  instructed seller uploads proof of the refund (up to five files, the approved evidence
  formats), with an optional reference and note. Only while the case awaits the seller's
  refund. Evidence never completes anything: staff verify it.

A buyer never requests a refund here: they contact Customer Care with proof (a support
ticket), and staff open the case (owner, D-078). Restricted accounts keep read access.
"""

from __future__ import annotations

from typing import Final

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.auth.context import AuthContext
from strading.core.envelope import money_out
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.db.engine import Database
from strading.db.models.orders import Order
from strading.db.models.products import Upload
from strading.db.models.refunds import RefundCase, RefundCaseEvent, RefundEvidence, SellerHold
from strading.db.public_ids import insert_with_public_id
from strading.products.views import UploadOut
from strading.refunds.views import (
    RefundCaseOut,
    RefundEvidenceOut,
    RefundEvidenceSubmittedOut,
    RefundListOut,
)
from strading.support.uploads import (
    UploadGrants,
    announce_upload,
    check_file_count,
    insert_with,
    public_id,
)

PURPOSE: Final = "REFUND_EVIDENCE"
EVIDENCE_PER_HOUR: Final = 20
_MESSAGES: Final = {
    ("BUYER", "INVESTIGATING"): "Our team is investigating your refund request.",
    ("BUYER", "AWAITING_SELLER_REFUND"): "The seller was asked to refund you through the "
    "original payment route. Our team will verify the refund.",
    ("BUYER", "REFUND_VERIFIED"): "The refund was verified. Our team is closing the case.",
    ("BUYER", "SELLER_DEFAULTED"): "Our team is resolving the refund with the seller.",
    ("BUYER", "RESOLVED"): "The refund case is resolved.",
    ("BUYER", "REJECTED"): "The refund case was closed without a refund.",
    ("SELLER", "INVESTIGATING"): "Our team is reviewing a refund request for your sale.",
    ("SELLER", "AWAITING_SELLER_REFUND"): "Please refund the buyer through the original bank or "
    "UPI route, then upload the refund evidence.",
    ("SELLER", "REFUND_VERIFIED"): "Your refund evidence was verified.",
    ("SELLER", "SELLER_DEFAULTED"): "The refund amount was recorded as an obligation on your "
    "account. Contact Customer Care.",
    ("SELLER", "RESOLVED"): "The refund case is resolved.",
    ("SELLER", "REJECTED"): "The refund case was closed without a refund.",
}
_EVIDENCE_STATUS: Final = {
    "ISSUED": "PROCESSING",
    "CLEAN": "ACCEPTED",
    "REJECTED": "REJECTED",
    "FAILED": "REJECTED",
}


class RefundService:
    def __init__(self, db: Database, grants: UploadGrants) -> None:
        self._db = db
        self._grants = grants

    async def list_cases(self, auth: AuthContext, *, limit: int) -> RefundListOut:
        async with self._db.transaction() as session:
            cases = (
                (
                    await session.execute(
                        select(RefundCase)
                        .where(
                            or_(
                                RefundCase.buyer_user_id == auth.user_id,
                                RefundCase.seller_user_id == auth.user_id,
                            )
                        )
                        .order_by(RefundCase.created_at.desc(), RefundCase.id.desc())
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
            return RefundListOut(items=[await self._view(session, auth, case) for case in cases])

    async def get(self, auth: AuthContext, refund_public_id: str) -> RefundCaseOut:
        async with self._db.transaction() as session:
            case = await self._case_for_party(session, auth, refund_public_id)
            return await self._view(session, auth, case)

    async def issue_evidence_upload(
        self,
        session: AsyncSession,
        auth: AuthContext,
        refund_public_id: str,
        *,
        content_type: str,
        file_name: str,
        size_bytes: int,
    ) -> UploadOut:
        case = await self._instructed_case(session, auth, refund_public_id)
        return await self._grants.issue(
            session,
            auth,
            purpose=PURPOSE,
            order_id=case.order_id,
            content_type=content_type,
            file_name=file_name,
            size_bytes=size_bytes,
        )

    async def submit_evidence(
        self,
        session: AsyncSession,
        auth: AuthContext,
        refund_public_id: str,
        *,
        upload_public_ids: list[str],
        utr: str | None,
        note: str | None,
    ) -> RefundEvidenceSubmittedOut:
        # No row lock: the consumer role may not lock refund cases; the database guard checks,
        # at each insert, that the case still awaits this seller's refund.
        case = await self._instructed_case(session, auth, refund_public_id)
        check_file_count(upload_public_ids, minimum=1)
        await self._grants.limit(auth, "refunds.evidence", EVIDENCE_PER_HOUR)
        submitted: list[str] = []
        for upload_public_id in upload_public_ids:
            upload_id = await self._grants.claim(
                session,
                auth,
                upload_public_id=upload_public_id,
                purpose=PURPOSE,
                order_id=case.order_id,
            )
            evidence_id = uuid7()
            evidence_public = await insert_with_public_id(
                session,
                "RFE",
                insert_with(
                    RefundEvidence,
                    {
                        "id": evidence_id,
                        "refund_case_id": case.id,
                        "order_id": case.order_id,
                        "submitted_by_user_id": auth.user_id,
                        "upload_id": upload_id,
                        "utr_reference": None if utr is None else utr.strip()[:40],
                        "note": note,
                    },
                ),
                constraint="uq_refund_evidence_public_id",
            )
            await announce_upload(
                session, upload_id=upload_id, target=PURPOSE, target_id=evidence_id
            )
            submitted.append(evidence_public)
        await session.execute(
            pg_insert(RefundCaseEvent).values(
                id=uuid7(),
                refund_case_id=case.id,
                event_code="EVIDENCE_SUBMITTED",
                from_status=case.status,
                to_status=case.status,
                actor_type="USER",
                actor_id=auth.user_public_id,
                detail={"evidence": submitted},
            )
        )
        await record_audit(
            session,
            actor=Actor("USER", auth.user_public_id),
            action="refund.evidence_submitted",
            resource_type="refund_case",
            resource_id=case.public_id,
            after={"evidence": submitted},
        )
        return RefundEvidenceSubmittedOut(refund_id=case.public_id, received=len(submitted))

    # ---- helpers ----------------------------------------------------------------------------
    async def _case_for_party(
        self, session: AsyncSession, auth: AuthContext, refund_public_id: str
    ) -> RefundCase:
        statement = select(RefundCase).where(
            RefundCase.public_id == public_id(refund_public_id, "RFD"),
            or_(
                RefundCase.buyer_user_id == auth.user_id,
                RefundCase.seller_user_id == auth.user_id,
            ),
        )
        case = (await session.execute(statement)).scalar_one_or_none()
        if case is None:
            raise AppError(ErrorCode.NOT_FOUND)
        return case

    async def _instructed_case(
        self, session: AsyncSession, auth: AuthContext, refund_public_id: str
    ) -> RefundCase:
        case = await self._case_for_party(session, auth, refund_public_id)
        if case.seller_user_id != auth.user_id or case.status != "AWAITING_SELLER_REFUND":
            raise AppError(ErrorCode.CONFLICT_STATE, "No refund evidence is expected from you.")
        return case

    async def _view(
        self, session: AsyncSession, auth: AuthContext, case: RefundCase
    ) -> RefundCaseOut:
        role = "BUYER" if case.buyer_user_id == auth.user_id else "SELLER"
        order_public = (
            await session.execute(select(Order.public_id).where(Order.id == case.order_id))
        ).scalar_one()
        held: int | None = None
        evidence: list[RefundEvidenceOut] = []
        if role == "SELLER":
            held = (
                await session.execute(
                    select(SellerHold.amount_paise).where(
                        SellerHold.refund_case_id == case.id, SellerHold.status == "ACTIVE"
                    )
                )
            ).scalar_one_or_none()
            rows = (
                await session.execute(
                    select(RefundEvidence.public_id, RefundEvidence.created_at, Upload.status)
                    .join(Upload, Upload.id == RefundEvidence.upload_id)
                    .where(RefundEvidence.refund_case_id == case.id)
                    .order_by(RefundEvidence.created_at)
                )
            ).all()
            evidence = [
                RefundEvidenceOut(
                    evidence_id=row.public_id,
                    status=_EVIDENCE_STATUS.get(row.status, "PROCESSING"),  # type: ignore[arg-type]
                    created_at=row.created_at,
                )
                for row in rows
            ]
        return RefundCaseOut(
            refund_id=case.public_id,
            role=role,  # type: ignore[arg-type]
            kind=case.kind,  # type: ignore[arg-type]
            status=case.status,  # type: ignore[arg-type]
            order_id=order_public,
            refund_amount=None
            if case.refund_amount_paise is None
            else money_out(case.refund_amount_paise),
            amount_on_hold=None if held is None else money_out(held),
            message=_MESSAGES[(role, case.status)],
            evidence=evidence,
            created_at=case.created_at,
            updated_at=case.updated_at,
        )
