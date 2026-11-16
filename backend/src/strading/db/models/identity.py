"""Identity, sessions and consent (PDF §0A, §3, §48; D-005, D-027, D-042, D-043).

* ``users``: one account per verified phone (``UNIQUE(phone_lookup_hash)``). The phone is
  stored only encrypted, as an HMAC lookup hash and as its last four digits. The username is
  ``citext``: stored as entered, unique case-insensitively, and checked against D-043's
  pattern by the database. The consumer API role cannot update any column here.
* ``user_sessions`` is one row per signed-in device session (the refresh-token family).
  ``refresh_tokens`` has one row per issued refresh token. Rotation marks the presented row
  ``rotated_at`` and inserts its successor, so presenting a rotated token again is detected
  as reuse and revokes the whole session (D-042).
* ``auth_challenges`` holds short-lived, single-use secrets: the login nonce from
  ``/auth/start`` and the sign-up ticket from ``/auth/verify`` (D-043). Only hashes of the
  secrets are stored.
* ``consent_records`` is append-only: the §0A terms gate.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, CITEXT, UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base

USER_STATUSES = (
    "ACTIVE",
    "FROZEN",
    "BLOCKED",
    "SUSPENDED",
    "PERMANENTLY_RESTRICTED",  # retired (D-076): no account may enter it (status guard)
    "DELETION_PENDING",
    "DELETED",
)
USERNAME_PATTERN = r"^[A-Za-z][A-Za-z0-9_]{2,29}$"  # D-043
AUTH_PROVIDERS = ("FIREBASE_PHONE",)
DEVICE_PLATFORMS = ("ANDROID",)
REVOKE_REASONS = (
    "LOGOUT",
    "USER_REVOKED",
    "REFRESH_REUSE",
    "ACCOUNT_DELETED",
    "SUSPICIOUS",
    "REPLACED",  # P8: a new login replaced this session (one per account, D-076)
    "PHONE_CHANGED",  # P8: the account phone changed (B5)
)
CHALLENGE_KINDS = ("LOGIN_NONCE", "SIGNUP_TICKET")
CONSENT_DOCUMENTS = ("TERMS", "PRIVACY", "BEHAVIOUR_RULES", "SELLER_TERMS", "LICENCE_TERMS")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        # Cast to text: the citext ``~`` operator is case-insensitive, and case folding could
        # let non-ASCII look-alikes (e.g. the Kelvin sign) match [A-Za-z].
        CheckConstraint(f"username::text ~ '{USERNAME_PATTERN}'", name="username_format"),
        CheckConstraint("phone_last4 ~ '^[0-9]{4}$'", name="phone_last4_format"),
        CheckConstraint(_in("status", USER_STATUSES), name="status"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    username: Mapped[str] = mapped_column(CITEXT, unique=True)
    phone_encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    phone_key_version: Mapped[int] = mapped_column(SmallInteger)
    phone_lookup_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    phone_hmac_key_version: Mapped[int] = mapped_column(SmallInteger)
    phone_last4: Mapped[str] = mapped_column(String(4))
    status: Mapped[str] = mapped_column(String(32), server_default="ACTIVE")
    # P8: the status event that produced the current status (core.change_user_status).
    status_event_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.user_status_events.id", use_alter=True)
    )
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class UserAuthIdentity(Base):
    __tablename__ = "user_auth_identities"
    __table_args__ = (
        UniqueConstraint("provider", "provider_subject"),
        CheckConstraint(_in("provider", AUTH_PROVIDERS), name="provider"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.users.id"), index=True)
    provider: Mapped[str] = mapped_column(String(32))
    provider_subject: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = _now()


class Device(Base):
    __tablename__ = "devices"
    __table_args__ = (
        UniqueConstraint("user_id", "device_fingerprint_hash"),
        CheckConstraint(_in("platform", DEVICE_PLATFORMS), name="platform"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.users.id"))
    device_fingerprint_hash: Mapped[bytes] = mapped_column(LargeBinary)
    platform: Mapped[str] = mapped_column(String(16))
    app_version: Mapped[str] = mapped_column(String(32))
    first_seen_at: Mapped[datetime] = _now()
    last_seen_at: Mapped[datetime] = _now()


class UserSession(Base):
    __tablename__ = "user_sessions"
    __table_args__ = (
        CheckConstraint(_in("revoke_reason", REVOKE_REASONS), name="revoke_reason"),
        CheckConstraint(
            "(revoked_at IS NULL) = (revoke_reason IS NULL)", name="revocation_complete"
        ),
        Index("ix_user_sessions_user_id_revoked_at", "user_id", "revoked_at"),
        # P8: one active session per account (owner, D-076 item 6).
        Index(
            "uq_user_sessions_user_id_active",
            "user_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.users.id"))
    device_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.devices.id"), index=True)
    created_at: Mapped[datetime] = _now()
    last_seen_at: Mapped[datetime] = _now()
    step_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoke_reason: Mapped[str | None] = mapped_column(String(32))
    ip_coarse: Mapped[str | None] = mapped_column(String(64))
    integrity_verdict: Mapped[str | None] = mapped_column(String(32))
    # D-139: the attested device key this session's requests must prove possession of.
    device_key_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("core.device_keys.id"), index=True
    )


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    __table_args__ = (
        # D-099: NULL means no time-based expiry.
        CheckConstraint("expires_at IS NULL OR expires_at > issued_at", name="expiry_after_issue"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.user_sessions.id"), index=True)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthChallenge(Base):
    __tablename__ = "auth_challenges"
    __table_args__ = (
        CheckConstraint(_in("kind", CHALLENGE_KINDS), name="kind"),
        CheckConstraint(
            "kind = 'LOGIN_NONCE' OR (phone_encrypted IS NOT NULL "
            "AND phone_key_version IS NOT NULL AND phone_last4 IS NOT NULL "
            "AND provider_subject IS NOT NULL)",
            name="signup_ticket_complete",
        ),
        Index("ix_auth_challenges_expires_at", "expires_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    secret_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    phone_lookup_hash: Mapped[bytes] = mapped_column(LargeBinary)
    phone_hmac_key_version: Mapped[int] = mapped_column(SmallInteger)
    phone_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    phone_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    phone_last4: Mapped[str | None] = mapped_column(String(4))
    provider_subject: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ConsentRecord(Base):
    __tablename__ = "consent_records"
    __table_args__ = (
        UniqueConstraint("user_id", "document_type", "document_version"),
        CheckConstraint(_in("document_type", CONSENT_DOCUMENTS), name="document_type"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.users.id"))
    document_type: Mapped[str] = mapped_column(String(32))
    document_version: Mapped[str] = mapped_column(String(32))
    accepted_at: Mapped[datetime] = _now()
    ip_coarse: Mapped[str | None] = mapped_column(String(64))


# ---- D-139: hardware-backed device keys (Q-064 option C) -----------------------------------
DEVICE_KEY_REVOKE_REASONS = ("ROTATED", "STATUS_LIST", "EXPIRED", "USER_REVOKED", "ADMIN")
DEVICE_KEY_ROOT_KINDS = ("RSA_FACTORY", "EC_CA1")


class DeviceAttestationChallenge(Base):
    """A single-use challenge for one installation. Only its hash is stored."""

    __tablename__ = "device_attestation_challenges"
    __table_args__ = (
        Index("ix_device_attestation_challenges_installation", "installation_id", "expires_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    installation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    challenge_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    created_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DeviceKey(Base):
    """One attested key per installation (the previous one is revoked ``ROTATED``)."""

    __tablename__ = "device_keys"
    __table_args__ = (
        CheckConstraint(_in("revoke_reason", DEVICE_KEY_REVOKE_REASONS), name="revoke_reason"),
        CheckConstraint(
            "(revoked_at IS NULL) = (revoke_reason IS NULL)", name="revocation_complete"
        ),
        CheckConstraint(_in("root_kind", DEVICE_KEY_ROOT_KINDS), name="root_kind"),
        CheckConstraint("attestation_security_level IN (1, 2)", name="attestation_level"),
        CheckConstraint("keymint_security_level IN (1, 2)", name="keymint_level"),
        Index("ix_device_keys_installation_id", "installation_id"),
        Index("ix_device_keys_user_id", "user_id"),
        Index(
            "uq_device_keys_installation_active",
            "installation_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    key_id: Mapped[str] = mapped_column(String(64), unique=True)
    installation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.users.id"))
    public_key_spki: Mapped[bytes] = mapped_column(LargeBinary)
    attestation_version: Mapped[int] = mapped_column(Integer)
    attestation_security_level: Mapped[int] = mapped_column(SmallInteger)
    keymint_security_level: Mapped[int] = mapped_column(SmallInteger)
    verified_boot_state: Mapped[int] = mapped_column(SmallInteger)
    device_locked: Mapped[bool] = mapped_column(Boolean)
    os_patch_level: Mapped[int] = mapped_column(Integer)
    chain_serials: Mapped[list[str]] = mapped_column(ARRAY(String(64)))
    root_kind: Mapped[str] = mapped_column(String(16))
    verified_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoke_reason: Mapped[str | None] = mapped_column(String(32))
