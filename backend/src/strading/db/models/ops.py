"""Operational tables: idempotency keys (PDF §57), the transactional outbox (§58, D-033) and
worker event consumptions (P4, D-047 item 10)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base


class IdempotencyKey(Base):
    """One row per (principal, endpoint, key). It is claimed inside the business transaction,
    so the key, the business effect and the stored response commit or roll back together."""

    __tablename__ = "idempotency_keys"
    __table_args__ = (
        UniqueConstraint("principal_id", "endpoint", "idempotency_key"),
        Index("ix_idempotency_keys_expires_at", "expires_at"),
        {"schema": "ops"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    principal_id: Mapped[str] = mapped_column(String(64))
    endpoint: Mapped[str] = mapped_column(String(128))
    idempotency_key: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    response_status: Mapped[int | None] = mapped_column(SmallInteger)
    response_body: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class OutboxEvent(Base):
    """Side effects recorded in the business transaction; published at least once."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        Index(
            "ix_outbox_events_pending",
            "created_at",
            "id",
            postgresql_where=text("dispatched_at IS NULL"),
        ),
        # The media-processor polls these events until Pub/Sub arrives (P4, D-048 item 2).
        Index(
            "ix_outbox_events_upload_received",
            "created_at",
            postgresql_where=text("event_type = 'upload.received'"),
        ),
        {"schema": "ops"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    aggregate_type: Mapped[str] = mapped_column(String(64))
    aggregate_id: Mapped[str] = mapped_column(String(128))
    event_type: Mapped[str] = mapped_column(String(128))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text)


class EventConsumption(Base):
    """A worker's idempotent, leased claim of one outbox event (D-047 item 10).

    ``PRIMARY KEY (consumer, event_id)`` makes each event's effect happen once per consumer.
    A claim holds a lease with a fresh token; a crashed worker's lease expires and the event
    is claimed again. Results commit only while the lease token still matches.
    """

    __tablename__ = "event_consumptions"
    __table_args__ = (
        CheckConstraint("status IN ('PROCESSING', 'DONE', 'FAILED')", name="status"),
        CheckConstraint("attempts >= 1", name="attempts_positive"),
        {"schema": "ops"},
    )

    consumer: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ops.outbox_events.id"), primary_key=True
    )
    status: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int] = mapped_column(Integer)
    lease_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_type: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
