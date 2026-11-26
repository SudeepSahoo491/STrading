"""SettlementFinalizationService: the one §56 purchase-completion transaction.

Called only (a) by the verification service when every D-060 control passed, or (b) by a staff
approval (D-058 item d; the endpoint is P10). It runs inside the caller's transaction with the
order row locked, and **re-checks every precondition immediately before writing** (D-060):

* the order is ``VERIFYING`` (automatic) or ``UNDER_REVIEW`` (staff) and not yet finalized;
* the buyer's and the seller's evidence are both accepted (D-059 item a: never without the
  seller's evidence);
* the amount received covers the order amount, and the automatic path completes only an exact
  amount (an underpayment is never completed; an overpayment needs staff, D-060);
* the buyer and the seller are active, the product is approved, the listing is still held by
  this order, and a resold licence is still active and held by the seller.

Then, in order: the ``VERIFIED`` history row, the verification record, the payment (a UTR backs
at most one completed order), ``COMPLETED``, the settlement ``VERIFIED`` → ``COMPLETED``
(D-061), the licence (a new licence, or the §6 transfer chain for a resale), the owned item, the
P5 sale completion (capacity consumed, listing ``SOLD``), the buyer's purchase reward and the
seller's ₹5 (D-037, D-062 item 1) from the order's snapshot, the same ₹5 as the seller's
capacity credit (D-065), the buyer's capacity lot under the D-049 item 13 contract, and the
outbox events. An overpayment approved by staff is recorded, never deducted (D-066). Nothing is
finalized anywhere else.

P7 adds, in the same transaction: the licence's platform terms version (the TERMS document
version of the consent policy the order was placed under, D-067, D-072) and, when the buyer
has a recorded referrer, the ``PENDING`` one-level referral commission (§20, §21; D-069),
confirmed 7 days later by the order-jobs worker.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.auth.capabilities import CONSENT_POLICY_KEY
from strading.auth.capabilities import parse_policy as parse_consent_policy
from strading.behaviour import points
from strading.behaviour.policies import RECOVERY_KEY, RecoveryPolicy
from strading.core.errors import AppError
from strading.core.ids import uuid7
from strading.db.models.evidence import (
    OwnedItem,
    Payment,
    PaymentEvidenceSubmission,
    PaymentReviewCase,
    TransactionVerificationRecord,
)
from strading.db.models.identity import User
from strading.db.models.licences import LicenceTransferEvent, License, LicenseStatusEvent
from strading.db.models.listings import Listing
from strading.db.models.orders import Order
from strading.db.models.products import LIVE_PRODUCT_STATUSES, Product, ProductVersion
from strading.db.models.rewards import RewardLedgerEntry
from strading.db.public_ids import insert_with_public_id, violated_constraint
from strading.listings import capacity, lifecycle
from strading.listings.policies import LicenceTypes, parse_licence_types
from strading.ops.outbox import enqueue_event
from strading.orders.evidence import verification_event
from strading.orders.policies import required
from strading.orders.rewards import RewardSnapshot
from strading.orders.transitions import add_history, move_order, set_settlement
from strading.products.policies import LICENCE_TYPES_KEY
from strading.referrals import commissions
from strading.runtime_config import get_policy_version

logger = logging.getLogger(__name__)

VerifiedBy = Literal["SYSTEM_MATCH", "STAFF"]


class FinalizationBlockedError(Exception):
    """A §56 precondition failed. ``reason`` is an internal code; the order goes to review."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True, slots=True)
class FinalizationRequest:
    verified_by: VerifiedBy
    actor: Actor
    amount_received_paise: int
    staff_id: str | None = None
    adapter: Literal["EVIDENCE_MATCH", "MANUAL_REVIEW"] = "EVIDENCE_MATCH"
    matcher_version: str | None = None
    # D-153 (owner): SUPER_ADMIN completes an order whose seller window closed without the
    # seller's evidence. Staff only; the seller then gets no sale reward and no recovery.
    seller_evidence_waived: bool = False


@dataclass(frozen=True, slots=True)
class FinalizationOutcome:
    payment_public_id: str
    license_public_id: str
    purchase_reward_paise: int
    seller_bonus_paise: int
    lot_public_id: str | None
    overpayment_paise: int


async def _accepted_utr(
    session: AsyncSession, order_id: uuid.UUID, *, seller_waived: bool = False
) -> str:
    rows = (
        await session.execute(
            select(PaymentEvidenceSubmission.role, PaymentEvidenceSubmission.utr_normalized).where(
                PaymentEvidenceSubmission.order_id == order_id,
                PaymentEvidenceSubmission.status == "ACCEPTED",
            )
        )
    ).all()
    roles = {row.role: row.utr_normalized for row in rows}
    if "BUYER" not in roles or ("SELLER" not in roles and not seller_waived):
        # D-059 item a: never complete without the seller's (and the buyer's) evidence, except
        # a SUPER_ADMIN decision after the seller's window closed (D-153).
        raise FinalizationBlockedError("EVIDENCE_NOT_ACCEPTED")
    return str(roles["BUYER"])


def _licence_hash(content: dict[str, object]) -> str:
    return hashlib.sha256(
        json.dumps(content, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


async def _licence_type(session: AsyncSession, order: Order) -> LicenceTypes:
    types = parse_licence_types(
        await get_policy_version(session, LICENCE_TYPES_KEY, order.licence_type_policy_version)
    )
    if types is None or order.licence_type_code not in types.codes:
        raise FinalizationBlockedError("LICENCE_TYPE_UNAVAILABLE")
    return types


async def _check_preconditions(
    session: AsyncSession, order: Order, request: FinalizationRequest
) -> str:
    if order.status not in {"VERIFYING", "UNDER_REVIEW"}:
        raise FinalizationBlockedError("ORDER_NOT_VERIFIABLE")
    already = await session.execute(select(Payment.id).where(Payment.order_id == order.id))
    if already.first() is not None:
        raise FinalizationBlockedError("ALREADY_FINALIZED")
    if request.seller_evidence_waived and request.verified_by != "STAFF":
        raise FinalizationBlockedError("SELLER_EVIDENCE_REQUIRED")
    utr = await _accepted_utr(session, order.id, seller_waived=request.seller_evidence_waived)
    if request.amount_received_paise < order.amount_paise:
        raise FinalizationBlockedError("UNDERPAYMENT")
    if (
        request.verified_by == "SYSTEM_MATCH"
        and request.amount_received_paise != order.amount_paise
    ):
        raise FinalizationBlockedError("AMOUNT_NOT_EXACT")
    statuses = dict(
        (
            await session.execute(
                select(User.id, User.status).where(
                    User.id.in_((order.buyer_user_id, order.seller_user_id))
                )
            )
        ).all()
    )
    if (
        statuses.get(order.buyer_user_id) != "ACTIVE"
        or statuses.get(order.seller_user_id) != "ACTIVE"
    ):
        raise FinalizationBlockedError("ACCOUNT_RESTRICTED")
    product_status = (
        await session.execute(select(Product.status).where(Product.id == order.product_id))
    ).scalar_one()
    if product_status not in LIVE_PRODUCT_STATUSES:  # D-156: resale of a retired product
        raise FinalizationBlockedError("PRODUCT_RESTRICTED")
    listing = (
        await session.execute(
            select(Listing.status, Listing.hold_token).where(Listing.id == order.listing_id)
        )
    ).one()
    if listing.status != "LOCKED" or listing.hold_token != order.hold_token:
        raise FinalizationBlockedError("LISTING_NOT_HELD")
    if order.source_license_id is not None:
        source = (
            await session.execute(
                select(License.status, License.grantee_user_id, License.resale_allowed)
                .where(License.id == order.source_license_id)
                .with_for_update()
            )
        ).one()
        if (
            source.status != "ACTIVE"
            or source.grantee_user_id != order.seller_user_id
            or not source.resale_allowed
        ):
            raise FinalizationBlockedError("SOURCE_LICENCE_NOT_ACTIVE")
    return utr


async def _platform_terms_version(session: AsyncSession, order: Order) -> str:
    """The platform TERMS version the order was placed under (D-067 in-flight rule)."""
    params = await get_policy_version(session, CONSENT_POLICY_KEY, order.consent_policy_version)
    policy = parse_consent_policy(params)
    if policy is not None and "TERMS" in policy.documents:
        return policy.documents["TERMS"]
    return f"consent-policy-v{order.consent_policy_version}"


async def _issue_licence(
    session: AsyncSession, order: Order, *, actor: Actor, payment_public_id: str
) -> tuple[uuid.UUID, str]:
    types = await _licence_type(session, order)
    terms_version = await _platform_terms_version(session, order)
    licence_type = types.codes[order.licence_type_code]
    file_hash = (
        await session.execute(
            select(ProductVersion.file_hash_sha256).where(
                ProductVersion.id == order.product_version_id
            )
        )
    ).scalar_one()
    licence_id = uuid7()
    content: dict[str, object] = {
        "product_version_id": str(order.product_version_id),
        "grantee": str(order.buyer_user_id),
        "grantor": str(order.seller_user_id),
        "order_id": str(order.id),
        "licence_type_code": order.licence_type_code,
        "licence_type_policy_version": order.licence_type_policy_version,
        "permitted_actions": list(licence_type.permitted_actions),
        "resale_allowed": licence_type.resale_allowed,
        "transfer_allowed": licence_type.transfer_allowed,
        "product_file_hash": file_hash,
        "parent_license_id": None
        if order.source_license_id is None
        else str(order.source_license_id),
        "licence_version": 1,
        "platform_terms_version": terms_version,
    }
    licence_public_id = await insert_with_public_id(
        session,
        "LIC",
        lambda pid: pg_insert(License).values(
            id=licence_id,
            public_id=pid,
            product_id=order.product_id,
            product_version_id=order.product_version_id,
            grantor_user_id=order.seller_user_id,
            grantee_user_id=order.buyer_user_id,
            original_order_id=order.id,
            licence_type_code=order.licence_type_code,
            licence_type_policy_version=order.licence_type_policy_version,
            permitted_actions=list(licence_type.permitted_actions),
            resale_allowed=licence_type.resale_allowed,
            transfer_allowed=licence_type.transfer_allowed,
            derivative_creation_allowed=licence_type.derivative_creation_allowed,
            derivative_resale_allowed=licence_type.derivative_resale_allowed,
            product_file_hash=file_hash,
            licence_version=1,
            platform_terms_version=terms_version,
            licence_hash=_licence_hash(content),
            parent_license_id=order.source_license_id,
        ),
        constraint="uq_licenses_public_id",
    )
    await session.execute(
        pg_insert(LicenseStatusEvent).values(
            id=uuid7(),
            license_id=licence_id,
            from_status=None,
            to_status="ACTIVE",
            reason="PURCHASE_COMPLETED",
            actor=(actor.actor_id or actor.actor_type)[:64],
            order_id=order.id,
        )
    )
    if order.source_license_id is not None:
        # §6: the seller's licence is transferred, never rewritten; the chain is preserved.
        await session.execute(
            update(License)
            .where(License.id == order.source_license_id)
            .values(status="TRANSFERRED", updated_at=func.now())
        )
        await session.execute(
            pg_insert(LicenseStatusEvent).values(
                id=uuid7(),
                license_id=order.source_license_id,
                from_status="ACTIVE",
                to_status="TRANSFERRED",
                reason="RESOLD",
                actor=(actor.actor_id or actor.actor_type)[:64],
                order_id=order.id,
            )
        )
        await session.execute(
            pg_insert(LicenceTransferEvent).values(
                id=uuid7(),
                from_license_id=order.source_license_id,
                to_license_id=licence_id,
                previous_holder_user_id=order.seller_user_id,
                new_holder_user_id=order.buyer_user_id,
                order_id=order.id,
                transaction_ref=payment_public_id,
                product_version_id=order.product_version_id,
                licence_hash=_licence_hash(content),
                status="COMPLETED",
            )
        )
        await session.execute(
            update(OwnedItem)
            .where(
                OwnedItem.license_id == order.source_license_id,
                OwnedItem.user_id == order.seller_user_id,
                OwnedItem.access_status == "ACTIVE",
            )
            .values(access_status="TRANSFERRED", updated_at=func.now(), revoked_at=func.now())
        )
    await session.execute(
        pg_insert(OwnedItem).values(
            id=uuid7(),
            user_id=order.buyer_user_id,
            product_id=order.product_id,
            product_version_id=order.product_version_id,
            order_id=order.id,
            license_id=licence_id,
            content_version_hash=file_hash,
        )
    )
    return licence_id, licence_public_id


async def _reward_entry(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    order: Order,
    source_type: str,
    entry_type: str,
    amount_paise: int,
    snapshot: RewardSnapshot,
    rate_bps: int | None,
    fixed_paise: int | None,
) -> None:
    await insert_with_public_id(
        session,
        "RWD",
        lambda pid: pg_insert(RewardLedgerEntry).values(
            id=uuid7(),
            public_id=pid,
            user_id=user_id,
            source_type=source_type,
            source_order_id=order.id,
            entry_type=entry_type,
            amount_paise=amount_paise,
            reward_policy_version=snapshot.policy_version,
            rate_bps=rate_bps,
            fixed_paise=fixed_paise,
            base_amount_paise=order.amount_paise,
            rounding=snapshot.rounding,
        ),
        constraint="uq_reward_ledger_public_id",
    )


def _completion_events(
    order: Order,
    licence_public_id: str,
    purchase_reward: int,
    seller_bonus: int,
    *,
    seller_waived: bool,
) -> list[tuple[str, dict[str, object]]]:
    events: list[tuple[str, dict[str, object]]] = [
        ("order.completed", {"order_id": order.public_id}),
        ("licence.issued", {"order_id": order.public_id, "license_id": licence_public_id}),
        ("reward.credited", {"order_id": order.public_id, "amount_paise": purchase_reward}),
    ]
    if not seller_waived:
        # Delivered to the seller's in-app message box as "Bonus for successful selling"
        # (D-062 item 1). D-153: none when the seller never sent evidence.
        events.append(
            ("seller.bonus_credited", {"order_id": order.public_id, "amount_paise": seller_bonus})
        )
    return events


async def finalize(
    session: AsyncSession, order: Order, request: FinalizationRequest
) -> FinalizationOutcome:
    """The §56 transaction body. Raises ``FinalizationBlockedError`` (writing nothing) if a
    precondition fails; the caller then sends the order to staff review."""
    utr = await _check_preconditions(session, order, request)
    actor = request.actor
    from_status = order.status
    record_id = uuid7()
    await session.execute(
        pg_insert(TransactionVerificationRecord).values(
            id=record_id,
            order_id=order.id,
            adapter=request.adapter,
            result="VERIFIED",
            matcher_version=request.matcher_version,
            amount_received_paise=request.amount_received_paise,
            decided_by_staff_id=request.staff_id,
        )
    )
    try:
        payment_public_id = await insert_with_public_id(
            session,
            "PAY",
            lambda pid: pg_insert(Payment).values(
                id=uuid7(),
                public_id=pid,
                order_id=order.id,
                amount_paise=order.amount_paise,
                amount_received_paise=request.amount_received_paise,
                utr_normalized=utr,
                verification_record_id=record_id,
                verified_by=request.verified_by,
                verified_by_staff_id=request.staff_id,
            ),
            constraint="uq_payments_public_id",
        )
    except IntegrityError as exc:
        if violated_constraint(exc) == "uq_payments_utr_normalized":
            raise FinalizationBlockedError("UTR_ALREADY_PAID") from None
        raise
    await add_history(
        session,
        order.id,
        from_status=from_status,
        to_status="VERIFIED",
        actor=actor,
        reason="VERIFIED",
    )
    await move_order(
        session,
        order,
        "COMPLETED",
        actor=actor,
        reason="PURCHASE_COMPLETED",
        values={"verified_at": func.now(), "completed_at": func.now()},
        mirror_settlement=False,
        history_from="VERIFIED",
    )
    # D-061 items c and g: VERIFIED then COMPLETED, together, in this transaction.
    await set_settlement(session, order.id, "VERIFIED", actor=actor, reason="PAYMENT_VERIFIED")
    await set_settlement(session, order.id, "COMPLETED", actor=actor, reason="PURCHASE_COMPLETED")
    licence_id, licence_public_id = await _issue_licence(
        session, order, actor=actor, payment_public_id=payment_public_id
    )
    await lifecycle.complete_sale(
        session,
        listing_id=order.listing_id,
        hold_token=order.hold_token,
        sale_order_id=order.id,
        actor=actor,
    )
    snapshot = RewardSnapshot.from_json(order.reward_config_snapshot)
    purchase_reward = snapshot.purchase_reward(order.amount_paise)
    # D-153: no sale reward for a seller who never sent evidence.
    seller_bonus = 0 if request.seller_evidence_waived else snapshot.seller_bonus_paise
    await _reward_entry(
        session,
        user_id=order.buyer_user_id,
        order=order,
        source_type="ORDER_PURCHASE",
        entry_type="PURCHASE_REWARD",
        amount_paise=purchase_reward,
        snapshot=snapshot,
        rate_bps=snapshot.rate_bps,
        fixed_paise=snapshot.fixed_paise,
    )
    if seller_bonus > 0:
        await _reward_entry(
            session,
            user_id=order.seller_user_id,
            order=order,
            source_type="SELLER_EVIDENCE",
            entry_type="SELLER_EVIDENCE_REWARD",
            amount_paise=snapshot.seller_bonus_paise,
            snapshot=snapshot,
            rate_bps=None,
            fixed_paise=snapshot.seller_bonus_paise,
        )
        # D-065: the earned ₹5 also feeds the seller's resale capacity, once per order.
        await capacity.credit_capacity(
            session,
            user_id=order.seller_user_id,
            source="SELLER_SALE_REWARD",
            source_ref=order.id,
            amount_paise=snapshot.seller_bonus_paise,
            reason=f"Successful-sale reward for order {order.public_id}",
        )
    lot_public_id = await capacity.issue_lot_for_completed_purchase(
        session,
        capacity.CompletedPurchase(
            order_id=order.id,
            order_status="COMPLETED",
            buyer_user_id=order.buyer_user_id,
            license_id=licence_id,
            purchase_amount_paise=order.amount_paise,
            reward_paise=purchase_reward,
            reward_policy_version=snapshot.policy_version,
        ),
        actor=actor,
    )
    if lot_public_id is None:
        # D-150 (owner 2026-11-22): a purchase without a resale right creates no lot (D-049
        # item 7), but its price still raises the buyer's selling capacity, once per order; a
        # database guard ties it to the completed order's own amount.
        await capacity.credit_capacity(
            session,
            user_id=order.buyer_user_id,
            source="PURCHASE_PRICE",
            source_ref=order.id,
            amount_paise=order.amount_paise,
            reason=f"Purchase of order {order.public_id}",
        )
    if lot_public_id is None and purchase_reward > 0:
        # D-147 (owner 2026-11-22): so does its purchase reward, as its own credit, once per
        # order; a database guard ties it to the reward entry above.
        await capacity.credit_capacity(
            session,
            user_id=order.buyer_user_id,
            source="PURCHASE_REWARD",
            source_ref=order.id,
            amount_paise=purchase_reward,
            reason=f"Purchase reward for order {order.public_id}",
        )
    # P8 (owner D-076 item 3): +0.1 behaviour recovery for the buyer's completed purchase and
    # for the seller, whose evidence was accepted and is verified by this completion; capped per
    # UTC day and at 10.0. A missing recovery policy blocks finalization (fail closed).
    try:
        recovery = (await required(session, RECOVERY_KEY, RecoveryPolicy)).value
    except AppError as exc:
        raise FinalizationBlockedError("BEHAVIOUR_POLICY_UNAVAILABLE") from exc
    parties: dict[uuid.UUID, str] = {
        row.id: row.public_id
        for row in await session.execute(
            select(User.id, User.public_id).where(
                User.id.in_((order.buyer_user_id, order.seller_user_id))
            )
        )
    }
    recovered = {}
    recipients = [(order.buyer_user_id, points.RECOVERY_PURCHASE)]
    if not request.seller_evidence_waived:  # D-153: no recovery without the seller's evidence
        recipients.append((order.seller_user_id, points.RECOVERY_SALE))
    for user_id, rule_code in recipients:
        recovered[rule_code] = await points.award_recovery(
            session,
            user_id=user_id,
            user_public_id=parties[user_id],
            order_id=order.id,
            order_public_id=order.public_id,
            rule_code=rule_code,
            policy=recovery,
            actor=actor,
        )
    # P7 (§20, §21; D-069): the buyer's one referrer earns a PENDING commission, never a
    # second level. A missing commission policy blocks finalization (fail closed).
    try:
        commission_public_id = await commissions.create_for_completed_order(
            session, order, actor=actor
        )
    except AppError as exc:
        raise FinalizationBlockedError("REFERRAL_POLICY_UNAVAILABLE") from exc
    # D-066 (owner): an over- or underpayment never adds or deducts anything automatically.
    # Only staff can approve an overpaid order; the excess is recorded (the payment row and the
    # audit below) and any correction is a manual admin adjustment after the person asks.
    overpaid = request.amount_received_paise - order.amount_paise
    await session.execute(
        update(PaymentReviewCase)
        .where(
            PaymentReviewCase.order_id == order.id,
            PaymentReviewCase.status.in_(("OPEN", "AWAITING_EVIDENCE")),
        )
        .values(
            status="RESOLVED_VERIFIED",
            closed_at=func.now(),
            decision_reason="Verified and completed",
        )
    )
    await verification_event(
        session,
        order.id,
        "ORDER_COMPLETED",
        actor=actor.actor_id or actor.actor_type,
        detail={"verified_by": request.verified_by},
    )
    for event_type, payload in _completion_events(
        order,
        licence_public_id,
        purchase_reward,
        snapshot.seller_bonus_paise,
        seller_waived=request.seller_evidence_waived,
    ):
        await enqueue_event(
            session,
            aggregate_type="order",
            aggregate_id=order.public_id,
            event_type=event_type,
            payload=payload,
        )
    await record_audit(
        session,
        actor=actor,
        action="order.finalized",
        resource_type="order",
        resource_id=order.public_id,
        after={
            "payment_id": payment_public_id,
            "license_id": licence_public_id,
            "verified_by": request.verified_by,
            "amount_received_paise": request.amount_received_paise,
            "purchase_reward_paise": purchase_reward,
            "seller_bonus_paise": seller_bonus,
            "seller_evidence_waived": request.seller_evidence_waived,
            "lot_id": lot_public_id,
            "overpayment_paise": max(overpaid, 0),  # recorded only, never deducted (D-066)
            "referral_commission_id": commission_public_id,
            "behaviour_recovery_tenths": recovered,
        },
    )
    return FinalizationOutcome(
        payment_public_id=payment_public_id,
        license_public_id=licence_public_id,
        purchase_reward_paise=purchase_reward,
        seller_bonus_paise=seller_bonus,
        lot_public_id=lot_public_id,
        overpayment_paise=max(overpaid, 0),
    )
