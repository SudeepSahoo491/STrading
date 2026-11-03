"""Admin sessions (owner D-064 item 6, D-083 item 3; engineering D-087).

* **Web sessions** last at most 8 hours from sign-in and end after 15 minutes without a request;
  then every factor is needed again. The database refuses a longer absolute lifetime (8 hours
  for web, 12 hours for the later Android Super Admin app, Phase 11A).
* The session token travels only in an ``HttpOnly``, ``Secure``, ``SameSite=Strict`` cookie and
  is stored as a SHA-256 hash. Each session also has a CSRF token (an HMAC of the session token
  under a server key; its hash stored), sent back by the admin web in a header on every
  state-changing request.
* Every request re-reads the session and the staff account: a revoked or expired session, or a
  suspended account, stops working on its next request. An expired session is revoked (with its
  reason) in its own transaction, so the revocation is kept although the request fails.
* **Step-up**: the current password and a fresh authenticator code, valid for 5 minutes (the
  setting may only shorten it), for the sensitive actions of the security matrix.
* Logout revokes the session; password and factor changes, recovery and suspension revoke every
  session of the account.
* **Android sessions** (P11A, ``staff.android``) are reached only through ``authenticate_android``
  with an access token; the idle timeout is a web rule (D-083 item 3), the 12-hour limit is not.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import new_public_id, uuid7
from strading.db.engine import Database
from strading.db.models.staff import AdminDevice, AdminSession, AdminSessionToken, AdminUser
from strading.staff.crypto import new_token, token_hash, tokens_match
from strading.staff.services import StaffServices

ClientType = Literal["WEB", "ANDROID"]
RevokeReason = Literal[
    "LOGOUT",
    "IDLE_TIMEOUT",
    "ABSOLUTE_TIMEOUT",
    "PASSWORD_CHANGED",
    "FACTOR_CHANGED",
    "RECOVERY",
    "SUSPENDED",
    "REVOKE_ALL",
    "REFRESH_REUSE",
    "DEVICE_REVOKED",
]
MAX_TOKEN_LENGTH: Final = 128


@dataclass(frozen=True, slots=True)
class StaffContext:
    """The authenticated staff member and session, re-read on every request."""

    admin_user_id: uuid.UUID
    staff_public_id: str
    username: str
    role: str
    session_id: uuid.UUID
    session_public_id: str
    csrf_hash: bytes
    created_at: datetime
    last_seen_at: datetime
    absolute_expires_at: datetime
    step_up_at: datetime | None
    client_type: ClientType = "WEB"
    device_public_id: str | None = None

    @property
    def actor(self) -> Actor:
        return Actor("ADMIN", self.staff_public_id)


@dataclass(frozen=True, slots=True)
class IssuedSession:
    session_public_id: str
    token: str
    csrf_token: str
    absolute_expires_at: datetime


async def create_session(
    session: AsyncSession,
    services: StaffServices,
    *,
    admin_user_id: uuid.UUID,
    user_agent: str | None,
) -> IssuedSession:
    now = services.clock()
    token = new_token()
    csrf = services.secrets.csrf_token(token)
    public_id = new_public_id("ASN")
    expires = now + services.absolute_lifetime
    await session.execute(
        pg_insert(AdminSession).values(
            id=uuid7(),
            public_id=public_id,
            admin_user_id=admin_user_id,
            client_type="WEB",
            token_hash=token_hash(token),
            csrf_hash=token_hash(csrf),
            created_at=now,
            last_seen_at=now,
            absolute_expires_at=expires,
            user_agent=(user_agent or "")[:256] or None,
        )
    )
    return IssuedSession(public_id, token, csrf, expires)


async def revoke_session(
    session: AsyncSession, session_id: uuid.UUID, *, reason: RevokeReason, now: datetime
) -> bool:
    revoked = (
        await session.execute(
            update(AdminSession)
            .where(AdminSession.id == session_id, AdminSession.revoked_at.is_(None))
            .values(revoked_at=now, revoke_reason=reason)
            .returning(AdminSession.id)
        )
    ).scalar_one_or_none()
    return revoked is not None


async def revoke_all_sessions(
    session: AsyncSession,
    admin_user_id: uuid.UUID,
    *,
    reason: RevokeReason,
    now: datetime,
    keep: uuid.UUID | None = None,
) -> int:
    statement = (
        update(AdminSession)
        .where(AdminSession.admin_user_id == admin_user_id, AdminSession.revoked_at.is_(None))
        .values(revoked_at=now, revoke_reason=reason)
        .returning(AdminSession.id)
    )
    if keep is not None:
        statement = statement.where(AdminSession.id != keep)
    return len((await session.execute(statement)).scalars().all())


async def authenticate(db: Database, services: StaffServices, token: str) -> StaffContext:
    """The staff context for a session token, refreshing its idle clock; or a refusal."""
    if not token or len(token) > MAX_TOKEN_LENGTH:
        raise AppError(ErrorCode.UNAUTHENTICATED)
    now = services.clock()
    expired: RevokeReason | None = None
    context: StaffContext | None = None
    async with db.transaction() as session:
        row = (
            await session.execute(
                select(AdminSession, AdminUser)
                .join(AdminUser, AdminUser.id == AdminSession.admin_user_id)
                .where(AdminSession.token_hash == token_hash(token))
                .with_for_update(of=AdminSession)
            )
        ).one_or_none()
        if row is None:
            raise AppError(ErrorCode.UNAUTHENTICATED)
        record, user = row.AdminSession, row.AdminUser
        if record.client_type != "WEB":
            raise AppError(ErrorCode.UNAUTHENTICATED)
        if record.revoked_at is not None:
            raise AppError(ErrorCode.SESSION_REVOKED)
        if now >= record.absolute_expires_at:
            expired = "ABSOLUTE_TIMEOUT"
        elif now - record.last_seen_at > services.idle_timeout:
            expired = "IDLE_TIMEOUT"
        elif user.status != "ACTIVE":
            expired = "SUSPENDED"
        if expired is not None:
            await revoke_session(session, record.id, reason=expired, now=now)
            await record_audit(
                session,
                actor=Actor("SYSTEM", None),
                action="admin.session_ended",
                resource_type="admin_session",
                resource_id=record.public_id,
                after={"reason": expired},
            )
        else:
            await session.execute(
                update(AdminSession).where(AdminSession.id == record.id).values(last_seen_at=now)
            )
            context = StaffContext(
                admin_user_id=user.id,
                staff_public_id=user.public_id,
                username=user.username,
                role=user.role,
                session_id=record.id,
                session_public_id=record.public_id,
                csrf_hash=record.csrf_hash,
                created_at=record.created_at,
                last_seen_at=now,
                absolute_expires_at=record.absolute_expires_at,
                step_up_at=record.step_up_at,
            )
    if context is None:
        raise AppError(ErrorCode.SESSION_REVOKED)
    return context


async def authenticate_android(db: Database, services: StaffServices, token: str) -> StaffContext:
    """The staff context for an Android access token, or a refusal (P11A, D-106). There is no
    idle timeout here; the short access token, the 12-hour limit and the device key apply."""
    if not token or len(token) > MAX_TOKEN_LENGTH:
        raise AppError(ErrorCode.UNAUTHENTICATED)
    now = services.clock()
    ended: RevokeReason | None = None
    context: StaffContext | None = None
    async with db.transaction() as session:
        row = (
            await session.execute(
                select(AdminSessionToken, AdminSession, AdminUser, AdminDevice)
                .join(AdminSession, AdminSession.id == AdminSessionToken.session_id)
                .join(AdminUser, AdminUser.id == AdminSession.admin_user_id)
                .join(AdminDevice, AdminDevice.id == AdminSession.device_id)
                .where(AdminSessionToken.access_hash == token_hash(token))
                .with_for_update(of=AdminSession)
            )
        ).one_or_none()
        if row is None:
            raise AppError(ErrorCode.UNAUTHENTICATED)
        issued, record, user, device = row
        if record.revoked_at is not None:
            raise AppError(ErrorCode.SESSION_REVOKED)
        stale = issued.rotated_at is not None or now >= issued.access_expires_at
        if stale and now < record.absolute_expires_at:
            raise AppError(ErrorCode.UNAUTHENTICATED)
        if now >= record.absolute_expires_at:
            ended = "ABSOLUTE_TIMEOUT"
        elif user.status != "ACTIVE":
            ended = "SUSPENDED"
        elif device.revoked_at is not None:
            ended = "DEVICE_REVOKED"
        if ended is not None:
            await revoke_session(session, record.id, reason=ended, now=now)
            await record_audit(
                session,
                actor=Actor("SYSTEM", None),
                action="admin.session_ended",
                resource_type="admin_session",
                resource_id=record.public_id,
                after={"reason": ended},
            )
        else:
            if issued.first_used_at is None:
                # Requests sent together with a new token race here; only the first marks it.
                # The others match no row, so the immutable-token guard never fires.
                await session.execute(
                    update(AdminSessionToken)
                    .where(
                        AdminSessionToken.id == issued.id,
                        AdminSessionToken.first_used_at.is_(None),
                    )
                    .values(first_used_at=now)
                )
            await session.execute(
                update(AdminSession).where(AdminSession.id == record.id).values(last_seen_at=now)
            )
            context = StaffContext(
                admin_user_id=user.id,
                staff_public_id=user.public_id,
                username=user.username,
                role=user.role,
                session_id=record.id,
                session_public_id=record.public_id,
                csrf_hash=record.csrf_hash,
                created_at=record.created_at,
                last_seen_at=now,
                absolute_expires_at=record.absolute_expires_at,
                step_up_at=record.step_up_at,
                client_type="ANDROID",
                device_public_id=device.public_id,
            )
    if context is None:
        raise AppError(ErrorCode.SESSION_REVOKED)
    return context


def check_csrf(context: StaffContext, header_value: str | None) -> None:
    if not header_value or len(header_value) > MAX_TOKEN_LENGTH:
        raise AppError(ErrorCode.CSRF_FAILED)
    if not tokens_match(header_value, context.csrf_hash):
        raise AppError(ErrorCode.CSRF_FAILED)


def step_up_is_fresh(context: StaffContext, services: StaffServices) -> bool:
    return (
        context.step_up_at is not None
        and services.clock() - context.step_up_at <= services.step_up_max_age
    )


async def record_step_up(session: AsyncSession, session_id: uuid.UUID, *, now: datetime) -> None:
    await session.execute(
        update(AdminSession).where(AdminSession.id == session_id).values(step_up_at=now)
    )
