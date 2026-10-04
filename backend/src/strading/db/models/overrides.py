"""The secret SUPER_ADMIN capacity override (owner decision D-080 item 3, resolved Q-058;
engineering D-081). Built by migration ``0012_final_p9_rules``.

Deliberately separate from every financial ledger:

* ``CapacityOverride`` (``ledger.capacity_overrides``, append-only): the hidden effect on one
  user's internal capacity. Only the admin database role reads it; the capacity calculation sees
  just the per-user total through ``ledger.capacity_override_total``. It is not a ledger
  adjustment and never appears in any history, report or user view.
* ``CapacityOverrideAudit`` (``audit.capacity_override_audit``, append-only): one tamper-evident
  security record per override (actor, user, previous and new value, time, reason, override ID),
  in its own SHA-256 hash chain assigned by a database trigger. Readable only by the admin role
  (the SUPER_ADMIN security area), never by the reporting role that reads the general audit log.
  A deferred database trigger refuses to commit an override without its record.
* ``CapacityOverrideAction`` (``audit.capacity_override_actions``, append-only; migration
  ``0013_private_override_actions``, D-084): every later ``HIDE``/``UNHIDE`` (visibility in the
  Private Balance Overrides list) and ``REVOKE``/``REINSTATE`` (the operational effect), in its
  own hash chain; a trigger allows only a valid change of state. Since 0013 an override is
  ``DELTA`` only.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base

OVERRIDE_KINDS = ("DELTA", "SET_TO_TARGET")  # 0012; new rows are DELTA only (0013, D-084)
OVERRIDE_ACTIONS = ("HIDE", "UNHIDE", "REVOKE", "REINSTATE")


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class CapacityOverride(Base):
    __tablename__ = "capacity_overrides"
    __table_args__ = (
        CheckConstraint("kind IN ('DELTA', 'SET_TO_TARGET')", name="kind"),
        CheckConstraint("kind = 'DELTA'", name="delta_only"),
        CheckConstraint("amount_paise <> 0", name="amount"),
        CheckConstraint("new_total_paise = previous_total_paise + amount_paise", name="totals"),
        CheckConstraint("char_length(reason) BETWEEN 1 AND 2000", name="reason"),
        Index("ix_capacity_overrides_user_id", "user_id"),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    request_key: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    kind: Mapped[str] = mapped_column(String(16))
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    previous_total_paise: Mapped[int] = mapped_column(BigInteger)
    new_total_paise: Mapped[int] = mapped_column(BigInteger)
    staff_id: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class CapacityOverrideAudit(Base):
    __tablename__ = "capacity_override_audit"
    __table_args__ = ({"schema": "audit"},)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    chain_position: Mapped[int] = mapped_column(BigInteger, unique=True)
    override_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger.capacity_overrides.id"), unique=True
    )
    override_public_id: Mapped[str] = mapped_column(String(20))
    actor_staff_id: Mapped[str] = mapped_column(String(32))
    target_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    target_user_public_id: Mapped[str] = mapped_column(String(20))
    previous_total_paise: Mapped[int] = mapped_column(BigInteger)
    new_total_paise: Mapped[int] = mapped_column(BigInteger)
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    prev_hash: Mapped[str] = mapped_column(String(64))
    row_hash: Mapped[str] = mapped_column(String(64))


class CapacityOverrideAction(Base):
    __tablename__ = "capacity_override_actions"
    __table_args__ = (
        CheckConstraint("action IN ('HIDE', 'UNHIDE', 'REVOKE', 'REINSTATE')", name="action"),
        CheckConstraint("char_length(reason) BETWEEN 1 AND 2000", name="reason"),
        Index("ix_capacity_override_actions_override_id", "override_id"),
        {"schema": "audit"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    chain_position: Mapped[int] = mapped_column(BigInteger, unique=True)
    request_key: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), unique=True)
    override_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger.capacity_overrides.id")
    )
    override_public_id: Mapped[str] = mapped_column(String(20))
    action: Mapped[str] = mapped_column(String(16))
    actor_staff_id: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    prev_hash: Mapped[str] = mapped_column(String(64))
    row_hash: Mapped[str] = mapped_column(String(64))
