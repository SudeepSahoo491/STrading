"""Response models for reward display (PDF §30, §31; owner decisions D-072, D-070).

* "Total Reward Earned Today" and "Total Reward" are **Purchase Rewards + Confirmed Referral
  Commission**, both components returned separately and labelled as rewards (C-014, D-072).
* The seller's ₹5 successful-sale reward and the first-1000 promotional bonus are their own
  history lines, never components of those totals.
* Nothing is labelled cash, wallet, balance or earnings you can withdraw (§22, §79).
"""

from __future__ import annotations

from datetime import datetime
from typing import Final, Literal

from strading.core.envelope import MoneyOut, StrictModel

REWARD_LABEL: Final = (
    "Rewards are platform credits. They are not cash, cannot be withdrawn or transferred, "
    "and are not an investment."
)
PROMOTION_DESCRIPTION: Final = (
    "Promotional bonus. Adds to the price you can set when listing. Not cash."
)


class RewardTotalsOut(StrictModel):
    purchase_rewards: MoneyOut
    confirmed_referral_commission: MoneyOut
    total_reward: MoneyOut


class RewardSummaryOut(StrictModel):
    today: RewardTotalsOut
    total: RewardTotalsOut
    label: str = REWARD_LABEL


class RewardEntryOut(StrictModel):
    entry_id: str
    entry_type: Literal["PURCHASE_REWARD", "SELLER_EVIDENCE_REWARD", "ADJUSTMENT", "REVERSAL"]
    description: str
    amount: MoneyOut
    order_id: str | None
    created_at: datetime


class PromotionalBonusOut(StrictModel):
    bonus_id: str
    amount: MoneyOut
    state: Literal["USABLE", "LOCKED", "REVOKED"]
    description: str
    granted_at: datetime


class RewardHistoryOut(StrictModel):
    items: list[RewardEntryOut]
    next_cursor: str | None
    promotional_bonus: PromotionalBonusOut | None
    label: str = REWARD_LABEL


BalanceCategory = Literal["BUY", "SELL", "REWARD", "COMMISSION"]


class BalanceEventOut(StrictModel):
    transaction_id: str
    category: BalanceCategory
    date: datetime
    description: str
    amount: MoneyOut
    status: str


class BalanceHistoryOut(StrictModel):
    """§31: separate categories, and no combined balance anywhere."""

    items: list[BalanceEventOut]
    next_cursor: str | None


BalanceRecordType = Literal[
    "BUY",
    "PURCHASE_REWARD",
    "SALE_REWARD",
    "SALE_REWARD_REVERSED",
    "COMMISSION",
    "COMMISSION_REVERSED",
    "PROMOTIONAL_BONUS",
    "BONUS_LOCKED",
    "BONUS_UNLOCKED",
    "BONUS_REVOKED",
    "MILESTONE_REWARD",
    "OVERPAYMENT_CORRECTION",
    "REFUND_CORRECTION",
    "CAPACITY_CORRECTION",
    "LISTED",
    "LISTING_RETURNED",
    "SALE_DIFFERENCE",
]


class BalanceRecordEventOut(StrictModel):
    """One Balance Record row (owner, D-084): what happened, the signed amount, the exact time
    and the remaining selling capacity after it (``None`` while pooled capacity is not legally
    enabled)."""

    event_id: str
    type: BalanceRecordType
    category: Literal["BUY", "REWARD", "COMMISSION", "SYSTEM", "SELL"]
    description: str
    reference: str
    amount: MoneyOut
    signed_amount: str
    occurred_at: datetime
    remaining_selling_capacity: MoneyOut | None


class BalanceRecordOut(StrictModel):
    """The Balance Record (owner, D-084): one tab (INCOME or EXPENSE) and one category chip,
    newest first. An empty ``items`` list is the empty state."""

    side: Literal["INCOME", "EXPENSE"]
    category: Literal["ALL", "BUY", "REWARD", "COMMISSION", "SYSTEM", "SELL"]
    remaining_shown: bool
    remaining_label: str
    items: list[BalanceRecordEventOut]
    next_cursor: str | None
    label: str = (
        "Selling capacity is the most you can set when listing. It is not cash, cannot be "
        "withdrawn or transferred, and is not an investment."
    )
