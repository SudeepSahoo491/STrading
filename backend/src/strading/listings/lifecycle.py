"""Listing lifecycle interfaces for later phases (D-049 items 2, 4 and 9; owner P5 rules C, I, K).

No endpoint exposes these in P5; they are the clean service interfaces that P6 and P8 call.

* **Buyer hold (P6 order creation).** ``hold_listing`` atomically moves one available listing
  to ``LOCKED`` for one buyer with a single conditional ``UPDATE``: of any number of
  concurrent buyers exactly one succeeds, the rest get ``LISTING_UNAVAILABLE``, and the
  listing leaves discovery at once. The hold carries a server-generated token; releasing or
  completing needs that token, so a stale caller can never undo a newer hold. The caller (P6)
  supplies the expiry, because order timers are an open P6 question (Q-005); an expired hold
  is available again.
* **Release (order cancelled or expired).** The listing returns to ``PUBLISHED``; the
  seller's capacity reservation stays, because the listing is available again (D-052). Buyers
  see it again only while it is still eligible (``available_condition``).
* **Sale (P6 finalization).** ``complete_sale`` consumes the reservation FIFO and moves the
  listing to ``SOLD`` for good, in the caller's transaction.
* **Controls (P8).** ``record_control_result`` appends an authoritative result; the listing is
  published only when every control has passed, and frozen when one fails. The consumer API
  role cannot record a P8 control as anything but ``PENDING_CONTROL`` (database trigger).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from sqlalchemy import and_, exists, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from strading.audit.writer import Actor, record_audit
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.db.models.identity import User
from strading.db.models.licences import License
from strading.db.models.listings import Listing, ListingStatusEvent
from strading.db.models.products import LIVE_PRODUCT_STATUSES, Product
from strading.listings import capacity, controls
from strading.listings.capacity import Allocation
from strading.ops.outbox import enqueue_event
from strading.products.retire import retire_after_listing_end

_CLEAR_HOLD = {
    "hold_buyer_user_id": None,
    "hold_token": None,  # nosec B105 - clears a column; not a credential
    "hold_reference": None,
    "hold_expires_at": None,
    "held_at": None,
}


@dataclass(frozen=True, slots=True)
class HoldGrant:
    listing_id: str
    hold_token: uuid.UUID
    expires_at: datetime


# D-122 item 2, D-155: the reason when an unsold listing ends (rows before D-155 say UNSOLD_48H).
UNSOLD: Final = "UNSOLD_TIMEOUT"
# D-155: the reason when a listing ends at its third buyer cancellation.
BUYER_CANCELLATIONS: Final = "BUYER_CANCELLATIONS"


async def _event(
    session: AsyncSession,
    listing_id: uuid.UUID,
    from_status: str | None,
    to_status: str,
    reason: str,
    actor: Actor,
    hold_reference: uuid.UUID | None = None,
) -> None:
    await session.execute(
        pg_insert(ListingStatusEvent).values(
            id=uuid7(),
            listing_id=listing_id,
            from_status=from_status,
            to_status=to_status,
            reason=reason,
            actor=actor.actor_id or actor.actor_type,
            hold_reference=hold_reference,
        )
    )


def _still_eligible() -> list[ColumnElement[bool]]:
    """The seller, product and licence are still eligible (checked inside the UPDATE)."""
    return [
        exists().where(Product.id == Listing.product_id, Product.status.in_(LIVE_PRODUCT_STATUSES)),
        exists().where(User.id == Listing.seller_user_id, User.status == "ACTIVE"),
        or_(
            Listing.source_license_id.is_(None),
            exists().where(License.id == Listing.source_license_id, License.status == "ACTIVE"),
        ),
    ]


async def hold_listing(
    session: AsyncSession,
    *,
    listing_id: uuid.UUID,
    buyer_user_id: uuid.UUID,
    hold_reference: uuid.UUID,
    expires_at: datetime,
    actor: Actor,
) -> HoldGrant:
    """Hold one available listing for one buyer (called by P6 order creation).

    The listing row is locked first, so concurrent buyers are serialized: the first sees it
    available and holds it, every later one sees ``LOCKED`` and gets ``ORDER_ALREADY_LOCKED``."""
    if expires_at.tzinfo is None:
        raise ValueError("expires_at must be timezone-aware.")
    if expires_at <= datetime.now(expires_at.tzinfo):
        raise AppError(ErrorCode.LISTING_UNAVAILABLE)
    now = func.now()
    row = (
        await session.execute(
            select(Listing.public_id, Listing.status)
            .where(
                Listing.id == listing_id,
                or_(
                    Listing.status == "PUBLISHED",
                    and_(Listing.status == "LOCKED", Listing.hold_expires_at <= now),
                ),
                Listing.seller_user_id != buyer_user_id,
                *_still_eligible(),
            )
            .with_for_update()
        )
    ).one_or_none()
    if row is None:
        # Held by another buyer (owner, D-109), or otherwise unavailable, closed, or the buyer's
        # own listing.
        held = (
            await session.execute(select(Listing.status).where(Listing.id == listing_id))
        ).scalar_one_or_none() == "LOCKED"
        raise AppError(ErrorCode.ORDER_ALREADY_LOCKED if held else ErrorCode.LISTING_UNAVAILABLE)
    token = uuid7()
    await session.execute(
        update(Listing)
        .where(Listing.id == listing_id)
        .values(
            status="LOCKED",
            hold_buyer_user_id=buyer_user_id,
            hold_token=token,
            hold_reference=hold_reference,
            hold_expires_at=expires_at,
            held_at=now,
            updated_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    reason = "BUYER_HOLD" if row.status == "PUBLISHED" else "BUYER_HOLD_AFTER_EXPIRY"
    await _event(session, listing_id, row.status, "LOCKED", reason, actor, hold_reference)
    await record_audit(
        session,
        actor=actor,
        action="listing.held",
        resource_type="listing",
        resource_id=row.public_id,
        after={"status": "LOCKED", "expires_at": expires_at.isoformat()},
    )
    return HoldGrant(row.public_id, token, expires_at)


async def release_hold(
    session: AsyncSession,
    *,
    listing_id: uuid.UUID,
    hold_token: uuid.UUID,
    reason: str,
    actor: Actor,
) -> None:
    """End a buyer's hold (order cancelled or expired): the listing is available again."""
    row = (
        await session.execute(
            update(Listing)
            .where(
                Listing.id == listing_id,
                Listing.status == "LOCKED",
                Listing.hold_token == hold_token,
            )
            .values(
                status="PUBLISHED", for_sale_since=func.now(), updated_at=func.now(), **_CLEAR_HOLD
            )
            .returning(Listing.public_id)
            .execution_options(synchronize_session=False)
        )
    ).one_or_none()
    if row is None:
        # A stale token (the hold was taken over, sold or already released) changes nothing.
        raise AppError(ErrorCode.CONFLICT_STATE)
    await _event(session, listing_id, "LOCKED", "PUBLISHED", reason, actor)
    await record_audit(
        session,
        actor=actor,
        action="listing.hold_released",
        resource_type="listing",
        resource_id=row.public_id,
        after={"status": "PUBLISHED", "reason": reason},
    )


# A literal (no SQL is built from values): the pinned hold's far-future expiry.
_PINNED_EXPIRY = text("interval '100 years'")


async def pin_hold(
    session: AsyncSession, *, listing_id: uuid.UUID, hold_token: uuid.UUID, actor: Actor
) -> None:
    """Stop a hold from lapsing (P6, owner decision D-055 item d): once the buyer's payment
    evidence is accepted, the buyer may have paid, so the listing stays held until the order
    ends (sale, rejection or staff cancellation) and is never offered to another buyer.

    The hold keeps an expiry (the table requires one while ``LOCKED``), set far in the future;
    releasing or completing still needs the token."""
    row = (
        await session.execute(
            update(Listing)
            .where(
                Listing.id == listing_id,
                Listing.status == "LOCKED",
                Listing.hold_token == hold_token,
            )
            .values(
                hold_expires_at=func.now() + _PINNED_EXPIRY,
                updated_at=func.now(),
            )
            .returning(Listing.public_id)
            .execution_options(synchronize_session=False)
        )
    ).one_or_none()
    if row is None:
        raise AppError(ErrorCode.CONFLICT_STATE)
    await record_audit(
        session,
        actor=actor,
        action="listing.hold_pinned",
        resource_type="listing",
        resource_id=row.public_id,
        after={"status": "LOCKED", "reason": "BUYER_EVIDENCE_ACCEPTED"},
    )


async def expire_holds(session: AsyncSession, *, actor: Actor) -> int:
    """Return every listing whose hold has expired to ``PUBLISHED`` (a future sweeper, D-014).

    Discovery already treats an expired hold as available; this only tidies the state."""
    rows = (
        await session.execute(
            update(Listing)
            .where(Listing.status == "LOCKED", Listing.hold_expires_at <= func.now())
            .values(
                status="PUBLISHED", for_sale_since=func.now(), updated_at=func.now(), **_CLEAR_HOLD
            )
            .returning(Listing.id)
            .execution_options(synchronize_session=False)
        )
    ).all()
    for row in rows:
        await _event(session, row.id, "LOCKED", "PUBLISHED", "HOLD_EXPIRED", actor)
    return len(rows)


async def complete_sale(
    session: AsyncSession,
    *,
    listing_id: uuid.UUID,
    hold_token: uuid.UUID,
    sale_order_id: uuid.UUID,
    actor: Actor,
) -> list[Allocation]:
    """Consume the capacity and close the listing as ``SOLD`` (P6 finalization only)."""
    listing = (
        await session.execute(select(Listing).where(Listing.id == listing_id).with_for_update())
    ).scalar_one_or_none()
    if listing is None or listing.status != "LOCKED" or listing.hold_token != hold_token:
        raise AppError(ErrorCode.CONFLICT_STATE)
    allocations = await capacity.consume(
        session, listing_id=listing_id, sale_order_id=sale_order_id
    )
    await session.execute(
        update(Listing)
        .where(Listing.id == listing_id)
        .values(
            status="SOLD",
            sale_order_id=sale_order_id,
            sold_at=func.now(),
            updated_at=func.now(),
            **_CLEAR_HOLD,
        )
        .execution_options(synchronize_session=False)
    )
    await _event(session, listing_id, "LOCKED", "SOLD", "SALE_COMPLETED", actor)
    await enqueue_event(
        session,
        aggregate_type="listing",
        aggregate_id=listing.public_id,
        event_type="listing.sold",
        payload={"listing_id": listing.public_id},
    )
    await record_audit(
        session,
        actor=actor,
        action="listing.sold",
        resource_type="listing",
        resource_id=listing.public_id,
        after={
            "status": "SOLD",
            "consumed": [{"amount_paise": allocation.amount_paise} for allocation in allocations],
        },
    )
    return allocations


async def cancel_blocked(
    session: AsyncSession, *, listing_id: uuid.UUID, seller_id: uuid.UUID, actor: Actor
) -> None:
    """Cancel a listing whose product was blocked after a report, and give back the selling
    capacity it reserved (D-118). A listing locked for a buyer is left to finish."""
    status = (
        await session.execute(
            select(Listing.status).where(Listing.id == listing_id).with_for_update()
        )
    ).scalar_one()
    await capacity.lock_capacity_scope(session, seller_id)
    await capacity.release(session, listing_id=listing_id, reason="REPORT_UPHELD")
    await session.execute(
        update(Listing)
        .where(Listing.id == listing_id)
        .values(status="CANCELLED", cancelled_at=func.now(), updated_at=func.now())
    )
    await _event(session, listing_id, status, "CANCELLED", "REPORT_UPHELD", actor)


async def end_unsold(session: AsyncSession, *, listing_id: uuid.UUID, actor: Actor) -> bool:
    """End a listing still unsold after its time for sale (D-122 item 2, D-155) and give back the
    selling capacity it reserved. Only a published listing ends: one locked for a buyer, held
    for review or already ended is left alone. Returns whether it ended."""
    return await end_published(session, listing_id=listing_id, reason=UNSOLD, actor=actor)


async def end_published(
    session: AsyncSession, *, listing_id: uuid.UUID, reason: str, actor: Actor
) -> bool:
    """End a published listing and return its reserved capacity to the seller (unsold after its
    time for sale, or its third buyer cancellation, D-155). Anything not ``PUBLISHED`` is left
    alone. Returns whether it ended."""
    row = (
        await session.execute(
            select(Listing.status, Listing.seller_user_id)
            .where(Listing.id == listing_id)
            .with_for_update()
        )
    ).one()
    if row.status != "PUBLISHED":
        return False
    await capacity.lock_capacity_scope(session, row.seller_user_id)
    await capacity.release(session, listing_id=listing_id, reason=reason)
    await session.execute(
        update(Listing)
        .where(Listing.id == listing_id)
        .values(status="CANCELLED", cancelled_at=func.now(), updated_at=func.now())
    )
    await _event(session, listing_id, row.status, "CANCELLED", reason, actor)
    # D-156: an ORIGINAL listing that ends unsold ends its product too (its file then leaves the
    # server once nothing still needs it).
    await retire_after_listing_end(
        session,
        listing_id=listing_id,
        reason="BUYER_CANCELLATIONS" if reason == BUYER_CANCELLATIONS else "LISTING_UNSOLD",
        actor=actor,
    )
    return True


async def record_control_result(
    session: AsyncSession,
    *,
    listing_id: uuid.UUID,
    control_code: str,
    result: Literal["PASSED", "FAILED"],
    source: str,
    actor: Actor,
) -> str:
    """Record one authoritative control result (the P8 interface) and apply it; see
    ``record_control_results``."""
    return await record_control_results(
        session, listing_id=listing_id, results=[(control_code, result, source)], actor=actor
    )


async def record_control_results(
    session: AsyncSession,
    *,
    listing_id: uuid.UUID,
    results: list[tuple[str, Literal["PASSED", "FAILED"], str]],
    actor: Actor,
    allow_frozen: bool = False,
) -> str:
    """Record authoritative control results together (P8) and apply them once.

    Returns the listing's status afterwards: ``PUBLISHED`` once every control has passed,
    ``FROZEN`` when one fails, otherwise unchanged. ``allow_frozen`` lets a staff review
    decision (P8 service layer) re-record the controls of a listing held ``FROZEN`` by a check,
    publishing it again only when every control now passes."""
    listing = (
        await session.execute(select(Listing).where(Listing.id == listing_id).with_for_update())
    ).scalar_one_or_none()
    allowed = {"PENDING_CONTROLS", "PUBLISHED"} | ({"FROZEN"} if allow_frozen else set())
    if listing is None or listing.status not in allowed:
        raise AppError(ErrorCode.CONFLICT_STATE)
    await controls.record(
        session,
        listing_id=listing_id,
        results=results,
        recorded_by=actor.actor_id or actor.actor_type,
    )
    latest = await controls.latest(session, listing_id)
    new_status = listing.status
    if controls.any_failed(latest):
        new_status = "FROZEN"
    elif listing.status in {"PENDING_CONTROLS", "FROZEN"} and controls.all_passed(latest):
        new_status = "PUBLISHED"
    if new_status != listing.status:
        values: dict[str, object] = {"status": new_status, "updated_at": func.now()}
        if new_status == "PUBLISHED":
            values["published_at"] = func.now()
            values["for_sale_since"] = func.now()
        if new_status == "FROZEN":
            values.update(
                hold_buyer_user_id=None,
                hold_token=None,
                hold_reference=None,
                hold_expires_at=None,
                held_at=None,
            )
        await session.execute(
            update(Listing)
            .where(Listing.id == listing_id)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        reason = "CONTROL_FAILED" if new_status == "FROZEN" else "CONTROLS_PASSED"
        await _event(session, listing_id, listing.status, new_status, reason, actor)
    await record_audit(
        session,
        actor=actor,
        action="listing.control_recorded",
        resource_type="listing",
        resource_id=listing.public_id,
        after={
            "controls": {code: result for code, result, _ in results},
            "status": new_status,
        },
    )
    return new_status
