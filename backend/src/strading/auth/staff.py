"""Staff principals for service-layer use cases (D-031; D-049 item 5; owner D-080 item 1).

Staff are separate identities, never consumer accounts (§36). The admin identity, its
sessions and MFA arrive with the admin API in P10, which will build a ``StaffPrincipal`` for
each authenticated staff request. Until then, staff use cases exist at the service layer only,
with **no endpoint**, and authorize the principal they are given.

**Two staff roles (owner, D-080 item 1).** ``SUPER_ADMIN`` is the only active role and controls
every staff use case. ``ADMIN`` exists for later delegation only: it is a valid identity but
authorizes nothing until the owner assigns ADMIN permissions after production readiness.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from strading.audit.writer import Actor
from strading.core.errors import AppError, ErrorCode

StaffRole = Literal["ADMIN", "SUPER_ADMIN"]
STAFF_ROLES: Final = frozenset({"ADMIN", "SUPER_ADMIN"})

# D-080 item 1: every staff use case is SUPER_ADMIN-controlled; no ADMIN permission is active.
SUPER_ADMIN_ONLY: Final[frozenset[StaffRole]] = frozenset({"SUPER_ADMIN"})
MODERATION_ROLES: Final[frozenset[StaffRole]] = SUPER_ADMIN_ONLY


@dataclass(frozen=True, slots=True)
class StaffPrincipal:
    """An authenticated staff member. ``staff_id`` is the staff public ID (P10 prefix)."""

    staff_id: str
    roles: frozenset[StaffRole]

    def __post_init__(self) -> None:
        if not self.staff_id.strip() or len(self.staff_id) > 32:
            raise ValueError("A staff principal needs a staff ID of at most 32 characters.")
        if not self.roles or not self.roles <= STAFF_ROLES:
            raise ValueError("A staff principal needs at least one known staff role.")

    @property
    def actor(self) -> Actor:
        return Actor("ADMIN", self.staff_id)


def require_staff_role(principal: object, allowed: frozenset[StaffRole]) -> StaffPrincipal:
    """The principal if it is staff with one of ``allowed`` roles; ``FORBIDDEN`` otherwise.

    Anything that is not a ``StaffPrincipal`` (a consumer ``AuthContext``, ``None``) is
    refused: consumer identities never carry staff permissions (D-031)."""
    if not isinstance(principal, StaffPrincipal) or not (principal.roles & allowed):
        raise AppError(ErrorCode.FORBIDDEN)
    return principal
