"""Verify the audit hash chain (D-025).

Detects any in-place edit (hash mismatch), deleted or inserted middle rows (position gap or
``prev_hash`` mismatch) and reordering. It cannot detect removal of the newest rows or a full
rewrite of the chain by a database superuser; the daily digest exported to a locked bucket
(D-025, Phase 12) closes that gap.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from strading.db.models.audit import GENESIS_HASH

_BATCH_SQL = text(
    "SELECT chain_position, prev_hash, row_hash, audit.compute_row_hash(prev_hash, "
    "chain_position, id, created_at, actor_type, actor_id, action, resource_type, "
    "resource_id, before_snapshot, after_snapshot, reason, request_id, ip_coarse, "
    "user_agent_hash) AS expected_hash FROM audit.audit_logs "
    "WHERE chain_position > :after ORDER BY chain_position LIMIT :limit"
)


@dataclass(frozen=True, slots=True)
class ChainVerification:
    ok: bool
    rows_checked: int
    first_bad_position: int | None = None
    problem: str | None = None


async def verify_audit_chain(session: AsyncSession, *, batch_size: int = 1000) -> ChainVerification:
    expected_position = 1
    previous_hash = GENESIS_HASH
    checked = 0
    while True:
        rows = (
            await session.execute(_BATCH_SQL, {"after": expected_position - 1, "limit": batch_size})
        ).all()
        if not rows:
            return ChainVerification(ok=True, rows_checked=checked)
        for position, prev_hash, row_hash, expected_hash in rows:
            if position != expected_position:
                return ChainVerification(False, checked, expected_position, "missing row")
            if prev_hash != previous_hash:
                return ChainVerification(False, checked, position, "broken link")
            if row_hash != expected_hash:
                return ChainVerification(False, checked, position, "content altered")
            previous_hash = row_hash
            expected_position += 1
            checked += 1
