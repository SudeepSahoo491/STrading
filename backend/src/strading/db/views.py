"""Read-only database views used in queries (created by migrations, never by the ORM).

They live on their own ``MetaData`` so ``Base.metadata`` (and the model/schema comparison
test) never treats them as tables.
"""

from __future__ import annotations

from sqlalchemy import Column, DateTime, Integer, MetaData, String, Table
from sqlalchemy.dialects.postgresql import UUID

_views = MetaData()

# Migration 0009 (D-074): a commission's status is its latest event (append-only history).
commission_statuses = Table(
    "referral_commission_statuses",
    _views,
    Column("commission_id", UUID(as_uuid=True)),
    Column("status", String(16)),
    Column("status_at", DateTime(timezone=True)),
    schema="ledger",
)

# Migration 0009 (D-073): USABLE, LOCKED or REVOKED, from the grant's latest event.
grant_states = Table(
    "promotion_grant_states",
    _views,
    Column("grant_id", UUID(as_uuid=True)),
    Column("state", String(16)),
    Column("last_seq_no", Integer),
    Column("state_at", DateTime(timezone=True)),
    schema="ledger",
)
