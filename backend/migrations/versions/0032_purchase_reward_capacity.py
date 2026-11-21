"""A purchase reward always raises the buyer's selling capacity (owner decision D-147).

A completed purchase whose licence gives no resale right creates no capacity lot (D-049 item 7):
its price adds nothing. Its purchase reward (never its price) now still raises the buyer's
selling capacity, as a ``PURCHASE_REWARD`` pool credit, once per order:

* ``ledger.resale_capacity_adjustments`` accepts the positive source ``PURCHASE_REWARD``;
* the capacity-source guard requires the order's confirmed, unreversed ``PURCHASE_REWARD`` entry
  in ``ledger.reward_ledger`` for the same buyer and amount, a ``COMPLETED`` order, and no lot
  for that order (a lot already carries its reward), so it can never be counted twice;
* already completed purchases without a lot get their credit now, derived only from the recorded
  reward, each with an audit entry (append-only; nothing is changed or removed).

Revision ID: 0032_purchase_reward_capacity
Revises: 0031_device_keys
Create Date: 2026-11-22
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from strading.core.ids import new_public_id, uuid7

revision: str = "0032_purchase_reward_capacity"
down_revision: str | None = "0031_device_keys"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEED_ACTOR = "system:migration"
REASON = "D-147 (owner, 2026-11-22): a purchase reward raises the buyer's selling capacity"
TABLE = "resale_capacity_adjustments"
# The 0012 lists, unchanged, plus the new credit.
CREDIT_SOURCES_0012 = (
    "SELLER_SALE_REWARD",
    "REFERRAL_COMMISSION",
    "PROMOTIONAL_BONUS",
    "PROMOTIONAL_BONUS_UNLOCK",
    "REFERRAL_MILESTONE",
)
DEDUCTION_SOURCES = (
    "SELLER_OVERPAYMENT",
    "SELLER_SALE_REWARD_REVERSAL",
    "REFERRAL_COMMISSION_REVERSAL",
    "PROMOTIONAL_BONUS_LOCK",
    "PROMOTIONAL_BONUS_REVOCATION",
)
CREDIT_SOURCES = (*CREDIT_SOURCES_0012, "PURCHASE_REWARD")

GUARD = "ledger.guard_capacity_source()"
_TAIL = "    END IF;\n    RETURN NEW;"
BRANCH = """ELSIF NEW.source_type = 'PURCHASE_REWARD' THEN
        IF NOT EXISTS (
            SELECT 1 FROM ledger.reward_ledger r
            JOIN core.orders o ON o.id = r.source_order_id
            WHERE r.source_order_id = NEW.source_ref AND r.user_id = NEW.user_id
              AND o.buyer_user_id = NEW.user_id AND o.status = 'COMPLETED'
              AND r.entry_type = 'PURCHASE_REWARD' AND r.reversal_of IS NULL
              AND r.amount_paise = NEW.amount_paise)
           OR EXISTS (
            SELECT 1 FROM ledger.resale_capacity_lots l WHERE l.source_order_id = NEW.source_ref)
        THEN
            RAISE EXCEPTION 'a purchase-reward credit needs its reward and no lot'
                USING ERRCODE = 'check_violation';
        END IF;
    """

_CANDIDATES = sa.text(
    """
    SELECT r.user_id, r.source_order_id, r.amount_paise, o.public_id
    FROM ledger.reward_ledger r
    JOIN core.orders o ON o.id = r.source_order_id
    WHERE r.entry_type = 'PURCHASE_REWARD' AND r.reversal_of IS NULL AND r.amount_paise > 0
      AND o.status = 'COMPLETED' AND r.user_id = o.buyer_user_id
      AND NOT EXISTS (SELECT 1 FROM ledger.reward_ledger x WHERE x.reversal_of = r.id)
      AND NOT EXISTS (SELECT 1 FROM ledger.resale_capacity_lots l
                      WHERE l.source_order_id = r.source_order_id)
      AND NOT EXISTS (SELECT 1 FROM ledger.resale_capacity_adjustments a
                      WHERE a.source_type = 'PURCHASE_REWARD' AND a.source_ref = r.source_order_id)
    ORDER BY r.created_at, r.id
    """
)


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _capacity_sources(positive: Sequence[str], negative: Sequence[str]) -> None:
    op.drop_constraint(op.f(f"ck_{TABLE}_source_sign"), TABLE, schema="ledger", type_="check")
    op.drop_constraint(op.f(f"ck_{TABLE}_source_type"), TABLE, schema="ledger", type_="check")
    op.create_check_constraint(
        op.f(f"ck_{TABLE}_source_type"),
        TABLE,
        f"source_type IS NULL OR {_in('source_type', (*positive, *negative))}",
        schema="ledger",
    )
    op.create_check_constraint(
        op.f(f"ck_{TABLE}_source_sign"),
        TABLE,
        "source_type IS NULL OR (lot_id IS NULL AND adjustment_kind = 'DELTA' AND ("
        f"({_in('source_type', positive)} AND amount_paise > 0) OR "
        f"({_in('source_type', negative)} AND amount_paise < 0)))",
        schema="ledger",
    )


def _guard_source() -> str:
    source: str = (
        op.get_bind()
        .execute(sa.text(f"SELECT pg_get_functiondef('{GUARD}'::regprocedure)"))
        .scalar_one()
    )
    return source


def upgrade() -> None:
    _capacity_sources(CREDIT_SOURCES, DEDUCTION_SOURCES)
    source = _guard_source()
    if source.count(_TAIL) != 1 or "'PURCHASE_REWARD'" in source:
        raise RuntimeError("guard_capacity_source() is not the expected 0012 version")
    head, tail = source.rsplit(_TAIL, 1)
    op.execute(f"{head}{BRANCH}{_TAIL}{tail}")
    backfill(op.get_bind())


def backfill(conn: sa.Connection) -> int:
    """Credit every completed purchase reward that has no lot and no credit yet; returns how
    many were credited (idempotent: a second run credits nothing)."""
    credited = 0
    for user_id, order_id, amount, order_public_id in conn.execute(_CANDIDATES).all():
        public_id = new_public_id("ADJ")
        conn.execute(
            sa.text(
                "INSERT INTO ledger.resale_capacity_adjustments (id, public_id, user_id, "
                "amount_paise, adjustment_kind, reason, actor_type, source_type, source_ref) "
                "VALUES (:id, :pid, :user, :amount, 'DELTA', :reason, 'SYSTEM', "
                "'PURCHASE_REWARD', :order)"
            ),
            {
                "id": uuid7(),
                "pid": public_id,
                "user": user_id,
                "amount": amount,
                "reason": f"Purchase reward for order {order_public_id}",
                "order": order_id,
            },
        )
        conn.execute(
            sa.text(
                "INSERT INTO audit.audit_logs (actor_type, actor_id, action, resource_type, "
                "resource_id, after_snapshot, reason) VALUES ('SYSTEM', :actor, "
                "'capacity.credit_recorded', 'capacity_adjustment', :rid, "
                "CAST(:after AS jsonb), :reason)"
            ),
            {
                "actor": SEED_ACTOR,
                "rid": public_id,
                "after": json.dumps(
                    {
                        "source": "PURCHASE_REWARD",
                        "source_ref": str(order_id),
                        "order": order_public_id,
                        "amount_paise": amount,
                    },
                    sort_keys=True,
                ),
                "reason": REASON,
            },
        )
        credited += 1
    return credited


def downgrade() -> None:
    # The ledger is append-only: credits already recorded stay, so the downgrade refuses while
    # any exists (an operator decides; nothing is erased silently).
    count = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT count(*) FROM ledger.resale_capacity_adjustments "
                "WHERE source_type = 'PURCHASE_REWARD'"
            )
        )
        .scalar_one()
    )
    if count:
        raise RuntimeError(f"{count} purchase-reward capacity credits exist; refusing downgrade")
    source = _guard_source()
    if BRANCH not in source:
        raise RuntimeError("guard_capacity_source() has no purchase-reward branch")
    op.execute(source.replace(BRANCH, "", 1))
    _capacity_sources(CREDIT_SOURCES_0012, DEDUCTION_SOURCES)
