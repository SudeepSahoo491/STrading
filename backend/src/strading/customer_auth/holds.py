"""The recovery hold (owner decision Q-072).

A website password recovered with an SMS code alone proves only that the caller holds the phone
number today; numbers are sometimes reassigned. So every recovery starts a hold, recorded in the
append-only ``core.account_recovery_holds``, and while it lasts the account's high-risk controls
(its payment destinations: adding, removing, re-activating or re-assigning one) refuse to change.
The hold ends by time only; nothing shortens or deletes it.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from strading.core.errors import AppError, ErrorCode
from strading.db.models.customer_auth import AccountRecoveryHold

HOLD_MESSAGE = (
    "For your safety, payment destinations can't be changed for a few days after a password "
    "reset. Please try again later, or contact Customer Care."
)


async def lock_account_for_hold(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Lock the account so a recovery that starts a hold and a destination change that
    checks for one are serialised: whichever commits first, the other sees its result (F1 of the
    2026-11-16 review). The lock is released with the caller's transaction."""
    # A transaction-scoped advisory lock: the consumer role has no UPDATE right on core.users
    # (status changes go through a SECURITY DEFINER function), so a row lock is not available.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:uid, 0))"), {"uid": str(user_id)}
    )


async def recovery_hold_until(
    session: AsyncSession, user_id: uuid.UUID, now: datetime
) -> datetime | None:
    """The end of the account's longest running recovery hold, or ``None`` when there is none.
    Takes the account lock first, so the answer can't be overtaken by a recovery that is
    committing at the same moment."""
    await lock_account_for_hold(session, user_id)
    until: datetime | None = (
        await session.execute(
            select(func.max(AccountRecoveryHold.hold_until)).where(
                AccountRecoveryHold.user_id == user_id, AccountRecoveryHold.hold_until > now
            )
        )
    ).scalar_one_or_none()
    return until


async def refuse_during_recovery_hold(
    session: AsyncSession, user_id: uuid.UUID, now: datetime
) -> None:
    if await recovery_hold_until(session, user_id, now) is not None:
        raise AppError(ErrorCode.CONFLICT_STATE, HOLD_MESSAGE)
