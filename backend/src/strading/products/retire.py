"""Retiring a product (owner change request #29, D-156): fewer files on the server.

A product is retired when its seller deletes it in My products, when one of its ORIGINAL
listings ends unsold (the seller's own cancel, the one-hour end, or the third buyer
cancellation), and when an unfinished draft is older than the drafts policy (24 hours).

``RETIRED`` ends the product for its creator: it leaves My products and can never be listed by
him again (to sell it again he uploads it anew). It takes nothing from anyone who bought it:
their Owned Things, certificates, reviews and resale rights stay (``LIVE_PRODUCT_STATUSES``).
The retention pass (``owned.retention``) then deletes the server copy as soon as nothing still
needs it: no open listing or order, every buyer's copy delivered, and no resale right that
would deliver to a next buyer.

The database function ``core.retire_product`` re-checks the creator, the product's state and
that no ORIGINAL listing is still open, so the consumer role cannot retire anything else.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Final, Literal

from sqlalchemy import exists, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.db.engine import Database
from strading.db.models.listings import Listing
from strading.db.models.products import Product
from strading.orders.policies import required
from strading.products.policies import DRAFTS_KEY, ProductDrafts

RetireReason = Literal[
    "SELLER_DELETED",
    "LISTING_CANCELLED",
    "LISTING_UNSOLD",
    "BUYER_CANCELLATIONS",
    "DRAFT_EXPIRED",
]
RETIRABLE: Final = frozenset({"DRAFT", "PENDING_MODERATION", "APPROVED", "REJECTED"})
OPEN_LISTING: Final = ("DRAFT", "PENDING_CONTROLS", "PUBLISHED", "LOCKED", "FROZEN")
_RETIRE = text("SELECT core.retire_product(:product, :seller, :reason)")


async def retire(
    session: AsyncSession,
    *,
    product_id: uuid.UUID,
    seller_id: uuid.UUID,
    reason: RetireReason,
    actor: Actor,
) -> bool:
    """Retire the product (the caller checked it may be). Returns whether it changed."""
    changed = bool(
        (
            await session.execute(
                _RETIRE, {"product": product_id, "seller": seller_id, "reason": reason}
            )
        ).scalar_one()
    )
    if changed:
        public_id = (
            await session.execute(select(Product.public_id).where(Product.id == product_id))
        ).scalar_one()
        await record_audit(
            session,
            actor=actor,
            action="product.retired",
            resource_type="product",
            resource_id=public_id,
            after={"status": "RETIRED", "reason": reason},
        )
    return changed


async def retire_after_listing_end(
    session: AsyncSession, *, listing_id: uuid.UUID, reason: RetireReason, actor: Actor
) -> bool:
    """After an ORIGINAL listing ended unsold, retire its product unless another ORIGINAL
    listing of it is still open. A RESALE listing never retires the product: it belongs to its
    creator, and the reseller keeps his licence."""
    listing = (
        await session.execute(
            select(Listing.listing_type, Listing.product_id, Listing.seller_user_id).where(
                Listing.id == listing_id
            )
        )
    ).one()
    if listing.listing_type != "ORIGINAL":
        return False
    product = (
        await session.execute(
            select(Product.status, Product.creator_user_id)
            .where(Product.id == listing.product_id)
            .with_for_update()
        )
    ).one()
    if product.status not in RETIRABLE or product.creator_user_id != listing.seller_user_id:
        return False
    still_open = (
        await session.execute(
            select(
                exists().where(
                    Listing.product_id == listing.product_id,
                    Listing.listing_type == "ORIGINAL",
                    Listing.status.in_(OPEN_LISTING),
                )
            )
        )
    ).scalar_one()
    if still_open:
        return False
    return await retire(
        session,
        product_id=listing.product_id,
        seller_id=listing.seller_user_id,
        reason=reason,
        actor=actor,
    )


async def product_deleted_with(session: AsyncSession, listing_id: uuid.UUID) -> bool:
    """Whether this ended listing's own product is now retired (for the seller's message)."""
    row = (
        await session.execute(
            select(Listing.listing_type, Product.status)
            .join(Product, Product.id == Listing.product_id)
            .where(Listing.id == listing_id)
        )
    ).one()
    return bool(row.listing_type == "ORIGINAL" and row.status == "RETIRED")


DRAFT_ACTOR: Final = Actor.system("draft-expiry")
BATCH: Final = 100


async def retire_expired_drafts(db: Database) -> int:
    """Retire the drafts left unfinished longer than the drafts policy (owner: 24 hours since
    the last change); their files then leave the server (order-jobs worker)."""
    async with db.transaction() as session:
        policy = await required(session, DRAFTS_KEY, ProductDrafts)
        cutoff = func.now() - timedelta(hours=policy.value.expire_hours)
        drafts = (
            await session.execute(
                select(Product.id, Product.creator_user_id)
                .where(Product.status == "DRAFT", Product.updated_at < cutoff)
                .order_by(Product.updated_at)
                .limit(BATCH)
            )
        ).all()
    retired = 0
    for product_id, creator in drafts:
        async with db.transaction() as session:
            status = (
                await session.execute(
                    select(Product.status).where(Product.id == product_id).with_for_update()
                )
            ).scalar_one()
            if status != "DRAFT":
                continue
            retired += int(
                await retire(
                    session,
                    product_id=product_id,
                    seller_id=creator,
                    reason="DRAFT_EXPIRED",
                    actor=DRAFT_ACTOR,
                )
            )
    return retired
