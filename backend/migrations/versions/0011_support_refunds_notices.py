"""Support tickets and messages with revisions, attachments, the Message Box (notifications,
push deliveries, targeted admin alerts with revisions, broadcasts), refund cases with seller
holds, refund evidence, the seller refund-obligation ledger, adjustments and product reviews
with moderation (PDF §32, §33, §35, §37, §38, §63, §64, §67,
§74, §80; owner decisions D-078; engineering specifics D-079).

Tables (``core`` unless noted):

* ``support_tickets`` (never deleted): the §32 fields and the ten §32 categories. Priority and
  status are server values; a guard allows only the lifecycle transitions and keeps the owner,
  category and origin fixed. A ticket opened from a P6/P8 help request carries its source, and
  at most one open ticket exists per source.
* ``support_messages`` (append-only): the conversation. A user message comes from the ticket's
  owner and never lands on a closed ticket.
* ``support_message_revisions`` (append-only): an edited staff reply is a new revision; the
  original message stays (owner, D-010 via D-078). Only staff replies have revisions.
* ``support_attachments`` (append-only): an upload bound once to one message or one product
  report, at most five per message or report (owner, D-078).
* ``notifications`` (never deleted; only ``read_at`` is set, once): the Message Box. Each row is
  created once per recipient and source. ``ops.notification_deliveries`` records the push
  delivery of the §80 notifications that may be pushed, once per notification.
* ``admin_alerts`` and ``admin_alert_revisions`` (append-only): targeted, read-only alerts from a
  server-side template catalogue. ``broadcasts`` and ``broadcast_recipients`` (append-only):
  read-only announcements for all users or an explicit list.
* ``refund_cases`` (never deleted) and ``refund_case_events`` (append-only): the manual,
  admin-controlled refund flow (owner, Q-014 via D-078). ``ledger.seller_holds`` (ended once,
  never deleted), ``refund_evidence`` (append-only).
* ``ledger.refund_obligation_entries`` (append-only, signed) and the
  ``ledger.refund_obligation_balances`` view: what a seller who did not refund owes; it may be
  negative, only an admin settles it, and it is separate from rewards, commission, capacity and
  the false-UTR penalty ledger (owner, D-078).
* ``ledger.adjustments`` (append-only): the §37 record of every refund reversal and staff
  adjustment. There is no second-approval table: SUPER_ADMIN acts directly (owner, D-080).
* ``product_reviews`` (never deleted; the content never changes) and
  ``review_moderation_events`` (append-only) (PDF §74).
* ``ops.projection_watermarks``: where the notification projector starts (history before P9 is
  never turned into notifications).

Changes: ``core.uploads`` and ``core.evidence_files`` gain the ``SUPPORT_ATTACHMENT`` and
``REFUND_EVIDENCE`` purposes.

Seeds (with audit rows): ``uploads.rules`` version 2 (version 1 plus the
``support_attachments`` group, owner D-078).

Revision ID: 0011_support_refunds_notices
Revises: 0010_behaviour_fraud_controls
Create Date: 2026-09-29
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from strading.db import roles
from strading.db.sql_helpers import append_only_guard, balance_view, owned_by_migrator

revision: str = "0011_support_refunds_notices"
down_revision: str | None = "0010_behaviour_fraud_controls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP, ADMIN, READONLY, MEDIA = roles.APP, roles.ADMIN, roles.READONLY, roles.MEDIA

CODE_FORMAT = "^[A-Z][A-Z0-9_]{2,39}$"
# PDF §32, verbatim categories.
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
TICKET_SOURCES = ("USER", "PAYMENT_HELP_REQUEST", "CASE_HELP_REQUEST", "STAFF")
AUTHOR_TYPES = ("USER", "STAFF")
NOTIFICATION_CATEGORIES = (
    "ORDER",
    "PAYMENT",
    "REWARD",
    "BEHAVIOUR",
    "REPORT",
    "SUPPORT",
    "SECURITY",
    "LISTING",
    "ACCOUNT",
    "REFUND",
    "ALERT",
    "ANNOUNCEMENT",
)
NOTIFICATION_KINDS = ("SYSTEM", "ALERT", "ANNOUNCEMENT")
NOTIFICATION_SOURCES = (
    "OUTBOX_EVENT",
    "BEHAVIOUR_EVENT",
    "REWARD_ENTRY",
    "ADMIN_ALERT",
    "BROADCAST",
)
TARGET_TYPES = ("ORDER", "LISTING", "PRODUCT", "TICKET", "REPORT", "CASE", "REFUND", "REVIEW")
DELIVERY_STATUSES = ("PENDING", "SENT", "FAILED", "DEAD")
BROADCAST_AUDIENCES = ("ALL", "USERS")
REFUND_KINDS = ("REFUND", "PRICING_DISPUTE")
REFUND_STATUSES = (
    "INVESTIGATING",
    "AWAITING_SELLER_REFUND",
    "REFUND_VERIFIED",
    "SELLER_DEFAULTED",
    "RESOLVED",
    "REJECTED",
)
REFUND_OPEN = ("INVESTIGATING", "AWAITING_SELLER_REFUND", "REFUND_VERIFIED", "SELLER_DEFAULTED")
REFUND_EVENTS = (
    "OPENED",
    "HOLD_PLACED",
    "HOLD_RELEASED",
    "HOLD_APPLIED",
    "INSTRUCTED",
    "EVIDENCE_SUBMITTED",
    "EVIDENCE_ACCEPTED",
    "EVIDENCE_REJECTED",
    "SELLER_DEFAULTED",
    "REVERSAL_APPLIED",
    "RESOLVED",
    "REJECTED",
)
HOLD_STATUSES = ("ACTIVE", "RELEASED", "APPLIED")
OBLIGATION_TYPES = ("REFUND_OBLIGATION", "SETTLEMENT", "REVERSAL")
ADJUSTMENT_TYPES = (
    "RESALE_CAPACITY_ADJUSTMENT",
    "REWARD_ADJUSTMENT",
    "COMMISSION_ADJUSTMENT",
    "SETTLEMENT_ADJUSTMENT",
    "LICENCE_REVOCATION",
    "REFUND_OBLIGATION",
)
REVIEW_STATUSES = ("VISIBLE", "HIDDEN")
# Reasons a review may be hidden. Being negative is deliberately not one of them (§74).
REVIEW_HIDE_REASONS = (
    "SPAM",
    "ABUSIVE_LANGUAGE",
    "PERSONAL_DATA",
    "ILLEGAL_CONTENT",
    "OFF_TOPIC",
    "MANIPULATION",
)
EVIDENCE_PURPOSES_0008 = ("PAYMENT_EVIDENCE", "ADDITIONAL_EVIDENCE", "PAYMENT_QR")
EVIDENCE_PURPOSES = (*EVIDENCE_PURPOSES_0008, "SUPPORT_ATTACHMENT", "REFUND_EVIDENCE")
UPLOAD_PURPOSES_0008 = ("PRODUCT_FILE", "RIGHTS_EVIDENCE", *EVIDENCE_PURPOSES_0008)
UPLOAD_PURPOSES = ("PRODUCT_FILE", "RIGHTS_EVIDENCE", *EVIDENCE_PURPOSES)
PURPOSE_TARGET_0008 = (
    "(purpose IN ('PRODUCT_FILE', 'RIGHTS_EVIDENCE')) = (product_id IS NOT NULL) "
    "AND (purpose IN ('PAYMENT_EVIDENCE', 'ADDITIONAL_EVIDENCE')) = (order_id IS NOT NULL)"
)
PURPOSE_TARGET = (
    "(purpose IN ('PRODUCT_FILE', 'RIGHTS_EVIDENCE')) = (product_id IS NOT NULL) "
    "AND (purpose IN ('PAYMENT_EVIDENCE', 'ADDITIONAL_EVIDENCE', 'REFUND_EVIDENCE')) "
    "= (order_id IS NOT NULL)"
)

TABLES = (
    "core.support_tickets",
    "core.support_messages",
    "core.support_message_revisions",
    "core.support_attachments",
    "core.notifications",
    "ops.notification_deliveries",
    "ops.projection_watermarks",
    "core.admin_alerts",
    "core.admin_alert_revisions",
    "core.broadcasts",
    "core.broadcast_recipients",
    "core.refund_cases",
    "core.refund_case_events",
    "ledger.seller_holds",
    "core.refund_evidence",
    "ledger.refund_obligation_entries",
    "ledger.adjustments",
    "core.product_reviews",
    "core.review_moderation_events",
)
APPEND_ONLY = (
    "core.support_messages",
    "core.support_message_revisions",
    "core.support_attachments",
    "core.admin_alerts",
    "core.admin_alert_revisions",
    "core.broadcasts",
    "core.broadcast_recipients",
    "core.refund_case_events",
    "core.refund_evidence",
    "ledger.refund_obligation_entries",
    "ledger.adjustments",
    "core.review_moderation_events",
)
NO_DELETE = (
    "core.support_tickets",
    "core.notifications",
    "ops.notification_deliveries",
    "core.refund_cases",
    "ledger.seller_holds",
    "core.product_reviews",
)
VIEWS = ("ledger.refund_obligation_balances",)
FUNCTIONS = (
    "core.guard_support_ticket()",
    "core.guard_support_message()",
    "core.guard_message_revision()",
    "core.guard_support_attachment()",
    "core.guard_notification()",
    "ops.guard_notification_delivery()",
    "core.guard_alert_revision()",
    "core.guard_refund_case()",
    "ledger.guard_seller_hold()",
    "core.guard_refund_evidence()",
    "ledger.guard_refund_obligation()",
    "core.guard_product_review()",
)

_MIB = 1024 * 1024
_GIB = 1024 * _MIB
_IMAGES = ("image/jpeg", "image/png", "image/webp")
_VIDEO = ("video/mp4", "video/x-matroska")
_H264_AAC = {"video": ["h264"], "audio": ["aac"]}


def _limits(formats: Sequence[str], limit: int) -> dict[str, int]:
    return dict.fromkeys(formats, limit)


# uploads.rules version 1 as seeded by migration 0008 (D-067), unchanged.
_COURSE = {
    **_limits(_IMAGES, 25 * _MIB),
    "image/svg+xml": 25 * _MIB,
    "application/pdf": 100 * _MIB,
    "audio/mpeg": 250 * _MIB,
    **_limits(_VIDEO, 1 * _GIB),
}
_DESIGN = {
    **_limits(_IMAGES, 250 * _MIB),
    "image/svg+xml": 25 * _MIB,
    "application/pdf": 250 * _MIB,
}
# Version 2 adds the support-attachment group (owner, D-078): the V1 allowlist only; images and
# strictly validated SVG 8 MiB, PDF 15 MiB, MP4/MKV (H.264 + AAC, probed) 50 MiB, and MP3
# 100 MiB (the approved rights-evidence limit, not a new one).
UPLOAD_RULES_V2: dict[str, object] = {
    "product_files": {
        "PHOTO": _limits(_IMAGES, 25 * _MIB),
        "VIDEO": _limits(_VIDEO, 1 * _GIB),
        "COURSE": _COURSE,
        "EBOOK": {"application/pdf": 100 * _MIB},
        "PDF": {"application/pdf": 100 * _MIB},
        "AUDIO": {"audio/mpeg": 250 * _MIB},
        "MUSIC": {"audio/mpeg": 250 * _MIB},
        "TEMPLATE": _DESIGN,
        "GRAPHIC": _DESIGN,
        "3D_ASSET": {},
        "SOFTWARE": {},
        "OTHER": {},
    },
    "rights_evidence": {
        **_limits(_IMAGES, 10 * _MIB),
        "application/pdf": 25 * _MIB,
        **_limits(_VIDEO, 100 * _MIB),
        "audio/mpeg": 100 * _MIB,
    },
    "payment_evidence": _limits(_IMAGES, 8 * _MIB),
    "payment_qr": _limits(_IMAGES, 4 * _MIB),
    "additional_evidence": {
        **_limits(_IMAGES, 8 * _MIB),
        "application/pdf": 15 * _MIB,
        "video/mp4": 50 * _MIB,
    },
    "support_attachments": {
        **_limits(_IMAGES, 8 * _MIB),
        "image/svg+xml": 8 * _MIB,
        "application/pdf": 15 * _MIB,
        **_limits(_VIDEO, 50 * _MIB),
        "audio/mpeg": 100 * _MIB,
    },
    "codecs": {"video/mp4": _H264_AAC, "video/x-matroska": _H264_AAC},
}

SEED_ACTOR = "system:migration"


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _uuid(name: str, *, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=nullable)


def _str(name: str, length: int, *, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, sa.String(length=length), nullable=nullable)


def _text(name: str, *, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, sa.Text(), nullable=nullable)


def _now(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _ts(name: str, *, nullable: bool = True) -> sa.Column[object]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _fk(table: str, column: str, target: str, key: str = "id") -> sa.ForeignKeyConstraint:
    target_table = target.split(".")[1]
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.{key}"], name=op.f(f"fk_{table}_{column}_{target_table}")
    )


def _ck(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def _pk(table: str, *columns: str) -> sa.PrimaryKeyConstraint:
    return sa.PrimaryKeyConstraint(*(columns or ("id",)), name=op.f(f"pk_{table}"))


def _uq(table: str, *columns: str) -> sa.UniqueConstraint:
    return sa.UniqueConstraint(*columns, name=op.f(f"uq_{table}_{'_'.join(columns)}"))


def _length(table: str, column: str, maximum: int, *, nullable: bool = False) -> sa.CheckConstraint:
    condition = f"length(btrim({column})) BETWEEN 1 AND {maximum}"
    if nullable:
        condition = f"{column} IS NULL OR ({condition})"
    return _ck(table, f"{column}_length", condition)


# ---- uploads ---------------------------------------------------------------------------------
def _alter_uploads() -> None:
    op.drop_constraint(op.f("ck_uploads_purpose"), "uploads", schema="core", type_="check")
    op.create_check_constraint(
        op.f("ck_uploads_purpose"), "uploads", _in("purpose", UPLOAD_PURPOSES), schema="core"
    )
    op.drop_constraint(op.f("ck_uploads_purpose_target"), "uploads", schema="core", type_="check")
    op.create_check_constraint(
        op.f("ck_uploads_purpose_target"), "uploads", PURPOSE_TARGET, schema="core"
    )
    table = "evidence_files"
    op.drop_constraint(op.f(f"ck_{table}_purpose"), table, schema="core", type_="check")
    op.create_check_constraint(
        op.f(f"ck_{table}_purpose"), table, _in("purpose", EVIDENCE_PURPOSES), schema="core"
    )


# ---- support ---------------------------------------------------------------------------------
def _create_support() -> None:
    op.create_table(
        "support_tickets",
        _uuid("id"),
        _str("public_id", 20),
        _uuid("user_id"),
        _str("category", 16),
        _str("subject", 120),
        sa.Column("priority", sa.String(8), server_default="NORMAL", nullable=False),
        sa.Column("status", sa.String(16), server_default="OPEN", nullable=False),
        sa.Column("source", sa.String(24), server_default="USER", nullable=False),
        _str("source_ref", 40, nullable=True),
        _uuid("related_order_id", nullable=True),
        _uuid("related_product_id", nullable=True),
        _str("related_case_ref", 20, nullable=True),
        _str("assigned_staff_id", 32, nullable=True),
        _now("last_message_at"),
        _now("created_at"),
        _now("updated_at"),
        _ts("closed_at"),
        _pk("support_tickets"),
        _uq("support_tickets", "public_id"),
        _fk("support_tickets", "user_id", "core.users"),
        _fk("support_tickets", "related_order_id", "core.orders"),
        _fk("support_tickets", "related_product_id", "core.products"),
        _ck("support_tickets", "category", _in("category", TICKET_CATEGORIES)),
        _ck("support_tickets", "status", _in("status", TICKET_STATUSES)),
        _ck("support_tickets", "priority", _in("priority", TICKET_PRIORITIES)),
        _ck("support_tickets", "source", _in("source", TICKET_SOURCES)),
        _ck(
            "support_tickets",
            "source_ref",
            "(source IN ('PAYMENT_HELP_REQUEST', 'CASE_HELP_REQUEST')) = (source_ref IS NOT NULL)",
        ),
        _length("support_tickets", "subject", 120),
        _ck("support_tickets", "closed_iff", "(status = 'CLOSED') = (closed_at IS NOT NULL)"),
        schema="core",
    )
    op.create_index(
        "ix_support_tickets_user_id_created_at",
        "support_tickets",
        ["user_id", "created_at"],
        schema="core",
    )
    op.create_index(
        "ix_support_tickets_status_priority",
        "support_tickets",
        ["status", "priority", "last_message_at"],
        schema="core",
    )
    # One open ticket per help-request source (repeating the request joins it).
    op.create_index(
        "uq_support_tickets_source_open",
        "support_tickets",
        ["source", "source_ref"],
        unique=True,
        schema="core",
        # A literal (the TICKET_OPEN statuses) rather than built text, for the SAST scanners.
        postgresql_where=sa.text(
            "source_ref IS NOT NULL AND status IN ('OPEN', 'IN_PROGRESS', 'AWAITING_USER')"
        ),
    )

    op.create_table(
        "support_messages",
        _uuid("id"),
        _str("public_id", 20),
        _uuid("ticket_id"),
        _str("author_type", 8),
        _uuid("author_user_id", nullable=True),
        _str("author_staff_id", 32, nullable=True),
        _text("body"),
        _now("created_at"),
        _pk("support_messages"),
        _uq("support_messages", "public_id"),
        _fk("support_messages", "ticket_id", "core.support_tickets"),
        _fk("support_messages", "author_user_id", "core.users"),
        _ck("support_messages", "author_type", _in("author_type", AUTHOR_TYPES)),
        _ck(
            "support_messages",
            "author",
            "(author_type = 'USER') = (author_user_id IS NOT NULL) "
            "AND (author_type = 'STAFF') = (author_staff_id IS NOT NULL)",
        ),
        _length("support_messages", "body", 4000),
        schema="core",
    )
    op.create_index(
        "ix_support_messages_ticket_id_created_at",
        "support_messages",
        ["ticket_id", "created_at"],
        schema="core",
    )

    op.create_table(
        "support_message_revisions",
        _uuid("id"),
        _uuid("message_id"),
        sa.Column("revision_no", sa.Integer(), nullable=False),
        _text("body"),
        _str("edited_by_staff_id", 32),
        _text("reason"),
        _now("created_at"),
        _pk("support_message_revisions"),
        _uq("support_message_revisions", "message_id", "revision_no"),
        _fk("support_message_revisions", "message_id", "core.support_messages"),
        _ck("support_message_revisions", "revision_no", "revision_no >= 2"),
        _length("support_message_revisions", "body", 4000),
        _length("support_message_revisions", "reason", 2000),
        schema="core",
    )


def _create_attachments() -> None:
    op.create_table(
        "support_attachments",
        _uuid("id"),
        _str("public_id", 20),
        _uuid("upload_id"),
        _uuid("owner_user_id"),
        _uuid("ticket_id", nullable=True),
        _uuid("message_id", nullable=True),
        _uuid("report_id", nullable=True),
        _now("created_at"),
        _pk("support_attachments"),
        _uq("support_attachments", "public_id"),
        _uq("support_attachments", "upload_id"),
        _fk("support_attachments", "upload_id", "core.uploads"),
        _fk("support_attachments", "owner_user_id", "core.users"),
        _fk("support_attachments", "ticket_id", "core.support_tickets"),
        _fk("support_attachments", "message_id", "core.support_messages"),
        _fk("support_attachments", "report_id", "core.content_reports"),
        _ck(
            "support_attachments",
            "one_binding",
            "(message_id IS NOT NULL AND ticket_id IS NOT NULL AND report_id IS NULL) "
            "OR (report_id IS NOT NULL AND message_id IS NULL AND ticket_id IS NULL)",
        ),
        schema="core",
    )
    op.create_index(
        "ix_support_attachments_message_id", "support_attachments", ["message_id"], schema="core"
    )
    op.create_index(
        "ix_support_attachments_report_id", "support_attachments", ["report_id"], schema="core"
    )


# ---- notifications, alerts and broadcasts -----------------------------------------------------
def _create_notifications() -> None:
    op.create_table(
        "notifications",
        _uuid("id"),
        _str("public_id", 20),
        _uuid("user_id"),
        _str("category", 16),
        _str("kind", 16),
        _str("template_code", 40),
        sa.Column("template_version", sa.Integer(), nullable=False),
        _str("title", 120),
        _str("body", 1000),
        _str("target_type", 16, nullable=True),
        _str("target_public_id", 20, nullable=True),
        _str("source_type", 24),
        _str("source_ref", 64),
        sa.Column("push_eligible", sa.Boolean(), nullable=False),
        _ts("read_at"),
        _now("created_at"),
        _pk("notifications"),
        _uq("notifications", "public_id"),
        _uq("notifications", "user_id", "source_type", "source_ref"),
        _fk("notifications", "user_id", "core.users"),
        _ck("notifications", "category", _in("category", NOTIFICATION_CATEGORIES)),
        _ck("notifications", "kind", _in("kind", NOTIFICATION_KINDS)),
        _ck("notifications", "source_type", _in("source_type", NOTIFICATION_SOURCES)),
        _ck("notifications", "template_code", f"template_code ~ '{CODE_FORMAT}'"),
        _ck("notifications", "template_version", "template_version >= 1"),
        _ck(
            "notifications",
            "target",
            f"(target_type IS NULL) = (target_public_id IS NULL) AND (target_type IS NULL OR "
            f"{_in('target_type', TARGET_TYPES)})",
        ),
        # Alerts and announcements are read in the Message Box only, never pushed (§80).
        _ck("notifications", "push_system_only", "NOT push_eligible OR kind = 'SYSTEM'"),
        _length("notifications", "title", 120),
        _length("notifications", "body", 1000),
        schema="core",
    )
    op.create_index(
        "ix_notifications_user_id_created_at",
        "notifications",
        ["user_id", "created_at", "id"],
        schema="core",
    )
    op.create_index(
        "ix_notifications_user_id_unread",
        "notifications",
        ["user_id"],
        schema="core",
        postgresql_where=sa.text("read_at IS NULL"),
    )

    op.create_table(
        "notification_deliveries",
        _uuid("id"),
        _uuid("notification_id"),
        sa.Column("channel", sa.String(8), server_default="PUSH", nullable=False),
        sa.Column("status", sa.String(8), server_default="PENDING", nullable=False),
        _str("provider", 16, nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        _str("last_error_type", 64, nullable=True),
        _now("next_attempt_at"),
        _ts("sent_at"),
        _now("created_at"),
        _now("updated_at"),
        _pk("notification_deliveries"),
        _uq("notification_deliveries", "notification_id", "channel"),
        _fk("notification_deliveries", "notification_id", "core.notifications"),
        _ck("notification_deliveries", "channel", "channel = 'PUSH'"),
        _ck("notification_deliveries", "status", _in("status", DELIVERY_STATUSES)),
        _ck("notification_deliveries", "attempts", "attempts >= 0"),
        _ck("notification_deliveries", "sent_iff", "(status = 'SENT') = (sent_at IS NOT NULL)"),
        schema="ops",
    )
    op.create_index(
        "ix_notification_deliveries_due",
        "notification_deliveries",
        ["next_attempt_at"],
        schema="ops",
        postgresql_where=sa.text("status IN ('PENDING', 'FAILED')"),
    )

    op.create_table(
        "projection_watermarks",
        _str("consumer", 64),
        _ts("starts_at", nullable=False),
        _pk("projection_watermarks", "consumer"),
        schema="ops",
    )

    op.create_table(
        "admin_alerts",
        _uuid("id"),
        _str("public_id", 20),
        _uuid("user_id"),
        _str("template_code", 40),
        sa.Column("template_version", sa.Integer(), nullable=False),
        sa.Column("params", postgresql.JSONB(), nullable=False),
        _str("title", 120),
        _str("body", 1000),
        _str("target_type", 16, nullable=True),
        _str("target_public_id", 20, nullable=True),
        _str("created_by_staff_id", 32),
        _text("reason"),
        _now("created_at"),
        _pk("admin_alerts"),
        _uq("admin_alerts", "public_id"),
        _fk("admin_alerts", "user_id", "core.users"),
        _ck("admin_alerts", "template_code", f"template_code ~ '{CODE_FORMAT}'"),
        _ck(
            "admin_alerts",
            "target",
            f"(target_type IS NULL) = (target_public_id IS NULL) AND (target_type IS NULL OR "
            f"{_in('target_type', TARGET_TYPES)})",
        ),
        _length("admin_alerts", "title", 120),
        _length("admin_alerts", "body", 1000),
        _length("admin_alerts", "reason", 2000),
        schema="core",
    )
    op.create_index("ix_admin_alerts_user_id", "admin_alerts", ["user_id"], schema="core")
    op.create_table(
        "admin_alert_revisions",
        _uuid("id"),
        _uuid("alert_id"),
        sa.Column("revision_no", sa.Integer(), nullable=False),
        sa.Column("template_version", sa.Integer(), nullable=False),
        sa.Column("params", postgresql.JSONB(), nullable=False),
        _str("title", 120),
        _str("body", 1000),
        _str("edited_by_staff_id", 32),
        _text("reason"),
        _now("created_at"),
        _pk("admin_alert_revisions"),
        _uq("admin_alert_revisions", "alert_id", "revision_no"),
        _fk("admin_alert_revisions", "alert_id", "core.admin_alerts"),
        _ck("admin_alert_revisions", "revision_no", "revision_no >= 2"),
        _length("admin_alert_revisions", "title", 120),
        _length("admin_alert_revisions", "body", 1000),
        _length("admin_alert_revisions", "reason", 2000),
        schema="core",
    )

    op.create_table(
        "broadcasts",
        _uuid("id"),
        _str("public_id", 20),
        _str("template_code", 40),
        sa.Column("template_version", sa.Integer(), nullable=False),
        _str("title", 120),
        _str("body", 1000),
        _str("audience", 8),
        sa.Column("recipient_count", sa.Integer(), nullable=False),
        _str("created_by_staff_id", 32),
        _text("reason"),
        _now("created_at"),
        _pk("broadcasts"),
        _uq("broadcasts", "public_id"),
        _ck("broadcasts", "audience", _in("audience", BROADCAST_AUDIENCES)),
        _ck("broadcasts", "template_code", f"template_code ~ '{CODE_FORMAT}'"),
        _ck("broadcasts", "recipient_count", "recipient_count >= 0"),
        _length("broadcasts", "title", 120),
        _length("broadcasts", "body", 1000),
        _length("broadcasts", "reason", 2000),
        schema="core",
    )
    op.create_table(
        "broadcast_recipients",
        _uuid("broadcast_id"),
        _uuid("user_id"),
        _pk("broadcast_recipients", "broadcast_id", "user_id"),
        _fk("broadcast_recipients", "broadcast_id", "core.broadcasts"),
        _fk("broadcast_recipients", "user_id", "core.users"),
        schema="core",
    )


# ---- refunds, holds, obligations, adjustments ----------------------------------------------
def _create_refunds() -> None:
    op.create_table(
        "refund_cases",
        _uuid("id"),
        _str("public_id", 20),
        sa.Column("kind", sa.String(16), server_default="REFUND", nullable=False),
        _uuid("order_id"),
        _uuid("buyer_user_id"),
        _uuid("seller_user_id"),
        _uuid("ticket_id"),
        sa.Column("status", sa.String(24), server_default="INVESTIGATING", nullable=False),
        sa.Column("cap_paise", sa.BigInteger(), nullable=False),
        sa.Column("refund_amount_paise", sa.BigInteger(), nullable=True),
        _str("opened_by", 32),
        _text("opened_reason"),
        _text("decision_reason", nullable=True),
        _str("decided_by", 32, nullable=True),
        _ts("decided_at"),
        _now("created_at"),
        _now("updated_at"),
        _pk("refund_cases"),
        _uq("refund_cases", "public_id"),
        _fk("refund_cases", "order_id", "core.orders"),
        _fk("refund_cases", "buyer_user_id", "core.users"),
        _fk("refund_cases", "seller_user_id", "core.users"),
        _fk("refund_cases", "ticket_id", "core.support_tickets"),
        _ck("refund_cases", "kind", _in("kind", REFUND_KINDS)),
        _ck("refund_cases", "status", _in("status", REFUND_STATUSES)),
        _ck("refund_cases", "cap", "cap_paise > 0"),
        _ck(
            "refund_cases",
            "amount",
            "refund_amount_paise IS NULL OR refund_amount_paise BETWEEN 1 AND cap_paise",
        ),
        _ck(
            "refund_cases",
            "amount_once_instructed",
            "status = 'INVESTIGATING' OR status = 'REJECTED' OR refund_amount_paise IS NOT NULL",
        ),
        _ck(
            "refund_cases",
            "decided_iff",
            "(status IN ('RESOLVED', 'REJECTED')) = (decided_at IS NOT NULL "
            "AND decided_by IS NOT NULL AND decision_reason IS NOT NULL)",
        ),
        _ck("refund_cases", "parties", "buyer_user_id <> seller_user_id"),
        _length("refund_cases", "opened_reason", 2000),
        schema="core",
    )
    op.create_index(
        "uq_refund_cases_order_open",
        "refund_cases",
        ["order_id"],
        unique=True,
        schema="core",
        postgresql_where=sa.text(_in("status", REFUND_OPEN)),
    )
    op.create_index("ix_refund_cases_buyer", "refund_cases", ["buyer_user_id"], schema="core")
    op.create_index("ix_refund_cases_seller", "refund_cases", ["seller_user_id"], schema="core")

    op.create_table(
        "refund_case_events",
        _uuid("id"),
        _uuid("refund_case_id"),
        _str("event_code", 24),
        _str("from_status", 24, nullable=True),
        _str("to_status", 24),
        _str("actor_type", 8),
        _str("actor_id", 64),
        sa.Column(
            "detail", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        _now("created_at"),
        _pk("refund_case_events"),
        _fk("refund_case_events", "refund_case_id", "core.refund_cases"),
        _ck("refund_case_events", "event_code", _in("event_code", REFUND_EVENTS)),
        _ck("refund_case_events", "to_status", _in("to_status", REFUND_STATUSES)),
        _ck("refund_case_events", "actor_type", _in("actor_type", ("USER", "ADMIN"))),
        schema="core",
    )
    op.create_index(
        "ix_refund_case_events_case",
        "refund_case_events",
        ["refund_case_id", "created_at"],
        schema="core",
    )

    op.create_table(
        "seller_holds",
        _uuid("id"),
        _str("public_id", 20),
        _uuid("refund_case_id"),
        _uuid("order_id"),
        _uuid("seller_user_id"),
        _uuid("settlement_id", nullable=True),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(8), server_default="ACTIVE", nullable=False),
        _str("placed_by", 32),
        _text("reason"),
        _str("ended_by", 32, nullable=True),
        _text("end_reason", nullable=True),
        _ts("ended_at"),
        _now("created_at"),
        _pk("seller_holds"),
        _uq("seller_holds", "public_id"),
        _fk("seller_holds", "refund_case_id", "core.refund_cases"),
        _fk("seller_holds", "order_id", "core.orders"),
        _fk("seller_holds", "seller_user_id", "core.users"),
        _fk("seller_holds", "settlement_id", "ledger.settlements"),
        _ck("seller_holds", "amount", "amount_paise > 0"),
        _ck("seller_holds", "status", _in("status", HOLD_STATUSES)),
        _ck(
            "seller_holds",
            "ended_iff",
            "(status = 'ACTIVE') = (ended_at IS NULL) AND (status = 'ACTIVE') = (ended_by IS NULL)",
        ),
        _length("seller_holds", "reason", 2000),
        schema="ledger",
    )
    op.create_index(
        "uq_seller_holds_case_active",
        "seller_holds",
        ["refund_case_id"],
        unique=True,
        schema="ledger",
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )

    op.create_table(
        "refund_evidence",
        _uuid("id"),
        _str("public_id", 20),
        _uuid("refund_case_id"),
        _uuid("order_id"),
        _uuid("submitted_by_user_id"),
        _uuid("upload_id"),
        _str("utr_reference", 40, nullable=True),
        _text("note", nullable=True),
        _now("created_at"),
        _pk("refund_evidence"),
        _uq("refund_evidence", "public_id"),
        _uq("refund_evidence", "upload_id"),
        _fk("refund_evidence", "refund_case_id", "core.refund_cases"),
        _fk("refund_evidence", "order_id", "core.orders"),
        _fk("refund_evidence", "submitted_by_user_id", "core.users"),
        _fk("refund_evidence", "upload_id", "core.uploads"),
        _length("refund_evidence", "note", 1000, nullable=True),
        schema="core",
    )

    op.create_table(
        "refund_obligation_entries",
        _uuid("id"),
        _str("public_id", 20),
        _uuid("user_id"),
        _str("entry_type", 24),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        _uuid("refund_case_id", nullable=True),
        _uuid("reverses_entry_id", nullable=True),
        sa.Column("actor_type", sa.String(8), server_default="ADMIN", nullable=False),
        _str("actor_id", 64),
        _text("reason"),
        _now("created_at"),
        _pk("refund_obligation_entries"),
        _uq("refund_obligation_entries", "public_id"),
        _uq("refund_obligation_entries", "reverses_entry_id"),
        _fk("refund_obligation_entries", "user_id", "core.users"),
        _fk("refund_obligation_entries", "refund_case_id", "core.refund_cases"),
        _fk("refund_obligation_entries", "reverses_entry_id", "ledger.refund_obligation_entries"),
        _ck("refund_obligation_entries", "entry_type", _in("entry_type", OBLIGATION_TYPES)),
        _ck(
            "refund_obligation_entries",
            "sign",
            "(entry_type = 'REFUND_OBLIGATION' AND amount_paise < 0 AND refund_case_id IS NOT NULL)"
            " OR (entry_type IN ('SETTLEMENT', 'REVERSAL') AND amount_paise > 0)",
        ),
        _ck("refund_obligation_entries", "admin_only", "actor_type = 'ADMIN'"),
        _length("refund_obligation_entries", "reason", 2000),
        schema="ledger",
    )
    op.create_index(
        "uq_refund_obligation_entries_case",
        "refund_obligation_entries",
        ["refund_case_id"],
        unique=True,
        schema="ledger",
        postgresql_where=sa.text("entry_type = 'REFUND_OBLIGATION'"),
    )
    op.create_index(
        "ix_refund_obligation_entries_user",
        "refund_obligation_entries",
        ["user_id", "created_at"],
        schema="ledger",
    )

    op.create_table(
        "adjustments",
        _uuid("id"),
        _str("public_id", 20),
        _uuid("user_id"),
        _str("adjustment_type", 32),
        sa.Column("amount_paise", sa.BigInteger(), nullable=True),
        sa.Column("kind", sa.String(16), server_default="DELTA", nullable=False),
        _uuid("refund_case_id", nullable=True),
        _str("case_ref", 20),
        _uuid("order_id", nullable=True),
        _str("target_table", 64, nullable=True),
        _uuid("target_ref", nullable=True),
        sa.Column("old_derived", postgresql.JSONB(), nullable=False),
        sa.Column("new_derived", postgresql.JSONB(), nullable=False),
        _text("reason"),
        _str("staff_id", 32),
        _now("created_at"),
        _pk("adjustments"),
        _uq("adjustments", "public_id"),
        _fk("adjustments", "user_id", "core.users"),
        _fk("adjustments", "refund_case_id", "core.refund_cases"),
        _fk("adjustments", "order_id", "core.orders"),
        _ck("adjustments", "adjustment_type", _in("adjustment_type", ADJUSTMENT_TYPES)),
        _ck("adjustments", "kind", _in("kind", ("DELTA", "SET_TO_TARGET"))),
        _ck(
            "adjustments",
            "amount",
            "(adjustment_type = 'LICENCE_REVOCATION') = (amount_paise IS NULL) "
            "AND (amount_paise IS NULL OR amount_paise <> 0)",
        ),
        _ck("adjustments", "case_ref", "case_ref ~ '^[A-Z]{2,5}-[0-9A-Z]{12}$'"),
        _length("adjustments", "reason", 2000),
        schema="ledger",
    )
    # One reversal of each kind per party and refund case (a replay adds nothing).
    op.create_index(
        "uq_adjustments_refund_reversal",
        "adjustments",
        ["refund_case_id", "adjustment_type", "user_id"],
        unique=True,
        schema="ledger",
        postgresql_where=sa.text("refund_case_id IS NOT NULL"),
    )
    op.create_index(
        "ix_adjustments_user_id", "adjustments", ["user_id", "created_at"], schema="ledger"
    )


# ---- reviews ---------------------------------------------------------------------------------
def _create_reviews() -> None:
    op.create_table(
        "product_reviews",
        _uuid("id"),
        _str("public_id", 20),
        _uuid("product_id"),
        _uuid("order_id"),
        _uuid("listing_id"),
        _uuid("reviewer_user_id"),
        _uuid("seller_user_id"),
        sa.Column("rating", sa.SmallInteger(), nullable=False),
        _text("body", nullable=True),
        sa.Column("status", sa.String(8), server_default="VISIBLE", nullable=False),
        _str("moderation_reason_code", 24, nullable=True),
        _str("moderated_by", 32, nullable=True),
        _ts("moderated_at"),
        _now("created_at"),
        _now("updated_at"),
        _pk("product_reviews"),
        _uq("product_reviews", "public_id"),
        _uq("product_reviews", "order_id"),
        _uq("product_reviews", "product_id", "reviewer_user_id"),
        _fk("product_reviews", "product_id", "core.products"),
        _fk("product_reviews", "order_id", "core.orders"),
        _fk("product_reviews", "listing_id", "core.listings"),
        _fk("product_reviews", "reviewer_user_id", "core.users"),
        _fk("product_reviews", "seller_user_id", "core.users"),
        _ck("product_reviews", "rating", "rating BETWEEN 1 AND 5"),
        _ck("product_reviews", "status", _in("status", REVIEW_STATUSES)),
        _ck("product_reviews", "not_self", "reviewer_user_id <> seller_user_id"),
        _ck(
            "product_reviews",
            "hidden_iff",
            "(status = 'HIDDEN') = (moderation_reason_code IS NOT NULL)",
        ),
        _ck(
            "product_reviews",
            "reason_code",
            f"moderation_reason_code IS NULL OR "
            f"{_in('moderation_reason_code', REVIEW_HIDE_REASONS)}",
        ),
        _length("product_reviews", "body", 2000, nullable=True),
        schema="core",
    )
    op.create_index(
        "ix_product_reviews_product_visible",
        "product_reviews",
        ["product_id", "created_at"],
        schema="core",
        postgresql_where=sa.text("status = 'VISIBLE'"),
    )
    op.create_table(
        "review_moderation_events",
        _uuid("id"),
        _uuid("review_id"),
        _str("action", 8),
        _str("reason_code", 24, nullable=True),
        _text("reason"),
        _str("staff_id", 32),
        _now("created_at"),
        _pk("review_moderation_events"),
        _fk("review_moderation_events", "review_id", "core.product_reviews"),
        _ck("review_moderation_events", "action", _in("action", ("HIDE", "UNHIDE"))),
        _ck(
            "review_moderation_events",
            "reason_code",
            f"(action = 'HIDE') = (reason_code IS NOT NULL) AND (reason_code IS NULL OR "
            f"{_in('reason_code', REVIEW_HIDE_REASONS)})",
        ),
        _length("review_moderation_events", "reason", 2000),
        schema="core",
    )


# ---- guards ----------------------------------------------------------------------------------
# A ticket's owner, category and origin never change; the status follows the lifecycle, and a
# closed ticket never reopens (a new ticket is opened instead).
GUARD_TICKET = """
CREATE FUNCTION core.guard_support_ticket() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'OPEN' OR NEW.closed_at IS NOT NULL THEN
            RAISE EXCEPTION 'a ticket starts OPEN' USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id OR NEW.public_id <> OLD.public_id OR NEW.user_id <> OLD.user_id
       OR NEW.category <> OLD.category OR NEW.subject <> OLD.subject
       OR NEW.source <> OLD.source OR NEW.source_ref IS DISTINCT FROM OLD.source_ref
       OR NEW.related_order_id IS DISTINCT FROM OLD.related_order_id
       OR NEW.related_product_id IS DISTINCT FROM OLD.related_product_id
       OR NEW.related_case_ref IS DISTINCT FROM OLD.related_case_ref
       OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'a ticket''s owner, category and origin never change'
            USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.status = 'CLOSED' THEN
        RAISE EXCEPTION 'a closed ticket never changes' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
        (OLD.status IN ('OPEN', 'IN_PROGRESS', 'AWAITING_USER')
            AND NEW.status IN ('OPEN', 'IN_PROGRESS', 'AWAITING_USER', 'RESOLVED', 'CLOSED'))
        OR (OLD.status = 'RESOLVED' AND NEW.status IN ('OPEN', 'CLOSED'))
    ) THEN
        RAISE EXCEPTION 'a ticket cannot move from % to %', OLD.status, NEW.status
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_MESSAGE = """
CREATE FUNCTION core.guard_support_message() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_ticket core.support_tickets%ROWTYPE;
BEGIN
    SELECT * INTO v_ticket FROM core.support_tickets WHERE id = NEW.ticket_id;
    IF v_ticket.status = 'CLOSED' THEN
        RAISE EXCEPTION 'a closed ticket takes no messages' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.author_type = 'USER' AND NEW.author_user_id <> v_ticket.user_id THEN
        RAISE EXCEPTION 'only the ticket''s owner writes as the user'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

# Owner D-078 (D-010): only a staff reply is revised; each revision is the next number.
GUARD_REVISION = """
CREATE FUNCTION core.guard_message_revision() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_author text;
    v_last integer;
BEGIN
    SELECT author_type INTO v_author FROM core.support_messages WHERE id = NEW.message_id;
    IF v_author IS DISTINCT FROM 'STAFF' THEN
        RAISE EXCEPTION 'only a staff reply has revisions' USING ERRCODE = 'check_violation';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('support_message:' || NEW.message_id, 0));
    SELECT COALESCE(max(revision_no), 1) INTO v_last
    FROM core.support_message_revisions WHERE message_id = NEW.message_id;
    IF NEW.revision_no <> v_last + 1 THEN
        RAISE EXCEPTION 'a revision is the next number' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

# Owner D-078: an attachment is the uploader's own support upload, bound once, at most five per
# message or report, and only by the message's author or the report's reporter.
GUARD_ATTACHMENT = """
CREATE FUNCTION core.guard_support_attachment() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_count integer;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM core.uploads WHERE id = NEW.upload_id
                   AND user_id = NEW.owner_user_id AND purpose = 'SUPPORT_ATTACHMENT') THEN
        RAISE EXCEPTION 'an attachment is the owner''s own support upload'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.message_id IS NOT NULL THEN
        IF NOT EXISTS (SELECT 1 FROM core.support_messages WHERE id = NEW.message_id
                       AND ticket_id = NEW.ticket_id AND author_user_id = NEW.owner_user_id) THEN
            RAISE EXCEPTION 'an attachment belongs to its author''s message'
                USING ERRCODE = 'check_violation';
        END IF;
        PERFORM pg_advisory_xact_lock(hashtextextended('support_message:' || NEW.message_id, 0));
        SELECT count(*) INTO v_count FROM core.support_attachments
        WHERE message_id = NEW.message_id;
    ELSE
        IF NOT EXISTS (SELECT 1 FROM core.content_reports WHERE id = NEW.report_id
                       AND reporter_user_id = NEW.owner_user_id) THEN
            RAISE EXCEPTION 'an attachment belongs to its reporter''s report'
                USING ERRCODE = 'check_violation';
        END IF;
        PERFORM pg_advisory_xact_lock(hashtextextended('content_report:' || NEW.report_id, 0));
        SELECT count(*) INTO v_count FROM core.support_attachments
        WHERE report_id = NEW.report_id;
    END IF;
    IF v_count >= 5 THEN
        RAISE EXCEPTION 'at most 5 attachments' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_NOTIFICATION = """
CREATE FUNCTION core.guard_notification() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.id, NEW.public_id, NEW.user_id, NEW.category, NEW.kind, NEW.template_code,
        NEW.template_version, NEW.title, NEW.body, NEW.target_type, NEW.target_public_id,
        NEW.source_type, NEW.source_ref, NEW.push_eligible, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.public_id, OLD.user_id, OLD.category, OLD.kind, OLD.template_code,
        OLD.template_version, OLD.title, OLD.body, OLD.target_type, OLD.target_public_id,
        OLD.source_type, OLD.source_ref, OLD.push_eligible, OLD.created_at)
       OR OLD.read_at IS NOT NULL OR NEW.read_at IS NULL THEN
        RAISE EXCEPTION 'a notification is only marked read, once'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_DELIVERY = """
CREATE FUNCTION ops.guard_notification_delivery() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'PENDING' OR NEW.attempts <> 0 THEN
            RAISE EXCEPTION 'a delivery starts PENDING' USING ERRCODE = 'check_violation';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM core.notifications
                       WHERE id = NEW.notification_id AND push_eligible) THEN
            RAISE EXCEPTION 'only a pushable notification is pushed'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id OR NEW.notification_id <> OLD.notification_id
       OR NEW.channel <> OLD.channel OR NEW.created_at <> OLD.created_at
       OR OLD.status IN ('SENT', 'DEAD') OR NEW.attempts < OLD.attempts
       OR NEW.status = 'PENDING' THEN
        RAISE EXCEPTION 'a delivery is sent once and never changes afterwards'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_ALERT_REVISION = """
CREATE FUNCTION core.guard_alert_revision() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_last integer;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('admin_alert:' || NEW.alert_id, 0));
    SELECT COALESCE(max(revision_no), 1) INTO v_last
    FROM core.admin_alert_revisions WHERE alert_id = NEW.alert_id;
    IF NEW.revision_no <> v_last + 1 THEN
        RAISE EXCEPTION 'a revision is the next number' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_REFUND_CASE = """
CREATE FUNCTION core.guard_refund_case() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'INVESTIGATING' THEN
            RAISE EXCEPTION 'a refund case starts INVESTIGATING'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM core.orders WHERE id = NEW.order_id
                       AND buyer_user_id = NEW.buyer_user_id
                       AND seller_user_id = NEW.seller_user_id) THEN
            RAISE EXCEPTION 'a refund case names its order''s parties'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM core.support_tickets WHERE id = NEW.ticket_id
                       AND user_id = NEW.buyer_user_id) THEN
            RAISE EXCEPTION 'a refund case starts from the buyer''s support ticket'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.id, NEW.public_id, NEW.kind, NEW.order_id, NEW.buyer_user_id, NEW.seller_user_id,
        NEW.ticket_id, NEW.cap_paise, NEW.opened_by, NEW.opened_reason, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.public_id, OLD.kind, OLD.order_id, OLD.buyer_user_id, OLD.seller_user_id,
        OLD.ticket_id, OLD.cap_paise, OLD.opened_by, OLD.opened_reason, OLD.created_at) THEN
        RAISE EXCEPTION 'a refund case''s order and parties never change'
            USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.status IN ('RESOLVED', 'REJECTED') THEN
        RAISE EXCEPTION 'a closed refund case never changes' USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.refund_amount_paise IS NOT NULL
       AND NEW.refund_amount_paise IS DISTINCT FROM OLD.refund_amount_paise THEN
        RAISE EXCEPTION 'the instructed refund amount never changes'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
        (OLD.status = 'INVESTIGATING' AND NEW.status IN ('AWAITING_SELLER_REFUND', 'REJECTED'))
        OR (OLD.status = 'AWAITING_SELLER_REFUND'
            AND NEW.status IN ('REFUND_VERIFIED', 'SELLER_DEFAULTED', 'REJECTED'))
        OR (OLD.status IN ('REFUND_VERIFIED', 'SELLER_DEFAULTED') AND NEW.status = 'RESOLVED')
    ) THEN
        RAISE EXCEPTION 'a refund case cannot move from % to %', OLD.status, NEW.status
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_HOLD = """
CREATE FUNCTION ledger.guard_seller_hold() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'ACTIVE' OR NOT EXISTS (
            SELECT 1 FROM core.refund_cases WHERE id = NEW.refund_case_id
            AND order_id = NEW.order_id AND seller_user_id = NEW.seller_user_id
            AND NEW.amount_paise <= cap_paise) THEN
            RAISE EXCEPTION 'a hold is placed on the case''s seller, within the case''s cap'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.id, NEW.public_id, NEW.refund_case_id, NEW.order_id, NEW.seller_user_id,
        NEW.settlement_id, NEW.amount_paise, NEW.placed_by, NEW.reason, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.public_id, OLD.refund_case_id, OLD.order_id, OLD.seller_user_id,
        OLD.settlement_id, OLD.amount_paise, OLD.placed_by, OLD.reason, OLD.created_at)
       OR OLD.status <> 'ACTIVE' OR NEW.status = 'ACTIVE' THEN
        RAISE EXCEPTION 'a hold is only ever ended, once' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_REFUND_EVIDENCE = """
CREATE FUNCTION core.guard_refund_evidence() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM core.refund_cases WHERE id = NEW.refund_case_id
                   AND order_id = NEW.order_id AND seller_user_id = NEW.submitted_by_user_id
                   AND status = 'AWAITING_SELLER_REFUND') THEN
        RAISE EXCEPTION 'refund evidence comes from the instructed seller'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM core.uploads WHERE id = NEW.upload_id
                   AND user_id = NEW.submitted_by_user_id AND order_id = NEW.order_id
                   AND purpose = 'REFUND_EVIDENCE') THEN
        RAISE EXCEPTION 'refund evidence is the seller''s own refund upload'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

# Owner D-078: a seller who does not refund owes the instructed amount on this separate ledger;
# the balance may be negative; a settlement never makes it a credit; a reversal exactly undoes
# one obligation.
GUARD_OBLIGATION = """
CREATE FUNCTION ledger.guard_refund_obligation() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_balance bigint;
    v_reversed ledger.refund_obligation_entries%ROWTYPE;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('refund_obligation:' || NEW.user_id, 0));
    SELECT COALESCE(sum(amount_paise), 0) INTO v_balance
    FROM ledger.refund_obligation_entries WHERE user_id = NEW.user_id;
    IF NEW.entry_type = 'REFUND_OBLIGATION' THEN
        IF NEW.reverses_entry_id IS NOT NULL OR NOT EXISTS (
            SELECT 1 FROM core.refund_cases WHERE id = NEW.refund_case_id
            AND seller_user_id = NEW.user_id AND status = 'AWAITING_SELLER_REFUND'
            AND refund_amount_paise = -NEW.amount_paise) THEN
            RAISE EXCEPTION 'an obligation is the instructed refund of the case''s seller'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.entry_type = 'SETTLEMENT' THEN
        IF NEW.reverses_entry_id IS NOT NULL OR v_balance + NEW.amount_paise > 0 THEN
            RAISE EXCEPTION 'a settlement covers at most the outstanding obligation'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSE
        SELECT * INTO v_reversed FROM ledger.refund_obligation_entries
        WHERE id = NEW.reverses_entry_id;
        IF NOT FOUND OR v_reversed.entry_type <> 'REFUND_OBLIGATION'
           OR v_reversed.user_id <> NEW.user_id
           OR NEW.amount_paise <> -v_reversed.amount_paise
           OR v_balance + NEW.amount_paise > 0 THEN
            RAISE EXCEPTION 'a reversal exactly undoes one outstanding obligation'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

# PDF §74: only the buyer of a completed purchase reviews, never the product's creator or the
# order's seller; the content never changes, moderation only hides and unhides it.
GUARD_REVIEW = """
CREATE FUNCTION core.guard_product_review() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'VISIBLE' OR NOT EXISTS (
            SELECT 1 FROM core.orders o WHERE o.id = NEW.order_id AND o.status = 'COMPLETED'
            AND o.buyer_user_id = NEW.reviewer_user_id AND o.seller_user_id = NEW.seller_user_id
            AND o.product_id = NEW.product_id AND o.listing_id = NEW.listing_id) THEN
            RAISE EXCEPTION 'a review needs the reviewer''s completed purchase'
                USING ERRCODE = 'check_violation';
        END IF;
        IF EXISTS (SELECT 1 FROM core.products WHERE id = NEW.product_id
                   AND creator_user_id = NEW.reviewer_user_id) THEN
            RAISE EXCEPTION 'a creator does not review their own product'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.id, NEW.public_id, NEW.product_id, NEW.order_id, NEW.listing_id,
        NEW.reviewer_user_id, NEW.seller_user_id, NEW.rating, NEW.body, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.public_id, OLD.product_id, OLD.order_id, OLD.listing_id,
        OLD.reviewer_user_id, OLD.seller_user_id, OLD.rating, OLD.body, OLD.created_at) THEN
        RAISE EXCEPTION 'a review''s content never changes' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

TRIGGERS = (
    ("core.support_tickets", "guard", "BEFORE INSERT OR UPDATE", "core.guard_support_ticket()"),
    ("core.support_messages", "guard", "BEFORE INSERT", "core.guard_support_message()"),
    (
        "core.support_message_revisions",
        "guard",
        "BEFORE INSERT",
        "core.guard_message_revision()",
    ),
    ("core.support_attachments", "guard", "BEFORE INSERT", "core.guard_support_attachment()"),
    ("core.notifications", "guard", "BEFORE UPDATE", "core.guard_notification()"),
    (
        "ops.notification_deliveries",
        "guard",
        "BEFORE INSERT OR UPDATE",
        "ops.guard_notification_delivery()",
    ),
    ("core.admin_alert_revisions", "guard", "BEFORE INSERT", "core.guard_alert_revision()"),
    ("core.refund_cases", "guard", "BEFORE INSERT OR UPDATE", "core.guard_refund_case()"),
    ("ledger.seller_holds", "guard", "BEFORE INSERT OR UPDATE", "ledger.guard_seller_hold()"),
    ("core.refund_evidence", "guard", "BEFORE INSERT", "core.guard_refund_evidence()"),
    (
        "ledger.refund_obligation_entries",
        "guard",
        "BEFORE INSERT",
        "ledger.guard_refund_obligation()",
    ),
    ("core.product_reviews", "guard", "BEFORE INSERT OR UPDATE", "core.guard_product_review()"),
)


def _create_guards() -> None:
    for statement in (
        GUARD_TICKET,
        GUARD_MESSAGE,
        GUARD_REVISION,
        GUARD_ATTACHMENT,
        GUARD_NOTIFICATION,
        GUARD_DELIVERY,
        GUARD_ALERT_REVISION,
        GUARD_REFUND_CASE,
        GUARD_HOLD,
        GUARD_REFUND_EVIDENCE,
        GUARD_OBLIGATION,
        GUARD_REVIEW,
    ):
        op.execute(statement)
    for table, suffix, timing, function in TRIGGERS:
        short = table.replace(".", "_")
        op.execute(
            f"CREATE TRIGGER trg_{short}_{suffix} {timing} ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {function}"
        )
    for function in FUNCTIONS:
        op.execute(owned_by_migrator("FUNCTION", function))
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
    for table in APPEND_ONLY:
        for statement in append_only_guard(table):
            op.execute(statement)
    for table in NO_DELETE:
        short = table.replace(".", "_")
        op.execute(
            f"CREATE TRIGGER trg_{short}_no_delete BEFORE DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION ops.forbid_mutation()"
        )
        op.execute(
            f"CREATE TRIGGER trg_{short}_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION ops.forbid_mutation()"
        )
    op.execute(
        balance_view(
            "ledger.refund_obligation_balances",
            "ledger.refund_obligation_entries",
            group_by="user_id",
            amount_column="amount_paise",
        )
    )
    for view in VIEWS:
        op.execute(owned_by_migrator("VIEW", view))
        op.execute(f"REVOKE ALL ON {view} FROM PUBLIC")
        op.execute(f"GRANT SELECT ON {view} TO {APP}, {ADMIN}, {READONLY}")


# ---- grants ----------------------------------------------------------------------------------
def _grant(privileges: str, table: str, *grantees: str) -> None:
    op.execute(f"GRANT {privileges} ON {table} TO {', '.join(grantees)}")


def _grants() -> None:
    for table in TABLES:
        op.execute(owned_by_migrator("TABLE", table))
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
        _grant("SELECT", table, APP, ADMIN)
        _grant("SELECT", table, READONLY)
    # ---- consumer API: tickets, messages, attachments, the inbox, reviews, refund evidence --
    for table in (
        "core.support_tickets",
        "core.support_messages",
        "core.support_attachments",
        "core.product_reviews",
        "core.refund_evidence",
        "core.refund_case_events",
    ):
        _grant("INSERT", table, APP)
    # A user's own message after a staff request moves the ticket back to OPEN.
    _grant("UPDATE (status, last_message_at, updated_at)", "core.support_tickets", APP)
    _grant("UPDATE (read_at)", "core.notifications", APP)
    # ---- admin role: staff use cases, the notifier and the push deliveries ------------------
    for table in (
        "core.support_tickets",
        "core.support_messages",
        "core.support_message_revisions",
        "core.notifications",
        "ops.notification_deliveries",
        "core.admin_alerts",
        "core.admin_alert_revisions",
        "core.broadcasts",
        "core.broadcast_recipients",
        "core.refund_cases",
        "core.refund_case_events",
        "ledger.seller_holds",
        "ledger.refund_obligation_entries",
        "ledger.adjustments",
        "core.review_moderation_events",
    ):
        _grant("INSERT", table, ADMIN)
    _grant(
        "UPDATE (status, priority, assigned_staff_id, last_message_at, updated_at, closed_at)",
        "core.support_tickets",
        ADMIN,
    )
    _grant(
        "UPDATE (status, provider, attempts, last_error_type, next_attempt_at, sent_at, "
        "updated_at)",
        "ops.notification_deliveries",
        ADMIN,
    )
    _grant(
        "UPDATE (status, refund_amount_paise, decision_reason, decided_by, decided_at, updated_at)",
        "core.refund_cases",
        ADMIN,
    )
    _grant("UPDATE (status, ended_by, end_reason, ended_at)", "ledger.seller_holds", ADMIN)
    _grant(
        "UPDATE (status, moderation_reason_code, moderated_by, moderated_at, updated_at)",
        "core.product_reviews",
        ADMIN,
    )
    # The notifier reads the outbox and records what it projected (at least once, once).
    _grant(
        "SELECT, INSERT, UPDATE (status, attempts, lease_token, lease_expires_at, "
        "last_error_type, updated_at, completed_at)",
        "ops.event_consumptions",
        ADMIN,
    )
    # ---- media-processor: the targets of the two new evidence purposes ----------------------
    _grant("SELECT (id, upload_id)", "core.support_attachments", MEDIA)
    _grant("SELECT (id, upload_id)", "core.refund_evidence", MEDIA)


def _seed() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "INSERT INTO ops.projection_watermarks (consumer, starts_at) VALUES ('notifier', now())"
        )
    )
    # uploads.rules version 2: only when version 1 is the migration's own seed (never over a
    # version an operator published).
    latest = bind.execute(
        sa.text("SELECT max(version) FROM core.policy_versions WHERE policy_key = 'uploads.rules'")
    ).scalar()
    if latest == 1:
        _publish(
            bind,
            "uploads.rules",
            2,
            UPLOAD_RULES_V2,
            "V1 allowlist plus support attachments: images and SVG 8 MiB, PDF 15 MiB, MP4/MKV "
            "50 MiB, MP3 100 MiB (owner D-078)",
        )


def _publish(bind: sa.Connection, key: str, version: int, params: object, reason: str) -> None:
    bind.execute(
        sa.text(
            "INSERT INTO core.policy_versions (policy_key, version, params, effective_from, "
            "approved_by, reason) VALUES (:key, :version, CAST(:params AS jsonb), now(), :actor, "
            ":reason)"
        ),
        {
            "key": key,
            "version": version,
            "params": json.dumps(params, sort_keys=True),
            "actor": SEED_ACTOR,
            "reason": reason,
        },
    )
    bind.execute(
        sa.text(
            "INSERT INTO audit.audit_logs (actor_type, actor_id, action, resource_type, "
            "resource_id, after_snapshot, reason) VALUES ('SYSTEM', :actor, "
            "'policy.publish', 'policy', :key, CAST(:after AS jsonb), :reason)"
        ),
        {
            "actor": SEED_ACTOR,
            "key": key,
            "after": json.dumps({"version": version, "params": params}, sort_keys=True),
            "reason": reason,
        },
    )


def upgrade() -> None:
    _alter_uploads()
    _create_support()
    _create_attachments()
    _create_notifications()
    _create_refunds()
    _create_reviews()
    _create_guards()
    _grants()
    _seed()


def downgrade() -> None:
    op.execute(f"REVOKE ALL ON ops.event_consumptions FROM {ADMIN}")
    for view in reversed(VIEWS):
        op.execute(f"DROP VIEW IF EXISTS {view}")
    for qualified in reversed(TABLES):
        schema, name = qualified.split(".")
        op.drop_table(name, schema=schema)
    for function in reversed(FUNCTIONS):
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    table = "evidence_files"
    op.drop_constraint(op.f(f"ck_{table}_purpose"), table, schema="core", type_="check")
    op.create_check_constraint(
        op.f(f"ck_{table}_purpose"), table, _in("purpose", EVIDENCE_PURPOSES_0008), schema="core"
    )
    op.drop_constraint(op.f("ck_uploads_purpose_target"), "uploads", schema="core", type_="check")
    op.create_check_constraint(
        op.f("ck_uploads_purpose_target"), "uploads", PURPOSE_TARGET_0008, schema="core"
    )
    op.drop_constraint(op.f("ck_uploads_purpose"), "uploads", schema="core", type_="check")
    op.create_check_constraint(
        op.f("ck_uploads_purpose"), "uploads", _in("purpose", UPLOAD_PURPOSES_0008), schema="core"
    )
    # The seeded policies and their audit rows stay: both are append-only.
