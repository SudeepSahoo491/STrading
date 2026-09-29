"""The three P8 listing checks (PDF §6 condition 7, §40, §75, §76; owner decisions D-049 item 9,
D-051 item 3, D-076 item 5; D-077).

A published listing waits in ``PENDING_CONTROLS`` ("Awaiting checks", never discoverable) until
this job records an authoritative result for each P8 control, in one transaction:

* ``BEHAVIOUR_RESTRICTIONS``: passes unless the seller is not ``ACTIVE`` or has an active
  restriction (a selling restriction).
* ``FRAUD_RISK``: a server-side classification from independent components, stored in
  ``listing_risk_assessments``:

  - **abnormal price**: a robust z-score of the log price against the same product type's
    published or sold listings in the lookback (median and MAD); fewer than the minimum sample
    records ``INSUFFICIENT_DATA`` and the other components still decide. Never a price list:
    there is no fixed or per-type price limit (owner D-076 item 5);
  - **rapid price jump**: the price against the product's latest completed sale in the window;
  - **listing signals**: stolen-content matches against another creator's files, and re-listing
    a licence acquired moments ago;
  - **seller signals**: every fraud signal involving the seller in the lookback (P6 order
    signals, referral farming, clusters, accumulation, payment abuse, session signals).

  Sales velocity is never a component (§75). HIGH (one HIGH component, or several independent
  MEDIUM ones) fails the control: the listing is held (``FROZEN``, not discoverable) and a
  blocking ``LISTING`` review case opens for staff. LOW and MEDIUM pass; they are signals only.
* ``BLOCKING_CASES``: fails while an open moderation case or an open blocking review case covers
  the product or the listing.

Nothing here punishes the seller (§40). ``decide_listing_review`` is the staff decision
(service layer; the endpoint is P10).
"""

from __future__ import annotations

import math
import statistics
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final, Literal

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.accounts.status import active_restrictions
from strading.audit.writer import Actor, record_audit
from strading.auth.staff import MODERATION_ROLES, StaffPrincipal, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.db.engine import Database
from strading.db.models.conduct import REVIEW_OPEN, ListingRiskAssessment, RiskReviewCase
from strading.db.models.identity import User
from strading.db.models.listings import Listing
from strading.db.models.products import ModerationCase, Product
from strading.fraud import risk, signals
from strading.fraud.policies import RISK_KEY, FraudRiskPolicy
from strading.listings import controls, lifecycle
from strading.orders.policies import FRAUD_SIGNALS_KEY, FraudSignalPolicy, required

ACTOR: Final = Actor.system("listing-checks")
SOURCE: Final = "P8"
BATCH: Final = 50
PriceResult = Literal["LOW", "MEDIUM", "HIGH", "INSUFFICIENT_DATA"]
JumpResult = Literal["LOW", "MEDIUM", "HIGH", "NOT_APPLICABLE"]

_SAMPLE = text(
    """
    SELECT l.price_paise FROM core.listings l JOIN core.products p ON p.id = l.product_id
    WHERE p.product_type = :product_type AND l.id <> :listing AND l.seller_user_id <> :seller
      AND l.status IN ('PUBLISHED', 'LOCKED', 'SOLD') AND l.published_at >= :since
    """
)
_LAST_SALE = text(
    """
    SELECT amount_paise FROM core.orders
    WHERE product_id = :product AND status = 'COMPLETED' AND completed_at >= :since
    ORDER BY completed_at DESC LIMIT 1
    """
)
_STOLEN = text(
    """
    SELECT m.kind FROM core.content_match_signals m
    JOIN core.product_files f ON f.id = m.product_file_id
    JOIN core.product_versions v ON v.id = f.product_version_id
    WHERE v.product_id = :product AND NOT m.same_creator
    """
)
_LICENCE_ISSUED = text("SELECT issued_at FROM core.licenses WHERE id = :licence")


@dataclass(frozen=True, slots=True)
class PriceAnomaly:
    result: PriceResult
    sample_size: int
    robust_z_x100: int | None


def price_anomaly(price_paise: int, sample: list[int], *, policy: FraudRiskPolicy) -> PriceAnomaly:
    """A robust z-score of ``log(price)`` within the sample (median and MAD). Statistics only,
    not money: the result is a class, never a price."""
    if len(sample) < policy.price_min_sample:
        return PriceAnomaly("INSUFFICIENT_DATA", len(sample), None)
    logs = [math.log(p) for p in sample if p > 0]
    centre = statistics.median(logs)
    deviations = [abs(x - centre) for x in logs]
    spread = 1.4826 * statistics.median(deviations)
    if spread == 0:
        spread = 1.2533 * statistics.fmean(deviations)
    distance = abs(math.log(price_paise) - centre)
    if spread == 0:
        z_x100 = 0 if distance == 0 else policy.price_high_z_x100
    else:
        z_x100 = min(int(distance / spread * 100), 1_000_000)
    result: PriceResult = (
        "HIGH"
        if z_x100 >= policy.price_high_z_x100
        else "MEDIUM"
        if z_x100 >= policy.price_medium_z_x100
        else "LOW"
    )
    return PriceAnomaly(result, len(sample), z_x100)


def price_jump(
    price_paise: int, last_sale_paise: int | None, *, policy: FraudRiskPolicy
) -> tuple[JumpResult, int | None]:
    if last_sale_paise is None or last_sale_paise <= 0:
        return "NOT_APPLICABLE", None
    ratio_bps = price_paise * 10_000 // last_sale_paise
    if ratio_bps >= policy.jump_high_bps:
        return "HIGH", ratio_bps
    if ratio_bps >= policy.jump_medium_bps:
        return "MEDIUM", ratio_bps
    return "LOW", ratio_bps


@dataclass(frozen=True, slots=True)
class CheckOutcome:
    behaviour: Literal["PASSED", "FAILED"]
    fraud: Literal["PASSED", "FAILED"]
    blocking: Literal["PASSED", "FAILED"]
    classification: risk.RiskClass
    review_case: str | None
    status: str


async def _behaviour(session: AsyncSession, listing: Listing) -> Literal["PASSED", "FAILED"]:
    status: str = (
        await session.execute(select(User.status).where(User.id == listing.seller_user_id))
    ).scalar_one()
    restricted = await active_restrictions(session, listing.seller_user_id)
    return "PASSED" if status == "ACTIVE" and not restricted else "FAILED"


async def _blocking(session: AsyncSession, listing: Listing) -> Literal["PASSED", "FAILED"]:
    moderation = (
        await session.execute(
            select(ModerationCase.id).where(
                ModerationCase.product_id == listing.product_id, ModerationCase.status != "CLOSED"
            )
        )
    ).first()
    blocking_case = (
        await session.execute(
            select(RiskReviewCase.id).where(
                RiskReviewCase.blocking.is_(True),
                RiskReviewCase.status.in_(REVIEW_OPEN),
                (
                    (RiskReviewCase.subject_type == "LISTING")
                    & (RiskReviewCase.subject_id == listing.id)
                )
                | (
                    (RiskReviewCase.subject_type == "PRODUCT")
                    & (RiskReviewCase.subject_id == listing.product_id)
                ),
            )
        )
    ).first()
    return "FAILED" if moderation is not None or blocking_case is not None else "PASSED"


async def _fraud(
    session: AsyncSession, listing: Listing, product_type: str, *, now: datetime
) -> tuple[Literal["PASSED", "FAILED"], risk.RiskClass, str | None]:
    versioned = await required(session, RISK_KEY, FraudRiskPolicy)
    policy = versioned.value
    sample: list[int] = list(
        (
            await session.execute(
                _SAMPLE,
                {
                    "product_type": product_type,
                    "listing": listing.id,
                    "seller": listing.seller_user_id,
                    "since": now - timedelta(days=policy.price_lookback_days),
                },
            )
        ).scalars()
    )
    anomaly = price_anomaly(listing.price_paise, sample, policy=policy)
    last_sale: int | None = (
        await session.execute(
            _LAST_SALE,
            {
                "product": listing.product_id,
                "since": now - timedelta(days=policy.jump_window_days),
            },
        )
    ).scalar_one_or_none()
    jump, ratio = price_jump(listing.price_paise, last_sale, policy=policy)
    components: list[tuple[str, str]] = []
    if anomaly.result != "INSUFFICIENT_DATA":
        components.append(("PRICE_ANOMALY", anomaly.result))
    if jump != "NOT_APPLICABLE":
        components.append(("PRICE_JUMP", jump))
    # Listing signals: stolen content and rapid re-listing (recorded for the investigation).
    kinds: list[str] = list(
        (await session.execute(_STOLEN, {"product": listing.product_id})).scalars()
    )
    for kind in kinds:
        severity: signals.Severity = "HIGH" if kind.startswith("EXACT") else "MEDIUM"
        components.append(("STOLEN_CONTENT_MATCH", severity))
        await signals.record(
            session,
            code="STOLEN_CONTENT_MATCH",
            severity=severity,
            user_id=listing.seller_user_id,
            listing_id=listing.id,
            product_id=listing.product_id,
            dedupe_key=f"STOLEN_CONTENT_MATCH:{listing.id}:{kind}",
            detail={"kind": kind},
        )
    if listing.source_license_id is not None:
        rapid = (await required(session, FRAUD_SIGNALS_KEY, FraudSignalPolicy)).value
        issued: datetime | None = (
            await session.execute(_LICENCE_ISSUED, {"licence": listing.source_license_id})
        ).scalar_one_or_none()
        if issued is not None and issued >= now - timedelta(hours=rapid.rapid_resale_hours):
            components.append(("RAPID_RELIST", "MEDIUM"))
            await signals.record(
                session,
                code="RAPID_RELIST",
                severity="MEDIUM",
                user_id=listing.seller_user_id,
                listing_id=listing.id,
                dedupe_key=f"RAPID_RELIST:{listing.id}",
            )
    await signals.account_signals(session, user_id=listing.seller_user_id, policy=policy, now=now)
    seller_class, seller_signals = await risk.classify_user(
        session, listing.seller_user_id, policy=policy, now=now
    )
    classification = risk.classify_signals(
        [*components, *seller_signals], mediums_for_high=policy.mediums_for_high
    )
    detail: dict[str, Any] = {
        "components": [{"code": c, "class": s} for c, s in components],
        "seller_class": seller_class,
    }
    case_id: uuid.UUID | None = None
    case_public: str | None = None
    if classification == "HIGH":
        case_id, case_public, _ = await risk.open_case(
            session,
            subject_type="LISTING",
            subject_id=listing.id,
            reason_code="FRAUD_RISK_HIGH",
            risk_class="HIGH",
            blocking=True,
            detail=detail,
            actor=ACTOR,
        )
    await session.execute(
        pg_insert(ListingRiskAssessment).values(
            id=uuid7(),
            listing_id=listing.id,
            product_type=product_type,
            price_paise=listing.price_paise,
            price_anomaly=anomaly.result,
            sample_size=anomaly.sample_size,
            robust_z_x100=anomaly.robust_z_x100,
            price_jump=jump,
            jump_ratio_bps=ratio,
            signal_class=seller_class,
            classification=classification,
            components=detail,
            policy_version=versioned.version,
            review_case_id=case_id,
        )
    )
    return ("FAILED" if classification == "HIGH" else "PASSED"), classification, case_public


async def evaluate_listing(session: AsyncSession, listing_id: uuid.UUID) -> CheckOutcome | None:
    """Evaluate and record the three P8 checks for one listing awaiting them."""
    listing = (
        await session.execute(select(Listing).where(Listing.id == listing_id).with_for_update())
    ).scalar_one_or_none()
    if listing is None or listing.status != "PENDING_CONTROLS":
        return None
    latest = await controls.latest(session, listing.id)
    if not any(latest.get(code) == "PENDING_CONTROL" for code in controls.P8_CONTROLS):
        return None
    product_type: str = (
        await session.execute(select(Product.product_type).where(Product.id == listing.product_id))
    ).scalar_one()
    now: datetime = (await session.execute(select(func.now()))).scalar_one()
    behaviour = await _behaviour(session, listing)
    blocking = await _blocking(session, listing)
    fraud, classification, case_public = await _fraud(session, listing, product_type, now=now)
    status = await lifecycle.record_control_results(
        session,
        listing_id=listing.id,
        results=[
            ("BEHAVIOUR_RESTRICTIONS", behaviour, SOURCE),
            ("FRAUD_RISK", fraud, SOURCE),
            ("BLOCKING_CASES", blocking, SOURCE),
        ],
        actor=ACTOR,
    )
    return CheckOutcome(behaviour, fraud, blocking, classification, case_public, status)


async def run_listing_checks(db: Database) -> int:
    """The worker job: every listing awaiting its P8 checks, each in its own transaction."""
    async with db.transaction() as session:
        due = list(
            (
                await session.execute(
                    select(Listing.id)
                    .where(Listing.status == "PENDING_CONTROLS")
                    .order_by(Listing.updated_at)
                    .limit(BATCH)
                )
            ).scalars()
        )
    evaluated = 0
    for listing_id in due:
        async with db.transaction() as session:
            if await evaluate_listing(session, listing_id) is not None:
                evaluated += 1
    return evaluated


# ---- the staff decision (service layer; the endpoint is P10) ---------------------------------
async def decide_listing_review(
    session: AsyncSession,
    principal: object,
    *,
    case_public_id: str,
    approve: bool,
    reason: str,
) -> str:
    """Resolve a listing's HIGH-risk review. Approving records ``FRAUD_RISK`` as passed by the
    staff review and re-checks the behaviour and blocking controls, publishing the listing when
    every control passes; rejecting keeps it held. Returns the listing status."""
    staff: StaffPrincipal = require_staff_role(principal, MODERATION_ROLES)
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
                RiskReviewCase.subject_type == "LISTING",
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if case is None:
        raise AppError(ErrorCode.NOT_FOUND)
    if case.status not in REVIEW_OPEN:
        raise AppError(ErrorCode.CONFLICT_STATE, "This case is already decided.")
    await session.execute(
        update(RiskReviewCase)
        .where(RiskReviewCase.id == case.id)
        .values(
            status="RESOLVED" if approve else "REJECTED",
            decision="APPROVE_LISTING" if approve else "KEEP_HELD",
            decision_reason=cleaned,
            decided_by=staff.staff_id,
            decided_at=func.now(),
            updated_at=func.now(),
        )
    )
    listing = (
        await session.execute(select(Listing).where(Listing.id == case.subject_id))
    ).scalar_one()
    status = listing.status
    if approve and listing.status == "FROZEN":
        status = await lifecycle.record_control_results(
            session,
            listing_id=listing.id,
            results=[
                ("BEHAVIOUR_RESTRICTIONS", await _behaviour(session, listing), SOURCE),
                ("FRAUD_RISK", "PASSED", f"STAFF:{staff.staff_id}"[:32]),
                ("BLOCKING_CASES", await _blocking(session, listing), SOURCE),
            ],
            actor=staff.actor,
            allow_frozen=True,
        )
    await record_audit(
        session,
        actor=staff.actor,
        action="risk.listing_review_decided",
        resource_type="risk_review_case",
        resource_id=case.public_id,
        after={"approve": approve, "listing_status": status},
        reason=cleaned,
    )
    return status
