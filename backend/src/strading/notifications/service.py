"""The Message Box (PDF §80; owner decisions D-078; D-079).

``GET /v1/notifications`` lists the caller's own notifications, newest first, optionally by
category or unread only, with the unread count. A staff reply inside the caller's own support
ticket (``SUPPORT_REPLY``) is not part of the Message Box: it is neither listed nor counted here
and is read in that ticket's conversation (owner, C-8 amended for V1, D-102). Everything
is read-only: the only change a user can make is marking an item read, once. A targeted admin
alert shows its latest revision, marked "edited" (D-010). Restricted accounts keep access.
"""

from __future__ import annotations

import uuid
from typing import Any, Final

from sqlalchemy import func, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from strading.auth.context import AuthContext
from strading.core.errors import AppError, ErrorCode
from strading.core.pagination import cursor_datetime, encode_cursor, invalid_cursor
from strading.db.engine import Database
from strading.db.models.notifications import AdminAlertRevision, Notification
from strading.notifications.templates import DIRECT_REPLY_TEMPLATE
from strading.notifications.views import (
    NotificationListOut,
    NotificationOut,
    NotificationReadOut,
    TargetOut,
)
from strading.support.uploads import public_id

_SORT: Final = "inbox"


async def _latest_alert_revisions(
    session: AsyncSession, alert_ids: list[uuid.UUID]
) -> dict[uuid.UUID, tuple[str, str]]:
    if not alert_ids:
        return {}
    latest = (
        select(
            AdminAlertRevision.alert_id,
            func.max(AdminAlertRevision.revision_no).label("revision_no"),
        )
        .where(AdminAlertRevision.alert_id.in_(alert_ids))
        .group_by(AdminAlertRevision.alert_id)
        .subquery()
    )
    rows = (
        await session.execute(
            select(
                AdminAlertRevision.alert_id, AdminAlertRevision.title, AdminAlertRevision.body
            ).join(
                latest,
                (latest.c.alert_id == AdminAlertRevision.alert_id)
                & (latest.c.revision_no == AdminAlertRevision.revision_no),
            )
        )
    ).all()
    return {row.alert_id: (row.title, row.body) for row in rows}


def _out(row: Notification, revised: tuple[str, str] | None) -> NotificationOut:
    target = (
        None
        if row.target_type is None or row.target_public_id is None
        else TargetOut(type=row.target_type, id=row.target_public_id)  # type: ignore[arg-type]
    )
    data: dict[str, Any] = {
        "notification_id": row.public_id,
        "kind": row.kind,
        "category": row.category,
        "template_code": row.template_code,
        "title": revised[0] if revised else row.title,
        "body": revised[1] if revised else row.body,
        "target": target,
        "edited": revised is not None,
        "read": row.read_at is not None,
        "created_at": row.created_at,
    }
    return NotificationOut(**data)


class MessageBoxService:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def list_items(
        self,
        auth: AuthContext,
        *,
        category: str | None,
        unread_only: bool,
        cursor: str | None,
        limit: int,
    ) -> NotificationListOut:
        statement = (
            select(Notification)
            .where(
                Notification.user_id == auth.user_id,
                Notification.template_code != DIRECT_REPLY_TEMPLATE,
            )
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .limit(limit + 1)
        )
        if category is not None:
            statement = statement.where(Notification.category == category)
        if unread_only:
            statement = statement.where(Notification.read_at.is_(None))
        if cursor is not None:
            at, row_id = cursor_datetime(cursor, _SORT)
            try:
                marker = uuid.UUID(row_id)
            except ValueError:
                raise invalid_cursor() from None
            statement = statement.where(
                tuple_(Notification.created_at, Notification.id) < tuple_(at, marker)
            )
        async with self._db.transaction() as session:
            rows = list((await session.execute(statement)).scalars().all())
            page = rows[:limit]
            alert_ids = [
                uuid.UUID(row.source_ref) for row in page if row.source_type == "ADMIN_ALERT"
            ]
            revised = await _latest_alert_revisions(session, alert_ids)
            unread = (
                await session.execute(
                    select(func.count())
                    .select_from(Notification)
                    .where(
                        Notification.user_id == auth.user_id,
                        Notification.read_at.is_(None),
                        Notification.template_code != DIRECT_REPLY_TEMPLATE,
                    )
                )
            ).scalar_one()
        return NotificationListOut(
            items=[
                _out(
                    row,
                    revised.get(uuid.UUID(row.source_ref))
                    if row.source_type == "ADMIN_ALERT"
                    else None,
                )
                for row in page
            ],
            unread_count=int(unread),
            next_cursor=encode_cursor(_SORT, page[-1].created_at, page[-1].id)
            if len(rows) > limit
            else None,
        )

    async def mark_read(
        self, auth: AuthContext, notification_public_id: str
    ) -> NotificationReadOut:
        """Idempotent: an item already read stays read. Another user's item is ``404``."""
        pid = public_id(notification_public_id, "NTF")
        async with self._db.transaction() as session:
            owned = (
                await session.execute(
                    select(Notification.id, Notification.read_at).where(
                        Notification.public_id == pid, Notification.user_id == auth.user_id
                    )
                )
            ).one_or_none()
            if owned is None:
                raise AppError(ErrorCode.NOT_FOUND)
            if owned.read_at is None:
                await session.execute(
                    update(Notification)
                    .where(Notification.id == owned.id, Notification.read_at.is_(None))
                    .values(read_at=func.now())
                )
        return NotificationReadOut(notification_id=pid)
