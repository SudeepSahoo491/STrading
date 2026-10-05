"""Reward configuration by SUPER_ADMIN (PDF §9, §10, §14, §39, §89; owner D-064 item 3, D-065
item 2, D-080 item 2, D-083 item 6, D-085; engineering D-087).

* **The global reward rate** (D-085 item 2): the purchase-reward percentage and fixed part are
  published as a new version of the ``rewards.config`` policy, with a reason and an effective
  time (never in the past), step-up checked by the caller, no second approval. Versions are
  immutable; every order keeps the snapshot taken when it was created (§14), so a change never
  alters an earlier order. The seller's ₹5 sale reward (D-064 item 1) and the round-down rule
  (D-053) are carried over unchanged; the 0.5 % referral commission and the ₹0 platform fee
  are separate policies that this module cannot change (D-080 item 5, D-057).
* **Reward-rate overrides** (§10, D-065 item 2, D-085 item 1): exactly one product or one listing,
  never above the global maximum in force (rate **and** fixed part); a database trigger refuses
  anything higher as well. Each records the §10 fields (default rate, override rate, fixed part,
  reason, admin, start, expiry, target). Revocation is a new row; nothing is edited. At order
  creation the snapshot is also capped by the global policy in force then, so an override never
  exceeds a global rate lowered after it was set.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal

from pydantic import ValidationError
from sqlalchemy import exists, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from strading.audit.writer import record_audit
from strading.auth.staff import SUPER_ADMIN_ONLY, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import new_public_id, normalize_public_id, uuid7
from strading.db.models.listings import Listing
from strading.db.models.products import Product
from strading.db.models.rewards import RewardOverride
from strading.orders.policies import REWARDS_KEY, RewardConfig, required
from strading.runtime_config import publish_policy_version

# An effective time may lie up to this far ahead (engineering bound, D-087).
MAX_SCHEDULE_AHEAD: Final = timedelta(days=366)
_CLOCK_SKEW: Final = timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class OverrideView:
    override_id: str
    target_type: str
    target_id: str
    default_rate_bps: int
    rate_bps: int
    fixed_paise: int
    reason: str
    admin_id: str
    starts_at: datetime
    expires_at: datetime | None
    revoked: bool
    created_at: datetime


def _reason(reason: str) -> str:
    cleaned = reason.strip()
    if not cleaned or len(cleaned) > 2000:
        raise AppError(ErrorCode.VALIDATION_ERROR, "A reason is required.")
    return cleaned


async def publish_global_rate(
    session: AsyncSession,
    principal: object,
    *,
    purchase_rate_bps: int,
    purchase_fixed_paise: int,
    effective_from: datetime,
    reason: str,
    now: datetime,
) -> int:
    """A new ``rewards.config`` version. Returns its version number."""
    staff = require_staff_role(principal, SUPER_ADMIN_ONLY)
    reason = _reason(reason)
    if effective_from.tzinfo is None:
        raise AppError(ErrorCode.VALIDATION_ERROR, "The effective time needs a time zone.")
    if effective_from < now - _CLOCK_SKEW or effective_from > now + MAX_SCHEDULE_AHEAD:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "The effective time is now or later (within a year)."
        )
    current = await required(session, REWARDS_KEY, RewardConfig)
    try:
        new = RewardConfig(
            purchase_rate_bps=purchase_rate_bps,
            purchase_fixed_paise=purchase_fixed_paise,
            seller_evidence_reward_paise=current.value.seller_evidence_reward_paise,
            rounding=current.value.rounding,
        )
    except ValidationError:
        raise AppError(ErrorCode.VALIDATION_ERROR, "The reward rate is out of range.") from None
    if new == current.value:
        raise AppError(ErrorCode.CONFLICT_STATE, "This is already the global reward rate.")
    version = await publish_policy_version(
        session,
        policy_key=REWARDS_KEY,
        params=new.model_dump(),
        effective_from=max(effective_from, now),
        actor=staff.actor,
        reason=reason,
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="reward_policy.changed",
        resource_type="policy",
        resource_id=REWARDS_KEY,
        before={
            "version": current.version,
            "purchase_rate_bps": current.value.purchase_rate_bps,
            "purchase_fixed_paise": current.value.purchase_fixed_paise,
        },
        after={
            "version": version,
            "purchase_rate_bps": new.purchase_rate_bps,
            "purchase_fixed_paise": new.purchase_fixed_paise,
            "effective_from": max(effective_from, now).isoformat(),
        },
        reason=reason,
    )
    return version


async def _target(
    session: AsyncSession, target_type: Literal["PRODUCT", "LISTING"], target_id: str
) -> uuid.UUID:
    model = Product if target_type == "PRODUCT" else Listing
    prefix = "PRD" if target_type == "PRODUCT" else "LST"
    try:
        public_id = normalize_public_id(target_id, expected_prefix=prefix)
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None
    found = (
        await session.execute(select(model.id).where(model.public_id == public_id))
    ).scalar_one_or_none()
    if found is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return found


async def create_override(
    session: AsyncSession,
    principal: object,
    *,
    target_type: Literal["PRODUCT", "LISTING"],
    target_id: str,
    rate_bps: int,
    fixed_paise: int,
    starts_at: datetime | None,
    expires_at: datetime | None,
    reason: str,
    now: datetime,
) -> str:
    """One product or listing override at or below the global maximum (D-085 item 1)."""
    staff = require_staff_role(principal, SUPER_ADMIN_ONLY)
    reason = _reason(reason)
    policy = await required(session, REWARDS_KEY, RewardConfig)
    if rate_bps < 0 or fixed_paise < 0:
        raise AppError(ErrorCode.VALIDATION_ERROR, "Rates are never negative.")
    if rate_bps > policy.value.purchase_rate_bps or fixed_paise > policy.value.purchase_fixed_paise:
        raise AppError(
            ErrorCode.CONFLICT_STATE,
            "A reward-rate override never exceeds the global maximum in force (D-085).",
        )
    start = starts_at or now
    if expires_at is not None and expires_at <= start:
        raise AppError(ErrorCode.VALIDATION_ERROR, "The expiry is after the start.")
    target = await _target(session, target_type, target_id)
    public_id = new_public_id("RWO")
    await session.execute(
        pg_insert(RewardOverride).values(
            id=uuid7(),
            public_id=public_id,
            default_rate_bps=policy.value.purchase_rate_bps,
            override_rate_bps=rate_bps,
            fixed_component_paise=fixed_paise,
            reason=reason,
            admin_id=staff.staff_id,
            starts_at=start,
            expires_at=expires_at,
            target_product_id=target if target_type == "PRODUCT" else None,
            target_listing_id=target if target_type == "LISTING" else None,
        )
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="reward_override.created",
        resource_type="reward_override",
        resource_id=public_id,
        after={
            "target_type": target_type,
            "target_id": target_id.upper(),
            "default_rate_bps": policy.value.purchase_rate_bps,
            "rate_bps": rate_bps,
            "fixed_paise": fixed_paise,
            "starts_at": start.isoformat(),
            "expires_at": None if expires_at is None else expires_at.isoformat(),
        },
        reason=reason,
    )
    return public_id


async def revoke_override(
    session: AsyncSession, principal: object, *, override_public_id: str, reason: str
) -> str:
    """End an override with a revocation row (the override itself never changes)."""
    staff = require_staff_role(principal, SUPER_ADMIN_ONLY)
    reason = _reason(reason)
    try:
        public_id = normalize_public_id(override_public_id, expected_prefix="RWO")
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None
    original = (
        await session.execute(
            select(RewardOverride).where(
                RewardOverride.public_id == public_id, RewardOverride.revokes_id.is_(None)
            )
        )
    ).scalar_one_or_none()
    if original is None:
        raise AppError(ErrorCode.NOT_FOUND)
    # The table is append-only (no row locks for writers): serialize revocations of one
    # override with a transaction-scoped advisory lock instead.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"reward_override:{original.id}"},
    )
    revoked = (
        await session.execute(
            select(RewardOverride.id).where(RewardOverride.revokes_id == original.id)
        )
    ).first()
    if revoked is not None:
        raise AppError(ErrorCode.CONFLICT_STATE, "This override is already revoked.")
    revocation_public = new_public_id("RWO")
    await session.execute(
        pg_insert(RewardOverride).values(
            id=uuid7(),
            public_id=revocation_public,
            default_rate_bps=original.default_rate_bps,
            override_rate_bps=original.override_rate_bps,
            fixed_component_paise=original.fixed_component_paise,
            reason=reason,
            admin_id=staff.staff_id,
            starts_at=original.starts_at,
            expires_at=original.expires_at,
            target_product_id=original.target_product_id,
            target_listing_id=original.target_listing_id,
            revokes_id=original.id,
        )
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="reward_override.revoked",
        resource_type="reward_override",
        resource_id=public_id,
        reason=reason,
    )
    return public_id


async def list_overrides(session: AsyncSession, *, limit: int = 100) -> list[OverrideView]:
    revocation = aliased(RewardOverride)
    revoked = exists().where(revocation.revokes_id == RewardOverride.id)
    rows = (
        await session.execute(
            select(
                RewardOverride,
                Product.public_id.label("product"),
                Listing.public_id.label("listing"),
                revoked.label("revoked"),
            )
            .outerjoin(Product, Product.id == RewardOverride.target_product_id)
            .outerjoin(Listing, Listing.id == RewardOverride.target_listing_id)
            .where(RewardOverride.revokes_id.is_(None))
            .order_by(RewardOverride.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [
        OverrideView(
            override_id=row.RewardOverride.public_id or str(row.RewardOverride.id),
            target_type="PRODUCT" if row.product is not None else "LISTING",
            target_id=row.product or row.listing,
            default_rate_bps=row.RewardOverride.default_rate_bps,
            rate_bps=row.RewardOverride.override_rate_bps,
            fixed_paise=row.RewardOverride.fixed_component_paise,
            reason=row.RewardOverride.reason,
            admin_id=row.RewardOverride.admin_id,
            starts_at=row.RewardOverride.starts_at,
            expires_at=row.RewardOverride.expires_at,
            revoked=bool(row.revoked),
            created_at=row.RewardOverride.created_at,
        )
        for row in rows
    ]
