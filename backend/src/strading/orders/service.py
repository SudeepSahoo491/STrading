"""Order use cases for the consumer API (PDF §14, §17, §56, §62, §63; owner decisions D-055 to
D-062).

* **Create (T3, §14).** One transaction: the buyer's route choice (§0A) picks one healthy
  destination of the listing (D-062 item 2); P5 ``hold_listing`` locks the one-copy listing for
  exactly this buyer for the policy's 29 minutes (D-056); the order is inserted in
  ``AWAITING_BUYER_EVIDENCE`` with the reward snapshot and every policy version (§89); the
  exact payment instruction is frozen (§13, §88); the provisional settlement is created with the
  D-057 amounts (D-061). **No reward, licence, owned item, capacity lot or commission is
  written** (§0A, §56).
* **Cancel (T6, §17).** The buyer only, only while ``AWAITING_BUYER_EVIDENCE`` (D-055 item b),
  at most 4 times per hour (policy). The listing is released through P5 and the settlement ends
  ``REJECTED`` with the reason (D-061 item f). A cancellation citing a destination that is not
  working feeds the destination health rule (D-062 item 3).
* **Reads.** An order is visible only to its buyer and its seller; anyone else gets ``404``
  (§50). Clients never see fraud internals.

Everything the client sends besides the listing ID, the route, the cancellation reason and the
evidence fields is rejected by the schemas; amounts, rewards, statuses and destinations are
always the server's.
"""

from __future__ import annotations

import base64
import binascii
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Final

from sqlalchemy import func, or_, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.auth.capabilities import CONSENT_POLICY_KEY
from strading.auth.context import AuthContext
from strading.auth.services import AuthServices
from strading.core.config import Settings
from strading.core.envelope import ErrorDetail, MoneyOut
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.db.engine import Database
from strading.db.models.evidence import EvidenceFile, PaymentReviewCase
from strading.db.models.listings import Listing
from strading.db.models.orders import (
    ManualPaymentInstruction,
    Order,
    OrderCancellation,
)
from strading.db.models.products import Product
from strading.db.models.rewards import Settlement, SettlementEvent
from strading.db.public_ids import insert_with_public_id
from strading.domain.money import apply_rate_bps, money_json
from strading.licences.service import licence_for_order
from strading.listings import lifecycle
from strading.listings.policies import BUYER_CANCELLATIONS_KEY, ListingBuyerCancellations
from strading.ops.outbox import enqueue_event
from strading.orders.policies import (
    CANCELLATION_KEY,
    FEE_KEY,
    MANUAL_PAYMENT_KEY,
    SELLER_TIMEOUTS_KEY,
    CancellationPolicy,
    ManualPaymentPolicy,
    MarketplaceFee,
    SellerTimeoutPolicy,
    SellerWindow,
    required,
)
from strading.orders.rewards import snapshot_rewards
from strading.orders.state import PENDING_DISPLAY
from strading.orders.transitions import actor_label, add_history, move_order
from strading.orders.views import (
    MESSAGE_HELD,
    MESSAGE_HELP_REQUESTED,
    MESSAGE_SALE_COMPLETED,
    MESSAGE_UNDERPAID,
    MESSAGES,
    InstructionOut,
    LateWindowOut,
    NextAction,
    OrderListOut,
    OrderOut,
    OrderSummaryOut,
    OutstandingPenaltyOut,
    PendingOut,
    VerificationStatusOut,
)
from strading.payments.destinations import (
    lock_usable_destination,
    report_not_working,
    usable_destinations,
)
from strading.payments.providers import BillingRouter, ExternalProviderUnavailableError
from strading.payments.vault import PaymentDataVault
from strading.products.retire import product_deleted_with
from strading.runtime_config import get_current_policy
from strading.storage.services import StorageServices

logger = logging.getLogger(__name__)

_HOUR: Final = 3600
# D-151 (owner, 2026-11-23): the same two accounts may place at most this many orders a day
# between them, in either direction (Indian calendar day); a cancelled, expired or rejected order
# does not count. Occasional trades between them are never blocked at verification.
PAIR_DAILY_ORDER_LIMIT: Final = 2
_IST: Final = timezone(timedelta(hours=5, minutes=30))
_PAIR_ORDERS_TODAY = text(
    """
    SELECT count(*) FROM core.orders
    WHERE ((buyer_user_id = :a AND seller_user_id = :b)
           OR (buyer_user_id = :b AND seller_user_id = :a))
      AND created_at >= :since
      AND status NOT IN ('CANCELLED', 'EXPIRED', 'REJECTED')
    """
)


async def _check_pair_daily_limit(
    session: AsyncSession, buyer: uuid.UUID, seller: uuid.UUID, now: datetime
) -> None:
    """Refuse a third order between the same two accounts on one day (D-151). A transaction
    advisory lock on the pair serializes concurrent Buy taps, so two cannot both pass."""
    first, second = sorted((buyer, seller), key=str)
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:pair, 151))"),
        {"pair": f"order-pair:{first}:{second}"},
    )
    local = now.astimezone(_IST)
    since = local.replace(hour=0, minute=0, second=0, microsecond=0)
    count: int = (
        await session.execute(_PAIR_ORDERS_TODAY, {"a": buyer, "b": seller, "since": since})
    ).scalar_one()
    if count >= PAIR_DAILY_ORDER_LIMIT:
        raise AppError(ErrorCode.PAIR_DAILY_LIMIT_REACHED)


def user_actor(auth: AuthContext) -> Actor:
    return Actor("USER", auth.user_public_id)


def _money(amount_paise: int) -> MoneyOut:
    return MoneyOut(**money_json(amount_paise))


def public_id(raw: str, prefix: str) -> str:
    try:
        return normalize_public_id(raw, expected_prefix=prefix)
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None


async def order_for_party(
    session: AsyncSession, auth: AuthContext, order_public_id: str, *, lock: bool = False
) -> Order:
    """The order if the caller is its buyer or seller; ``404`` otherwise (§50)."""
    statement = select(Order).where(
        Order.public_id == public_id(order_public_id, "ORD"),
        or_(Order.buyer_user_id == auth.user_id, Order.seller_user_id == auth.user_id),
    )
    if lock:
        statement = statement.with_for_update()
    order = (await session.execute(statement)).scalar_one_or_none()
    if order is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return order


def role_of(order: Order, auth: AuthContext) -> str:
    return "BUYER" if order.buyer_user_id == auth.user_id else "SELLER"


def next_action(  # noqa: PLR0911, PLR0912 - a decision table over the D-055 states
    order: Order,
    role: str,
    *,
    review_requested_from: str | None,
    held: bool = False,
    shortfall_paise: int | None = None,
    seller_window: str | None = None,
) -> NextAction:
    """What the party can do next, from the backend state only (§62). ``seller_window`` is the
    D-119 window state for a seller still owing evidence."""
    status = order.status
    if held and status == "VERIFYING":
        return "REQUEST_HELP"  # D-068: either party may ask staff to review
    if review_requested_from == role and status not in {
        "COMPLETED",
        "REJECTED",
        "EXPIRED",
        "CANCELLED",
    }:
        return "PAY_REMAINING_AMOUNT" if shortfall_paise else "SUBMIT_ADDITIONAL_EVIDENCE"
    if role == "BUYER":
        if status == "AWAITING_BUYER_EVIDENCE":
            if order.buyer_evidence_status == "SUBMITTED":
                return "WAIT_FOR_EVIDENCE_CHECK"
            return "PAY_AND_SUBMIT_EVIDENCE"
        if status == "AWAITING_SELLER_EVIDENCE":
            return "WAIT_FOR_SELLER"
        if status in {"VERIFYING", "UNDER_REVIEW", "FROZEN"}:
            return "WAIT_FOR_VERIFICATION"
        return "OPEN_OWNED_ITEM" if status == "COMPLETED" else "NONE"
    if status == "AWAITING_BUYER_EVIDENCE":
        return "WAIT_FOR_BUYER"
    seller_can_submit = status == "AWAITING_SELLER_EVIDENCE" or (
        status == "FROZEN" and order.frozen_from_status == "AWAITING_SELLER_EVIDENCE"
    )
    if seller_can_submit:
        if order.seller_evidence_status == "SUBMITTED":
            return "WAIT_FOR_EVIDENCE_CHECK"
        if order.seller_evidence_status in {"NONE", "REJECTED"}:
            if seller_window == "NOT_YET":
                return "WAIT_FOR_LATE_WINDOW"
            if seller_window == "CLOSED":
                return "WAIT_FOR_VERIFICATION"
            return "SUBMIT_EVIDENCE"
    if status in {"AWAITING_SELLER_EVIDENCE", "VERIFYING", "UNDER_REVIEW", "FROZEN"}:
        return "WAIT_FOR_VERIFICATION"
    return "NONE"


def _message(order: Order, role: str, *, held: bool, shortfall: int | None) -> str:
    if shortfall is not None and order.status == "UNDER_REVIEW":
        return MESSAGE_UNDERPAID
    if role == "SELLER" and order.status == "COMPLETED":
        return MESSAGE_SALE_COMPLETED
    return MESSAGE_HELD if held else MESSAGES.get(order.status, "")


def _encode_cursor(created_at: datetime, row_id: uuid.UUID) -> str:
    raw = f"{created_at.isoformat()}|{row_id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        created, _, row_id = raw.partition("|")
        return datetime.fromisoformat(created), uuid.UUID(row_id)
    except (ValueError, UnicodeDecodeError, binascii.Error):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            details=[ErrorDetail(loc="query.cursor", type="invalid_cursor")],
        ) from None


async def release_listing(
    session: AsyncSession, order: Order, *, reason: str, actor: Actor
) -> bool:
    """Release the order's P5 hold. If the listing is no longer held by this order (a staff
    freeze took it over), nothing changes: the listing is not returned to discovery."""
    try:
        await lifecycle.release_hold(
            session,
            listing_id=order.listing_id,
            hold_token=order.hold_token,
            reason=reason,
            actor=actor,
        )
    except AppError as exc:
        if exc.code != ErrorCode.CONFLICT_STATE:
            raise
        logger.info("order_listing_not_held", extra={"order_id": order.public_id})
        return False
    return True


# D-155: how the reasons a buyer can give read for the seller.
CANCEL_REASON_TEXT: Final = {
    "DESTINATION_NOT_WORKING": "Payment details not working",
    "CHANGED_MIND": "The buyer changed their mind",
    "OTHER": "Other reason",
}


def cancellation_summary(reason_codes: list[str]) -> str:
    """The seller's reason line when a listing ends at its third buyer cancellation (owner,
    D-155): the reason most buyers chose; when no reason leads, every reason given, in the order
    the buyers gave them."""
    counts: dict[str, int] = {}
    for code in reason_codes:
        counts[code] = counts.get(code, 0) + 1
    ranked = sorted(counts, key=lambda code: (-counts[code], reason_codes.index(code)))
    texts = [CANCEL_REASON_TEXT.get(code, CANCEL_REASON_TEXT["OTHER"]) for code in ranked]
    if len(ranked) > 1 and counts[ranked[0]] == counts[ranked[1]]:
        return "; ".join(texts)
    return texts[0]


async def end_after_buyer_cancellations(
    session: AsyncSession, order: Order, *, actor: Actor
) -> bool:
    """After a buyer's cancellation returned the listing to BUY (D-109 item 4), end it when it
    has reached the policy's number of buyer cancellations (owner D-155: 3). A 29-minute expiry
    is not a cancellation. Its reserved capacity returns to the seller, who is told the reason
    most buyers chose. Returns whether the listing ended."""
    policy = await required(session, BUYER_CANCELLATIONS_KEY, ListingBuyerCancellations)
    reasons = list(
        (
            await session.execute(
                select(OrderCancellation.reason_code)
                .join(Order, Order.id == OrderCancellation.order_id)
                .where(
                    Order.listing_id == order.listing_id,
                    OrderCancellation.actor_type == "BUYER",
                )
                .order_by(OrderCancellation.created_at, OrderCancellation.id)
            )
        ).scalars()
    )
    if len(reasons) < policy.value.ends_after:
        return False
    if not await lifecycle.end_published(
        session, listing_id=order.listing_id, reason=lifecycle.BUYER_CANCELLATIONS, actor=actor
    ):
        return False
    listing_public = (
        await session.execute(select(Listing.public_id).where(Listing.id == order.listing_id))
    ).scalar_one()
    summary = cancellation_summary(reasons)
    await enqueue_event(
        session,
        aggregate_type="listing",
        aggregate_id=listing_public,
        event_type="listing.ended_cancellations",
        payload={
            "listing_id": listing_public,
            "cancellations": len(reasons),
            "summary": summary,
            "product_deleted": await product_deleted_with(session, order.listing_id),
        },
    )
    await record_audit(
        session,
        actor=actor,
        action="listing.ended_buyer_cancellations",
        resource_type="listing",
        resource_id=listing_public,
        after={"cancellations": len(reasons), "reasons": reasons},
    )
    return True


class OrderService:
    def __init__(
        self,
        db: Database,
        auth_services: AuthServices,
        storage: StorageServices | None,
        settings: Settings,
        vault: PaymentDataVault | None,
    ) -> None:
        self._db = db
        self._auth = auth_services
        self._storage = storage
        self._settings = settings
        self._vault = vault

    # ---- create (T3) -----------------------------------------------------------------------
    async def create_order(
        self,
        session: AsyncSession,
        auth: AuthContext,
        *,
        listing_public_id: str,
        payment_route: str,
    ) -> OrderOut:
        if self._vault is None:
            logger.error("payment_vault_unavailable")
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        await self._auth.rate_limiter.hit(
            "orders.create.user",
            auth.user_public_id,
            limit=self._settings.order_create_limit_per_user_per_hour,
            window_seconds=_HOUR,
        )
        now = self._auth.clock()
        listing = (
            await session.execute(
                select(Listing).where(Listing.public_id == public_id(listing_public_id, "LST"))
            )
        ).scalar_one_or_none()
        if listing is None or listing.status not in {"PUBLISHED", "LOCKED"}:
            raise AppError(ErrorCode.NOT_FOUND)
        if listing.seller_user_id == auth.user_id:
            raise AppError(ErrorCode.LISTING_UNAVAILABLE)
        await _check_pair_daily_limit(session, auth.user_id, listing.seller_user_id, now)
        try:
            await BillingRouter().route(session)  # V1: always manual external payment (§90)
        except ExternalProviderUnavailableError as exc:
            logger.warning("order creation refused: external provider flag on, no provider")
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE) from exc
        manual = await required(session, MANUAL_PAYMENT_KEY, ManualPaymentPolicy)
        # Q-040 (D-067): the consent version the buyer's `can_buy` was checked against. The
        # order's later steps (evidence, statements) are judged by this snapshot, so a
        # newer terms version never strands an order already in progress.
        consent = await get_current_policy(session, CONSENT_POLICY_KEY)
        if consent is None:
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        consent_version = consent[0]
        fee = await required(session, FEE_KEY, MarketplaceFee)
        destinations = await usable_destinations(session, listing.id, route=payment_route)
        destination = await lock_usable_destination(session, destinations)
        if destination is None:
            raise AppError(ErrorCode.PAYMENT_ROUTE_UNAVAILABLE)
        rewards = await snapshot_rewards(
            session, listing_id=listing.id, product_id=listing.product_id, now=now
        )
        order_id = uuid7()
        lock_expires_at = now + timedelta(seconds=manual.value.order_lock_seconds)
        actor = user_actor(auth)
        grant = await lifecycle.hold_listing(
            session,
            listing_id=listing.id,
            buyer_user_id=auth.user_id,
            hold_reference=order_id,
            expires_at=lock_expires_at,
            actor=actor,
        )
        amount = listing.price_paise
        purchase_reward = rewards.purchase_reward(amount)
        order_public_id = await insert_with_public_id(
            session,
            "ORD",
            lambda pid: pg_insert(Order).values(
                id=order_id,
                public_id=pid,
                buyer_user_id=auth.user_id,
                seller_user_id=listing.seller_user_id,
                listing_id=listing.id,
                product_id=listing.product_id,
                product_version_id=listing.product_version_id,
                listing_type=listing.listing_type,
                source_license_id=listing.source_license_id,
                amount_paise=amount,
                payment_route=payment_route,
                hold_token=grant.hold_token,
                licence_type_code=listing.licence_type_code,
                licence_type_policy_version=listing.licence_type_policy_version,
                reward_config_snapshot=rewards.as_json(),
                reward_policy_version=rewards.policy_version,
                purchase_reward_paise=purchase_reward,
                seller_bonus_paise=rewards.seller_bonus_paise,
                order_policy_version=manual.version,
                consent_policy_version=consent_version,
                fee_policy_version=fee.version,
                lock_expires_at=lock_expires_at,
            ),
            constraint="uq_orders_public_id",
        )
        await session.execute(
            pg_insert(ManualPaymentInstruction).values(
                id=uuid7(),
                order_id=order_id,
                destination_id=destination.id,
                seller_user_id=listing.seller_user_id,
                route=destination.type,
                beneficiary_name=destination.beneficiary_name,
                account_number_encrypted=destination.account_number_encrypted,
                account_last4=destination.account_last4,
                ifsc=destination.ifsc,
                upi_vpa_encrypted=destination.upi_vpa_encrypted,
                upi_vpa_masked=destination.upi_vpa_masked,
                qr_upload_id=destination.qr_upload_id,
                data_key_version=destination.data_key_version,
                amount_paise=amount,
                order_public_id=order_public_id,
                expires_at=lock_expires_at,
            )
        )
        # D-057: gross = the order amount, platform fee and system/payment charge from the
        # versioned fee policy (both ₹0 in V1), net = gross - fee - charge. Never rewritten.
        platform_fee = (
            apply_rate_bps(amount, fee.value.platform_fee_bps) + fee.value.platform_fee_fixed_paise
        )
        charge = fee.value.system_payment_charge_paise
        settlement_id = uuid7()
        await insert_with_public_id(
            session,
            "STL",
            lambda pid: pg_insert(Settlement).values(
                id=settlement_id,
                public_id=pid,
                order_id=order_id,
                seller_user_id=listing.seller_user_id,
                gross_entitlement_paise=amount,
                platform_fee_paise=platform_fee,
                system_payment_charge_paise=charge,
                net_entitlement_paise=amount - platform_fee - charge,
                fee_policy_version=fee.version,
            ),
            constraint="uq_settlements_public_id",
        )
        await session.execute(
            pg_insert(SettlementEvent).values(
                id=uuid7(),
                settlement_id=settlement_id,
                from_status=None,
                to_status="PENDING_BUYER_EVIDENCE",
                reason="ORDER_CREATED",
                actor=actor_label(actor),
            )
        )
        await add_history(
            session,
            order_id,
            from_status=None,
            to_status="AWAITING_BUYER_EVIDENCE",
            actor=actor,
            reason="ORDER_CREATED",
        )
        await record_audit(
            session,
            actor=actor,
            action="order.created",
            resource_type="order",
            resource_id=order_public_id,
            after={
                "listing_id": listing.public_id,
                "amount_paise": amount,
                "payment_route": payment_route,
                "destination_id": destination.public_id,
                "lock_expires_at": lock_expires_at.isoformat(),
            },
        )
        await enqueue_event(
            session,
            aggregate_type="order",
            aggregate_id=order_public_id,
            event_type="order.created",
            payload={"order_id": order_public_id, "listing_id": listing.public_id},
        )
        order = (await session.execute(select(Order).where(Order.id == order_id))).scalar_one()
        return await self.order_view(session, order, auth)

    # ---- reads -----------------------------------------------------------------------------
    async def get_order(self, auth: AuthContext, order_public_id: str) -> OrderOut:
        async with self._db.transaction() as session:
            order = await order_for_party(session, auth, order_public_id)
            return await self.order_view(session, order, auth)

    async def list_orders(
        self, auth: AuthContext, *, role: str | None, cursor: str | None, limit: int
    ) -> OrderListOut:
        async with self._db.transaction() as session:
            parties = {
                None: or_(
                    Order.buyer_user_id == auth.user_id, Order.seller_user_id == auth.user_id
                ),
                "BUYER": Order.buyer_user_id == auth.user_id,
                "SELLER": Order.seller_user_id == auth.user_id,
            }
            statement = (
                select(Order, Product.title)
                .join(Product, Product.id == Order.product_id)
                .where(parties[role])
                .order_by(Order.created_at.desc(), Order.id.desc())
                .limit(limit + 1)
            )
            if cursor is not None:
                created, row_id = _decode_cursor(cursor)
                statement = statement.where(tuple_(Order.created_at, Order.id) < (created, row_id))
            rows = (await session.execute(statement)).all()
            items = [
                await self._summary(session, order, title, auth) for order, title in rows[:limit]
            ]
        next_cursor = None
        if len(rows) > limit:
            last = rows[limit - 1][0]
            next_cursor = _encode_cursor(last.created_at, last.id)
        return OrderListOut(items=items, next_cursor=next_cursor)

    async def _summary(
        self, session: AsyncSession, order: Order, title: str, auth: AuthContext
    ) -> OrderSummaryOut:
        status = await self._status(session, order, auth)
        role = role_of(order, auth)
        licence = (
            await licence_for_order(session, order.id, auth.user_id) if role == "BUYER" else None
        )
        return OrderSummaryOut(
            order_id=order.public_id,
            role=role,  # type: ignore[arg-type]
            status=order.status,
            next_action=status.next_action,
            title=title,
            amount=_money(order.amount_paise),
            payment_route=order.payment_route,  # type: ignore[arg-type]
            lock_expires_at=order.lock_expires_at,
            seller_evidence_deadline=await self._seller_deadline(session, order, role),
            settlement_status=await self._settlement_status(session, order, role),
            license_id=licence.license_id if licence else None,
            licence_type_code=licence.licence_type_code if licence else None,
            resale_eligible=licence.resale_eligible if licence else None,
            created_at=order.created_at,
        )

    async def _seller_deadline(
        self, session: AsyncSession, order: Order, role: str
    ) -> datetime | None:
        """When the first deduction falls if the seller's evidence has not arrived (D-3). The
        clock is the server's own; the app only shows it."""
        clock = order.seller_evidence_clock_started_at
        waiting = order.status == "AWAITING_SELLER_EVIDENCE" or (
            order.status == "FROZEN" and order.frozen_from_status == "AWAITING_SELLER_EVIDENCE"
        )
        if role != "SELLER" or clock is None or not waiting:
            return None
        if order.seller_evidence_status not in {"NONE", "REJECTED"}:
            return None
        timeouts = await required(session, SELLER_TIMEOUTS_KEY, SellerTimeoutPolicy)
        return clock + timedelta(hours=timeouts.value.freeze_after_hours)

    async def _seller_window(
        self, session: AsyncSession, order: Order, role: str
    ) -> SellerWindow | None:
        """The D-119 window for a seller who still owes evidence, else ``None``."""
        clock = order.seller_evidence_clock_started_at
        waiting = order.status == "AWAITING_SELLER_EVIDENCE" or (
            order.status == "FROZEN" and order.frozen_from_status == "AWAITING_SELLER_EVIDENCE"
        )
        if role != "SELLER" or clock is None or not waiting:
            return None
        if order.seller_evidence_status not in {"NONE", "REJECTED"}:
            return None
        timeouts = await required(session, SELLER_TIMEOUTS_KEY, SellerTimeoutPolicy)
        return timeouts.value.seller_window(clock, self._auth.clock())

    @staticmethod
    def _late_window_out(window: SellerWindow | None) -> LateWindowOut | None:
        if window is None or window.state == "ON_TIME" or window.opens_at is None:
            return None
        return LateWindowOut(
            state=window.state,
            opens_at=window.opens_at,
            closes_at=window.closes_at,  # type: ignore[arg-type]
        )

    async def _settlement_status(
        self, session: AsyncSession, order: Order, role: str
    ) -> str | None:
        if role != "SELLER":
            return None
        return (
            await session.execute(select(Settlement.status).where(Settlement.order_id == order.id))
        ).scalar_one_or_none()

    async def verification_status(
        self, auth: AuthContext, order_public_id: str
    ) -> VerificationStatusOut:
        async with self._db.transaction() as session:
            order = await order_for_party(session, auth, order_public_id)
            return await self._status(session, order, auth)

    async def _status(
        self, session: AsyncSession, order: Order, auth: AuthContext
    ) -> VerificationStatusOut:
        from strading.payments.verification import verification_held  # noqa: PLC0415 - cycle

        requested, shortfall, _case = await self._review_request(session, order.id)
        held = await verification_held(session, order)
        role = role_of(order, auth)
        shortfall = shortfall if role == "BUYER" else None
        window = await self._seller_window(session, order, role)
        return VerificationStatusOut(
            order_id=order.public_id,
            status=order.status,
            message=_message(order, role, held=held, shortfall=shortfall),
            buyer_evidence_status=order.buyer_evidence_status,  # type: ignore[arg-type]
            seller_evidence_status=order.seller_evidence_status,  # type: ignore[arg-type]
            next_action=next_action(
                order,
                role,
                review_requested_from=requested,
                held=held,
                shortfall_paise=shortfall,
                seller_window=None if window is None else window.state,
            ),
        )

    async def request_help(
        self, session: AsyncSession, auth: AuthContext, order_public_id: str
    ) -> VerificationStatusOut:
        """A party explicitly asks staff to review a held order (owner, D-068). This is the only
        consumer path towards payment review; a mismatch alone never opens it. The request is
        recorded here; the order-jobs worker opens the case and moves the order."""
        from strading.payments.verification import record_help_request  # noqa: PLC0415 - cycle

        order = await order_for_party(session, auth, order_public_id, lock=True)
        recorded = await record_help_request(
            session, order, requested_by=role_of(order, auth), actor=user_actor(auth)
        )
        status = await self._status(session, order, auth)
        if recorded:
            # P9 (§63, D-078): the help request continues as a Customer Care conversation.
            from strading.support.tickets import open_linked_ticket  # noqa: PLC0415 - cycle

            role = role_of(order, auth)
            await open_linked_ticket(
                session,
                user_id=auth.user_id,
                user_public_id=auth.user_public_id,
                source="PAYMENT_HELP_REQUEST",
                source_ref=f"{order.public_id}:{role}",
                category="PAYMENT",
                subject="Payment verification help",
                body=f"I asked for help with the payment verification of order {order.public_id}.",
                related_order_id=order.id,
            )
            return status.model_copy(
                update={"message": MESSAGE_HELP_REQUESTED, "next_action": "WAIT_FOR_VERIFICATION"}
            )
        return status

    async def _review_request(
        self, session: AsyncSession, order_id: uuid.UUID
    ) -> tuple[str | None, int | None, str | None]:
        """Who staff (or an underpayment, D-080 item 7) asked for more evidence, the amount the
        buyer still has to pay, if any, and the case the evidence goes to."""
        row = (
            await session.execute(
                select(
                    PaymentReviewCase.requested_party,
                    PaymentReviewCase.payment_shortfall_paise,
                    PaymentReviewCase.public_id,
                ).where(
                    PaymentReviewCase.order_id == order_id,
                    PaymentReviewCase.status == "AWAITING_EVIDENCE",
                )
            )
        ).one_or_none()
        return (None, None, None) if row is None else (row[0], row[1], row[2])

    async def order_view(self, session: AsyncSession, order: Order, auth: AuthContext) -> OrderOut:
        role = role_of(order, auth)
        title = (
            await session.execute(select(Product.title).where(Product.id == order.product_id))
        ).scalar_one()
        listing_public_id = (
            await session.execute(select(Listing.public_id).where(Listing.id == order.listing_id))
        ).scalar_one()
        product_public_id = (
            await session.execute(select(Product.public_id).where(Product.id == order.product_id))
        ).scalar_one()
        from strading.payments.verification import verification_held  # noqa: PLC0415 - cycle

        requested, shortfall, case_id = await self._review_request(session, order.id)
        shortfall = shortfall if role == "BUYER" else None
        held = await verification_held(session, order)
        window = await self._seller_window(session, order, role)
        instruction = await self._instruction(session, order, role, shortfall=shortfall)
        completed = order.status == "COMPLETED"
        pending = order.status in PENDING_DISPLAY or order.status == "FROZEN"
        return OrderOut(
            order_id=order.public_id,
            role=role,  # type: ignore[arg-type]
            status=order.status,
            message=_message(order, role, held=held, shortfall=shortfall),
            next_action=next_action(
                order,
                role,
                review_requested_from=requested,
                held=held,
                shortfall_paise=shortfall,
                seller_window=None if window is None else window.state,
            ),
            listing_id=listing_public_id,
            product_id=product_public_id,
            title=title,
            amount=_money(order.amount_paise),
            payment_route=order.payment_route,  # type: ignore[arg-type]
            purchase_reward=_money(order.purchase_reward_paise) if role == "BUYER" else None,
            seller_bonus=_money(order.seller_bonus_paise) if role == "SELLER" else None,
            outstanding_penalty=(
                OutstandingPenaltyOut(
                    penalty=_money(order.outstanding_penalty_paise),
                    total_obligation=_money(order.amount_paise + order.outstanding_penalty_paise),
                    payable_to_seller=_money(order.amount_paise),
                )
                if role == "BUYER" and order.outstanding_penalty_paise > 0
                else None
            ),
            payment_shortfall=None if shortfall is None else _money(shortfall),
            pending=PendingOut(
                product_access=pending and not completed,
                licence=pending and not completed,
                reward=pending and not completed,
                resale_capacity=pending and not completed,
            ),
            buyer_evidence_status=order.buyer_evidence_status,  # type: ignore[arg-type]
            seller_evidence_status=order.seller_evidence_status,  # type: ignore[arg-type]
            lock_expires_at=order.lock_expires_at,
            instruction=instruction,
            review_request=(
                "Please send the additional evidence requested for this order."
                if requested == role
                else None
            ),
            review_case_id=case_id if requested == role else None,
            seller_evidence_deadline=await self._seller_deadline(session, order, role),
            seller_late_window=self._late_window_out(window),
            settlement_status=await self._settlement_status(session, order, role),
            created_at=order.created_at,
            completed_at=order.completed_at,
            cancelled_at=order.cancelled_at,
            expired_at=order.expired_at,
            rejected_at=order.rejected_at,
        )

    async def _instruction(
        self, session: AsyncSession, order: Order, role: str, *, shortfall: int | None = None
    ) -> InstructionOut | None:
        row = (
            await session.execute(
                select(ManualPaymentInstruction).where(
                    ManualPaymentInstruction.order_id == order.id
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        # The full details are shown to the buyer while they still have to pay: before the
        # first payment, and after an underpayment until the rest is paid (D-080 item 7).
        reveal = (
            role == "BUYER"
            and (
                order.status == "AWAITING_BUYER_EVIDENCE"
                or (order.status == "UNDER_REVIEW" and shortfall is not None)
            )
            and self._vault is not None
        )
        account = vpa = qr_url = None
        if reveal and self._vault is not None:
            if row.account_number_encrypted is not None:
                account = self._vault.reveal(
                    "account_number", row.account_number_encrypted, row.data_key_version
                )
            if row.upi_vpa_encrypted is not None:
                vpa = self._vault.reveal("upi_vpa", row.upi_vpa_encrypted, row.data_key_version)
            if row.qr_upload_id is not None and self._storage is not None:
                file = (
                    await session.execute(
                        select(EvidenceFile.bucket, EvidenceFile.object_key).where(
                            EvidenceFile.upload_id == row.qr_upload_id,
                            EvidenceFile.status == "CLEAN",
                        )
                    )
                ).one_or_none()
                if file is not None:
                    qr_url = self._storage.signer.signed_get(
                        bucket=file.bucket,
                        key=file.object_key,
                        ttl=timedelta(seconds=self._settings.qr_url_ttl_seconds),
                    )
        return InstructionOut(
            route=row.route,  # type: ignore[arg-type]
            amount=_money(row.amount_paise),
            order_id=row.order_public_id,
            beneficiary_name=row.beneficiary_name,
            account_number=account,
            account_last4=row.account_last4,
            ifsc=row.ifsc,
            upi_vpa=vpa,
            upi_vpa_masked=row.upi_vpa_masked,
            qr_url=qr_url,
            expires_at=row.expires_at,
        )

    # ---- cancel (T6, §17) ---------------------------------------------------------------------
    async def cancel(
        self,
        session: AsyncSession,
        auth: AuthContext,
        order_public_id: str,
        *,
        reason_code: str,
        reason_text: str | None,
    ) -> OrderOut:
        order = await order_for_party(session, auth, order_public_id, lock=True)
        if order.buyer_user_id != auth.user_id:
            raise AppError(ErrorCode.FORBIDDEN)
        if order.status != "AWAITING_BUYER_EVIDENCE":
            # D-055 item b: after the buyer's evidence, cancellation is staff handling only.
            raise AppError(
                ErrorCode.CONFLICT_STATE,
                "This order can no longer be cancelled here. Please contact support.",
            )
        policy = await required(session, CANCELLATION_KEY, CancellationPolicy)
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"cancellations:{auth.user_id}"},
        )
        now = self._auth.clock()
        recent = (
            await session.execute(
                select(func.count())
                .select_from(OrderCancellation)
                .where(
                    OrderCancellation.buyer_user_id == auth.user_id,
                    OrderCancellation.actor_type == "BUYER",
                    OrderCancellation.created_at
                    > now - timedelta(seconds=policy.value.window_seconds),
                )
            )
        ).scalar_one()
        if recent >= policy.value.max_buyer_cancellations:
            raise AppError(
                ErrorCode.CANCEL_LIMIT_REACHED, retry_after_seconds=policy.value.window_seconds
            )
        instruction = (
            await session.execute(
                select(ManualPaymentInstruction.destination_id).where(
                    ManualPaymentInstruction.order_id == order.id
                )
            )
        ).scalar_one()
        actor = user_actor(auth)
        await session.execute(
            pg_insert(OrderCancellation).values(
                id=uuid7(),
                order_id=order.id,
                buyer_user_id=auth.user_id,
                actor_type="BUYER",
                reason_code=reason_code,
                reason_text=reason_text,
                destination_id=instruction if reason_code == "DESTINATION_NOT_WORKING" else None,
            )
        )
        await move_order(
            session,
            order,
            "CANCELLED",
            actor=actor,
            reason=f"BUYER_{reason_code}",
            values={"cancelled_at": func.now()},
        )
        if await release_listing(session, order, reason="ORDER_CANCELLED", actor=actor):
            await end_after_buyer_cancellations(session, order, actor=actor)
        if reason_code == "DESTINATION_NOT_WORKING":
            await report_not_working(
                session,
                destination_id=instruction,
                order_id=order.id,
                buyer_user_id=auth.user_id,
                now=now,
            )
        await session.refresh(order)
        return await self.order_view(session, order, auth)
