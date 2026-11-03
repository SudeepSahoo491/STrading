"""Staff identity, admin sessions, recruitment and recovery (P10; owner decisions D-080 item 1,
D-082, D-083; engineering D-087). Built by migration ``0014_staff_identity``.

Staff are separate identities, never consumer accounts (§36). Only the ``strading_staff``
database role (the admin API) can read these tables; the consumer API, the reporting role and
the order-jobs worker cannot. Nothing here is ever deleted: accounts are suspended, factors are
retired, sessions are revoked, flows and tokens are consumed, invitations are revoked and
recoveries are cancelled, each in place and audited. ``core.admin_user_events``,
``core.admin_security_alerts``, ``core.admin_capability_grants`` and
``audit.adjustment_visibility_events`` are append-only.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, CITEXT, UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base

STAFF_ROLES = ("SUPER_ADMIN", "ADMIN")
STAFF_STATUSES = ("PENDING_APPROVAL", "ACTIVE", "SUSPENDED")
CLIENT_TYPES = ("WEB", "ANDROID")
FLOW_PURPOSES = ("BOOTSTRAP", "LOGIN", "INVITATION", "RECOVERY")
RECOVERY_OPERATIONS = (
    "RESET_PASSWORD",
    "RECOVER_USERNAME",
    "CHANGE_PHONE",
    "CHANGE_PRIMARY_GMAIL",
    "CHANGE_SECONDARY_GMAIL",
    "RESET_AUTHENTICATOR",
)
ALERT_CHANNELS = ("PHONE", "PRIMARY_GMAIL", "SECONDARY_GMAIL", "ADMIN_PANEL")


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class AdminInvitation(Base):
    __tablename__ = "admin_invitations"
    __table_args__ = (
        CheckConstraint("role = 'ADMIN'", name="admin_only"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    role: Mapped[str] = mapped_column(String(16))
    email: Mapped[str] = mapped_column(CITEXT())
    phone_lookup_hash: Mapped[bytes] = mapped_column(LargeBinary())
    phone_last4: Mapped[str] = mapped_column(String(4))
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(), unique=True)
    created_by: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    admin_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.admin_users.id", use_alter=True)
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[str | None] = mapped_column(String(32))
    revoke_reason: Mapped[str | None] = mapped_column(Text)


class AdminUser(Base):
    __tablename__ = "admin_users"
    __table_args__ = (
        Index(
            "uq_admin_users_one_super_admin",
            "role",
            unique=True,
            postgresql_where=text("role = 'SUPER_ADMIN'"),
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    username: Mapped[str] = mapped_column(CITEXT(), unique=True)
    role: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(24))
    password_hash: Mapped[str] = mapped_column(Text)
    password_changed_at: Mapped[datetime] = _now()
    # D-121: the separate password the in-app verification asks for (never the sign-in one).
    action_password_hash: Mapped[str | None] = mapped_column(Text)
    action_password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    phone_encrypted: Mapped[bytes] = mapped_column(LargeBinary())
    phone_key_version: Mapped[int] = mapped_column(SmallInteger)
    phone_lookup_hash: Mapped[bytes] = mapped_column(LargeBinary(), unique=True)
    phone_hmac_key_version: Mapped[int] = mapped_column(SmallInteger)
    phone_last4: Mapped[str] = mapped_column(String(4))
    primary_google_subject: Mapped[str] = mapped_column(String(128), unique=True)
    primary_email: Mapped[str] = mapped_column(CITEXT())
    secondary_google_subject: Mapped[str | None] = mapped_column(String(128), unique=True)
    secondary_email: Mapped[str | None] = mapped_column(CITEXT())
    invitation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.admin_invitations.id"), unique=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class AdminUserEvent(Base):
    __tablename__ = "admin_user_events"
    __table_args__ = (
        Index("ix_admin_user_events_admin_user_id_created_at", "admin_user_id", "created_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    admin_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.admin_users.id")
    )
    event_type: Mapped[str] = mapped_column(String(32))
    actor_type: Mapped[str] = mapped_column(String(8))
    actor_id: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class AdminTotpFactor(Base):
    __tablename__ = "admin_totp_factors"
    __table_args__ = (
        Index(
            "uq_admin_totp_factors_one_active",
            "admin_user_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    admin_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.admin_users.id")
    )
    secret_encrypted: Mapped[bytes] = mapped_column(LargeBinary())
    key_version: Mapped[int] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(String(8))
    last_used_step: Mapped[int] = mapped_column(BigInteger, server_default="0")
    created_at: Mapped[datetime] = _now()
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AdminSession(Base):
    __tablename__ = "admin_sessions"
    __table_args__ = (
        Index("ix_admin_sessions_admin_user_id", "admin_user_id"),
        Index("ix_admin_sessions_device_id", "device_id"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    admin_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.admin_users.id")
    )
    client_type: Mapped[str] = mapped_column(String(8))
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(), unique=True)
    csrf_hash: Mapped[bytes] = mapped_column(LargeBinary())
    created_at: Mapped[datetime] = _now()
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    step_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoke_reason: Mapped[str | None] = mapped_column(String(24))
    user_agent: Mapped[str | None] = mapped_column(String(256))
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.admin_devices.id")
    )


class AdminDevice(Base):
    """A Keystore public key registered by the Android Super Admin app (P11A, D-106)."""

    __tablename__ = "admin_devices"
    __table_args__ = (
        Index("ix_admin_devices_admin_user_id", "admin_user_id"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    admin_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.admin_users.id")
    )
    public_key: Mapped[bytes] = mapped_column(LargeBinary())
    key_thumbprint: Mapped[bytes] = mapped_column(LargeBinary(), unique=True)
    key_security_level: Mapped[str] = mapped_column(String(12))
    created_at: Mapped[datetime] = _now()
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoke_reason: Mapped[str | None] = mapped_column(String(24))


class AdminSessionToken(Base):
    """One rotation of an Android session: hashed access and refresh tokens (P11A, D-106)."""

    __tablename__ = "admin_session_tokens"
    __table_args__ = (
        UniqueConstraint(
            "session_id", "generation", name="uq_admin_session_tokens_session_generation"
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.admin_sessions.id")
    )
    generation: Mapped[int] = mapped_column(Integer())
    access_hash: Mapped[bytes] = mapped_column(LargeBinary(), unique=True)
    refresh_hash: Mapped[bytes] = mapped_column(LargeBinary(), unique=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    access_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    first_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rotation_nonce_hash: Mapped[bytes | None] = mapped_column(LargeBinary())


class AdminBootstrapToken(Base):
    __tablename__ = "admin_bootstrap_tokens"
    __table_args__ = ({"schema": "core"},)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(), unique=True)
    created_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AdminAuthFlow(Base):
    __tablename__ = "admin_auth_flows"
    __table_args__ = ({"schema": "core"},)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(), unique=True)
    purpose: Mapped[str] = mapped_column(String(16))
    admin_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.admin_users.id")
    )
    invitation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.admin_invitations.id")
    )
    bootstrap_token_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.admin_bootstrap_tokens.id")
    )
    recovery_operation: Mapped[str | None] = mapped_column(String(32))
    recovery_method: Mapped[str | None] = mapped_column(String(8))  # D-120: PHONE or GMAIL
    completed_steps: Mapped[list[str]] = mapped_column(ARRAY(String(24)), server_default="{}")
    phone_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary())
    phone_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    phone_lookup_hash: Mapped[bytes | None] = mapped_column(LargeBinary())
    phone_hmac_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    phone_last4: Mapped[str | None] = mapped_column(String(4))
    primary_google_subject: Mapped[str | None] = mapped_column(String(128))
    primary_email: Mapped[str | None] = mapped_column(CITEXT())
    secondary_google_subject: Mapped[str | None] = mapped_column(String(128))
    secondary_email: Mapped[str | None] = mapped_column(CITEXT())
    new_google_subject: Mapped[str | None] = mapped_column(String(128))
    new_email: Mapped[str | None] = mapped_column(CITEXT())
    totp_secret_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary())
    totp_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    failed_attempts: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    created_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AdminRecoveryRequest(Base):
    __tablename__ = "admin_recovery_requests"
    __table_args__ = (
        Index(
            "uq_admin_recovery_requests_one_pending",
            "admin_user_id",
            unique=True,
            postgresql_where=text("status = 'PENDING'"),
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    admin_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.admin_users.id")
    )
    operation: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(12))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    complete_before: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completion_token_hash: Mapped[bytes] = mapped_column(LargeBinary(), unique=True)
    new_password_hash: Mapped[str | None] = mapped_column(Text)
    new_phone_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary())
    new_phone_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    new_phone_lookup_hash: Mapped[bytes | None] = mapped_column(LargeBinary())
    new_phone_hmac_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    new_phone_last4: Mapped[str | None] = mapped_column(String(4))
    new_google_subject: Mapped[str | None] = mapped_column(String(128))
    new_email: Mapped[str | None] = mapped_column(CITEXT())
    new_totp_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary())
    new_totp_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_by: Mapped[str | None] = mapped_column(String(32))
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AdminSecurityAlert(Base):
    __tablename__ = "admin_security_alerts"
    __table_args__ = (
        Index("ix_admin_security_alerts_admin_user_id_created_at", "admin_user_id", "created_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    admin_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.admin_users.id")
    )
    alert_type: Mapped[str] = mapped_column(String(40))
    channel: Mapped[str] = mapped_column(String(16))
    recovery_request_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.admin_recovery_requests.id")
    )
    created_at: Mapped[datetime] = _now()


class AdminCapabilityGrant(Base):
    __tablename__ = "admin_capability_grants"
    __table_args__ = (
        Index("ix_admin_capability_grants_admin_user_id_seq", "admin_user_id", "seq"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    admin_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.admin_users.id")
    )
    capability: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(8))
    actor_staff_id: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True))
    created_at: Mapped[datetime] = _now()


class AdjustmentVisibilityEvent(Base):
    """D-039: hide and unhide a recorded adjustment in the normal admin views only."""

    __tablename__ = "adjustment_visibility_events"
    __table_args__ = (
        Index("ix_adjustment_visibility_events_adjustment_id_seq", "adjustment_id", "seq"),
        {"schema": "audit"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    adjustment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger.adjustments.id")
    )
    action: Mapped[str] = mapped_column(String(8))
    actor_staff_id: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True))
    created_at: Mapped[datetime] = _now()
