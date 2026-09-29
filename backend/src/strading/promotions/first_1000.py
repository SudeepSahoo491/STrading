"""The first-1000-users promotional bonus (owner decisions D-070, D-073 and D-075; D-074).

**Granted in the same transaction as the final terms acceptance. No worker, no queue, no
delay.** Registration creates the account first and the mandatory terms are accepted
afterwards through ``/v1/consents``. When that consent completes the terms gate,
``claim_on_terms_completed`` runs, in the consent's own transaction:

1. the trusted database function ``ledger.claim_first_1000_bonus`` (``SECURITY DEFINER``,
   owned by the migrator) re-checks eligibility: a new account created after the campaign
   started, with every mandatory document of that consent-policy version accepted, and no
   earlier grant. **The account status is not an eligibility condition** (D-075);
2. it claims one slot atomically (``UPDATE … SET remaining_slots = remaining_slots - 1 …
   WHERE remaining_slots > 0``; the row lock serializes concurrent claims, never below zero,
   ``CLOSED`` at zero);
3. it draws the amount from the database's strong random source, uniform over ₹300–₹500 in
   whole rupees (201 values, no modulo bias), and writes the eligibility row, the immutable
   grant, the ``GRANTED`` event and the ``PROMOTIONAL_BONUS`` capacity credit;
4. the status sets only the bonus's usable state: an account already under a temporary
   restriction gets the grant ``LOCKED`` at once, one already permanently restricted gets it
   ``REVOKED`` at once, each with its event and capacity entry (an unblock later restores a
   locked bonus through ``apply_account_status``);
5. back here, the audit entries and the outbox events are added; then the consent commits.

Any failure anywhere rolls the whole transaction back, consent included, so the slot stays
available. The consumer API role may only EXECUTE the function: it has no write access to the
grant or capacity tables, and every table guard still checks each write. No purchase and no
referral are needed. A duplicate phone never gets a second account; a failed, abandoned or
rejected registration never completes the gate; newer terms accepted later grant nothing.

**Not cash.** The bonus is a separately identifiable capacity credit: never withdrawable, never
a wallet, never used at checkout, and counted only under ``POOLED`` like every capacity credit
(D-065). It is not part of "Total Reward" (C-014, D-072).

**Freezes and bans** (owner D-073; the callers arrive with P8 status events and P10 staff
actions, on the admin role): ``apply_account_status`` maps a temporary restriction (``FROZEN``,
``BLOCKED``, ``SUSPENDED``) to ``lock``, a return to ``ACTIVE`` to ``unlock`` and
``PERMANENTLY_RESTRICTED`` to ``revoke``. A lock removes the usable contribution with a
``PROMOTIONAL_BONUS_LOCK`` entry, an unlock restores it, a revocation removes it for good (or
makes a lock's removal permanent). The grant row never changes; every step is an append-only
event and an audit entry. Account deletion is not covered (Q-053).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.core.ids import uuid7
from strading.db.models.promotions import PromotionCampaign, PromotionGrant, PromotionGrantEvent
from strading.db.views import grant_states
from strading.listings import capacity
from strading.ops.outbox import enqueue_event

logger = logging.getLogger(__name__)

CAMPAIGN_CODE: Final = "FIRST_1000"
CLAIM_ACTOR: Final = Actor.system("promotion")
# Owner D-073: a temporary restriction locks the bonus; a permanent one revokes it.
TEMPORARY_RESTRICTIONS: Final = frozenset({"FROZEN", "BLOCKED", "SUSPENDED"})
PERMANENT_RESTRICTIONS: Final = frozenset({"PERMANENTLY_RESTRICTED"})

GrantState = Literal["USABLE", "LOCKED", "REVOKED"]
GrantAction = Literal["LOCKED", "UNLOCKED", "REVOKED"]

_CLAIM = text(
    "SELECT o_grant_id, o_grant_public_id, o_slot_no, o_amount_paise, o_remaining_slots, "
    "o_adjustment_public_id, o_state, o_status_cause, o_status_adjustment_public_id "
    "FROM ledger.claim_first_1000_bonus(:user_id, :policy_version, :actor)"
)


@dataclass(frozen=True, slots=True)
class CampaignStatus:
    """What the admin dashboard shows (D-070 item 4; the endpoint is P10)."""

    code: str
    total_slots: int
    remaining_slots: int
    status: str


@dataclass(frozen=True, slots=True)
class UserBonus:
    grant_public_id: str
    amount_paise: int
    state: GrantState
    granted_at: datetime


@dataclass(frozen=True, slots=True)
class ClaimedBonus:
    grant_public_id: str
    slot_no: int
    amount_paise: int
    remaining_slots: int
    state: GrantState


async def campaign_status(session: AsyncSession) -> CampaignStatus | None:
    row = (
        await session.execute(
            select(
                PromotionCampaign.code,
                PromotionCampaign.total_slots,
                PromotionCampaign.remaining_slots,
                PromotionCampaign.status,
            ).where(PromotionCampaign.code == CAMPAIGN_CODE)
        )
    ).one_or_none()
    return None if row is None else CampaignStatus(*row)


# ---- the claim (consumer API, in the consent transaction that completes the terms gate) ----
async def claim_on_terms_completed(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    user_public_id: str,
    consent_policy_version: int,
) -> ClaimedBonus | None:
    """Claim the caller's first-1000 bonus inside the caller's transaction (owner correction,
    2026-09-29). Returns the grant, or ``None`` when nothing is granted (not eligible, already
    granted, or the campaign is closed). The account status never stops the grant; it sets
    the returned ``state`` (D-075). Raises only on a real failure, which rolls the whole
    transaction back, so no slot is consumed."""
    row = (
        await session.execute(
            _CLAIM,
            {
                "user_id": user_id,
                "policy_version": consent_policy_version,
                "actor": CLAIM_ACTOR.actor_id,
            },
        )
    ).one_or_none()
    if row is None:
        return None
    claimed = ClaimedBonus(
        grant_public_id=row.o_grant_public_id,
        slot_no=row.o_slot_no,
        amount_paise=row.o_amount_paise,
        remaining_slots=row.o_remaining_slots,
        state=row.o_state,
    )
    await record_audit(
        session,
        actor=CLAIM_ACTOR,
        action="promotion.bonus_granted",
        resource_type="promotion_grant",
        resource_id=claimed.grant_public_id,
        after={
            "user_id": user_public_id,
            "slot_no": claimed.slot_no,
            "amount_paise": claimed.amount_paise,
            "remaining_slots": claimed.remaining_slots,
            "capacity_adjustment_id": row.o_adjustment_public_id,
            "consent_policy_version": consent_policy_version,
        },
    )
    await enqueue_event(
        session,
        aggregate_type="promotion_grant",
        aggregate_id=claimed.grant_public_id,
        event_type="promotion.bonus_granted",
        payload={"user_id": user_public_id, "amount_paise": claimed.amount_paise},
    )
    if claimed.state != "USABLE":
        # The account was already restricted: the same audit trail as a later status change.
        action = claimed.state.lower()
        await record_audit(
            session,
            actor=CLAIM_ACTOR,
            action=f"promotion.bonus_{action}",
            resource_type="promotion_grant",
            resource_id=claimed.grant_public_id,
            before={"state": "USABLE"},
            after={
                "state": claimed.state,
                "cause": row.o_status_cause,
                "capacity_change_paise": -claimed.amount_paise,
                "capacity_adjustment_id": row.o_status_adjustment_public_id,
            },
            reason="Account restricted when the bonus was granted",
        )
        await enqueue_event(
            session,
            aggregate_type="promotion_grant",
            aggregate_id=claimed.grant_public_id,
            event_type=f"promotion.bonus_{action}",
            payload={"state": claimed.state},
        )
    return claimed


async def _event(
    session: AsyncSession,
    grant_id: uuid.UUID,
    seq_no: int,
    event_type: str,
    *,
    cause: str,
    actor: Actor,
    reason: str,
    cause_ref: uuid.UUID | None = None,
) -> uuid.UUID:
    event_id = uuid7()
    await session.execute(
        pg_insert(PromotionGrantEvent).values(
            id=event_id,
            grant_id=grant_id,
            seq_no=seq_no,
            event_type=event_type,
            cause=cause[:64],
            cause_ref=cause_ref,
            actor=(actor.actor_id or actor.actor_type)[:64],
            reason=reason,
        )
    )
    return event_id


# ---- lock, unlock and revoke (hooks for P8 status events and P10 staff actions) ------------
async def _grant_for(session: AsyncSession, user_id: uuid.UUID) -> PromotionGrant | None:
    return (
        await session.execute(
            select(PromotionGrant)
            .join(PromotionCampaign, PromotionCampaign.id == PromotionGrant.campaign_id)
            .where(PromotionCampaign.code == CAMPAIGN_CODE, PromotionGrant.user_id == user_id)
        )
    ).scalar_one_or_none()


async def _state(session: AsyncSession, grant_id: uuid.UUID) -> tuple[GrantState, int, str]:
    row = (
        await session.execute(
            select(grant_states.c.state, grant_states.c.last_seq_no).where(
                grant_states.c.grant_id == grant_id
            )
        )
    ).one()
    last_type = (
        await session.execute(
            select(PromotionGrantEvent.event_type).where(
                PromotionGrantEvent.grant_id == grant_id,
                PromotionGrantEvent.seq_no == row.last_seq_no,
            )
        )
    ).scalar_one()
    return row.state, row.last_seq_no, last_type


async def _apply(
    session: AsyncSession,
    grant_id: uuid.UUID,
    action: GrantAction,
    *,
    actor: Actor,
    cause: str,
    reason: str,
    cause_ref: uuid.UUID | None,
) -> bool:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"promotion-grant:{grant_id}"},
    )
    grant = (
        await session.execute(select(PromotionGrant).where(PromotionGrant.id == grant_id))
    ).scalar_one()
    state, last_seq, _ = await _state(session, grant_id)
    if (
        state == "REVOKED"
        or (action == "LOCKED" and state != "USABLE")
        or (action == "UNLOCKED" and state != "LOCKED")
    ):
        return False  # already in the requested state, or revoked for good
    event_id = await _event(
        session,
        grant_id,
        last_seq + 1,
        action,
        cause=cause,
        actor=actor,
        reason=reason,
        cause_ref=cause_ref,
    )
    source: capacity.PromotionSource | None
    if action == "LOCKED":
        source, amount = "PROMOTIONAL_BONUS_LOCK", -grant.amount_paise
    elif action == "UNLOCKED":
        source, amount = "PROMOTIONAL_BONUS_UNLOCK", grant.amount_paise
    elif state == "USABLE":
        source, amount = "PROMOTIONAL_BONUS_REVOCATION", -grant.amount_paise
    else:
        source, amount = None, 0  # revoking a locked bonus: its removal becomes permanent
    if source is not None:
        await capacity.record_promotion_entry(
            session,
            user_id=grant.user_id,
            source=source,
            source_ref=event_id,
            amount_paise=amount,
            reason=f"{reason} ({grant.public_id})",
            flag_deficit=action == "REVOKED",
        )
    await record_audit(
        session,
        actor=actor,
        action=f"promotion.bonus_{action.lower()}",
        resource_type="promotion_grant",
        resource_id=grant.public_id,
        before={"state": state},
        after={
            "state": "USABLE" if action == "UNLOCKED" else action,
            "cause": cause,
            "capacity_change_paise": amount,
        },
        reason=reason,
    )
    await enqueue_event(
        session,
        aggregate_type="promotion_grant",
        aggregate_id=grant.public_id,
        event_type=f"promotion.bonus_{action.lower()}",
        payload={"state": "USABLE" if action == "UNLOCKED" else action},
    )
    return True


async def lock_bonus(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    actor: Actor,
    cause: str,
    reason: str,
    cause_ref: uuid.UUID | None = None,
) -> bool:
    """Lock the usable contribution while the account is temporarily restricted."""
    grant = await _grant_for(session, user_id)
    return grant is not None and await _apply(
        session, grant.id, "LOCKED", actor=actor, cause=cause, reason=reason, cause_ref=cause_ref
    )


async def unlock_bonus(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    actor: Actor,
    cause: str,
    reason: str,
    cause_ref: uuid.UUID | None = None,
) -> bool:
    """Restore the preserved contribution after a legitimate unblock."""
    grant = await _grant_for(session, user_id)
    return grant is not None and await _apply(
        session, grant.id, "UNLOCKED", actor=actor, cause=cause, reason=reason, cause_ref=cause_ref
    )


async def revoke_bonus(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    actor: Actor,
    cause: str,
    reason: str,
    cause_ref: uuid.UUID | None = None,
) -> bool:
    """Make the bonus permanently unusable after a permanent ban (an audited removal)."""
    grant = await _grant_for(session, user_id)
    return grant is not None and await _apply(
        session, grant.id, "REVOKED", actor=actor, cause=cause, reason=reason, cause_ref=cause_ref
    )


async def apply_account_status(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    new_status: str,
    actor: Actor,
    reason: str,
    cause_ref: uuid.UUID | None = None,
) -> GrantAction | None:
    """The one entry point for account-status changes (P8 status events, P10 staff actions):
    a temporary restriction locks, ``ACTIVE`` unlocks, a permanent restriction revokes. Other
    statuses (account deletion, Q-053) change nothing. Returns the action taken, if any."""
    cause = f"ACCOUNT_{new_status}"
    if new_status in TEMPORARY_RESTRICTIONS:
        done = await lock_bonus(
            session, user_id=user_id, actor=actor, cause=cause, reason=reason, cause_ref=cause_ref
        )
        return "LOCKED" if done else None
    if new_status == "ACTIVE":
        done = await unlock_bonus(
            session, user_id=user_id, actor=actor, cause=cause, reason=reason, cause_ref=cause_ref
        )
        return "UNLOCKED" if done else None
    if new_status in PERMANENT_RESTRICTIONS:
        done = await revoke_bonus(
            session, user_id=user_id, actor=actor, cause=cause, reason=reason, cause_ref=cause_ref
        )
        return "REVOKED" if done else None
    return None


async def user_bonus(session: AsyncSession, user_id: uuid.UUID) -> UserBonus | None:
    """The caller's own bonus for the history and the Sell screen (never a balance)."""
    row = (
        await session.execute(
            select(
                PromotionGrant.public_id,
                PromotionGrant.amount_paise,
                grant_states.c.state,
                PromotionGrant.created_at,
            )
            .join(grant_states, grant_states.c.grant_id == PromotionGrant.id)
            .join(PromotionCampaign, PromotionCampaign.id == PromotionGrant.campaign_id)
            .where(PromotionCampaign.code == CAMPAIGN_CODE, PromotionGrant.user_id == user_id)
        )
    ).one_or_none()
    return None if row is None else UserBonus(*row)
