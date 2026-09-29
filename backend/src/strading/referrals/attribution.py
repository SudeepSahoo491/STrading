"""Referral attribution at sign-up (PDF §19 "B signs up using code"; owner decision D-069).

There is **no referral-code field**. The only path is the referrer's App Link:

1. ``preview``: the app, opened from the link, sends the code it carries with the sign-up
   ticket of a phone that has just passed OTP. The backend answers only the referrer's masked
   username and a single-use **confirmation token** bound to that ticket (a
   ``referral_attribution_offers`` row). An unknown code, a blocked code or an inactive
   referrer all get the same ``REFERRAL_UNAVAILABLE``, and nothing is recorded.
2. The app shows "You were invited by su***p" with *Confirm referral* and *Continue without
   referral*. Only on *Confirm* does it send the token with ``register``.
3. ``record_at_registration`` (inside the account-creation transaction): consume the token
   for **this** ticket, advance the referrer's code counter under its row lock (the new value
   is the referral's ``sequence_no``) and insert the immutable ``referrals`` row. Any failure
   raises ``REFERRAL_UNAVAILABLE`` and rolls the whole registration back, so the sign-up
   ticket stays usable and the user can continue without a referral.

The client never names a referrer and never sends a "confirmed" flag the server trusts: the
relationship comes only from a server-issued token, for a code the server resolved itself. A
database guard also requires the referred account to be created in the same transaction, so an
existing account can never gain a referrer.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import exists, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.auth.tokens import hash_secret, new_secret
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.core.masking import mask_username
from strading.db.models.identity import AuthChallenge, User
from strading.db.models.referrals import Referral, ReferralAttributionOffer, ReferralCode
from strading.ops.outbox import enqueue_event
from strading.referrals.codes import normalize_code

OFFER_PREFIX: Final = "ro_"
OFFER_TOKEN_PATTERN: Final = r"^ro_[A-Za-z0-9_-]{43}$"  # noqa: S105 - a format, not a secret


@dataclass(frozen=True, slots=True)
class ReferralPreview:
    referrer_display: str
    confirmation_token: str
    expires_at: datetime


def _unavailable() -> AppError:
    return AppError(ErrorCode.REFERRAL_UNAVAILABLE)


async def preview(
    session: AsyncSession,
    *,
    signup_ticket: str,
    raw_code: str,
    now: datetime,
    ttl: timedelta,
) -> ReferralPreview:
    ticket = (
        await session.execute(
            select(AuthChallenge.id, AuthChallenge.expires_at).where(
                AuthChallenge.secret_hash == hash_secret(signup_ticket),
                AuthChallenge.kind == "SIGNUP_TICKET",
                AuthChallenge.consumed_at.is_(None),
                AuthChallenge.expires_at > now,
            )
        )
    ).one_or_none()
    if ticket is None:
        raise AppError(ErrorCode.SIGNUP_TICKET_INVALID)
    code = normalize_code(raw_code)
    if code is None:
        raise _unavailable()
    referrer = (
        await session.execute(
            select(ReferralCode.id, User.username)
            .join(User, User.id == ReferralCode.user_id)
            .where(
                ReferralCode.code == code,
                ReferralCode.status == "ACTIVE",
                User.status == "ACTIVE",
            )
        )
    ).one_or_none()
    if referrer is None:
        raise _unavailable()
    token = new_secret(OFFER_PREFIX)
    expires_at = min(ticket.expires_at, now + ttl)
    await session.execute(
        pg_insert(ReferralAttributionOffer).values(
            id=uuid7(),
            signup_challenge_id=ticket.id,
            referral_code_id=referrer.id,
            offer_hash=hash_secret(token),
            expires_at=expires_at,
        )
    )
    return ReferralPreview(mask_username(referrer.username), token, expires_at)


async def record_at_registration(
    session: AsyncSession,
    *,
    signup_challenge_id: uuid.UUID,
    confirmation_token: str,
    referred_user_id: uuid.UUID,
    referred_public_id: str,
    now: datetime,
) -> None:
    """Record the confirmed attribution in the account-creation transaction (D-069)."""
    code_id = (
        await session.execute(
            update(ReferralAttributionOffer)
            .where(
                ReferralAttributionOffer.offer_hash == hash_secret(confirmation_token),
                ReferralAttributionOffer.signup_challenge_id == signup_challenge_id,
                ReferralAttributionOffer.consumed_at.is_(None),
                ReferralAttributionOffer.expires_at > now,
            )
            .values(consumed_at=now)
            .returning(ReferralAttributionOffer.referral_code_id)
        )
    ).scalar_one_or_none()
    if code_id is None:
        raise _unavailable()
    # The row lock on the code serializes concurrent sign-ups under one referrer, so serial
    # numbers are dense and in order (PDF §0A "who is referred after whom").
    advanced = (
        await session.execute(
            update(ReferralCode)
            .where(
                ReferralCode.id == code_id,
                ReferralCode.status == "ACTIVE",
                exists().where(User.id == ReferralCode.user_id, User.status == "ACTIVE"),
            )
            .values(referrals_recorded=ReferralCode.referrals_recorded + 1, updated_at=now)
            .returning(ReferralCode.user_id, ReferralCode.referrals_recorded)
        )
    ).one_or_none()
    if advanced is None:
        raise _unavailable()
    referral_id = uuid7()
    await session.execute(
        pg_insert(Referral).values(
            id=referral_id,
            referrer_user_id=advanced.user_id,
            referred_user_id=referred_user_id,
            referral_code_id=code_id,
            sequence_no=advanced.referrals_recorded,
            attribution_source="DEEP_LINK",
            confirmed_at=now,
        )
    )
    referrer_public_id = (
        await session.execute(select(User.public_id).where(User.id == advanced.user_id))
    ).scalar_one()
    await record_audit(
        session,
        actor=Actor("USER", referred_public_id),
        action="referral.recorded",
        resource_type="referral",
        resource_id=str(referral_id),
        after={
            "referrer": referrer_public_id,
            "referred": referred_public_id,
            "sequence_no": advanced.referrals_recorded,
            "attribution_source": "DEEP_LINK",
        },
    )
    await enqueue_event(
        session,
        aggregate_type="user",
        aggregate_id=referrer_public_id,
        event_type="referral.recorded",
        payload={"referrer": referrer_public_id, "sequence_no": advanced.referrals_recorded},
    )
