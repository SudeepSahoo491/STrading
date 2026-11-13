"""Referral milestone rewards in My Tab (owner decision D-080 item 8; engineering D-081).

Three independent boxes, each claimable exactly once when the caller's number of **direct
referrals that have completed a purchase** reaches its threshold:

* A: 4 completed direct referrals → ₹400;
* B: 12 → ₹1,200;
* C: 30 → ₹3,000 (at most ₹4,600 in all; owner D-124, migration 0028; D-080 had 50/80/150).

The amounts are **resale-capacity credits only** (``REFERRAL_MILESTONE``): never cash, never
withdrawable, never a checkout balance, never paid to a seller and not part of "Total
Reward". Like every capacity credit they count only under ``POOLED``, which stays behind the
legal flag (D-051, D-065).

The count and the claim are server-side: the trusted ``SECURITY DEFINER`` function
``ledger.claim_referral_milestone`` re-counts, refuses a second claim (an advisory lock and
``UNIQUE(user, milestone)``) and writes the claim and its capacity credit in the caller's
transaction. The consumer role may only execute it. A restricted account cannot claim while
restricted (a restriction freezes capacity changes, D-076 item 3).
"""

from __future__ import annotations

import uuid
from typing import Final, Literal

from sqlalchemy import exists, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.auth.context import AuthContext
from strading.core.envelope import MoneyOut, StrictModel, money_out
from strading.core.errors import AppError, ErrorCode
from strading.db.models.identity import User
from strading.db.models.orders import Order
from strading.db.models.referrals import Referral, ReferralMilestone, ReferralMilestoneClaim
from strading.ops.outbox import enqueue_event

MilestoneStatus = Literal["LOCKED", "CLAIMABLE", "CLAIMED"]
NOTE: Final = "Resale-capacity credit only: not cash, not withdrawable."  # owner wording, D-124
_CLAIM = text(
    "SELECT o_claim_public_id, o_amount_paise, o_completed, o_adjustment_public_id "
    "FROM ledger.claim_referral_milestone(:user_id, :code, :actor)"
)


class MilestoneOut(StrictModel):
    code: str
    required_referrals: int
    reward: MoneyOut
    completed_referrals: int
    status: MilestoneStatus


class MilestonesOut(StrictModel):
    completed_referrals: int
    milestones: list[MilestoneOut]
    note: str = NOTE


class MilestoneClaimOut(StrictModel):
    code: str
    claim_id: str
    reward: MoneyOut
    status: Literal["CLAIMED"] = "CLAIMED"
    note: str = NOTE


async def completed_referrals(session: AsyncSession, user_id: uuid.UUID) -> int:
    """Direct referrals with at least one ``COMPLETED`` purchase (each referral counts once)."""
    value = (
        await session.execute(
            select(func.count())
            .select_from(Referral)
            .where(
                Referral.referrer_user_id == user_id,
                exists().where(
                    Order.buyer_user_id == Referral.referred_user_id,
                    Order.status == "COMPLETED",
                ),
            )
        )
    ).scalar_one()
    return int(value)


async def milestones_view(session: AsyncSession, auth: AuthContext) -> MilestonesOut:
    completed = await completed_referrals(session, auth.user_id)
    claimed = set(
        (
            await session.execute(
                select(ReferralMilestoneClaim.milestone_code).where(
                    ReferralMilestoneClaim.user_id == auth.user_id
                )
            )
        ).scalars()
    )
    boxes = (
        await session.execute(
            select(ReferralMilestone).order_by(ReferralMilestone.required_referrals)
        )
    ).scalars()
    items = []
    for box in boxes:
        status: MilestoneStatus = (
            "CLAIMED"
            if box.code in claimed
            else ("CLAIMABLE" if completed >= box.required_referrals else "LOCKED")
        )
        items.append(
            MilestoneOut(
                code=box.code,
                required_referrals=box.required_referrals,
                reward=money_out(box.amount_paise),
                completed_referrals=min(completed, box.required_referrals),
                status=status,
            )
        )
    return MilestonesOut(completed_referrals=completed, milestones=items)


async def claim(session: AsyncSession, auth: AuthContext, code: str) -> MilestoneClaimOut:
    code = code.strip().upper()
    box = (
        await session.execute(select(ReferralMilestone).where(ReferralMilestone.code == code))
    ).scalar_one_or_none()
    if box is None:
        raise AppError(ErrorCode.NOT_FOUND)
    row = (
        await session.execute(
            _CLAIM,
            {"user_id": auth.user_id, "code": code, "actor": auth.user_public_id},
        )
    ).one_or_none()
    if row is None:
        await _refusal(session, auth, box)
    claim_public_id, amount, completed, adjustment = row  # type: ignore[misc]
    await record_audit(
        session,
        actor=Actor("USER", auth.user_public_id),
        action="referral.milestone_claimed",
        resource_type="referral_milestone_claim",
        resource_id=claim_public_id,
        after={
            "milestone": code,
            "amount_paise": amount,
            "completed_referrals": completed,
            "capacity_adjustment": adjustment,
        },
    )
    await enqueue_event(
        session,
        aggregate_type="user",
        aggregate_id=auth.user_public_id,
        event_type="referral.milestone_claimed",
        payload={"milestone": code, "claim_id": claim_public_id},
    )
    return MilestoneClaimOut(code=code, claim_id=claim_public_id, reward=money_out(amount))


async def _refusal(session: AsyncSession, auth: AuthContext, box: ReferralMilestone) -> None:
    """Why nothing was claimed (the function decides; this only names the reason)."""
    already = (
        await session.execute(
            select(ReferralMilestoneClaim.id).where(
                ReferralMilestoneClaim.user_id == auth.user_id,
                ReferralMilestoneClaim.milestone_code == box.code,
            )
        )
    ).first()
    if already is not None:
        raise AppError(ErrorCode.CONFLICT_STATE, "This box was already claimed.")
    status = (
        await session.execute(select(User.status).where(User.id == auth.user_id))
    ).scalar_one()
    if status != "ACTIVE":
        raise AppError(ErrorCode.ACCOUNT_RESTRICTED)
    raise AppError(
        ErrorCode.CONFLICT_STATE,
        f"This box opens at {box.required_referrals} direct referrals with a completed purchase.",
    )
