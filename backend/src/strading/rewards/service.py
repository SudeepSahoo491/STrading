"""Reward totals, reward history and the balance history (PDF §30, §31; D-072, D-070).

Every query is scoped to the caller in SQL. "Today" is the current market day in India
(``core.calendar``). The totals follow C-014 exactly: purchase rewards and confirmed referral
commission, each shown, and their sum labelled as a reward. The balance history keeps §31's
categories apart (BUY, SELL, REWARD, COMMISSION) and never adds them into one balance.
"""

from __future__ import annotations

import uuid
from typing import Any, Final, Literal

from sqlalchemy import ColumnElement, and_, func, literal, or_, select, tuple_, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from strading.auth.context import AuthContext
from strading.core.calendar import market_day_start
from strading.core.envelope import money_out
from strading.core.pagination import cursor_datetime, encode_cursor, invalid_cursor
from strading.db.engine import Database
from strading.db.models.orders import Order
from strading.db.models.products import Product
from strading.db.models.promotions import PromotionGrant, PromotionGrantClaim
from strading.db.models.referrals import ReferralCommission, ReferralCommissionEvent
from strading.db.models.rewards import RewardLedgerEntry
from strading.db.views import commission_statuses, grant_states
from strading.promotions.first_1000 import user_bonus
from strading.rewards.balance_record import RecordCategory, RecordSide, balance_record
from strading.rewards.views import (
    PROMOTION_DESCRIPTION,
    BalanceEventOut,
    BalanceHistoryOut,
    BalanceRecordOut,
    PromotionalBonusOut,
    RewardEntryOut,
    RewardHistoryOut,
    RewardSummaryOut,
    RewardTotalsOut,
)

_HISTORY: Final = "rewards"
_BALANCE: Final = "balance"
_DESCRIPTIONS: Final = {
    "PURCHASE_REWARD": "Purchase reward",
    "SELLER_EVIDENCE_REWARD": "Bonus for successful selling",
    "ADJUSTMENT": "Reward adjustment",
    "REVERSAL": "Reward reversal",
}
BalanceFilter = Literal["ALL", "BUY", "SELL", "REWARD", "COMMISSION"]


def _totals(purchase: int, commission: int) -> RewardTotalsOut:
    return RewardTotalsOut(
        purchase_rewards=money_out(purchase),
        confirmed_referral_commission=money_out(commission),
        total_reward=money_out(purchase + commission),
    )


async def _purchase_rewards(
    session: AsyncSession, user_id: uuid.UUID, since: ColumnElement[Any] | None
) -> int:
    # P9 (D-078): a refund reversal or partial adjustment of a purchase reward counts against it,
    # so the totals never show a reward that was taken back.
    purchased = select(RewardLedgerEntry.source_order_id).where(
        RewardLedgerEntry.user_id == user_id,
        RewardLedgerEntry.entry_type == "PURCHASE_REWARD",
    )
    conditions = [
        RewardLedgerEntry.user_id == user_id,
        or_(
            RewardLedgerEntry.entry_type == "PURCHASE_REWARD",
            and_(
                RewardLedgerEntry.entry_type.in_(("REVERSAL", "ADJUSTMENT")),
                RewardLedgerEntry.source_order_id.in_(purchased),
            ),
        ),
    ]
    if since is not None:
        conditions.append(RewardLedgerEntry.created_at >= since)
    value = (
        await session.execute(
            select(func.coalesce(func.sum(RewardLedgerEntry.amount_paise), 0)).where(*conditions)
        )
    ).scalar_one()
    return int(value)


async def _confirmed_commission(
    session: AsyncSession, user_id: uuid.UUID, since: ColumnElement[Any] | None
) -> int:
    statement = (
        select(func.coalesce(func.sum(ReferralCommission.commission_amount_paise), 0))
        .join(commission_statuses, commission_statuses.c.commission_id == ReferralCommission.id)
        .where(
            ReferralCommission.referrer_user_id == user_id,
            commission_statuses.c.status == "CONFIRMED",
        )
    )
    if since is not None:
        statement = statement.join(
            ReferralCommissionEvent,
            and_(
                ReferralCommissionEvent.commission_id == ReferralCommission.id,
                ReferralCommissionEvent.to_status == "CONFIRMED",
            ),
        ).where(ReferralCommissionEvent.created_at >= since)
    return int((await session.execute(statement)).scalar_one())


class RewardService:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def summary(self, auth: AuthContext) -> RewardSummaryOut:
        async with self._db.transaction() as session:
            today = market_day_start()
            return RewardSummaryOut(
                today=_totals(
                    await _purchase_rewards(session, auth.user_id, today),
                    await _confirmed_commission(session, auth.user_id, today),
                ),
                total=_totals(
                    await _purchase_rewards(session, auth.user_id, None),
                    await _confirmed_commission(session, auth.user_id, None),
                ),
            )

    async def history(
        self, auth: AuthContext, *, cursor: str | None, limit: int
    ) -> RewardHistoryOut:
        statement = (
            select(
                RewardLedgerEntry.id,
                RewardLedgerEntry.public_id,
                RewardLedgerEntry.entry_type,
                RewardLedgerEntry.amount_paise,
                RewardLedgerEntry.created_at,
                Order.public_id.label("order_public_id"),
            )
            .outerjoin(Order, Order.id == RewardLedgerEntry.source_order_id)
            .where(RewardLedgerEntry.user_id == auth.user_id)
            .order_by(RewardLedgerEntry.created_at.desc(), RewardLedgerEntry.id.desc())
            .limit(limit + 1)
        )
        if cursor is not None:
            at, row_id = cursor_datetime(cursor, _HISTORY)
            try:
                marker = uuid.UUID(row_id)
            except ValueError:
                raise invalid_cursor() from None
            statement = statement.where(
                tuple_(RewardLedgerEntry.created_at, RewardLedgerEntry.id) < tuple_(at, marker)
            )
        async with self._db.transaction() as session:
            rows = (await session.execute(statement)).all()
            bonus = await user_bonus(session, auth.user_id)
        page = rows[:limit]
        return RewardHistoryOut(
            items=[
                RewardEntryOut(
                    entry_id=row.public_id,
                    entry_type=row.entry_type,
                    description=_DESCRIPTIONS[row.entry_type],
                    amount=money_out(row.amount_paise),
                    order_id=row.order_public_id,
                    created_at=row.created_at,
                )
                for row in page
            ],
            next_cursor=encode_cursor(_HISTORY, page[-1].created_at, page[-1].id)
            if len(rows) > limit
            else None,
            promotional_bonus=None
            if bonus is None or bonus.claimed_at is None  # shown once claimed (D-124)
            else PromotionalBonusOut(
                bonus_id=bonus.grant_public_id,
                amount=money_out(bonus.amount_paise),
                state=bonus.state,
                description=PROMOTION_DESCRIPTION,
                granted_at=bonus.granted_at,
            ),
        )

    async def balance_history(
        self, auth: AuthContext, *, category: BalanceFilter, cursor: str | None, limit: int
    ) -> BalanceHistoryOut:
        me = auth.user_id
        parts = {
            "BUY": select(
                literal("BUY").label("category"),
                Order.public_id.label("ref"),
                func.coalesce(Order.completed_at, Order.created_at).label("occurred_at"),
                ("Purchased " + Product.title).label("description"),
                Order.amount_paise.label("amount"),
                Order.status.label("status"),
            )
            .join(Product, Product.id == Order.product_id)
            .where(Order.buyer_user_id == me, Order.status == "COMPLETED"),
            "SELL": select(
                literal("SELL").label("category"),
                Order.public_id.label("ref"),
                func.coalesce(Order.completed_at, Order.created_at).label("occurred_at"),
                ("Sold " + Product.title).label("description"),
                Order.amount_paise.label("amount"),
                Order.status.label("status"),
            )
            .join(Product, Product.id == Order.product_id)
            .where(Order.seller_user_id == me, Order.status == "COMPLETED"),
            "REWARD": union_all(
                select(
                    literal("REWARD").label("category"),
                    RewardLedgerEntry.public_id.label("ref"),
                    RewardLedgerEntry.created_at.label("occurred_at"),
                    RewardLedgerEntry.entry_type.label("description"),
                    RewardLedgerEntry.amount_paise.label("amount"),
                    RewardLedgerEntry.status.label("status"),
                ).where(RewardLedgerEntry.user_id == me),
                select(
                    literal("REWARD").label("category"),
                    PromotionGrant.public_id.label("ref"),
                    PromotionGrant.created_at.label("occurred_at"),
                    literal("PROMOTIONAL_BONUS").label("description"),
                    PromotionGrant.amount_paise.label("amount"),
                    grant_states.c.state.label("status"),
                )
                .join(grant_states, grant_states.c.grant_id == PromotionGrant.id)
                .join(PromotionGrantClaim, PromotionGrantClaim.grant_id == PromotionGrant.id)
                .where(PromotionGrant.user_id == me),
            ),
            "COMMISSION": select(
                literal("COMMISSION").label("category"),
                ReferralCommission.public_id.label("ref"),
                ReferralCommission.created_at.label("occurred_at"),
                literal("REFERRAL_COMMISSION").label("description"),
                ReferralCommission.commission_amount_paise.label("amount"),
                commission_statuses.c.status.label("status"),
            )
            .join(commission_statuses, commission_statuses.c.commission_id == ReferralCommission.id)
            .where(ReferralCommission.referrer_user_id == me),
        }
        chosen = list(parts.values()) if category == "ALL" else [parts[category]]
        events = union_all(*chosen).subquery()
        statement = select(events).order_by(events.c.occurred_at.desc(), events.c.ref.desc())
        if cursor is not None:
            at, ref = cursor_datetime(cursor, _BALANCE)
            statement = statement.where(
                tuple_(events.c.occurred_at, events.c.ref) < tuple_(at, ref)
            )
        async with self._db.transaction() as session:
            rows = (await session.execute(statement.limit(limit + 1))).all()
        page = rows[:limit]
        return BalanceHistoryOut(
            items=[
                BalanceEventOut(
                    transaction_id=row.ref,
                    category=row.category,
                    date=row.occurred_at,
                    description=_describe(row.description),
                    amount=money_out(row.amount),
                    status=row.status,
                )
                for row in page
            ],
            next_cursor=encode_cursor(_BALANCE, page[-1].occurred_at, page[-1].ref)
            if len(rows) > limit
            else None,
        )

    async def balance_record(
        self,
        auth: AuthContext,
        *,
        side: RecordSide,
        category: RecordCategory,
        cursor: str | None,
        limit: int,
    ) -> BalanceRecordOut:
        """The Balance Record (owner, D-084): the caller's selling-capacity events."""
        async with self._db.transaction() as session:
            return await balance_record(
                session, auth, side=side, category=category, cursor=cursor, limit=limit
            )


def _describe(kind: str) -> str:
    if kind == "PROMOTIONAL_BONUS":
        return PROMOTION_DESCRIPTION
    if kind == "REFERRAL_COMMISSION":
        return "Level-1 referral commission (reward, not cash)"
    return _DESCRIPTIONS.get(kind, kind)
