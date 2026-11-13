"""Consumer behaviour use cases (PDF §21A, §31; owner decisions D-076).

* ``summary``: the caller's own score, restriction reasons and open cases.
* ``history``: the caller's own behaviour events, newest first (keyset cursor).
* ``request_help``: the caller asks for help on their open intervention or referral-
  accountability case (D-076: an admin restores points only after the user asks).

All three work while the account is restricted (D-076 item 3). They read and write only the
caller's own records (object-level authorization by construction).
"""

from __future__ import annotations

import uuid
from typing import Final, cast

from sqlalchemy import Select, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.accounts.status import active_restrictions
from strading.audit.writer import Actor, record_audit
from strading.auth.context import AuthContext
from strading.behaviour.points import current_points
from strading.behaviour.views import (
    BehaviourEventOut,
    BehaviourHistoryOut,
    BehaviourSummaryOut,
    CaseType,
    HelpRequestOut,
    OpenCaseOut,
    RestrictionSource,
    change_text,
    points_text,
)
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.core.pagination import cursor_datetime, encode_cursor, invalid_cursor
from strading.db.engine import Database
from strading.db.models.behaviour import AdminInterventionCase, BehaviourEvent
from strading.db.models.conduct import CaseHelpRequest, ReferralAccountabilityCase
from strading.db.models.orders import Order
from strading.orders.policies import BEHAVIOUR_RULES_KEY
from strading.runtime_config import get_current_policy
from strading.support.tickets import open_linked_ticket

_HISTORY: Final = "behaviour"
_DESCRIPTIONS: Final[dict[str, str]] = {
    "SELLER_EVIDENCE_12H": "Seller payment evidence overdue for 12 hours",
    "SELLER_EVIDENCE_48H": "Seller payment evidence overdue for 48 hours",
    "SELLER_EVIDENCE_24H_STEP": "Seller payment evidence overdue for another 24 hours",
    "RECOVERY_PURCHASE": "Completed purchase",
    "RECOVERY_SALE": "Completed sale with verified payment evidence",
    "ADMIN_RESTORE": "Points restored by an admin after review",
}


class BehaviourService:
    def __init__(self, db: Database) -> None:
        self._db = db

    @staticmethod
    async def _open_cases(session: AsyncSession, user_id: uuid.UUID) -> list[OpenCaseOut]:
        cases: list[OpenCaseOut] = []
        sources: tuple[tuple[CaseType, Select[uuid.UUID, str]], ...] = (
            (
                "INTERVENTION",
                select(AdminInterventionCase.id, AdminInterventionCase.public_id).where(
                    AdminInterventionCase.user_id == user_id,
                    AdminInterventionCase.status == "OPEN",
                ),
            ),
            (
                "REFERRAL_ACCOUNTABILITY",
                select(ReferralAccountabilityCase.id, ReferralAccountabilityCase.public_id).where(
                    ReferralAccountabilityCase.referrer_user_id == user_id,
                    ReferralAccountabilityCase.status == "OPEN",
                ),
            ),
        )
        for case_type, statement in sources:
            for row in await session.execute(statement):
                asked = (
                    await session.execute(
                        select(CaseHelpRequest.id).where(
                            CaseHelpRequest.case_type == case_type,
                            CaseHelpRequest.case_id == row.id,
                        )
                    )
                ).scalar_one_or_none()
                cases.append(
                    OpenCaseOut(
                        case_id=row.public_id,
                        case_type=case_type,
                        help_requested=asked is not None,
                    )
                )
        return cases

    async def summary(self, auth: AuthContext) -> BehaviourSummaryOut:
        async with self._db.transaction() as session:
            points = await current_points(session, auth.user_id)
            restrictions = await active_restrictions(session, auth.user_id)
            cases = await self._open_cases(session, auth.user_id)
            rules = await get_current_policy(session, BEHAVIOUR_RULES_KEY)
        if rules is None:
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        return BehaviourSummaryOut(
            points_display=f"{points_text(points)} / 10",
            points=points_text(points),
            restricted=bool(restrictions),
            restrictions=[cast(RestrictionSource, source) for source in restrictions],
            open_cases=cases,
            rules_version=rules[0],
        )

    async def history(
        self, auth: AuthContext, *, cursor: str | None, limit: int
    ) -> BehaviourHistoryOut:
        statement = (
            select(
                BehaviourEvent.id,
                BehaviourEvent.rule_code,
                BehaviourEvent.points_before_tenths,
                BehaviourEvent.points_change_tenths,
                BehaviourEvent.points_after_tenths,
                BehaviourEvent.created_at,
                Order.public_id.label("order_public_id"),
            )
            .outerjoin(Order, Order.id == BehaviourEvent.order_id)
            .where(BehaviourEvent.user_id == auth.user_id)
            .order_by(BehaviourEvent.created_at.desc(), BehaviourEvent.id.desc())
            .limit(limit + 1)
        )
        if cursor is not None:
            at, row_id = cursor_datetime(cursor, _HISTORY)
            try:
                marker = uuid.UUID(row_id)
            except ValueError:
                raise invalid_cursor() from None
            statement = statement.where(
                tuple_(BehaviourEvent.created_at, BehaviourEvent.id) < tuple_(at, marker)
            )
        async with self._db.transaction() as session:
            rows = (await session.execute(statement)).all()
        page = rows[:limit]
        return BehaviourHistoryOut(
            items=[
                BehaviourEventOut(
                    rule_code=row.rule_code,
                    description=_DESCRIPTIONS.get(row.rule_code, "Behaviour rule"),
                    change=change_text(row.points_change_tenths),
                    points_before=points_text(row.points_before_tenths),
                    points_after=points_text(row.points_after_tenths),
                    order_id=row.order_public_id,
                    created_at=row.created_at,
                )
                for row in page
            ],
            next_cursor=encode_cursor(_HISTORY, page[-1].created_at, page[-1].id)
            if len(rows) > limit
            else None,
        )

    async def request_help(self, auth: AuthContext) -> HelpRequestOut:
        """Record a help request on each of the caller's open cases (repeating is harmless)."""
        async with self._db.transaction() as session:
            cases = await self._open_cases(session, auth.user_id)
            if not cases:
                raise AppError(ErrorCode.CONFLICT_STATE, "There is no open case to ask about.")
            for case in cases:
                model = (
                    AdminInterventionCase
                    if case.case_type == "INTERVENTION"
                    else ReferralAccountabilityCase
                )
                case_id: uuid.UUID = (
                    await session.execute(select(model.id).where(model.public_id == case.case_id))
                ).scalar_one()
                inserted = (
                    await session.execute(
                        pg_insert(CaseHelpRequest)
                        .values(
                            id=uuid7(),
                            user_id=auth.user_id,
                            case_type=case.case_type,
                            case_id=case_id,
                        )
                        .on_conflict_do_nothing(index_elements=["case_type", "case_id"])
                        .returning(CaseHelpRequest.id)
                    )
                ).scalar_one_or_none()
                if inserted is not None:
                    await record_audit(
                        session,
                        actor=Actor("USER", auth.user_public_id),
                        action="behaviour.help_requested",
                        resource_type="case",
                        resource_id=case.case_id,
                        after={"case_type": case.case_type},
                    )
                    # P9 (D-078): the help request continues as a Customer Care conversation.
                    await open_linked_ticket(
                        session,
                        user_id=auth.user_id,
                        user_public_id=auth.user_public_id,
                        source="CASE_HELP_REQUEST",
                        source_ref=case.case_id,
                        category="ACCOUNT",
                        subject="Help with my account review",
                        body=f"I asked for help with my account review ({case.case_id}).",
                        related_case_ref=case.case_id,
                    )
            requested = await self._open_cases(session, auth.user_id)
        return HelpRequestOut(requested=requested)
