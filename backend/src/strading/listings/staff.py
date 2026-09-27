"""Service-layer staff use cases for P5 (D-049 items 5 and 6; SECURITY_MODEL §4).

**No endpoint exposes these in P5**, and there is no temporary or fake admin route. P10's
admin API will call them for authenticated staff. They run on a session of the admin database
role (``strading_admin``); the consumer API role has no grant for any of these writes, and a
consumer ``AuthContext`` is refused by ``require_staff_role``.

* ``decide_product_moderation``: the pre-publication moderation of a new product (§13 step 10,
  §34). Approving accepts the declared provenance and closes the open case; only then can an
  ORIGINAL listing of the product pass the rights gate (D-049 item 6). A RESALE of an
  already-authorized product needs no second pass.
* ``freeze_listing``: hide a listing from buyers (§11 action 5). The capacity reservation is
  kept until the case is decided (P10).
"""

from __future__ import annotations

from typing import Literal

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import record_audit
from strading.auth.staff import MODERATION_ROLES, StaffPrincipal, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.db.models.listings import TERMINAL_STATUSES, Listing, ListingStatusEvent
from strading.db.models.products import ModerationCase, Product, RightsProvenance
from strading.ops.outbox import enqueue_event

Decision = Literal["APPROVED", "REJECTED"]


def _reason(reason: str) -> str:
    cleaned = reason.strip()
    if not cleaned or len(cleaned) > 500:
        raise AppError(ErrorCode.VALIDATION_ERROR)
    return cleaned


def _public(raw: str, prefix: str) -> str:
    try:
        return normalize_public_id(raw, expected_prefix=prefix)
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None


async def decide_product_moderation(
    session: AsyncSession,
    principal: object,
    *,
    product_public_id: str,
    decision: Decision,
    reason: str,
) -> str:
    """Approve or reject a product waiting for moderation. Returns the product's new status."""
    staff: StaffPrincipal = require_staff_role(principal, MODERATION_ROLES)
    reason = _reason(reason)
    if decision not in ("APPROVED", "REJECTED"):
        raise AppError(ErrorCode.VALIDATION_ERROR)
    product = (
        await session.execute(
            select(Product)
            .where(Product.public_id == _public(product_public_id, "PRD"))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if product is None:
        raise AppError(ErrorCode.NOT_FOUND)
    if product.status != "PENDING_MODERATION":
        raise AppError(ErrorCode.CONFLICT_STATE, "This product is not waiting for moderation.")
    case_id = (
        await session.execute(
            select(ModerationCase.id)
            .where(ModerationCase.product_id == product.id, ModerationCase.status != "CLOSED")
            .with_for_update()
        )
    ).scalar_one_or_none()
    if case_id is None:
        raise AppError(ErrorCode.CONFLICT_STATE, "This product has no open moderation case.")
    origin = (
        await session.execute(
            select(RightsProvenance.origin_type).where(RightsProvenance.product_id == product.id)
        )
    ).scalar_one()
    if decision == "APPROVED" and origin == "UNKNOWN":
        # Never reachable through submit (P4), and refused here too: UNKNOWN is never approved.
        raise AppError(ErrorCode.RIGHTS_NOT_VERIFIED)

    accepted = decision == "APPROVED"
    await session.execute(
        update(RightsProvenance)
        .where(RightsProvenance.product_id == product.id)
        .values(verification_status="ACCEPTED" if accepted else "REJECTED", updated_at=func.now())
    )
    await session.execute(
        update(Product)
        .where(Product.id == product.id)
        .values(status=decision, moderation_status=decision, updated_at=func.now())
    )
    await session.execute(
        update(ModerationCase)
        .where(ModerationCase.id == case_id)
        .values(
            status="CLOSED",
            decision=decision,
            assigned_admin_id=staff.staff_id,
            decided_at=func.now(),
        )
    )
    await enqueue_event(
        session,
        aggregate_type="product",
        aggregate_id=product.public_id,
        event_type="product.moderated",
        payload={"product_id": product.public_id, "decision": decision},
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="product.moderation_decided",
        resource_type="product",
        resource_id=product.public_id,
        before={"status": "PENDING_MODERATION"},
        after={"status": decision},
        reason=reason,
    )
    return decision


async def freeze_listing(
    session: AsyncSession, principal: object, *, listing_public_id: str, reason: str
) -> None:
    """Hide a listing from buyers. It stays frozen until a P10 decision."""
    staff: StaffPrincipal = require_staff_role(principal, MODERATION_ROLES)
    reason = _reason(reason)
    listing = (
        await session.execute(
            select(Listing)
            .where(Listing.public_id == _public(listing_public_id, "LST"))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if listing is None:
        raise AppError(ErrorCode.NOT_FOUND)
    if listing.status in TERMINAL_STATUSES or listing.status == "FROZEN":
        raise AppError(ErrorCode.CONFLICT_STATE, "This listing cannot be frozen.")
    await session.execute(
        update(Listing)
        .where(Listing.id == listing.id)
        .values(
            status="FROZEN",
            hold_buyer_user_id=None,
            hold_token=None,
            hold_reference=None,
            hold_expires_at=None,
            held_at=None,
            updated_at=func.now(),
        )
    )
    await session.execute(
        pg_insert(ListingStatusEvent).values(
            id=uuid7(),
            listing_id=listing.id,
            from_status=listing.status,
            to_status="FROZEN",
            reason="STAFF_FREEZE",
            actor=staff.staff_id,
        )
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="listing.frozen",
        resource_type="listing",
        resource_id=listing.public_id,
        before={"status": listing.status},
        after={"status": "FROZEN"},
        reason=reason,
    )
