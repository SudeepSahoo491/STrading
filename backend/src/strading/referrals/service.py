"""The TEAM tab and referral read APIs (PDF §19, §29; D-069, D-072).

Every query is scoped to the caller as referrer in SQL. Level A is the caller's direct
referrals (full username, eligible-purchase count, own commission). Level B is derived by a
query from the referrals of the caller's referrals and exposes masked usernames and a count
only. No phone number, and no Level-B amount or commission, is ever selected.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Final

from pydantic import ValidationError
from sqlalchemy import ColumnElement, Select, and_, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from strading.auth.context import AuthContext
from strading.core.calendar import market_day_start
from strading.core.config import Settings
from strading.core.envelope import money_out
from strading.core.masking import mask_username
from strading.core.pagination import cursor_datetime, cursor_int, encode_cursor, invalid_cursor
from strading.db.engine import Database
from strading.db.models.identity import User
from strading.db.models.referrals import Referral, ReferralCommission, ReferralCommissionEvent
from strading.db.views import commission_statuses
from strading.referrals.codes import get_or_create_code, share_link
from strading.referrals.commissions import COMMISSION_POLICY_KEY, CommissionPolicy
from strading.referrals.milestones import MilestonesOut, milestones_view
from strading.referrals.views import (
    CommissionListOut,
    CommissionOut,
    LevelAItemOut,
    LevelAListOut,
    LevelBItemOut,
    LevelBListOut,
    ReferralCodeOut,
    ReferralDashboardOut,
    TeamOut,
)
from strading.runtime_config.service import get_current_policy

_LEVEL_A: Final = "level_a"
_LEVEL_B: Final = "level_b"
_HISTORY: Final = "commissions"


def _uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise invalid_cursor() from None


def _status_sum(status: str) -> ColumnElement[int]:
    return func.coalesce(
        func.sum(ReferralCommission.commission_amount_paise).filter(
            commission_statuses.c.status == status
        ),
        0,
    )


class ReferralService:
    def __init__(self, db: Database, settings: Settings) -> None:
        self._db = db
        self._settings = settings

    async def code(self, auth: AuthContext) -> ReferralCodeOut:
        async with self._db.transaction() as session:
            view = await get_or_create_code(session, auth.user_id)
        return ReferralCodeOut(
            code=view.code,
            share_link=share_link(self._settings.referral_link_base_url, view.code)
            if view.status == "ACTIVE"
            else None,
            status=view.status,  # type: ignore[arg-type]
        )

    async def team(self, auth: AuthContext) -> TeamOut:
        return TeamOut(referral=await self.code(auth), dashboard=await self.dashboard(auth))

    async def milestones(self, auth: AuthContext) -> MilestonesOut:
        """My Tab's referral milestone boxes (owner, D-080 item 8)."""
        async with self._db.transaction() as session:
            return await milestones_view(session, auth)

    async def dashboard(self, auth: AuthContext) -> ReferralDashboardOut:
        async with self._db.transaction() as session:
            referred = aliased(User)
            counts = (
                await session.execute(
                    select(
                        func.count(),
                        func.count().filter(referred.status == "ACTIVE"),
                    )
                    .select_from(Referral)
                    .join(referred, referred.id == Referral.referred_user_id)
                    .where(Referral.referrer_user_id == auth.user_id)
                )
            ).one()
            confirmed_today = (
                select(ReferralCommissionEvent.commission_id)
                .where(
                    ReferralCommissionEvent.to_status == "CONFIRMED",
                    ReferralCommissionEvent.created_at >= market_day_start(),
                )
                .scalar_subquery()
            )
            eligible = commission_statuses.c.status.in_(("PENDING", "CONFIRMED"))
            money = (
                await session.execute(
                    select(
                        func.count().filter(eligible),
                        func.coalesce(
                            func.sum(ReferralCommission.gross_transaction_value_paise).filter(
                                eligible
                            ),
                            0,
                        ),
                        func.coalesce(
                            func.sum(ReferralCommission.commission_amount_paise).filter(
                                and_(
                                    commission_statuses.c.status == "CONFIRMED",
                                    ReferralCommission.id.in_(confirmed_today),
                                )
                            ),
                            0,
                        ),
                        _status_sum("CONFIRMED"),
                        _status_sum("PENDING"),
                        _status_sum("REVERSED"),
                    )
                    .select_from(ReferralCommission)
                    .join(
                        commission_statuses,
                        commission_statuses.c.commission_id == ReferralCommission.id,
                    )
                    .where(ReferralCommission.referrer_user_id == auth.user_id)
                )
            ).one()
            rate_bps = await _commission_rate_bps(session)
        transactions, volume, today, total, pending, reversed_ = money
        return ReferralDashboardOut(
            total_direct_referrals=counts[0],
            active_direct_referrals=counts[1],
            level_a_transactions=transactions,
            eligible_volume=money_out(int(volume)),
            commission_earned_today=money_out(int(today)),
            commission_earned_total=money_out(int(total)),
            commission_pending=money_out(int(pending)),
            commission_reversed=money_out(int(reversed_)),
            commission_rate_bps=rate_bps,
        )

    async def level_a(self, auth: AuthContext, *, cursor: str | None, limit: int) -> LevelAListOut:
        eligible_count = (
            select(func.count())
            .select_from(ReferralCommission)
            .join(commission_statuses, commission_statuses.c.commission_id == ReferralCommission.id)
            .where(
                ReferralCommission.referral_id == Referral.id,
                commission_statuses.c.status.in_(("PENDING", "CONFIRMED")),
            )
            .scalar_subquery()
        )
        earned = (
            select(func.coalesce(func.sum(ReferralCommission.commission_amount_paise), 0))
            .join(commission_statuses, commission_statuses.c.commission_id == ReferralCommission.id)
            .where(
                ReferralCommission.referral_id == Referral.id,
                commission_statuses.c.status == "CONFIRMED",
            )
            .scalar_subquery()
        )
        statement = (
            select(
                Referral.id,
                Referral.sequence_no,
                Referral.created_at,
                User.username,
                eligible_count,
                earned,
            )
            .join(User, User.id == Referral.referred_user_id)
            .where(Referral.referrer_user_id == auth.user_id)
            .order_by(Referral.sequence_no)
            .limit(limit + 1)
        )
        if cursor is not None:
            after, _ = cursor_int(cursor, _LEVEL_A)
            statement = statement.where(Referral.sequence_no > after)
        async with self._db.transaction() as session:
            rows = (await session.execute(statement)).all()
        page = rows[:limit]
        return LevelAListOut(
            items=[
                LevelAItemOut(
                    username=row.username,
                    sequence_no=row.sequence_no,
                    joined_at=row.created_at,
                    eligible_purchase_count=int(row[4]),
                    commission_earned=money_out(int(row[5])),
                )
                for row in page
            ],
            next_cursor=encode_cursor(_LEVEL_A, page[-1].sequence_no, page[-1].id)
            if len(rows) > limit
            else None,
        )

    def _level_b(self, auth: AuthContext) -> Select[uuid.UUID, datetime, str]:
        level_a = aliased(Referral)
        level_b = aliased(Referral)
        return (
            select(level_b.id, level_b.created_at, User.username)
            .select_from(level_a)
            .join(level_b, level_b.referrer_user_id == level_a.referred_user_id)
            .join(User, User.id == level_b.referred_user_id)
            .where(level_a.referrer_user_id == auth.user_id)
        )

    async def level_b(self, auth: AuthContext, *, cursor: str | None, limit: int) -> LevelBListOut:
        base = self._level_b(auth).subquery()
        statement = (
            select(base.c.id, base.c.created_at, base.c.username)
            .order_by(base.c.created_at, base.c.id)
            .limit(limit + 1)
        )
        if cursor is not None:
            at, row_id = cursor_datetime(cursor, _LEVEL_B)
            statement = statement.where(
                tuple_(base.c.created_at, base.c.id) > tuple_(at, _uuid(row_id))
            )
        async with self._db.transaction() as session:
            total = int(
                (await session.execute(select(func.count()).select_from(base))).scalar_one()
            )
            rows = (await session.execute(statement)).all()
        page = rows[:limit]
        return LevelBListOut(
            items=[LevelBItemOut(masked_username=mask_username(row.username)) for row in page],
            total_count=total,
            next_cursor=encode_cursor(_LEVEL_B, page[-1].created_at, page[-1].id)
            if len(rows) > limit
            else None,
        )

    async def commission_history(
        self, auth: AuthContext, *, cursor: str | None, limit: int
    ) -> CommissionListOut:
        statement = (
            select(
                ReferralCommission.id,
                ReferralCommission.public_id,
                ReferralCommission.commission_amount_paise,
                ReferralCommission.commission_rate_bps,
                ReferralCommission.created_at,
                ReferralCommission.confirm_after,
                commission_statuses.c.status,
                commission_statuses.c.status_at,
                User.username,
            )
            .join(commission_statuses, commission_statuses.c.commission_id == ReferralCommission.id)
            .join(User, User.id == ReferralCommission.referred_user_id)
            .where(ReferralCommission.referrer_user_id == auth.user_id)
            .order_by(ReferralCommission.created_at.desc(), ReferralCommission.id.desc())
            .limit(limit + 1)
        )
        if cursor is not None:
            at, row_id = cursor_datetime(cursor, _HISTORY)
            statement = statement.where(
                tuple_(ReferralCommission.created_at, ReferralCommission.id)
                < tuple_(at, _uuid(row_id))
            )
        async with self._db.transaction() as session:
            rows = (await session.execute(statement)).all()
        page = rows[:limit]
        return CommissionListOut(
            items=[
                CommissionOut(
                    commission_id=row.public_id,
                    referred_username=row.username,
                    amount=money_out(row.commission_amount_paise),
                    rate_bps=row.commission_rate_bps,
                    status=row.status,
                    created_at=row.created_at,
                    confirm_after=row.confirm_after,
                    status_at=row.status_at,
                )
                for row in page
            ],
            next_cursor=encode_cursor(_HISTORY, page[-1].created_at, page[-1].id)
            if len(rows) > limit
            else None,
        )


async def _commission_rate_bps(session: AsyncSession) -> int | None:
    """The published Level A commission rate (change request #15), or ``None`` without one."""
    current = await get_current_policy(session, COMMISSION_POLICY_KEY)
    if current is None:
        return None
    try:
        return CommissionPolicy.model_validate(current[1]).rate_bps
    except ValidationError:
        return None
