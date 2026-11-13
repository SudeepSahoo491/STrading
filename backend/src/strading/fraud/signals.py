"""Account-level fraud signals (PDF §40–§43; owner decisions D-076 item 8; D-077).

P6's ``payments.fraud.FraudSignalService`` already records the order-level signals (self-trade,
shared device or payout destination, reciprocal and circular trades, repeated pairs, rapid
resale, role switching, near-duplicate UTRs). This module adds the signals that are not tied to
one order, each recorded once per ``dedupe_key`` in ``core.fraud_signals``:

======================================  ========  ===============================================
Signal                                  Severity  Meaning (§ reference)
======================================  ========  ===============================================
REFERRAL_BURST                          MEDIUM    many referred accounts created quickly (§43)
REFERRAL_SHARED_DEVICE                  HIGH      referrer and referred used the same device (§43)
REFERRAL_SHARED_NETWORK                 LOW       the same coarse network (common under CGNAT)
DEVICE_CLUSTER                          MEDIUM    one device used by several accounts (§40)
DESTINATION_CLUSTER                     MEDIUM    one payout destination saved by several accounts
COMMISSION_ACCUMULATION                 MEDIUM    unusual referral commission in the window (§40)
REWARD_ACCUMULATION                     MEDIUM    unusual purchase rewards in the window (§40)
PAYMENT_ABUSE                           MEDIUM    a false-UTR incident in the window (§40, §18)
REPEATED_PAYMENT_DISPUTES               LOW       repeated help requests on held payments
SESSION_INTEGRITY_FAILED                MEDIUM    account-takeover signal (B5, §40)
SESSION_NETWORK_CHANGED                 LOW       account-takeover signal (B5, §40)
PRODUCT_REPORTED                        LOW       a user reported the product (§11, §33)
======================================  ========  ===============================================

Listing-level components (abnormal price, rapid price jump, stolen-content matches, rapid
re-listing) live in ``fraud.listing_checks``. Fake reviews have no source until reviews exist
(P9); chargebacks do not exist in the manual payment model, and payment abuse is covered by the
false-UTR incidents. **A signal never punishes anyone** (§40): it feeds the risk classification,
and only staff decide. Signals are internal and never shown to users (§41).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any, Final, Literal

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.core.ids import uuid7
from strading.db.models.behaviour import FraudSignal
from strading.fraud.policies import FraudRiskPolicy

Severity = Literal["LOW", "MEDIUM", "HIGH"]
_SCORES: Final[dict[str, int]] = {"LOW": 20, "MEDIUM": 50, "HIGH": 80}


async def record(
    session: AsyncSession,
    *,
    code: str,
    severity: Severity,
    dedupe_key: str,
    user_id: uuid.UUID | None = None,
    related_user_id: uuid.UUID | None = None,
    listing_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
    detail: dict[str, Any] | None = None,
) -> bool:
    """Append one signal (once per ``dedupe_key``). Returns whether it is new."""
    inserted = (
        await session.execute(
            pg_insert(FraudSignal)
            .values(
                id=uuid7(),
                user_id=user_id,
                related_user_id=related_user_id,
                listing_id=listing_id,
                product_id=product_id,
                signal_code=code,
                severity=severity,
                blocking=False,
                score=_SCORES[severity],
                detail=detail or {},
                dedupe_key=dedupe_key[:200],
            )
            .on_conflict_do_nothing(
                index_elements=["dedupe_key"], index_where=text("dedupe_key IS NOT NULL")
            )
            .returning(FraudSignal.id)
        )
    ).scalar_one_or_none()
    return inserted is not None


_REFERRAL_BURST = text(
    "SELECT count(*) FROM core.referrals "
    "WHERE referrer_user_id = :referrer AND created_at >= :since"
)
_SHARED_DEVICE = text(
    """
    SELECT 1 FROM core.devices a JOIN core.devices b
      ON a.device_fingerprint_hash = b.device_fingerprint_hash
    WHERE a.user_id = :a AND b.user_id = :b LIMIT 1
    """
)
_SHARED_NETWORK = text(
    """
    SELECT 1 FROM core.user_sessions a JOIN core.user_sessions b ON a.ip_coarse = b.ip_coarse
    WHERE a.user_id = :a AND b.user_id = :b AND a.ip_coarse IS NOT NULL LIMIT 1
    """
)
_DEVICE_CLUSTER = text(
    """
    SELECT count(DISTINCT b.user_id) FROM core.devices a JOIN core.devices b
      ON a.device_fingerprint_hash = b.device_fingerprint_hash
    WHERE a.user_id = :u
    """
)
_DESTINATION_CLUSTER = text(
    """
    SELECT count(DISTINCT b.seller_user_id) FROM core.payout_destinations a
    JOIN core.payout_destinations b ON a.destination_hash = b.destination_hash
    WHERE a.seller_user_id = :u AND a.destination_hash IS NOT NULL
    """
)
_COMMISSIONS = text(
    "SELECT COALESCE(sum(commission_amount_paise), 0) FROM ledger.referral_commissions "
    "WHERE referrer_user_id = :u AND created_at >= :since"
)
_REWARDS = text(
    "SELECT COALESCE(sum(amount_paise), 0) FROM ledger.reward_ledger "
    "WHERE user_id = :u AND entry_type = 'PURCHASE_REWARD' AND created_at >= :since"
)
_FALSE_UTRS = text(
    "SELECT count(*) FROM core.false_utr_incidents WHERE user_id = :u AND created_at >= :since"
)
_HELP_REQUESTS = text(
    """
    SELECT count(*) FROM core.payment_verification_events e JOIN core.orders o ON o.id = e.order_id
    WHERE e.event_type = 'REVIEW_REQUESTED' AND e.created_at >= :since
      AND ((e.detail->>'requested_by' = 'BUYER' AND o.buyer_user_id = :u)
        OR (e.detail->>'requested_by' = 'SELLER' AND o.seller_user_id = :u))
    """
)


async def on_referred_registration(
    session: AsyncSession,
    *,
    referrer_id: uuid.UUID,
    referred_id: uuid.UUID,
    policy: FraudRiskPolicy,
    now: datetime,
) -> None:
    """Referral-farming signals when a referred account is created (§43)."""
    since = now - timedelta(hours=policy.referral_burst_hours)
    burst: int = (
        await session.execute(_REFERRAL_BURST, {"referrer": referrer_id, "since": since})
    ).scalar_one()
    if burst >= policy.referral_burst_count:
        await record(
            session,
            code="REFERRAL_BURST",
            severity="MEDIUM",
            user_id=referrer_id,
            dedupe_key=f"REFERRAL_BURST:{referrer_id}:{now.date().isoformat()}",
            detail={"referrals_in_window": int(burst)},
        )
    pair = {"a": referrer_id, "b": referred_id}
    if (await session.execute(_SHARED_DEVICE, pair)).first() is not None:
        await record(
            session,
            code="REFERRAL_SHARED_DEVICE",
            severity="HIGH",
            user_id=referrer_id,
            related_user_id=referred_id,
            dedupe_key=f"REFERRAL_SHARED_DEVICE:{referrer_id}:{referred_id}",
        )
    if (await session.execute(_SHARED_NETWORK, pair)).first() is not None:
        await record(
            session,
            code="REFERRAL_SHARED_NETWORK",
            severity="LOW",
            user_id=referrer_id,
            related_user_id=referred_id,
            dedupe_key=f"REFERRAL_SHARED_NETWORK:{referrer_id}:{referred_id}",
        )


async def account_signals(
    session: AsyncSession, *, user_id: uuid.UUID, policy: FraudRiskPolicy, now: datetime
) -> None:
    """Refresh the account-level signals for ``user_id`` (clusters, accumulation, payment
    abuse). Called where a decision depends on them: listing checks and commission reviews."""
    day = now.date().isoformat()
    devices: int = (await session.execute(_DEVICE_CLUSTER, {"u": user_id})).scalar_one()
    if devices >= policy.device_cluster_accounts:
        await record(
            session,
            code="DEVICE_CLUSTER",
            severity="MEDIUM",
            user_id=user_id,
            dedupe_key=f"DEVICE_CLUSTER:{user_id}:{devices}",
            detail={"accounts": int(devices)},
        )
    destinations: int = (await session.execute(_DESTINATION_CLUSTER, {"u": user_id})).scalar_one()
    if destinations >= policy.destination_cluster_accounts:
        await record(
            session,
            code="DESTINATION_CLUSTER",
            severity="MEDIUM",
            user_id=user_id,
            dedupe_key=f"DESTINATION_CLUSTER:{user_id}:{destinations}",
            detail={"accounts": int(destinations)},
        )
    since = now - timedelta(days=policy.accumulation_window_days)
    commissions: int = (
        await session.execute(_COMMISSIONS, {"u": user_id, "since": since})
    ).scalar_one()
    if commissions >= policy.commission_accumulation_paise:
        await record(
            session,
            code="COMMISSION_ACCUMULATION",
            severity="MEDIUM",
            user_id=user_id,
            dedupe_key=f"COMMISSION_ACCUMULATION:{user_id}:{day}",
            detail={"window_days": policy.accumulation_window_days},
        )
    rewards: int = (await session.execute(_REWARDS, {"u": user_id, "since": since})).scalar_one()
    if rewards >= policy.reward_accumulation_paise:
        await record(
            session,
            code="REWARD_ACCUMULATION",
            severity="MEDIUM",
            user_id=user_id,
            dedupe_key=f"REWARD_ACCUMULATION:{user_id}:{day}",
            detail={"window_days": policy.accumulation_window_days},
        )
    abuse_since = now - timedelta(days=policy.payment_abuse_window_days)
    false_utrs: int = (
        await session.execute(_FALSE_UTRS, {"u": user_id, "since": abuse_since})
    ).scalar_one()
    if false_utrs:
        await record(
            session,
            code="PAYMENT_ABUSE",
            severity="MEDIUM",
            user_id=user_id,
            dedupe_key=f"PAYMENT_ABUSE:{user_id}:{false_utrs}",
            detail={"false_utr_incidents": int(false_utrs)},
        )
    disputes: int = (
        await session.execute(_HELP_REQUESTS, {"u": user_id, "since": abuse_since})
    ).scalar_one()
    if disputes >= policy.payment_abuse_help_requests:
        await record(
            session,
            code="REPEATED_PAYMENT_DISPUTES",
            severity="LOW",
            user_id=user_id,
            dedupe_key=f"REPEATED_PAYMENT_DISPUTES:{user_id}:{day}",
            detail={"help_requests": int(disputes)},
        )
