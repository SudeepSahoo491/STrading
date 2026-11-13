"""The reversals a staff member chooses when a refund case is resolved (PDF §38, §64; owner
decisions D-078: "Admin decides per case"; engineering specifics D-079).

Each chosen reversal is one ``ledger.adjustments`` record plus a new entry in its own ledger; no
existing row is ever changed except the status projections the earlier phases already move
(licence and owned-item status, settlement status). At most one reversal of each kind per party
and refund case (a unique index), so a replay adds nothing.

Kinds (reversals apply only to a ``COMPLETED`` order, whose records exist):

* ``LICENCE`` (buyer): the licence from this order is ``REVOKED`` and its Owned Thing access
  revoked. Refused if the licence was already transferred or is locked in a resale order; a
  listing of it waiting for or on sale is held first (the ``BLOCKING_CASES`` control).
* ``PURCHASE_REWARD`` (buyer): the whole reward (a ``REVERSAL`` entry) or part of it (an
  ``ADJUSTMENT`` entry); at most once per order.
* ``REFERRAL_COMMISSION`` (referrer): the whole commission, through the P7 interface
  (a pending one is cancelled, a confirmed one reversed with its capacity credit).
* ``BUYER_CAPACITY`` / ``SELLER_CAPACITY``: a signed staff capacity adjustment (partial allowed).
* ``SELLER_SALE_REWARD`` (seller): the ₹5 sale reward and its capacity credit, in full.
* ``SELLER_SETTLEMENT`` (seller): the seller's entitlement for this order is reduced by the
  amount (partial allowed); in full, the settlement becomes ``REVERSED``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Final, Literal

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.adjustments.capacity import write_capacity_adjustment
from strading.adjustments.ledger import record_adjustment
from strading.audit.writer import record_audit
from strading.auth.staff import StaffPrincipal
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import new_public_id, uuid7
from strading.db.models.capacity import CapacityLot
from strading.db.models.evidence import OwnedItem
from strading.db.models.licences import License, LicenseStatusEvent
from strading.db.models.listings import Listing
from strading.db.models.orders import Order
from strading.db.models.referrals import ReferralCommission
from strading.db.models.refunds import Adjustment, RefundCase
from strading.db.models.rewards import RewardLedgerEntry, Settlement
from strading.listings import capacity, lifecycle
from strading.orders.transitions import set_settlement
from strading.referrals.commissions import cancel_or_reverse_for_order

ReversalKind = Literal[
    "LICENCE",
    "PURCHASE_REWARD",
    "REFERRAL_COMMISSION",
    "BUYER_CAPACITY",
    "SELLER_CAPACITY",
    "SELLER_SALE_REWARD",
    "SELLER_SETTLEMENT",
]
WHOLE_ONLY: Final = frozenset({"LICENCE", "REFERRAL_COMMISSION", "SELLER_SALE_REWARD"})
POSITIVE_AMOUNT: Final = frozenset({"PURCHASE_REWARD", "SELLER_SETTLEMENT"})
SIGNED_AMOUNT: Final = frozenset({"BUYER_CAPACITY", "SELLER_CAPACITY"})
CONTROL_SOURCE: Final = "P9_REFUND_CASE"
_BIGINT_MAX: Final = 9_223_372_036_854_775_807


@dataclass(frozen=True, slots=True)
class Reversal:
    kind: ReversalKind
    amount_paise: int | None = None

    def as_json(self) -> dict[str, object]:
        return {"kind": self.kind, "amount_paise": self.amount_paise}


def validate(items: list[Reversal], order: Order) -> int:
    """Shape checks; returns the largest money value involved."""
    if len({item.kind for item in items}) != len(items):
        raise AppError(ErrorCode.VALIDATION_ERROR, "Each reversal kind may appear once.")
    if items and order.status != "COMPLETED":
        raise AppError(ErrorCode.CONFLICT_STATE, "Only a completed order has records to reverse.")
    largest = 0
    for item in items:
        amount = item.amount_paise
        if item.kind in WHOLE_ONLY:
            if amount is not None:
                raise AppError(ErrorCode.VALIDATION_ERROR, f"{item.kind} is reversed in full.")
            continue
        if amount is None or abs(amount) > _BIGINT_MAX or amount == 0:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"{item.kind} needs an amount.")
        if item.kind in POSITIVE_AMOUNT and amount < 0:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"{item.kind} takes a positive amount.")
        largest = max(largest, abs(amount))
    return largest


@dataclass(frozen=True, slots=True)
class _Context:
    staff: StaffPrincipal
    case: RefundCase
    order: Order
    reason: str


async def _already(session: AsyncSession, ctx: _Context, kind: str, user_id: uuid.UUID) -> None:
    existing = (
        await session.execute(
            select(Adjustment.id).where(
                Adjustment.refund_case_id == ctx.case.id,
                Adjustment.adjustment_type == kind,
                Adjustment.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise AppError(ErrorCode.CONFLICT_STATE, "This reversal was already applied.")


async def _licence(session: AsyncSession, ctx: _Context) -> str:
    await _already(session, ctx, "LICENCE_REVOCATION", ctx.order.buyer_user_id)
    licence = (
        await session.execute(
            select(License).where(License.original_order_id == ctx.order.id).with_for_update()
        )
    ).scalar_one_or_none()
    if licence is None or licence.status != "ACTIVE":
        raise AppError(
            ErrorCode.CONFLICT_STATE,
            "The licence is no longer active (for example it was resold); it cannot be revoked.",
        )
    listings = (
        await session.execute(
            select(Listing.id, Listing.status).where(
                Listing.source_license_id == licence.id,
                Listing.status.in_(("PENDING_CONTROLS", "PUBLISHED", "LOCKED")),
            )
        )
    ).all()
    if any(row.status == "LOCKED" for row in listings):
        raise AppError(ErrorCode.CONFLICT_STATE, "A resale order holds this licence right now.")
    for row in listings:
        await lifecycle.record_control_results(
            session,
            listing_id=row.id,
            results=[("BLOCKING_CASES", "FAILED", CONTROL_SOURCE)],
            actor=ctx.staff.actor,
        )
    await session.execute(
        update(License)
        .where(License.id == licence.id)
        .values(status="REVOKED", updated_at=func.now())
    )
    await session.execute(
        pg_insert(LicenseStatusEvent).values(
            id=uuid7(),
            license_id=licence.id,
            from_status="ACTIVE",
            to_status="REVOKED",
            reason="REFUND_REVERSAL",
            actor=ctx.staff.staff_id,
            order_id=ctx.order.id,
        )
    )
    await session.execute(
        update(OwnedItem)
        .where(OwnedItem.license_id == licence.id, OwnedItem.access_status == "ACTIVE")
        .values(access_status="REVOKED", revoked_at=func.now(), updated_at=func.now())
    )
    record = await record_adjustment(
        session,
        user_id=ctx.order.buyer_user_id,
        adjustment_type="LICENCE_REVOCATION",
        amount_paise=None,
        case_ref=ctx.case.public_id,
        reason=ctx.reason,
        staff_id=ctx.staff.staff_id,
        old={"licence_status": "ACTIVE", "owned_item_access": "ACTIVE"},
        new={"licence_status": "REVOKED", "owned_item_access": "REVOKED"},
        refund_case_id=ctx.case.id,
        order_id=ctx.order.id,
        target_table="core.licenses",
        target_ref=licence.id,
    )
    await record_audit(
        session,
        actor=ctx.staff.actor,
        action="licence.revoked",
        resource_type="licence",
        resource_id=licence.public_id,
        before={"status": "ACTIVE"},
        after={"status": "REVOKED", "refund_case": ctx.case.public_id, "owned_item": "REVOKED"},
        reason=ctx.reason,
    )
    return record


async def _reward(
    session: AsyncSession, ctx: _Context, *, entry_type: str, user_id: uuid.UUID, amount: int | None
) -> str:
    await _already(session, ctx, "REWARD_ADJUSTMENT", user_id)
    original = (
        await session.execute(
            select(RewardLedgerEntry).where(
                RewardLedgerEntry.source_order_id == ctx.order.id,
                RewardLedgerEntry.entry_type == entry_type,
                RewardLedgerEntry.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if original is None:
        raise AppError(ErrorCode.CONFLICT_STATE, "There is no reward to reverse for this order.")
    earlier = (
        await session.execute(
            select(func.count()).where(
                RewardLedgerEntry.user_id == user_id,
                RewardLedgerEntry.source_order_id == ctx.order.id,
                RewardLedgerEntry.entry_type.in_(("REVERSAL", "ADJUSTMENT")),
            )
        )
    ).scalar_one()
    if earlier:
        raise AppError(ErrorCode.CONFLICT_STATE, "This reward was already reversed or adjusted.")
    value = original.amount_paise if amount is None else amount
    if value > original.amount_paise:
        raise AppError(ErrorCode.VALIDATION_ERROR, "A reward reversal cannot exceed the reward.")
    whole = value == original.amount_paise
    entry_id = uuid7()
    await session.execute(
        pg_insert(RewardLedgerEntry).values(
            id=entry_id,
            public_id=new_public_id("RWD"),
            user_id=user_id,
            source_type="REVERSAL" if whole else "ADJUSTMENT",
            source_order_id=ctx.order.id,
            entry_type="REVERSAL" if whole else "ADJUSTMENT",
            amount_paise=-value,
            status="CONFIRMED",
            reason=f"Refund case {ctx.case.public_id}",
            reversal_of=original.id if whole else None,
        )
    )
    return await record_adjustment(
        session,
        user_id=user_id,
        adjustment_type="REWARD_ADJUSTMENT",
        amount_paise=-value,
        case_ref=ctx.case.public_id,
        reason=ctx.reason,
        staff_id=ctx.staff.staff_id,
        old={"reward_paise": original.amount_paise},
        new={"reward_paise": original.amount_paise - value},
        refund_case_id=ctx.case.id,
        order_id=ctx.order.id,
        target_table="ledger.reward_ledger",
        target_ref=entry_id,
    )


async def _commission(session: AsyncSession, ctx: _Context) -> str:
    commission = (
        await session.execute(
            select(ReferralCommission).where(ReferralCommission.source_order_id == ctx.order.id)
        )
    ).scalar_one_or_none()
    if commission is None:
        raise AppError(ErrorCode.CONFLICT_STATE, "This order has no referral commission.")
    await _already(session, ctx, "COMMISSION_ADJUSTMENT", commission.referrer_user_id)
    status = await cancel_or_reverse_for_order(
        session,
        order_id=ctx.order.id,
        reason=f"Refund case {ctx.case.public_id}",
        actor=ctx.staff.actor,
    )
    if status is None:
        raise AppError(
            ErrorCode.CONFLICT_STATE, "The commission was already cancelled or reversed."
        )
    return await record_adjustment(
        session,
        user_id=commission.referrer_user_id,
        adjustment_type="COMMISSION_ADJUSTMENT",
        amount_paise=-commission.commission_amount_paise,
        case_ref=ctx.case.public_id,
        reason=ctx.reason,
        staff_id=ctx.staff.staff_id,
        old={"commission_paise": commission.commission_amount_paise},
        new={"commission_paise": 0, "status": status},
        refund_case_id=ctx.case.id,
        order_id=ctx.order.id,
        target_table="ledger.referral_commissions",
        target_ref=commission.id,
    )


async def _sale_reward(session: AsyncSession, ctx: _Context) -> str:
    record = await _reward(
        session,
        ctx,
        entry_type="SELLER_EVIDENCE_REWARD",
        user_id=ctx.order.seller_user_id,
        amount=None,
    )
    await capacity.reverse_capacity_credit(
        session,
        source="SELLER_SALE_REWARD",
        source_ref=ctx.order.id,
        reason=f"Refund case {ctx.case.public_id}",
    )
    return record


async def _capacity(
    session: AsyncSession, ctx: _Context, *, user_id: uuid.UUID, amount: int, buyer: bool
) -> str:
    await _already(session, ctx, "RESALE_CAPACITY_ADJUSTMENT", user_id)
    lot_id = None
    if buyer:
        lot_id = (
            await session.execute(
                select(CapacityLot.id).where(
                    CapacityLot.source_order_id == ctx.order.id, CapacityLot.user_id == user_id
                )
            )
        ).scalar_one_or_none()
    change = await write_capacity_adjustment(
        session,
        ctx.staff,
        user_id=user_id,
        amount_paise=amount,
        case_ref=ctx.case.public_id,
        reason=ctx.reason,
        lot_id=lot_id,
        refund_case_id=ctx.case.id,
        order_id=ctx.order.id,
    )
    return change.adjustment_public_id


async def _settlement(session: AsyncSession, ctx: _Context, amount: int) -> str:
    await _already(session, ctx, "SETTLEMENT_ADJUSTMENT", ctx.order.seller_user_id)
    settlement = (
        await session.execute(
            select(Settlement).where(Settlement.order_id == ctx.order.id).with_for_update()
        )
    ).scalar_one()
    if amount > settlement.net_entitlement_paise:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "A settlement adjustment cannot exceed the entitlement."
        )
    record = await record_adjustment(
        session,
        user_id=ctx.order.seller_user_id,
        adjustment_type="SETTLEMENT_ADJUSTMENT",
        amount_paise=-amount,
        case_ref=ctx.case.public_id,
        reason=ctx.reason,
        staff_id=ctx.staff.staff_id,
        old={
            "entitlement_paise": settlement.net_entitlement_paise,
            "settlement_status": settlement.status,
        },
        new={
            "entitlement_paise": settlement.net_entitlement_paise - amount,
            "settlement_status": "REVERSED"
            if amount == settlement.net_entitlement_paise and settlement.status == "COMPLETED"
            else settlement.status,
        },
        refund_case_id=ctx.case.id,
        order_id=ctx.order.id,
        target_table="ledger.settlements",
        target_ref=settlement.id,
    )
    if amount == settlement.net_entitlement_paise and settlement.status == "COMPLETED":
        await set_settlement(
            session,
            ctx.order.id,
            "REVERSED",
            actor=ctx.staff.actor,
            reason="REFUND_REVERSAL",
            case_id=ctx.case.id,
        )
    return record


async def apply(
    session: AsyncSession,
    staff: StaffPrincipal,
    *,
    case: RefundCase,
    order: Order,
    items: list[Reversal],
    reason: str,
) -> list[tuple[str, str]]:
    """Apply the validated reversals. Returns ``(kind, adjustment_id)`` pairs."""
    ctx = _Context(staff, case, order, reason)
    applied: list[tuple[str, str]] = []
    for item in items:
        amount = item.amount_paise
        if item.kind == "LICENCE":
            record = await _licence(session, ctx)
        elif item.kind == "PURCHASE_REWARD":
            record = await _reward(
                session,
                ctx,
                entry_type="PURCHASE_REWARD",
                user_id=order.buyer_user_id,
                amount=amount,
            )
        elif item.kind == "REFERRAL_COMMISSION":
            record = await _commission(session, ctx)
        elif item.kind == "SELLER_SALE_REWARD":
            record = await _sale_reward(session, ctx)
        elif item.kind in SIGNED_AMOUNT:
            buyer = item.kind == "BUYER_CAPACITY"
            record = await _capacity(
                session,
                ctx,
                user_id=order.buyer_user_id if buyer else order.seller_user_id,
                amount=int(amount or 0),
                buyer=buyer,
            )
        else:
            record = await _settlement(session, ctx, int(amount or 0))
        applied.append((item.kind, record))
    return applied
