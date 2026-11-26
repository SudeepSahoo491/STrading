"""Listing use cases for the consumer API (PDF §6, §7, §8, §12, §13, §25–§28, §76–§79;
D-049, D-051 and the owner's P5 rules).

* **Rights gate (§28, owner rule A).** An ORIGINAL listing needs the seller's own product with
  accepted ``ORIGINAL_CREATION`` provenance, an approved moderation decision and no open
  moderation case (D-049 item 6). A RESALE listing needs an active platform licence held by
  the seller that allows resale and transfer, on an authorized product that is not frozen or
  suspended (§6, 7 conditions); it needs no second content moderation. A purchase alone never
  gives resale rights.
* **Price (§8, §76; D-049 item 12).** The effective maximum is the lower of the configured
  maximum (₹10,000) and the seller's server-side capacity; the minimum is ₹101. Nothing the
  client sends about limits, capacity or rights is used.
* **Publication (D-015, D-049 items 4 and 9).** One transaction re-checks the gate and the
  limits, reserves the capacity under the seller's capacity lock, records the controls and
  moves the listing to ``PENDING_CONTROLS`` while any P8 control is pending (it never counts
  as passed), or to ``PUBLISHED`` once every control has passed.
* **Discovery (D-049 item 3).** Server-side band filter and price sort over available
  listings only; no free-text search, no random order and no seller identity.

Every listing is looked up with the owner condition in SQL (§50); another user's listing that
is not available answers ``404`` like a missing one.
"""

from __future__ import annotations

import base64
import binascii
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import and_, func, or_, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from strading.audit.writer import Actor, record_audit
from strading.auth.context import AuthContext
from strading.auth.services import AuthServices
from strading.core.config import Settings
from strading.core.envelope import ErrorDetail, MoneyOut
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.db.engine import Database
from strading.db.models.identity import User
from strading.db.models.licences import License
from strading.db.models.listings import Listing, ListingStatusEvent
from strading.db.models.products import (
    LIVE_PRODUCT_STATUSES,
    ModerationCase,
    Product,
    ProductFile,
    ProductVersion,
    RightsProvenance,
)
from strading.db.public_ids import insert_with_public_id, violated_constraint
from strading.domain.money import (
    DEFAULT_FIXED_REWARD_PAISE,
    DEFAULT_REWARD_RATE_BPS,
    format_inr,
    money_json,
    purchase_reward_paise,
)
from strading.fraud.conduct import record_rate_overflow
from strading.licences.rules import resale_open
from strading.listings import capacity, controls
from strading.listings.policies import (
    LicenceTypes,
    Versioned,
    licence_types,
    price_bands,
    price_rules,
    step_up_rules,
)
from strading.listings.views import (
    ControlOut,
    DiscoveryOut,
    FileInfoOut,
    LicenceOut,
    ListingCardOut,
    ListingLimitOut,
    ListingListOut,
    ListingOut,
    ListingSummaryOut,
    PriceBandOut,
    PublicListingOut,
    RewardOut,
)
from strading.ops.outbox import enqueue_event
from strading.payments.destinations import listing_routes
from strading.products.retire import retire_after_listing_end
from strading.storage.services import StorageServices

logger = logging.getLogger(__name__)

_HOUR: Final = 3600
SORTS: Final = ("newest", "price_asc", "price_desc")
LISTING_LIMIT_TEXT: Final = (
    "You can currently list this product up to {max}. The limit comes from the platform "
    "maximum and the listing capacity from your eligible purchases; it is not a balance."
)


def _actor(auth: AuthContext) -> Actor:
    return Actor("USER", auth.user_public_id)


def _money(amount_paise: int) -> MoneyOut:
    return MoneyOut(**money_json(amount_paise))


def _public_id(raw: str, prefix: str) -> str:
    try:
        public_id = normalize_public_id(raw, expected_prefix=prefix)
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None
    return public_id


def _conflict(message: str) -> AppError:
    return AppError(ErrorCode.CONFLICT_STATE, message)


def _rate_label() -> str:
    whole, fraction = divmod(DEFAULT_REWARD_RATE_BPS, 100)
    rate = f"{whole}" if fraction == 0 else f"{whole}.{fraction:02d}".rstrip("0")
    return f"{rate}% + {format_inr(DEFAULT_FIXED_REWARD_PAISE)}"


def reward_out(price_paise: int) -> RewardOut:
    """The purchase reward shown on cards (§9, §25): the approved formula (D-040). Per-listing
    overrides arrive with P6 (C-004); the authoritative reward is decided at finalization."""
    reward = purchase_reward_paise(price_paise)
    return RewardOut(
        amount_paise=reward,
        display=format_inr(reward),
        label=f"{format_inr(reward)} ({_rate_label()})",
    )


def _encode_cursor(sort: str, key: Any, row_id: uuid.UUID) -> str:
    value = key.isoformat() if isinstance(key, datetime) else str(key)
    raw = f"{sort}|{value}|{row_id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _invalid_cursor() -> AppError:
    return AppError(
        ErrorCode.VALIDATION_ERROR,
        details=[ErrorDetail(loc="query.cursor", type="invalid_cursor")],
    )


def _decode_cursor(cursor: str, sort: str) -> tuple[str, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        cursor_sort, value, row_id = raw.split("|")
        parsed = uuid.UUID(row_id)
    except (ValueError, UnicodeDecodeError, binascii.Error):
        raise _invalid_cursor() from None
    if cursor_sort != sort:  # a cursor from another ordering never pages this one
        raise _invalid_cursor()
    return value, parsed


def _cursor_int(cursor: str, sort: str) -> tuple[int, uuid.UUID]:
    value, row_id = _decode_cursor(cursor, sort)
    if not value.isdigit():
        raise _invalid_cursor()
    return int(value), row_id


def _cursor_datetime(cursor: str, sort: str) -> tuple[datetime, uuid.UUID]:
    value, row_id = _decode_cursor(cursor, sort)
    try:
        return datetime.fromisoformat(value), row_id
    except ValueError:
        raise _invalid_cursor() from None


def check_price(price_paise: int, *, min_paise: int, max_paise: int) -> None:
    """``PRICE_BELOW_MINIMUM`` / ``PRICE_LIMIT_EXCEEDED`` with the server-computed limit."""
    if price_paise < min_paise:
        raise AppError(ErrorCode.PRICE_BELOW_MINIMUM, min_allowed_paise=min_paise)
    if price_paise > max_paise:
        raise AppError(ErrorCode.PRICE_LIMIT_EXCEEDED, max_allowed_paise=max(max_paise, 0))


def available_condition() -> ColumnElement[bool]:
    """A listing buyers can see and buy: published (or held by an expired hold), on an
    approved product, from an active seller, and for RESALE on a still-active licence."""
    held_expired = and_(Listing.status == "LOCKED", Listing.hold_expires_at <= func.now())
    return and_(
        or_(Listing.status == "PUBLISHED", held_expired),
        Product.status.in_(LIVE_PRODUCT_STATUSES),
        User.status == "ACTIVE",
        or_(Listing.source_license_id.is_(None), License.status == "ACTIVE"),
    )


@dataclass(frozen=True, slots=True)
class Gate:
    """What the rights gate established for a listing (authoritative, server-side)."""

    listing_type: str
    product_id: uuid.UUID
    product_public_id: str
    product_type: str
    product_version_id: uuid.UUID
    source_license_id: uuid.UUID | None
    licence_type_code: str | None
    licence_type_policy_version: int | None


class ListingService:
    def __init__(
        self,
        db: Database,
        auth_services: AuthServices,
        storage: StorageServices | None,
        settings: Settings,
    ) -> None:
        self._db = db
        self._auth = auth_services
        self._storage = storage
        self._settings = settings

    # ---- rights gate ------------------------------------------------------------------
    async def _original_gate(
        self, session: AsyncSession, auth: AuthContext, product_public_id: str
    ) -> Gate:
        row = (
            await session.execute(
                select(
                    Product.id,
                    Product.public_id,
                    Product.product_type,
                    Product.status,
                    Product.current_version_id,
                    ProductVersion.status.label("version_status"),
                    RightsProvenance.origin_type,
                    RightsProvenance.verification_status,
                    RightsProvenance.current_rights_holder_user_id,
                )
                .join(RightsProvenance, RightsProvenance.product_id == Product.id)
                .outerjoin(ProductVersion, ProductVersion.id == Product.current_version_id)
                .where(
                    Product.public_id == _public_id(product_public_id, "PRD"),
                    Product.creator_user_id == auth.user_id,
                )
            )
        ).one_or_none()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND)
        if (
            row.status != "APPROVED"
            or row.origin_type != "ORIGINAL_CREATION"
            or row.verification_status != "ACCEPTED"
            or row.current_rights_holder_user_id != auth.user_id
            or row.current_version_id is None
            or row.version_status != "READY"
        ):
            raise AppError(ErrorCode.RIGHTS_NOT_VERIFIED)
        await self._no_open_case(session, row.id)
        return Gate(
            listing_type="ORIGINAL",
            product_id=row.id,
            product_public_id=row.public_id,
            product_type=row.product_type,
            product_version_id=row.current_version_id,
            source_license_id=None,
            licence_type_code=None,
            licence_type_policy_version=None,
        )

    async def _resale_gate(
        self, session: AsyncSession, auth: AuthContext, license_public_id: str
    ) -> Gate:
        row = (
            await session.execute(
                select(
                    License.id,
                    License.status,
                    License.resale_allowed,
                    License.transfer_allowed,
                    License.licence_type_code,
                    License.licence_type_policy_version,
                    License.product_version_id,
                    Product.id.label("product_id"),
                    Product.public_id.label("product_public_id"),
                    Product.product_type,
                    Product.status.label("product_status"),
                    RightsProvenance.verification_status,
                    RightsProvenance.origin_type,
                )
                .join(Product, Product.id == License.product_id)
                .join(RightsProvenance, RightsProvenance.product_id == Product.id)
                .where(
                    License.public_id == _public_id(license_public_id, "LIC"),
                    License.grantee_user_id == auth.user_id,
                )
            )
        ).one_or_none()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND)
        # §6: a valid licence, active, explicitly allowing resale/transfer, on a product that
        # is authorized and not suspended or frozen.
        if not resale_open(
            status=row.status,
            resale_allowed=row.resale_allowed,
            transfer_allowed=row.transfer_allowed,
            product_status=row.product_status,
            verification_status=row.verification_status,
            origin_type=row.origin_type,
        ):
            raise AppError(ErrorCode.RESALE_NOT_PERMITTED)
        await self._no_open_case(session, row.product_id)
        return Gate(
            listing_type="RESALE",
            product_id=row.product_id,
            product_public_id=row.product_public_id,
            product_type=row.product_type,
            product_version_id=row.product_version_id,
            source_license_id=row.id,
            licence_type_code=row.licence_type_code,
            licence_type_policy_version=row.licence_type_policy_version,
        )

    async def _no_open_case(self, session: AsyncSession, product_id: uuid.UUID) -> None:
        open_cases = (
            await session.execute(
                select(func.count())
                .select_from(ModerationCase)
                .where(ModerationCase.product_id == product_id, ModerationCase.status != "CLOSED")
            )
        ).scalar_one()
        if open_cases:
            raise AppError(ErrorCode.RIGHTS_NOT_VERIFIED)

    async def _gate(
        self,
        session: AsyncSession,
        auth: AuthContext,
        *,
        listing_type: str,
        product_public_id: str | None,
        license_public_id: str | None,
    ) -> Gate:
        if listing_type == "ORIGINAL" and product_public_id is not None:
            return await self._original_gate(session, auth, product_public_id)
        if listing_type == "RESALE" and license_public_id is not None:
            return await self._resale_gate(session, auth, license_public_id)
        raise AppError(ErrorCode.VALIDATION_ERROR)

    @staticmethod
    def _offered_code(types: Versioned[LicenceTypes], code: str) -> None:
        entry = types.value.codes.get(code)
        if entry is None or not entry.offerable:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                details=[ErrorDetail(loc="body.licence_type_code", type="unknown_licence_type")],
            )

    async def _limits(
        self, session: AsyncSession, auth: AuthContext, gate: Gate
    ) -> tuple[int, int, int, capacity.CapacityQuote]:
        """(min, effective max, price policy version, capacity) for this listing."""
        rules = await price_rules(session)
        quote = await capacity.quote(
            session,
            user_id=auth.user_id,
            listing_type=gate.listing_type,
            source_license_id=gate.source_license_id,
        )
        effective_max = min(rules.value.max_for(gate.product_type), quote.available_paise)
        return rules.value.min_price_paise, effective_max, rules.version, quote

    # ---- create -----------------------------------------------------------------------
    async def _require_step_up_for(
        self, session: AsyncSession, auth: AuthContext, price_paise: int
    ) -> None:
        """PDF §48 large-value listing: a price at or above the versioned threshold (owner,
        D-064 item 6) needs a fresh step-up on this session. Checked at create, at a price
        change and again at publish, where the listing goes live."""
        rules = await step_up_rules(session)
        if not rules.value.required_for(price_paise):
            return
        stepped_up = auth.step_up_at
        if stepped_up is None or self._auth.clock() - stepped_up > self._auth.step_up_max_age:
            raise AppError(ErrorCode.STEP_UP_REQUIRED)

    async def create_listing(
        self,
        session: AsyncSession,
        auth: AuthContext,
        *,
        listing_type: str,
        product_public_id: str | None,
        license_public_id: str | None,
        licence_type_code: str | None,
        price_paise: int,
        display_title: str | None,
        display_description: str | None,
    ) -> ListingOut:
        try:
            await self._limit(
                "listings.create.user", auth, self._settings.listing_create_limit_per_user_per_hour
            )
        except AppError as error:
            if error.code == ErrorCode.RATE_LIMITED:
                # D-156: a refused listing at the hourly limit opens a review case (worker).
                await record_rate_overflow(self._db, auth.user_id)
            raise
        gate = await self._gate(
            session,
            auth,
            listing_type=listing_type,
            product_public_id=product_public_id,
            license_public_id=license_public_id,
        )
        if gate.listing_type == "ORIGINAL":
            if licence_type_code is None:
                raise AppError(ErrorCode.VALIDATION_ERROR)
            types = await licence_types(session)
            self._offered_code(types, licence_type_code)
            code, code_version = licence_type_code, types.version
        elif gate.licence_type_code is None or gate.licence_type_policy_version is None:
            raise AppError(ErrorCode.RESALE_NOT_PERMITTED)  # the resale gate always sets them
        else:
            code, code_version = gate.licence_type_code, gate.licence_type_policy_version
        min_paise, max_paise, price_version, _ = await self._limits(session, auth, gate)
        check_price(price_paise, min_paise=min_paise, max_paise=max_paise)
        await self._require_step_up_for(session, auth, price_paise)

        listing_id = uuid7()
        try:
            public_id = await insert_with_public_id(
                session,
                "LST",
                lambda pid: pg_insert(Listing).values(
                    id=listing_id,
                    public_id=pid,
                    seller_user_id=auth.user_id,
                    product_id=gate.product_id,
                    product_version_id=gate.product_version_id,
                    listing_type=gate.listing_type,
                    source_license_id=gate.source_license_id,
                    licence_type_code=code,
                    licence_type_policy_version=code_version,
                    display_title=display_title,
                    display_description=display_description,
                    price_paise=price_paise,
                    price_policy_version=price_version,
                ),
                constraint="uq_listings_public_id",
            )
        except IntegrityError as exc:
            if violated_constraint(exc) == "uq_listings_source_license_id_active":
                raise _conflict("This licence already has an open listing.") from None
            raise
        await self._event(session, listing_id, None, "DRAFT", "CREATED", _actor(auth))
        await record_audit(
            session,
            actor=_actor(auth),
            action="listing.created",
            resource_type="listing",
            resource_id=public_id,
            after={
                "listing_type": gate.listing_type,
                "product_id": gate.product_public_id,
                "price_paise": price_paise,
                "status": "DRAFT",
            },
        )
        return await self._owner_view(session, await self._owned(session, auth, public_id))

    # ---- listing limit (while the price is typed) --------------------------------------
    async def listing_limit(
        self,
        auth: AuthContext,
        *,
        listing_type: str,
        product_public_id: str | None,
        license_public_id: str | None,
        price_paise: int | None,
    ) -> ListingLimitOut:
        await self._limit(
            "listings.preview.user", auth, self._settings.listing_preview_limit_per_user_per_hour
        )
        async with self._db.transaction() as session:
            gate = await self._gate(
                session,
                auth,
                listing_type=listing_type,
                product_public_id=product_public_id,
                license_public_id=license_public_id,
            )
            min_paise, max_paise, _, _ = await self._limits(session, auth, gate)
        max_paise = max(max_paise, 0)
        within = None if price_paise is None else min_paise <= price_paise <= max_paise
        return ListingLimitOut(
            max_allowed=_money(max_paise),
            min_allowed=_money(min_paise),
            within_limit=within,
            explanation=LISTING_LIMIT_TEXT.format(max=format_inr(max_paise)),
        )

    # ---- metadata / draft price --------------------------------------------------------
    async def update_listing(
        self,
        session: AsyncSession,
        auth: AuthContext,
        listing_public_id: str,
        *,
        changes: dict[str, Any],
    ) -> ListingOut:
        listing = await self._owned(session, auth, listing_public_id, lock=True)
        if listing.status not in {"DRAFT", "PENDING_CONTROLS", "PUBLISHED"}:
            raise _conflict("This listing can no longer be edited.")
        values: dict[str, Any] = {
            key: changes[key] for key in ("display_title", "display_description") if key in changes
        }
        if "price_paise" in changes:
            # A price changes only while nothing is reserved (Q-048 resolution, D-052).
            if listing.status != "DRAFT":
                raise _conflict("The price can only change before the listing is published.")
            gate = await self._gate_for(session, auth, listing)
            min_paise, max_paise, price_version, _ = await self._limits(session, auth, gate)
            check_price(changes["price_paise"], min_paise=min_paise, max_paise=max_paise)
            await self._require_step_up_for(session, auth, changes["price_paise"])
            values.update(price_paise=changes["price_paise"], price_policy_version=price_version)
        if values:
            await session.execute(
                update(Listing)
                .where(Listing.id == listing.id)
                .values(**values, updated_at=func.now())
            )
            await record_audit(
                session,
                actor=_actor(auth),
                action="listing.updated",
                resource_type="listing",
                resource_id=listing.public_id,
                after={key: values[key] for key in values if key != "price_policy_version"},
            )
        return await self._owner_view(session, await self._owned(session, auth, listing.public_id))

    # ---- publish ---------------------------------------------------------------------
    async def publish(
        self, session: AsyncSession, auth: AuthContext, listing_public_id: str
    ) -> ListingOut:
        listing = await self._owned(session, auth, listing_public_id, lock=True)
        if listing.status != "DRAFT":
            raise _conflict("This listing has already been published or closed.")
        gate = await self._gate_for(session, auth, listing)
        await capacity.lock_capacity_scope(session, auth.user_id)
        min_paise, max_paise, price_version, quote = await self._limits(session, auth, gate)
        check_price(listing.price_paise, min_paise=min_paise, max_paise=max_paise)
        await self._require_step_up_for(session, auth, listing.price_paise)
        await capacity.reserve(
            session,
            user_id=auth.user_id,
            listing_id=listing.id,
            capacity=quote,
            amount_paise=listing.price_paise,
        )
        await controls.record_publication_checks(
            session,
            listing_id=listing.id,
            listing_type=listing.listing_type,
            recorded_by=auth.user_public_id,
        )
        results = await controls.latest(session, listing.id)
        new_status = "PUBLISHED" if controls.all_passed(results) else "PENDING_CONTROLS"
        await session.execute(
            update(Listing)
            .where(Listing.id == listing.id)
            .values(
                status=new_status,
                max_allowed_price_paise_at_publish=max_paise,
                capacity_model_snapshot=quote.model,
                price_policy_version=price_version,
                published_at=func.now() if new_status == "PUBLISHED" else None,
                for_sale_since=func.now() if new_status == "PUBLISHED" else None,
                updated_at=func.now(),
            )
        )
        await self._event(
            session, listing.id, "DRAFT", new_status, "PUBLISH_REQUESTED", _actor(auth)
        )
        pending = sorted(code for code, result in results.items() if result == "PENDING_CONTROL")
        await enqueue_event(
            session,
            aggregate_type="listing",
            aggregate_id=listing.public_id,
            event_type="listing.publication_requested",
            payload={"listing_id": listing.public_id, "pending_controls": pending},
        )
        await record_audit(
            session,
            actor=_actor(auth),
            action="listing.publish_requested",
            resource_type="listing",
            resource_id=listing.public_id,
            before={"status": "DRAFT"},
            after={
                "status": new_status,
                "reserved_paise": listing.price_paise,
                "pending_controls": pending,
            },
        )
        return await self._owner_view(session, await self._owned(session, auth, listing.public_id))

    # ---- cancel ----------------------------------------------------------------------
    async def cancel(
        self, session: AsyncSession, auth: AuthContext, listing_public_id: str
    ) -> ListingOut:
        listing = await self._owned(session, auth, listing_public_id, lock=True)
        now = self._auth.clock()
        held_expired = (
            listing.status == "LOCKED"
            and listing.hold_expires_at is not None
            and listing.hold_expires_at <= now
        )
        if listing.status not in {"DRAFT", "PENDING_CONTROLS", "PUBLISHED"} and not held_expired:
            if listing.status == "LOCKED":
                raise _conflict("A buyer's order is in progress for this listing.")
            raise _conflict("This listing can no longer be cancelled.")
        # The status before the cancel (the ORM object shows the new one after the UPDATE).
        previous = listing.status
        await capacity.lock_capacity_scope(session, auth.user_id)
        released = await capacity.release(session, listing_id=listing.id, reason="SELLER_CANCELLED")
        await session.execute(
            update(Listing)
            .where(Listing.id == listing.id)
            .values(
                status="CANCELLED",
                hold_buyer_user_id=None,
                hold_token=None,
                hold_reference=None,
                hold_expires_at=None,
                held_at=None,
                cancelled_at=func.now(),
                updated_at=func.now(),
            )
        )
        await self._event(
            session, listing.id, previous, "CANCELLED", "SELLER_CANCELLED", _actor(auth)
        )
        # D-156: the product of an ORIGINAL listing ends with it; selling again means a new
        # upload, and the file leaves the server once nothing still needs it.
        product_retired = await retire_after_listing_end(
            session, listing_id=listing.id, reason="LISTING_CANCELLED", actor=_actor(auth)
        )
        await enqueue_event(
            session,
            aggregate_type="listing",
            aggregate_id=listing.public_id,
            event_type="listing.cancelled",
            payload={"listing_id": listing.public_id},
        )
        await record_audit(
            session,
            actor=_actor(auth),
            action="listing.cancelled",
            resource_type="listing",
            resource_id=listing.public_id,
            before={"status": previous},
            after={
                "status": "CANCELLED",
                "capacity_released": released,
                "product_retired": product_retired,
            },
        )
        return await self._owner_view(session, await self._owned(session, auth, listing.public_id))

    # ---- reads ----------------------------------------------------------------------
    async def get_listing(
        self, auth: AuthContext, listing_public_id: str
    ) -> ListingOut | PublicListingOut:
        public_id = _public_id(listing_public_id, "LST")
        async with self._db.transaction() as session:
            own = (
                await session.execute(
                    select(Listing).where(
                        Listing.public_id == public_id, Listing.seller_user_id == auth.user_id
                    )
                )
            ).scalar_one_or_none()
            if own is not None:
                return await self._owner_view(session, own)
            return await self._public_view(session, public_id)

    async def my_listings(
        self, auth: AuthContext, *, cursor: str | None, limit: int
    ) -> ListingListOut:
        async with self._db.transaction() as session:
            statement = (
                select(Listing, Product.title, Product.public_id.label("product_public_id"))
                .join(Product, Product.id == Listing.product_id)
                .where(Listing.seller_user_id == auth.user_id)
                .order_by(Listing.created_at.desc(), Listing.id.desc())
                .limit(limit + 1)
            )
            if cursor is not None:
                created_at, row_id = _cursor_datetime(cursor, "mine")
                statement = statement.where(
                    tuple_(Listing.created_at, Listing.id) < tuple_(created_at, row_id)
                )
            rows = (await session.execute(statement)).all()
        items = [
            ListingSummaryOut(
                listing_id=row.Listing.public_id,
                listing_type=row.Listing.listing_type,
                status=row.Listing.status,
                product_id=row.product_public_id,
                title=row.Listing.display_title or row.title,
                price=_money(row.Listing.price_paise),
                created_at=row.Listing.created_at,
            )
            for row in rows[:limit]
        ]
        next_cursor = None
        if len(rows) > limit:
            last = rows[limit - 1].Listing
            next_cursor = _encode_cursor("mine", last.created_at, last.id)
        return ListingListOut(items=items, next_cursor=next_cursor)

    async def discover(
        self,
        auth: AuthContext,
        *,
        price_band: str | None,
        sort: str,
        cursor: str | None,
        limit: int,
        query: str | None = None,
    ) -> DiscoveryOut:
        del auth  # any signed-in user may browse; buying needs can_buy (P6)
        query = " ".join(query.split()) if query else None
        if query is not None and len(query) < 2:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                details=[ErrorDetail(loc="query.q", type="string_too_short")],
            )
        async with self._db.transaction() as session:
            bands = await price_bands(session)
            statement = (
                select(
                    Listing,
                    Product.public_id.label("product_public_id"),
                    Product.title,
                    Product.product_type,
                )
                .join(Product, Product.id == Listing.product_id)
                .join(User, User.id == Listing.seller_user_id)
                .outerjoin(License, License.id == Listing.source_license_id)
                .where(available_condition())
                .limit(limit + 1)
            )
            if price_band is not None:
                band = bands.value.find(price_band)
                if band is None:
                    raise AppError(
                        ErrorCode.VALIDATION_ERROR,
                        details=[ErrorDetail(loc="query.price_band", type="unknown_price_band")],
                    )
                statement = statement.where(
                    Listing.price_paise.between(band.min_paise, band.max_paise)
                )
            if query is not None:
                # The title the card shows; a bound, escaped pattern, so % and _ match literally.
                escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                shown_title = func.coalesce(func.nullif(Listing.display_title, ""), Product.title)
                statement = statement.where(shown_title.ilike(f"%{escaped}%", escape="\\"))
            statement = self._order(statement, sort, cursor)
            rows = (await session.execute(statement)).all()
            page = rows[:limit]
            previews = await self._previews(
                session, [row.Listing.product_version_id for row in page]
            )
            codes = await licence_types(session)
        items = [
            ListingCardOut(
                listing_id=row.Listing.public_id,
                product_id=row.product_public_id,
                product_type=row.product_type,
                title=row.Listing.display_title or row.title,
                price=_money(row.Listing.price_paise),
                purchase_reward=reward_out(row.Listing.price_paise),
                licence=self._licence_out(codes, row.Listing.licence_type_code),
                preview_url=previews.get(row.Listing.product_version_id),
            )
            for row in page
        ]
        next_cursor = None
        if len(rows) > limit:
            last = rows[limit - 1].Listing
            key: Any = last.published_at if sort == "newest" else last.price_paise
            next_cursor = _encode_cursor(sort, key, last.id)
        return DiscoveryOut(
            items=items,
            next_cursor=next_cursor,
            price_bands=[
                PriceBandOut(band_id=b.band_id, min=_money(b.min_paise), max=_money(b.max_paise))
                for b in bands.value.bands
            ],
            price_band=price_band,
            sort=sort,
            query=query,
        )

    @staticmethod
    def _order(statement: Any, sort: str, cursor: str | None) -> Any:
        if sort == "price_asc":
            statement = statement.order_by(Listing.price_paise.asc(), Listing.id.asc())
            if cursor is not None:
                price, row_id = _cursor_int(cursor, sort)
                statement = statement.where(
                    tuple_(Listing.price_paise, Listing.id) > tuple_(price, row_id)
                )
            return statement
        if sort == "price_desc":
            statement = statement.order_by(Listing.price_paise.desc(), Listing.id.desc())
            if cursor is not None:
                price, row_id = _cursor_int(cursor, sort)
                statement = statement.where(
                    tuple_(Listing.price_paise, Listing.id) < tuple_(price, row_id)
                )
            return statement
        # Default: freshness (§27 ranking has no relevance or review signals in P5).
        statement = statement.order_by(Listing.published_at.desc(), Listing.id.desc())
        if cursor is not None:
            published_at, row_id = _cursor_datetime(cursor, "newest")
            statement = statement.where(
                tuple_(Listing.published_at, Listing.id) < tuple_(published_at, row_id)
            )
        return statement

    # ---- helpers --------------------------------------------------------------------
    async def _limit(self, bucket: str, auth: AuthContext, limit: int) -> None:
        await self._auth.rate_limiter.hit(
            bucket, auth.user_public_id, limit=limit, window_seconds=_HOUR
        )

    async def _owned(
        self,
        session: AsyncSession,
        auth: AuthContext,
        listing_public_id: str,
        *,
        lock: bool = False,
    ) -> Listing:
        statement = select(Listing).where(
            Listing.public_id == _public_id(listing_public_id, "LST"),
            Listing.seller_user_id == auth.user_id,
        )
        if lock:
            statement = statement.with_for_update()
        listing = (await session.execute(statement)).scalar_one_or_none()
        if listing is None:
            raise AppError(ErrorCode.NOT_FOUND)
        return listing

    async def _gate_for(self, session: AsyncSession, auth: AuthContext, listing: Listing) -> Gate:
        """Re-run the rights gate for a stored listing (at publish and draft price edits)."""
        if listing.listing_type == "RESALE":
            licence_public_id = (
                await session.execute(
                    select(License.public_id).where(License.id == listing.source_license_id)
                )
            ).scalar_one()
            gate = await self._resale_gate(session, auth, licence_public_id)
        else:
            product_public_id = (
                await session.execute(
                    select(Product.public_id).where(Product.id == listing.product_id)
                )
            ).scalar_one()
            gate = await self._original_gate(session, auth, product_public_id)
            types = await licence_types(session)
            entry = types.value.codes.get(listing.licence_type_code)
            if entry is None or not entry.offerable:
                raise _conflict("This listing's licence type is no longer offered.")
        if gate.product_version_id != listing.product_version_id:
            raise AppError(ErrorCode.RIGHTS_NOT_VERIFIED)
        return gate

    async def _event(
        self,
        session: AsyncSession,
        listing_id: uuid.UUID,
        from_status: str | None,
        to_status: str,
        reason: str,
        actor: Actor,
    ) -> None:
        await session.execute(
            pg_insert(ListingStatusEvent).values(
                id=uuid7(),
                listing_id=listing_id,
                from_status=from_status,
                to_status=to_status,
                reason=reason,
                actor=actor.actor_id or actor.actor_type,
            )
        )

    async def _previews(
        self, session: AsyncSession, version_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, str]:
        if not version_ids or self._storage is None:
            return {}
        storage = self._storage
        rows = (
            await session.execute(
                select(
                    ProductFile.product_version_id, ProductFile.bucket, ProductFile.object_key
                ).where(
                    ProductFile.product_version_id.in_(version_ids),
                    ProductFile.role == "PREVIEW",
                    ProductFile.status == "CLEAN",
                )
            )
        ).all()
        return {
            row.product_version_id: storage.signer.signed_get(
                bucket=row.bucket, key=row.object_key, ttl=storage.preview_ttl
            )
            for row in rows
        }

    @staticmethod
    def _licence_out(types: Versioned[LicenceTypes], code: str) -> LicenceOut:
        entry = types.value.codes.get(code)
        # A code the policy cannot resolve never counts as permitting resale (D-050).
        return LicenceOut(
            code=code,
            name=None if entry is None else entry.display_name,
            resale_allowed=bool(entry and entry.resale_allowed),
            transferable=bool(entry and entry.transfer_allowed),
        )

    async def _owner_view(self, session: AsyncSession, listing: Listing) -> ListingOut:
        product = (
            await session.execute(
                select(Product.public_id, Product.title, Product.description).where(
                    Product.id == listing.product_id
                )
            )
        ).one()
        version_public_id = (
            await session.execute(
                select(ProductVersion.public_id).where(
                    ProductVersion.id == listing.product_version_id
                )
            )
        ).scalar_one()
        licence_public_id = None
        if listing.source_license_id is not None:
            licence_public_id = (
                await session.execute(
                    select(License.public_id).where(License.id == listing.source_license_id)
                )
            ).scalar_one()
        results = await controls.latest(session, listing.id)
        available = (
            await session.execute(
                select(func.count())
                .select_from(Listing)
                .join(Product, Product.id == Listing.product_id)
                .join(User, User.id == Listing.seller_user_id)
                .outerjoin(License, License.id == Listing.source_license_id)
                .where(Listing.id == listing.id, available_condition())
            )
        ).scalar_one()
        codes = await licence_types(session)
        return ListingOut(
            listing_id=listing.public_id,
            listing_type=listing.listing_type,  # type: ignore[arg-type]
            status=listing.status,
            product_id=product.public_id,
            version_id=version_public_id,
            source_license_id=licence_public_id,
            licence=self._licence_out(codes, listing.licence_type_code),
            title=listing.display_title or product.title,
            description=listing.display_description or product.description,
            display_title=listing.display_title,
            display_description=listing.display_description,
            price=_money(listing.price_paise),
            max_allowed_at_publish=(
                None
                if listing.max_allowed_price_paise_at_publish is None
                else _money(listing.max_allowed_price_paise_at_publish)
            ),
            controls=[ControlOut(control_code=c, result=r) for c, r in sorted(results.items())],
            available_to_buyers=bool(available),
            created_at=listing.created_at,
            published_at=listing.published_at,
            sold_at=listing.sold_at,
            cancelled_at=listing.cancelled_at,
        )

    async def _public_view(self, session: AsyncSession, public_id: str) -> PublicListingOut:
        row = (
            await session.execute(
                select(
                    Listing,
                    Product.public_id.label("product_public_id"),
                    Product.title,
                    Product.description,
                    Product.product_type,
                    ProductVersion.version_no,
                )
                .join(Product, Product.id == Listing.product_id)
                .join(ProductVersion, ProductVersion.id == Listing.product_version_id)
                .join(User, User.id == Listing.seller_user_id)
                .outerjoin(License, License.id == Listing.source_license_id)
                .where(Listing.public_id == public_id, available_condition())
            )
        ).one_or_none()
        if row is None:
            # A stale page reaches a listing another buyer has just locked (owner, D-109).
            locked = (
                await session.execute(
                    select(Listing.id).where(
                        Listing.public_id == public_id,
                        Listing.status == "LOCKED",
                        Listing.hold_expires_at > func.now(),
                    )
                )
            ).scalar_one_or_none()
            raise AppError(ErrorCode.ORDER_ALREADY_LOCKED if locked else ErrorCode.NOT_FOUND)
        listing: Listing = row.Listing
        file_row = (
            await session.execute(
                select(ProductFile.mime_type_detected, ProductFile.size_bytes).where(
                    ProductFile.product_version_id == listing.product_version_id,
                    ProductFile.role == "ORIGINAL",
                    ProductFile.status == "CLEAN",
                )
            )
        ).one_or_none()
        previews = await self._previews(session, [listing.product_version_id])
        codes = await licence_types(session)
        return PublicListingOut(
            listing_id=listing.public_id,
            listing_type=listing.listing_type,  # type: ignore[arg-type]
            product_id=row.product_public_id,
            product_type=row.product_type,
            title=listing.display_title or row.title,
            description=listing.display_description or row.description,
            price=_money(listing.price_paise),
            purchase_reward=reward_out(listing.price_paise),
            licence=self._licence_out(codes, listing.licence_type_code),
            preview_url=previews.get(listing.product_version_id),
            file_info=FileInfoOut(
                content_type=None if file_row is None else file_row.mime_type_detected,
                size_bytes=None if file_row is None else file_row.size_bytes,
            ),
            version_no=row.version_no,
            published_at=listing.published_at,
            # The routes a buyer may choose at BUY (§0A; P6, D-062): no destination details.
            payment_routes=await listing_routes(session, listing.id),
        )
