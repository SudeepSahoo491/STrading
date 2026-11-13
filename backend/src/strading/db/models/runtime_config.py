"""Runtime configuration (PDF §39, §89; D-032). Every table is append-only and versioned:
a change is a new row with the next version, the actor and a reason, plus an audit entry.
The "current" value is the highest version already in effect (``*_current`` views).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base

CONFIG_CLASSES = ("PUBLIC_UI", "ECONOMIC", "SECURITY")


class FeatureFlag(Base):
    __tablename__ = "feature_flags"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("key ~ '^[A-Z][A-Z0-9_]{2,63}$'", name="key_format"),
        {"schema": "core"},
    )

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    value: Mapped[bool] = mapped_column(Boolean)
    changed_by: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    legal_approval_ref: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RemoteConfig(Base):
    __tablename__ = "remote_configs"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("key ~ '^[a-z][a-z0-9_.]{2,127}$'", name="key_format"),
        CheckConstraint(
            "config_class IN ('PUBLIC_UI', 'ECONOMIC', 'SECURITY')", name="config_class"
        ),
        {"schema": "core"},
    )

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    config_class: Mapped[str] = mapped_column(String(16))
    changed_by: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    effective_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PolicyVersion(Base):
    """Versioned economic/legal policy parameters; transactions snapshot the version used."""

    __tablename__ = "policy_versions"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("policy_key ~ '^[a-z][a-z0-9_.]{2,63}$'", name="policy_key_format"),
        {"schema": "core"},
    )

    policy_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
