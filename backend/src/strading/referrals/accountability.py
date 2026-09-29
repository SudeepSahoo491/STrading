"""The durable referral data that referral accountability needs (PDF §0A, §21A; owner decision
D-069 item 5; D-024 approved). **P7 stores; P8 evaluates; P10 decides.**

The PDF rules (evaluated in P8, which adds ``core.user_status_events`` and the cases):

* any **10 distinct** direct referrals blocked or frozen, in any order → an admin freeze case
  for the referrer; the link and the referrer account then follow the admin process;
* the first 4 referrals (#1–#4) blocked → the same condition (§21A);
* **3** referred users banned in the recorded sequence → a red-flag accountability event.

Every direct referral keeps its serial number under its referrer forever (``referrals`` is
append-only and immutable), so these functions give P8 the exact sequence it needs. Blocking a
code is an audited admin decision (P10), never automatic.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.db.models.identity import User
from strading.db.models.referrals import Referral, ReferralCode
from strading.ops.outbox import enqueue_event


@dataclass(frozen=True, slots=True)
class DirectReferral:
    sequence_no: int
    referred_user_id: uuid.UUID
    referred_status: str
    recorded_at: datetime


async def direct_referrals(
    session: AsyncSession, referrer_user_id: uuid.UUID
) -> list[DirectReferral]:
    """Every direct referral of ``referrer_user_id`` in serial order, with the referred
    account's current status (the P8 evaluator's input)."""
    rows = await session.execute(
        select(Referral.sequence_no, Referral.referred_user_id, User.status, Referral.created_at)
        .join(User, User.id == Referral.referred_user_id)
        .where(Referral.referrer_user_id == referrer_user_id)
        .order_by(Referral.sequence_no)
    )
    return [DirectReferral(*row) for row in rows]


async def referrer_of(session: AsyncSession, user_id: uuid.UUID) -> uuid.UUID | None:
    """The one referrer of ``user_id`` (P8 re-evaluates this referrer when the user's status
    changes)."""
    value: uuid.UUID | None = (
        await session.execute(
            select(Referral.referrer_user_id).where(Referral.referred_user_id == user_id)
        )
    ).scalar_one_or_none()
    return value


async def set_code_status(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    status: Literal["ACTIVE", "BLOCKED"],
    actor: Actor,
    reason: str,
) -> bool:
    """Block or unblock a referrer's link (§0A "blocked through admin"; P10 calls this with
    the deciding staff actor). Runs on the admin database role. Returns whether it changed."""
    if not reason.strip():
        raise ValueError("A referral-link decision needs a reason.")
    code = (
        await session.execute(
            update(ReferralCode)
            .where(ReferralCode.user_id == user_id, ReferralCode.status != status)
            .values(status=status, updated_at=func.now())
            .returning(ReferralCode.code)
        )
    ).scalar_one_or_none()
    if code is None:
        return False
    await record_audit(
        session,
        actor=actor,
        action="referral.link_blocked" if status == "BLOCKED" else "referral.link_unblocked",
        resource_type="referral_code",
        resource_id=code,
        after={"status": status},
        reason=reason,
    )
    await enqueue_event(
        session,
        aggregate_type="referral_code",
        aggregate_id=code,
        event_type="referral.link_status_changed",
        payload={"status": status},
    )
    return True
