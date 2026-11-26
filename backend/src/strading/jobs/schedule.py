"""When the jobs worker must next wake up for a timer (D-127, finding F6).

Instead of polling every minute, each pass asks the database for the earliest moment a timed
job could have work, and a Cloud Task wakes the worker then:

* an order's buyer lock (``lock_expires_at``, the 29-minute window);
* a seller-evidence clock: every seller step, freeze and late-window edge falls on a whole hour
  after the clock started (``SellerTimeoutPolicy``), so the next whole hour of each active clock;
* a published listing's end (``published_at`` + the owner's time for sale, D-122).

A wake-up that finds nothing due is a harmless no-op: every pass re-checks the real state under
row locks. The 10-minute Cloud Scheduler sweep remains the safety net.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import Integer, func, select, text

from strading.db.engine import Database
from strading.db.models.listings import Listing
from strading.db.models.orders import Order
from strading.listings.policies import LIFETIME_KEY, ListingLifetime
from strading.orders.policies import required

_UPLOADS_WAITING = text(
    """
    SELECT EXISTS (
        SELECT 1 FROM ops.outbox_events e
        LEFT JOIN ops.event_consumptions c
               ON c.consumer = 'media-processor' AND c.event_id = e.id
        WHERE e.event_type = 'upload.received'
          AND e.created_at < now() - interval '2 minutes'
          AND (c.event_id IS NULL OR (c.status = 'PROCESSING' AND c.lease_expires_at < now()))
    )
    """
)


async def uploads_waiting(db: Database) -> bool:
    """Whether an upload has waited more than two minutes without being claimed: then the sweep
    wakes the media-processor (its own cold start loads ClamAV, so it is never woken idly)."""
    async with db.transaction() as session:
        return bool((await session.execute(_UPLOADS_WAITING)).scalar_one())


async def next_wake_at(db: Database) -> datetime | None:
    async with db.transaction() as session:
        now: datetime = (await session.execute(select(func.now()))).scalar_one()
        lock = (
            await session.execute(
                select(func.min(Order.lock_expires_at)).where(
                    Order.status == "AWAITING_BUYER_EVIDENCE"
                )
            )
        ).scalar_one_or_none()
        hours_elapsed = func.floor(
            func.extract("epoch", now - Order.seller_evidence_clock_started_at) / 3600
        )
        seller = (
            await session.execute(
                select(
                    func.min(
                        Order.seller_evidence_clock_started_at
                        + func.make_interval(0, 0, 0, 0, func.cast(hours_elapsed, Integer) + 1)
                    )
                ).where(
                    Order.seller_evidence_clock_started_at.is_not(None),
                    Order.seller_evidence_status != "ACCEPTED",
                    (Order.status == "AWAITING_SELLER_EVIDENCE")
                    | (
                        (Order.status == "FROZEN")
                        & (Order.frozen_from_status == "AWAITING_SELLER_EVIDENCE")
                    ),
                )
            )
        ).scalar_one_or_none()
        oldest = (
            await session.execute(
                select(func.min(func.coalesce(Listing.for_sale_since, Listing.published_at))).where(
                    Listing.status == "PUBLISHED"
                )
            )
        ).scalar_one_or_none()
        listing_end = None
        if oldest is not None:
            lifetime = await required(session, LIFETIME_KEY, ListingLifetime)
            listing_end = oldest + timedelta(hours=lifetime.value.for_sale_hours)
    candidates = [moment for moment in (lock, seller, listing_end) if moment is not None]
    if not candidates:
        return None
    return max(min(candidates), now)
