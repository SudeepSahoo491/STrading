"""Retention of the server copy of a product's original file (owner decision D-099).

The original stays in private storage while it may still be needed:

* any listing of its version is still open (``DRAFT``, ``PENDING_CONTROLS``, ``PUBLISHED``,
  ``LOCKED`` or ``FROZEN``), or an order on that version is still open;
* a buyer is still owed a delivery: an active owned item of the version whose app has not yet
  confirmed this file (owner: "keep until delivered"; there is no timeout);
* an active licence of the version permits resale (D-049 item 6, D-051), because its holder
  may list it and the next buyer is delivered from this copy;
* the product can still be listed: only an ended product stops new listings, either taken down
  by the platform (``REMOVED``) or retired by or for its seller (``RETIRED``, D-156: deleted in
  My products, a listing that ended unsold, or a draft left unfinished for 24 hours).

The previews of a retired product go too once nobody ever bought it (no licence at all), since
nothing shows them any more (D-156). A product someone bought keeps its small previews.

When none of these holds, the order-jobs pass deletes the object and records the outcome in the
append-only ``core.product_file_retention_events`` (``DELETED``, or ``DELETE_FAILED`` with the
attempt number and a fixed error code, retried on the next pass). The product, its versions and
files, the recorded hash, the fingerprints, the previews, the orders, licences and audit records
are never touched. A transaction-scoped advisory lock lets one pass run at a time, and a unique
index allows one ``DELETED`` row per file.
"""

from __future__ import annotations

import logging
from typing import Final, Protocol

from sqlalchemy import ColumnElement, and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from strading.audit.writer import Actor, record_audit
from strading.core.ids import uuid7
from strading.db.engine import Database
from strading.db.models.access import OwnedItemDelivery, ProductFileRetentionEvent
from strading.db.models.evidence import OwnedItem
from strading.db.models.licences import License
from strading.db.models.listings import Listing
from strading.db.models.orders import Order
from strading.db.models.products import Product, ProductFile, ProductVersion
from strading.orders.state import OPEN as OPEN_ORDER_STATUSES

logger = logging.getLogger(__name__)

ACTOR: Final = Actor.system("product-file-retention")
OPEN_LISTING_STATUSES: Final = ("DRAFT", "PENDING_CONTROLS", "PUBLISHED", "LOCKED", "FROZEN")
ENDED_PRODUCT_STATUSES: Final = ("REMOVED", "RETIRED")
BATCH: Final = 50
LOCK_KEY: Final = 0x5354_5244_5245_5431  # "STRDRET1": serializes retention passes


class StorageDeleteError(Exception):
    """The storage provider did not confirm the deletion."""


class DeletionStore(Protocol):
    async def delete(self, bucket: str, key: str) -> bool:
        """Delete the object; True when it was deleted, False when it was already absent.
        Raises ``StorageDeleteError`` when the outcome is not confirmed."""
        ...


def server_copy_deleted() -> ColumnElement[bool]:
    """True for a product file whose server copy was deleted (used by delivery queries)."""
    return exists().where(
        ProductFileRetentionEvent.product_file_id == ProductFile.id,
        ProductFileRetentionEvent.event_type == "DELETED",
    )


def _eligible() -> list[ColumnElement[bool]]:
    version = ProductFile.product_version_id
    open_listing = exists().where(
        Listing.product_version_id == version, Listing.status.in_(OPEN_LISTING_STATUSES)
    )
    open_order = exists().where(
        Order.product_version_id == version, Order.status.in_(sorted(OPEN_ORDER_STATUSES))
    )
    owed_delivery = exists().where(
        OwnedItem.product_version_id == version,
        OwnedItem.access_status == "ACTIVE",
        License.id == OwnedItem.license_id,
        License.status == "ACTIVE",
        ~exists().where(
            OwnedItemDelivery.owned_item_id == OwnedItem.id,
            OwnedItemDelivery.product_file_id == ProductFile.id,
        ),
    )
    resale_possible = exists().where(
        License.product_version_id == version,
        License.status == "ACTIVE",
        License.resale_allowed.is_(True),
    )
    unused_preview = and_(
        ProductFile.role == "PREVIEW",
        Product.status == "RETIRED",
        ~exists().where(License.product_id == Product.id),
    )
    return [
        or_(ProductFile.role == "ORIGINAL", unused_preview),
        ~server_copy_deleted(),
        Product.status.in_(ENDED_PRODUCT_STATUSES),
        ~open_listing,
        ~open_order,
        ~owed_delivery,
        ~resale_possible,
    ]


async def retention_pass(db: Database, store: DeletionStore | None) -> dict[str, int]:
    """Delete the server copies that are no longer needed. Without a store nothing happens
    (cloud storage identity arrives in P12)."""
    counts = {
        "originals_deleted": 0,
        "originals_delete_failed": 0,
        "previews_deleted": 0,
        "previews_delete_failed": 0,
    }
    if store is None:
        return counts
    attempts = (
        select(func.count())
        .select_from(ProductFileRetentionEvent)
        .where(ProductFileRetentionEvent.product_file_id == ProductFile.id)
        .scalar_subquery()
    )
    async with db.transaction() as session:
        # One pass at a time across every worker (the lock ends with the transaction).
        if not (await session.execute(select(func.pg_try_advisory_xact_lock(LOCK_KEY)))).scalar():
            return counts
        rows = (
            await session.execute(
                select(
                    ProductFile.id,
                    ProductFile.bucket,
                    ProductFile.object_key,
                    ProductFile.role,
                    attempts.label("attempts"),
                )
                .join(ProductVersion, ProductVersion.id == ProductFile.product_version_id)
                .join(Product, Product.id == ProductVersion.product_id)
                .where(*_eligible())
                .order_by(ProductFile.created_at, ProductFile.id)
                .limit(BATCH)
            )
        ).all()
        for row in rows:
            kind = "originals" if row.role == "ORIGINAL" else "previews"
            attempt = int(row.attempts) + 1
            try:
                existed = await store.delete(row.bucket, row.object_key)
            except StorageDeleteError:
                await session.execute(
                    pg_insert(ProductFileRetentionEvent).values(
                        id=uuid7(),
                        product_file_id=row.id,
                        event_type="DELETE_FAILED",
                        attempt_no=attempt,
                        error="STORAGE_ERROR",
                    )
                )
                counts[f"{kind}_delete_failed"] += 1
                logger.warning("original_delete_failed", extra={"product_file_id": str(row.id)})
                continue
            await session.execute(
                pg_insert(ProductFileRetentionEvent).values(
                    id=uuid7(),
                    product_file_id=row.id,
                    event_type="DELETED",
                    attempt_no=attempt,
                )
            )
            await record_audit(
                session,
                actor=ACTOR,
                action=f"product_file.{row.role.lower()}_deleted",
                resource_type="product_file",
                resource_id=str(row.id),
                after={"event": "DELETED", "attempt": attempt, "object_existed": existed},
                reason="No listing, order, owed delivery or resale still needs the server copy.",
            )
            counts[f"{kind}_deleted"] += 1
    return counts
