"""Seller conduct review cases (owner change request #29, D-156).

Listing and cancelling are free, but two patterns open a review case for the Super Admin:

* ``LISTING_CANCEL_PATTERN``: the seller himself cancelled his published listings 10 times in a
  row (``listing.seller_cancellations``) with no sale in between. Only his own cancellations
  count: the one-hour automatic end and the end after three buyer cancellations never do.
* ``LISTING_CREATE_RATE``: a listing was refused by the hourly limit (30 per hour).

The consumer API only records a refused hour (``record_rate_overflow``); the order-jobs worker
opens the cases (``conduct_pass``), one open case per seller and pattern. After a decided case
the count starts again.

The Super Admin decides (``decide_conduct_case``): **warn** (a Message Box alert), **block** (the
account's ``BLOCKED`` status, reversible as always) or **give free**. After one "give free" that
account is never flagged for that pattern again. Every decision is audited.
"""

from __future__ import annotations

import uuid
from typing import Any, Final, Literal

from sqlalchemy import and_, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.accounts import status as account_status
from strading.audit.writer import Actor, record_audit
from strading.auth.staff import SUPER_ADMIN_ONLY, StaffPrincipal, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.db.engine import Database
from strading.db.models.conduct import REVIEW_OPEN, RiskReviewCase
from strading.db.models.identity import User
from strading.db.models.listings import Listing, ListingRateOverflow, ListingStatusEvent
from strading.fraud import risk
from strading.listings.policies import SELLER_CANCELLATIONS_KEY, ListingSellerCancellations
from strading.notifications.staff import send_alert
from strading.orders.policies import required

CANCEL_PATTERN: Final = "LISTING_CANCEL_PATTERN"
CREATE_RATE: Final = "LISTING_CREATE_RATE"
CONDUCT_REASONS: Final = (CANCEL_PATTERN, CREATE_RATE)
GIVE_FREE: Final = "GIVE_FREE"
ACTOR: Final = Actor.system("seller-conduct")
# A cancellation of a listing that was for sale (published, or held by an expired hold).
_SOLD_FROM: Final = ("PUBLISHED", "LOCKED")
# Only sellers who cancelled recently are re-counted on each pass.
_RECENT: Final = text("now() - interval '2 days'")
BATCH: Final = 200

Decision = Literal["WARN", "BLOCK", "GIVE_FREE"]


async def record_rate_overflow(db: Database, user_id: uuid.UUID) -> None:
    """The consumer API refused a listing at the hourly limit: note the hour (once)."""
    async with db.transaction() as session:
        await session.execute(
            pg_insert(ListingRateOverflow)
            .values(id=uuid7(), user_id=user_id, window_start=func.date_trunc("hour", func.now()))
            .on_conflict_do_nothing(index_elements=["user_id", "window_start"])
        )


def _cases(reason: str, user_column: Any) -> Any:
    return and_(
        RiskReviewCase.subject_type == "USER",
        RiskReviewCase.subject_id == user_column,
        RiskReviewCase.reason_code == reason,
    )


def _last_case(reason: str, user_column: Any) -> Any:
    return (
        select(func.max(RiskReviewCase.created_at))
        .where(_cases(reason, user_column))
        .scalar_subquery()
    )


def _free(reason: str, user_column: Any) -> Any:
    """The Super Admin gave this account free for this pattern once: never flagged again."""
    return (
        select(RiskReviewCase.id)
        .where(_cases(reason, user_column), RiskReviewCase.decision == GIVE_FREE)
        .exists()
    )


def _open(reason: str, user_column: Any) -> Any:
    return (
        select(RiskReviewCase.id)
        .where(_cases(reason, user_column), RiskReviewCase.status.in_(REVIEW_OPEN))
        .exists()
    )


def _own_cancels() -> Any:
    return and_(
        ListingStatusEvent.listing_id == Listing.id,
        ListingStatusEvent.to_status == "CANCELLED",
        ListingStatusEvent.reason == "SELLER_CANCELLED",
        ListingStatusEvent.from_status.in_(_SOLD_FROM),
    )


async def _cancel_pattern(db: Database, review_after: int) -> int:
    async with db.transaction() as session:
        sellers = list(
            (
                await session.execute(
                    select(Listing.seller_user_id)
                    .join(ListingStatusEvent, _own_cancels())
                    .where(
                        ListingStatusEvent.created_at >= _RECENT,
                        ~_free(CANCEL_PATTERN, Listing.seller_user_id),
                        ~_open(CANCEL_PATTERN, Listing.seller_user_id),
                    )
                    .distinct()
                    .limit(BATCH)
                )
            ).scalars()
        )
    opened = 0
    for seller in sellers:
        async with db.transaction() as session:
            last_sale = (
                select(func.max(Listing.sold_at))
                .where(Listing.seller_user_id == seller, Listing.status == "SOLD")
                .scalar_subquery()
            )
            since = func.greatest(
                func.coalesce(last_sale, text("'-infinity'::timestamptz")),
                func.coalesce(_last_case(CANCEL_PATTERN, seller), text("'-infinity'::timestamptz")),
            )
            cancelled = list(
                (
                    await session.execute(
                        select(Listing.public_id)
                        .join(ListingStatusEvent, _own_cancels())
                        .where(
                            Listing.seller_user_id == seller, ListingStatusEvent.created_at > since
                        )
                        .order_by(ListingStatusEvent.created_at)
                    )
                ).scalars()
            )
            if len(cancelled) < review_after:
                continue
            _, _, created = await risk.open_case(
                session,
                subject_type="USER",
                subject_id=seller,
                reason_code=CANCEL_PATTERN,
                risk_class=None,
                blocking=False,
                detail={"own_cancellations_in_a_row": len(cancelled), "listings": cancelled[-20:]},
                actor=ACTOR,
            )
            opened += int(created)
    return opened


async def _rate_overflows(db: Database) -> int:
    async with db.transaction() as session:
        rows = (
            await session.execute(
                select(ListingRateOverflow.user_id, func.max(ListingRateOverflow.window_start))
                .where(
                    ListingRateOverflow.created_at
                    > func.coalesce(
                        _last_case(CREATE_RATE, ListingRateOverflow.user_id),
                        text("'-infinity'::timestamptz"),
                    ),
                    ~_free(CREATE_RATE, ListingRateOverflow.user_id),
                    ~_open(CREATE_RATE, ListingRateOverflow.user_id),
                )
                .group_by(ListingRateOverflow.user_id)
                .limit(BATCH)
            )
        ).all()
    opened = 0
    for user_id, hour in rows:
        async with db.transaction() as session:
            _, _, created = await risk.open_case(
                session,
                subject_type="USER",
                subject_id=user_id,
                reason_code=CREATE_RATE,
                risk_class=None,
                blocking=False,
                detail={"limit_reached_in_hour": hour.isoformat()},
                actor=ACTOR,
            )
            opened += int(created)
    return opened


async def conduct_pass(db: Database) -> dict[str, int]:
    """Open the review cases the two patterns call for (order-jobs worker)."""
    async with db.transaction() as session:
        policy = await required(session, SELLER_CANCELLATIONS_KEY, ListingSellerCancellations)
    return {
        "cancel_pattern_cases": await _cancel_pattern(db, policy.value.review_after),
        "create_rate_cases": await _rate_overflows(db),
    }


async def decide_conduct_case(
    session: AsyncSession,
    principal: object,
    *,
    case_public_id: str,
    decision: Decision,
    reason: str,
) -> str:
    """The Super Admin's decision on a conduct case. Returns the account status afterwards."""
    staff: StaffPrincipal = require_staff_role(principal, SUPER_ADMIN_ONLY)
    cleaned = reason.strip()
    if not cleaned or len(cleaned) > 2000:
        raise AppError(ErrorCode.VALIDATION_ERROR, "A decision needs a reason.")
    try:
        public_id = normalize_public_id(case_public_id, expected_prefix="CASE")
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None
    case = (
        await session.execute(
            select(RiskReviewCase)
            .where(
                RiskReviewCase.public_id == public_id,
                RiskReviewCase.subject_type == "USER",
                RiskReviewCase.reason_code.in_(CONDUCT_REASONS),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if case is None:
        raise AppError(ErrorCode.NOT_FOUND)
    if case.status not in REVIEW_OPEN:
        raise AppError(ErrorCode.CONFLICT_STATE, "This case is already decided.")
    user = (
        await session.execute(select(User).where(User.id == case.subject_id).with_for_update())
    ).scalar_one()
    if decision == "WARN":
        await send_alert(
            session,
            principal,
            user_public_id=user.public_id,
            template_code="LISTING_CONDUCT_WARNING",
            params={"case_id": case.public_id},
            reason=cleaned,
        )
    elif decision == "BLOCK" and user.status != "BLOCKED":
        await account_status.change_status(
            session,
            user_id=user.id,
            to_status="BLOCKED",
            reason_code="ADMIN_BLOCK",
            reason=cleaned,
            actor=staff.actor,
        )
    await session.execute(
        update(RiskReviewCase)
        .where(RiskReviewCase.id == case.id)
        .values(
            status="RESOLVED",
            decision={"WARN": "WARNED", "BLOCK": "BLOCKED", "GIVE_FREE": GIVE_FREE}[decision],
            decision_reason=cleaned,
            decided_by=staff.staff_id,
            decided_at=func.now(),
            updated_at=func.now(),
        )
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="risk.conduct_case_decided",
        resource_type="risk_review_case",
        resource_id=case.public_id,
        after={"decision": decision, "reason_code": case.reason_code},
        reason=cleaned,
    )
    return (await session.execute(select(User.status).where(User.id == user.id))).scalar_one()
