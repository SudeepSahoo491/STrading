"""Users: lookup, the per-user summary and Balance Record, freezes and blocks, phone blocks,
username rename and the audited phone reveal (PDF §35, §59; A-002; owner D-043, D-076, D-084;
SECURITY_MODEL §4).

Capacity figures here are the **recorded** capacity only: the private SUPER_ADMIN overrides
(Method 2) appear only in the Private Balance Overrides section (D-084). Phone numbers show
the last four digits; the full number needs the step-up ``reveal-phone`` action, audited.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from strading.accounts import phones
from strading.accounts import staff as account_staff
from strading.accounts.status import active_restrictions
from strading.admin_api.common import (
    ERRORS,
    Cursor,
    Limit,
    PublicId,
    Reason,
    ReasonIn,
    guard,
    money,
    page,
    public_id,
    user_ref,
)
from strading.admin_api.deps import Db, require, staff_services
from strading.auth.staff import SUPER_ADMIN_ONLY, StaffPrincipal, require_staff_role
from strading.behaviour.points import current_points
from strading.core.envelope import MoneyOut, StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.db.models.conduct import AccountRestriction, BlockedPhone
from strading.db.models.evidence import OwnedItem
from strading.db.models.identity import User
from strading.db.models.licences import License
from strading.db.models.orders import Order
from strading.db.models.referrals import Referral, ReferralCommission, ReferralMilestoneClaim
from strading.db.models.rewards import RewardLedgerEntry
from strading.db.models.support import SupportTicket
from strading.listings import capacity
from strading.listings import staff as listing_staff
from strading.ops.idempotency import IdempotencyGuard, IdempotentOutcome
from strading.payments import review
from strading.penalties.false_utr import outstanding_paise
from strading.referrals import accountability
from strading.refunds.staff import obligation_balance
from strading.rewards.balance_record import RecordCategory, RecordSide, balance_record_for
from strading.rewards.views import BalanceRecordOut

router = APIRouter(prefix="/v1/admin", tags=["admin-users"])

ReadUsers = Annotated[StaffPrincipal, Depends(require("users.read"))]
ManageUsers = Annotated[StaffPrincipal, Depends(require("users.manage"))]
ManageUsersStepUp = Annotated[StaffPrincipal, Depends(require("users.manage", step_up=True))]
Reveal = Annotated[StaffPrincipal, Depends(require("users.reveal_phone", step_up=True))]
Freezes = Annotated[StaffPrincipal, Depends(require("freezes.manage", step_up=True))]
FreezeGuard = Annotated[IdempotencyGuard, Depends(guard("freezes"))]


class UserItem(StrictModel):
    user_id: str
    username: str
    status: str
    phone_last4: str
    created_at: datetime


class UserList(StrictModel):
    items: list[UserItem]
    next_cursor: str | None


class RestrictionOut(StrictModel):
    source: str
    case_type: str | None
    reason: str
    created_at: datetime


class CapacityOut(StrictModel):
    model: str | None
    recorded_total: MoneyOut
    note: str


class MilestoneOut(StrictModel):
    milestone_code: str
    amount: MoneyOut
    claimed_at: datetime


class UserDetail(UserItem):
    restrictions: list[RestrictionOut]
    behaviour_points: str
    capacity: CapacityOut
    purchase_rewards_total: MoneyOut
    commission_total: MoneyOut
    referrer_user_id: str | None
    direct_referrals: int
    milestones: list[MilestoneOut]
    orders_as_buyer: int
    orders_as_seller: int
    licences: int
    owned_items: int
    open_tickets: int
    outstanding_penalty: MoneyOut
    refund_obligation: MoneyOut
    phone_blocked: bool


class PhoneOut(StrictModel):
    phone: str


class RenameIn(StrictModel):
    new_username: Annotated[str, Field(min_length=3, max_length=30)]
    reason: Reason


class RenameOut(StrictModel):
    user_id: str
    username: str


class StatusOut(StrictModel):
    user_id: str
    status: str
    restrictions: list[str]


class FreezeIn(StrictModel):
    subject_type: Literal["USER", "LISTING", "SETTLEMENT", "ORDER", "REFERRAL_CODE"]
    subject_id: Annotated[str, Field(min_length=8, max_length=20)]
    action: Literal["FREEZE", "UNFREEZE", "BLOCK", "UNBLOCK"]
    reason: Reason


class FreezeOut(StrictModel):
    subject_type: str
    subject_id: str
    action: str
    changed: bool
    status: str | None


def _points(tenths: int) -> str:
    return f"{tenths // 10}.{tenths % 10} / 10"


@router.get("/users", response_model=SuccessEnvelope[UserList], responses=ERRORS)
async def list_users(
    principal: ReadUsers,
    db: Db,
    q: Annotated[str | None, Query(min_length=2, max_length=32)] = None,
    status: Annotated[str | None, Query(pattern=r"^[A-Z_]{3,24}$")] = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[UserList]:
    """Find users by public ID (exact) or username prefix (case-insensitive)."""
    statement = select(User)
    if q is not None:
        if q.upper().startswith("USR-"):
            statement = statement.where(User.public_id == public_id(q, "USR"))
        else:
            escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            statement = statement.where(User.username.ilike(f"{escaped}%", escape="\\"))
    if status is not None:
        statement = statement.where(User.status == status)
    async with db.transaction() as session:
        rows, next_cursor = await page(
            session,
            statement,
            created=User.created_at,
            key=User.public_id,
            sort="admin_users_list",
            cursor=cursor,
            limit=limit,
        )
    return success(
        UserList(
            items=[
                UserItem(
                    user_id=row.User.public_id,
                    username=row.User.username,
                    status=row.User.status,
                    phone_last4=row.User.phone_last4,
                    created_at=row.User.created_at,
                )
                for row in rows
            ],
            next_cursor=next_cursor,
        )
    )


async def _count(session: AsyncSession, statement: Any) -> int:
    return int((await session.execute(statement)).scalar_one())


@router.get("/users/{user_id}", response_model=SuccessEnvelope[UserDetail], responses=ERRORS)
async def get_user(user_id: PublicId, principal: ReadUsers, db: Db) -> SuccessEnvelope[UserDetail]:
    async with db.transaction() as session:
        uid, _, _ = await user_ref(session, user_id)
        user = (await session.execute(select(User).where(User.id == uid))).scalar_one()
        restrictions = (
            await session.execute(
                select(AccountRestriction).where(
                    AccountRestriction.user_id == uid, AccountRestriction.lifted_at.is_(None)
                )
            )
        ).scalars()
        model = await capacity.effective_capacity_model(session)
        recorded = await capacity.recorded_total(session, uid)
        rewards = await _count(
            session,
            select(func.coalesce(func.sum(RewardLedgerEntry.amount_paise), 0)).where(
                RewardLedgerEntry.user_id == uid
            ),
        )
        commissions = await _count(
            session,
            select(func.coalesce(func.sum(ReferralCommission.commission_amount_paise), 0)).where(
                ReferralCommission.referrer_user_id == uid
            ),
        )
        referrer = await accountability.referrer_of(session, uid)
        referrer_public = (
            None
            if referrer is None
            else (
                await session.execute(select(User.public_id).where(User.id == referrer))
            ).scalar_one()
        )
        milestones = (
            await session.execute(
                select(ReferralMilestoneClaim).where(ReferralMilestoneClaim.user_id == uid)
            )
        ).scalars()
        blocked = (
            await session.execute(
                select(BlockedPhone.id).where(
                    BlockedPhone.phone_lookup_hash == user.phone_lookup_hash,
                    BlockedPhone.lifted_at.is_(None),
                )
            )
        ).first()
        detail = UserDetail(
            user_id=user.public_id,
            username=user.username,
            status=user.status,
            phone_last4=user.phone_last4,
            created_at=user.created_at,
            restrictions=[
                RestrictionOut(
                    source=r.source, case_type=r.case_type, reason=r.reason, created_at=r.created_at
                )
                for r in restrictions
            ],
            behaviour_points=_points(await current_points(session, uid)),
            capacity=CapacityOut(
                model=model,
                recorded_total=money(recorded),
                note="Recorded events only; never a wallet or cash (§79, D-084).",
            ),
            purchase_rewards_total=money(rewards),
            commission_total=money(commissions),
            referrer_user_id=referrer_public,
            direct_referrals=await _count(
                session, select(func.count()).where(Referral.referrer_user_id == uid)
            ),
            milestones=[
                MilestoneOut(
                    milestone_code=m.milestone_code,
                    amount=money(m.amount_paise),
                    claimed_at=m.created_at,
                )
                for m in milestones
            ],
            orders_as_buyer=await _count(
                session, select(func.count()).where(Order.buyer_user_id == uid)
            ),
            orders_as_seller=await _count(
                session, select(func.count()).where(Order.seller_user_id == uid)
            ),
            licences=await _count(
                session, select(func.count()).where(License.grantee_user_id == uid)
            ),
            owned_items=await _count(session, select(func.count()).where(OwnedItem.user_id == uid)),
            open_tickets=await _count(
                session,
                select(func.count()).where(
                    SupportTicket.user_id == uid, SupportTicket.status != "CLOSED"
                ),
            ),
            outstanding_penalty=money(await outstanding_paise(session, uid)),
            refund_obligation=money(await obligation_balance(session, uid)),
            phone_blocked=blocked is not None,
        )
    return success(detail)


@router.get(
    "/users/{user_id}/balance-record",
    response_model=SuccessEnvelope[BalanceRecordOut],
    responses=ERRORS,
)
async def user_balance_record(
    user_id: PublicId,
    principal: ReadUsers,
    db: Db,
    side: RecordSide = "INCOME",
    category: RecordCategory = "ALL",
    cursor: Cursor = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> SuccessEnvelope[BalanceRecordOut]:
    """The user's Balance Record exactly as the user sees it (D-084): recorded events only."""
    async with db.transaction() as session:
        uid, _, _ = await user_ref(session, user_id)
        record = await balance_record_for(
            session, uid, side=side, category=category, cursor=cursor, limit=limit
        )
    return success(record)


@router.post(
    "/users/{user_id}/reveal-phone", response_model=SuccessEnvelope[PhoneOut], responses=ERRORS
)
async def reveal_phone(
    user_id: PublicId, body: ReasonIn, request: Request, principal: Reveal, db: Db
) -> SuccessEnvelope[PhoneOut]:
    async with db.transaction() as session:
        uid, _, _ = await user_ref(session, user_id)
        phone = await account_staff.reveal_phone(
            session, principal, staff_services(request).vault, user_id=uid, reason=body.reason
        )
    return success(PhoneOut(phone=phone))


@router.post(
    "/users/{user_id}/username", response_model=SuccessEnvelope[RenameOut], responses=ERRORS
)
async def rename_user(
    user_id: PublicId, body: RenameIn, principal: ManageUsers, db: Db
) -> SuccessEnvelope[RenameOut]:
    """The audited admin rename (D-043): users never change their own username."""
    async with db.transaction() as session:
        name = await account_staff.rename_username(
            session,
            principal,
            user_public_id=user_id,
            new_username=body.new_username,
            reason=body.reason,
        )
    return success(RenameOut(user_id=user_id.upper(), username=name))


@router.post(
    "/users/{user_id}/phone-block", response_model=SuccessEnvelope[StatusOut], responses=ERRORS
)
async def block_phone(
    user_id: PublicId, body: ReasonIn, principal: ManageUsersStepUp, db: Db
) -> SuccessEnvelope[StatusOut]:
    """Block the account's phone from signing in (B4, D-076 item 7; never for a
    behaviour-restricted account's ordinary restriction)."""
    async with db.transaction() as session:
        await phones.block_phone(session, principal, user_public_id=user_id, reason=body.reason)
        return success(await _status(session, user_id))


@router.post(
    "/users/{user_id}/phone-block/lift", response_model=SuccessEnvelope[StatusOut], responses=ERRORS
)
async def lift_phone_block(
    user_id: PublicId, body: ReasonIn, principal: ManageUsersStepUp, db: Db
) -> SuccessEnvelope[StatusOut]:
    async with db.transaction() as session:
        if not await phones.lift_phone_block(
            session, principal, user_public_id=user_id, reason=body.reason
        ):
            raise AppError(ErrorCode.CONFLICT_STATE, "This phone is not blocked.")
        return success(await _status(session, user_id))


async def _status(session: AsyncSession, user_public_id: str) -> StatusOut:
    uid, pid, _ = await user_ref(session, user_public_id)
    status = (await session.execute(select(User.status).where(User.id == uid))).scalar_one()
    return StatusOut(
        user_id=pid,
        status=status,
        restrictions=await active_restrictions(session, uid),
    )


@router.post("/freezes", response_model=SuccessEnvelope[FreezeOut], responses=ERRORS)
async def freeze(body: FreezeIn, principal: Freezes, idem: FreezeGuard) -> JSONResponse:
    """§59 freezes: users (freeze, unfreeze, block, unblock), orders and their settlements
    (freeze, unfreeze), listings (freeze) and referral links (block, unblock). Reversible; no
    permanent restriction (D-076 item 2). Step-up and an ``Idempotency-Key``."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        changed, status = await _freeze(session, principal, body)
        return IdempotentOutcome(
            200,
            FreezeOut(
                subject_type=body.subject_type,
                subject_id=body.subject_id.upper(),
                action=body.action,
                changed=changed,
                status=status,
            ),
        )

    return await idem.run(operation)


async def _freeze(
    session: AsyncSession, principal: StaffPrincipal, body: FreezeIn
) -> tuple[bool, str | None]:
    s = session  # AsyncSession
    subject, action, reason = body.subject_type, body.action, body.reason
    unsupported = AppError(ErrorCode.VALIDATION_ERROR, "This action does not apply to the subject.")
    if subject == "USER":
        if action == "FREEZE":
            changed = await account_staff.freeze_account(
                s,
                principal,
                user_public_id=body.subject_id,
                reason=reason,
            )
        elif action == "UNFREEZE":
            changed = await account_staff.unfreeze_account(
                s,
                principal,
                user_public_id=body.subject_id,
                reason=reason,
            )
        elif action == "BLOCK":
            changed = await account_staff.block_account(
                s,
                principal,
                user_public_id=body.subject_id,
                reason=reason,
            )
        else:
            await account_staff.unblock_account(
                s,
                principal,
                user_public_id=body.subject_id,
                reason=reason,
            )
            changed = True
        return changed, (await _status(s, body.subject_id)).status
    if subject in {"ORDER", "SETTLEMENT"}:
        order_id = public_id(body.subject_id, "ORD")
        if action == "FREEZE":
            await review.freeze_order(s, principal, order_public_id=order_id, reason=reason)
            return True, "FROZEN"
        if action == "UNFREEZE":
            restored = await review.unfreeze_order(
                s,
                principal,
                order_public_id=order_id,
                reason=reason,
            )
            return True, restored
        raise unsupported
    if subject == "LISTING":
        if action != "FREEZE":
            raise unsupported
        await listing_staff.freeze_listing(
            s,
            principal,
            listing_public_id=public_id(body.subject_id, "LST"),
            reason=reason,
        )
        return True, "FROZEN"
    # REFERRAL_CODE: the referrer's link, named by the referrer's user ID.
    if action not in {"BLOCK", "UNBLOCK"}:
        raise unsupported
    staff = require_staff_role(principal, SUPER_ADMIN_ONLY)
    uid, _, _ = await user_ref(s, body.subject_id)
    status: Literal["ACTIVE", "BLOCKED"] = "BLOCKED" if action == "BLOCK" else "ACTIVE"
    changed = await accountability.set_code_status(
        s,
        user_id=uid,
        status=status,
        actor=staff.actor,
        reason=reason,
    )
    return changed, status
