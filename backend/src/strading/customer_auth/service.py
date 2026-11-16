"""The customer website's registration and sign-in (owner D-131 as amended by D-133).

Phone ownership is proved by **Google/Firebase Phone Authentication** in the browser (the
official web SDK with reCAPTCHA app verification), exactly the provider the app uses. The
browser sends only the resulting Firebase ID token; this backend verifies it with the same
verifier as the app (signature, the STrading Firebase project, provider ``phone``), takes the
phone number **only from the token**, and requires a recent sign-in (``auth_time``), so an old
token cannot be replayed. No SMS is sent by this backend and no other SMS provider exists.

1. ``registration_ticket``: a verified phone with **no** account earns the same short-lived,
   single-use sign-up ticket as the app (D-043), carrying the Firebase UID; a phone that already
   has an account is told to sign in (the caller proved the phone, so this reveals nothing to a
   stranger). The existing referral preview accepts the ticket (D-069).
2. ``register``: username, password and confirmation (checked on the server), and the confirmed
   referral if any, in one transaction. The account keeps the ``FIREBASE_PHONE`` identity and
   UID like an app account; ``UNIQUE`` constraints make a second account for one phone impossible.
   No session is issued: the customer then uses the app (phone-code sign-in, D-044).
3. ``sign_in``: a verified phone plus the account's website password. Nothing more: the
   website only offers the app download. An app-only account (no password) is told so; a code
   alone can never set or reset a password for an existing account (recycled numbers).

4. ``recover_password`` (owner decision Q-072): a freshly verified phone replaces an existing
   website password, with per-IP and per-phone limits, an audit record, a Message Box notice and
   a recovery hold on the account's payment destinations. A phone code alone is weaker than
   multi-factor recovery (reassigned numbers); the hold and the notice limit the damage.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.auth.firebase import VerifiedPhoneIdentity
from strading.auth.security_log import security_event
from strading.auth.service import AuthService, coarse_ip
from strading.auth.services import AuthServices
from strading.auth.tokens import SIGNUP_TICKET_PREFIX, hash_secret, new_secret
from strading.auth.usernames import check_username_allowed
from strading.core.envelope import ErrorDetail
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.customer_auth import passwords
from strading.customer_auth.holds import lock_account_for_hold
from strading.db.engine import Database
from strading.db.models.customer_auth import AccountRecoveryHold, UserPassword
from strading.db.models.identity import AuthChallenge
from strading.db.public_ids import violated_constraint
from strading.ops.outbox import enqueue_event

_HOUR = 3600
_ALREADY_REGISTERED = "An account already exists for this phone number. Please sign in."
_SIGN_IN_FAILED = "The phone number or password is incorrect."
_RECOVERY_NO_ACCOUNT = "No STrading account with a website password uses this phone number."
_APP_ONLY_ACCOUNT = (
    "This account signs in with the STrading app. It has no website password, and one can't be "
    "set with an SMS code alone."
)


@dataclass(frozen=True, slots=True)
class SignupTicket:
    ticket: str
    expires_in: int


def _actor(public_id: str) -> Actor:
    return Actor("USER", public_id)


_BUSY_RETRY_SECONDS = 2


def _busy() -> AppError:
    """F6: the hashing pool is full. A calm 503 with Retry-After; nothing internal is said."""
    security_event("customer_web.password_work_overloaded")
    return AppError(
        ErrorCode.SERVICE_UNAVAILABLE,
        "Too many requests right now. Please try again in a moment.",
        retry_after_seconds=_BUSY_RETRY_SECONDS,
    )


def _policy_error(message: str, field: str) -> AppError:
    return AppError(
        ErrorCode.VALIDATION_ERROR,
        message,
        details=[ErrorDetail(loc=f"body.{field}", type="password_policy")],
    )


class CustomerWebService:
    def __init__(self, db: Database, auth: AuthService, auth_services: AuthServices) -> None:
        self._db = db
        self._auth = auth
        self._s = auth_services

    async def _phone(self, firebase_id_token: str) -> tuple[VerifiedPhoneIdentity, str, bytes]:
        identity, e164 = await self._auth.verified_phone(firebase_id_token)
        max_age = timedelta(seconds=self._s.settings.web_phone_token_max_age_seconds)
        if self._s.clock() - identity.auth_time > max_age:
            # A token from an older sign-in: the browser must verify the phone again.
            security_event("customer_web.stale_phone_token")
            raise AppError(
                ErrorCode.UNAUTHENTICATED, "Your verification expired. Request a new code."
            )
        return identity, e164, self._s.vault.lookup_hash(e164)

    # ---- registration -------------------------------------------------------------------
    async def registration_ticket(self, *, firebase_id_token: str, ip: str | None) -> SignupTicket:
        await self._auth.limit_ip("customer_web.register_verify.ip", ip)
        identity, e164, lookup = await self._phone(firebase_id_token)
        now = self._s.clock()
        ticket = new_secret(SIGNUP_TICKET_PREFIX)
        protected = self._s.vault.protect(e164)
        async with self._db.transaction() as session:
            if await self._auth.user_by_phone_hash(session, lookup) is not None:
                security_event("customer_web.registration_existing_phone")
                raise AppError(ErrorCode.CONFLICT_STATE, _ALREADY_REGISTERED)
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
                    provider_subject=identity.subject,  # the Firebase UID, as for the app
                    expires_at=now + self._s.signup_ticket_ttl,
                )
            )
        return SignupTicket(ticket, int(self._s.signup_ticket_ttl.total_seconds()))

    async def register(
        self,
        *,
        signup_ticket: str,
        username: str,
        password: str,
        password_confirmation: str,
        referral_confirmation: str | None,
        ip: str | None,
    ) -> str:
        """Create the account; returns its public ID. No session is issued."""
        await self._auth.limit_ip("customer_web.register.ip", ip)
        try:
            passwords.check_confirmation(password, password_confirmation)
        except passwords.PasswordPolicyError as exc:
            raise _policy_error(str(exc), "password_confirmation") from None
        now = self._s.clock()
        async with self._db.transaction() as session:
            ticket = await self._ticket(session, signup_ticket, now, lock=False)
            phone = self._s.vault.reveal(ticket.phone_encrypted, ticket.phone_key_version)
            try:
                passwords.validate_new_password(password, phone_digits=phone, username=username)
            except passwords.PasswordPolicyError as exc:
                raise _policy_error(str(exc), "password") from None
            # Q-039: a refused name leaves the ticket usable.
            await check_username_allowed(session, username)
        try:
            password_hash = await passwords.hash_password(password)
        except passwords.PasswordWorkOverloaded:
            raise _busy() from None  # the ticket is untouched: the customer can retry
        try:
            async with self._db.transaction() as session:
                ticket = await self._ticket(session, signup_ticket, now, lock=True)
                await session.execute(
                    update(AuthChallenge)
                    .where(AuthChallenge.id == ticket.id)
                    .values(consumed_at=now)
                )
                user = await self._auth.create_account(
                    session,
                    ticket=ticket,
                    username=username,
                    referral_confirmation=referral_confirmation,
                    now=now,
                )
                await session.execute(
                    pg_insert(UserPassword).values(
                        user_id=user.id, password_hash=password_hash, source="REGISTRATION"
                    )
                )
                if referral_confirmation is not None:
                    await self._auth.referral_signals(session, user.id, now)
                await record_audit(
                    session,
                    actor=_actor(user.public_id),
                    action="account.created",
                    resource_type="user",
                    resource_id=user.public_id,
                    after={"username": username, "status": "ACTIVE", "channel": "WEBSITE"},
                    ip_coarse=coarse_ip(ip),
                )
        except IntegrityError as exc:
            constraint = violated_constraint(exc)
            if constraint == "uq_users_username":
                raise AppError(ErrorCode.USERNAME_UNAVAILABLE) from None
            if constraint in {
                "uq_users_phone_lookup_hash",
                "uq_user_auth_identities_provider_provider_subject",
            }:
                security_event("auth.duplicate_registration_blocked", channel="website")
                raise AppError(ErrorCode.CONFLICT_STATE, _ALREADY_REGISTERED) from None
            raise
        security_event("auth.account_created", user_public_id=user.public_id, channel="website")
        return user.public_id

    async def _ticket(
        self, session: AsyncSession, signup_ticket: str, now: datetime, *, lock: bool
    ) -> Any:
        query = select(
            AuthChallenge.id,
            AuthChallenge.phone_lookup_hash,
            AuthChallenge.phone_hmac_key_version,
            AuthChallenge.phone_encrypted,
            AuthChallenge.phone_key_version,
            AuthChallenge.phone_last4,
            AuthChallenge.provider_subject,
        ).where(
            AuthChallenge.secret_hash == hash_secret(signup_ticket),
            AuthChallenge.kind == "SIGNUP_TICKET",
            AuthChallenge.consumed_at.is_(None),
            AuthChallenge.expires_at > now,
        )
        if lock:
            query = query.with_for_update()
        ticket = (await session.execute(query)).one_or_none()
        if ticket is None:
            raise AppError(ErrorCode.SIGNUP_TICKET_INVALID)
        return ticket

    # ---- sign-in (verification only) ----------------------------------------------------
    async def sign_in(self, *, firebase_id_token: str, password: str, ip: str | None) -> None:
        await self._auth.limit_ip("customer_web.sign_in.ip", ip)
        _, e164, lookup = await self._phone(firebase_id_token)
        await self._s.rate_limiter.hit(
            "customer_web.sign_in.phone",
            lookup.hex(),
            limit=self._s.settings.web_sign_in_limit_per_phone_per_hour,
            window_seconds=_HOUR,
        )
        async with self._db.transaction() as session:
            user = await self._auth.user_by_phone_hash(session, lookup)
            stored = (
                None
                if user is None
                else (
                    await session.execute(
                        select(UserPassword.password_hash).where(UserPassword.user_id == user.id)
                    )
                ).scalar_one_or_none()
            )
        try:
            ok = await passwords.verify_password(stored, password)
        except passwords.PasswordWorkOverloaded:
            raise _busy() from None  # counted against the per-phone limit already
        if user is None or user.status == "DELETED":
            security_event("customer_web.sign_in_failed", phone_last4=e164[-4:])
            raise AppError(ErrorCode.UNAUTHENTICATED, _SIGN_IN_FAILED)
        if stored is None:
            # The caller proved the phone: saying the account is app-only reveals nothing more.
            raise AppError(ErrorCode.CONFLICT_STATE, _APP_ONLY_ACCOUNT)
        if not ok:
            security_event("customer_web.sign_in_failed", phone_last4=e164[-4:])
            raise AppError(ErrorCode.UNAUTHENTICATED, _SIGN_IN_FAILED)
        async with self._db.transaction() as session:
            await record_audit(
                session,
                actor=_actor(user.public_id),
                action="auth.website_sign_in_verified",
                resource_type="user",
                resource_id=user.public_id,
                ip_coarse=coarse_ip(ip),
            )

    # ---- password recovery by phone code (owner decision Q-072) -------------------------
    async def recover_password(
        self,
        *,
        firebase_id_token: str,
        password: str,
        password_confirmation: str,
        ip: str | None,
    ) -> int:
        """Replace the website password of the account on a freshly verified phone; returns the
        recovery hold in hours.

        A phone code proves only who holds the number today (numbers are reassigned), so this is
        weaker than true multi-factor recovery: every recovery is limited per IP and per phone,
        audited, announced in the account's Message Box, and starts a hold during which the
        account's payment destinations cannot change. It only replaces an existing website
        password; an app-only account still gets no password from a code (``sign_in``).
        """
        await self._auth.limit_ip("customer_web.recover.ip", ip)
        try:
            passwords.check_confirmation(password, password_confirmation)
        except passwords.PasswordPolicyError as exc:
            raise _policy_error(str(exc), "password_confirmation") from None
        _, e164, lookup = await self._phone(firebase_id_token)
        await self._s.rate_limiter.hit(
            "customer_web.recover.phone",
            lookup.hex(),
            limit=self._s.settings.web_recovery_limit_per_phone_per_day,
            window_seconds=24 * _HOUR,
        )
        async with self._db.transaction() as session:
            user = await self._auth.user_by_phone_hash(session, lookup)
            has_password = (
                user is not None
                and (
                    await session.execute(
                        select(UserPassword.user_id).where(UserPassword.user_id == user.id)
                    )
                ).scalar_one_or_none()
                is not None
            )
        if user is None or user.status == "DELETED":
            security_event("customer_web.recovery_failed", phone_last4=e164[-4:])
            raise AppError(ErrorCode.UNAUTHENTICATED, _RECOVERY_NO_ACCOUNT)
        if not has_password:
            raise AppError(ErrorCode.CONFLICT_STATE, _APP_ONLY_ACCOUNT)
        try:
            passwords.validate_new_password(password, phone_digits=e164, username=user.username)
        except passwords.PasswordPolicyError as exc:
            raise _policy_error(str(exc), "password") from None
        try:
            password_hash = await passwords.hash_password(password)
        except passwords.PasswordWorkOverloaded:
            raise _busy() from None
        now = self._s.clock()
        hold_hours = self._s.settings.web_recovery_hold_hours
        hold_until = now + timedelta(hours=hold_hours)
        async with self._db.transaction() as session:
            # Serialise with any destination change checking for a hold (F1): the account row
            # is locked until this transaction commits the password, the hold and the audit.
            await lock_account_for_hold(session, user.id)
            await session.execute(
                update(UserPassword)
                .where(UserPassword.user_id == user.id)
                .values(password_hash=password_hash, source="PHONE_RECOVERY", updated_at=now)
            )
            await session.execute(
                pg_insert(AccountRecoveryHold).values(
                    id=uuid7(),
                    user_id=user.id,
                    method="WEBSITE_PHONE_OTP",
                    started_at=now,
                    hold_until=hold_until,
                )
            )
            await record_audit(
                session,
                actor=_actor(user.public_id),
                action="auth.website_password_recovered",
                resource_type="user",
                resource_id=user.public_id,
                after={"method": "WEBSITE_PHONE_OTP", "hold_until": hold_until.isoformat()},
                ip_coarse=coarse_ip(ip),
            )
            await enqueue_event(
                session,
                aggregate_type="user",
                aggregate_id=user.public_id,
                event_type="user.website_password_recovered",
                payload={"method": "WEBSITE_PHONE_OTP"},
            )
        security_event("customer_web.password_recovered", user_public_id=user.public_id)
        return hold_hours
