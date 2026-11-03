"""Write audit entries inside the caller's business transaction.

Snapshots are masked with the same rules as logs (§67: sensitive fields masked), and the
request/correlation ID is taken from the request context. The insert deliberately uses no
RETURNING: the consumer API role may append audit rows but never read them.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.core.ids import uuid7
from strading.core.masking import mask_mapping
from strading.core.request_context import get_audit_client, get_request_id
from strading.db.models.audit import AuditLog

ActorType = Literal["USER", "ADMIN", "SYSTEM"]


@dataclass(frozen=True, slots=True)
class Actor:
    actor_type: ActorType
    actor_id: str | None

    @classmethod
    def system(cls, name: str) -> Actor:
        return cls("SYSTEM", f"system:{name}")


def _snapshot(data: Mapping[str, Any] | None) -> dict[str, Any] | None:
    return None if data is None else mask_mapping(data)


async def record_audit(
    session: AsyncSession,
    *,
    actor: Actor,
    action: str,
    resource_type: str,
    resource_id: str | None = None,
    before: Mapping[str, Any] | None = None,
    after: Mapping[str, Any] | None = None,
    reason: str | None = None,
    ip_coarse: str | None = None,
    user_agent_hash: str | None = None,
) -> uuid.UUID:
    """Append one audit entry. Chain fields are assigned by the database trigger."""
    audit_id = uuid7()
    client = get_audit_client()
    if client is not None:
        after = {**(after or {}), "staff_client": client}
    await session.execute(
        insert(AuditLog).values(
            id=audit_id,
            actor_type=actor.actor_type,
            actor_id=actor.actor_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            before_snapshot=_snapshot(before),
            after_snapshot=_snapshot(after),
            reason=reason,
            request_id=get_request_id(),
            ip_coarse=ip_coarse,
            user_agent_hash=user_agent_hash,
        )
    )
    return audit_id
