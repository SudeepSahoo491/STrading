"""The authenticated caller, as re-read from the database on every request (D-005)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class AuthContext:
    user_id: uuid.UUID
    user_public_id: str
    session_id: uuid.UUID
    session_public_id: str
    status: str
    step_up_at: datetime | None
