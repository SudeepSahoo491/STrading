"""Refunds, pricing disputes and seller refund obligations (PDF §38, §64; owner D-078, D-080
items 1 and 2; engineering D-079, D-081). The P9 service layer, unchanged:

refunds are investigated manually from the buyer's support ticket; the seller refunds outside
STrading after being instructed; SUPER_ADMIN verifies the seller's refund evidence; completing a
case writes the reversals the admin chooses, each an audited adjustment (nothing historical is
rewritten); a seller who does not refund gets a separate account obligation. A pricing dispute
(§38) is a case of kind ``PRICING_DISPUTE`` with the same actions. Every action is SUPER_ADMIN
with step-up; money actions also need an ``Idempotency-Key``. No second approval (D-080 item 2).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from strading.admin_api.common import (
    ERRORS,
    Cursor,
    Limit,
    PublicId,
    Reason,
    ReasonIn,
    UserFilter,
    guard,
    money,
    optional_user_id,
    page,
    public_id,
    user_ref,
)
from strading.admin_api.deps import Db, require
from strading.auth.staff import StaffPrincipal
from strading.core.envelope import MoneyOut, StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.db.models.orders import Order
from strading.db.models.refunds import (
    RefundCase,
    RefundCaseEvent,
    RefundEvidence,
    RefundObligationEntry,
    SellerHold,
)
from strading.db.models.support import SupportTicket
from strading.ops.idempotency import IdempotencyGuard, IdempotentOutcome
from strading.refunds import staff as refunds
from strading.refunds.reversals import Reversal, ReversalKind

router = APIRouter(prefix="/v1/admin", tags=["admin-refunds"])

Read = Annotated[StaffPrincipal, Depends(require("refunds.read"))]
Manage = Annotated[StaffPrincipal, Depends(require("refunds.manage", step_up=True))]
OpenGuard = Annotated[IdempotencyGuard, Depends(guard("refunds.open"))]
HoldGuard = Annotated[IdempotencyGuard, Depends(guard("refunds.hold"))]
InstructGuard = Annotated[IdempotencyGuard, Depends(guard("refunds.instruct"))]
DefaultGuard = Annotated[IdempotencyGuard, Depends(guard("refunds.seller_default"))]
CompleteGuard = Annotated[IdempotencyGuard, Depends(guard("refunds.complete"))]
SettleGuard = Annotated[IdempotencyGuard, Depends(guard("refund_obligations.settle"))]
ReverseGuard = Annotated[IdempotencyGuard, Depends(guard("refund_obligations.reverse"))]
Amount = Annotated[int, Field(ge=1, le=10**12)]


class RefundItem(StrictModel):
    refund_id: str
    kind: str
    status: str
    order_id: str
    ticket_id: str | None
    cap: MoneyOut | None
    refund_amount: MoneyOut | None
    opened_by: str
    created_at: datetime
    decided_at: datetime | None


class RefundList(StrictModel):
    items: list[RefundItem]
    next_cursor: str | None


class RefundEventOut(StrictModel):
    event_code: str
    from_status: str | None
    to_status: str | None
    actor_id: str | None
    created_at: datetime


class HoldOut(StrictModel):
    hold_id: str
    amount: MoneyOut
    status: str
    created_at: datetime


class RefundEvidenceOut(StrictModel):
    evidence_id: str
    utr_reference: str | None
    note: str | None
    created_at: datetime


class RefundDetail(RefundItem):
    opened_reason: str
    decision_reason: str | None
    events: list[RefundEventOut]
    holds: list[HoldOut]
    evidence: list[RefundEvidenceOut]


class OpenIn(StrictModel):
    ticket_id: Annotated[str, Field(min_length=8, max_length=20)]
    order_id: Annotated[str, Field(min_length=8, max_length=20)]
    kind: Literal["REFUND", "PRICING_DISPUTE"] = "REFUND"
    reason: Reason


class AmountIn(StrictModel):
    amount_paise: Amount
    reason: Reason


class InstructIn(AmountIn):
    note: Annotated[str | None, Field(max_length=2000)] = None


class VerifyIn(StrictModel):
    accept: bool
    reason: Reason


class ReversalIn(StrictModel):
    kind: ReversalKind
    amount_paise: Annotated[int | None, Field(ge=-(10**12), le=10**12)] = None


class CompleteIn(StrictModel):
    reversals: Annotated[list[ReversalIn], Field(max_length=7)]
    reason: Reason


class OutcomeOut(StrictModel):
    refund_id: str
    status: str
    adjustments: list[str]


class SettleIn(StrictModel):
    user_id: Annotated[str, Field(min_length=8, max_length=20)]
    amount_paise: Amount
    reason: Reason


class EntryOut(StrictModel):
    entry_id: str


class ObligationItem(StrictModel):
    entry_id: str
    user_id: str
    entry_type: str
    amount: MoneyOut
    refund_id: str | None
    reason: str
    created_at: datetime


class ObligationList(StrictModel):
    items: list[ObligationItem]
    balance: MoneyOut | None
    next_cursor: str | None


async def _item(session: AsyncSession, case: RefundCase) -> RefundItem:
    order_public = (
        await session.execute(select(Order.public_id).where(Order.id == case.order_id))
    ).scalar_one()
    ticket_public = None
    if case.ticket_id is not None:
        ticket_public = (
            await session.execute(
                select(SupportTicket.public_id).where(SupportTicket.id == case.ticket_id)
            )
        ).scalar_one()
    return RefundItem(
        refund_id=case.public_id,
        kind=case.kind,
        status=case.status,
        order_id=order_public,
        ticket_id=ticket_public,
        cap=money(case.cap_paise),
        refund_amount=money(case.refund_amount_paise),
        opened_by=case.opened_by,
        created_at=case.created_at,
        decided_at=case.decided_at,
    )


async def _detail(session: AsyncSession, refund_public_id: str) -> RefundDetail:
    case = (
        await session.execute(
            select(RefundCase).where(RefundCase.public_id == public_id(refund_public_id, "RFD"))
        )
    ).scalar_one_or_none()
    if case is None:
        raise AppError(ErrorCode.NOT_FOUND)
    events = (
        await session.execute(
            select(RefundCaseEvent)
            .where(RefundCaseEvent.refund_case_id == case.id)
            .order_by(RefundCaseEvent.created_at)
        )
    ).scalars()
    holds = (
        await session.execute(select(SellerHold).where(SellerHold.refund_case_id == case.id))
    ).scalars()
    evidence = (
        await session.execute(
            select(RefundEvidence).where(RefundEvidence.refund_case_id == case.id)
        )
    ).scalars()
    return RefundDetail(
        **(await _item(session, case)).model_dump(),
        opened_reason=case.opened_reason,
        decision_reason=case.decision_reason,
        events=[
            RefundEventOut(
                event_code=e.event_code,
                from_status=e.from_status,
                to_status=e.to_status,
                actor_id=e.actor_id,
                created_at=e.created_at,
            )
            for e in events
        ],
        holds=[
            HoldOut(
                hold_id=h.public_id,
                amount=money(h.amount_paise),
                status=h.status,
                created_at=h.created_at,
            )
            for h in holds
        ],
        evidence=[
            RefundEvidenceOut(
                evidence_id=e.public_id,
                utr_reference=e.utr_reference,
                note=e.note,
                created_at=e.created_at,
            )
            for e in evidence
        ],
    )


@router.get("/refunds", response_model=SuccessEnvelope[RefundList], responses=ERRORS)
async def list_refunds(
    principal: Read,
    db: Db,
    status: Annotated[str | None, Query(pattern=r"^[A-Z_]{3,32}$")] = None,
    user_id: UserFilter = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[RefundList]:
    statement = select(RefundCase)
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        if uid is not None:
            statement = statement.where(
                or_(RefundCase.buyer_user_id == uid, RefundCase.seller_user_id == uid)
            )
        if status is not None:
            statement = statement.where(RefundCase.status == status)
        rows, next_cursor = await page(
            session,
            statement,
            created=RefundCase.created_at,
            key=RefundCase.public_id,
            sort="admin_refunds",
            cursor=cursor,
            limit=limit,
        )
        items = [await _item(session, row.RefundCase) for row in rows]
    return success(RefundList(items=items, next_cursor=next_cursor))


@router.get("/refunds/{refund_id}", response_model=SuccessEnvelope[RefundDetail], responses=ERRORS)
async def get_refund(refund_id: PublicId, principal: Read, db: Db) -> SuccessEnvelope[RefundDetail]:
    async with db.transaction() as session:
        return success(await _detail(session, refund_id))


@router.post(
    "/refunds", status_code=201, response_model=SuccessEnvelope[RefundDetail], responses=ERRORS
)
async def open_refund(body: OpenIn, principal: Manage, idem: OpenGuard) -> JSONResponse:
    """Open a refund or pricing-dispute case from the buyer's support ticket (§64, §38)."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        refund_id = await refunds.open_case(
            session,
            principal,
            ticket_public_id=body.ticket_id,
            order_public_id=body.order_id,
            reason=body.reason,
            kind=body.kind,
        )
        return IdempotentOutcome(201, await _detail(session, refund_id))

    return await idem.run(operation)


@router.post(
    "/refunds/{refund_id}/hold", response_model=SuccessEnvelope[RefundDetail], responses=ERRORS
)
async def place_hold(
    refund_id: PublicId, body: AmountIn, principal: Manage, idem: HoldGuard
) -> JSONResponse:
    async def operation(session: AsyncSession) -> IdempotentOutcome:
        await refunds.place_hold(
            session,
            principal,
            refund_public_id=refund_id,
            amount_paise=body.amount_paise,
            reason=body.reason,
        )
        return IdempotentOutcome(200, await _detail(session, refund_id))

    return await idem.run(operation)


@router.post(
    "/refunds/{refund_id}/release-hold",
    response_model=SuccessEnvelope[RefundDetail],
    responses=ERRORS,
)
async def release_hold(
    refund_id: PublicId, body: ReasonIn, principal: Manage, db: Db
) -> SuccessEnvelope[RefundDetail]:
    async with db.transaction() as session:
        await refunds.release_hold(
            session, principal, refund_public_id=refund_id, reason=body.reason
        )
        return success(await _detail(session, refund_id))


@router.post(
    "/refunds/{refund_id}/instruct", response_model=SuccessEnvelope[RefundDetail], responses=ERRORS
)
async def instruct_seller(
    refund_id: PublicId, body: InstructIn, principal: Manage, idem: InstructGuard
) -> JSONResponse:
    """Tell the seller to refund the buyer outside STrading (§64)."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        await refunds.instruct_seller(
            session,
            principal,
            refund_public_id=refund_id,
            amount_paise=body.amount_paise,
            reason=body.reason,
            note=body.note,
        )
        return IdempotentOutcome(200, await _detail(session, refund_id))

    return await idem.run(operation)


@router.post(
    "/refunds/{refund_id}/verify-evidence",
    response_model=SuccessEnvelope[RefundDetail],
    responses=ERRORS,
)
async def verify_evidence(
    refund_id: PublicId, body: VerifyIn, principal: Manage, db: Db
) -> SuccessEnvelope[RefundDetail]:
    """SUPER_ADMIN verifies the seller's refund evidence (evidence is not proof by itself)."""
    async with db.transaction() as session:
        await refunds.verify_evidence(
            session, principal, refund_public_id=refund_id, accept=body.accept, reason=body.reason
        )
        return success(await _detail(session, refund_id))


@router.post(
    "/refunds/{refund_id}/seller-default",
    response_model=SuccessEnvelope[OutcomeOut],
    responses=ERRORS,
)
async def seller_default(
    refund_id: PublicId, body: ReasonIn, principal: Manage, idem: DefaultGuard
) -> JSONResponse:
    """The seller did not refund: a separate account obligation (D-078)."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        outcome = await refunds.record_seller_default(
            session, principal, refund_public_id=refund_id, reason=body.reason
        )
        return IdempotentOutcome(
            200,
            OutcomeOut(
                refund_id=refund_id.upper(),
                status=outcome.refund_status,
                adjustments=list(outcome.adjustments),
            ),
        )

    return await idem.run(operation)


@router.post(
    "/refunds/{refund_id}/complete", response_model=SuccessEnvelope[OutcomeOut], responses=ERRORS
)
async def complete_refund(
    refund_id: PublicId, body: CompleteIn, principal: Manage, idem: CompleteGuard
) -> JSONResponse:
    """Close the case with the reversals the admin chooses; each is a new audited adjustment."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        outcome = await refunds.complete(
            session,
            principal,
            refund_public_id=refund_id,
            reversals_chosen=[Reversal(item.kind, item.amount_paise) for item in body.reversals],
            reason=body.reason,
        )
        return IdempotentOutcome(
            200,
            OutcomeOut(
                refund_id=refund_id.upper(),
                status=outcome.refund_status,
                adjustments=list(outcome.adjustments),
            ),
        )

    return await idem.run(operation)


@router.post(
    "/refunds/{refund_id}/reject", response_model=SuccessEnvelope[RefundDetail], responses=ERRORS
)
async def reject_refund(
    refund_id: PublicId, body: ReasonIn, principal: Manage, db: Db
) -> SuccessEnvelope[RefundDetail]:
    async with db.transaction() as session:
        await refunds.reject(session, principal, refund_public_id=refund_id, reason=body.reason)
        return success(await _detail(session, refund_id))


@router.get("/refund-obligations", response_model=SuccessEnvelope[ObligationList], responses=ERRORS)
async def list_obligations(
    principal: Read,
    db: Db,
    user_id: UserFilter = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[ObligationList]:
    statement = select(RefundObligationEntry)
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        balance = None
        if uid is not None:
            statement = statement.where(RefundObligationEntry.user_id == uid)
            balance = money(await refunds.obligation_balance(session, uid))
        rows, next_cursor = await page(
            session,
            statement,
            created=RefundObligationEntry.created_at,
            key=RefundObligationEntry.public_id,
            sort="admin_obligations",
            cursor=cursor,
            limit=limit,
        )
        items = []
        for row in rows:
            entry: RefundObligationEntry = row.RefundObligationEntry
            user_public = await user_ref_by_id(session, entry.user_id)
            refund_public = None
            if entry.refund_case_id is not None:
                refund_public = (
                    await session.execute(
                        select(RefundCase.public_id).where(RefundCase.id == entry.refund_case_id)
                    )
                ).scalar_one()
            items.append(
                ObligationItem(
                    entry_id=entry.public_id,
                    user_id=user_public,
                    entry_type=entry.entry_type,
                    amount=money(entry.amount_paise),
                    refund_id=refund_public,
                    reason=entry.reason,
                    created_at=entry.created_at,
                )
            )
    return success(ObligationList(items=items, balance=balance, next_cursor=next_cursor))


async def user_ref_by_id(session: AsyncSession, user_id: object) -> str:
    from strading.db.models.identity import User  # noqa: PLC0415 - local, tiny

    return str(
        (await session.execute(select(User.public_id).where(User.id == user_id))).scalar_one()
    )


@router.post(
    "/refund-obligations/settle", response_model=SuccessEnvelope[EntryOut], responses=ERRORS
)
async def settle_obligation(body: SettleIn, principal: Manage, idem: SettleGuard) -> JSONResponse:
    """Record a settlement of a seller's refund obligation (paid outside STrading)."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        await user_ref(session, body.user_id)
        entry = await refunds.settle_obligation(
            session,
            principal,
            user_public_id=body.user_id,
            amount_paise=body.amount_paise,
            reason=body.reason,
        )
        return IdempotentOutcome(200, EntryOut(entry_id=entry))

    return await idem.run(operation)


@router.post(
    "/refund-obligations/{entry_id}/reverse",
    response_model=SuccessEnvelope[EntryOut],
    responses=ERRORS,
)
async def reverse_obligation(
    entry_id: PublicId, body: ReasonIn, principal: Manage, idem: ReverseGuard
) -> JSONResponse:
    """Reverse one obligation entry with a new entry (never an edit)."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        entry = await refunds.reverse_obligation(
            session, principal, entry_public_id=entry_id, reason=body.reason
        )
        return IdempotentOutcome(200, EntryOut(entry_id=entry))

    return await idem.run(operation)
