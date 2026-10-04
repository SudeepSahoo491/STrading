"""Targeted admin alerts and broadcast announcements (owner decisions D-078; D-079). Service
layer with no endpoint (the admin dashboard and API are P10); admin database role.

* ``send_alert``: a read-only alert to one user, from the template catalogue, optionally about an
  order, a case or a ticket. It records the staff member, time, template and version, and
  appears in the user's Message Box only (never pushed, never editable by the user).
* ``revise_alert``: a new revision of the caller's own alert (D-010); the original stays.
* ``send_broadcast``: a read-only announcement for all users or an explicit list, delivered to
  each recipient's Message Box in the same transaction; separate from support tickets.

Role: SUPER_ADMIN only, for alerts and broadcasts (owner, D-080 item 1). Everything is audited.
"""

from __future__ import annotations

import uuid
from typing import Any, Final

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import record_audit
from strading.auth.staff import SUPER_ADMIN_ONLY, StaffRole, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import new_public_id, uuid7
from strading.db.models.identity import User
from strading.db.models.notifications import (
    AdminAlert,
    AdminAlertRevision,
    Broadcast,
    BroadcastRecipient,
    Notification,
)
from strading.db.public_ids import insert_with_public_id
from strading.notifications.templates import (
    ALERT_TEMPLATES,
    BROADCAST_CODES,
    TEMPLATE_VERSION,
    AlertParams,
    render_alert,
)
from strading.support.uploads import public_id

ALERT_ROLES: Final[frozenset[StaffRole]] = SUPER_ADMIN_ONLY  # D-080
BROADCAST_ROLES: Final[frozenset[StaffRole]] = SUPER_ADMIN_ONLY  # D-080
TARGET_PREFIXES: Final = {
    "ORDER": "ORD",
    "TICKET": "TKT",
    "CASE": "CASE",
    "REFUND": "RFD",
    "PRODUCT": "PRD",
    "LISTING": "LST",
    "REPORT": "RPT",
}
MAX_EXPLICIT_RECIPIENTS: Final = 10_000
_CHUNK: Final = 1000


def _reason(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 2000:
        raise AppError(ErrorCode.VALIDATION_ERROR, "A reason is required.")
    return cleaned


def _render(template_code: str, params: dict[str, Any]) -> tuple[AlertParams, str, str]:
    if template_code not in ALERT_TEMPLATES:
        raise AppError(ErrorCode.VALIDATION_ERROR, "Unknown alert template.")
    try:
        parsed = AlertParams.model_validate(params)
        title, body = render_alert(template_code, parsed)
    except (ValidationError, ValueError):
        raise AppError(ErrorCode.VALIDATION_ERROR, "The alert values are invalid.") from None
    return parsed, title, body


async def _user_id(session: AsyncSession, user_public_id: str) -> uuid.UUID:
    user = (
        await session.execute(
            select(User.id).where(User.public_id == public_id(user_public_id, "USR"))
        )
    ).scalar_one_or_none()
    if user is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return user


async def send_alert(
    session: AsyncSession,
    principal: object,
    *,
    user_public_id: str,
    template_code: str,
    params: dict[str, Any],
    reason: str,
    target_type: str | None = None,
    target_id: str | None = None,
) -> str:
    """Returns the alert's public ID."""
    staff = require_staff_role(principal, ALERT_ROLES)
    reason = _reason(reason)
    parsed, title, body = _render(template_code, params)
    if (target_type is None) != (target_id is None) or (
        target_type is not None and target_type not in TARGET_PREFIXES
    ):
        raise AppError(ErrorCode.VALIDATION_ERROR, "An alert target needs a type and an ID.")
    target_public = (
        None
        if target_type is None or target_id is None
        else public_id(target_id, TARGET_PREFIXES[target_type])
    )
    user_id = await _user_id(session, user_public_id)
    alert_id = uuid7()
    stored = parsed.model_dump(exclude_none=True)
    alert_public = await insert_with_public_id(
        session,
        "ALR",
        lambda pid: pg_insert(AdminAlert).values(
            id=alert_id,
            public_id=pid,
            user_id=user_id,
            template_code=template_code,
            template_version=TEMPLATE_VERSION,
            params=stored,
            title=title,
            body=body,
            target_type=target_type,
            target_public_id=target_public,
            created_by_staff_id=staff.staff_id,
            reason=reason,
        ),
        constraint="uq_admin_alerts_public_id",
    )
    await session.execute(
        pg_insert(Notification).values(
            id=uuid7(),
            public_id=new_public_id("NTF"),
            user_id=user_id,
            category="ALERT",
            kind="ALERT",
            template_code=template_code,
            template_version=TEMPLATE_VERSION,
            title=title,
            body=body,
            target_type=target_type,
            target_public_id=target_public,
            source_type="ADMIN_ALERT",
            source_ref=str(alert_id),
            push_eligible=False,
        )
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="notification.alert_sent",
        resource_type="admin_alert",
        resource_id=alert_public,
        after={
            "user": user_public_id,
            "template": template_code,
            "template_version": TEMPLATE_VERSION,
            "params": stored,
            "target": target_public,
        },
        reason=reason,
    )
    return alert_public


async def revise_alert(
    session: AsyncSession,
    principal: object,
    *,
    alert_public_id: str,
    params: dict[str, Any],
    reason: str,
) -> int:
    """A new revision of the caller's own alert. Returns the revision number."""
    staff = require_staff_role(principal, ALERT_ROLES)
    reason = _reason(reason)
    alert = (
        await session.execute(
            select(AdminAlert).where(AdminAlert.public_id == public_id(alert_public_id, "ALR"))
        )
    ).scalar_one_or_none()
    if alert is None:
        raise AppError(ErrorCode.NOT_FOUND)
    if alert.created_by_staff_id != staff.staff_id:
        raise AppError(ErrorCode.FORBIDDEN)
    parsed, title, body = _render(alert.template_code, params)
    last = (
        await session.execute(
            select(func.coalesce(func.max(AdminAlertRevision.revision_no), 1)).where(
                AdminAlertRevision.alert_id == alert.id
            )
        )
    ).scalar_one()
    revision_no = int(last) + 1
    stored = parsed.model_dump(exclude_none=True)
    await session.execute(
        pg_insert(AdminAlertRevision).values(
            id=uuid7(),
            alert_id=alert.id,
            revision_no=revision_no,
            template_version=TEMPLATE_VERSION,
            params=stored,
            title=title,
            body=body,
            edited_by_staff_id=staff.staff_id,
            reason=reason,
        )
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="notification.alert_revised",
        resource_type="admin_alert",
        resource_id=alert.public_id,
        before={"params": alert.params},
        after={"revision_no": revision_no, "params": stored},
        reason=reason,
    )
    return revision_no


async def send_broadcast(
    session: AsyncSession,
    principal: object,
    *,
    template_code: str,
    title: str,
    body: str,
    reason: str,
    user_public_ids: list[str] | None = None,
) -> tuple[str, int]:
    """Deliver an announcement to all users (``user_public_ids`` is ``None``) or to the listed
    users. Returns ``(broadcast_id, recipients)``."""
    staff = require_staff_role(principal, BROADCAST_ROLES)
    reason = _reason(reason)
    title, body = title.strip(), body.strip()
    if template_code not in BROADCAST_CODES:
        raise AppError(ErrorCode.VALIDATION_ERROR, "Unknown broadcast template.")
    if not 1 <= len(title) <= 120 or not 1 <= len(body) <= 1000:
        raise AppError(ErrorCode.VALIDATION_ERROR, "A broadcast needs a title and a body.")
    if user_public_ids is None:
        audience = "ALL"
        recipients = list(
            (
                await session.execute(
                    select(User.id).where(User.status.notin_(("DELETION_PENDING", "DELETED")))
                )
            )
            .scalars()
            .all()
        )
    else:
        audience = "USERS"
        wanted = {public_id(raw, "USR") for raw in user_public_ids}
        if not 1 <= len(wanted) <= MAX_EXPLICIT_RECIPIENTS:
            raise AppError(ErrorCode.VALIDATION_ERROR, "A broadcast list needs recipients.")
        recipients = list(
            (await session.execute(select(User.id).where(User.public_id.in_(wanted))))
            .scalars()
            .all()
        )
        if len(recipients) != len(wanted):
            raise AppError(ErrorCode.NOT_FOUND)
    broadcast_id = uuid7()
    broadcast_public = await insert_with_public_id(
        session,
        "BRD",
        lambda pid: pg_insert(Broadcast).values(
            id=broadcast_id,
            public_id=pid,
            template_code=template_code,
            template_version=TEMPLATE_VERSION,
            title=title,
            body=body,
            audience=audience,
            recipient_count=len(recipients),
            created_by_staff_id=staff.staff_id,
            reason=reason,
        ),
        constraint="uq_broadcasts_public_id",
    )
    for start in range(0, len(recipients), _CHUNK):
        chunk = recipients[start : start + _CHUNK]
        if audience == "USERS":
            await session.execute(
                pg_insert(BroadcastRecipient),
                [{"broadcast_id": broadcast_id, "user_id": user} for user in chunk],
            )
        await session.execute(
            pg_insert(Notification),
            [
                {
                    "id": uuid7(),
                    "public_id": new_public_id("NTF"),
                    "user_id": user,
                    "category": "ANNOUNCEMENT",
                    "kind": "ANNOUNCEMENT",
                    "template_code": template_code,
                    "template_version": TEMPLATE_VERSION,
                    "title": title,
                    "body": body,
                    "source_type": "BROADCAST",
                    "source_ref": str(broadcast_id),
                    "push_eligible": False,
                }
                for user in chunk
            ],
        )
    await record_audit(
        session,
        actor=staff.actor,
        action="notification.broadcast_sent",
        resource_type="broadcast",
        resource_id=broadcast_public,
        after={"template": template_code, "audience": audience, "recipients": len(recipients)},
        reason=reason,
    )
    return broadcast_public, len(recipients)
