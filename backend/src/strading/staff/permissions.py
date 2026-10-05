"""Staff capabilities: the one place that decides what a staff member may do (owner D-080
item 1, D-083 item 1; SECURITY_MODEL §4; engineering D-087).

* Every admin endpoint names exactly one capability (and whether it needs a fresh step-up); the
  admin API checks it centrally before the handler runs, so no route carries role logic.
* ``SUPER_ADMIN`` holds every capability.
* ``ADMIN`` holds only capabilities **delegated** to that account, read from the append-only
  ``core.admin_capability_grants`` (data-driven and audited) **and** listed in
  ``DELEGABLE``. ``DELEGABLE`` is empty: the owner delegates nothing in P10 (D-083 item 1), so
  every ADMIN is refused everything. A later delegation is an owner decision that adds the
  capability here; the grant itself is then a recorded, step-up action of the Super Admin.
* Some capabilities can never be delegated (``NEVER_DELEGABLE``): the private balance override
  is never available to ADMIN (D-080 item 3), and staff management, configuration, feature
  flags and the global reward policy stay with the Super Admin (D-083 item 6).

The service-layer use cases keep their own check (``auth.staff.require_staff_role``), so a
delegation must also widen the use case's roles, deliberately: two independent checks.
"""

from __future__ import annotations

import uuid
from typing import Final, Literal, get_args

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import record_audit
from strading.auth.staff import SUPER_ADMIN_ONLY, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.db.models.staff import AdminCapabilityGrant
from strading.staff.records import clean_reason, staff_by_public_id

Capability = Literal[
    "dashboard.read",
    "system.read",
    "users.read",
    "users.manage",
    "users.reveal_phone",
    "freezes.manage",
    "products.read",
    "moderation.manage",
    "listings.read",
    "orders.read",
    "payments.read",
    "payments.decide",
    "refunds.read",
    "refunds.manage",
    "penalties.manage",
    "rewards.read",
    "reward_overrides.manage",
    "reward_policy.manage",
    "adjustments.read",
    "adjustments.manage",
    "private_overrides.manage",
    "licences.read",
    "owned_items.read",
    "reports.manage",
    "reviews.manage",
    "fraud.read",
    "fraud.manage",
    "behaviour.read",
    "behaviour.manage",
    "referrals.read",
    "referrals.manage",
    "support.read",
    "support.manage",
    "notifications.manage",
    "audit.read",
    "config.read",
    "config.manage",
    "feature_flags.manage",
    "staff.read",
    "staff.manage",
]
ALL_CAPABILITIES: Final[frozenset[str]] = frozenset(get_args(Capability))
NEVER_DELEGABLE: Final[frozenset[str]] = frozenset(
    {
        "private_overrides.manage",
        "staff.manage",
        "config.manage",
        "feature_flags.manage",
        "reward_policy.manage",
    }
)
# Owner D-083 item 1: no delegation in P10. Adding a capability here is an owner decision.
DELEGABLE: Final[frozenset[str]] = frozenset()


async def delegated_capabilities(session: AsyncSession, admin_user_id: uuid.UUID) -> frozenset[str]:
    """The capabilities currently granted to an ADMIN (latest event per capability), limited to
    the delegable set."""
    rows = (
        await session.execute(
            select(AdminCapabilityGrant.capability, AdminCapabilityGrant.action)
            .where(AdminCapabilityGrant.admin_user_id == admin_user_id)
            .order_by(AdminCapabilityGrant.seq)
        )
    ).all()
    latest: dict[str, str] = {}
    for capability, action in rows:
        latest[capability] = action
    return frozenset(
        capability
        for capability, action in latest.items()
        if action == "GRANT" and capability in DELEGABLE
    )


async def capabilities_of(
    session: AsyncSession, *, role: str, admin_user_id: uuid.UUID
) -> frozenset[str]:
    if role == "SUPER_ADMIN":
        return ALL_CAPABILITIES
    if role == "ADMIN":
        return await delegated_capabilities(session, admin_user_id)
    return frozenset()


async def has_capability(
    session: AsyncSession, *, role: str, admin_user_id: uuid.UUID, capability: str
) -> bool:
    if capability not in ALL_CAPABILITIES:
        return False  # an unknown capability authorizes nobody
    return capability in await capabilities_of(session, role=role, admin_user_id=admin_user_id)


async def change_delegation(
    session: AsyncSession,
    principal: object,
    *,
    staff_public_id: str,
    capability: str,
    action: Literal["GRANT", "REVOKE"],
    reason: str,
) -> None:
    """Grant or revoke a delegated capability (SUPER_ADMIN, step-up). Refused for every
    capability today: ``DELEGABLE`` is empty until the owner delegates (D-083 item 1)."""
    staff = require_staff_role(principal, SUPER_ADMIN_ONLY)
    reason = clean_reason(reason)
    if capability not in ALL_CAPABILITIES:
        raise AppError(ErrorCode.NOT_FOUND)
    if capability in NEVER_DELEGABLE or capability not in DELEGABLE:
        raise AppError(
            ErrorCode.CONFLICT_STATE,
            "This capability cannot be delegated: the owner has not delegated it to ADMIN.",
        )
    target = await staff_by_public_id(session, staff_public_id)
    if target.role != "ADMIN":
        raise AppError(ErrorCode.CONFLICT_STATE, "Capabilities are delegated to ADMIN accounts.")
    await session.execute(
        pg_insert(AdminCapabilityGrant).values(
            id=uuid7(),
            admin_user_id=target.id,
            capability=capability,
            action=action,
            actor_staff_id=staff.staff_id,
            reason=reason,
        )
    )
    await record_audit(
        session,
        actor=staff.actor,
        action=f"admin.capability_{action.lower()}",
        resource_type="admin_user",
        resource_id=target.public_id,
        after={"capability": capability},
        reason=reason,
    )
