"""Rewards, referral commissions, the global reward policy and reward-rate overrides (PDF §9,
§10, §14, §19–§21, §59; owner D-064 item 3, D-065 item 2, D-072, D-080 item 5, D-085).

Read views of the reward ledger and commissions per user, and the two separate reward controls
of D-085: the versioned global reward rate (step-up, reason, effective time; orders keep their
snapshot) and one-product-or-listing overrides that never exceed it. The referral commission
(0.5 %) and the platform fee (₹0) are not editable here or anywhere in the panel.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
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
)
from strading.admin_api.deps import Db, require, staff_services
from strading.auth.staff import StaffPrincipal
from strading.core.envelope import MoneyOut, StrictModel, SuccessEnvelope, success
from strading.db.models.identity import User
from strading.db.models.orders import Order
from strading.db.models.referrals import ReferralCommission
from strading.db.models.rewards import RewardLedgerEntry
from strading.db.models.runtime_config import PolicyVersion
from strading.ops.idempotency import IdempotencyGuard, IdempotentOutcome
from strading.orders.policies import FEE_KEY, REWARDS_KEY
from strading.rewards import admin as reward_admin
from strading.runtime_config import get_current_policy

router = APIRouter(prefix="/v1/admin", tags=["admin-rewards"])

ReadRewards = Annotated[StaffPrincipal, Depends(require("rewards.read"))]
ManagePolicy = Annotated[StaffPrincipal, Depends(require("reward_policy.manage", step_up=True))]
ManageOverrides = Annotated[
    StaffPrincipal, Depends(require("reward_overrides.manage", step_up=True))
]
PolicyGuard = Annotated[IdempotencyGuard, Depends(guard("reward_policy.publish"))]
OverrideGuard = Annotated[IdempotencyGuard, Depends(guard("reward_overrides.create"))]
RevokeGuard = Annotated[IdempotencyGuard, Depends(guard("reward_overrides.revoke"))]
COMMISSION_KEY = "referrals.commission"


class RewardEntryOut(StrictModel):
    entry_id: str
    user_id: str
    source_type: str
    entry_type: str
    amount: MoneyOut
    status: str
    order_id: str | None
    rate_bps: int | None
    fixed: MoneyOut | None
    reward_policy_version: int | None
    created_at: datetime


class RewardList(StrictModel):
    items: list[RewardEntryOut]
    next_cursor: str | None


class CommissionOut(StrictModel):
    commission_id: str
    referrer_id: str
    referred_id: str
    order_id: str | None
    gross: MoneyOut
    rate_bps: int
    amount: MoneyOut
    created_at: datetime


class CommissionList(StrictModel):
    items: list[CommissionOut]
    next_cursor: str | None


class PolicyVersionOut(StrictModel):
    version: int
    params: dict[str, object]
    effective_from: datetime
    approved_by: str
    reason: str
    created_at: datetime


class RewardPolicyOut(StrictModel):
    current_version: int | None
    versions: list[PolicyVersionOut]
    fixed_policies: dict[str, dict[str, object] | None]
    note: str


class RewardPolicyIn(StrictModel):
    purchase_rate_bps: Annotated[int, Field(ge=0, le=10_000)]
    purchase_fixed_paise: Annotated[int, Field(ge=0, le=10_000_000)]
    effective_from: datetime
    reason: Reason


class PublishedOut(StrictModel):
    policy_key: str
    version: int


class OverrideIn(StrictModel):
    target_type: Literal["PRODUCT", "LISTING"]
    target_id: Annotated[str, Field(min_length=8, max_length=20)]
    rate_bps: Annotated[int, Field(ge=0, le=10_000)]
    fixed_paise: Annotated[int, Field(ge=0, le=10_000_000)]
    starts_at: datetime | None = None
    expires_at: datetime | None = None
    reason: Reason


class OverrideOut(StrictModel):
    override_id: str
    target_type: str
    target_id: str
    default_rate_bps: int
    rate_bps: int
    fixed: MoneyOut
    reason: str
    admin_id: str
    starts_at: datetime
    expires_at: datetime | None
    revoked: bool
    created_at: datetime


class OverrideList(StrictModel):
    items: list[OverrideOut]


class OverrideCreated(StrictModel):
    override_id: str


@router.get("/rewards", response_model=SuccessEnvelope[RewardList], responses=ERRORS)
async def list_rewards(
    principal: ReadRewards,
    db: Db,
    user_id: UserFilter = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[RewardList]:
    """The reward ledger (purchase rewards, the ₹5 sale reward and their reversals)."""
    statement = (
        select(RewardLedgerEntry, User.public_id.label("user"), Order.public_id.label("order"))
        .join(User, User.id == RewardLedgerEntry.user_id)
        .outerjoin(Order, Order.id == RewardLedgerEntry.source_order_id)
    )
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        if uid is not None:
            statement = statement.where(RewardLedgerEntry.user_id == uid)
        rows, next_cursor = await page(
            session,
            statement,
            created=RewardLedgerEntry.created_at,
            key=RewardLedgerEntry.public_id,
            sort="admin_rewards",
            cursor=cursor,
            limit=limit,
        )
    return success(
        RewardList(
            items=[
                RewardEntryOut(
                    entry_id=row.RewardLedgerEntry.public_id,
                    user_id=row.user,
                    source_type=row.RewardLedgerEntry.source_type,
                    entry_type=row.RewardLedgerEntry.entry_type,
                    amount=money(row.RewardLedgerEntry.amount_paise),
                    status=row.RewardLedgerEntry.status,
                    order_id=row.order,
                    rate_bps=row.RewardLedgerEntry.rate_bps,
                    fixed=money(row.RewardLedgerEntry.fixed_paise),
                    reward_policy_version=row.RewardLedgerEntry.reward_policy_version,
                    created_at=row.RewardLedgerEntry.created_at,
                )
                for row in rows
            ],
            next_cursor=next_cursor,
        )
    )


@router.get("/commissions", response_model=SuccessEnvelope[CommissionList], responses=ERRORS)
async def list_commissions(
    principal: ReadRewards,
    db: Db,
    user_id: UserFilter = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[CommissionList]:
    """Referral commissions (0.5 %, one level, credited at completion, D-080 item 5)."""
    referrer = User.__table__.alias("referrer")
    referred = User.__table__.alias("referred")
    statement = (
        select(
            ReferralCommission,
            referrer.c.public_id.label("referrer"),
            referred.c.public_id.label("referred"),
            Order.public_id.label("order"),
        )
        .join(referrer, referrer.c.id == ReferralCommission.referrer_user_id)
        .join(referred, referred.c.id == ReferralCommission.referred_user_id)
        .outerjoin(Order, Order.id == ReferralCommission.source_order_id)
    )
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        if uid is not None:
            statement = statement.where(ReferralCommission.referrer_user_id == uid)
        rows, next_cursor = await page(
            session,
            statement,
            created=ReferralCommission.created_at,
            key=ReferralCommission.public_id,
            sort="admin_commissions",
            cursor=cursor,
            limit=limit,
        )
    return success(
        CommissionList(
            items=[
                CommissionOut(
                    commission_id=row.ReferralCommission.public_id,
                    referrer_id=row.referrer,
                    referred_id=row.referred,
                    order_id=row.order,
                    gross=money(row.ReferralCommission.gross_transaction_value_paise),
                    rate_bps=row.ReferralCommission.commission_rate_bps,
                    amount=money(row.ReferralCommission.commission_amount_paise),
                    created_at=row.ReferralCommission.created_at,
                )
                for row in rows
            ],
            next_cursor=next_cursor,
        )
    )


async def _versions(session: AsyncSession, key: str) -> list[PolicyVersion]:
    return list(
        (
            await session.execute(
                select(PolicyVersion)
                .where(PolicyVersion.policy_key == key)
                .order_by(PolicyVersion.version.desc())
            )
        ).scalars()
    )


@router.get("/reward-policy", response_model=SuccessEnvelope[RewardPolicyOut], responses=ERRORS)
async def reward_policy(principal: ReadRewards, db: Db) -> SuccessEnvelope[RewardPolicyOut]:
    """Every version of the global reward rate (immutable) and the fixed economic policies.
    "Current" is what the database applies now (``policy_versions_current``)."""
    async with db.transaction() as session:
        versions = await _versions(session, REWARDS_KEY)
        in_force = await get_current_policy(session, REWARDS_KEY)
        fixed: dict[str, dict[str, object] | None] = {}
        for key in (COMMISSION_KEY, FEE_KEY):
            current_fixed = await get_current_policy(session, key)
            fixed[key] = None if current_fixed is None else dict(current_fixed[1])
    current = None if in_force is None else in_force[0]
    return success(
        RewardPolicyOut(
            current_version=current,
            versions=[
                PolicyVersionOut(
                    version=v.version,
                    params=dict(v.params),
                    effective_from=v.effective_from,
                    approved_by=v.approved_by,
                    reason=v.reason,
                    created_at=v.created_at,
                )
                for v in versions
            ],
            fixed_policies=fixed,
            note="The referral commission and the platform fee are fixed by owner decisions.",
        )
    )


@router.post(
    "/reward-policy",
    status_code=201,
    response_model=SuccessEnvelope[PublishedOut],
    responses=ERRORS,
)
async def publish_reward_policy(
    body: RewardPolicyIn, request: Request, principal: ManagePolicy, idem: PolicyGuard
) -> JSONResponse:
    """A new global reward rate (D-085 item 2): a new version from ``effective_from``."""
    now = staff_services(request).clock()

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        version = await reward_admin.publish_global_rate(
            session,
            principal,
            purchase_rate_bps=body.purchase_rate_bps,
            purchase_fixed_paise=body.purchase_fixed_paise,
            effective_from=body.effective_from,
            reason=body.reason,
            now=now,
        )
        return IdempotentOutcome(201, PublishedOut(policy_key=REWARDS_KEY, version=version))

    return await idem.run(operation)


@router.get("/reward-overrides", response_model=SuccessEnvelope[OverrideList], responses=ERRORS)
async def list_reward_overrides(principal: ReadRewards, db: Db) -> SuccessEnvelope[OverrideList]:
    async with db.transaction() as session:
        items = await reward_admin.list_overrides(session)
    return success(
        OverrideList(
            items=[
                OverrideOut(
                    override_id=item.override_id,
                    target_type=item.target_type,
                    target_id=item.target_id,
                    default_rate_bps=item.default_rate_bps,
                    rate_bps=item.rate_bps,
                    fixed=money(item.fixed_paise),
                    reason=item.reason,
                    admin_id=item.admin_id,
                    starts_at=item.starts_at,
                    expires_at=item.expires_at,
                    revoked=item.revoked,
                    created_at=item.created_at,
                )
                for item in items
            ]
        )
    )


@router.post(
    "/reward-overrides",
    status_code=201,
    response_model=SuccessEnvelope[OverrideCreated],
    responses=ERRORS,
)
async def create_reward_override(
    body: OverrideIn, request: Request, principal: ManageOverrides, idem: OverrideGuard
) -> JSONResponse:
    """One product or listing (D-065 item 2), never above the global maximum (D-085 item 1);
    future orders only."""
    now = staff_services(request).clock()

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        override_id = await reward_admin.create_override(
            session,
            principal,
            target_type=body.target_type,
            target_id=body.target_id,
            rate_bps=body.rate_bps,
            fixed_paise=body.fixed_paise,
            starts_at=body.starts_at,
            expires_at=body.expires_at,
            reason=body.reason,
            now=now,
        )
        return IdempotentOutcome(201, OverrideCreated(override_id=override_id))

    return await idem.run(operation)


@router.post(
    "/reward-overrides/{override_id}/revoke",
    response_model=SuccessEnvelope[OverrideCreated],
    responses=ERRORS,
)
async def revoke_reward_override(
    override_id: PublicId, body: ReasonIn, principal: ManageOverrides, idem: RevokeGuard
) -> JSONResponse:
    async def operation(session: AsyncSession) -> IdempotentOutcome:
        revoked = await reward_admin.revoke_override(
            session, principal, override_public_id=override_id, reason=body.reason
        )
        return IdempotentOutcome(200, OverrideCreated(override_id=revoked))

    return await idem.run(operation)
