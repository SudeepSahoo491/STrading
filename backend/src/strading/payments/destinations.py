"""Sellers' saved payment destinations, their use on listings and their health (PDF §0A, §13,
§21, §48, §88; owner decision D-062 items 2 and 3).

* **No approval system.** A seller saves bank beneficiary details, a UPI ID or a UPI QR code
  (image), up to 5 kept at once (§13, §88). The details are encrypted (``PaymentDataVault``)
  and never retyped: listings reference saved destinations. Owner D-155: the seller sees their
  own destinations in full, with a name they choose ("PhonePe QR"); nobody else sees them here.
  Saving, removing or re-activating one changes payout details (§48).
* **Listings.** A seller attaches one or more saved destinations to a listing, in order of
  preference. The buyer chooses a route at BUY (§0A); the backend freezes exactly one healthy
  destination of that route on the order (§13, §18, §88). A running order never changes.
* **Health (D-062 item 3).** When the policy's number of distinct buyers (3) cancel within its
  window (1 hour), citing that a destination is not working, the destination is paused
  (``UNAVAILABLE``) for new orders; later orders use another healthy destination. A seller's
  re-activation (step-up) restarts the count. All health events are append-only.
* **QR images** go through the P4 media pipeline (type, size, malware scan) before a QR
  destination can be used; buyers see them only through short-lived signed URLs.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.auth.authz import fetch_owned_one
from strading.auth.context import AuthContext
from strading.auth.services import AuthServices
from strading.core.config import Settings
from strading.core.envelope import ErrorDetail, StrictModel
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.customer_auth.holds import refuse_during_recovery_hold
from strading.db.models.evidence import EvidenceFile
from strading.db.models.listings import Listing
from strading.db.models.orders import (
    OPEN_ORDER_STATUSES,
    DestinationHealthEvent,
    ListingPaymentDestination,
    ManualPaymentInstruction,
    Order,
    PayoutDestination,
)
from strading.db.models.products import Upload
from strading.db.public_ids import insert_with_public_id, violated_constraint
from strading.ops.outbox import enqueue_event
from strading.orders.policies import DESTINATION_HEALTH_KEY, DestinationHealthPolicy, required
from strading.payments.vault import (
    HMAC_KEY_VERSION,
    InvalidPaymentDetails,
    PaymentDataVault,
    mask_vpa,
    normalize_account_number,
    normalize_beneficiary,
    normalize_ifsc,
    normalize_vpa,
)
from strading.products.policies import check_upload_request, current_upload_rules
from strading.storage.services import StorageServices

logger = logging.getLogger(__name__)

MAX_DESTINATIONS: Final = 5
Route = Literal["BANK", "UPI", "QR"]
_HOUR: Final = 3600
UPLOAD_RECEIVED: Final = "upload.received"
_EDITABLE_LISTING_STATES: Final = frozenset({"DRAFT", "PENDING_CONTROLS", "PUBLISHED", "LOCKED"})


class DestinationOut(StrictModel):
    """A saved destination, returned to its own seller only. Owner D-155: the seller sees the
    full account number and UPI ID (the masked forms stay for older apps); otherwise §88 holds:
    nobody but the buyer of an active order sees them in full."""

    destination_id: str
    type: Route
    label: str | None
    account_number: str | None
    upi_vpa: str | None
    status: Literal["ACTIVE", "UNAVAILABLE", "REMOVED"]
    beneficiary_name: str | None
    account_last4: str | None
    ifsc: str | None
    upi_vpa_masked: str | None
    qr_status: Literal["PROCESSING", "READY", "REJECTED"] | None
    usable: bool
    created_at: datetime


class DestinationListOut(StrictModel):
    items: list[DestinationOut]
    max_destinations: int = MAX_DESTINATIONS


class ListingDestinationsOut(StrictModel):
    listing_id: str
    destination_ids: list[str]
    payment_routes: list[Route]


@dataclass(frozen=True, slots=True)
class DestinationInput:
    type: Route
    beneficiary_name: str | None = None
    account_number: str | None = None
    ifsc: str | None = None
    upi_vpa: str | None = None
    qr_upload_id: str | None = None
    label: str | None = None


def _actor(auth: AuthContext) -> Actor:
    return Actor("USER", auth.user_public_id)


DESTINATION_CHANGED: Final = "payment_destination.changed"


async def _announce_change(
    session: AsyncSession, auth: AuthContext, destination_public_id: str, change: str
) -> None:
    """D-130: every add, removal and reactivation tells the account owner in the Message Box
    (a security alert). The payload names IDs only, never account details."""
    await enqueue_event(
        session,
        aggregate_type="user",
        aggregate_id=auth.user_public_id,
        event_type=DESTINATION_CHANGED,
        payload={
            "user_id": auth.user_public_id,
            "destination_id": destination_public_id,
            "change": change,
        },
    )


def _public(raw: str, prefix: str) -> str:
    try:
        return normalize_public_id(raw, expected_prefix=prefix)
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None


def _invalid(field: str) -> AppError:
    return AppError(
        ErrorCode.VALIDATION_ERROR, details=[ErrorDetail(loc=f"body.{field}", type="invalid")]
    )


async def qr_file_status(session: AsyncSession, upload_id: uuid.UUID | None) -> str | None:
    """``READY`` once the QR image passed the media pipeline, ``REJECTED`` if it failed,
    ``PROCESSING`` before; ``None`` for non-QR destinations."""
    if upload_id is None:
        return None
    status = (
        await session.execute(
            select(EvidenceFile.status).where(EvidenceFile.upload_id == upload_id)
        )
    ).scalar_one_or_none()
    if status is None:
        return "PROCESSING"
    return "READY" if status == "CLEAN" else "REJECTED"


async def destination_in_open_order(session: AsyncSession, destination_id: uuid.UUID) -> bool:
    """Whether an open order's frozen instruction uses this destination (D-064 item 2e)."""
    found = await session.execute(
        select(ManualPaymentInstruction.id)
        .join(Order, Order.id == ManualPaymentInstruction.order_id)
        .where(
            ManualPaymentInstruction.destination_id == destination_id,
            Order.status.in_(OPEN_ORDER_STATUSES),
        )
        .limit(1)
    )
    return found.first() is not None


async def lock_usable_destination(
    session: AsyncSession, candidates: list[PayoutDestination]
) -> PayoutDestination | None:
    """The first candidate still ``ACTIVE`` under a share lock (D-064 item 2e): a concurrent
    removal either committed first (the re-read sees ``REMOVED``) or waits for this order and
    then finds it open. The order freezes exactly the destination returned."""
    for candidate in candidates:
        status = (
            await session.execute(
                select(PayoutDestination.status)
                .where(PayoutDestination.id == candidate.id)
                .with_for_update(read=True)
            )
        ).scalar_one_or_none()
        if status == "ACTIVE":
            return candidate
    return None


async def usable_destinations(
    session: AsyncSession, listing_id: uuid.UUID, *, route: str | None = None
) -> list[PayoutDestination]:
    """The listing's destinations that can take a new order, in the seller's order."""
    statement = (
        select(PayoutDestination)
        .join(
            ListingPaymentDestination,
            ListingPaymentDestination.destination_id == PayoutDestination.id,
        )
        .join(Listing, Listing.id == ListingPaymentDestination.listing_id)
        .where(
            ListingPaymentDestination.listing_id == listing_id,
            PayoutDestination.status == "ACTIVE",
            PayoutDestination.seller_user_id == Listing.seller_user_id,
        )
        .order_by(ListingPaymentDestination.position)
    )
    if route is not None:
        statement = statement.where(PayoutDestination.type == route)
    rows = list((await session.execute(statement)).scalars().all())
    usable: list[PayoutDestination] = []
    for row in rows:
        if row.type == "QR" and await qr_file_status(session, row.qr_upload_id) != "READY":
            continue
        usable.append(row)
    return usable


async def listing_routes(session: AsyncSession, listing_id: uuid.UUID) -> list[Route]:
    """The routes a buyer can choose on this listing right now (§0A)."""
    found = {row.type for row in await usable_destinations(session, listing_id)}
    return [route for route in ("BANK", "UPI", "QR") if route in found]


class DestinationService:
    def __init__(
        self,
        auth_services: AuthServices,
        storage: StorageServices | None,
        settings: Settings,
        vault: PaymentDataVault | None,
    ) -> None:
        self._auth = auth_services
        self._storage = storage
        self._settings = settings
        self._vault = vault

    def _require_vault(self) -> PaymentDataVault:
        if self._vault is None:
            logger.error("payment_vault_unavailable")
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        return self._vault

    async def _no_recovery_hold(self, session: AsyncSession, auth: AuthContext) -> None:
        """Q-072: no destination changes while a website password recovery's hold lasts."""
        await refuse_during_recovery_hold(session, auth.user_id, self._auth.clock())

    async def _limit(self, auth: AuthContext) -> None:
        await self._auth.rate_limiter.hit(
            "destinations.change.user",
            auth.user_public_id,
            limit=self._settings.destination_change_limit_per_user_per_hour,
            window_seconds=_HOUR,
        )

    # ---- reads ---------------------------------------------------------------------------
    async def list_destinations(
        self, session: AsyncSession, auth: AuthContext
    ) -> DestinationListOut:
        rows = (
            (
                await session.execute(
                    select(PayoutDestination)
                    .where(
                        PayoutDestination.seller_user_id == auth.user_id,
                        PayoutDestination.status != "REMOVED",
                    )
                    .order_by(PayoutDestination.created_at, PayoutDestination.id)
                )
            )
            .scalars()
            .all()
        )
        return DestinationListOut(items=[await self._out(session, row) for row in rows])

    async def _out(self, session: AsyncSession, row: PayoutDestination) -> DestinationOut:
        qr = await qr_file_status(session, row.qr_upload_id)
        account = upi = None
        if self._vault is not None:
            if row.account_number_encrypted is not None:
                account = self._vault.reveal_or_none(
                    "account_number", row.account_number_encrypted, row.data_key_version
                )
            if row.upi_vpa_encrypted is not None:
                upi = self._vault.reveal_or_none(
                    "upi_vpa", row.upi_vpa_encrypted, row.data_key_version
                )
        return DestinationOut(
            destination_id=row.public_id,
            type=row.type,  # type: ignore[arg-type]
            label=row.label,
            account_number=account,
            upi_vpa=upi,
            status=row.status,  # type: ignore[arg-type]
            beneficiary_name=row.beneficiary_name,
            account_last4=row.account_last4,
            ifsc=row.ifsc,
            upi_vpa_masked=row.upi_vpa_masked,
            qr_status=qr,  # type: ignore[arg-type]
            usable=row.status == "ACTIVE" and (row.type != "QR" or qr == "READY"),
            created_at=row.created_at,
        )

    # ---- QR image upload ------------------------------------------------------------------
    async def issue_qr_upload(
        self,
        session: AsyncSession,
        auth: AuthContext,
        *,
        content_type: str,
        file_name: str,
        size_bytes: int,
    ) -> tuple[str, str, dict[str, str], datetime]:
        """A signed PUT for a QR code image (scanned by the media pipeline before use)."""
        if self._storage is None:
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        storage = self._storage
        await self._limit(auth)
        rules = await current_upload_rules(
            session, max_file_bytes=self._settings.media_max_file_bytes
        )
        if rules is None:
            logger.error("upload_rules_unavailable")
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        allowed = rules.rules.allowed("PAYMENT_QR", "")
        extension = check_upload_request(
            allowed, content_type=content_type, file_name=file_name, size_bytes=size_bytes
        )
        object_key = f"q/{uuid7()}"
        expires_at = self._auth.clock() + storage.upload_ttl
        public_id = await insert_with_public_id(
            session,
            "UPL",
            lambda pid: pg_insert(Upload).values(
                id=uuid7(),
                public_id=pid,
                user_id=auth.user_id,
                purpose="PAYMENT_QR",
                declared_content_type=content_type,
                declared_extension=extension,
                declared_size_bytes=size_bytes,
                object_key=object_key,
                uploads_policy_version=rules.version,
                expires_at=expires_at,
            ),
            constraint="uq_uploads_public_id",
        )
        signed = storage.signer.signed_put(
            bucket=storage.buckets.quarantine,
            key=object_key,
            content_type=content_type,
            max_bytes=size_bytes,
            ttl=storage.upload_ttl,
        )
        return public_id, signed.url, signed.headers, expires_at

    async def _claim_qr_upload(
        self, session: AsyncSession, auth: AuthContext, upload_public_id: str
    ) -> uuid.UUID:
        row = (
            await session.execute(
                select(
                    Upload.id, Upload.purpose, Upload.claimed_at, Upload.expires_at, Upload.status
                )
                .where(
                    Upload.public_id == _public(upload_public_id, "UPL"),
                    Upload.user_id == auth.user_id,
                )
                .with_for_update()
            )
        ).one_or_none()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND)
        if (
            row.purpose != "PAYMENT_QR"
            or row.claimed_at is not None
            or row.status != "ISSUED"
            or row.expires_at <= self._auth.clock()
        ):
            raise AppError(
                ErrorCode.CONFLICT_STATE, "This upload cannot be used here. Please upload again."
            )
        await session.execute(
            update(Upload).where(Upload.id == row.id).values(claimed_at=func.now())
        )
        return uuid.UUID(str(row.id))

    # ---- create / remove / re-activate (step-up at the route, §48) -------------------------
    async def create(  # noqa: PLR0912, PLR0915 - one validated branch per destination type
        self, session: AsyncSession, auth: AuthContext, data: DestinationInput
    ) -> DestinationOut:
        vault = self._require_vault()
        await self._limit(auth)
        await self._no_recovery_hold(session, auth)
        values: dict[str, object] = {
            "type": data.type,
            "data_key_version": 1,
            "label": data.label,
        }
        canonical: str | None
        try:
            if data.type == "BANK":
                if not (data.beneficiary_name and data.account_number and data.ifsc):
                    raise _invalid("account_number")
                name = normalize_beneficiary(data.beneficiary_name)
                account = normalize_account_number(data.account_number)
                ifsc = normalize_ifsc(data.ifsc)
                sealed = vault.seal("account_number", account)
                values.update(
                    beneficiary_name=name,
                    account_number_encrypted=sealed.ciphertext,
                    account_last4=account[-4:],
                    ifsc=ifsc,
                    data_key_version=sealed.key_version,
                )
                canonical = f"BANK|{ifsc}|{account}"
            elif data.type == "UPI":
                if not data.upi_vpa:
                    raise _invalid("upi_vpa")
                vpa = normalize_vpa(data.upi_vpa)
                sealed = vault.seal("upi_vpa", vpa)
                values.update(
                    upi_vpa_encrypted=sealed.ciphertext,
                    upi_vpa_masked=mask_vpa(vpa),
                    data_key_version=sealed.key_version,
                )
                canonical = f"UPI|{vpa}"
            else:
                if not data.qr_upload_id:
                    raise _invalid("qr_upload_id")
                canonical = None
                if data.upi_vpa:
                    vpa = normalize_vpa(data.upi_vpa)
                    sealed = vault.seal("upi_vpa", vpa)
                    values.update(
                        upi_vpa_encrypted=sealed.ciphertext,
                        upi_vpa_masked=mask_vpa(vpa),
                        data_key_version=sealed.key_version,
                    )
                    canonical = f"UPI|{vpa}"
        except InvalidPaymentDetails as exc:
            raise _invalid(str(exc)) from None
        if data.type == "QR":
            values["qr_upload_id"] = await self._claim_qr_upload(
                session, auth, data.qr_upload_id or ""
            )
        if canonical is not None:
            values.update(
                destination_hash=vault.destination_hash(canonical),
                hmac_key_version=HMAC_KEY_VERSION,
            )
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"destinations:{auth.user_id}"},
        )
        kept = (
            await session.execute(
                select(func.count())
                .select_from(PayoutDestination)
                .where(
                    PayoutDestination.seller_user_id == auth.user_id,
                    PayoutDestination.status != "REMOVED",
                )
            )
        ).scalar_one()
        if kept >= MAX_DESTINATIONS:
            raise AppError(ErrorCode.DESTINATION_LIMIT_REACHED)
        destination_id = uuid7()
        try:
            public_id = await insert_with_public_id(
                session,
                "DST",
                lambda pid: pg_insert(PayoutDestination).values(
                    id=destination_id, public_id=pid, seller_user_id=auth.user_id, **values
                ),
                constraint="uq_payout_destinations_public_id",
            )
        except IntegrityError as exc:
            if violated_constraint(exc) == "uq_payout_destinations_seller_hash_active":
                raise AppError(
                    ErrorCode.CONFLICT_STATE, "You have already saved this payment destination."
                ) from None
            raise
        if data.type == "QR":
            await enqueue_event(
                session,
                aggregate_type="upload",
                aggregate_id=str(values["qr_upload_id"]),
                event_type=UPLOAD_RECEIVED,
                payload={
                    "upload_id": str(values["qr_upload_id"]),
                    "target": "PAYMENT_QR",
                    "target_id": str(destination_id),
                },
            )
        await record_audit(
            session,
            actor=_actor(auth),
            action="payment_destination.created",
            resource_type="payment_destination",
            resource_id=public_id,
            after={
                "type": data.type,
                "account_last4": values.get("account_last4"),
                "upi_vpa_masked": values.get("upi_vpa_masked"),
            },
        )
        await _announce_change(session, auth, public_id, "ADDED")
        row = (
            await session.execute(
                select(PayoutDestination).where(PayoutDestination.id == destination_id)
            )
        ).scalar_one()
        return await self._out(session, row)

    async def _owned(
        self, session: AsyncSession, auth: AuthContext, destination_public_id: str
    ) -> PayoutDestination:
        row = await fetch_owned_one(
            session,
            select(PayoutDestination)
            .where(PayoutDestination.public_id == _public(destination_public_id, "DST"))
            .with_for_update(),
            owner_column=PayoutDestination.seller_user_id,
            auth=auth,
        )
        return row[0]

    async def remove(
        self, session: AsyncSession, auth: AuthContext, destination_public_id: str
    ) -> DestinationOut:
        await self._limit(auth)
        await self._no_recovery_hold(session, auth)
        row = await self._owned(session, auth, destination_public_id)  # FOR UPDATE
        if row.status == "REMOVED":
            raise AppError(ErrorCode.NOT_FOUND)
        # D-064 item 2e: never while an open order's frozen instruction uses it. Order creation
        # holds a share lock on the destination it freezes, so this check cannot race it; the
        # database guard refuses the same removal as a backstop.
        if await destination_in_open_order(session, row.id):
            raise AppError(ErrorCode.DESTINATION_IN_USE)
        await session.execute(
            update(PayoutDestination)
            .where(PayoutDestination.id == row.id)
            .values(status="REMOVED", status_changed_at=func.now(), updated_at=func.now())
        )
        # Listings stop offering it; running orders keep their frozen instruction (§13).
        await session.execute(
            delete(ListingPaymentDestination).where(
                ListingPaymentDestination.destination_id == row.id
            )
        )
        await record_audit(
            session,
            actor=_actor(auth),
            action="payment_destination.removed",
            resource_type="payment_destination",
            resource_id=row.public_id,
            before={"status": row.status},
            after={"status": "REMOVED"},
        )
        await _announce_change(session, auth, row.public_id, "REMOVED")
        await session.refresh(row)
        return await self._out(session, row)

    async def reactivate(
        self, session: AsyncSession, auth: AuthContext, destination_public_id: str
    ) -> DestinationOut:
        await self._limit(auth)
        await self._no_recovery_hold(session, auth)
        row = await self._owned(session, auth, destination_public_id)
        if row.status != "UNAVAILABLE":
            raise AppError(
                ErrorCode.CONFLICT_STATE, "Only a paused destination can be re-activated."
            )
        await session.execute(
            update(PayoutDestination)
            .where(PayoutDestination.id == row.id)
            .values(
                status="ACTIVE",
                status_changed_at=func.now(),
                health_count_since=func.now(),  # D-062 item 3: the count restarts
                updated_at=func.now(),
            )
        )
        await session.execute(
            pg_insert(DestinationHealthEvent).values(
                id=uuid7(), destination_id=row.id, event="REACTIVATED", actor=auth.user_public_id
            )
        )
        await record_audit(
            session,
            actor=_actor(auth),
            action="payment_destination.reactivated",
            resource_type="payment_destination",
            resource_id=row.public_id,
            before={"status": "UNAVAILABLE"},
            after={"status": "ACTIVE"},
        )
        await _announce_change(session, auth, row.public_id, "REACTIVATED")
        await session.refresh(row)
        return await self._out(session, row)

    async def rename(
        self,
        session: AsyncSession,
        auth: AuthContext,
        destination_public_id: str,
        label: str | None,
    ) -> DestinationOut:
        """Give a saved destination the seller's own name, or remove it (D-155). The name is
        display text only: payment details, health and running orders never change."""
        row = await self._owned(session, auth, destination_public_id)
        if row.status == "REMOVED":
            raise AppError(ErrorCode.CONFLICT_STATE, "This destination was removed.")
        before = row.label
        await session.execute(
            update(PayoutDestination)
            .where(PayoutDestination.id == row.id)
            .values(label=label, updated_at=func.now())
        )
        await record_audit(
            session,
            actor=_actor(auth),
            action="payment_destination.renamed",
            resource_type="payment_destination",
            resource_id=row.public_id,
            before={"label": before},
            after={"label": label},
        )
        await session.refresh(row)
        return await self._out(session, row)

    # ---- listings ---------------------------------------------------------------------------
    async def set_listing_destinations(
        self,
        session: AsyncSession,
        auth: AuthContext,
        listing_public_id: str,
        destination_public_ids: list[str],
    ) -> ListingDestinationsOut:
        if not 1 <= len(destination_public_ids) <= MAX_DESTINATIONS:
            raise _invalid("destination_ids")
        await self._no_recovery_hold(session, auth)
        normalized = [_public(raw, "DST") for raw in destination_public_ids]
        if len(set(normalized)) != len(normalized):
            raise _invalid("destination_ids")
        listing = (
            await fetch_owned_one(
                session,
                select(Listing)
                .where(Listing.public_id == _public(listing_public_id, "LST"))
                .with_for_update(),
                owner_column=Listing.seller_user_id,
                auth=auth,
            )
        )[0]
        if listing.status not in _EDITABLE_LISTING_STATES:
            raise AppError(ErrorCode.CONFLICT_STATE, "This listing can no longer be changed.")
        rows = (
            await session.execute(
                select(PayoutDestination.id, PayoutDestination.public_id).where(
                    PayoutDestination.public_id.in_(normalized),
                    PayoutDestination.seller_user_id == auth.user_id,
                    PayoutDestination.status != "REMOVED",
                )
            )
        ).all()
        by_public = {row.public_id: row.id for row in rows}
        if len(by_public) != len(normalized):
            raise AppError(ErrorCode.NOT_FOUND)
        await session.execute(
            delete(ListingPaymentDestination).where(
                ListingPaymentDestination.listing_id == listing.id
            )
        )
        for position, public_id in enumerate(normalized, start=1):
            await session.execute(
                pg_insert(ListingPaymentDestination).values(
                    listing_id=listing.id, destination_id=by_public[public_id], position=position
                )
            )
        await record_audit(
            session,
            actor=_actor(auth),
            action="listing.payment_destinations_set",
            resource_type="listing",
            resource_id=listing.public_id,
            after={"destination_ids": normalized},
        )
        return ListingDestinationsOut(
            listing_id=listing.public_id,
            destination_ids=normalized,
            payment_routes=await listing_routes(session, listing.id),
        )


# ---- health (D-062 item 3) ------------------------------------------------------------------
async def report_not_working(
    session: AsyncSession,
    *,
    destination_id: uuid.UUID,
    order_id: uuid.UUID,
    buyer_user_id: uuid.UUID,
    now: datetime,
) -> bool:
    """Record a buyer's report and pause the destination when the policy's number of
    distinct buyers reported it within its window. Returns whether it was paused now."""
    policy = await required(session, DESTINATION_HEALTH_KEY, DestinationHealthPolicy)
    destination = (
        await session.execute(
            select(PayoutDestination)
            .where(PayoutDestination.id == destination_id)
            .with_for_update()
        )
    ).scalar_one()
    await session.execute(
        pg_insert(DestinationHealthEvent).values(
            id=uuid7(),
            destination_id=destination_id,
            event="NOT_WORKING_REPORTED",
            order_id=order_id,
            reporter_user_id=buyer_user_id,
            actor="buyer",
        )
    )
    if destination.status != "ACTIVE":
        return False
    since = max(
        destination.health_count_since, now - timedelta(seconds=policy.value.window_seconds)
    )
    reporters = (
        await session.execute(
            select(func.count(func.distinct(DestinationHealthEvent.reporter_user_id))).where(
                DestinationHealthEvent.destination_id == destination_id,
                DestinationHealthEvent.event == "NOT_WORKING_REPORTED",
                DestinationHealthEvent.created_at >= since,
            )
        )
    ).scalar_one()
    if reporters < policy.value.not_working_threshold:
        return False
    await session.execute(
        update(PayoutDestination)
        .where(PayoutDestination.id == destination_id)
        .values(status="UNAVAILABLE", status_changed_at=func.now(), updated_at=func.now())
    )
    await session.execute(
        pg_insert(DestinationHealthEvent).values(
            id=uuid7(),
            destination_id=destination_id,
            event="PAUSED",
            actor="system:destination-health",
        )
    )
    await record_audit(
        session,
        actor=Actor.system("destination-health"),
        action="payment_destination.paused",
        resource_type="payment_destination",
        resource_id=destination.public_id,
        after={"reporters": int(reporters), "policy_version": policy.version},
    )
    await enqueue_event(
        session,
        aggregate_type="payment_destination",
        aggregate_id=destination.public_id,
        event_type="payment_destination.paused",
        payload={"destination_id": destination.public_id},
    )
    return True
