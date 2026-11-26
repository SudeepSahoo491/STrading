"""Customer support (PDF §32; owner decisions D-078; engineering specifics D-079). Built by
migration ``0011_support_refunds_notices``.

* ``SupportTicket`` (never deleted): the §32 fields and categories. Priority and status are
  server values; the owner, category and origin never change (a database guard).
* ``SupportMessage`` (append-only): the conversation.
* ``SupportMessageRevision`` (append-only): an edited staff reply; the original stays (D-010).
* ``SupportAttachment`` (append-only): an upload bound once to one message or one product report,
  at most five per message or report.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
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
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base

TICKET_CATEGORIES = (
    "PAYMENT",
    "PURCHASE",
    "SALE",
    "REWARD",
    "COMMISSION",
    "LICENCE",
    "COPYRIGHT",
    "FRAUD",
    "ACCOUNT",
    "OTHER",
)
TICKET_STATUSES = ("OPEN", "IN_PROGRESS", "AWAITING_USER", "RESOLVED", "CLOSED")
TICKET_OPEN = ("OPEN", "IN_PROGRESS", "AWAITING_USER")
TICKET_PRIORITIES = ("LOW", "NORMAL", "HIGH", "URGENT")
MAX_ATTACHMENTS = 5


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class SupportTicket(Base):
    __tablename__ = "support_tickets"
    __table_args__ = (
        Index("ix_support_tickets_user_id_created_at", "user_id", "created_at"),
        Index("ix_support_tickets_status_priority", "status", "priority", "last_message_at"),
        Index(
            "uq_support_tickets_source_open",
            "source",
            "source_ref",
            unique=True,
            postgresql_where=sql_text(
                "source_ref IS NOT NULL AND status IN ('OPEN', 'IN_PROGRESS', 'AWAITING_USER')"
            ),
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    category: Mapped[str] = mapped_column(String(16))
    subject: Mapped[str] = mapped_column(String(120))
    priority: Mapped[str] = mapped_column(String(8), server_default="NORMAL")
    status: Mapped[str] = mapped_column(String(16), server_default="OPEN")
    source: Mapped[str] = mapped_column(String(24), server_default="USER")
    source_ref: Mapped[str | None] = mapped_column(String(40))
    related_order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id")
    )
    related_product_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.products.id")
    )
    related_case_ref: Mapped[str | None] = mapped_column(String(20))
    assigned_staff_id: Mapped[str | None] = mapped_column(String(32))
    last_message_at: Mapped[datetime] = _now()
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SupportMessage(Base):
    __tablename__ = "support_messages"
    __table_args__ = (
        Index("ix_support_messages_ticket_id_created_at", "ticket_id", "created_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.support_tickets.id")
    )
    author_type: Mapped[str] = mapped_column(String(8))
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    author_staff_id: Mapped[str | None] = mapped_column(String(32))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class SupportMessageRevision(Base):
    __tablename__ = "support_message_revisions"
    __table_args__ = (UniqueConstraint("message_id", "revision_no"), {"schema": "core"})

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    message_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.support_messages.id")
    )
    revision_no: Mapped[int] = mapped_column(Integer)
    body: Mapped[str] = mapped_column(Text)
    edited_by_staff_id: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class SupportAttachment(Base):
    __tablename__ = "support_attachments"
    __table_args__ = (
        Index("ix_support_attachments_message_id", "message_id"),
        Index("ix_support_attachments_report_id", "report_id"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    upload_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.uploads.id"), unique=True
    )
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.support_tickets.id")
    )
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.support_messages.id")
    )
    report_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.content_reports.id")
    )
    created_at: Mapped[datetime] = _now()


class TutorialItem(Base):
    """One of the three tutorial slots behind the Home Tutorial button (owner D-155, migration
    0035): a heading with an optional text and an optional video (at least one).

    A video is in the private tutorials bucket under ``object_key``; members get it only through
    a short-lived signed URL. SUPER_ADMIN adds, replaces and removes them; every change is
    audited."""

    __tablename__ = "tutorial_items"
    __table_args__ = (
        CheckConstraint("slot BETWEEN 1 AND 3", name="slot"),
        CheckConstraint("length(btrim(heading)) BETWEEN 1 AND 80", name="heading"),
        CheckConstraint("size_bytes IS NULL OR size_bytes > 0", name="size"),
        CheckConstraint("body IS NULL OR length(btrim(body)) BETWEEN 1 AND 4000", name="body"),
        CheckConstraint("(object_key IS NULL) = (size_bytes IS NULL)", name="video_pair"),
        CheckConstraint("body IS NOT NULL OR object_key IS NOT NULL", name="has_content"),
        CheckConstraint(
            r"object_key IS NULL OR object_key ~ '^tutorials/slot[1-3]/[0-9a-f-]{36}\.mp4$'",
            name="object_key",
        ),
        {"schema": "core"},
    )

    slot: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    heading: Mapped[str] = mapped_column(String(80))
    body: Mapped[str | None] = mapped_column(Text)
    object_key: Mapped[str | None] = mapped_column(String(200))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    updated_by: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
