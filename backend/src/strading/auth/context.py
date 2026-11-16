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
    # D-139: the attested device key this session must prove possession of (None only for
    # sessions opened without one, which is possible outside ``play`` mode).
    device_key_id: uuid.UUID | None = None
