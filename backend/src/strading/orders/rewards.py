"""The order's reward configuration snapshot (§9, §10, §14, §89; D-053, D-062 item 1).

At order creation the backend freezes, on the order, the reward rate, the fixed part, the
seller's ₹5 and the rounding rule in force (the ``rewards.config`` policy version, or an active
admin override for the listing or its product, §10). Finalization computes the authoritative
reward from that snapshot, never from whatever the policy says later. The amounts shown before
verification ("reward pending", §62) come from the same snapshot, not from a ledger row (D-037).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from strading.db.models.rewards import RewardOverride
from strading.domain.money import purchase_reward_paise
from strading.orders.policies import REWARDS_KEY, RewardConfig, required


@dataclass(frozen=True, slots=True)
class RewardSnapshot:
    policy_version: int
    rate_bps: int
    fixed_paise: int
    seller_bonus_paise: int
    rounding: str
    override_id: uuid.UUID | None

    def purchase_reward(self, amount_paise: int) -> int:
        """``round_down(amount × rate) + fixed`` (D-053)."""
        return purchase_reward_paise(
            amount_paise, rate_bps=self.rate_bps, fixed_paise=self.fixed_paise
        )

    def as_json(self) -> dict[str, Any]:
        return {
            "policy_version": self.policy_version,
            "purchase_rate_bps": self.rate_bps,
            "purchase_fixed_paise": self.fixed_paise,
            "seller_evidence_reward_paise": self.seller_bonus_paise,
            "rounding": self.rounding,
            "override_id": None if self.override_id is None else str(self.override_id),
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RewardSnapshot:
        override = data.get("override_id")
        return cls(
            policy_version=int(data["policy_version"]),
            rate_bps=int(data["purchase_rate_bps"]),
            fixed_paise=int(data["purchase_fixed_paise"]),
            seller_bonus_paise=int(data["seller_evidence_reward_paise"]),
            rounding=str(data["rounding"]),
            override_id=None if override is None else uuid.UUID(str(override)),
        )


async def _active_override(
    session: AsyncSession, *, listing_id: uuid.UUID, product_id: uuid.UUID, now: datetime
) -> RewardOverride | None:
    """The most specific active, unrevoked override: the listing's, else the product's."""
    revocation = aliased(RewardOverride)
    rows = (
        (
            await session.execute(
                select(RewardOverride)
                .where(
                    or_(
                        RewardOverride.target_listing_id == listing_id,
                        RewardOverride.target_product_id == product_id,
                    ),
                    RewardOverride.revokes_id.is_(None),
                    RewardOverride.starts_at <= now,
                    or_(RewardOverride.expires_at.is_(None), RewardOverride.expires_at > now),
                    ~exists().where(and_(revocation.revokes_id == RewardOverride.id)),
                )
                .order_by(RewardOverride.created_at.desc(), RewardOverride.id.desc())
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        if row.target_listing_id == listing_id:
            return row
    return rows[0] if rows else None


async def snapshot_rewards(
    session: AsyncSession, *, listing_id: uuid.UUID, product_id: uuid.UUID, now: datetime
) -> RewardSnapshot:
    policy = await required(session, REWARDS_KEY, RewardConfig)
    override = await _active_override(
        session, listing_id=listing_id, product_id=product_id, now=now
    )
    if override is None:
        return RewardSnapshot(
            policy_version=policy.version,
            rate_bps=policy.value.purchase_rate_bps,
            fixed_paise=policy.value.purchase_fixed_paise,
            seller_bonus_paise=policy.value.seller_evidence_reward_paise,
            rounding=policy.value.rounding,
            override_id=None,
        )
    # D-085 item 1: an override never exceeds the global maximum in force when the order is
    # created, even if the global rate was lowered after the override was set.
    return RewardSnapshot(
        policy_version=policy.version,
        rate_bps=min(override.override_rate_bps, policy.value.purchase_rate_bps),
        fixed_paise=min(override.fixed_component_paise, policy.value.purchase_fixed_paise),
        seller_bonus_paise=policy.value.seller_evidence_reward_paise,
        rounding=policy.value.rounding,
        override_id=override.id,
    )
