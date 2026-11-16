"""Device keys: challenge, registration, proof of possession and revocation (D-139).

Flow (``/v1/device/*`` and the auth dependencies):

1. ``challenge(installation_id)`` stores the SHA-256 of 32 random bytes with a short expiry and
   returns the bytes. One installation may hold several open challenges (the app may retry).
2. ``register(installation_id, challenge, chain)`` consumes the challenge atomically (a race
   loses), verifies the chain with :mod:`strading.auth.key_attestation` against the current
   status list, revokes the installation's previous key (``ROTATED``) and stores the new one.
3. ``prove(...)`` checks a request's proof headers against the key the caller must hold:
   the session's key for bearer requests, the installation's key for sign-in and refresh.
   Expired, revoked or unknown keys answer ``INTEGRITY_CHECK_FAILED`` with
   ``reason=DEVICE_KEY_REQUIRED`` so the app re-enrols; a bad or replayed proof answers the
   same code with ``reason=DEVICE_PROOF_INVALID`` and the app must not re-enrol.
4. ``revoke_listed(...)`` (jobs worker) revokes keys whose chain serials appear in Google's
   status list; ``bind_user`` ties a key to the account that signed in with it.

No secret is stored: challenges as hashes, keys as public SubjectPublicKeyInfo, chains as serial
numbers only. Every refusal reason is logged server-side and never shown to the user.
"""

from __future__ import annotations

import base64
import binascii
import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.auth.device_proof import (
    KEY_HEADER,
    PROOF_HEADER,
    Proof,
    ProofError,
    key_id,
    parse_proof,
    verify_proof,
)
from strading.auth.key_attestation import AttestationRejected, Policy, verify_attestation
from strading.auth.security_log import security_event
from strading.auth.services import AuthServices
from strading.auth.tokens import hash_secret
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.db.engine import Database
from strading.db.models.identity import DeviceAttestationChallenge, DeviceKey

logger = logging.getLogger(__name__)

CHALLENGE_BYTES = 32
MAX_CHAIN = 10
REASON_KEY_REQUIRED = "DEVICE_KEY_REQUIRED"
REASON_PROOF_INVALID = "DEVICE_PROOF_INVALID"
_PROOF_SCOPE = "device_proof"
_TOUCH_INTERVAL = timedelta(minutes=5)


def key_required() -> AppError:
    return AppError(ErrorCode.INTEGRITY_CHECK_FAILED, reason=REASON_KEY_REQUIRED)


def proof_invalid() -> AppError:
    return AppError(ErrorCode.INTEGRITY_CHECK_FAILED, reason=REASON_PROOF_INVALID)


@dataclass(frozen=True, slots=True)
class RegisteredKey:
    key_id: str
    expires_at: datetime
    security_level: int


@dataclass(frozen=True, slots=True)
class ProvenKey:
    id: uuid.UUID
    key_id: str
    installation_id: uuid.UUID
    user_id: uuid.UUID | None


def decode_chain(chain: list[str]) -> list[bytes]:
    if not 2 <= len(chain) <= MAX_CHAIN:
        raise AppError(ErrorCode.VALIDATION_ERROR)
    try:
        return [base64.b64decode(item, validate=True) for item in chain]
    except (binascii.Error, ValueError):
        raise AppError(ErrorCode.VALIDATION_ERROR) from None


class DeviceKeyService:
    def __init__(self, db: Database, services: AuthServices) -> None:
        self._db = db
        self._s = services

    @property
    def _policy(self) -> Policy:
        policy = self._s.attestation_policy
        if policy is None:
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        return policy

    # ---- challenge ------------------------------------------------------------------------
    async def challenge(self, installation_id: uuid.UUID, *, ip: str | None) -> tuple[str, int]:
        settings = self._s.settings
        if ip is not None:
            await self._s.rate_limiter.hit(
                "device.ip", ip, limit=settings.device_limit_per_ip_per_hour, window_seconds=3600
            )
        await self._s.rate_limiter.hit(
            "device.challenge.installation",
            str(installation_id),
            limit=settings.device_challenge_limit_per_installation_per_hour,
            window_seconds=3600,
        )
        raw = secrets.token_bytes(CHALLENGE_BYTES)
        encoded = base64.b64encode(raw).decode("ascii")
        now = self._s.clock()
        ttl = settings.device_challenge_ttl_seconds
        async with self._db.transaction() as session:
            session.add(
                DeviceAttestationChallenge(
                    id=uuid7(),
                    installation_id=installation_id,
                    challenge_hash=hash_secret(encoded),
                    expires_at=now + timedelta(seconds=ttl),
                )
            )
        return encoded, ttl

    # ---- registration ---------------------------------------------------------------------
    async def register(
        self,
        installation_id: uuid.UUID,
        *,
        challenge: str,
        chain: list[str],
        ip: str | None,
    ) -> RegisteredKey:
        settings = self._s.settings
        if ip is not None:
            await self._s.rate_limiter.hit(
                "device.ip", ip, limit=settings.device_limit_per_ip_per_hour, window_seconds=3600
            )
        policy = self._policy
        try:
            expected = base64.b64decode(challenge, validate=True)
        except (binascii.Error, ValueError):
            raise AppError(ErrorCode.VALIDATION_ERROR) from None
        if len(expected) != CHALLENGE_BYTES:
            raise AppError(ErrorCode.VALIDATION_ERROR)
        chain_der = decode_chain(chain)
        revoked = await self._s.attestation_status.current()
        if revoked is None:
            # Never verify without a revocation list: registration waits for the next refresh.
            logger.error("device_register_status_list_unavailable")
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        now = self._s.clock()
        async with self._db.transaction() as session:
            consumed = (
                await session.execute(
                    update(DeviceAttestationChallenge)
                    .where(
                        DeviceAttestationChallenge.challenge_hash == hash_secret(challenge),
                        DeviceAttestationChallenge.installation_id == installation_id,
                        DeviceAttestationChallenge.consumed_at.is_(None),
                        DeviceAttestationChallenge.expires_at > now,
                    )
                    .values(consumed_at=now)
                    .returning(DeviceAttestationChallenge.id)
                )
            ).scalar_one_or_none()
            if consumed is None:
                security_event("device.challenge_rejected")
                raise AppError(ErrorCode.INTEGRITY_CHECK_FAILED, reason="CHALLENGE_INVALID")
            try:
                verified = verify_attestation(
                    chain_der,
                    expected_challenge=expected,
                    policy=policy,
                    revoked_serials=revoked,
                    now=now,
                )
            except AttestationRejected as exc:
                security_event("device.attestation_rejected", reason=exc.reason)
                # The challenge stays consumed: the app asks for a fresh one.
                raise AppError(
                    ErrorCode.INTEGRITY_CHECK_FAILED, reason="ATTESTATION_REJECTED"
                ) from None
            new_key_id = key_id(verified.leaf_spki)
            existing = (
                await session.execute(
                    select(DeviceKey.id, DeviceKey.key_id).where(
                        DeviceKey.key_id == new_key_id, DeviceKey.revoked_at.is_(None)
                    )
                )
            ).one_or_none()
            if existing is not None:
                # The same hardware key attested again (same install): nothing to rotate.
                security_event("device.key_reattested", key_id=new_key_id)
                raise AppError(ErrorCode.CONFLICT_STATE)
            await session.execute(
                update(DeviceKey)
                .where(DeviceKey.installation_id == installation_id, DeviceKey.revoked_at.is_(None))
                .values(revoked_at=now, revoke_reason="ROTATED")
            )
            expires_at = now + timedelta(days=settings.device_key_ttl_days)
            row = DeviceKey(
                id=uuid7(),
                key_id=new_key_id,
                installation_id=installation_id,
                user_id=None,
                public_key_spki=verified.leaf_spki,
                attestation_version=verified.attestation.attestation_version,
                attestation_security_level=int(verified.attestation.attestation_security_level),
                keymint_security_level=int(verified.attestation.keymint_security_level),
                verified_boot_state=int(verified.attestation.verified_boot_state),
                device_locked=verified.attestation.device_locked,
                os_patch_level=verified.attestation.os_patch_level or 0,
                chain_serials=list(verified.serials),
                root_kind=verified.root_kind,
                verified_at=now,
                expires_at=expires_at,
            )
            session.add(row)
            await record_audit(
                session,
                actor=Actor.system("device_attestation"),
                action="device.key_registered",
                resource_type="device_key",
                resource_id=new_key_id,
                after={
                    "attestation_security_level": row.attestation_security_level,
                    "keymint_security_level": row.keymint_security_level,
                    "os_patch_level": row.os_patch_level,
                    "root_kind": row.root_kind,
                    "attestation_version": row.attestation_version,
                },
            )
        security_event(
            "device.key_registered",
            key_id=new_key_id,
            security_level=row.attestation_security_level,
            root_kind=row.root_kind,
        )
        return RegisteredKey(
            key_id=new_key_id, expires_at=expires_at, security_level=row.attestation_security_level
        )

    # ---- proof of possession --------------------------------------------------------------
    @staticmethod
    def proof_from(request: Request) -> Proof | None:
        """The parsed proof headers, ``None`` when neither header is present."""
        key_header = request.headers.get(KEY_HEADER)
        proof_header = request.headers.get(PROOF_HEADER)
        if key_header is None and proof_header is None:
            return None
        try:
            return parse_proof(key_header, proof_header)
        except ProofError as exc:
            security_event("device.proof_rejected", reason=exc.reason)
            raise proof_invalid() from None

    async def prove(
        self,
        request: Request,
        proof: Proof,
        *,
        key_db_id: uuid.UUID | None = None,
        installation_id: uuid.UUID | None = None,
    ) -> ProvenKey:
        """Verify ``proof`` for this request. Exactly one of ``key_db_id`` (a session's key) or
        ``installation_id`` (sign-in and refresh) names the key the caller must hold."""
        now = self._s.clock()
        async with self._db.transaction() as session:
            row = (
                await session.execute(
                    select(
                        DeviceKey.id,
                        DeviceKey.key_id,
                        DeviceKey.installation_id,
                        DeviceKey.user_id,
                        DeviceKey.public_key_spki,
                        DeviceKey.expires_at,
                        DeviceKey.last_used_at,
                    ).where(DeviceKey.key_id == proof.key_id, DeviceKey.revoked_at.is_(None))
                )
            ).one_or_none()
        if row is None or row.expires_at <= now:
            security_event(
                "device.proof_rejected", reason="key_unknown" if row is None else "key_expired"
            )
            raise key_required()
        if key_db_id is not None and row.id != key_db_id:
            security_event("device.proof_rejected", reason="key_not_sessions")
            raise proof_invalid()
        if installation_id is not None and row.installation_id != installation_id:
            security_event("device.proof_rejected", reason="key_not_installations")
            raise proof_invalid()
        body = await request.body()
        try:
            verify_proof(
                proof,
                spki_der=row.public_key_spki,
                method=request.method,
                path=request.url.path,
                body=body,
                scope=proof.key_id,
                now=now,
                clock_skew_seconds=self._s.settings.device_proof_clock_skew_seconds,
            )
        except ProofError as exc:
            security_event("device.proof_rejected", reason=exc.reason)
            raise proof_invalid() from None
        if not await self._s.replay.first_use(
            _PROOF_SCOPE,
            proof.replay_marker,
            ttl_seconds=2 * self._s.settings.device_proof_clock_skew_seconds + 1,
        ):
            security_event("device.proof_rejected", reason="replayed")
            raise proof_invalid()
        if row.last_used_at is None or now - row.last_used_at > _TOUCH_INTERVAL:
            async with self._db.transaction() as session:
                await session.execute(
                    update(DeviceKey).where(DeviceKey.id == row.id).values(last_used_at=now)
                )
        return ProvenKey(
            id=row.id, key_id=row.key_id, installation_id=row.installation_id, user_id=row.user_id
        )

    # ---- lifecycle ------------------------------------------------------------------------
    @staticmethod
    async def bind_user(session: AsyncSession, key_db_id: uuid.UUID, user_id: uuid.UUID) -> None:
        """Tie the key to the account signing in with it (first sign-in on this install)."""
        await session.execute(
            update(DeviceKey)
            .where(DeviceKey.id == key_db_id, DeviceKey.user_id.is_(None))
            .values(user_id=user_id)
        )


async def revoke_listed(db: Database, revoked: dict[str, str], *, now: datetime) -> int:
    """Revoke every active key whose chain contains a serial from Google's status list."""
    if not revoked:
        return 0
    count = 0
    async with db.transaction() as session:
        rows = (
            await session.execute(
                select(DeviceKey.id, DeviceKey.key_id, DeviceKey.chain_serials).where(
                    DeviceKey.revoked_at.is_(None)
                )
            )
        ).all()
        for row in rows:
            if any(serial in revoked for serial in row.chain_serials):
                await session.execute(
                    update(DeviceKey)
                    .where(DeviceKey.id == row.id, DeviceKey.revoked_at.is_(None))
                    .values(revoked_at=now, revoke_reason="STATUS_LIST")
                )
                await record_audit(
                    session,
                    actor=Actor.system("device_attestation"),
                    action="device.key_revoked",
                    resource_type="device_key",
                    resource_id=row.key_id,
                    reason="A certificate in the attestation chain is on Google's status list.",
                )
                security_event("device.key_revoked", key_id=row.key_id, reason="STATUS_LIST")
                count += 1
    return count
