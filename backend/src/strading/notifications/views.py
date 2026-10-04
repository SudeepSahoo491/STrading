"""Response models for the Message Box (PDF §80; D-078). Every item is read-only."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from strading.core.envelope import StrictModel
from strading.notifications.templates import Category, TargetType


class TargetOut(StrictModel):
    type: TargetType
    id: str


class NotificationOut(StrictModel):
    notification_id: str
    kind: Literal["SYSTEM", "ALERT", "ANNOUNCEMENT"]
    category: Category
    template_code: str
    title: str
    body: str
    target: TargetOut | None
    read_only: Literal[True] = True
    edited: bool
    read: bool
    created_at: datetime


class NotificationListOut(StrictModel):
    items: list[NotificationOut]
    unread_count: int
    next_cursor: str | None


class NotificationReadOut(StrictModel):
    notification_id: str
    read: Literal[True] = True
