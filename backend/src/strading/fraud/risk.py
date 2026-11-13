"""Risk classification and review cases (PDF §40, §43, §75; owner decisions D-076 items 5 and 8;
D-077).

**Signal → classification → protective handling → manual investigation** (§40):

* ``classify_signals``: HIGH if any HIGH signal, or at least ``mediums_for_high`` distinct MEDIUM
  signals (several independent signals combined); MEDIUM if any MEDIUM; otherwise LOW.
* ``classify_user``: the classification of every signal involving the user in the lookback.
* ``open_case``: one open ``risk_review_cases`` row per subject and reason (listing, product or
  user). A HIGH listing is held out of discovery for review; a HIGH referrer's commission waits
  for review (§43 "put commission into review"); a product report opens a non-blocking case.
  Nobody is punished by a classification; staff decide (P10 endpoints).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any, Final, Literal

from sqlalchemy import or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.core.ids import uuid7
from strading.db.models.behaviour import FraudSignal
from strading.db.models.conduct import REVIEW_OPEN, RiskReviewCase
from strading.db.public_ids import insert_with_public_id
from strading.fraud.policies import FraudRiskPolicy

RiskClass = Literal["LOW", "MEDIUM", "HIGH"]
SubjectType = Literal["LISTING", "PRODUCT", "USER"]
_RANK: Final[dict[str, int]] = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}


def worst(*classes: RiskClass) -> RiskClass:
    return max(classes, key=lambda c: _RANK[c], default="LOW")


def classify_signals(signals: Iterable[tuple[str, str]], *, mediums_for_high: int) -> RiskClass:
    """``signals`` are ``(code, severity)`` pairs."""
    pairs = list(signals)
    if any(severity == "HIGH" for _, severity in pairs):
        return "HIGH"
    mediums = {code for code, severity in pairs if severity == "MEDIUM"}
    if len(mediums) >= mediums_for_high:
        return "HIGH"
    return "MEDIUM" if mediums else "LOW"


def _not_cleared() -> Any:
    """Owner, D-121: a signal from an order SUPER_ADMIN reviewed and verified has been judged
    already, so it no longer counts against either party."""
    from strading.db.models.evidence import Payment  # noqa: PLC0415 - avoids an import cycle

    cleared = select(Payment.order_id).where(Payment.verified_by == "STAFF")
    return or_(FraudSignal.order_id.is_(None), FraudSignal.order_id.not_in(cleared))


async def user_signals(
    session: AsyncSession, user_id: uuid.UUID, *, since: datetime
) -> list[tuple[str, str]]:
    rows = await session.execute(
        select(FraudSignal.signal_code, FraudSignal.severity).where(
            or_(FraudSignal.user_id == user_id, FraudSignal.related_user_id == user_id),
            FraudSignal.created_at >= since,
            _not_cleared(),
        )
    )
    return [(row.signal_code, row.severity) for row in rows]


async def signal_evidence(
    session: AsyncSession, user_id: uuid.UUID, *, since: datetime, limit: int = 20
) -> list[dict[str, Any]]:
    """Why a user's risk is what it is (owner, D-121): each recent signal with its severity,
    the order or listing it came from and when, newest first, so SUPER_ADMIN can open the
    evidence behind a frozen listing or a held account."""
    from strading.db.models.listings import Listing  # noqa: PLC0415 - avoids an import cycle
    from strading.db.models.orders import Order  # noqa: PLC0415

    rows = await session.execute(
        select(
            FraudSignal.signal_code,
            FraudSignal.severity,
            FraudSignal.created_at,
            Order.public_id.label("order_id"),
            Listing.public_id.label("listing_id"),
        )
        .outerjoin(Order, Order.id == FraudSignal.order_id)
        .outerjoin(Listing, Listing.id == FraudSignal.listing_id)
        .where(
            or_(FraudSignal.user_id == user_id, FraudSignal.related_user_id == user_id),
            FraudSignal.created_at >= since,
            _not_cleared(),
        )
        .order_by(FraudSignal.created_at.desc())
        .limit(limit)
    )
    return [
        {
            "code": row.signal_code,
            "severity": row.severity,
            "order_id": row.order_id,
            "listing_id": row.listing_id,
            "at": row.created_at.isoformat(),
        }
        for row in rows
    ]


async def classify_user(
    session: AsyncSession, user_id: uuid.UUID, *, policy: FraudRiskPolicy, now: datetime
) -> tuple[RiskClass, list[tuple[str, str]]]:
    since = now - timedelta(days=policy.signal_lookback_days)
    signals = await user_signals(session, user_id, since=since)
    return classify_signals(signals, mediums_for_high=policy.mediums_for_high), signals


async def open_case(
    session: AsyncSession,
    *,
    subject_type: SubjectType,
    subject_id: uuid.UUID,
    reason_code: str,
    risk_class: RiskClass | None,
    blocking: bool,
    detail: dict[str, Any],
    actor: Actor,
) -> tuple[uuid.UUID, str, bool]:
    """The open case for this subject and reason, created if needed. Returns
    ``(case_id, public_id, created)``."""
    existing = (
        await session.execute(
            select(RiskReviewCase.id, RiskReviewCase.public_id).where(
                RiskReviewCase.subject_type == subject_type,
                RiskReviewCase.subject_id == subject_id,
                RiskReviewCase.reason_code == reason_code,
                RiskReviewCase.status.in_(REVIEW_OPEN),
            )
        )
    ).one_or_none()
    if existing is not None:
        return existing.id, existing.public_id, False
    case_id = uuid7()
    public_id = await insert_with_public_id(
        session,
        "CASE",
        lambda pid: (
            pg_insert(RiskReviewCase)
            .values(
                id=case_id,
                public_id=pid,
                subject_type=subject_type,
                subject_id=subject_id,
                reason_code=reason_code,
                risk_class=risk_class,
                blocking=blocking,
                detail=detail,
            )
            .on_conflict_do_nothing(
                index_elements=["subject_type", "subject_id", "reason_code"],
                index_where=text("status IN ('OPEN', 'UNDER_REVIEW', 'ACTION_REQUIRED')"),
            )
        ),
        constraint="uq_risk_review_cases_public_id",
    )
    created = (
        await session.execute(select(RiskReviewCase.id).where(RiskReviewCase.id == case_id))
    ).scalar_one_or_none() is not None
    if not created:  # a concurrent writer opened it first
        row = (
            await session.execute(
                select(RiskReviewCase.id, RiskReviewCase.public_id).where(
                    RiskReviewCase.subject_type == subject_type,
                    RiskReviewCase.subject_id == subject_id,
                    RiskReviewCase.reason_code == reason_code,
                    RiskReviewCase.status.in_(REVIEW_OPEN),
                )
            )
        ).one()
        return row.id, row.public_id, False
    await record_audit(
        session,
        actor=actor,
        action="risk.review_case_opened",
        resource_type="risk_review_case",
        resource_id=public_id,
        after={
            "subject_type": subject_type,
            "reason_code": reason_code,
            "risk_class": risk_class,
            "blocking": blocking,
        },
    )
    return case_id, public_id, True


async def open_blocking_user_case(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """Whether the user has an open blocking user-level review case."""
    found = (
        await session.execute(
            select(RiskReviewCase.id).where(
                RiskReviewCase.subject_type == "USER",
                RiskReviewCase.subject_id == user_id,
                RiskReviewCase.blocking.is_(True),
                RiskReviewCase.status.in_(REVIEW_OPEN),
            )
        )
    ).first()
    return found is not None
