"""Referral commissions (PDF §20, §21; owner decisions D-065 item 1, D-069, D-080 item 5).

* **Created and credited in the §56 finalization transaction** of a ``COMPLETED`` order whose
  buyer has a recorded referrer: exactly ``floor(order amount × 0.5 %)`` (D-053), with the
  policy version. The owner removed the 7-day waiting period (D-080 item 5, superseding D-064
  item 6 row 3): the commission is ``CONFIRMED`` at once and the referrer's capacity credit
  (``REFERRAL_COMMISSION``, D-065) is written in the same transaction. The status history still
  starts with ``PENDING`` (the P7 event model), followed immediately by ``CONFIRMED``. The order
  amount is the whole external payment: there is no reward-credit payment (D-065) and no fee
  (D-057). **One level only**: the buyer's own referrer, never the referrer's referrer;
  ``UNIQUE(source_order_id)`` makes a second commission impossible.
* **Cancel and reverse hooks** for refunds and staff decisions (P9, P10): a confirmed
  commission is ``REVERSED`` together with its capacity credit (a ``PENDING`` one left from
  before D-080 is ``CANCELLED``). The commission row is never changed; every step is a new
  event row.

Commissions are rewards, never cash: no withdrawal, no transfer, no wallet (§22). A missing
or malformed ``referrals.commission`` policy fails closed.
"""

from __future__ import annotations

import uuid
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.core.ids import uuid7
from strading.db.models.orders import Order
from strading.db.models.referrals import Referral, ReferralCommission, ReferralCommissionEvent
from strading.db.public_ids import insert_with_public_id
from strading.db.views import commission_statuses
from strading.domain.money import referral_commission_paise
from strading.listings import capacity
from strading.ops.outbox import enqueue_event
from strading.orders.policies import required

COMMISSION_POLICY_KEY: Final = "referrals.commission"
CommissionStatus = Literal["PENDING", "CONFIRMED", "CANCELLED", "REVERSED"]


class CommissionPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rate_bps: int = Field(strict=True, ge=1, le=10_000)
    max_levels: Literal[1]  # PDF §19: one level only; any other value is refused


async def _lock(session: AsyncSession, commission_id: uuid.UUID) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"commission:{commission_id}"},
    )


async def commission_status(session: AsyncSession, commission_id: uuid.UUID) -> str | None:
    """The derived status (the latest event, D-074)."""
    value: str | None = (
        await session.execute(
            select(commission_statuses.c.status).where(
                commission_statuses.c.commission_id == commission_id
            )
        )
    ).scalar_one_or_none()
    return value


async def _event(
    session: AsyncSession,
    commission_id: uuid.UUID,
    to_status: CommissionStatus,
    *,
    reason: str,
    actor: Actor,
) -> None:
    await session.execute(
        pg_insert(ReferralCommissionEvent).values(
            id=uuid7(),
            commission_id=commission_id,
            to_status=to_status,
            reason=reason[:64],
            actor=(actor.actor_id or actor.actor_type)[:64],
        )
    )


async def create_for_completed_order(
    session: AsyncSession, order: Order, *, actor: Actor
) -> str | None:
    """Record and credit the commission for ``order`` (called only by finalization, §56).
    Returns its public ID, or ``None`` when the buyer has no referrer."""
    referral = (
        await session.execute(
            select(Referral.id, Referral.referrer_user_id).where(
                Referral.referred_user_id == order.buyer_user_id
            )
        )
    ).one_or_none()
    if referral is None:
        return None
    policy = await required(session, COMMISSION_POLICY_KEY, CommissionPolicy)
    amount = referral_commission_paise(order.amount_paise, rate_bps=policy.value.rate_bps)
    if amount <= 0:
        return None
    commission_id = uuid7()
    public_id = await insert_with_public_id(
        session,
        "COM",
        lambda pid: pg_insert(ReferralCommission).values(
            id=commission_id,
            public_id=pid,
            referral_id=referral.id,
            referrer_user_id=referral.referrer_user_id,
            referred_user_id=order.buyer_user_id,
            source_order_id=order.id,
            gross_transaction_value_paise=order.amount_paise,
            commission_rate_bps=policy.value.rate_bps,
            commission_amount_paise=amount,
            commission_policy_version=policy.version,
            confirm_after=func.now(),  # credited at once (D-080 item 5)
        ),
        constraint="uq_referral_commissions_public_id",
    )
    await _event(session, commission_id, "PENDING", reason="PURCHASE_COMPLETED", actor=actor)
    await _event(session, commission_id, "CONFIRMED", reason="PURCHASE_COMPLETED", actor=actor)
    # D-065: a confirmed commission raises the referrer's resale capacity, once.
    await capacity.credit_capacity(
        session,
        user_id=referral.referrer_user_id,
        source="REFERRAL_COMMISSION",
        source_ref=commission_id,
        amount_paise=amount,
        reason=f"Referral commission {public_id}",
    )
    await record_audit(
        session,
        actor=actor,
        action="referral.commission_confirmed",
        resource_type="referral_commission",
        resource_id=public_id,
        after={
            "order_id": order.public_id,
            "gross_paise": order.amount_paise,
            "rate_bps": policy.value.rate_bps,
            "amount_paise": amount,
            "policy_version": policy.version,
        },
    )
    await enqueue_event(
        session,
        aggregate_type="referral_commission",
        aggregate_id=public_id,
        event_type="referral.commission_confirmed",
        payload={"commission_id": public_id, "amount_paise": amount},
    )
    return public_id


# ---- cancel and reverse (hooks for P9 refunds and P10 staff decisions) ---------------------
async def _for_order(session: AsyncSession, order_id: uuid.UUID) -> ReferralCommission | None:
    return (
        await session.execute(
            select(ReferralCommission).where(ReferralCommission.source_order_id == order_id)
        )
    ).scalar_one_or_none()


async def cancel_or_reverse_for_order(
    session: AsyncSession, *, order_id: uuid.UUID, reason: str, actor: Actor
) -> CommissionStatus | None:
    """End the commission of an order that is refunded or found fraudulent (§20, §21): a
    pending one is ``CANCELLED`` (it never counted), a confirmed one is ``REVERSED`` with a
    compensating capacity entry. Returns the new status, or ``None`` when there is nothing to
    do (no commission, or already ended). Never edits the commission row."""
    if not reason.strip():
        raise ValueError("A cancellation or reversal needs a reason.")
    commission = await _for_order(session, order_id)
    if commission is None:
        return None
    await _lock(session, commission.id)
    status = await commission_status(session, commission.id)
    if status == "PENDING":
        await _event(session, commission.id, "CANCELLED", reason=reason, actor=actor)
        new_status: CommissionStatus = "CANCELLED"
    elif status == "CONFIRMED":
        await _event(session, commission.id, "REVERSED", reason=reason, actor=actor)
        await capacity.reverse_capacity_credit(
            session, source="REFERRAL_COMMISSION", source_ref=commission.id, reason=reason
        )
        new_status = "REVERSED"
    else:
        return None
    await record_audit(
        session,
        actor=actor,
        action=f"referral.commission_{new_status.lower()}",
        resource_type="referral_commission",
        resource_id=commission.public_id,
        before={"status": status},
        after={"status": new_status},
        reason=reason,
    )
    await enqueue_event(
        session,
        aggregate_type="referral_commission",
        aggregate_id=commission.public_id,
        event_type=f"referral.commission_{new_status.lower()}",
        payload={"commission_id": commission.public_id},
    )
    return new_status
