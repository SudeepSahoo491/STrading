"""Customer website passwords (owner D-131 as amended by D-133).

``user_passwords`` holds one Argon2id hash per customer who registered on the website, in its own
table so no other role or view ever reads it. Passwords are not unique across customers.
Customer-only: the staff sign-in never reads or writes this table.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base

PASSWORD_SOURCES = ("REGISTRATION", "ENROLMENT", "CHANGE")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class UserPassword(Base):
    __tablename__ = "user_passwords"
    __table_args__ = (
        CheckConstraint("algorithm = 'argon2id'", name="algorithm"),
        CheckConstraint(_in("source", PASSWORD_SOURCES), name="source"),
        CheckConstraint("length(password_hash) BETWEEN 32 AND 512", name="hash_length"),
        {"schema": "core"},
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id"), primary_key=True
    )
    password_hash: Mapped[str] = mapped_column(Text)
    algorithm: Mapped[str] = mapped_column(String(16), server_default="argon2id")
    source: Mapped[str] = mapped_column(String(16))
    set_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
