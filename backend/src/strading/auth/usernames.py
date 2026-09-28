"""Reserved usernames (Q-039, D-065/D-067): names that could impersonate STrading staff, the
system or the platform are refused at sign-up, after normalization, by the backend alone.

The list is the versioned ``usernames.reserved`` policy (a missing or invalid policy fails
closed). A refusal is the same ``USERNAME_UNAVAILABLE`` as a taken name, so the list is never
revealed. D-043 still applies (format, case-insensitive uniqueness through ``citext``); existing
usernames are never renamed by this check.

**Normalization** (before matching): case folding; look-alike digits mapped to letters
(0→o, 1→i or 1→l, 3→e, 4→a, 5→s, 7→t, both readings of 1 tried); underscores separate parts
and are removed for the whole-name comparison.

**Matching:**
* ``prefix_terms`` (distinctive staff and platform words: admin, support, moderator, staff,
  system, security, official, superadmin, strading …) are refused when the name, or any part
  of it, equals, starts with or ends with the term (``adm1n_help``, ``StradingSupport``);
* ``token_terms`` (common short words: mod, help, root, trading, platform, team) are refused
  only when the whole name or one part equals the term, so ``model`` or ``helpful`` stay free.
"""

from __future__ import annotations

import logging
from typing import Annotated, Final

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from strading.core.errors import AppError, ErrorCode
from strading.runtime_config import get_current_policy

logger = logging.getLogger(__name__)

RESERVED_USERNAMES_KEY: Final = "usernames.reserved"
Term = Annotated[str, StringConstraints(pattern=r"^[a-z]{2,30}$")]
_LOOK_ALIKES_I: Final = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t"})
_LOOK_ALIKES_L: Final = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a", "5": "s", "7": "t"})


class ReservedUsernames(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    prefix_terms: list[Term] = Field(min_length=1)
    token_terms: list[Term] = Field(default_factory=list)


def _variants(username: str) -> set[str]:
    folded = username.casefold()
    return {folded.translate(_LOOK_ALIKES_I), folded.translate(_LOOK_ALIKES_L)}


def is_reserved(username: str, rules: ReservedUsernames) -> bool:
    """Whether ``username`` imitates a reserved identity (see the module docstring)."""
    for variant in _variants(username):
        whole = variant.replace("_", "")
        parts = [part for part in variant.split("_") if part]
        candidates = [whole, *parts]
        for term in rules.prefix_terms:
            if any(c == term or c.startswith(term) or c.endswith(term) for c in candidates):
                return True
        if any(c == term for term in rules.token_terms for c in candidates):
            return True
    return False


async def reserved_usernames(session: AsyncSession) -> ReservedUsernames:
    current = await get_current_policy(session, RESERVED_USERNAMES_KEY)
    rules = None
    if current is not None:
        try:
            rules = ReservedUsernames.model_validate(current[1])
        except ValidationError:
            rules = None
    if rules is None:
        # Fail closed: never sign up without the impersonation check.
        logger.error("reserved_usernames_policy_unavailable")
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return rules


async def check_username_allowed(session: AsyncSession, username: str) -> None:
    if is_reserved(username, await reserved_usernames(session)):
        raise AppError(ErrorCode.USERNAME_UNAVAILABLE)
