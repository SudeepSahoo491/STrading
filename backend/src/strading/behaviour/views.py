"""Response models for the behaviour endpoints (PDF §21A, §31; UI_SPEC "Behaviour Points";
owner decisions D-076). Points are server values shown as text ("8.0 / 10"); the client never
computes or sends a score. Fraud signals and risk classes are never part of these responses.
"""

from __future__ import annotations

from datetime import datetime
from typing import Final, Literal

from strading.core.envelope import StrictModel

RestrictionSource = Literal["BEHAVIOUR_FLOOR", "REFERRAL_ACCOUNTABILITY", "ADMIN_DECISION"]
CaseType = Literal["INTERVENTION", "REFERRAL_ACCOUNTABILITY"]

RULES_TEXT: Final = (
    "Everyone starts at 10.0 points. If the seller's payment evidence is overdue, 2.0 points "
    "are deducted at 12 hours, 48 hours and every further 24 hours. Points never go below 4.0; "
    "at 4.0 the account is restricted and reviewed by the STrading authority team, and you can "
    "still sign in, see "
    "your history and rewards, and ask for help. Each completed purchase or sale can recover "
    "0.1 points, up to 10.0."
)


def points_text(tenths: int) -> str:
    return f"{tenths // 10}.{tenths % 10}"


def change_text(tenths: int) -> str:
    sign = "+" if tenths > 0 else "-" if tenths < 0 else ""
    return f"{sign}{points_text(abs(tenths))}"


class OpenCaseOut(StrictModel):
    case_id: str
    case_type: CaseType
    help_requested: bool


class BehaviourSummaryOut(StrictModel):
    points_display: str
    points: str
    restricted: bool
    restrictions: list[RestrictionSource]
    open_cases: list[OpenCaseOut]
    rules_version: int
    rules_text: str = RULES_TEXT


class BehaviourEventOut(StrictModel):
    rule_code: str
    description: str
    change: str
    points_before: str
    points_after: str
    order_id: str | None
    created_at: datetime


class BehaviourHistoryOut(StrictModel):
    items: list[BehaviourEventOut]
    next_cursor: str | None


class HelpRequestOut(StrictModel):
    requested: list[OpenCaseOut]
