"""Versioned P6 policies, read from runtime configuration (§89; D-032). All fail closed: a
missing or malformed policy makes the dependent operation unavailable (``503``); nothing falls
back to a value held in code. Every order stamps the versions it used.

Seeded by migration 0008, with the source of each value:

* ``orders.manual_payment``: the 29-minute order lock and buyer evidence deadline (owner,
  D-056; the PDF sets no duration).
* ``orders.seller_evidence_timeouts``: 12 h freeze and -2, 48 h -2, every further 24 h -2
  (PDF §0A, §17, §18, §21A); version 2 (migration 0024) adds the late window, 16 h to 64 h
  (owner, D-119).
* ``orders.cancellation``: at most 4 buyer cancellations per hour (PDF §17).
* ``payments.destination_health``: 3 distinct buyers within 1 hour (owner, D-062 item 3).
* ``behaviour.rules``: start 10 (PDF §0A), floor 4 and the red flag at 4 (owner, D-062).
* ``rewards.config``: 6.2% + ₹5, rounded down, and the seller's ₹5 (PDF §9; D-053, D-062).
* ``marketplace.fee``: ₹0 (owner, D-057).
* ``verification.matching`` and ``fraud.signals``: engineering thresholds (D-060); a value
  outside them only sends an order to staff review, it never punishes (§40).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from strading.core.errors import AppError, ErrorCode
from strading.listings.policies import Versioned
from strading.runtime_config import get_current_policy, get_policy_version

logger = logging.getLogger(__name__)

MANUAL_PAYMENT_KEY: Final = "orders.manual_payment"
SELLER_TIMEOUTS_KEY: Final = "orders.seller_evidence_timeouts"
CANCELLATION_KEY: Final = "orders.cancellation"
DESTINATION_HEALTH_KEY: Final = "payments.destination_health"
BEHAVIOUR_RULES_KEY: Final = "behaviour.rules"
REWARDS_KEY: Final = "rewards.config"
FEE_KEY: Final = "marketplace.fee"
MATCHING_KEY: Final = "verification.matching"
FRAUD_SIGNALS_KEY: Final = "fraud.signals"

RuleCode = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{2,39}$")]
_Strict = ConfigDict(extra="forbid", frozen=True)


class ManualPaymentPolicy(BaseModel):
    model_config = _Strict

    order_lock_seconds: int = Field(strict=True, ge=60, le=24 * 3600)
    currency: Literal["INR"]


@dataclass(frozen=True, slots=True)
class SellerWindow:
    state: Literal["ON_TIME", "NOT_YET", "LATE", "CLOSED"]
    opens_at: datetime | None  # the late window
    closes_at: datetime | None  # the deadline while ON_TIME, else the late window's end


class TimeoutStep(BaseModel):
    model_config = _Strict

    rule_code: RuleCode
    at_hours: int = Field(strict=True, ge=1, le=24 * 365)
    points_tenths: int = Field(strict=True, ge=-1000, le=0)


class SellerTimeoutPolicy(BaseModel):
    model_config = _Strict

    freeze_after_hours: int = Field(strict=True, ge=1, le=24 * 30)
    steps: list[TimeoutStep] = Field(min_length=1, max_length=10)
    repeat_rule_code: RuleCode
    repeat_every_hours: int = Field(strict=True, ge=1, le=24 * 30)
    repeat_points_tenths: int = Field(strict=True, ge=-1000, le=0)
    # D-119: a seller who missed the deadline may still send evidence in a late window, which
    # opens this many hours after the clock started and stays open ``late_window_hours``. Both
    # absent in versions before D-119, when evidence was accepted at any time.
    late_opens_after_hours: int | None = Field(default=None, strict=True, ge=1, le=24 * 30)
    late_window_hours: int | None = Field(default=None, strict=True, ge=1, le=24 * 30)

    def late_window(self, clock: datetime) -> tuple[datetime, datetime] | None:
        """When the late window opens and closes for a seller clock started at ``clock``."""
        if self.late_opens_after_hours is None or self.late_window_hours is None:
            return None
        opens = clock + timedelta(hours=self.late_opens_after_hours)
        return opens, opens + timedelta(hours=self.late_window_hours)

    def seller_window(self, clock: datetime, now: datetime) -> SellerWindow:
        """Whether the seller may send evidence now (D-119): ``ON_TIME`` before the deadline,
        ``NOT_YET`` between the deadline and the late window, ``LATE`` inside it and ``CLOSED``
        after it."""
        if now < clock + timedelta(hours=self.freeze_after_hours):
            return SellerWindow("ON_TIME", None, clock + timedelta(hours=self.freeze_after_hours))
        late = self.late_window(clock)
        if late is None:
            return SellerWindow("LATE", None, None)
        opens, closes = late
        if now < opens:
            return SellerWindow("NOT_YET", opens, closes)
        if now < closes:
            return SellerWindow("LATE", opens, closes)
        return SellerWindow("CLOSED", opens, closes)

    def due_steps(self, elapsed_hours_floor: int) -> list[tuple[str, int, int, int]]:
        """Every step due after ``elapsed_hours_floor`` whole hours: ``(rule, step_no,
        at_hours, points_tenths)``. The fixed steps come first (12 h, 48 h), then one repeat
        every ``repeat_every_hours`` after the last fixed step (72 h, 96 h, …, §17)."""
        due: list[tuple[str, int, int, int]] = []
        for step in self.steps:
            if step.at_hours <= elapsed_hours_floor:
                due.append((step.rule_code, 1, step.at_hours, step.points_tenths))
        last = max(step.at_hours for step in self.steps)
        repeat_no = 1
        while last + repeat_no * self.repeat_every_hours <= elapsed_hours_floor:
            at = last + repeat_no * self.repeat_every_hours
            due.append((self.repeat_rule_code, repeat_no, at, self.repeat_points_tenths))
            repeat_no += 1
            if repeat_no > 10_000:  # pragma: no cover - a sanity bound, never reached
                break
        return due


class CancellationPolicy(BaseModel):
    model_config = _Strict

    max_buyer_cancellations: int = Field(strict=True, ge=1, le=100)
    window_seconds: int = Field(strict=True, ge=60, le=7 * 24 * 3600)


class DestinationHealthPolicy(BaseModel):
    model_config = _Strict

    not_working_threshold: int = Field(strict=True, ge=1, le=100)
    window_seconds: int = Field(strict=True, ge=60, le=30 * 24 * 3600)


class BehaviourRules(BaseModel):
    model_config = _Strict

    start_points_tenths: int = Field(strict=True, ge=0, le=1000)
    floor_points_tenths: int = Field(strict=True, ge=0, le=1000)
    intervention_at_or_below_tenths: int = Field(strict=True, ge=0, le=1000)


class RewardConfig(BaseModel):
    model_config = _Strict

    purchase_rate_bps: int = Field(strict=True, ge=0, le=10_000)
    purchase_fixed_paise: int = Field(strict=True, ge=0, le=10_000_000)
    seller_evidence_reward_paise: int = Field(strict=True, ge=0, le=10_000_000)
    rounding: Literal["DOWN_PAISE"]


class MarketplaceFee(BaseModel):
    model_config = _Strict

    platform_fee_bps: int = Field(strict=True, ge=0, le=10_000)
    platform_fee_fixed_paise: int = Field(strict=True, ge=0)
    system_payment_charge_paise: int = Field(strict=True, ge=0)


class MatchingPolicy(BaseModel):
    model_config = _Strict

    matcher_version: Annotated[str, StringConstraints(pattern=r"^[0-9A-Za-z.]{1,16}$")]
    ocr_min_confidence: int = Field(strict=True, ge=0, le=100)
    integrity_block_score: int = Field(strict=True, ge=1, le=100)
    integrity_review_score: int = Field(strict=True, ge=0, le=100)
    # How far below the expected amount an amount may be: a payment app's charge (D-112).
    amount_tolerance_paise: int = Field(default=0, strict=True, ge=0, le=99)
    # How far apart the two screenshots' times may be (D-113). A credit can show later.
    time_tolerance_minutes: int | None = Field(default=None, strict=True, ge=0, le=60)


class EvidenceRetentionPolicy(BaseModel):
    """Hours a payment screenshot stays on the server after its order ended (D-118)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    delete_after_hours: int = Field(strict=True, ge=1, le=24 * 365)


class FraudSignalPolicy(BaseModel):
    model_config = _Strict

    repeated_pair_threshold: int = Field(strict=True, ge=1, le=1000)
    repeated_pair_window_days: int = Field(strict=True, ge=1, le=3650)
    reciprocal_window_days: int = Field(strict=True, ge=1, le=3650)
    circular_window_days: int = Field(strict=True, ge=1, le=3650)
    rapid_resale_hours: int = Field(strict=True, ge=1, le=24 * 365)
    role_switch_window_hours: int = Field(strict=True, ge=1, le=24 * 365)
    role_switch_min_each: int = Field(strict=True, ge=1, le=1000)
    repetitive_amount_threshold: int = Field(strict=True, ge=2, le=1000)
    repetitive_amount_window_days: int = Field(strict=True, ge=1, le=3650)
    shared_network_window_days: int = Field(strict=True, ge=1, le=3650)


def _parse[T: BaseModel](model: type[T], params: Mapping[str, Any] | None) -> T | None:
    if params is None:
        return None
    try:
        return model.model_validate(dict(params))
    except ValidationError as exc:
        logger.error("p6_policy_invalid", extra={"error_count": exc.error_count()})  # noqa: TRY400
        return None


async def required[T: BaseModel](session: AsyncSession, key: str, model: type[T]) -> Versioned[T]:
    """The current version of ``key``, or ``503`` (fail closed)."""
    current = await get_current_policy(session, key)
    parsed = None if current is None else _parse(model, current[1])
    if current is None or parsed is None:
        logger.error("p6_policy_unavailable", extra={"policy_key": key})
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return Versioned(current[0], parsed)


async def at_version[T: BaseModel](
    session: AsyncSession, key: str, version: int, model: type[T]
) -> T:
    """The exact version an order was stamped with (§89), or ``503``."""
    parsed = _parse(model, await get_policy_version(session, key, version))
    if parsed is None:
        logger.error("p6_policy_version_unavailable", extra={"policy_key": key})
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return parsed
