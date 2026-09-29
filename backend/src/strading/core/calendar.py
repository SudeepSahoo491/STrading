"""The marketplace calendar day (A-001: India only). "Today" in the app — for example
"Total Reward Earned Today" (§30, D-072) — is the current day in India Standard Time, computed
by the database clock so every server agrees."""

from __future__ import annotations

from datetime import datetime
from typing import Final

from sqlalchemy import ColumnElement, DateTime, literal_column

MARKET_TIMEZONE: Final = "Asia/Kolkata"


def market_day_start() -> ColumnElement[datetime]:
    """``timestamptz`` of the start of the current market day (00:00 IST)."""
    # A code constant; no user input reaches this SQL.
    return literal_column(
        f"(date_trunc('day', now() AT TIME ZONE '{MARKET_TIMEZONE}') "
        f"AT TIME ZONE '{MARKET_TIMEZONE}')",
        type_=DateTime(timezone=True),
    )
