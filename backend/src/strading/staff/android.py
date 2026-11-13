"""The Android Super Admin session (owner D-083 items 3 and 4, D-105; engineering D-106).

The app proves the same D-082 factors as the web (``staff.flows``); only the session differs:

* **Device key.** At sign-in the app registers a non-exportable Android Keystore P-256 public key
  and signs a statement that names the flow and the key. A device is its key: no client-supplied
  device ID is ever trusted. A revoked key can never be registered again.
* **Tokens.** An opaque access token (minutes) in ``X-Staff-Session`` and a single-use refresh
  token, both stored as SHA-256 hashes, one row per rotation.
* **Refresh.** Needs the current refresh token **and** a fresh signature from the registered key.
  The session and token rows are locked, so simultaneous refreshes cannot fork a session. A
  refresh never extends ``absolute_expires_at``: after 12 hours every factor is needed again.
* **Reuse.** A rotated refresh token coming back revokes the session (``REFRESH_REUSE``), with one
  exception for a response lost on the network: within a short window, when the replacement was
  never used, a **new** signature (a different nonce) from the registered key may rotate again.
  The private key cannot be copied, so this does not help a thief.

Everything else is the shared admin API: the same capabilities, step-up, audit and rate limits.
Device security level is what the client reports; it is recorded, never trusted.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import load_der_public_key
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import new_public_id, normalize_public_id, uuid7
from strading.db.engine import Database
from strading.db.models.staff import AdminDevice, AdminSession, AdminSessionToken, AdminUser
from strading.staff import sessions
from strading.staff.crypto import new_token, token_hash
from strading.staff.records import send_alerts
from strading.staff.services import StaffServices
from strading.staff.sessions import StaffContext, revoke_session

SecurityLevel = Literal["STRONGBOX", "TEE", "SOFTWARE", "UNKNOWN"]
DeviceRevokeReason = Literal["HOLDER_REVOKED", "RECOVERY"]
REGISTER_CONTEXT: Final = "strading-admin-device-register-v1"
REFRESH_CONTEXT: Final = "strading-admin-refresh-v1"
_MAX_SIGNATURE_BYTES: Final = 128
_MAX_KEY_BYTES: Final = 512
_ACTOR: Final = Actor.system("admin-android")


class DeviceProofRefused(Exception):  # noqa: N818 - a refusal, not a programming error
    """The key is not a P-256 key, or the signature does not verify."""


@dataclass(frozen=True, slots=True)
class IssuedTokens:
    session_public_id: str
    generation: int
    access_token: str
    refresh_token: str
    access_expires_at: datetime
    absolute_expires_at: datetime
    device_public_id: str


def _decoded(value: str, *, limit: int) -> bytes:
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise DeviceProofRefused from None
    if not raw or len(raw) > limit:
        raise DeviceProofRefused
    return raw


def _hex_sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def registration_message(flow_token: str, public_key: bytes) -> bytes:
    """What the Keystore key signs at sign-in: this flow and this key, nothing reusable."""
    flow = _hex_sha256(flow_token.encode("utf-8"))
    return f"{REGISTER_CONTEXT}\n{flow}\n{_hex_sha256(public_key)}".encode()


def refresh_message(session_id: str, generation: int, refresh_token: str, nonce: str) -> bytes:
    """What the Keystore key signs for one refresh attempt."""
    token = _hex_sha256(refresh_token.encode("utf-8"))
    return f"{REFRESH_CONTEXT}\n{session_id}\n{generation}\n{token}\n{nonce}".encode()


def verify_proof(public_key: bytes, message: bytes, signature_b64: str) -> None:
    """An ECDSA P-256 / SHA-256 signature from exactly this key, or a refusal."""
    signature = _decoded(signature_b64, limit=_MAX_SIGNATURE_BYTES)
    try:
        key = load_der_public_key(public_key)
    except (ValueError, TypeError):
        raise DeviceProofRefused from None
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise DeviceProofRefused
    try:
        key.verify(signature, message, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        raise DeviceProofRefused from None


async def register_device(
    session: AsyncSession,
    services: StaffServices,
    *,
    admin_user_id: uuid.UUID,
    flow_token: str,
    public_key_b64: str,
    proof_b64: str,
    security_level: SecurityLevel,
) -> AdminDevice:
    """Prove possession of the key and return its device row (new or the same key again)."""
    public_key = _decoded(public_key_b64, limit=_MAX_KEY_BYTES)
    verify_proof(public_key, registration_message(flow_token, public_key), proof_b64)
    thumbprint = hashlib.sha256(public_key).digest()
    existing = (
        await session.execute(
            select(AdminDevice).where(AdminDevice.key_thumbprint == thumbprint).with_for_update()
        )
    ).scalar_one_or_none()
    now = services.clock()
    if existing is not None:
        if existing.admin_user_id != admin_user_id or existing.revoked_at is not None:
            raise AppError(ErrorCode.ADMIN_DEVICE_REVOKED)
        return existing
    device_id = uuid7()
    public_id = new_public_id("ADV")
    await session.execute(
        pg_insert(AdminDevice).values(
            id=device_id,
            public_id=public_id,
            admin_user_id=admin_user_id,
            public_key=public_key,
            key_thumbprint=thumbprint,
            key_security_level=security_level,
            last_seen_at=now,
        )
    )
    await record_audit(
        session,
        actor=_ACTOR,
        action="admin.device_registered",
        resource_type="admin_device",
        resource_id=public_id,
        after={"security_level": security_level},
    )
    await send_alerts(
        session, admin_user_id=admin_user_id, alert_type="NEW_DEVICE", channels=("ADMIN_PANEL",)
    )
    return (
        await session.execute(select(AdminDevice).where(AdminDevice.id == device_id))
    ).scalar_one()


async def _issue(
    session: AsyncSession,
    services: StaffServices,
    *,
    record_id: uuid.UUID,
    session_public_id: str,
    device_public_id: str,
    generation: int,
    absolute_expires_at: datetime,
) -> IssuedTokens:
    now = services.clock()
    access = new_token()
    refresh = new_token()
    expires = min(now + services.android_access_ttl, absolute_expires_at)
    await session.execute(
        pg_insert(AdminSessionToken).values(
            id=uuid7(),
            session_id=record_id,
            generation=generation,
            access_hash=token_hash(access),
            refresh_hash=token_hash(refresh),
            issued_at=now,
            access_expires_at=expires,
        )
    )
    return IssuedTokens(
        session_public_id=session_public_id,
        generation=generation,
        access_token=access,
        refresh_token=refresh,
        access_expires_at=expires,
        absolute_expires_at=absolute_expires_at,
        device_public_id=device_public_id,
    )


async def create_android_session(
    session: AsyncSession,
    services: StaffServices,
    *,
    admin_user_id: uuid.UUID,
    device: AdminDevice,
    user_agent: str | None,
) -> IssuedTokens:
    now = services.clock()
    record_id = uuid7()
    public_id = new_public_id("ASN")
    expires = now + services.android_session_lifetime
    # Hashes of values that are never issued: the web cookie path can never reach this session.
    never_issued = token_hash(secrets.token_urlsafe(32))
    await session.execute(
        pg_insert(AdminSession).values(
            id=record_id,
            public_id=public_id,
            admin_user_id=admin_user_id,
            client_type="ANDROID",
            token_hash=never_issued,
            csrf_hash=token_hash(secrets.token_urlsafe(32)),
            created_at=now,
            last_seen_at=now,
            absolute_expires_at=expires,
            user_agent=(user_agent or "")[:256] or None,
            device_id=device.id,
        )
    )
    await session.execute(
        update(AdminDevice).where(AdminDevice.id == device.id).values(last_seen_at=now)
    )
    return await _issue(
        session,
        services,
        record_id=record_id,
        session_public_id=public_id,
        device_public_id=device.public_id,
        generation=1,
        absolute_expires_at=expires,
    )


async def _reuse_detected(
    session: AsyncSession, services: StaffServices, record: AdminSession, generation: int
) -> None:
    await revoke_session(session, record.id, reason="REFRESH_REUSE", now=services.clock())
    await record_audit(
        session,
        actor=_ACTOR,
        action="admin.refresh_reuse_detected",
        resource_type="admin_session",
        resource_id=record.public_id,
        after={"generation": generation},
    )
    await send_alerts(
        session,
        admin_user_id=record.admin_user_id,
        alert_type="REFRESH_REUSE",
        channels=("ADMIN_PANEL",),
    )


async def _record_proof_failure(db: Database, public_id: str) -> None:
    async with db.transaction() as session:
        await record_audit(
            session,
            actor=_ACTOR,
            action="admin.device_proof_failed",
            resource_type="admin_session",
            resource_id=public_id,
        )


async def refresh(  # noqa: PLR0912, PLR0915 - one ordered security decision
    db: Database,
    services: StaffServices,
    *,
    session_id: str,
    refresh_token: str,
    nonce: str,
    proof: str,
) -> IssuedTokens:
    """Rotate the tokens, or refuse. Every refusal looks the same to the caller."""
    try:
        public_id = normalize_public_id(session_id, expected_prefix="ASN")
    except ValueError:
        raise AppError(ErrorCode.UNAUTHENTICATED) from None
    now = services.clock()
    issued: IssuedTokens | None = None
    proof_failed = False
    async with db.transaction() as session:
        record = (
            await session.execute(
                select(AdminSession)
                .where(AdminSession.public_id == public_id, AdminSession.client_type == "ANDROID")
                .with_for_update()
            )
        ).scalar_one_or_none()
        if record is None:
            raise AppError(ErrorCode.UNAUTHENTICATED)
        row = (
            await session.execute(
                select(AdminSessionToken)
                .where(
                    AdminSessionToken.session_id == record.id,
                    AdminSessionToken.refresh_hash == token_hash(refresh_token),
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if row is None:
            raise AppError(ErrorCode.UNAUTHENTICATED)
        device = (
            await session.execute(select(AdminDevice).where(AdminDevice.id == record.device_id))
        ).scalar_one()
        user = (
            await session.execute(select(AdminUser).where(AdminUser.id == record.admin_user_id))
        ).scalar_one()
        if record.revoked_at is not None:
            raise AppError(ErrorCode.SESSION_REVOKED)
        ended: sessions.RevokeReason | None = None
        if now >= record.absolute_expires_at:
            ended = "ABSOLUTE_TIMEOUT"
        elif user.status != "ACTIVE":
            ended = "SUSPENDED"
        elif device.revoked_at is not None:
            ended = "DEVICE_REVOKED"
        if ended is None:
            try:
                verify_proof(
                    device.public_key,
                    refresh_message(public_id, row.generation, refresh_token, nonce),
                    proof,
                )
            except DeviceProofRefused:
                proof_failed = True
        if ended is None and not proof_failed:
            nonce_hash = token_hash(nonce)
            successor = None
            if row.rotated_at is not None:
                successor = (
                    await session.execute(
                        select(AdminSessionToken)
                        .where(
                            AdminSessionToken.session_id == record.id,
                            AdminSessionToken.generation == row.generation + 1,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                retriable = (
                    successor is not None
                    and successor.first_used_at is None
                    and successor.rotated_at is None
                    and now - row.rotated_at <= services.android_refresh_grace
                    and row.rotation_nonce_hash != nonce_hash
                )
                if not retriable:
                    await _reuse_detected(session, services, record, row.generation)
                    ended = "REFRESH_REUSE"
            if ended is None:
                current = successor if successor is not None else row
                await session.execute(
                    update(AdminSessionToken)
                    .where(AdminSessionToken.id == current.id)
                    .values(rotated_at=now, rotation_nonce_hash=nonce_hash)
                )
                await session.execute(
                    update(AdminSession)
                    .where(AdminSession.id == record.id)
                    .values(last_seen_at=now)
                )
                await session.execute(
                    update(AdminDevice).where(AdminDevice.id == device.id).values(last_seen_at=now)
                )
                issued = await _issue(
                    session,
                    services,
                    record_id=record.id,
                    session_public_id=record.public_id,
                    device_public_id=device.public_id,
                    generation=current.generation + 1,
                    absolute_expires_at=record.absolute_expires_at,
                )
        elif ended is not None:
            await revoke_session(session, record.id, reason=ended, now=now)
            await record_audit(
                session,
                actor=_ACTOR,
                action="admin.session_ended",
                resource_type="admin_session",
                resource_id=record.public_id,
                after={"reason": ended},
            )
    if proof_failed:
        await _record_proof_failure(db, public_id)
        raise AppError(ErrorCode.UNAUTHENTICATED)
    if issued is None:
        raise AppError(ErrorCode.SESSION_REVOKED)
    return issued


async def my_devices(session: AsyncSession, context: StaffContext) -> list[AdminDevice]:
    return list(
        (
            await session.execute(
                select(AdminDevice)
                .where(AdminDevice.admin_user_id == context.admin_user_id)
                .order_by(AdminDevice.created_at.desc())
                .limit(50)
            )
        ).scalars()
    )


async def revoke_devices(
    session: AsyncSession,
    admin_user_id: uuid.UUID,
    *,
    reason: DeviceRevokeReason,
    now: datetime,
) -> int:
    """Revoke every registered key of the account (recovery)."""
    rows = await session.execute(
        update(AdminDevice)
        .where(AdminDevice.admin_user_id == admin_user_id, AdminDevice.revoked_at.is_(None))
        .values(revoked_at=now, revoke_reason=reason)
        .returning(AdminDevice.id)
    )
    return len(rows.scalars().all())


async def revoke_device(
    session: AsyncSession, services: StaffServices, context: StaffContext, *, device_public_id: str
) -> int:
    """The holder ends one device, for example from the web after losing the phone. Its sessions
    end with it. Returns the number of sessions revoked."""
    try:
        normalized = normalize_public_id(device_public_id, expected_prefix="ADV")
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None
    device = (
        await session.execute(
            select(AdminDevice)
            .where(
                AdminDevice.public_id == normalized,
                AdminDevice.admin_user_id == context.admin_user_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if device is None:
        raise AppError(ErrorCode.NOT_FOUND)
    now = services.clock()
    if device.revoked_at is not None:
        return 0
    await session.execute(
        update(AdminDevice)
        .where(AdminDevice.id == device.id)
        .values(revoked_at=now, revoke_reason="HOLDER_REVOKED")
    )
    ended = await session.execute(
        update(AdminSession)
        .where(AdminSession.device_id == device.id, AdminSession.revoked_at.is_(None))
        .values(revoked_at=now, revoke_reason="DEVICE_REVOKED")
        .returning(AdminSession.id)
    )
    revoked = len(ended.scalars().all())
    await record_audit(
        session,
        actor=context.actor,
        action="admin.device_revoked",
        resource_type="admin_device",
        resource_id=device.public_id,
        after={"sessions_revoked": revoked},
    )
    await send_alerts(
        session,
        admin_user_id=context.admin_user_id,
        alert_type="DEVICE_REVOKED",
        channels=("ADMIN_PANEL",),
    )
    return revoked
