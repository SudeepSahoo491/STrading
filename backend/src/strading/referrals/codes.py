"""Referral codes and share links (PDF §19, §29; D-069).

A code is ``REF-`` + 12 Crockford Base32 characters (the D-041 public-ID format; the PDF's
``REF-A7H3`` is an example). Nobody types it: it travels inside the referrer's App Link, so its
length costs nothing and blocks guessing. Each user has at most one code, created on first use.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Final

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.core.ids import uuid7
from strading.db.models.referrals import ReferralCode
from strading.db.public_ids import insert_with_public_id

CODE_RE: Final = re.compile(r"^REF-[0-9A-HJKMNP-TV-Z]{12}$")
# Humans never type the code, but a link may arrive lower-cased by some apps.
_MAX_RAW = 40


@dataclass(frozen=True, slots=True)
class CodeView:
    code: str
    status: str


def normalize_code(raw: str) -> str | None:
    """The canonical code, or ``None`` if ``raw`` cannot be one (never an error detail)."""
    if len(raw) > _MAX_RAW:
        return None
    candidate = raw.strip().upper()
    return candidate if CODE_RE.fullmatch(candidate) else None


def share_link(base_url: str | None, code: str) -> str | None:
    """The verified App Link that carries the code (D-069), or ``None`` until the owner's
    domain is configured."""
    return None if base_url is None else f"{base_url.rstrip('/')}/r/{code}"


async def get_or_create_code(session: AsyncSession, user_id: uuid.UUID) -> CodeView:
    existing = (
        await session.execute(
            select(ReferralCode.code, ReferralCode.status).where(ReferralCode.user_id == user_id)
        )
    ).one_or_none()
    if existing is not None:
        return CodeView(existing.code, existing.status)
    await insert_with_public_id(
        session,
        "REF",
        lambda code: (
            pg_insert(ReferralCode)
            .values(id=uuid7(), user_id=user_id, code=code)
            .on_conflict_do_nothing(index_elements=["user_id"])
        ),
        constraint="uq_referral_codes_code",
    )
    row = (
        await session.execute(
            select(ReferralCode.code, ReferralCode.status).where(ReferralCode.user_id == user_id)
        )
    ).one()
    return CodeView(row.code, row.status)
