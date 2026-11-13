"""Behaviour, intervention cases, referral accountability, referrals, false-UTR incidents and
penalties (PDF §19–§21A; owner D-069, D-076, D-080 item 9; engineering D-077).

The P7/P8 service layer, unchanged: restrictions are reversible (no permanent ban, D-076
item 2); the first behaviour restoration is exactly +0.5 and later the admin's amount up to 10.0
(D-076 item 3), after the user asked for help; referral accountability is trigger → automatic
reversible freeze → review → SUPER_ADMIN decision; a false-UTR penalty is the exact amount the
admin enters on a separate account obligation (Q-054, never paid to the seller).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import select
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
    user_ref,
)
from strading.admin_api.deps import Db, require
from strading.auth.staff import StaffPrincipal
from strading.behaviour import staff as behaviour_staff
from strading.core.envelope import MoneyOut, StrictModel, SuccessEnvelope, success
from strading.db.models.behaviour import AdminInterventionCase, BehaviourEvent
from strading.db.models.conduct import (
    AccountPenaltyEntry,
    FalseUtrIncident,
    ReferralAccountabilityCase,
)
from strading.db.models.identity import User
from strading.db.models.referrals import Referral
from strading.ops.idempotency import IdempotencyGuard, IdempotentOutcome
from strading.penalties import false_utr
from strading.referrals import accountability

router = APIRouter(prefix="/v1/admin", tags=["admin-conduct"])

ReadBehaviour = Annotated[StaffPrincipal, Depends(require("behaviour.read"))]
ManageBehaviour = Annotated[StaffPrincipal, Depends(require("behaviour.manage", step_up=True))]
ReadReferrals = Annotated[StaffPrincipal, Depends(require("referrals.read"))]
ManageReferrals = Annotated[StaffPrincipal, Depends(require("referrals.manage", step_up=True))]
Penalties = Annotated[StaffPrincipal, Depends(require("penalties.manage", step_up=True))]
PenaltyGuard = Annotated[IdempotencyGuard, Depends(guard("penalties.apply"))]
SettlementGuard = Annotated[IdempotencyGuard, Depends(guard("penalties.settle"))]
PenaltyReverseGuard = Annotated[IdempotencyGuard, Depends(guard("penalties.reverse"))]
Status = Annotated[str | None, Query(pattern=r"^[A-Z_]{3,32}$")]


class BehaviourEventOut(StrictModel):
    user_id: str
    rule_code: str
    points_before: int
    points_change: int
    points_after: int
    actor_type: str
    created_at: datetime


class BehaviourList(StrictModel):
    items: list[BehaviourEventOut]
    next_cursor: str | None


class InterventionOut(StrictModel):
    case_id: str
    user_id: str
    points_at_trigger: int
    status: str
    decision: str | None
    decided_at: datetime | None
    created_at: datetime


class InterventionList(StrictModel):
    items: list[InterventionOut]
    next_cursor: str | None


class RestoreIn(StrictModel):
    case_id: Annotated[str, Field(min_length=8, max_length=20)]
    amount_tenths: Annotated[int, Field(ge=1, le=60)]
    reason: Reason


class KeepIn(StrictModel):
    case_id: Annotated[str, Field(min_length=8, max_length=20)]
    reason: Reason


class PointsOut(StrictModel):
    user_id: str
    points_tenths: int | None


class AccountabilityOut(StrictModel):
    case_id: str
    referrer_id: str
    rule_code: str
    qualifying_count: int
    status: str
    decision: str | None
    decided_at: datetime | None
    created_at: datetime


class AccountabilityList(StrictModel):
    items: list[AccountabilityOut]
    next_cursor: str | None


class AccountabilityDecisionIn(StrictModel):
    lift_restriction: bool
    unblock_link: bool
    reason: Reason


class ReferralOut(StrictModel):
    referred_user_id: str
    sequence_no: int
    status: str
    confirmed_at: datetime | None


class ReferralList(StrictModel):
    referrer_id: str
    items: list[ReferralOut]


class IncidentOut(StrictModel):
    incident_id: str
    user_id: str
    incident_no: int
    attempted_amount: MoneyOut | None
    reason: str
    created_at: datetime


class IncidentList(StrictModel):
    items: list[IncidentOut]
    next_cursor: str | None


class PenaltyEntryOut(StrictModel):
    entry_id: str
    user_id: str
    entry_type: str
    amount: MoneyOut
    reason: str
    created_at: datetime


class PenaltyList(StrictModel):
    items: list[PenaltyEntryOut]
    outstanding: MoneyOut | None
    next_cursor: str | None


class PenaltyIn(StrictModel):
    incident_id: Annotated[str, Field(min_length=8, max_length=20)]
    amount_paise: Annotated[int, Field(ge=1, le=10**12)]
    reason: Reason


class SettlementIn(StrictModel):
    user_id: Annotated[str, Field(min_length=8, max_length=20)]
    amount_paise: Annotated[int, Field(ge=1, le=10**12)]
    reason: Reason


class EntryOut(StrictModel):
    entry_id: str


async def _public(session: AsyncSession, user_id: object) -> str:
    return str(
        (await session.execute(select(User.public_id).where(User.id == user_id))).scalar_one()
    )


# ---- behaviour ---------------------------------------------------------------------------------
@router.get("/behaviour", response_model=SuccessEnvelope[BehaviourList], responses=ERRORS)
async def behaviour_history(
    principal: ReadBehaviour,
    db: Db,
    user_id: UserFilter = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[BehaviourList]:
    statement = select(BehaviourEvent, User.public_id.label("user")).join(
        User, User.id == BehaviourEvent.user_id
    )
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        if uid is not None:
            statement = statement.where(BehaviourEvent.user_id == uid)
        rows, next_cursor = await page(
            session,
            statement,
            created=BehaviourEvent.created_at,
            key=BehaviourEvent.id,
            sort="admin_behaviour",
            cursor=cursor,
            limit=limit,
        )
    return success(
        BehaviourList(
            items=[
                BehaviourEventOut(
                    user_id=row.user,
                    rule_code=row.BehaviourEvent.rule_code,
                    points_before=row.BehaviourEvent.points_before_tenths,
                    points_change=row.BehaviourEvent.points_change_tenths,
                    points_after=row.BehaviourEvent.points_after_tenths,
                    actor_type=row.BehaviourEvent.actor_type,
                    created_at=row.BehaviourEvent.created_at,
                )
                for row in rows
            ],
            next_cursor=next_cursor,
        )
    )


@router.get(
    "/intervention-cases", response_model=SuccessEnvelope[InterventionList], responses=ERRORS
)
async def intervention_cases(
    principal: ReadBehaviour,
    db: Db,
    status: Status = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[InterventionList]:
    """Cases opened at the 4.0 behaviour floor (D-076 item 3)."""
    statement = select(AdminInterventionCase, User.public_id.label("user")).join(
        User, User.id == AdminInterventionCase.user_id
    )
    if status is not None:
        statement = statement.where(AdminInterventionCase.status == status)
    async with db.transaction() as session:
        rows, next_cursor = await page(
            session,
            statement,
            created=AdminInterventionCase.created_at,
            key=AdminInterventionCase.public_id,
            sort="admin_interventions",
            cursor=cursor,
            limit=limit,
        )
    return success(
        InterventionList(
            items=[
                InterventionOut(
                    case_id=row.AdminInterventionCase.public_id,
                    user_id=row.user,
                    points_at_trigger=row.AdminInterventionCase.points_at_trigger_tenths,
                    status=row.AdminInterventionCase.status,
                    decision=row.AdminInterventionCase.decision,
                    decided_at=row.AdminInterventionCase.decided_at,
                    created_at=row.AdminInterventionCase.created_at,
                )
                for row in rows
            ],
            next_cursor=next_cursor,
        )
    )


@router.post(
    "/behaviour/{user_id}/restore", response_model=SuccessEnvelope[PointsOut], responses=ERRORS
)
async def restore_points(
    user_id: PublicId, body: RestoreIn, principal: ManageBehaviour, db: Db
) -> SuccessEnvelope[PointsOut]:
    """After the user's help request: the first restoration exactly +0.5 (5 tenths), later the
    admin's amount up to 10.0 (D-076 item 3)."""
    async with db.transaction() as session:
        points = await behaviour_staff.restore_points(
            session,
            principal,
            user_public_id=user_id,
            case_public_id=body.case_id,
            amount_tenths=body.amount_tenths,
            reason=body.reason,
        )
    return success(PointsOut(user_id=user_id.upper(), points_tenths=points))


@router.post(
    "/behaviour/{user_id}/keep-restricted",
    response_model=SuccessEnvelope[PointsOut],
    responses=ERRORS,
)
async def keep_restricted(
    user_id: PublicId, body: KeepIn, principal: ManageBehaviour, db: Db
) -> SuccessEnvelope[PointsOut]:
    async with db.transaction() as session:
        await behaviour_staff.keep_restricted(
            session,
            principal,
            user_public_id=user_id,
            case_public_id=body.case_id,
            reason=body.reason,
        )
    return success(PointsOut(user_id=user_id.upper(), points_tenths=None))


# ---- referral accountability and referrals -----------------------------------------------------
@router.get(
    "/referral-accountability",
    response_model=SuccessEnvelope[AccountabilityList],
    responses=ERRORS,
)
async def accountability_cases(
    principal: ReadReferrals,
    db: Db,
    status: Status = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[AccountabilityList]:
    statement = select(ReferralAccountabilityCase, User.public_id.label("referrer")).join(
        User, User.id == ReferralAccountabilityCase.referrer_user_id
    )
    if status is not None:
        statement = statement.where(ReferralAccountabilityCase.status == status)
    async with db.transaction() as session:
        rows, next_cursor = await page(
            session,
            statement,
            created=ReferralAccountabilityCase.created_at,
            key=ReferralAccountabilityCase.public_id,
            sort="admin_accountability",
            cursor=cursor,
            limit=limit,
        )
    return success(
        AccountabilityList(
            items=[
                AccountabilityOut(
                    case_id=row.ReferralAccountabilityCase.public_id,
                    referrer_id=row.referrer,
                    rule_code=row.ReferralAccountabilityCase.rule_code,
                    qualifying_count=row.ReferralAccountabilityCase.qualifying_count,
                    status=row.ReferralAccountabilityCase.status,
                    decision=row.ReferralAccountabilityCase.decision,
                    decided_at=row.ReferralAccountabilityCase.decided_at,
                    created_at=row.ReferralAccountabilityCase.created_at,
                )
                for row in rows
            ],
            next_cursor=next_cursor,
        )
    )


@router.post(
    "/referral-accountability/{case_id}/decision",
    response_model=SuccessEnvelope[AccountabilityOut],
    responses=ERRORS,
)
async def accountability_decision(
    case_id: PublicId, body: AccountabilityDecisionIn, principal: ManageReferrals, db: Db
) -> SuccessEnvelope[AccountabilityOut]:
    """Restore (lift the freeze, optionally unblock the link) or keep restricted (D-076 item 1)."""
    async with db.transaction() as session:
        await accountability.decide_case(
            session,
            principal,
            case_public_id=case_id,
            lift_restriction=body.lift_restriction,
            unblock_link=body.unblock_link,
            reason=body.reason,
        )
        row = (
            await session.execute(
                select(ReferralAccountabilityCase, User.public_id)
                .join(User, User.id == ReferralAccountabilityCase.referrer_user_id)
                .where(ReferralAccountabilityCase.public_id == case_id.upper())
            )
        ).one()
        case = row[0]
        return success(
            AccountabilityOut(
                case_id=case.public_id,
                referrer_id=row[1],
                rule_code=case.rule_code,
                qualifying_count=case.qualifying_count,
                status=case.status,
                decision=case.decision,
                decided_at=case.decided_at,
                created_at=case.created_at,
            )
        )


@router.get("/referrals", response_model=SuccessEnvelope[ReferralList], responses=ERRORS)
async def referrals_of(
    principal: ReadReferrals,
    db: Db,
    referrer_id: Annotated[str, Query(min_length=8, max_length=20)],
) -> SuccessEnvelope[ReferralList]:
    """A referrer's direct referrals with their serial numbers and current status (D-069)."""
    async with db.transaction() as session:
        uid, pid, _ = await user_ref(session, referrer_id)
        rows = (
            await session.execute(
                select(Referral, User.public_id, User.status)
                .join(User, User.id == Referral.referred_user_id)
                .where(Referral.referrer_user_id == uid)
                .order_by(Referral.sequence_no)
            )
        ).all()
    return success(
        ReferralList(
            referrer_id=pid,
            items=[
                ReferralOut(
                    referred_user_id=row[1],
                    sequence_no=row[0].sequence_no,
                    status=row[2],
                    confirmed_at=row[0].confirmed_at,
                )
                for row in rows
            ],
        )
    )


# ---- false UTR and penalties (§21A, Q-054) -----------------------------------------------------
@router.get("/false-utr-incidents", response_model=SuccessEnvelope[IncidentList], responses=ERRORS)
async def incidents(
    principal: Penalties,
    db: Db,
    user_id: UserFilter = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[IncidentList]:
    statement = select(FalseUtrIncident, User.public_id.label("user")).join(
        User, User.id == FalseUtrIncident.user_id
    )
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        if uid is not None:
            statement = statement.where(FalseUtrIncident.user_id == uid)
        rows, next_cursor = await page(
            session,
            statement,
            created=FalseUtrIncident.created_at,
            key=FalseUtrIncident.public_id,
            sort="admin_false_utr",
            cursor=cursor,
            limit=limit,
        )
    return success(
        IncidentList(
            items=[
                IncidentOut(
                    incident_id=row.FalseUtrIncident.public_id,
                    user_id=row.user,
                    incident_no=row.FalseUtrIncident.incident_no,
                    attempted_amount=money(row.FalseUtrIncident.attempted_amount_paise),
                    reason=row.FalseUtrIncident.reason,
                    created_at=row.FalseUtrIncident.created_at,
                )
                for row in rows
            ],
            next_cursor=next_cursor,
        )
    )


@router.get("/penalties", response_model=SuccessEnvelope[PenaltyList], responses=ERRORS)
async def penalty_entries(
    principal: Penalties,
    db: Db,
    user_id: UserFilter = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[PenaltyList]:
    statement = select(AccountPenaltyEntry, User.public_id.label("user")).join(
        User, User.id == AccountPenaltyEntry.user_id
    )
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        outstanding = None
        if uid is not None:
            statement = statement.where(AccountPenaltyEntry.user_id == uid)
            outstanding = money(await false_utr.outstanding_paise(session, uid))
        rows, next_cursor = await page(
            session,
            statement,
            created=AccountPenaltyEntry.created_at,
            key=AccountPenaltyEntry.public_id,
            sort="admin_penalties",
            cursor=cursor,
            limit=limit,
        )
    return success(
        PenaltyList(
            items=[
                PenaltyEntryOut(
                    entry_id=row.AccountPenaltyEntry.public_id,
                    user_id=row.user,
                    entry_type=row.AccountPenaltyEntry.entry_type,
                    amount=money(row.AccountPenaltyEntry.amount_paise),
                    reason=row.AccountPenaltyEntry.reason,
                    created_at=row.AccountPenaltyEntry.created_at,
                )
                for row in rows
            ],
            outstanding=outstanding,
            next_cursor=next_cursor,
        )
    )


@router.post(
    "/penalties", status_code=201, response_model=SuccessEnvelope[EntryOut], responses=ERRORS
)
async def apply_penalty(body: PenaltyIn, principal: Penalties, idem: PenaltyGuard) -> JSONResponse:
    """The exact penalty the admin enters (no formula, Q-054) on the incident's penalty case."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        entry = await false_utr.apply_penalty(
            session,
            principal,
            incident_public_id=body.incident_id,
            amount_paise=body.amount_paise,
            reason=body.reason,
        )
        return IdempotentOutcome(201, EntryOut(entry_id=entry))

    return await idem.run(operation)


@router.post(
    "/penalties/incidents/{incident_id}/no-penalty",
    response_model=SuccessEnvelope[EntryOut],
    responses=ERRORS,
)
async def no_penalty(
    incident_id: PublicId, body: ReasonIn, principal: Penalties, db: Db
) -> SuccessEnvelope[EntryOut]:
    async with db.transaction() as session:
        await false_utr.decide_no_penalty(
            session, principal, incident_public_id=incident_id, reason=body.reason
        )
    return success(EntryOut(entry_id=incident_id.upper()))


@router.post(
    "/penalties/settlements",
    status_code=201,
    response_model=SuccessEnvelope[EntryOut],
    responses=ERRORS,
)
async def record_penalty_settlement(
    body: SettlementIn, principal: Penalties, idem: SettlementGuard
) -> JSONResponse:
    """Record a payment of the account obligation made outside STrading."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        await user_ref(session, body.user_id)
        entry = await false_utr.record_settlement(
            session,
            principal,
            user_public_id=body.user_id,
            amount_paise=body.amount_paise,
            reason=body.reason,
        )
        return IdempotentOutcome(201, EntryOut(entry_id=entry))

    return await idem.run(operation)


@router.post(
    "/penalties/{entry_id}/reverse", response_model=SuccessEnvelope[EntryOut], responses=ERRORS
)
async def reverse_penalty(
    entry_id: PublicId, body: ReasonIn, principal: Penalties, idem: PenaltyReverseGuard
) -> JSONResponse:
    async def operation(session: AsyncSession) -> IdempotentOutcome:
        entry = await false_utr.reverse_penalty(
            session, principal, penalty_entry_id=entry_id, reason=body.reason
        )
        return IdempotentOutcome(200, EntryOut(entry_id=entry))

    return await idem.run(operation)
