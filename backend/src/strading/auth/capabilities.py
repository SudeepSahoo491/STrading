"""Consumer capabilities and the terms gate (PDF §0A, §4; D-031).

Consumers never choose a role. Three capabilities, ``can_buy``, ``can_sell`` and
``can_create``, are derived on every request from:

1. **account status:** only ``ACTIVE`` accounts have any capability;
2. **terms acceptance** (§0A): each capability needs the current version of certain
   documents. Which documents, and their current versions, come from the versioned policy
   ``consent.requirements`` (published through runtime configuration, D-032). The code holds
   no document list or version, because the legal texts and their mapping are owner and
   legal decisions (Q-040). **If no policy is published, every capability is off** (fail
   closed);
3. **restrictions:** behaviour restrictions and open blocking cases arrive in P8 through
   ``restricted_capabilities``.

Policy parameters (validated on read; a malformed policy also fails closed)::

    {"documents": {"TERMS": "2026-10", "PRIVACY": "2026-10", ...},
     "capabilities": {"can_buy": ["TERMS", ...], "can_sell": [...], "can_create": [...]}}
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from strading.db.models.conduct import AccountRestriction
from strading.db.models.identity import CONSENT_DOCUMENTS, ConsentRecord
from strading.runtime_config import get_current_policy

logger = logging.getLogger(__name__)

CONSENT_POLICY_KEY: Final = "consent.requirements"
CAPABILITIES: Final = ("can_buy", "can_sell", "can_create")
DOCUMENT_VERSION_PATTERN: Final = r"^[A-Za-z0-9._-]{1,32}$"

Capability = Literal["can_buy", "can_sell", "can_create"]
DocumentType = Literal["TERMS", "PRIVACY", "BEHAVIOUR_RULES", "SELLER_TERMS", "LICENCE_TERMS"]


class ConsentPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    documents: dict[DocumentType, str] = Field(min_length=1)
    capabilities: dict[Capability, list[DocumentType]]

    @model_validator(mode="after")
    def _consistent(self) -> ConsentPolicy:
        for version in self.documents.values():
            if not re.fullmatch(DOCUMENT_VERSION_PATTERN, version):
                raise ValueError("Invalid document version.")
        if set(self.capabilities) != set(CAPABILITIES):
            raise ValueError("Every capability must list its required documents.")
        for required in self.capabilities.values():
            if not required or not set(required) <= set(self.documents):
                raise ValueError("Capabilities may only require published documents.")
        return self


@dataclass(frozen=True, slots=True)
class DocumentRef:
    document_type: str
    version: str


@dataclass(frozen=True, slots=True)
class CapabilityState:
    capabilities: dict[str, bool]
    terms_required: list[DocumentRef]
    policy_configured: bool


def parse_policy(params: Mapping[str, Any] | None) -> ConsentPolicy | None:
    if params is None:
        return None
    try:
        return ConsentPolicy.model_validate(dict(params))
    except ValidationError as exc:
        # No traceback: validation errors would echo policy values into the log.
        logger.error(  # noqa: TRY400
            "consent_policy_invalid", extra={"error_count": exc.error_count()}
        )
        return None


async def load_policy(session: AsyncSession) -> ConsentPolicy | None:
    current = await get_current_policy(session, CONSENT_POLICY_KEY)
    return parse_policy(current[1] if current else None)


async def restricted_capabilities(session: AsyncSession, user_id: uuid.UUID) -> frozenset[str]:
    """Capabilities removed by account restrictions (P8, owner D-076).

    An active restriction (behaviour floor, referral accountability or an admin decision)
    removes every marketplace capability. The restriction also freezes the account's status,
    which already removes them; this is the second line of defence. A restricted account keeps
    sign-in, history, rewards, commission and help, which need no capability.
    """
    restricted = (
        await session.execute(
            select(AccountRestriction.id).where(
                AccountRestriction.user_id == user_id, AccountRestriction.lifted_at.is_(None)
            )
        )
    ).first()
    return frozenset(CAPABILITIES) if restricted is not None else frozenset()


async def accepted_documents(session: AsyncSession, user_id: uuid.UUID) -> set[tuple[str, str]]:
    rows = await session.execute(
        select(ConsentRecord.document_type, ConsentRecord.document_version).where(
            ConsentRecord.user_id == user_id
        )
    )
    return {(row.document_type, row.document_version) for row in rows}


def evaluate(
    *,
    status: str,
    policy: ConsentPolicy | None,
    accepted: Collection[tuple[str, str]],
    restricted: Collection[str] = (),
) -> CapabilityState:
    if policy is None:
        return CapabilityState(dict.fromkeys(CAPABILITIES, False), [], policy_configured=False)
    missing = {doc for doc, version in policy.documents.items() if (doc, version) not in accepted}
    capabilities = {
        name: status == "ACTIVE"
        and name not in restricted
        and not (set(policy.capabilities[name]) & missing)
        for name in CAPABILITIES
    }
    required_docs = {doc for docs in policy.capabilities.values() for doc in docs}
    terms_required = [
        DocumentRef(document_type=doc, version=policy.documents[doc])
        for doc in CONSENT_DOCUMENTS
        if doc in required_docs and doc in missing
    ]
    return CapabilityState(capabilities, terms_required, policy_configured=True)


async def capability_state(
    session: AsyncSession, *, user_id: uuid.UUID, status: str
) -> CapabilityState:
    return evaluate(
        status=status,
        policy=await load_policy(session),
        accepted=await accepted_documents(session, user_id),
        restricted=await restricted_capabilities(session, user_id),
    )
