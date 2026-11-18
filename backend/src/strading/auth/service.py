"""Authentication and session use cases (PDF §3, §48; D-005, D-042, D-043, D-044).

Flow (D-005, D-043):
1. ``start``: normalize the phone, apply rate limits and return a single-use login nonce
   bound to the phone's lookup hash. The answer is identical for known and unknown phones.
2. The app completes the OTP with Firebase and obtains an ID token.
3. ``verify``: verify the ID token, take the phone **only** from it, and consume the nonce
   for the same phone. An existing account signs in. A new phone gets **no account yet**,
   only a short-lived, single-use sign-up ticket.
4. ``register``: consume the ticket and create the user (with its required, immutable
   username), its auth identity and its first session in **one transaction**.
   ``UNIQUE(phone_lookup_hash)`` guarantees one account per phone even under races.

Sessions (D-042, lifetime superseded by D-099): every successful refresh rotates the refresh
token; by default a refresh token has no time-based expiry (persistent sign-in), so a session
ends only on logout, revocation, reuse or another security event. Presenting an
already-rotated token is treated as theft: the whole session is revoked. Logout, per-session
revoke and suspicious-session invalidation are server-side and take effect on the next request,
because every request re-reads the session. OTP-only: there are no consumer passwords
(D-044). No device binding or proof-of-possession in V1 (D-065).

P8 (owner D-076 items 6 and 7):

* **One active session per account.** A successful OTP sign-in revokes the account's previous
  session (``REPLACED``), with a ``SESSION_REPLACED`` security event, an audit entry and an
  in-app notice; a partial unique index backs the rule. After a logout the account may sign in
  anywhere. No device binding.
* **Integrity failure** on a refresh or step-up of an existing session revokes that session
  (``SUSPICIOUS``) and records an ``INTEGRITY_FAILED`` event and a risk signal. A *missing*
  token is only refused, as before, so a flaky client is not signed out.
* **Network change**: a refresh from another coarse network records ``NETWORK_CHANGED`` and a
  LOW risk signal (never a revocation by itself). Impossible-travel and ASN signals use the
  ``NetworkIntelligence`` interface; without a provider (until P12) they are unavailable.
* **Phone change** revokes every session in the database itself (migration 0010 trigger).
* **Blocked phones** (B4): a phone on the audited block list is refused at verification with
  the generic failure; ``start`` answers identically for every phone (enumeration
  resistance). A behaviour-restricted account is never phone-blocked.

Security-relevant events are audited (hash-chained) and written to the security log.
"""

from __future__ import annotations

import hashlib
import ipaddress
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, exists, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.auth.authz import fetch_owned_one, owned_by
from strading.auth.capabilities import (
    CONSENT_POLICY_KEY,
    CapabilityState,
    DocumentRef,
    accepted_documents,
    capability_state,
    evaluate,
    load_policy,
)
from strading.auth.context import AuthContext
from strading.auth.device_keys import ProvenKey, proof_invalid
from strading.auth.firebase import IdentityTokenError, VerifiedPhoneIdentity
from strading.auth.integrity import MISSING_VERDICT, IntegrityVerdict
from strading.auth.network_intel import compare
from strading.auth.phone import InvalidPhoneError, normalize_phone
from strading.auth.security_log import security_event
from strading.auth.services import AuthServices
from strading.auth.tokens import (
    LOGIN_NONCE_PREFIX,
    REFRESH_TOKEN_PREFIX,
    SIGNUP_TICKET_PREFIX,
    AccessClaims,
    InvalidAccessTokenError,
    hash_secret,
    new_secret,
)
from strading.auth.usernames import check_username_allowed
from strading.behaviour.points import current_points
from strading.behaviour.views import points_text
from strading.core.envelope import ErrorDetail
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.db.engine import Database
from strading.db.models.conduct import BehaviourAccount, BlockedPhone, SessionSecurityEvent
from strading.db.models.identity import (
    AuthChallenge,
    ConsentRecord,
    Device,
    DeviceKey,
    RefreshToken,
    User,
    UserAuthIdentity,
    UserSession,
)
from strading.db.public_ids import insert_with_public_id, violated_constraint
from strading.fraud import signals as fraud_signals
from strading.fraud.policies import RISK_KEY, FraudRiskPolicy
from strading.ops.outbox import enqueue_event
from strading.promotions.first_1000 import claim_on_terms_completed
from strading.referrals.accountability import referrer_of
from strading.referrals.attribution import ReferralPreview, preview, record_at_registration
from strading.runtime_config import get_current_policy

logger = logging.getLogger(__name__)

FIREBASE_PHONE = "FIREBASE_PHONE"
_HOUR = 3600
_INSTALLATION_DOMAIN = b"strading:installation:v1:"


# ------------------------------------------------------------------------------ values
@dataclass(frozen=True, slots=True)
class ClientInfo:
    installation_id: uuid.UUID
    platform: str
    app_version: str
    ip: str | None

    @property
    def ip_coarse(self) -> str | None:
        return coarse_ip(self.ip)


@dataclass(frozen=True, slots=True)
class TokenBundle:
    access_token: str
    access_token_expires_in: int
    refresh_token: str
    refresh_token_expires_in: int | None


@dataclass(frozen=True, slots=True)
class AccountSummary:
    public_id: str
    username: str
    phone_last4: str
    status: str
    capabilities: dict[str, bool]
    terms_required: list[DocumentRef]
    behaviour_points_display: str  # P8: "8.0 / 10", a server value (D-076)


@dataclass(frozen=True, slots=True)
class SignedIn:
    tokens: TokenBundle
    user: AccountSummary


@dataclass(frozen=True, slots=True)
class RegistrationRequired:
    signup_ticket: str
    expires_in: int


@dataclass(frozen=True, slots=True)
class SessionView:
    session_id: str
    platform: str
    app_version: str
    created_at: datetime
    last_seen_at: datetime
    current: bool


@dataclass(frozen=True, slots=True)
class _UserRow:
    id: uuid.UUID
    public_id: str
    username: str
    phone_last4: str
    status: str


# ----------------------------------------------------------------------------- helpers
def coarse_ip(host: str | None) -> str | None:
    """IPv4 /24 or IPv6 /48 network: enough for abuse signals, not a precise address."""
    if not host:
        return None
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return None
    prefix = 24 if address.version == 4 else 48
    return str(ipaddress.ip_network(f"{address}/{prefix}", strict=False))


def _installation_hash(installation_id: uuid.UUID) -> bytes:
    return hashlib.sha256(_INSTALLATION_DOMAIN + installation_id.bytes).digest()


def _phone_error(location: str) -> AppError:
    return AppError(
        ErrorCode.VALIDATION_ERROR, details=[ErrorDetail(loc=location, type="phone_invalid")]
    )


def _verification_failed() -> AppError:
    return AppError(ErrorCode.UNAUTHENTICATED, "Phone verification failed. Please try again.")


def _user_actor(public_id: str) -> Actor:
    return Actor("USER", public_id)


async def _phone_blocked(session: AsyncSession, lookup_hash: bytes) -> bool:
    found = (
        await session.execute(
            select(BlockedPhone.id).where(
                BlockedPhone.phone_lookup_hash == lookup_hash, BlockedPhone.lifted_at.is_(None)
            )
        )
    ).first()
    return found is not None


async def _security_record(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    session_id: uuid.UUID | None,
    event_type: str,
    from_network: str | None = None,
    to_network: str | None = None,
    detail: dict[str, object] | None = None,
) -> None:
    await session.execute(
        pg_insert(SessionSecurityEvent).values(
            id=uuid7(),
            user_id=user_id,
            session_id=session_id,
            event_type=event_type,
            from_network=from_network,
            to_network=to_network,
            detail=detail or {},
        )
    )


def require_integrity(verdict: IntegrityVerdict, *, endpoint: str) -> None:
    if not verdict.passed:
        security_event("auth.integrity_failed", endpoint=endpoint, verdict=verdict.label)
        raise AppError(ErrorCode.INTEGRITY_CHECK_FAILED)


# ----------------------------------------------------------------------------- service
class AuthService:
    def __init__(self, db: Database, services: AuthServices) -> None:
        self._db = db
        self._s = services

    # ---- step 1: start ----------------------------------------------------------------
    async def start(self, raw_phone: str, *, ip: str | None) -> tuple[str, int]:
        settings = self._s.settings
        try:
            e164 = normalize_phone(
                raw_phone,
                default_region=settings.phone_default_region,
                allowed_regions=settings.phone_allowed_regions,
            )
        except InvalidPhoneError:
            raise _phone_error("body.phone") from None
        lookup_hash = self._s.vault.lookup_hash(e164)
        await self._limit_ip("auth.start.ip", ip)
        await self._s.rate_limiter.hit(
            "auth.start.phone",
            lookup_hash.hex(),
            limit=self._s.limits.start_per_phone_per_hour,
            window_seconds=_HOUR,
        )
        if not settings.app_registration_enabled:
            # D-143: refuse a number with no account before the app asks Firebase for an SMS.
            async with self._db.transaction() as session:
                user = await self._user_by_phone_hash(session, lookup_hash)
            if user is None or user.status == "DELETED":
                security_event("auth.start_unregistered_phone")
                raise AppError(ErrorCode.PHONE_NOT_REGISTERED)
        nonce = new_secret(LOGIN_NONCE_PREFIX)
        now = self._s.clock()
        async with self._db.transaction() as session:
            await session.execute(
                pg_insert(AuthChallenge).values(
                    id=uuid7(),
                    kind="LOGIN_NONCE",
                    secret_hash=hash_secret(nonce),
                    phone_lookup_hash=lookup_hash,
                    phone_hmac_key_version=1,
                    expires_at=now + self._s.login_nonce_ttl,
                )
            )
        return nonce, int(self._s.login_nonce_ttl.total_seconds())

    # ---- step 3: verify ---------------------------------------------------------------
    async def verify(
        self,
        *,
        firebase_id_token: str,
        nonce: str,
        client: ClientInfo,
        verdict: IntegrityVerdict,
        device_key: ProvenKey | None = None,
    ) -> SignedIn | RegistrationRequired:
        await self._limit_ip("auth.verify.ip", client.ip)
        identity = await self._verified_identity(firebase_id_token)
        e164 = self._normalize_verified_phone(identity)
        lookup_hash = self._s.vault.lookup_hash(e164)
        now = self._s.clock()
        async with self._db.transaction() as session:
            consumed = (
                await session.execute(
                    update(AuthChallenge)
                    .where(
                        AuthChallenge.secret_hash == hash_secret(nonce),
                        AuthChallenge.kind == "LOGIN_NONCE",
                        AuthChallenge.phone_lookup_hash == lookup_hash,
                        AuthChallenge.consumed_at.is_(None),
                        AuthChallenge.expires_at > now,
                    )
                    .values(consumed_at=now)
                    .returning(AuthChallenge.id)
                )
            ).scalar_one_or_none()
            if consumed is None:
                security_event("auth.nonce_rejected")
                raise _verification_failed()
            if await _phone_blocked(session, lookup_hash):
                # B4: the same generic answer as any failed verification.
                security_event("auth.blocked_phone_refused")
                raise _verification_failed()

            user = await self._user_by_phone_hash(session, lookup_hash)
            if user is None and not self._s.settings.app_registration_enabled:
                # D-143: the app signs in only (normally refused already at ``start``).
                security_event("auth.verify_unregistered_phone")
                raise AppError(ErrorCode.PHONE_NOT_REGISTERED)
            if user is None:
                protected = self._s.vault.protect(e164)
                ticket = new_secret(SIGNUP_TICKET_PREFIX)
                await session.execute(
                    pg_insert(AuthChallenge).values(
                        id=uuid7(),
                        kind="SIGNUP_TICKET",
                        secret_hash=hash_secret(ticket),
                        phone_lookup_hash=protected.lookup_hash,
                        phone_hmac_key_version=protected.hmac_key_version,
                        phone_encrypted=protected.encrypted,
                        phone_key_version=protected.key_version,
                        phone_last4=protected.last4,
                        provider_subject=identity.subject,
                        expires_at=now + self._s.signup_ticket_ttl,
                    )
                )
                security_event("auth.registration_required")
                return RegistrationRequired(
                    signup_ticket=ticket, expires_in=int(self._s.signup_ticket_ttl.total_seconds())
                )

            if user.status == "DELETED":
                security_event("auth.login_refused", user_public_id=user.public_id)
                raise AppError(ErrorCode.ACCOUNT_RESTRICTED)
            await self._link_identity(session, user, identity.subject)
            tokens, new_device, session_public_id = await self._open_session(
                session, user, client, verdict, now, device_key
            )
            await record_audit(
                session,
                actor=_user_actor(user.public_id),
                action="auth.login",
                resource_type="user_session",
                resource_id=session_public_id,
                after={"platform": client.platform, "new_device": new_device},
                ip_coarse=client.ip_coarse,
            )
            if new_device:
                await enqueue_event(
                    session,
                    aggregate_type="user",
                    aggregate_id=user.public_id,
                    event_type="user.new_device_sign_in",
                    payload={"session_public_id": session_public_id, "platform": client.platform},
                )
            summary = await self._summary(session, user)
        security_event(
            "auth.login", user_public_id=user.public_id, session_public_id=session_public_id
        )
        return SignedIn(tokens=tokens, user=summary)

    # ---- step 4: register -------------------------------------------------------------
    async def register(
        self,
        *,
        signup_ticket: str,
        username: str,
        client: ClientInfo,
        verdict: IntegrityVerdict,
        referral_confirmation: str | None = None,
        device_key: ProvenKey | None = None,
    ) -> SignedIn:
        if not self._s.settings.app_registration_enabled:
            # D-143: new members register on the website; the app never creates an account.
            security_event("auth.app_registration_refused")
            raise AppError(ErrorCode.PHONE_NOT_REGISTERED)
        await self._limit_ip("auth.register.ip", client.ip)
        now = self._s.clock()
        try:
            async with self._db.transaction() as session:
                # Q-039: before the ticket is consumed, so a refused name can be changed.
                await check_username_allowed(session, username)
                ticket = (
                    await session.execute(
                        update(AuthChallenge)
                        .where(
                            AuthChallenge.secret_hash == hash_secret(signup_ticket),
                            AuthChallenge.kind == "SIGNUP_TICKET",
                            AuthChallenge.consumed_at.is_(None),
                            AuthChallenge.expires_at > now,
                        )
                        .values(consumed_at=now)
                        .returning(
                            AuthChallenge.id,
                            AuthChallenge.phone_lookup_hash,
                            AuthChallenge.phone_hmac_key_version,
                            AuthChallenge.phone_encrypted,
                            AuthChallenge.phone_key_version,
                            AuthChallenge.phone_last4,
                            AuthChallenge.provider_subject,
                        )
                    )
                ).one_or_none()
                if ticket is None:
                    raise AppError(ErrorCode.SIGNUP_TICKET_INVALID)

                user = await self.create_account(
                    session,
                    ticket=ticket,
                    username=username,
                    referral_confirmation=referral_confirmation,
                    now=now,
                )
                tokens, _, session_public_id = await self._open_session(
                    session, user, client, verdict, now, device_key
                )
                if referral_confirmation is not None:
                    await self._referral_signals(session, user.id, now)
                actor = _user_actor(user.public_id)
                await record_audit(
                    session,
                    actor=actor,
                    action="account.created",
                    resource_type="user",
                    resource_id=user.public_id,
                    after={"username": username, "status": "ACTIVE"},
                    ip_coarse=client.ip_coarse,
                )
                await record_audit(
                    session,
                    actor=actor,
                    action="auth.login",
                    resource_type="user_session",
                    resource_id=session_public_id,
                    after={"platform": client.platform, "new_device": True},
                    ip_coarse=client.ip_coarse,
                )
                summary = await self._summary(session, user)
        except IntegrityError as exc:
            constraint = violated_constraint(exc)
            if constraint == "uq_users_username":
                raise AppError(ErrorCode.USERNAME_UNAVAILABLE) from None
            if constraint in {
                "uq_users_phone_lookup_hash",
                "uq_user_auth_identities_provider_provider_subject",
            }:
                security_event("auth.duplicate_registration_blocked")
                raise AppError(
                    ErrorCode.CONFLICT_STATE,
                    "An account already exists for this phone number. Please sign in.",
                ) from None
            raise
        security_event(
            "auth.account_created",
            user_public_id=user.public_id,
            session_public_id=session_public_id,
        )
        return SignedIn(tokens=tokens, user=summary)

    async def create_account(
        self,
        session: AsyncSession,
        *,
        ticket: Any,
        username: str,
        referral_confirmation: str | None,
        now: datetime,
    ) -> _UserRow:
        """Insert the user, its Firebase identity link, its behaviour account and a confirmed
        referral from a consumed sign-up ticket, in the caller's transaction (D-043, D-069,
        D-076). Shared by the app's sign-up and the website's (D-133); ``UNIQUE`` constraints
        make a second account for one phone impossible, even under races."""
        user_id = uuid7()
        user_public_id = await insert_with_public_id(
            session,
            "USR",
            lambda public_id: pg_insert(User).values(
                id=user_id,
                public_id=public_id,
                username=username,
                phone_encrypted=ticket.phone_encrypted,
                phone_key_version=ticket.phone_key_version,
                phone_lookup_hash=ticket.phone_lookup_hash,
                phone_hmac_key_version=ticket.phone_hmac_key_version,
                phone_last4=ticket.phone_last4,
            ),
            constraint="uq_users_public_id",
        )
        user = _UserRow(
            id=user_id,
            public_id=user_public_id,
            username=username,
            phone_last4=ticket.phone_last4,
            status="ACTIVE",
        )
        await session.execute(
            pg_insert(UserAuthIdentity).values(
                id=uuid7(),
                user_id=user.id,
                provider=FIREBASE_PHONE,
                provider_subject=ticket.provider_subject,
            )
        )
        # P8 (D-076): every account starts with a behaviour account at 10.0 points.
        await session.execute(pg_insert(BehaviourAccount).values(user_id=user.id))
        if referral_confirmation is not None:
            # D-069: only a server-issued, user-confirmed attribution for this ticket.
            await record_at_registration(
                session,
                signup_challenge_id=ticket.id,
                confirmation_token=referral_confirmation,
                referred_user_id=user.id,
                referred_public_id=user.public_id,
                now=now,
            )
        return user

    # ---- shared with the customer website (D-133) -------------------------------------------
    async def verified_phone(self, firebase_id_token: str) -> tuple[VerifiedPhoneIdentity, str]:
        """The Firebase phone identity and its E.164 number, verified exactly as for the app
        (signature, project, provider ``phone``); the phone comes only from the token."""
        identity = await self._verified_identity(firebase_id_token)
        return identity, self._normalize_verified_phone(identity)

    async def user_by_phone_hash(
        self, session: AsyncSession, lookup_hash: bytes
    ) -> _UserRow | None:
        return await self._user_by_phone_hash(session, lookup_hash)

    async def referral_signals(
        self, session: AsyncSession, referred_id: uuid.UUID, now: datetime
    ) -> None:
        await self._referral_signals(session, referred_id, now)

    async def limit_ip(self, bucket: str, ip: str | None) -> None:
        await self._limit_ip(bucket, ip)

    async def require_registered_phone(self, raw_phone: str, *, ip: str | None) -> None:
        """D-143: website sign-in and "Forgot password" ask this BEFORE Firebase sends a code.

        Raises ``PHONE_NOT_REGISTERED`` for a number with no account. Limited per IP and per
        phone like the app's sign-in start, so it cannot be used to test numbers in bulk."""
        settings = self._s.settings
        try:
            e164 = normalize_phone(
                raw_phone,
                default_region=settings.phone_default_region,
                allowed_regions=settings.phone_allowed_regions,
            )
        except InvalidPhoneError:
            raise _phone_error("body.phone") from None
        lookup_hash = self._s.vault.lookup_hash(e164)
        await self._limit_ip("auth.phone_check.ip", ip)
        await self._s.rate_limiter.hit(
            "auth.phone_check.phone",
            lookup_hash.hex(),
            limit=self._s.limits.start_per_phone_per_hour,
            window_seconds=_HOUR,
        )
        async with self._db.transaction() as session:
            user = await self._user_by_phone_hash(session, lookup_hash)
        if user is None or user.status == "DELETED":
            security_event("auth.phone_check_unregistered")
            raise AppError(ErrorCode.PHONE_NOT_REGISTERED)

    # ---- referral attribution (D-069) ---------------------------------------------------
    async def referral_preview(
        self, *, signup_ticket: str, referral_code: str, ip: str | None
    ) -> ReferralPreview:
        """The masked referrer and a confirmation token for the App Link's code (D-069)."""
        await self._limit_ip("auth.referral_preview.ip", ip)
        async with self._db.transaction() as session:
            return await preview(
                session,
                signup_ticket=signup_ticket,
                raw_code=referral_code,
                now=self._s.clock(),
                ttl=timedelta(seconds=self._s.settings.referral_offer_ttl_seconds),
            )

    # ---- sessions -----------------------------------------------------------------------
    async def refresh(
        self,
        refresh_token: str,
        *,
        ip: str | None = None,
        device_key: ProvenKey | None = None,
    ) -> TokenBundle:
        now = self._s.clock()
        reuse_detected: str | None = None
        async with self._db.transaction() as session:
            row = (
                await session.execute(
                    select(
                        RefreshToken.id,
                        RefreshToken.expires_at,
                        RefreshToken.rotated_at,
                        UserSession.id.label("session_id"),
                        UserSession.public_id.label("session_public_id"),
                        UserSession.revoked_at,
                        UserSession.device_key_id,
                        User.public_id.label("user_public_id"),
                        User.status,
                    )
                    .join(UserSession, UserSession.id == RefreshToken.session_id)
                    .join(User, User.id == UserSession.user_id)
                    .where(RefreshToken.token_hash == hash_secret(refresh_token))
                    .with_for_update(of=[RefreshToken, UserSession])
                )
            ).one_or_none()
            if row is None:
                raise AppError(ErrorCode.UNAUTHENTICATED)
            if row.revoked_at is not None:
                raise AppError(ErrorCode.SESSION_REVOKED)
            if row.device_key_id is not None and (
                device_key is None or device_key.id != row.device_key_id
            ):
                # D-139: the session was opened with an attested key; the refresh token alone,
                # even if copied, cannot rotate it. The token is not consumed here.
                security_event(
                    "device.proof_rejected",
                    reason="key_not_sessions" if device_key else "proof_missing",
                )
                raise proof_invalid()
            if row.rotated_at is not None:
                # A rotated token came back: it was copied. Revoke the whole session (D-042).
                await self._revoke(session, row.session_id, "REFRESH_REUSE", now)
                await record_audit(
                    session,
                    actor=_user_actor(row.user_public_id),
                    action="auth.refresh_reuse_detected",
                    resource_type="user_session",
                    resource_id=row.session_public_id,
                    reason="A rotated refresh token was presented again.",
                )
                reuse_detected = row.session_public_id
            elif row.expires_at is not None and row.expires_at <= now:
                raise AppError(ErrorCode.SESSION_REVOKED)
            elif row.status == "DELETED":
                await self._revoke(session, row.session_id, "ACCOUNT_DELETED", now)
            else:
                await session.execute(
                    update(RefreshToken).where(RefreshToken.id == row.id).values(rotated_at=now)
                )
                await session.execute(
                    update(UserSession)
                    .where(UserSession.id == row.session_id)
                    .values(last_seen_at=now)
                )
                await self._network_check(session, row.session_id, coarse_ip(ip), now)
                return await self._issue_tokens(
                    session,
                    session_id=row.session_id,
                    claims=AccessClaims(row.user_public_id, row.session_public_id),
                    now=now,
                )
        if reuse_detected is not None:
            security_event("auth.refresh_reuse_detected", session_public_id=reuse_detected)
        raise AppError(ErrorCode.SESSION_REVOKED)

    async def revoke_on_integrity_failure(
        self,
        verdict: IntegrityVerdict,
        *,
        refresh_token: str | None = None,
        access_token: str | None = None,
    ) -> None:
        """B5 (owner D-076 item 6): a failed Play Integrity verdict on a session action
        (refresh, step-up) revokes that session (``SUSPICIOUS``) with a security event, a risk
        signal and an audit entry. A missing token revokes nothing (a flaky client is not signed
        out). The caller then refuses the request (``INTEGRITY_CHECK_FAILED``)."""
        security_event("auth.integrity_failed", verdict=verdict.label)
        if verdict.label == MISSING_VERDICT:
            return
        condition: ColumnElement[bool] | None = None
        if refresh_token:
            condition = UserSession.id.in_(
                select(RefreshToken.session_id).where(
                    RefreshToken.token_hash == hash_secret(refresh_token)
                )
            )
        elif access_token:
            try:
                claims = self._s.access_tokens.verify(access_token)
            except InvalidAccessTokenError:
                return
            condition = UserSession.public_id == claims.session_public_id
        if condition is None:
            return
        now = self._s.clock()
        async with self._db.transaction() as session:
            target = (
                await session.execute(
                    select(UserSession.id, UserSession.user_id, UserSession.public_id).where(
                        condition, UserSession.revoked_at.is_(None)
                    )
                )
            ).one_or_none()
            if target is None:
                return
            await self._revoke(session, target.id, "SUSPICIOUS", now)
            await _security_record(
                session,
                user_id=target.user_id,
                session_id=target.id,
                event_type="INTEGRITY_FAILED",
                detail={"verdict": verdict.label[:32]},
            )
            await fraud_signals.record(
                session,
                code="SESSION_INTEGRITY_FAILED",
                severity="MEDIUM",
                user_id=target.user_id,
                dedupe_key=f"SESSION_INTEGRITY_FAILED:{target.id}",
            )
            await record_audit(
                session,
                actor=Actor.system("integrity"),
                action="auth.session_revoked_integrity",
                resource_type="user_session",
                resource_id=target.public_id,
                reason="A Play Integrity verdict failed on this session (B5).",
            )

    async def _network_check(
        self, session: AsyncSession, session_id: uuid.UUID, network: str | None, now: datetime
    ) -> None:
        """B5: a refresh from another coarse network is a signal, never a revocation."""
        if network is None:
            return
        base = (
            await session.execute(
                select(UserSession.user_id, UserSession.ip_coarse, UserSession.created_at).where(
                    UserSession.id == session_id
                )
            )
        ).one()
        last = (
            await session.execute(
                select(SessionSecurityEvent.to_network, SessionSecurityEvent.created_at)
                .where(
                    SessionSecurityEvent.session_id == session_id,
                    SessionSecurityEvent.event_type == "NETWORK_CHANGED",
                )
                .order_by(SessionSecurityEvent.created_at.desc(), SessionSecurityEvent.id.desc())
                .limit(1)
            )
        ).one_or_none()
        previous, seen_at = (
            (last.to_network, last.created_at)
            if last
            else (
                base.ip_coarse,
                base.created_at,
            )
        )
        if previous is None or previous == network:
            return
        await _security_record(
            session,
            user_id=base.user_id,
            session_id=session_id,
            event_type="NETWORK_CHANGED",
            from_network=previous,
            to_network=network,
        )
        await fraud_signals.record(
            session,
            code="SESSION_NETWORK_CHANGED",
            severity="LOW",
            user_id=base.user_id,
            dedupe_key=f"SESSION_NETWORK_CHANGED:{session_id}:{network}",
        )
        intel = self._s.network_intel
        for signal in compare(
            await intel.lookup(previous), seen_at, await intel.lookup(network), now
        ):
            await _security_record(
                session,
                user_id=base.user_id,
                session_id=session_id,
                event_type=signal,
                from_network=previous,
                to_network=network,
            )
            await fraud_signals.record(
                session,
                code=f"SESSION_{signal}",
                severity="MEDIUM",
                user_id=base.user_id,
                dedupe_key=f"SESSION_{signal}:{session_id}:{network}",
            )

    async def logout(self, auth: AuthContext, *, ip: str | None) -> None:
        now = self._s.clock()
        async with self._db.transaction() as session:
            await self._revoke(session, auth.session_id, "LOGOUT", now)
            await record_audit(
                session,
                actor=_user_actor(auth.user_public_id),
                action="auth.logout",
                resource_type="user_session",
                resource_id=auth.session_public_id,
                ip_coarse=coarse_ip(ip),
            )
        security_event("auth.logout", session_public_id=auth.session_public_id)

    async def list_sessions(self, auth: AuthContext) -> list[SessionView]:
        now = self._s.clock()
        live_refresh = exists().where(
            RefreshToken.session_id == UserSession.id,
            RefreshToken.rotated_at.is_(None),
            or_(RefreshToken.expires_at.is_(None), RefreshToken.expires_at > now),
        )
        async with self._db.transaction() as session:
            rows = await session.execute(
                select(
                    UserSession.public_id,
                    UserSession.created_at,
                    UserSession.last_seen_at,
                    Device.platform,
                    Device.app_version,
                )
                .join(Device, Device.id == UserSession.device_id)
                .where(
                    owned_by(UserSession.user_id, auth),  # object-level scope (IDOR, §50)
                    UserSession.revoked_at.is_(None),
                    live_refresh,
                )
                .order_by(UserSession.last_seen_at.desc())
            )
            return [
                SessionView(
                    session_id=row.public_id,
                    platform=row.platform,
                    app_version=row.app_version,
                    created_at=row.created_at,
                    last_seen_at=row.last_seen_at,
                    current=row.public_id == auth.session_public_id,
                )
                for row in rows
            ]

    async def revoke_session(self, auth: AuthContext, session_public_id: str) -> None:
        try:
            public_id = normalize_public_id(session_public_id, expected_prefix="SES")
        except ValueError:
            raise AppError(ErrorCode.NOT_FOUND) from None
        now = self._s.clock()
        async with self._db.transaction() as session:
            # Another user's session answers 404, exactly like a missing one (§50).
            target = await fetch_owned_one(
                session,
                select(UserSession.id, UserSession.revoked_at).where(
                    UserSession.public_id == public_id
                ),
                owner_column=UserSession.user_id,
                auth=auth,
            )
            if target.revoked_at is not None:
                return
            await self._revoke(session, target.id, "USER_REVOKED", now)
            await record_audit(
                session,
                actor=_user_actor(auth.user_public_id),
                action="auth.session_revoked",
                resource_type="user_session",
                resource_id=public_id,
            )
        security_event("auth.session_revoked", session_public_id=public_id)

    async def step_up(self, auth: AuthContext, *, firebase_id_token: str) -> datetime:
        """Fresh-OTP re-authentication for sensitive actions (§48). Returns its expiry."""
        await self._s.rate_limiter.hit(
            "auth.step_up.user",
            auth.user_public_id,
            limit=self._s.limits.step_up_per_user_per_hour,
            window_seconds=_HOUR,
        )
        identity = await self._verified_identity(firebase_id_token)
        lookup_hash = self._s.vault.lookup_hash(self._normalize_verified_phone(identity))
        now = self._s.clock()
        if (now - identity.auth_time) > self._s.step_up_max_age:
            raise AppError(ErrorCode.STEP_UP_REQUIRED)
        async with self._db.transaction() as session:
            owner = (
                await session.execute(select(User.phone_lookup_hash).where(User.id == auth.user_id))
            ).scalar_one()
            if owner != lookup_hash:
                security_event("auth.step_up_phone_mismatch", user_public_id=auth.user_public_id)
                raise AppError(ErrorCode.STEP_UP_REQUIRED)
            await session.execute(
                update(UserSession).where(UserSession.id == auth.session_id).values(step_up_at=now)
            )
            await record_audit(
                session,
                actor=_user_actor(auth.user_public_id),
                action="auth.step_up",
                resource_type="user_session",
                resource_id=auth.session_public_id,
            )
        security_event("auth.step_up", session_public_id=auth.session_public_id)
        return now + self._s.step_up_max_age

    # ---- per-request authentication -----------------------------------------------------
    async def authenticate(self, access_token: str) -> AuthContext:
        try:
            claims = self._s.access_tokens.verify(access_token)
        except InvalidAccessTokenError:
            raise AppError(ErrorCode.UNAUTHENTICATED) from None
        async with self._db.transaction() as session:
            row = (
                await session.execute(
                    select(
                        UserSession.id,
                        UserSession.revoked_at,
                        UserSession.step_up_at,
                        UserSession.device_key_id,
                        User.id.label("user_id"),
                        User.status,
                    )
                    .join(User, User.id == UserSession.user_id)
                    .where(
                        UserSession.public_id == claims.session_public_id,
                        User.public_id == claims.user_public_id,
                    )
                )
            ).one_or_none()
        if row is None:
            raise AppError(ErrorCode.UNAUTHENTICATED)
        if row.revoked_at is not None or row.status == "DELETED":
            raise AppError(ErrorCode.SESSION_REVOKED)
        return AuthContext(
            user_id=row.user_id,
            user_public_id=claims.user_public_id,
            session_id=row.id,
            session_public_id=claims.session_public_id,
            status=row.status,
            step_up_at=row.step_up_at,
            device_key_id=row.device_key_id,
        )

    # ---- account --------------------------------------------------------------------------
    async def me(self, auth: AuthContext) -> AccountSummary:
        async with self._db.transaction() as session:
            user = await self._user_by_id(session, auth.user_id)
            return await self._summary(session, user)

    async def capabilities(self, auth: AuthContext) -> CapabilityState:
        async with self._db.transaction() as session:
            return await capability_state(session, user_id=auth.user_id, status=auth.status)

    async def accept_consent(
        self, auth: AuthContext, *, document_type: str, version: str, ip: str | None
    ) -> AccountSummary:
        async with self._db.transaction() as session:
            policy = await load_policy(session)
            if policy is None or document_type not in policy.documents:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    details=[ErrorDetail(loc="body.document_type", type="not_published")],
                )
            if policy.documents[document_type] != version:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    details=[ErrorDetail(loc="body.version", type="not_current_version")],
                )
            inserted = (
                await session.execute(
                    pg_insert(ConsentRecord)
                    .values(
                        id=uuid7(),
                        user_id=auth.user_id,
                        document_type=document_type,
                        document_version=version,
                        ip_coarse=coarse_ip(ip),
                    )
                    .on_conflict_do_nothing(
                        index_elements=["user_id", "document_type", "document_version"]
                    )
                    .returning(ConsentRecord.id)
                )
            ).scalar_one_or_none()
            if inserted is not None:
                await record_audit(
                    session,
                    actor=_user_actor(auth.user_public_id),
                    action="consent.accepted",
                    resource_type="consent",
                    resource_id=f"{document_type}:{version}",
                    ip_coarse=coarse_ip(ip),
                )
                # D-073 and the owner's correction: accepting the last mandatory document
                # completes the registration, and the first-1000 bonus is claimed right here,
                # in this transaction (no worker). A failure rolls the consent back too.
                current = await get_current_policy(session, CONSENT_POLICY_KEY)
                gate = evaluate(
                    status=auth.status,
                    policy=policy,
                    accepted=await accepted_documents(session, auth.user_id),
                )
                if current is not None and gate.policy_configured and not gate.terms_required:
                    await claim_on_terms_completed(
                        session,
                        user_id=auth.user_id,
                        user_public_id=auth.user_public_id,
                        consent_policy_version=current[0],
                    )
            user = await self._user_by_id(session, auth.user_id)
            return await self._summary(session, user)

    # ---- internals -------------------------------------------------------------------------
    async def _referral_signals(
        self, session: AsyncSession, referred_id: uuid.UUID, now: datetime
    ) -> None:
        """P8 referral-farming signals (§43). Signals only: a missing risk policy skips them
        (logged) rather than blocking a legitimate sign-up."""
        referrer = await referrer_of(session, referred_id)
        current = await get_current_policy(session, RISK_KEY)
        if referrer is None or current is None:
            if current is None:
                logger.error("fraud_risk_policy_unavailable")
            return
        await fraud_signals.on_referred_registration(
            session,
            referrer_id=referrer,
            referred_id=referred_id,
            policy=FraudRiskPolicy.model_validate(current[1]),
            now=now,
        )

    async def _limit_ip(self, bucket: str, ip: str | None) -> None:
        if ip is None:
            # An unresolved address is never one shared bucket for every caller (F1); the
            # per-phone and per-account limits still apply.
            return
        await self._s.rate_limiter.hit(
            bucket, ip, limit=self._s.limits.per_ip_per_hour, window_seconds=_HOUR
        )

    async def _verified_identity(self, token: str) -> VerifiedPhoneIdentity:
        try:
            return await self._s.identity.verify(token)
        except IdentityTokenError as exc:
            security_event("auth.identity_token_rejected", reason=str(exc))
            raise _verification_failed() from None

    def _normalize_verified_phone(self, identity: VerifiedPhoneIdentity) -> str:
        settings = self._s.settings
        try:
            return normalize_phone(
                identity.phone_number,
                default_region=settings.phone_default_region,
                allowed_regions=settings.phone_allowed_regions,
            )
        except InvalidPhoneError:
            raise _phone_error("body.firebase_id_token") from None

    async def _user_by_phone_hash(
        self, session: AsyncSession, lookup_hash: bytes
    ) -> _UserRow | None:
        row = (
            await session.execute(
                select(User.id, User.public_id, User.username, User.phone_last4, User.status).where(
                    User.phone_lookup_hash == lookup_hash
                )
            )
        ).one_or_none()
        return None if row is None else _UserRow(*row)

    async def _user_by_id(self, session: AsyncSession, user_id: uuid.UUID) -> _UserRow:
        row = (
            await session.execute(
                select(User.id, User.public_id, User.username, User.phone_last4, User.status).where(
                    User.id == user_id
                )
            )
        ).one()
        return _UserRow(*row)

    async def _link_identity(self, session: AsyncSession, user: _UserRow, subject: str) -> None:
        """Record the Firebase UID for this account; refuse a UID bound to another account."""
        await session.execute(
            pg_insert(UserAuthIdentity)
            .values(id=uuid7(), user_id=user.id, provider=FIREBASE_PHONE, provider_subject=subject)
            .on_conflict_do_nothing(index_elements=["provider", "provider_subject"])
        )
        linked = (
            await session.execute(
                select(UserAuthIdentity.user_id).where(
                    UserAuthIdentity.provider == FIREBASE_PHONE,
                    UserAuthIdentity.provider_subject == subject,
                )
            )
        ).scalar_one()
        if linked != user.id:
            security_event("auth.identity_mismatch", user_public_id=user.public_id)
            raise _verification_failed()

    async def _open_session(
        self,
        session: AsyncSession,
        user: _UserRow,
        client: ClientInfo,
        verdict: IntegrityVerdict,
        now: datetime,
        device_key: ProvenKey | None = None,
    ) -> tuple[TokenBundle, bool, str]:
        await self._replace_sessions(session, user, client, now)
        if device_key is not None:
            # D-139: the key belongs to the account signing in with it (re-bound on each
            # sign-in: one phone may serve one account after another).
            await session.execute(
                update(DeviceKey).where(DeviceKey.id == device_key.id).values(user_id=user.id)
            )
        fingerprint = _installation_hash(client.installation_id)
        device_id = (
            await session.execute(
                select(Device.id).where(
                    Device.user_id == user.id, Device.device_fingerprint_hash == fingerprint
                )
            )
        ).scalar_one_or_none()
        new_device = device_id is None
        device_id = (
            await session.execute(
                pg_insert(Device)
                .values(
                    id=uuid7(),
                    user_id=user.id,
                    device_fingerprint_hash=fingerprint,
                    platform=client.platform,
                    app_version=client.app_version,
                )
                .on_conflict_do_update(
                    index_elements=["user_id", "device_fingerprint_hash"],
                    set_={"last_seen_at": now, "app_version": client.app_version},
                )
                .returning(Device.id)
            )
        ).scalar_one()
        session_id = uuid7()
        session_public_id = await insert_with_public_id(
            session,
            "SES",
            lambda public_id: pg_insert(UserSession).values(
                id=session_id,
                public_id=public_id,
                user_id=user.id,
                device_id=device_id,
                ip_coarse=client.ip_coarse,
                integrity_verdict=verdict.label,
                device_key_id=None if device_key is None else device_key.id,
            ),
            constraint="uq_user_sessions_public_id",
        )
        tokens = await self._issue_tokens(
            session,
            session_id=session_id,
            claims=AccessClaims(user.public_id, session_public_id),
            now=now,
        )
        return tokens, new_device, session_public_id

    async def _replace_sessions(
        self, session: AsyncSession, user: _UserRow, client: ClientInfo, now: datetime
    ) -> None:
        """One active session per account (owner D-076 item 6): revoke the previous one."""
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"session-open:{user.id}"},
        )
        replaced = (
            await session.execute(
                update(UserSession)
                .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
                .values(revoked_at=now, revoke_reason="REPLACED")
                .returning(UserSession.id, UserSession.public_id)
            )
        ).all()
        for row in replaced:
            await _security_record(
                session,
                user_id=user.id,
                session_id=row.id,
                event_type="SESSION_REPLACED",
                to_network=client.ip_coarse,
            )
        if not replaced:
            return
        await record_audit(
            session,
            actor=_user_actor(user.public_id),
            action="auth.session_replaced",
            resource_type="user",
            resource_id=user.public_id,
            after={"replaced_sessions": [row.public_id for row in replaced]},
            ip_coarse=client.ip_coarse,
        )
        await enqueue_event(
            session,
            aggregate_type="user",
            aggregate_id=user.public_id,
            event_type="user.session_replaced",
            payload={"platform": client.platform},
        )
        security_event("auth.session_replaced", user_public_id=user.public_id)

    async def _issue_tokens(
        self, session: AsyncSession, *, session_id: uuid.UUID, claims: AccessClaims, now: datetime
    ) -> TokenBundle:
        refresh_token = new_secret(REFRESH_TOKEN_PREFIX)
        await session.execute(
            pg_insert(RefreshToken).values(
                id=uuid7(),
                session_id=session_id,
                token_hash=hash_secret(refresh_token),
                issued_at=now,
                expires_at=None if self._s.refresh_ttl is None else now + self._s.refresh_ttl,
            )
        )
        return TokenBundle(
            access_token=self._s.access_tokens.issue(claims, now=now),
            access_token_expires_in=int(self._s.access_tokens.ttl.total_seconds()),
            refresh_token=refresh_token,
            refresh_token_expires_in=None
            if self._s.refresh_ttl is None
            else int(self._s.refresh_ttl.total_seconds()),
        )

    async def _revoke(
        self, session: AsyncSession, session_id: uuid.UUID, reason: str, now: datetime
    ) -> None:
        await session.execute(
            update(UserSession)
            .where(UserSession.id == session_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=now, revoke_reason=reason)
        )

    async def _summary(self, session: AsyncSession, user: _UserRow) -> AccountSummary:
        state = await capability_state(session, user_id=user.id, status=user.status)
        points = await current_points(session, user.id)
        return AccountSummary(
            public_id=user.public_id,
            username=user.username,
            phone_last4=user.phone_last4,
            status=user.status,
            capabilities=state.capabilities,
            terms_required=state.terms_required,
            behaviour_points_display=f"{points_text(points)} / 10",
        )
