"""Orders, manual payment, evidence, verification, finalization records, rewards, settlements,
seller-evidence timers and anti-collusion signals (PDF §0A, §9, §13–§18, §21A, §40–§42, §56,
§57, §88, §89; owner decisions D-055 to D-062).

Tables (``core`` unless noted):

* ``payout_destinations`` (no approval system, D-062 item 2; bank data encrypted),
  ``listing_payment_destinations`` and the append-only ``destination_health_events``
  (3 distinct buyers within 1 hour pause a destination, D-062 item 3).
* ``orders`` (the D-055 state machine), ``order_status_history``, ``order_cancellations`` and
  the immutable ``manual_payment_instructions`` snapshot (one per order, §13, §88).
* ``evidence_files``, ``evidence_ocr_results`` and ``evidence_integrity_results`` (written by
  the media-processor only), ``payment_evidence_submissions`` (typed fields, versioned),
  ``seller_payment_statements`` ("payment not received" is a signal, D-059 item e).
* ``transaction_verification_records``, ``payment_verification_events``,
  ``payment_review_cases`` and ``review_case_evidence`` (D-058, D-060).
* ``payments``, ``owned_items``, ``reward_overrides``, ``ledger.reward_ledger``,
  ``ledger.settlements`` and ``ledger.settlement_events`` (D-037, D-057, D-061, D-062 item 1).
* ``ledger.behaviour_events`` and ``admin_intervention_cases`` (seller timers, D-056; floor 4,
  D-062 item 5) and ``fraud_signals`` (anti-collusion, D-060).

Changes to earlier tables: ``core.uploads`` gains ``order_id`` and the ``PAYMENT_QR`` purpose
(``product_id`` becomes optional for payment uploads), and the P5 columns that name an order
get their foreign keys to ``core.orders`` as P5 promised.

Database guards (defence in depth behind the use cases, for every role including the owner):

* orders are inserted as ``AWAITING_BUYER_EVIDENCE`` and move only along the D-055 transition
  table; the consumer API role may only cancel a waiting order and mark evidence submitted;
  ``COMPLETED`` needs the verified ``payments`` row; order facts never change;
* settlements start ``PENDING_BUYER_EVIDENCE``, never change their amounts, never leave
  ``FROZEN`` except by verification or ending the order (D-061), and complete only after
  ``VERIFIED``;
* destinations: at most 5 non-removed per seller, payment fields immutable, ``REMOVED`` final;
* evidence submissions: typed fields immutable (a correction is a new version, §16 step 9).

Seeds (each with an audit row; skipped if a version exists): the owner's values
(``orders.manual_payment`` 29-minute lock, D-056; ``payments.destination_health`` 3 buyers in
1 hour, D-062; ``behaviour.rules`` floor 4, D-062; ``marketplace.fee`` ₹0, D-057), the PDF's
values (``orders.seller_evidence_timeouts`` 12 h / 48 h / +24 h and -2, §17; the cancellation
limit, §17; ``rewards.config`` 6.2% + ₹5 with the seller's ₹5, §9, D-053, D-062) and
engineering defaults for the matcher and the fraud signals (``verification.matching``,
``fraud.signals``; any signal only routes an order to staff review).

Revision ID: 0008_orders_payments
Revises: 0007_listings_and_capacity
Create Date: 2026-09-27
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from strading.db import roles
from strading.db.sql_helpers import append_only_guard, balance_view, owned_by_migrator

revision: str = "0008_orders_payments"
down_revision: str | None = "0007_listings_and_capacity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP, ADMIN, READONLY, MEDIA = roles.APP, roles.ADMIN, roles.READONLY, roles.MEDIA

ROUTES = ("BANK", "UPI", "QR")
DESTINATION_STATUSES = ("ACTIVE", "UNAVAILABLE", "REMOVED")
HEALTH_EVENTS = ("NOT_WORKING_REPORTED", "PAUSED", "REACTIVATED")
ORDER_STATUSES = (
    "AWAITING_BUYER_EVIDENCE",
    "AWAITING_SELLER_EVIDENCE",
    "VERIFYING",
    "UNDER_REVIEW",
    "COMPLETED",
    "REJECTED",
    "EXPIRED",
    "CANCELLED",
    "FROZEN",
)
OPEN_ORDER_STATUSES = (
    "AWAITING_BUYER_EVIDENCE",
    "AWAITING_SELLER_EVIDENCE",
    "VERIFYING",
    "UNDER_REVIEW",
    "FROZEN",
)
FREEZABLE_FROM = OPEN_ORDER_STATUSES[:4]
HISTORY_STATUSES = (*ORDER_STATUSES, "VERIFIED")  # VERIFIED only in the history (D-055)
EVIDENCE_STATES = ("NONE", "SUBMITTED", "ACCEPTED", "REJECTED")
LISTING_TYPES = ("ORIGINAL", "RESALE")
ACTOR_TYPES = ("USER", "ADMIN", "SYSTEM")
BUYER_CANCEL_REASONS = ("DESTINATION_NOT_WORKING", "CHANGED_MIND", "OTHER")
CANCEL_REASONS = (*BUYER_CANCEL_REASONS, "SELLER_EVIDENCE_MISSING", "STAFF_DECISION")
EVIDENCE_PURPOSES = ("PAYMENT_EVIDENCE", "ADDITIONAL_EVIDENCE", "PAYMENT_QR")
UPLOAD_PURPOSES = ("PRODUCT_FILE", "RIGHTS_EVIDENCE", *EVIDENCE_PURPOSES)
FILE_STATUSES = ("CLEAN", "REJECTED", "FAILED")
SCAN_STATUSES = ("CLEAN", "INFECTED", "ERROR", "NOT_SCANNED")
REJECTION_REASONS = (
    "TYPE_NOT_ALLOWED",
    "TYPE_MISMATCH",
    "SIZE_EXCEEDED",
    "EXECUTABLE_CONTENT",
    "POLYGLOT",
    "CORRUPT",
    "ARCHIVE_UNSAFE",
    "MALWARE_DETECTED",
    "PROCESSING_FAILED",
)
PARTIES = ("BUYER", "SELLER")
SUBMISSION_STATUSES = ("SUBMITTED", "ACCEPTED", "REJECTED", "SUPERSEDED")
OCR_STATUSES = ("READ", "PARTIAL", "UNREADABLE", "FAILED")
INTEGRITY_STATUSES = ("CLEAN", "SUSPICIOUS", "INCONCLUSIVE", "FAILED")
STATEMENTS = ("PAYMENT_NOT_RECEIVED",)
ADAPTERS = ("EVIDENCE_MATCH", "MANUAL_REVIEW")
VERIFICATION_RESULTS = (
    "MATCHED",
    "MISMATCHED",
    "INCONCLUSIVE",
    "UNDER_REVIEW",
    "REJECTED",
    "VERIFIED",
)
REVIEW_STATUSES = (
    "OPEN",
    "AWAITING_EVIDENCE",
    "RESOLVED_VERIFIED",
    "RESOLVED_REJECTED",
    "CLOSED_CANCELLED",
)
VERIFIED_BY = ("SYSTEM_MATCH", "STAFF")
ACCESS_STATUSES = ("ACTIVE", "REVOKED", "SUSPENDED", "TRANSFERRED")
REWARD_SOURCES = ("ORDER_PURCHASE", "SELLER_EVIDENCE", "ADJUSTMENT", "REVERSAL")
REWARD_ENTRY_TYPES = ("PURCHASE_REWARD", "SELLER_EVIDENCE_REWARD", "ADJUSTMENT", "REVERSAL")
REWARD_STATUSES = ("CONFIRMED", "PENDING")
SETTLEMENT_STATUSES = (
    "PENDING_BUYER_EVIDENCE",
    "PENDING_SELLER_EVIDENCE",
    "VERIFYING",
    "VERIFIED",
    "REJECTED",
    "UNDER_REVIEW",
    "FROZEN",
    "COMPLETED",
    "REVERSED",
)
INTERVENTION_STATUSES = ("OPEN", "DECIDED")
INTERVENTION_DECISIONS = (
    "WARN",
    "FREEZE_TRANSACTIONS",
    "FREEZE_ACCOUNT",
    "BLOCK",
    "PERMANENT_RESTRICTION",
    "NO_ACTION",
)
SEVERITIES = ("LOW", "MEDIUM", "HIGH")
CODE_FORMAT = "^[A-Z][A-Z0-9_]{2,39}$"

TABLES = (
    "core.payout_destinations",
    "core.orders",
    "core.listing_payment_destinations",
    "core.destination_health_events",
    "core.order_status_history",
    "core.order_cancellations",
    "core.manual_payment_instructions",
    "core.evidence_files",
    "core.payment_evidence_submissions",
    "core.evidence_ocr_results",
    "core.evidence_integrity_results",
    "core.seller_payment_statements",
    "core.transaction_verification_records",
    "core.payment_verification_events",
    "core.payment_review_cases",
    "core.review_case_evidence",
    "core.payments",
    "core.owned_items",
    "core.reward_overrides",
    "ledger.reward_ledger",
    "ledger.settlements",
    "ledger.settlement_events",
    "ledger.behaviour_events",
    "core.admin_intervention_cases",
    "core.fraud_signals",
)
APPEND_ONLY = (
    "core.destination_health_events",
    "core.order_status_history",
    "core.order_cancellations",
    "core.manual_payment_instructions",
    "core.evidence_files",
    "core.evidence_ocr_results",
    "core.evidence_integrity_results",
    "core.seller_payment_statements",
    "core.transaction_verification_records",
    "core.payment_verification_events",
    "core.review_case_evidence",
    "core.payments",
    "core.reward_overrides",
    "ledger.reward_ledger",
    "ledger.settlement_events",
    "ledger.behaviour_events",
    "core.fraud_signals",
)
FUNCTIONS = (
    "core.guard_order()",
    "ledger.guard_settlement()",
    "core.guard_payout_destination()",
    "core.guard_evidence_submission()",
    "ledger.guard_capacity_credit()",
)
# (table, column, constraint) for the P5 columns that name an order.
ORDER_REFERENCES = (
    ("core.licenses", "original_order_id", "fk_licenses_original_order_id_orders"),
    ("core.licence_transfer_events", "order_id", "fk_licence_transfer_events_order_id_orders"),
    ("core.listings", "sale_order_id", "fk_listings_sale_order_id_orders"),
    (
        "ledger.resale_capacity_lots",
        "source_order_id",
        "fk_resale_capacity_lots_source_order_id_orders",
    ),
    (
        "ledger.resale_capacity_consumptions",
        "sale_order_id",
        "fk_resale_capacity_consumptions_sale_order_id_orders",
    ),
    (
        "ledger.resale_capacity_reservation_closures",
        "sale_order_id",
        "fk_resale_capacity_reservation_closures_sale_order_id_orders",
    ),
)

UPLOAD_RULES_KEY = "uploads.rules"
_MIB = 1024 * 1024
_GIB = 1024 * _MIB
_IMAGES = ("image/jpeg", "image/png", "image/webp")
_VIDEO = ("video/mp4", "video/x-matroska")
_H264_AAC = {"video": ["h264"], "audio": ["aac"]}


def _limits(formats: Sequence[str], limit: int) -> dict[str, int]:
    return dict.fromkeys(formats, limit)


# D-067 (owner, supersedes the D-065 upload table): a strict V1 allowlist: JPEG, PNG, WebP, SVG
# (strictly validated), PDF, MP4 and MKV (H.264 video + AAC audio, probed) and MP3. No archives,
# no 3D, no software. SOFTWARE, 3D_ASSET and OTHER are disabled by policy (they allow nothing).
# Sizes are engineering defaults (D-065) except the payment-evidence groups (owner, D-064).
# A COURSE version is one file of an approved type (one upload per version, no bundles yet).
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
UPLOAD_RULES_V1: dict[str, object] = {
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
    # Evidence is never SVG: only inert raster images, PDF and probed media.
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
    # The actual codecs are probed, never trusted from the container (D-065, D-067).
    "codecs": {"video/mp4": _H264_AAC, "video/x-matroska": _H264_AAC},
}
# D-065 (Q-044): preview upper bounds, engineering defaults. P4 generates stills only (a
# downscaled image, one video frame), which is within every bound here.
PREVIEW_RULES_V1: dict[str, object] = {
    "image_max_long_edge_px": 1024,
    "document_max_pages": 3,
    "document_max_page_share_bps": 1000,
    "video_max_seconds": 30,
    "video_max_duration_share_bps": 500,
    "audio_max_seconds": 30,
    "audio_max_duration_share_bps": 1000,
    "watermark_required": False,
}
SEED_ACTOR = "system:migration"
POLICIES: tuple[tuple[str, dict[str, object], str], ...] = (
    (
        "orders.manual_payment",
        # Owner's value (D-056): 29 minutes. The PDF sets no lock duration.
        {"order_lock_seconds": 29 * 60, "currency": "INR"},
        "Order lock and buyer evidence deadline 29 minutes (owner decision D-056)",
    ),
    (
        "orders.seller_evidence_timeouts",
        # PDF §0A, §17, §18, §21A.
        {
            "freeze_after_hours": 12,
            "steps": [
                {"rule_code": "SELLER_EVIDENCE_12H", "at_hours": 12, "points_tenths": -20},
                {"rule_code": "SELLER_EVIDENCE_48H", "at_hours": 48, "points_tenths": -20},
            ],
            "repeat_rule_code": "SELLER_EVIDENCE_24H_STEP",
            "repeat_every_hours": 24,
            "repeat_points_tenths": -20,
        },
        "Seller evidence timeouts from PDF §17 (owner decision D-056)",
    ),
    (
        "orders.cancellation",
        {"max_buyer_cancellations": 4, "window_seconds": 3600},  # PDF §17
        "Buyer cancellation limit from PDF §17",
    ),
    (
        "payments.destination_health",
        # Owner's values (D-062 item 3): 3 distinct buyers within 1 hour.
        {"not_working_threshold": 3, "window_seconds": 3600},
        "Destination unavailable after 3 distinct buyers within 1 hour (owner decision D-062)",
    ),
    (
        "behaviour.rules",
        # Start 10 (PDF §0A); floor 4 and the red flag at 4 (owner decision D-062 item 5).
        {
            "start_points_tenths": 100,
            "floor_points_tenths": 40,
            "intervention_at_or_below_tenths": 40,
        },
        "Behaviour points start 10, floor 4, red flag at 4 (PDF §0A; owner decision D-062)",
    ),
    (
        "rewards.config",
        # PDF §9 (6.2% + ₹5; the seller's ₹5), D-053 (round down), D-062 item 1.
        {
            "purchase_rate_bps": 620,
            "purchase_fixed_paise": 500,
            "seller_evidence_reward_paise": 500,
            "rounding": "DOWN_PAISE",
        },
        "Purchase reward 6.2% + ₹5 and the seller's ₹5 (PDF §9; D-053, D-062)",
    ),
    (
        "marketplace.fee",
        {"platform_fee_bps": 0, "platform_fee_fixed_paise": 0, "system_payment_charge_paise": 0},
        "No platform fee in V1 (owner decision D-057)",
    ),
    (
        "verification.matching",
        # Engineering defaults (D-060): a value outside them only sends an order to review.
        {
            "matcher_version": "1",
            "ocr_min_confidence": 60,
            "integrity_block_score": 40,
            "integrity_review_score": 20,
        },
        "Evidence matching thresholds: engineering defaults (D-060)",
    ),
    (
        "fraud.signals",
        # Engineering defaults (D-060): signals route to review; they never punish (§40).
        {
            "repeated_pair_threshold": 2,
            "repeated_pair_window_days": 30,
            "reciprocal_window_days": 90,
            "circular_window_days": 90,
            "rapid_resale_hours": 24,
            "role_switch_window_hours": 24,
            "role_switch_min_each": 2,
            "repetitive_amount_threshold": 5,
            "repetitive_amount_window_days": 7,
            "shared_network_window_days": 30,
        },
        "Anti-collusion signal thresholds: engineering defaults (D-060)",
    ),
    (
        UPLOAD_RULES_KEY,
        # D-065: product-file and rights-evidence values are engineering defaults (the PDF
        # gives no size table); the payment-evidence values are the owner's (D-064 item 7).
        UPLOAD_RULES_V1,
        "Upload allowlist V1 (owner D-067); sizes engineering defaults (D-065), owner (D-064)",
    ),
    (
        "listing.step_up",
        # Owner's value (D-064 item 6): listings of Rs 5,000 or more need step-up (PDF §48).
        {"threshold_paise": 500_000},
        "Large-value listing step-up at Rs 5,000 or more (owner decision D-064)",
    ),
    (
        "previews.rules",
        # Engineering defaults (D-065, Q-044): upper bounds; a preview never is the original.
        PREVIEW_RULES_V1,
        "Preview bounds V1: engineering defaults (D-065)",
    ),
    (
        "usernames.reserved",
        # Q-039 (D-065, D-067): engineering policy; implemented at sign-up (auth.usernames).
        {
            "prefix_terms": [
                "admin",
                "administrator",
                "superadmin",
                "moderator",
                "support",
                "staff",
                "system",
                "security",
                "official",
                "strading",
                "helpdesk",
            ],
            "token_terms": ["mod", "help", "root", "trading", "platform", "team"],
        },
        "Reserved usernames against staff/system/platform impersonation (Q-039, D-065)",
    ),
)


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _uuid(name: str, *, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=nullable)


def _str(name: str, length: int, *, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, sa.String(length=length), nullable=nullable)


def _now(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _ts(name: str) -> sa.Column[object]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def _jsonb(name: str, default: str) -> sa.Column[object]:
    # The default is a code constant ('{}' or '[]'), never user input.
    literal = sa.text(f"'{default}'::jsonb")  # nosemgrep
    return sa.Column(name, postgresql.JSONB(), server_default=literal, nullable=False)


def _fk(
    table: str, column: str, target: str, *, name: str | None = None
) -> sa.ForeignKeyConstraint:
    target_table = target.split(".")[1]
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(name or f"fk_{table}_{column}_{target_table}")
    )


def _ck(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def _pk(table: str) -> sa.PrimaryKeyConstraint:
    return sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}"))


def _uq(table: str, *columns: str) -> sa.UniqueConstraint:
    return sa.UniqueConstraint(*columns, name=op.f(f"uq_{table}_{'_'.join(columns)}"))


# ---- destinations and orders ------------------------------------------------------------
def _create_destinations_and_orders() -> None:
    op.create_table(
        "payout_destinations",
        _uuid("id"),
        _str("public_id", 16),
        _uuid("seller_user_id"),
        _str("type", 8),
        _str("beneficiary_name", 100, nullable=True),
        sa.Column("account_number_encrypted", sa.LargeBinary(), nullable=True),
        _str("account_last4", 4, nullable=True),
        _str("ifsc", 11, nullable=True),
        sa.Column("upi_vpa_encrypted", sa.LargeBinary(), nullable=True),
        _str("upi_vpa_masked", 80, nullable=True),
        _uuid("qr_upload_id", nullable=True),
        sa.Column("data_key_version", sa.SmallInteger(), nullable=False),
        sa.Column("destination_hash", sa.LargeBinary(), nullable=True),
        sa.Column("hmac_key_version", sa.SmallInteger(), nullable=True),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'ACTIVE'"), nullable=False
        ),
        _now("status_changed_at"),
        _now("health_count_since"),
        _now("created_at"),
        _now("updated_at"),
        _pk("payout_destinations"),
        _uq("payout_destinations", "public_id"),
        _fk("payout_destinations", "seller_user_id", "core.users"),
        _fk("payout_destinations", "qr_upload_id", "core.uploads"),
        _ck("payout_destinations", "type", _in("type", ROUTES)),
        _ck("payout_destinations", "status", _in("status", DESTINATION_STATUSES)),
        _ck(
            "payout_destinations",
            "bank_fields",
            "type <> 'BANK' OR (beneficiary_name IS NOT NULL "
            "AND char_length(btrim(beneficiary_name)) BETWEEN 1 AND 100 "
            "AND account_number_encrypted IS NOT NULL AND account_last4 ~ '^[0-9]{4}$' "
            "AND ifsc ~ '^[A-Z]{4}0[A-Z0-9]{6}$' AND upi_vpa_encrypted IS NULL "
            "AND qr_upload_id IS NULL)",
        ),
        _ck(
            "payout_destinations",
            "upi_fields",
            "type <> 'UPI' OR (upi_vpa_encrypted IS NOT NULL AND upi_vpa_masked IS NOT NULL "
            "AND account_number_encrypted IS NULL AND qr_upload_id IS NULL)",
        ),
        _ck(
            "payout_destinations",
            "qr_fields",
            "type <> 'QR' OR (qr_upload_id IS NOT NULL AND account_number_encrypted IS NULL)",
        ),
        _ck(
            "payout_destinations",
            "hash_has_version",
            "(destination_hash IS NULL) = (hmac_key_version IS NULL)",
        ),
        schema="core",
    )
    op.create_index(
        "ix_payout_destinations_seller_user_id_status",
        "payout_destinations",
        ["seller_user_id", "status"],
        schema="core",
    )
    op.create_index(
        "ix_payout_destinations_destination_hash",
        "payout_destinations",
        ["destination_hash"],
        schema="core",
    )
    # A seller cannot keep the same account or UPI ID twice.
    op.create_index(
        "uq_payout_destinations_seller_hash_active",
        "payout_destinations",
        ["seller_user_id", "destination_hash"],
        unique=True,
        schema="core",
        postgresql_where=sa.text("status <> 'REMOVED' AND destination_hash IS NOT NULL"),
    )

    op.create_table(
        "orders",
        _uuid("id"),
        _str("public_id", 16),
        _uuid("buyer_user_id"),
        _uuid("seller_user_id"),
        _uuid("listing_id"),
        _uuid("product_id"),
        _uuid("product_version_id"),
        _str("listing_type", 16),
        _uuid("source_license_id", nullable=True),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), server_default=sa.text("'INR'"), nullable=False),
        sa.Column(
            "payment_mode",
            sa.String(length=24),
            server_default=sa.text("'MANUAL_EXTERNAL'"),
            nullable=False,
        ),
        _str("payment_route", 8),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'AWAITING_BUYER_EVIDENCE'"),
            nullable=False,
        ),
        _str("frozen_from_status", 32, nullable=True),
        sa.Column(
            "buyer_evidence_status",
            sa.String(length=16),
            server_default=sa.text("'NONE'"),
            nullable=False,
        ),
        sa.Column(
            "seller_evidence_status",
            sa.String(length=16),
            server_default=sa.text("'NONE'"),
            nullable=False,
        ),
        _uuid("hold_token"),
        _str("licence_type_code", 32),
        sa.Column("licence_type_policy_version", sa.Integer(), nullable=False),
        sa.Column("reward_config_snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("reward_policy_version", sa.Integer(), nullable=False),
        sa.Column("purchase_reward_paise", sa.BigInteger(), nullable=False),
        sa.Column("seller_bonus_paise", sa.BigInteger(), nullable=False),
        sa.Column("order_policy_version", sa.Integer(), nullable=False),
        # Q-040 (D-067): the consent policy in force when the buyer's capability passed;
        # in-flight actions on this order are judged by it, never by a later version.
        sa.Column("consent_policy_version", sa.Integer(), nullable=False),
        sa.Column("fee_policy_version", sa.Integer(), nullable=False),
        _now("locked_at"),
        sa.Column("lock_expires_at", sa.DateTime(timezone=True), nullable=False),
        _ts("buyer_evidence_accepted_at"),
        _ts("seller_evidence_clock_started_at"),
        _ts("seller_evidence_accepted_at"),
        _ts("verified_at"),
        _ts("completed_at"),
        _ts("cancelled_at"),
        _ts("expired_at"),
        _ts("rejected_at"),
        _now("created_at"),
        _now("updated_at"),
        _pk("orders"),
        _uq("orders", "public_id"),
        _fk("orders", "buyer_user_id", "core.users"),
        _fk("orders", "seller_user_id", "core.users"),
        _fk("orders", "listing_id", "core.listings"),
        _fk("orders", "product_id", "core.products"),
        _fk("orders", "product_version_id", "core.product_versions"),
        _fk("orders", "source_license_id", "core.licenses"),
        _ck("orders", "status", _in("status", ORDER_STATUSES)),
        _ck(
            "orders",
            "frozen_from_status",
            f"frozen_from_status IS NULL OR {_in('frozen_from_status', FREEZABLE_FROM)}",
        ),
        _ck("orders", "frozen_iff", "(status = 'FROZEN') = (frozen_from_status IS NOT NULL)"),
        _ck(
            "orders",
            "evidence_statuses",
            f"{_in('buyer_evidence_status', EVIDENCE_STATES)} "
            f"AND {_in('seller_evidence_status', EVIDENCE_STATES)}",
        ),
        _ck("orders", "buyer_not_seller", "buyer_user_id <> seller_user_id"),
        _ck("orders", "amount_positive", "amount_paise > 0"),
        _ck("orders", "currency", "currency = 'INR'"),
        _ck("orders", "payment_mode", "payment_mode = 'MANUAL_EXTERNAL'"),
        _ck("orders", "payment_route", _in("payment_route", ROUTES)),
        _ck("orders", "listing_type", _in("listing_type", LISTING_TYPES)),
        _ck(
            "orders",
            "resale_has_licence",
            "(listing_type = 'RESALE') = (source_license_id IS NOT NULL)",
        ),
        _ck("orders", "lock_after_creation", "lock_expires_at > locked_at"),
        _ck(
            "orders",
            "rewards_not_negative",
            "purchase_reward_paise >= 0 AND seller_bonus_paise >= 0",
        ),
        _ck(
            "orders",
            "clock_after_buyer_evidence",
            "(seller_evidence_clock_started_at IS NULL) = (buyer_evidence_accepted_at IS NULL)",
        ),
        _ck(
            "orders",
            "policy_versions_positive",
            "licence_type_policy_version >= 1 AND reward_policy_version >= 1 "
            "AND order_policy_version >= 1 AND fee_policy_version >= 1 "
            "AND consent_policy_version >= 1",
        ),
        schema="core",
    )
    # One open order per one-copy listing (D-029, D-055).
    op.create_index(
        "uq_orders_listing_id_open",
        "orders",
        ["listing_id"],
        unique=True,
        schema="core",
        postgresql_where=sa.text(_in("status", OPEN_ORDER_STATUSES)),
    )
    op.create_index(
        "ix_orders_buyer_user_id_created_at",
        "orders",
        ["buyer_user_id", "created_at"],
        schema="core",
    )
    op.create_index(
        "ix_orders_seller_user_id_created_at",
        "orders",
        ["seller_user_id", "created_at"],
        schema="core",
    )
    op.create_index(
        "ix_orders_status_lock_expires_at", "orders", ["status", "lock_expires_at"], schema="core"
    )
    op.create_index(
        "ix_orders_status_seller_evidence_clock_started_at",
        "orders",
        ["status", "seller_evidence_clock_started_at"],
        schema="core",
    )

    op.create_table(
        "listing_payment_destinations",
        _uuid("listing_id"),
        _uuid("destination_id"),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        _now("created_at"),
        sa.PrimaryKeyConstraint(
            "listing_id", "destination_id", name=op.f("pk_listing_payment_destinations")
        ),
        _uq("listing_payment_destinations", "listing_id", "position"),
        _fk("listing_payment_destinations", "listing_id", "core.listings"),
        _fk(
            "listing_payment_destinations",
            "destination_id",
            "core.payout_destinations",
            name="fk_listing_payment_destinations_destination",
        ),
        _ck("listing_payment_destinations", "position", "position BETWEEN 1 AND 5"),
        schema="core",
    )
    op.create_index(
        "ix_listing_payment_destinations_destination_id",
        "listing_payment_destinations",
        ["destination_id"],
        schema="core",
    )

    op.create_table(
        "destination_health_events",
        _uuid("id"),
        _uuid("destination_id"),
        _str("event", 24),
        _uuid("order_id", nullable=True),
        _uuid("reporter_user_id", nullable=True),
        _str("actor", 64),
        _now("created_at"),
        _pk("destination_health_events"),
        _fk(
            "destination_health_events",
            "destination_id",
            "core.payout_destinations",
            name="fk_destination_health_events_destination",
        ),
        _fk("destination_health_events", "order_id", "core.orders"),
        _fk("destination_health_events", "reporter_user_id", "core.users"),
        _ck("destination_health_events", "event", _in("event", HEALTH_EVENTS)),
        _ck(
            "destination_health_events",
            "report_has_reporter",
            "event <> 'NOT_WORKING_REPORTED' OR (reporter_user_id IS NOT NULL "
            "AND order_id IS NOT NULL)",
        ),
        schema="core",
    )
    op.create_index(
        "ix_destination_health_events_destination_id_created_at",
        "destination_health_events",
        ["destination_id", "created_at"],
        schema="core",
    )

    op.create_table(
        "order_status_history",
        _uuid("id"),
        _uuid("order_id"),
        _str("from_status", 32, nullable=True),
        _str("to_status", 32),
        _str("actor_type", 16),
        _str("actor_id", 64, nullable=True),
        _str("reason", 64),
        _str("request_id", 64, nullable=True),
        _now("created_at"),
        _pk("order_status_history"),
        _fk("order_status_history", "order_id", "core.orders"),
        _ck("order_status_history", "to_status", _in("to_status", HISTORY_STATUSES)),
        _ck("order_status_history", "actor_type", _in("actor_type", ACTOR_TYPES)),
        schema="core",
    )
    op.create_index(
        "ix_order_status_history_order_id_created_at",
        "order_status_history",
        ["order_id", "created_at"],
        schema="core",
    )

    op.create_table(
        "order_cancellations",
        _uuid("id"),
        _uuid("order_id"),
        _uuid("buyer_user_id"),
        _str("actor_type", 8),
        _str("staff_id", 32, nullable=True),
        _str("reason_code", 32),
        _str("reason_text", 500, nullable=True),
        _uuid("destination_id", nullable=True),
        _now("created_at"),
        _pk("order_cancellations"),
        _uq("order_cancellations", "order_id"),
        _fk("order_cancellations", "order_id", "core.orders"),
        _fk("order_cancellations", "buyer_user_id", "core.users"),
        _fk("order_cancellations", "destination_id", "core.payout_destinations"),
        _ck("order_cancellations", "actor_type", _in("actor_type", ("BUYER", "STAFF"))),
        _ck("order_cancellations", "reason_code", _in("reason_code", CANCEL_REASONS)),
        _ck(
            "order_cancellations",
            "buyer_reasons",
            f"actor_type <> 'BUYER' OR {_in('reason_code', BUYER_CANCEL_REASONS)}",
        ),
        _ck("order_cancellations", "staff_iff", "(actor_type = 'STAFF') = (staff_id IS NOT NULL)"),
        schema="core",
    )
    op.create_index(
        "ix_order_cancellations_buyer_user_id_created_at",
        "order_cancellations",
        ["buyer_user_id", "created_at"],
        schema="core",
    )

    op.create_table(
        "manual_payment_instructions",
        _uuid("id"),
        _uuid("order_id"),
        _uuid("destination_id"),
        _uuid("seller_user_id"),
        _str("route", 8),
        _str("beneficiary_name", 100, nullable=True),
        sa.Column("account_number_encrypted", sa.LargeBinary(), nullable=True),
        _str("account_last4", 4, nullable=True),
        _str("ifsc", 11, nullable=True),
        sa.Column("upi_vpa_encrypted", sa.LargeBinary(), nullable=True),
        _str("upi_vpa_masked", 80, nullable=True),
        _uuid("qr_upload_id", nullable=True),
        sa.Column("data_key_version", sa.SmallInteger(), nullable=False),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        _str("order_public_id", 16),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        _now("created_at"),
        _pk("manual_payment_instructions"),
        _uq("manual_payment_instructions", "order_id"),
        _fk("manual_payment_instructions", "order_id", "core.orders"),
        _fk(
            "manual_payment_instructions",
            "destination_id",
            "core.payout_destinations",
            name="fk_manual_payment_instructions_destination",
        ),
        _fk("manual_payment_instructions", "seller_user_id", "core.users"),
        _fk("manual_payment_instructions", "qr_upload_id", "core.uploads"),
        _ck("manual_payment_instructions", "route", _in("route", ROUTES)),
        _ck("manual_payment_instructions", "amount_positive", "amount_paise > 0"),
        schema="core",
    )


# ---- uploads and evidence --------------------------------------------------------------
def _alter_uploads() -> None:
    op.add_column("uploads", _uuid("order_id", nullable=True), schema="core")
    op.create_foreign_key(
        op.f("fk_uploads_order_id_orders"),
        "uploads",
        "orders",
        ["order_id"],
        ["id"],
        source_schema="core",
        referent_schema="core",
    )
    op.create_index("ix_uploads_order_id", "uploads", ["order_id"], schema="core")
    # D-067: the extension of the client's file name (never the name); NULL only before 0008.
    op.add_column("uploads", _str("declared_extension", 10, nullable=True), schema="core")
    op.create_check_constraint(
        op.f("ck_uploads_declared_extension"),
        "uploads",
        "declared_extension IS NULL OR declared_extension ~ '^[.][a-z0-9]{1,8}$'",
        schema="core",
    )
    op.alter_column("uploads", "product_id", nullable=True, schema="core")
    op.drop_constraint(op.f("ck_uploads_purpose"), "uploads", schema="core", type_="check")
    op.create_check_constraint(
        op.f("ck_uploads_purpose"), "uploads", _in("purpose", UPLOAD_PURPOSES), schema="core"
    )
    op.create_check_constraint(
        op.f("ck_uploads_purpose_target"),
        "uploads",
        "(purpose IN ('PRODUCT_FILE', 'RIGHTS_EVIDENCE')) = (product_id IS NOT NULL) "
        "AND (purpose IN ('PAYMENT_EVIDENCE', 'ADDITIONAL_EVIDENCE')) = (order_id IS NOT NULL)",
        schema="core",
    )


def _create_evidence() -> None:
    op.create_table(
        "evidence_files",
        _uuid("id"),
        _uuid("upload_id"),
        _str("purpose", 24),
        _uuid("order_id", nullable=True),
        _uuid("uploader_user_id"),
        _str("bucket", 63),
        _str("object_key", 256),
        _str("mime_type_detected", 100, nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        _str("sha256", 64, nullable=True),
        sa.Column("phash", sa.BigInteger(), nullable=True),
        _str("status", 16),
        _str("scan_status", 16),
        _str("rejection_reason", 32, nullable=True),
        sa.Column("scan_detail", sa.Text(), nullable=True),
        _now("created_at"),
        _pk("evidence_files"),
        _uq("evidence_files", "upload_id"),
        _fk("evidence_files", "upload_id", "core.uploads"),
        _fk("evidence_files", "order_id", "core.orders"),
        _fk("evidence_files", "uploader_user_id", "core.users"),
        _ck("evidence_files", "purpose", _in("purpose", EVIDENCE_PURPOSES)),
        _ck("evidence_files", "status", _in("status", FILE_STATUSES)),
        _ck("evidence_files", "scan_status", _in("scan_status", SCAN_STATUSES)),
        _ck(
            "evidence_files",
            "rejection_reason",
            f"rejection_reason IS NULL OR {_in('rejection_reason', REJECTION_REASONS)}",
        ),
        _ck("evidence_files", "sha256_format", "sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'"),
        _ck(
            "evidence_files",
            "clean_is_scanned",
            "status <> 'CLEAN' OR (scan_status = 'CLEAN' AND rejection_reason IS NULL "
            "AND sha256 IS NOT NULL)",
        ),
        schema="core",
    )
    op.create_index("ix_evidence_files_sha256", "evidence_files", ["sha256"], schema="core")
    op.create_index("ix_evidence_files_phash", "evidence_files", ["phash"], schema="core")
    op.create_index("ix_evidence_files_order_id", "evidence_files", ["order_id"], schema="core")

    op.create_table(
        "payment_evidence_submissions",
        _uuid("id"),
        _str("public_id", 16),
        _uuid("order_id"),
        _uuid("submitted_by_user_id"),
        _str("role", 8),
        sa.Column("version_no", sa.Integer(), nullable=False),
        _uuid("supersedes_id", nullable=True),
        _str("payment_route", 8),
        sa.Column("amount_claimed_paise", sa.BigInteger(), nullable=False),
        _str("utr_reference", 40),
        _str("utr_normalized", 35),
        _uuid("upload_id"),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'SUBMITTED'"), nullable=False
        ),
        _str("rejection_reason", 32, nullable=True),
        _ts("decided_at"),
        _now("created_at"),
        _pk("payment_evidence_submissions"),
        _uq("payment_evidence_submissions", "public_id"),
        _uq("payment_evidence_submissions", "upload_id"),
        _uq("payment_evidence_submissions", "order_id", "role", "version_no"),
        _fk("payment_evidence_submissions", "order_id", "core.orders"),
        _fk("payment_evidence_submissions", "submitted_by_user_id", "core.users"),
        _fk(
            "payment_evidence_submissions",
            "supersedes_id",
            "core.payment_evidence_submissions",
            name="fk_payment_evidence_submissions_supersedes",
        ),
        _fk("payment_evidence_submissions", "upload_id", "core.uploads"),
        _ck("payment_evidence_submissions", "role", _in("role", PARTIES)),
        _ck("payment_evidence_submissions", "payment_route", _in("payment_route", ROUTES)),
        _ck("payment_evidence_submissions", "status", _in("status", SUBMISSION_STATUSES)),
        _ck("payment_evidence_submissions", "amount_positive", "amount_claimed_paise > 0"),
        _ck(
            "payment_evidence_submissions",
            "utr_format",
            "utr_normalized ~ '^[A-Z0-9]{6,35}$' "
            "AND char_length(btrim(utr_reference)) BETWEEN 1 AND 40",
        ),
        _ck("payment_evidence_submissions", "version_positive", "version_no >= 1"),
        _ck(
            "payment_evidence_submissions",
            "decided_iff",
            "(status = 'SUBMITTED') = (decided_at IS NULL)",
        ),
        schema="core",
    )
    op.create_index(
        "ix_payment_evidence_submissions_utr_normalized",
        "payment_evidence_submissions",
        ["utr_normalized"],
        schema="core",
    )
    # Near-identical UTRs across orders (a fabricated-reference signal, D-060).
    op.create_index(
        "ix_payment_evidence_submissions_utr_trgm",
        "payment_evidence_submissions",
        ["utr_normalized"],
        schema="core",
        postgresql_using="gin",
        postgresql_ops={"utr_normalized": "gin_trgm_ops"},
    )

    op.create_table(
        "evidence_ocr_results",
        _uuid("id"),
        _uuid("evidence_file_id"),
        _str("engine", 32),
        _str("engine_version", 64),
        _str("status", 16),
        _str("utr_value", 40, nullable=True),
        sa.Column("utr_confidence", sa.SmallInteger(), nullable=True),
        sa.Column("amount_paise", sa.BigInteger(), nullable=True),
        sa.Column("amount_confidence", sa.SmallInteger(), nullable=True),
        _str("route_value", 8, nullable=True),
        sa.Column("route_confidence", sa.SmallInteger(), nullable=True),
        _str("provider", 32, nullable=True),
        _str("txn_datetime_text", 40, nullable=True),
        _str("payee_text", 120, nullable=True),
        sa.Column("payee_confidence", sa.SmallInteger(), nullable=True),
        sa.Column("mean_confidence", sa.SmallInteger(), nullable=True),
        _jsonb("fields_detected", "[]"),
        _now("created_at"),
        _pk("evidence_ocr_results"),
        _uq("evidence_ocr_results", "evidence_file_id"),
        _fk("evidence_ocr_results", "evidence_file_id", "core.evidence_files"),
        _ck("evidence_ocr_results", "status", _in("status", OCR_STATUSES)),
        _ck(
            "evidence_ocr_results",
            "route_value",
            f"route_value IS NULL OR {_in('route_value', ROUTES)}",
        ),
        _ck(
            "evidence_ocr_results",
            "confidences",
            " AND ".join(
                f"({c} IS NULL OR {c} BETWEEN 0 AND 100)"
                for c in (
                    "utr_confidence",
                    "amount_confidence",
                    "route_confidence",
                    "payee_confidence",
                    "mean_confidence",
                )
            ),
        ),
        schema="core",
    )

    op.create_table(
        "evidence_integrity_results",
        _uuid("id"),
        _uuid("evidence_file_id"),
        _str("analysis_version", 16),
        _str("status", 16),
        sa.Column("risk_score", sa.SmallInteger(), nullable=False),
        _jsonb("signals", "[]"),
        _now("created_at"),
        _pk("evidence_integrity_results"),
        _uq("evidence_integrity_results", "evidence_file_id"),
        _fk("evidence_integrity_results", "evidence_file_id", "core.evidence_files"),
        _ck("evidence_integrity_results", "status", _in("status", INTEGRITY_STATUSES)),
        _ck("evidence_integrity_results", "risk_score", "risk_score BETWEEN 0 AND 100"),
        schema="core",
    )

    op.create_table(
        "seller_payment_statements",
        _uuid("id"),
        _uuid("order_id"),
        _uuid("seller_user_id"),
        _str("statement", 32),
        _str("note", 500, nullable=True),
        _now("created_at"),
        _pk("seller_payment_statements"),
        _fk("seller_payment_statements", "order_id", "core.orders"),
        _fk("seller_payment_statements", "seller_user_id", "core.users"),
        _ck("seller_payment_statements", "statement", _in("statement", STATEMENTS)),
        schema="core",
    )
    op.create_index(
        "ix_seller_payment_statements_order_id",
        "seller_payment_statements",
        ["order_id"],
        schema="core",
    )


# ---- verification, review, finalization records -----------------------------------------
def _create_verification() -> None:
    op.create_table(
        "transaction_verification_records",
        _uuid("id"),
        _uuid("order_id"),
        _str("adapter", 24),
        _str("result", 16),
        _str("matcher_version", 16, nullable=True),
        _jsonb("checks", "[]"),
        _jsonb("review_reasons", "[]"),
        sa.Column("amount_received_paise", sa.BigInteger(), nullable=True),
        _str("decided_by_staff_id", 32, nullable=True),
        _now("created_at"),
        _pk("transaction_verification_records"),
        _fk("transaction_verification_records", "order_id", "core.orders"),
        _ck("transaction_verification_records", "adapter", _in("adapter", ADAPTERS)),
        _ck("transaction_verification_records", "result", _in("result", VERIFICATION_RESULTS)),
        _ck(
            "transaction_verification_records",
            "amount_received_positive",
            "amount_received_paise IS NULL OR amount_received_paise > 0",
        ),
        schema="core",
    )
    op.create_index(
        "ix_transaction_verification_records_order_id_created_at",
        "transaction_verification_records",
        ["order_id", "created_at"],
        schema="core",
    )

    op.create_table(
        "payment_verification_events",
        _uuid("id"),
        _uuid("order_id"),
        _str("event_type", 40),
        _str("actor", 64),
        _jsonb("detail", "{}"),
        _now("created_at"),
        _pk("payment_verification_events"),
        _fk("payment_verification_events", "order_id", "core.orders"),
        _ck("payment_verification_events", "event_type", f"event_type ~ '{CODE_FORMAT}'"),
        schema="core",
    )
    op.create_index(
        "ix_payment_verification_events_order_id_created_at",
        "payment_verification_events",
        ["order_id", "created_at"],
        schema="core",
    )

    op.create_table(
        "payment_review_cases",
        _uuid("id"),
        _str("public_id", 20),  # "CASE-" IDs, sized like moderation_cases
        _uuid("order_id"),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'OPEN'"), nullable=False),
        sa.Column("priority", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        _jsonb("reasons", "[]"),
        _str("requested_party", 8, nullable=True),
        _str("request_note", 500, nullable=True),
        _str("assigned_staff_id", 32, nullable=True),
        _now("opened_at"),
        _ts("closed_at"),
        _str("decision_reason", 500, nullable=True),
        _pk("payment_review_cases"),
        _uq("payment_review_cases", "public_id"),
        _fk("payment_review_cases", "order_id", "core.orders"),
        _ck("payment_review_cases", "status", _in("status", REVIEW_STATUSES)),
        _ck(
            "payment_review_cases",
            "requested_party",
            f"requested_party IS NULL OR {_in('requested_party', PARTIES)}",
        ),
        _ck(
            "payment_review_cases",
            "closed_iff",
            "(status IN ('OPEN', 'AWAITING_EVIDENCE')) = (closed_at IS NULL)",
        ),
        schema="core",
    )
    op.create_index(
        "uq_payment_review_cases_order_id_open",
        "payment_review_cases",
        ["order_id"],
        unique=True,
        schema="core",
        postgresql_where=sa.text("status IN ('OPEN', 'AWAITING_EVIDENCE')"),
    )
    op.create_index(
        "ix_payment_review_cases_status_priority_opened_at",
        "payment_review_cases",
        ["status", "priority", "opened_at"],
        schema="core",
    )

    op.create_table(
        "review_case_evidence",
        _uuid("id"),
        _uuid("case_id"),
        _uuid("order_id"),
        _uuid("submitted_by_user_id"),
        _uuid("upload_id"),
        _str("utr_reference", 40, nullable=True),
        _str("note", 500, nullable=True),
        _now("created_at"),
        _pk("review_case_evidence"),
        _uq("review_case_evidence", "upload_id"),
        _fk("review_case_evidence", "case_id", "core.payment_review_cases"),
        _fk("review_case_evidence", "order_id", "core.orders"),
        _fk("review_case_evidence", "submitted_by_user_id", "core.users"),
        _fk("review_case_evidence", "upload_id", "core.uploads"),
        schema="core",
    )

    op.create_table(
        "payments",
        _uuid("id"),
        _str("public_id", 16),
        _uuid("order_id"),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.Column("amount_received_paise", sa.BigInteger(), nullable=False),
        _str("utr_normalized", 35),
        _uuid("verification_record_id"),
        _str("verified_by", 16),
        _str("verified_by_staff_id", 32, nullable=True),
        _now("verified_at"),
        _pk("payments"),
        _uq("payments", "public_id"),
        _uq("payments", "order_id"),
        # A UTR can back at most one completed order (D-018).
        _uq("payments", "utr_normalized"),
        _fk("payments", "order_id", "core.orders"),
        _fk(
            "payments",
            "verification_record_id",
            "core.transaction_verification_records",
            name="fk_payments_verification_record",
        ),
        _ck("payments", "amount_positive", "amount_paise > 0"),
        # Underpayment is never verified (D-058 item e, D-060).
        _ck("payments", "received_covers_amount", "amount_received_paise >= amount_paise"),
        _ck("payments", "verified_by", _in("verified_by", VERIFIED_BY)),
        _ck(
            "payments",
            "staff_iff",
            "(verified_by = 'STAFF') = (verified_by_staff_id IS NOT NULL)",
        ),
        # The automatic path completes only an exact amount (D-060: overpayment goes to staff).
        _ck(
            "payments",
            "system_match_exact",
            "verified_by <> 'SYSTEM_MATCH' OR amount_received_paise = amount_paise",
        ),
        schema="core",
    )

    op.create_table(
        "owned_items",
        _uuid("id"),
        _uuid("user_id"),
        _uuid("product_id"),
        _uuid("product_version_id"),
        _uuid("order_id"),
        _uuid("license_id"),
        sa.Column(
            "access_status",
            sa.String(length=16),
            server_default=sa.text("'ACTIVE'"),
            nullable=False,
        ),
        _str("content_version_hash", 64, nullable=True),
        _ts("last_authorization_check_at"),
        _now("created_at"),
        _now("updated_at"),
        _ts("revoked_at"),
        _pk("owned_items"),
        _uq("owned_items", "order_id"),
        _fk("owned_items", "user_id", "core.users"),
        _fk("owned_items", "product_id", "core.products"),
        _fk("owned_items", "product_version_id", "core.product_versions"),
        _fk("owned_items", "order_id", "core.orders"),
        _fk("owned_items", "license_id", "core.licenses"),
        _ck("owned_items", "access_status", _in("access_status", ACCESS_STATUSES)),
        schema="core",
    )
    op.create_index(
        "ix_owned_items_user_id_access_status",
        "owned_items",
        ["user_id", "access_status"],
        schema="core",
    )


# ---- rewards, settlements, behaviour, fraud signals --------------------------------------
def _create_ledgers() -> None:
    op.create_table(
        "reward_overrides",
        _uuid("id"),
        sa.Column("default_rate_bps", sa.Integer(), nullable=False),
        sa.Column("override_rate_bps", sa.Integer(), nullable=False),
        sa.Column("fixed_component_paise", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        _str("admin_id", 32),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        _ts("expires_at"),
        _uuid("target_product_id", nullable=True),
        _uuid("target_listing_id", nullable=True),
        _uuid("approval_id", nullable=True),
        _uuid("revokes_id", nullable=True),
        _now("created_at"),
        _pk("reward_overrides"),
        _fk("reward_overrides", "target_product_id", "core.products"),
        _fk("reward_overrides", "target_listing_id", "core.listings"),
        _fk("reward_overrides", "revokes_id", "core.reward_overrides"),
        _ck(
            "reward_overrides",
            "one_target",
            "(target_product_id IS NULL) <> (target_listing_id IS NULL)",
        ),
        _ck(
            "reward_overrides",
            "values_not_negative",
            "default_rate_bps >= 0 AND override_rate_bps >= 0 AND fixed_component_paise >= 0",
        ),
        _ck(
            "reward_overrides", "expiry_after_start", "expires_at IS NULL OR expires_at > starts_at"
        ),
        _ck("reward_overrides", "reason_present", "char_length(btrim(reason)) BETWEEN 1 AND 2000"),
        schema="core",
    )
    op.create_index(
        "ix_reward_overrides_target_listing_id",
        "reward_overrides",
        ["target_listing_id"],
        schema="core",
    )
    op.create_index(
        "ix_reward_overrides_target_product_id",
        "reward_overrides",
        ["target_product_id"],
        schema="core",
    )

    op.create_table(
        "reward_ledger",
        _uuid("id"),
        _str("public_id", 16),
        _uuid("user_id"),
        _str("source_type", 24),
        _uuid("source_order_id", nullable=True),
        _str("entry_type", 32),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'CONFIRMED'"), nullable=False
        ),
        sa.Column("reward_policy_version", sa.Integer(), nullable=True),
        sa.Column("rate_bps", sa.Integer(), nullable=True),
        sa.Column("fixed_paise", sa.BigInteger(), nullable=True),
        sa.Column("base_amount_paise", sa.BigInteger(), nullable=True),
        _str("rounding", 16, nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        _uuid("reversal_of", nullable=True),
        _now("created_at"),
        _pk("reward_ledger"),
        _uq("reward_ledger", "public_id"),
        _uq("reward_ledger", "reversal_of"),
        _fk("reward_ledger", "user_id", "core.users"),
        _fk("reward_ledger", "source_order_id", "core.orders"),
        _fk("reward_ledger", "reversal_of", "ledger.reward_ledger"),
        _ck("reward_ledger", "source_type", _in("source_type", REWARD_SOURCES)),
        _ck("reward_ledger", "entry_type", _in("entry_type", REWARD_ENTRY_TYPES)),
        _ck("reward_ledger", "status", _in("status", REWARD_STATUSES)),
        _ck("reward_ledger", "amount_not_zero", "amount_paise <> 0"),
        schema="ledger",
    )
    # One purchase reward and one seller bonus per order (never duplicated by a replay).
    op.create_index(
        "uq_reward_ledger_source_order_entry",
        "reward_ledger",
        ["source_order_id", "entry_type"],
        unique=True,
        schema="ledger",
        postgresql_where=sa.text("reversal_of IS NULL AND source_order_id IS NOT NULL"),
    )
    op.create_index(
        "ix_reward_ledger_user_id_created_at",
        "reward_ledger",
        ["user_id", "created_at"],
        schema="ledger",
    )

    op.create_table(
        "settlements",
        _uuid("id"),
        _str("public_id", 16),
        _uuid("order_id"),
        _uuid("seller_user_id"),
        sa.Column("currency", sa.String(length=3), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("gross_entitlement_paise", sa.BigInteger(), nullable=False),
        sa.Column("platform_fee_paise", sa.BigInteger(), nullable=False),
        sa.Column("system_payment_charge_paise", sa.BigInteger(), nullable=False),
        sa.Column("net_entitlement_paise", sa.BigInteger(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'PENDING_BUYER_EVIDENCE'"),
            nullable=False,
        ),
        sa.Column("fee_policy_version", sa.Integer(), nullable=False),
        _now("created_at"),
        _now("updated_at"),
        _pk("settlements"),
        _uq("settlements", "public_id"),
        _uq("settlements", "order_id"),
        _fk("settlements", "order_id", "core.orders"),
        _fk("settlements", "seller_user_id", "core.users"),
        _ck("settlements", "status", _in("status", SETTLEMENT_STATUSES)),
        _ck("settlements", "currency", "currency = 'INR'"),
        _ck(
            "settlements",
            "amounts",
            "gross_entitlement_paise > 0 AND platform_fee_paise >= 0 "
            "AND system_payment_charge_paise >= 0 AND net_entitlement_paise = "
            "gross_entitlement_paise - platform_fee_paise - system_payment_charge_paise",
        ),
        _ck("settlements", "fee_policy_version_positive", "fee_policy_version >= 1"),
        schema="ledger",
    )
    op.create_index(
        "ix_settlements_seller_user_id_status",
        "settlements",
        ["seller_user_id", "status"],
        schema="ledger",
    )

    op.create_table(
        "settlement_events",
        _uuid("id"),
        _uuid("settlement_id"),
        _str("from_status", 24, nullable=True),
        _str("to_status", 24),
        _str("reason", 64),
        _str("actor", 64),
        _uuid("case_id", nullable=True),
        _now("created_at"),
        _pk("settlement_events"),
        _fk("settlement_events", "settlement_id", "ledger.settlements"),
        _ck("settlement_events", "to_status", _in("to_status", SETTLEMENT_STATUSES)),
        schema="ledger",
    )
    op.create_index(
        "ix_settlement_events_settlement_id_created_at",
        "settlement_events",
        ["settlement_id", "created_at"],
        schema="ledger",
    )

    op.create_table(
        "behaviour_events",
        _uuid("id"),
        _uuid("user_id"),
        _uuid("order_id", nullable=True),
        _str("rule_code", 40),
        sa.Column("step_no", sa.Integer(), nullable=False),
        sa.Column("points_before_tenths", sa.Integer(), nullable=False),
        sa.Column("points_change_tenths", sa.Integer(), nullable=False),
        sa.Column("points_after_tenths", sa.Integer(), nullable=False),
        sa.Column("floor_applied", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _str("actor_type", 16),
        _str("actor_id", 64),
        _uuid("case_ref", nullable=True),
        _now("created_at"),
        _pk("behaviour_events"),
        # Timer idempotency (§17, §21A): a step is recorded once per order and rule.
        _uq("behaviour_events", "order_id", "rule_code", "step_no"),
        _fk("behaviour_events", "user_id", "core.users"),
        _fk("behaviour_events", "order_id", "core.orders"),
        _ck("behaviour_events", "rule_code", f"rule_code ~ '{CODE_FORMAT}'"),
        _ck("behaviour_events", "step_positive", "step_no >= 1"),
        _ck(
            "behaviour_events",
            "arithmetic",
            "points_after_tenths = points_before_tenths + points_change_tenths "
            "AND points_after_tenths >= 0",
        ),
        _ck("behaviour_events", "actor_type", _in("actor_type", ("SYSTEM", "ADMIN"))),
        schema="ledger",
    )
    op.create_index(
        "ix_behaviour_events_user_id_created_at",
        "behaviour_events",
        ["user_id", "created_at", "id"],
        schema="ledger",
    )

    op.create_table(
        "admin_intervention_cases",
        _uuid("id"),
        _str("public_id", 20),  # "CASE-" IDs, sized like moderation_cases
        _uuid("user_id"),
        _uuid("trigger_event_id", nullable=True),
        sa.Column("points_at_trigger_tenths", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default=sa.text("'OPEN'"), nullable=False),
        _str("decision", 32, nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        _str("decided_by", 32, nullable=True),
        _ts("decided_at"),
        _now("created_at"),
        _pk("admin_intervention_cases"),
        _uq("admin_intervention_cases", "public_id"),
        _fk("admin_intervention_cases", "user_id", "core.users"),
        _fk("admin_intervention_cases", "trigger_event_id", "ledger.behaviour_events"),
        _ck("admin_intervention_cases", "status", _in("status", INTERVENTION_STATUSES)),
        _ck(
            "admin_intervention_cases",
            "decision",
            f"decision IS NULL OR {_in('decision', INTERVENTION_DECISIONS)}",
        ),
        _ck(
            "admin_intervention_cases",
            "decided_iff",
            "(status = 'DECIDED') = (decision IS NOT NULL AND decided_at IS NOT NULL)",
        ),
        schema="core",
    )
    # One open red-flag case per account (D-062 item 5).
    op.create_index(
        "uq_admin_intervention_cases_user_id_open",
        "admin_intervention_cases",
        ["user_id"],
        unique=True,
        schema="core",
        postgresql_where=sa.text("status = 'OPEN'"),
    )

    op.create_table(
        "fraud_signals",
        _uuid("id"),
        _uuid("order_id", nullable=True),
        _uuid("user_id", nullable=True),
        _uuid("related_user_id", nullable=True),
        _str("signal_code", 40),
        _str("severity", 8),
        sa.Column("blocking", sa.Boolean(), nullable=False),
        sa.Column("score", sa.SmallInteger(), nullable=False),
        _jsonb("detail", "{}"),
        _now("created_at"),
        _pk("fraud_signals"),
        _fk("fraud_signals", "order_id", "core.orders"),
        _fk("fraud_signals", "user_id", "core.users"),
        _fk("fraud_signals", "related_user_id", "core.users"),
        _ck("fraud_signals", "signal_code", f"signal_code ~ '{CODE_FORMAT}'"),
        _ck("fraud_signals", "severity", _in("severity", SEVERITIES)),
        _ck("fraud_signals", "score", "score BETWEEN 0 AND 100"),
        schema="core",
    )
    op.create_index(
        "uq_fraud_signals_order_id_signal_code",
        "fraud_signals",
        ["order_id", "signal_code"],
        unique=True,
        schema="core",
        postgresql_where=sa.text("order_id IS NOT NULL"),
    )
    op.create_index(
        "ix_fraud_signals_user_id_created_at",
        "fraud_signals",
        ["user_id", "created_at"],
        schema="core",
    )


def _add_order_references() -> None:
    for table, column, name in ORDER_REFERENCES:
        schema, table_name = table.split(".")
        op.create_foreign_key(
            op.f(name),
            table_name,
            "orders",
            [column],
            ["id"],
            source_schema=schema,
            referent_schema="core",
        )


# ---- guards -------------------------------------------------------------------------------
_CONSUMER = (
    "pg_has_role(current_user, 'strading_app', 'MEMBER') "
    "AND NOT pg_has_role(current_user, 'strading_admin', 'MEMBER')"
)

_GUARD_ORDER_SQL = """
CREATE FUNCTION core.guard_order() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    consumer_api boolean := __CONSUMER__;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'AWAITING_BUYER_EVIDENCE' OR NEW.buyer_evidence_status <> 'NONE'
           OR NEW.seller_evidence_status <> 'NONE' OR NEW.frozen_from_status IS NOT NULL THEN
            RAISE EXCEPTION 'an order starts as AWAITING_BUYER_EVIDENCE'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.public_id, NEW.buyer_user_id, NEW.seller_user_id, NEW.listing_id, NEW.product_id,
        NEW.product_version_id, NEW.listing_type, NEW.source_license_id, NEW.amount_paise,
        NEW.currency, NEW.payment_route, NEW.hold_token, NEW.licence_type_code,
        NEW.licence_type_policy_version, NEW.reward_config_snapshot, NEW.reward_policy_version,
        NEW.purchase_reward_paise, NEW.seller_bonus_paise, NEW.order_policy_version,
        NEW.fee_policy_version, NEW.consent_policy_version, NEW.locked_at,
        NEW.lock_expires_at, NEW.created_at)
       IS DISTINCT FROM
       (OLD.public_id, OLD.buyer_user_id, OLD.seller_user_id, OLD.listing_id, OLD.product_id,
        OLD.product_version_id, OLD.listing_type, OLD.source_license_id, OLD.amount_paise,
        OLD.currency, OLD.payment_route, OLD.hold_token, OLD.licence_type_code,
        OLD.licence_type_policy_version, OLD.reward_config_snapshot, OLD.reward_policy_version,
        OLD.purchase_reward_paise, OLD.seller_bonus_paise, OLD.order_policy_version,
        OLD.fee_policy_version, OLD.consent_policy_version, OLD.locked_at,
        OLD.lock_expires_at, OLD.created_at) THEN
        RAISE EXCEPTION 'the facts of order % never change', OLD.public_id
            USING ERRCODE = 'check_violation';
    END IF;
    IF consumer_api THEN
        IF NEW.buyer_evidence_status IS DISTINCT FROM OLD.buyer_evidence_status
           AND NEW.buyer_evidence_status <> 'SUBMITTED' THEN
            RAISE EXCEPTION 'the consumer API may only mark evidence submitted'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF NEW.seller_evidence_status IS DISTINCT FROM OLD.seller_evidence_status
           AND NEW.seller_evidence_status <> 'SUBMITTED' THEN
            RAISE EXCEPTION 'the consumer API may only mark evidence submitted'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        IF OLD.status IN ('COMPLETED', 'REJECTED', 'EXPIRED', 'CANCELLED') THEN
            RAISE EXCEPTION 'order % is closed', OLD.public_id
                USING ERRCODE = 'check_violation';
        END IF;
        IF consumer_api AND NOT (OLD.status = 'AWAITING_BUYER_EVIDENCE'
                                 AND NEW.status = 'CANCELLED') THEN
            RAISE EXCEPTION 'the consumer API may not change this order status'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF NOT (
            (OLD.status = 'AWAITING_BUYER_EVIDENCE' AND NEW.status IN
                ('AWAITING_SELLER_EVIDENCE', 'EXPIRED', 'CANCELLED', 'FROZEN'))
            OR (OLD.status = 'AWAITING_SELLER_EVIDENCE' AND NEW.status IN
                ('VERIFYING', 'CANCELLED', 'FROZEN'))
            OR (OLD.status = 'VERIFYING' AND NEW.status IN
                ('UNDER_REVIEW', 'COMPLETED', 'CANCELLED', 'FROZEN'))
            OR (OLD.status = 'UNDER_REVIEW' AND NEW.status IN
                ('COMPLETED', 'REJECTED', 'CANCELLED', 'FROZEN'))
            OR (OLD.status = 'FROZEN' AND (NEW.status = OLD.frozen_from_status
                                           OR NEW.status IN ('REJECTED', 'CANCELLED')))
        ) THEN
            RAISE EXCEPTION 'order % cannot move from % to %', OLD.public_id, OLD.status,
                NEW.status USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.status = 'AWAITING_SELLER_EVIDENCE' AND NEW.buyer_evidence_status <> 'ACCEPTED' THEN
            RAISE EXCEPTION 'the buyer evidence must be accepted first'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.status = 'VERIFYING' AND NEW.seller_evidence_status <> 'ACCEPTED' THEN
            RAISE EXCEPTION 'the seller evidence must be accepted first'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.status = 'COMPLETED' AND NOT EXISTS (
            SELECT 1 FROM core.payments p WHERE p.order_id = NEW.id) THEN
            RAISE EXCEPTION 'a completed order needs its verified payment record'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""
GUARD_ORDER = _GUARD_ORDER_SQL.replace("__CONSUMER__", _CONSUMER)

_GUARD_SETTLEMENT_SQL = """
CREATE FUNCTION ledger.guard_settlement() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    consumer_api boolean := __CONSUMER__;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'PENDING_BUYER_EVIDENCE' THEN
            RAISE EXCEPTION 'a settlement starts as PENDING_BUYER_EVIDENCE'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.public_id, NEW.order_id, NEW.seller_user_id, NEW.currency,
        NEW.gross_entitlement_paise, NEW.platform_fee_paise, NEW.system_payment_charge_paise,
        NEW.net_entitlement_paise, NEW.fee_policy_version, NEW.created_at)
       IS DISTINCT FROM
       (OLD.public_id, OLD.order_id, OLD.seller_user_id, OLD.currency,
        OLD.gross_entitlement_paise, OLD.platform_fee_paise, OLD.system_payment_charge_paise,
        OLD.net_entitlement_paise, OLD.fee_policy_version, OLD.created_at) THEN
        RAISE EXCEPTION 'settlement amounts never change' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        IF consumer_api AND NOT (OLD.status = 'PENDING_BUYER_EVIDENCE'
                                 AND NEW.status = 'REJECTED') THEN
            RAISE EXCEPTION 'the consumer API may not change this settlement'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF NOT (
            (OLD.status = 'PENDING_BUYER_EVIDENCE' AND NEW.status IN
                ('PENDING_SELLER_EVIDENCE', 'REJECTED', 'FROZEN'))
            OR (OLD.status = 'PENDING_SELLER_EVIDENCE' AND NEW.status IN
                ('VERIFYING', 'REJECTED', 'FROZEN'))
            OR (OLD.status = 'VERIFYING' AND NEW.status IN
                ('UNDER_REVIEW', 'VERIFIED', 'REJECTED', 'FROZEN'))
            OR (OLD.status = 'UNDER_REVIEW' AND NEW.status IN ('VERIFIED', 'REJECTED', 'FROZEN'))
            OR (OLD.status = 'FROZEN' AND NEW.status IN ('VERIFIED', 'REJECTED'))
            OR (OLD.status = 'VERIFIED' AND NEW.status = 'COMPLETED')
            OR (OLD.status = 'COMPLETED' AND NEW.status = 'REVERSED')
        ) THEN
            RAISE EXCEPTION 'settlement cannot move from % to %', OLD.status, NEW.status
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""
GUARD_SETTLEMENT = _GUARD_SETTLEMENT_SQL.replace("__CONSUMER__", _CONSUMER)

_GUARD_DESTINATION_SQL = """
CREATE FUNCTION core.guard_payout_destination() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    kept integer;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'ACTIVE' THEN
            RAISE EXCEPTION 'a destination starts as ACTIVE' USING ERRCODE = 'check_violation';
        END IF;
        -- Serialize one seller's inserts so the limit holds under concurrency.
        PERFORM pg_advisory_xact_lock(hashtextextended('destinations:' || NEW.seller_user_id, 0));
        SELECT count(*) INTO kept FROM core.payout_destinations
        WHERE seller_user_id = NEW.seller_user_id AND status <> 'REMOVED';
        IF kept >= 5 THEN
            RAISE EXCEPTION 'a seller keeps at most 5 payment destinations'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.public_id, NEW.seller_user_id, NEW.type, NEW.beneficiary_name,
        NEW.account_number_encrypted, NEW.account_last4, NEW.ifsc, NEW.upi_vpa_encrypted,
        NEW.upi_vpa_masked, NEW.qr_upload_id, NEW.data_key_version, NEW.destination_hash,
        NEW.hmac_key_version, NEW.created_at)
       IS DISTINCT FROM
       (OLD.public_id, OLD.seller_user_id, OLD.type, OLD.beneficiary_name,
        OLD.account_number_encrypted, OLD.account_last4, OLD.ifsc, OLD.upi_vpa_encrypted,
        OLD.upi_vpa_masked, OLD.qr_upload_id, OLD.data_key_version, OLD.destination_hash,
        OLD.hmac_key_version, OLD.created_at) THEN
        RAISE EXCEPTION 'payment details never change; add a new destination'
            USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.status = 'REMOVED' AND NEW.status <> 'REMOVED' THEN
        RAISE EXCEPTION 'a removed destination stays removed' USING ERRCODE = 'check_violation';
    END IF;
    -- D-064 item 2e: never remove a destination an open order's frozen instruction uses.
    IF NEW.status = 'REMOVED' AND OLD.status <> 'REMOVED' AND EXISTS (
        SELECT 1 FROM core.manual_payment_instructions i
        JOIN core.orders o ON o.id = i.order_id
        WHERE i.destination_id = NEW.id AND o.status IN (__OPEN__)) THEN
        RAISE EXCEPTION 'an open order uses this destination' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""
GUARD_DESTINATION = _GUARD_DESTINATION_SQL.replace(
    "__OPEN__", ", ".join(repr(s) for s in OPEN_ORDER_STATUSES)
)

# D-065: a capacity credit is positive and not tied to a lot; its reversal repeats the credit's
# user and negates its amount exactly, once (the unique source index), and only after it.
GUARD_CAPACITY_CREDIT = """
CREATE FUNCTION ledger.guard_capacity_credit() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    credited ledger.resale_capacity_adjustments%ROWTYPE;
BEGIN
    IF NEW.source_type IN ('SELLER_SALE_REWARD_REVERSAL', 'REFERRAL_COMMISSION_REVERSAL') THEN
        SELECT * INTO credited FROM ledger.resale_capacity_adjustments
        WHERE source_type = replace(NEW.source_type, '_REVERSAL', '')
          AND source_ref = NEW.source_ref;
        IF NOT FOUND OR credited.user_id <> NEW.user_id
           OR credited.amount_paise <> -NEW.amount_paise THEN
            RAISE EXCEPTION 'a capacity reversal must negate its credit exactly'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_SUBMISSION = """
CREATE FUNCTION core.guard_evidence_submission() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.public_id, NEW.order_id, NEW.submitted_by_user_id, NEW.role, NEW.version_no,
        NEW.supersedes_id, NEW.payment_route, NEW.amount_claimed_paise, NEW.utr_reference,
        NEW.utr_normalized, NEW.upload_id, NEW.created_at)
       IS DISTINCT FROM
       (OLD.public_id, OLD.order_id, OLD.submitted_by_user_id, OLD.role, OLD.version_no,
        OLD.supersedes_id, OLD.payment_route, OLD.amount_claimed_paise, OLD.utr_reference,
        OLD.utr_normalized, OLD.upload_id, OLD.created_at) THEN
        RAISE EXCEPTION 'submitted evidence never changes; submit a new version'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
        (OLD.status = 'SUBMITTED' AND NEW.status IN ('ACCEPTED', 'REJECTED'))
        OR (OLD.status = 'ACCEPTED' AND NEW.status = 'SUPERSEDED')
    ) THEN
        RAISE EXCEPTION 'evidence cannot move from % to %', OLD.status, NEW.status
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""


def _create_guards() -> None:
    op.execute(
        balance_view(
            "ledger.reward_balances",
            "ledger.reward_ledger",
            group_by="user_id",
            amount_column="amount_paise",
        )
    )
    op.execute(owned_by_migrator("VIEW", "ledger.reward_balances"))
    op.execute("REVOKE ALL ON ledger.reward_balances FROM PUBLIC")
    for statement in (
        GUARD_ORDER,
        GUARD_SETTLEMENT,
        GUARD_DESTINATION,
        GUARD_SUBMISSION,
        GUARD_CAPACITY_CREDIT,
    ):
        op.execute(statement)
    op.execute(
        "CREATE TRIGGER trg_core_orders_guard BEFORE INSERT OR UPDATE ON core.orders "
        "FOR EACH ROW EXECUTE FUNCTION core.guard_order()"
    )
    op.execute(
        "CREATE TRIGGER trg_ledger_settlements_guard BEFORE INSERT OR UPDATE ON ledger.settlements "
        "FOR EACH ROW EXECUTE FUNCTION ledger.guard_settlement()"
    )
    op.execute(
        "CREATE TRIGGER trg_core_payout_destinations_guard BEFORE INSERT OR UPDATE "
        "ON core.payout_destinations FOR EACH ROW EXECUTE FUNCTION core.guard_payout_destination()"
    )
    op.execute(
        "CREATE TRIGGER trg_core_payment_evidence_submissions_guard BEFORE UPDATE "
        "ON core.payment_evidence_submissions FOR EACH ROW "
        "EXECUTE FUNCTION core.guard_evidence_submission()"
    )
    op.execute(
        "CREATE TRIGGER trg_ledger_resale_capacity_adjustments_credit BEFORE INSERT "
        "ON ledger.resale_capacity_adjustments FOR EACH ROW "
        "EXECUTE FUNCTION ledger.guard_capacity_credit()"
    )
    for function in FUNCTIONS:
        op.execute(owned_by_migrator("FUNCTION", function))
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
    for table in APPEND_ONLY:
        for statement in append_only_guard(table):
            op.execute(statement)


# ---- grants -------------------------------------------------------------------------------
def _grant(privileges: str, table: str, *grantees: str) -> None:
    op.execute(f"GRANT {privileges} ON {table} TO {', '.join(grantees)}")


_DESTINATION_PUBLIC = (
    "id, public_id, seller_user_id, type, account_last4, ifsc, upi_vpa_masked, qr_upload_id, "
    "status, status_changed_at, created_at, updated_at"
)
_INSTRUCTION_PUBLIC = (
    "id, order_id, destination_id, seller_user_id, route, beneficiary_name, account_last4, ifsc, "
    "upi_vpa_masked, qr_upload_id, amount_paise, order_public_id, expires_at, created_at"
)
_FILE_PUBLIC = (
    "id, upload_id, purpose, order_id, uploader_user_id, bucket, object_key, mime_type_detected, "
    "size_bytes, sha256, phash, status, scan_status, rejection_reason, created_at"
)
_OCR_REPORTING = (
    "id, evidence_file_id, engine, engine_version, status, utr_confidence, amount_confidence, "
    "route_value, route_confidence, provider, mean_confidence, created_at"
)


def _grants() -> None:
    for table in TABLES:
        op.execute(owned_by_migrator("TABLE", table))
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
        _grant("SELECT", table, ADMIN)
    _grant("SELECT", "ledger.reward_balances", APP, ADMIN, READONLY)

    # ---- consumer API: order creation, evidence, cancellation, destinations ------------
    _grant(
        "SELECT, INSERT (id, public_id, seller_user_id, type, beneficiary_name, "
        "account_number_encrypted, account_last4, ifsc, upi_vpa_encrypted, upi_vpa_masked, "
        "qr_upload_id, data_key_version, destination_hash, hmac_key_version), "
        "UPDATE (status, status_changed_at, health_count_since, updated_at)",
        "core.payout_destinations",
        APP,
    )
    _grant("SELECT, INSERT, DELETE", "core.listing_payment_destinations", APP)
    _grant(
        "SELECT, INSERT (id, public_id, buyer_user_id, seller_user_id, listing_id, product_id, "
        "product_version_id, listing_type, source_license_id, amount_paise, payment_route, "
        "hold_token, licence_type_code, licence_type_policy_version, reward_config_snapshot, "
        "reward_policy_version, purchase_reward_paise, seller_bonus_paise, order_policy_version, "
        "consent_policy_version, "
        "fee_policy_version, lock_expires_at), "
        "UPDATE (status, buyer_evidence_status, seller_evidence_status, cancelled_at, updated_at)",
        "core.orders",
        APP,
    )
    for table in (
        "core.destination_health_events",
        "core.order_status_history",
        "core.order_cancellations",
        "core.manual_payment_instructions",
        "core.seller_payment_statements",
        "core.review_case_evidence",
        "ledger.settlement_events",
    ):
        _grant("SELECT, INSERT", table, APP)
    _grant("INSERT", "core.payment_verification_events", APP)
    _grant(f"SELECT ({_FILE_PUBLIC})", "core.evidence_files", APP)
    _grant(
        "SELECT, INSERT (id, public_id, order_id, submitted_by_user_id, role, version_no, "
        "supersedes_id, payment_route, amount_claimed_paise, utr_reference, utr_normalized, "
        "upload_id)",
        "core.payment_evidence_submissions",
        APP,
    )
    _grant(
        "SELECT (id, order_id, adapter, result, created_at)",
        "core.transaction_verification_records",
        APP,
    )
    _grant(
        "SELECT (id, public_id, order_id, status, requested_party, request_note, opened_at, "
        "closed_at), INSERT (id, public_id, order_id, priority, reasons)",
        "core.payment_review_cases",
        APP,
    )
    _grant("SELECT (id, public_id, order_id, amount_paise, verified_at)", "core.payments", APP)
    for table in (
        "core.owned_items",
        "core.reward_overrides",
        "ledger.reward_ledger",
        "ledger.behaviour_events",
    ):
        _grant("SELECT", table, APP)
    _grant(
        "SELECT, INSERT (id, public_id, order_id, seller_user_id, gross_entitlement_paise, "
        "platform_fee_paise, system_payment_charge_paise, net_entitlement_paise, "
        "fee_policy_version), UPDATE (status, updated_at)",
        "ledger.settlements",
        APP,
    )
    _grant("INSERT (order_id, declared_extension)", "core.uploads", APP)

    # ---- admin role: staff decisions (P10) and the P6 workers (verification, timers) ---
    _grant(
        "UPDATE (status, status_changed_at, health_count_since, updated_at)",
        "core.payout_destinations",
        ADMIN,
    )
    _grant(
        "UPDATE (status, frozen_from_status, buyer_evidence_status, seller_evidence_status, "
        "buyer_evidence_accepted_at, seller_evidence_clock_started_at, "
        "seller_evidence_accepted_at, verified_at, completed_at, cancelled_at, expired_at, "
        "rejected_at, updated_at)",
        "core.orders",
        ADMIN,
    )
    for table in (
        "core.destination_health_events",
        "core.order_status_history",
        "core.order_cancellations",
        "core.transaction_verification_records",
        "core.payment_verification_events",
        "core.payments",
        "core.reward_overrides",
        "ledger.reward_ledger",
        "ledger.settlement_events",
        "ledger.behaviour_events",
        "core.fraud_signals",
    ):
        _grant("INSERT", table, ADMIN)
    _grant(
        "UPDATE (status, rejection_reason, decided_at)", "core.payment_evidence_submissions", ADMIN
    )
    _grant(
        "INSERT, UPDATE (status, priority, reasons, requested_party, request_note, "
        "assigned_staff_id, closed_at, decision_reason)",
        "core.payment_review_cases",
        ADMIN,
    )
    _grant(
        "INSERT, UPDATE (access_status, last_authorization_check_at, updated_at, revoked_at)",
        "core.owned_items",
        ADMIN,
    )
    _grant("UPDATE (status, updated_at)", "ledger.settlements", ADMIN)
    _grant(
        "INSERT, UPDATE (status, decision, reason, decided_by, decided_at)",
        "core.admin_intervention_cases",
        ADMIN,
    )
    # P5 licence tables: P6 finalization issues licences and transfers (D-049 item 7).
    _grant("INSERT, UPDATE (status, updated_at)", "core.licenses", ADMIN)
    _grant("INSERT", "core.license_status_events", ADMIN)
    _grant("INSERT", "core.licence_transfer_events", ADMIN)

    # ---- reporting: no encrypted payment data, scan details, payee text or signal details
    for table in TABLES:
        if table in {
            "core.payout_destinations",
            "core.manual_payment_instructions",
            "core.evidence_files",
            "core.evidence_ocr_results",
            "core.fraud_signals",
        }:
            continue
        _grant("SELECT", table, READONLY)
    _grant(f"SELECT ({_DESTINATION_PUBLIC})", "core.payout_destinations", READONLY)
    _grant(f"SELECT ({_INSTRUCTION_PUBLIC})", "core.manual_payment_instructions", READONLY)
    _grant(f"SELECT ({_FILE_PUBLIC})", "core.evidence_files", READONLY)
    _grant(f"SELECT ({_OCR_REPORTING})", "core.evidence_ocr_results", READONLY)
    _grant(
        "SELECT (id, order_id, user_id, related_user_id, signal_code, severity, blocking, "
        "score, created_at)",
        "core.fraud_signals",
        READONLY,
    )

    # ---- media-processor: evidence results only (D-034) ----------------------------------
    for table in (
        "core.evidence_files",
        "core.evidence_ocr_results",
        "core.evidence_integrity_results",
    ):
        _grant("INSERT", table, MEDIA)
    _grant("SELECT (id, upload_id)", "core.payment_evidence_submissions", MEDIA)
    _grant("SELECT (id, upload_id)", "core.review_case_evidence", MEDIA)
    _grant("SELECT (id, qr_upload_id)", "core.payout_destinations", MEDIA)


def _seed_policies() -> None:
    bind = op.get_bind()
    for key, params, reason in POLICIES:
        existing = bind.execute(
            sa.text("SELECT 1 FROM core.policy_versions WHERE policy_key = :key"), {"key": key}
        ).first()
        if existing is not None:
            continue
        payload = json.dumps(params, sort_keys=True)
        bind.execute(
            sa.text(
                "INSERT INTO core.policy_versions (policy_key, version, params, effective_from, "
                "approved_by, reason) VALUES (:key, 1, CAST(:params AS jsonb), now(), :actor, "
                ":reason)"
            ),
            {"key": key, "params": payload, "actor": SEED_ACTOR, "reason": reason},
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
                "after": json.dumps({"version": 1, "params": params}, sort_keys=True),
                "reason": reason,
            },
        )


P5_ADJUSTMENT_SOURCES = ("SELLER_OVERPAYMENT",)
CREDIT_SOURCES = ("SELLER_SALE_REWARD", "REFERRAL_COMMISSION")
DEDUCTION_SOURCES = (
    "SELLER_OVERPAYMENT",
    "SELLER_SALE_REWARD_REVERSAL",
    "REFERRAL_COMMISSION_REVERSAL",
)


def _extend_capacity_sources() -> None:
    """D-065: capacity credits for the seller's Rs 5 sale reward (P6) and confirmed referral
    commission (P7), and their exact reversals, as append-only pool-credit adjustments."""
    table = "resale_capacity_adjustments"
    op.drop_constraint(op.f(f"ck_{table}_source_type"), table, schema="ledger", type_="check")
    op.create_check_constraint(
        op.f(f"ck_{table}_source_type"),
        table,
        f"source_type IS NULL OR {_in('source_type', (*CREDIT_SOURCES, *DEDUCTION_SOURCES))}",
        schema="ledger",
    )
    op.create_check_constraint(
        op.f(f"ck_{table}_source_sign"),
        table,
        "source_type IS NULL OR (lot_id IS NULL AND adjustment_kind = 'DELTA' AND ("
        f"({_in('source_type', CREDIT_SOURCES)} AND amount_paise > 0) OR "
        f"({_in('source_type', DEDUCTION_SOURCES)} AND amount_paise < 0)))",
        schema="ledger",
    )


def upgrade() -> None:
    _create_destinations_and_orders()
    _alter_uploads()
    _create_evidence()
    _create_verification()
    _create_ledgers()
    _extend_capacity_sources()
    _add_order_references()
    _create_guards()
    _grants()
    _seed_policies()


def downgrade() -> None:
    table = "resale_capacity_adjustments"
    op.execute(f"DROP TRIGGER IF EXISTS trg_ledger_{table}_credit ON ledger.{table}")
    op.drop_constraint(op.f(f"ck_{table}_source_sign"), table, schema="ledger", type_="check")
    op.drop_constraint(op.f(f"ck_{table}_source_type"), table, schema="ledger", type_="check")
    op.create_check_constraint(
        op.f(f"ck_{table}_source_type"),
        table,
        f"source_type IS NULL OR {_in('source_type', P5_ADJUSTMENT_SOURCES)}",
        schema="ledger",
    )
    for table, _, name in reversed(ORDER_REFERENCES):
        schema, table_name = table.split(".")
        op.drop_constraint(op.f(name), table_name, schema=schema, type_="foreignkey")
    op.execute("DROP VIEW IF EXISTS ledger.reward_balances")
    op.execute(f"REVOKE ALL ON core.licenses FROM {ADMIN}")
    op.execute(f"GRANT SELECT ON core.licenses TO {ADMIN}")
    op.execute(f"REVOKE INSERT ON core.license_status_events FROM {ADMIN}")
    op.execute(f"REVOKE INSERT ON core.licence_transfer_events FROM {ADMIN}")
    op.execute(f"REVOKE INSERT (order_id) ON core.uploads FROM {APP}")
    # The uploads -> orders reference goes first so the P6 tables can be dropped; the payment
    # uploads themselves can only go once nothing references them any more.
    op.drop_index("ix_uploads_order_id", table_name="uploads", schema="core")
    op.drop_constraint(
        op.f("fk_uploads_order_id_orders"), "uploads", schema="core", type_="foreignkey"
    )
    for table in reversed(TABLES):
        schema, name = table.split(".")
        op.drop_table(name, schema=schema)
    for function in reversed(FUNCTIONS):
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    op.execute(
        "DELETE FROM core.uploads WHERE purpose IN "
        "('PAYMENT_EVIDENCE', 'ADDITIONAL_EVIDENCE', 'PAYMENT_QR')"
    )
    op.drop_constraint(op.f("ck_uploads_purpose_target"), "uploads", schema="core", type_="check")
    op.drop_constraint(op.f("ck_uploads_purpose"), "uploads", schema="core", type_="check")
    op.create_check_constraint(
        op.f("ck_uploads_purpose"),
        "uploads",
        _in(
            "purpose",
            ("PRODUCT_FILE", "RIGHTS_EVIDENCE", "PAYMENT_EVIDENCE", "ADDITIONAL_EVIDENCE"),
        ),
        schema="core",
    )
    op.alter_column("uploads", "product_id", nullable=False, schema="core")
    op.drop_column("uploads", "order_id", schema="core")
    op.drop_column("uploads", "declared_extension", schema="core")
    # The seeded policy and audit rows stay: both tables are append-only by design.
