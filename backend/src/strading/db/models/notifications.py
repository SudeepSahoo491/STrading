"""The Message Box (PDF §80; owner decisions D-078; engineering specifics D-079). Built by
migration ``0011_support_refunds_notices``.

* ``Notification`` (never deleted; only ``read_at`` is set, once): one row per recipient and
  source. Title and body come from the server-side template catalogue and carry no sensitive
  details.
* ``NotificationDelivery``: the push delivery of a pushable notification, once.
* ``AdminAlert`` and ``AdminAlertRevision`` (append-only): targeted, read-only alerts.
* ``Broadcast`` and ``BroadcastRecipient`` (append-only): read-only announcements.
* ``ProjectionWatermark``: where the notification projector starts.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("user_id", "source_type", "source_ref"),
        Index("ix_notifications_user_id_created_at", "user_id", "created_at", "id"),
        Index(
            "ix_notifications_user_id_unread",
            "user_id",
            postgresql_where=sql_text("read_at IS NULL"),
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    category: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(16))
    template_code: Mapped[str] = mapped_column(String(40))
    template_version: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(String(1000))
    target_type: Mapped[str | None] = mapped_column(String(16))
    target_public_id: Mapped[str | None] = mapped_column(String(20))
    source_type: Mapped[str] = mapped_column(String(24))
    source_ref: Mapped[str] = mapped_column(String(64))
    push_eligible: Mapped[bool] = mapped_column(Boolean)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


class NotificationDelivery(Base):
    __tablename__ = "notification_deliveries"
    __table_args__ = (
        UniqueConstraint("notification_id", "channel"),
        Index(
            "ix_notification_deliveries_due",
            "next_attempt_at",
            postgresql_where=sql_text("status IN ('PENDING', 'FAILED')"),
        ),
        {"schema": "ops"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    notification_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.notifications.id")
    )
    channel: Mapped[str] = mapped_column(String(8), server_default="PUSH")
    status: Mapped[str] = mapped_column(String(8), server_default="PENDING")
    provider: Mapped[str | None] = mapped_column(String(16))
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    last_error_type: Mapped[str | None] = mapped_column(String(64))
    next_attempt_at: Mapped[datetime] = _now()
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class ProjectionWatermark(Base):
    __tablename__ = "projection_watermarks"
    __table_args__ = ({"schema": "ops"},)

    consumer: Mapped[str] = mapped_column(String(64), primary_key=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AdminAlert(Base):
    __tablename__ = "admin_alerts"
    __table_args__ = (Index("ix_admin_alerts_user_id", "user_id"), {"schema": "core"})

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    template_code: Mapped[str] = mapped_column(String(40))
    template_version: Mapped[int] = mapped_column(Integer)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    title: Mapped[str] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(String(1000))
    target_type: Mapped[str | None] = mapped_column(String(16))
    target_public_id: Mapped[str | None] = mapped_column(String(20))
    created_by_staff_id: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class AdminAlertRevision(Base):
    __tablename__ = "admin_alert_revisions"
    __table_args__ = (UniqueConstraint("alert_id", "revision_no"), {"schema": "core"})

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    alert_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.admin_alerts.id")
    )
    revision_no: Mapped[int] = mapped_column(Integer)
    template_version: Mapped[int] = mapped_column(Integer)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    title: Mapped[str] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(String(1000))
    edited_by_staff_id: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class Broadcast(Base):
    __tablename__ = "broadcasts"
    __table_args__ = ({"schema": "core"},)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    template_code: Mapped[str] = mapped_column(String(40))
    template_version: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(String(1000))
    audience: Mapped[str] = mapped_column(String(8))
    recipient_count: Mapped[int] = mapped_column(Integer)
    created_by_staff_id: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class BroadcastRecipient(Base):
    __tablename__ = "broadcast_recipients"
    __table_args__ = ({"schema": "core"},)

    broadcast_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.broadcasts.id"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id"), primary_key=True
    )
