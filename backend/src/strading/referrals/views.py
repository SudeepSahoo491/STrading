"""Response models for the TEAM tab and the referral read APIs (PDF §19, §29; D-069, D-072).

* **Level A** (direct referrals): the full username, the eligible-purchase count and the
  caller's **own** commission from them. Never a phone number.
* **Level B** (referrals of the caller's referrals): masked usernames and counts only. Never a
  phone number, an amount, a transaction or a commission (there is no Level-B commission).
* Commission is labelled a platform reward, never cash or a withdrawable balance (§22).
"""

from __future__ import annotations

from datetime import datetime
from typing import Final, Literal

from strading.core.envelope import MoneyOut, StrictModel

COMMISSION_LABEL: Final = "Referral commission"  # owner wording, D-124


class ReferralCodeOut(StrictModel):
    code: str
    share_link: str | None
    status: Literal["ACTIVE", "BLOCKED"]


class ReferralDashboardOut(StrictModel):
    total_direct_referrals: int
    active_direct_referrals: int
    level_a_transactions: int
    eligible_volume: MoneyOut
    commission_earned_today: MoneyOut
    commission_earned_total: MoneyOut
    commission_pending: MoneyOut
    commission_reversed: MoneyOut
    label: str = COMMISSION_LABEL
    # Owner change request #15 (2026-11-18): the current Level A commission rate in basis points
    # (250 = 2.5 %), shown once on the Team page. ``None`` when no rate is published.
    commission_rate_bps: int | None = None


class TeamOut(StrictModel):
    referral: ReferralCodeOut
    dashboard: ReferralDashboardOut


class LevelAItemOut(StrictModel):
    username: str
    sequence_no: int
    joined_at: datetime
    eligible_purchase_count: int
    commission_earned: MoneyOut


class LevelAListOut(StrictModel):
    items: list[LevelAItemOut]
    next_cursor: str | None


class LevelBItemOut(StrictModel):
    masked_username: str


class LevelBListOut(StrictModel):
    items: list[LevelBItemOut]
    total_count: int
    next_cursor: str | None


class CommissionOut(StrictModel):
    commission_id: str
    referred_username: str
    amount: MoneyOut
    rate_bps: int
    status: Literal["PENDING", "CONFIRMED", "CANCELLED", "REVERSED"]
    created_at: datetime
    confirm_after: datetime
    status_at: datetime


class CommissionListOut(StrictModel):
    items: list[CommissionOut]
    next_cursor: str | None
    label: str = COMMISSION_LABEL


class ReferralPreviewOut(StrictModel):
    """What the confirmation screen shows (D-069): a masked referrer and the token that only
    *Confirm referral* sends with registration."""

    referrer_display: str
    referral_confirmation: str
    expires_at: datetime
