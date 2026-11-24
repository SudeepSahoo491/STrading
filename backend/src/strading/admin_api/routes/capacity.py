"""The two SUPER_ADMIN resale-capacity mechanisms (owner D-084; D-039, D-080 item 3, D-083
items 2 and 5). They stay separate, with different provenance and visibility:

* **Normal Balance/Capacity Adjustments (Method 1)**: a recorded ``DELTA`` or ``SET_TO_TARGET``
  correction with its case, reason and before and after values; listed one by one here and in
  the user's Balance Record (Income or Expense → System). Hide/unhide only changes the normal
  admin views (D-039); hidden entries are visible to SUPER_ADMIN alone.
* **Private Balance Overrides (Method 2)**: a signed delta for any selected user (never
  ``SET_TO_TARGET``), effective immediately on the user's real selling capacity, never in any
  user or ordinary admin history. Each one has its tamper-evident security record; hide/unhide
  (visibility) and revoke/reinstate (effect) are recorded in their own append-only hash chain.
  Nothing is ever deleted. Every endpoint of this section needs step-up, reads included
  (SECURITY_MODEL §4); the ``Idempotency-Key`` is the override's request key.

Capacity counts toward listings only under the legally enabled pooled model (§12); these
mechanisms never change that gate.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from strading.adjustments import override, visibility
from strading.adjustments.capacity import adjust_capacity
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
    user_ref,
)
from strading.admin_api.deps import Db, require
from strading.auth.staff import StaffPrincipal
from strading.core.envelope import ErrorDetail, MoneyOut, StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.db.models.refunds import Adjustment
from strading.listings import capacity
from strading.ops.idempotency import IDEMPOTENCY_HEADER, IdempotencyGuard, IdempotentOutcome

router = APIRouter(prefix="/v1/admin", tags=["admin-capacity"])

ReadAdjustments = Annotated[StaffPrincipal, Depends(require("adjustments.read"))]
ManageAdjustments = Annotated[StaffPrincipal, Depends(require("adjustments.manage", step_up=True))]
Private = Annotated[StaffPrincipal, Depends(require("private_overrides.manage", step_up=True))]
AdjustmentGuard = Annotated[IdempotencyGuard, Depends(guard("adjustments.create"))]
RequestKey = Annotated[str | None, Header(alias=IDEMPOTENCY_HEADER)]
Amount = Annotated[int, Field(ge=-(10**12), le=10**12)]


class AdjustmentOut(StrictModel):
    adjustment_id: str
    user_id: str
    adjustment_type: str
    kind: str
    amount: MoneyOut | None
    case_ref: str | None
    reason: str
    staff_id: str
    old_derived: dict[str, Any]
    new_derived: dict[str, Any]
    created_at: datetime
    hidden: bool


class AdjustmentList(StrictModel):
    items: list[AdjustmentOut]
    next_cursor: str | None


class AdjustmentIn(StrictModel):
    user_id: Annotated[str, Field(min_length=8, max_length=20)]
    kind: Literal["DELTA", "SET_TO_TARGET"]
    amount_paise: Amount
    # D-153 (owner): both optional. ``reason`` is the message shown to the user.
    case_id: Annotated[str, Field(max_length=20)] | None = None
    reason: Annotated[str, Field(max_length=500)] | None = None


class AdjustmentCreated(StrictModel):
    adjustment_id: str
    user_id: str
    recorded_total: MoneyOut


class VisibilityOut(StrictModel):
    adjustment_id: str
    hidden: bool


class OverrideIn(StrictModel):
    user_id: Annotated[str, Field(min_length=8, max_length=20)]
    amount_paise: Amount
    reason: Reason


class OverrideOut(StrictModel):
    override_id: str
    previous_total: MoneyOut
    new_total: MoneyOut
    replayed: bool


class OverrideRecordOut(StrictModel):
    chain_position: int
    override_id: str
    actor_staff_id: str
    user_id: str
    amount: MoneyOut
    previous_total: MoneyOut
    new_total: MoneyOut
    reason: str
    created_at: datetime
    row_hash: str
    hidden: bool
    active: bool


class OverrideRecordList(StrictModel):
    items: list[OverrideRecordOut]


class OverrideActionOut(StrictModel):
    override_id: str
    action: str
    hidden: bool
    active: bool
    replayed: bool


class ActionRecordOut(StrictModel):
    chain_position: int
    override_id: str
    action: str
    actor_staff_id: str
    reason: str
    created_at: datetime
    row_hash: str


class ActionRecordList(StrictModel):
    items: list[ActionRecordOut]


class ChainOut(StrictModel):
    ok: bool
    rows_checked: int
    first_bad_position: int | None
    problem: str | None


class EffectiveCapacityOut(StrictModel):
    user_id: str
    model: str | None
    recorded_total: MoneyOut
    private_overrides_total: MoneyOut
    effective_total: MoneyOut


def _request_key(raw: str | None) -> uuid.UUID:
    location = f"header.{IDEMPOTENCY_HEADER}"
    if raw is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, details=[ErrorDetail(loc=location, type="missing")]
        )
    try:
        return uuid.UUID(raw.strip())
    except ValueError:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, details=[ErrorDetail(loc=location, type="uuid_parsing")]
        ) from None


def _adjustment(record: visibility.AdjustmentRecord) -> AdjustmentOut:
    return AdjustmentOut(
        adjustment_id=record.adjustment_id,
        user_id=record.user_id,
        adjustment_type=record.adjustment_type,
        kind=record.kind,
        amount=money(record.amount_paise),
        case_ref=record.case_ref,
        reason=record.reason,
        staff_id=record.staff_id,
        old_derived=record.old_derived,
        new_derived=record.new_derived,
        created_at=record.created_at,
        hidden=record.hidden,
    )


# ---- Method 1: Normal Balance/Capacity Adjustments --------------------------------------------
@router.get("/adjustments", response_model=SuccessEnvelope[AdjustmentList], responses=ERRORS)
async def list_adjustments(
    principal: ReadAdjustments,
    db: Db,
    user_id: UserFilter = None,
    include_hidden: bool = False,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[AdjustmentList]:
    """Every recorded adjustment (§37 records), newest first. Hidden ones only with
    ``include_hidden=true``, for SUPER_ADMIN (D-039). Private overrides are never here."""
    visibility.check_include_hidden(principal, include_hidden)
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        rows, next_cursor = await page(
            session,
            visibility.adjustments_query(user_id=uid, include_hidden=include_hidden),
            created=Adjustment.created_at,
            key=Adjustment.public_id,
            sort="admin_adjustments",
            cursor=cursor,
            limit=limit,
        )
    return success(
        AdjustmentList(
            items=[_adjustment(visibility.to_record(row)) for row in rows],
            next_cursor=next_cursor,
        )
    )


@router.post(
    "/adjustments",
    status_code=201,
    response_model=SuccessEnvelope[AdjustmentCreated],
    responses=ERRORS,
)
async def create_adjustment(
    body: AdjustmentIn, principal: ManageAdjustments, idem: AdjustmentGuard
) -> JSONResponse:
    """A recorded correction (D-039, D-084 Method 1): ``DELTA`` (signed) or ``SET_TO_TARGET``
    (the recorded total the user should have). Shown in this history and the user's Balance
    Record. No approval threshold (D-080 item 2)."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        uid, pid, _ = await user_ref(session, body.user_id)
        adjustment_id = await adjust_capacity(
            session,
            principal,
            user_public_id=pid,
            kind=body.kind,
            amount_paise=body.amount_paise,
            case_ref=body.case_id,
            reason=body.reason,
        )
        return IdempotentOutcome(
            201,
            AdjustmentCreated(
                adjustment_id=adjustment_id,
                user_id=pid,
                recorded_total=money(await capacity.recorded_total(session, uid)),
            ),
        )

    return await idem.run(operation)


@router.post(
    "/adjustments/{adjustment_id}/hide",
    response_model=SuccessEnvelope[VisibilityOut],
    responses=ERRORS,
)
async def hide_adjustment(
    adjustment_id: PublicId, body: ReasonIn, principal: ManageAdjustments, db: Db
) -> SuccessEnvelope[VisibilityOut]:
    """Hide from the normal admin views only; the adjustment stays effective and stays in the
    user's Balance Record (D-039)."""
    async with db.transaction() as session:
        hidden = await visibility.change_visibility(
            session,
            principal,
            adjustment_public_id=adjustment_id,
            action="HIDE",
            reason=body.reason,
        )
    return success(VisibilityOut(adjustment_id=adjustment_id.upper(), hidden=hidden))


@router.post(
    "/adjustments/{adjustment_id}/unhide",
    response_model=SuccessEnvelope[VisibilityOut],
    responses=ERRORS,
)
async def unhide_adjustment(
    adjustment_id: PublicId, body: ReasonIn, principal: ManageAdjustments, db: Db
) -> SuccessEnvelope[VisibilityOut]:
    async with db.transaction() as session:
        hidden = await visibility.change_visibility(
            session,
            principal,
            adjustment_public_id=adjustment_id,
            action="UNHIDE",
            reason=body.reason,
        )
    return success(VisibilityOut(adjustment_id=adjustment_id.upper(), hidden=hidden))


# ---- Method 2: Private Balance Overrides ----------------------------------------------------
def _record(item: override.OverrideAuditRecord) -> OverrideRecordOut:
    return OverrideRecordOut(
        chain_position=item.chain_position,
        override_id=item.override_id,
        actor_staff_id=item.actor_staff_id,
        user_id=item.user_id,
        amount=money(item.amount_paise),
        previous_total=money(item.previous_total_paise),
        new_total=money(item.new_total_paise),
        reason=item.reason,
        created_at=item.created_at,
        row_hash=item.row_hash,
        hidden=item.hidden,
        active=item.active,
    )


@router.get(
    "/private-overrides", response_model=SuccessEnvelope[OverrideRecordList], responses=ERRORS
)
async def list_private_overrides(
    principal: Private,
    db: Db,
    include_hidden: bool = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> SuccessEnvelope[OverrideRecordList]:
    async with db.transaction() as session:
        records = await override.override_audit_records(
            session, principal, limit=limit, include_hidden=include_hidden
        )
    return success(OverrideRecordList(items=[_record(item) for item in records]))


@router.post(
    "/private-overrides",
    status_code=201,
    response_model=SuccessEnvelope[OverrideOut],
    responses=ERRORS,
)
async def create_private_override(
    body: OverrideIn, principal: Private, db: Db, key: RequestKey = None
) -> SuccessEnvelope[OverrideOut]:
    """A signed delta for the selected user (never ``SET_TO_TARGET``, D-084). A repeated
    request with the same ``Idempotency-Key`` returns the original."""
    request_key = _request_key(key)
    async with db.transaction() as session:
        outcome = await override.override_capacity(
            session,
            principal,
            user_public_id=body.user_id,
            amount_paise=body.amount_paise,
            reason=body.reason,
            request_key=request_key,
        )
    return success(
        OverrideOut(
            override_id=outcome.override_id,
            previous_total=money(outcome.previous_total_paise),
            new_total=money(outcome.new_total_paise),
            replayed=outcome.replayed,
        )
    )


_ACTIONS = {
    "hide": override.hide_override,
    "unhide": override.unhide_override,
    "revoke": override.revoke_override,
    "reinstate": override.reinstate_override,
}


@router.post(
    "/private-overrides/{override_id}/{action}",
    response_model=SuccessEnvelope[OverrideActionOut],
    responses=ERRORS,
)
async def private_override_action(
    override_id: PublicId,
    action: Literal["hide", "unhide", "revoke", "reinstate"],
    body: ReasonIn,
    principal: Private,
    db: Db,
    key: RequestKey = None,
) -> SuccessEnvelope[OverrideActionOut]:
    """Hide/unhide (visibility in this list) or revoke/reinstate (the effect on capacity),
    each recorded in the action chain; the override and its security record never change."""
    request_key = _request_key(key)
    async with db.transaction() as session:
        outcome = await _ACTIONS[action](
            session,
            principal,
            override_public_id=override_id,
            reason=body.reason,
            request_key=request_key,
        )
    return success(
        OverrideActionOut(
            override_id=outcome.override_id,
            action=outcome.action,
            hidden=outcome.hidden,
            active=outcome.active,
            replayed=outcome.replayed,
        )
    )


@router.get(
    "/private-overrides/{override_id}/actions",
    response_model=SuccessEnvelope[ActionRecordList],
    responses=ERRORS,
)
async def private_override_actions(
    override_id: PublicId, principal: Private, db: Db
) -> SuccessEnvelope[ActionRecordList]:
    async with db.transaction() as session:
        records = await override.override_action_records(
            session, principal, override_public_id=override_id
        )
    return success(
        ActionRecordList(
            items=[
                ActionRecordOut(
                    chain_position=item.chain_position,
                    override_id=item.override_id,
                    action=item.action,
                    actor_staff_id=item.actor_staff_id,
                    reason=item.reason,
                    created_at=item.created_at,
                    row_hash=item.row_hash,
                )
                for item in records
            ]
        )
    )


@router.get("/private-overrides/verify", response_model=SuccessEnvelope[ChainOut], responses=ERRORS)
async def verify_private_overrides(principal: Private, db: Db) -> SuccessEnvelope[ChainOut]:
    """Verify both tamper-evident chains (the security records and their actions)."""
    async with db.transaction() as session:
        result = await override.verify_override_chain(session, principal)
    return success(
        ChainOut(
            ok=result.ok,
            rows_checked=result.rows_checked,
            first_bad_position=result.first_bad_position,
            problem=result.problem,
        )
    )


@router.get(
    "/private-overrides/users/{user_id}/capacity",
    response_model=SuccessEnvelope[EffectiveCapacityOut],
    responses=ERRORS,
)
async def effective_capacity(
    user_id: PublicId, principal: Private, db: Db
) -> SuccessEnvelope[EffectiveCapacityOut]:
    """The user's effective capacity with the private overrides (this section only, D-084)."""
    async with db.transaction() as session:
        uid, pid, _ = await user_ref(session, user_id)
        effective = await capacity.pooled_total(session, uid)
        overrides = int(
            (
                await session.execute(text("SELECT ledger.capacity_override_total(:u)"), {"u": uid})
            ).scalar_one()
        )
        model = await capacity.effective_capacity_model(session)
    return success(
        EffectiveCapacityOut(
            user_id=pid,
            model=model,
            recorded_total=money(effective - overrides),
            private_overrides_total=money(overrides),
            effective_total=money(effective),
        )
    )
