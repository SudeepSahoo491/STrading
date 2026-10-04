"""Staff use cases on support tickets (PDF §32; owner decisions D-078; D-079). Service layer with
no endpoint (the admin API is P10); admin database role.

Role: SUPER_ADMIN only (owner, D-080 item 1); users talk to staff only through Customer Care.

* ``reply``: a staff message; the ticket then waits on the user (or is resolved). The user is
  told in the Message Box only (§80, C-010 via D-078).
* ``edit_reply``: a new revision of the caller's own reply (D-010). The original and every
  revision stay for staff and audit; the user sees the latest, marked "edited".
* ``set_status`` and ``set_priority``: server-side lifecycle and priority, with a reason.
* ``staff_messages``: the staff view with every revision.
"""

from __future__ import annotations

from typing import Final, Literal

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import record_audit
from strading.auth.staff import SUPER_ADMIN_ONLY, StaffRole, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.db.models.support import SupportMessage, SupportMessageRevision, SupportTicket
from strading.ops.outbox import enqueue_event
from strading.support import attachments
from strading.support.tickets import _insert_message
from strading.support.uploads import public_id
from strading.support.views import StaffMessageOut, StaffRevisionOut

SUPPORT_ROLES: Final[frozenset[StaffRole]] = SUPER_ADMIN_ONLY  # D-080
StaffStatus = Literal["IN_PROGRESS", "AWAITING_USER", "RESOLVED", "CLOSED"]
Priority = Literal["LOW", "NORMAL", "HIGH", "URGENT"]


def _text(value: str, *, field: str, maximum: int) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > maximum:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"A {field} is required.")
    return cleaned


async def _ticket(session: AsyncSession, ticket_public_id: str) -> SupportTicket:
    ticket = (
        await session.execute(
            select(SupportTicket)
            .where(SupportTicket.public_id == public_id(ticket_public_id, "TKT"))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if ticket is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return ticket


async def reply(
    session: AsyncSession,
    principal: object,
    *,
    ticket_public_id: str,
    body: str,
    status_after: Literal["IN_PROGRESS", "AWAITING_USER", "RESOLVED"] = "AWAITING_USER",
) -> str:
    """Returns the reply's public ID."""
    staff = require_staff_role(principal, SUPPORT_ROLES)
    body = _text(body, field="reply", maximum=4000)
    ticket = await _ticket(session, ticket_public_id)
    if ticket.status == "CLOSED":
        raise AppError(ErrorCode.CONFLICT_STATE, "This ticket is closed.")
    _, message_public = await _insert_message(
        session, ticket.id, body=body, staff_id=staff.staff_id
    )
    await session.execute(
        update(SupportTicket)
        .where(SupportTicket.id == ticket.id)
        .values(status=status_after, last_message_at=func.now(), updated_at=func.now())
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="support.reply_posted",
        resource_type="support_ticket",
        resource_id=ticket.public_id,
        before={"status": ticket.status},
        after={"status": status_after, "message_id": message_public},
    )
    await enqueue_event(
        session,
        aggregate_type="support_ticket",
        aggregate_id=ticket.public_id,
        event_type="support.reply_posted",
        payload={"ticket_id": ticket.public_id, "message_id": message_public},
    )
    return message_public


async def edit_reply(
    session: AsyncSession, principal: object, *, message_public_id: str, body: str, reason: str
) -> int:
    """A new revision of the caller's own reply. Returns the revision number."""
    staff = require_staff_role(principal, SUPPORT_ROLES)
    body = _text(body, field="reply", maximum=4000)
    reason = _text(reason, field="reason", maximum=2000)
    message = (
        await session.execute(
            select(SupportMessage).where(
                SupportMessage.public_id == public_id(message_public_id, "MSG")
            )
        )
    ).scalar_one_or_none()
    if message is None:
        raise AppError(ErrorCode.NOT_FOUND)
    ticket = (
        await session.execute(select(SupportTicket).where(SupportTicket.id == message.ticket_id))
    ).scalar_one()
    await _ticket(session, ticket.public_id)  # row lock
    if message.author_type != "STAFF" or message.author_staff_id != staff.staff_id:
        raise AppError(ErrorCode.FORBIDDEN)
    last = (
        await session.execute(
            select(func.coalesce(func.max(SupportMessageRevision.revision_no), 1)).where(
                SupportMessageRevision.message_id == message.id
            )
        )
    ).scalar_one()
    revision_no = int(last) + 1
    await session.execute(
        pg_insert(SupportMessageRevision).values(
            id=uuid7(),
            message_id=message.id,
            revision_no=revision_no,
            body=body,
            edited_by_staff_id=staff.staff_id,
            reason=reason,
        )
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="support.reply_revised",
        resource_type="support_message",
        resource_id=message.public_id,
        after={"revision_no": revision_no, "ticket_id": ticket.public_id},
        reason=reason,
    )
    return revision_no


async def set_status(
    session: AsyncSession,
    principal: object,
    *,
    ticket_public_id: str,
    status: StaffStatus,
    reason: str,
) -> None:
    staff = require_staff_role(principal, SUPPORT_ROLES)
    reason = _text(reason, field="reason", maximum=2000)
    ticket = await _ticket(session, ticket_public_id)
    if ticket.status == status:
        return
    if ticket.status == "CLOSED":
        raise AppError(ErrorCode.CONFLICT_STATE, "This ticket is closed.")
    values: dict[str, object] = {"status": status, "updated_at": func.now()}
    if status == "CLOSED":
        values["closed_at"] = func.now()
    await session.execute(
        update(SupportTicket).where(SupportTicket.id == ticket.id).values(**values)
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="support.ticket_status_changed",
        resource_type="support_ticket",
        resource_id=ticket.public_id,
        before={"status": ticket.status},
        after={"status": status},
        reason=reason,
    )


async def set_priority(
    session: AsyncSession,
    principal: object,
    *,
    ticket_public_id: str,
    priority: Priority,
    reason: str,
) -> None:
    staff = require_staff_role(principal, SUPPORT_ROLES)
    reason = _text(reason, field="reason", maximum=2000)
    ticket = await _ticket(session, ticket_public_id)
    if ticket.status == "CLOSED":
        raise AppError(ErrorCode.CONFLICT_STATE, "This ticket is closed.")
    await session.execute(
        update(SupportTicket)
        .where(SupportTicket.id == ticket.id)
        .values(priority=priority, updated_at=func.now())
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="support.ticket_priority_changed",
        resource_type="support_ticket",
        resource_id=ticket.public_id,
        before={"priority": ticket.priority},
        after={"priority": priority},
        reason=reason,
    )


async def staff_messages(
    session: AsyncSession, principal: object, *, ticket_public_id: str
) -> list[StaffMessageOut]:
    """Every message with its original text and every revision (staff and audit view)."""
    require_staff_role(principal, SUPPORT_ROLES)
    ticket = await _ticket(session, ticket_public_id)
    messages = (
        (
            await session.execute(
                select(SupportMessage)
                .where(SupportMessage.ticket_id == ticket.id)
                .order_by(SupportMessage.created_at, SupportMessage.id)
            )
        )
        .scalars()
        .all()
    )
    revisions = (
        (
            await session.execute(
                select(SupportMessageRevision)
                .where(SupportMessageRevision.message_id.in_([m.id for m in messages]))
                .order_by(SupportMessageRevision.revision_no)
            )
        )
        .scalars()
        .all()
    )
    files = await attachments.views_for(session, message_ids=[m.id for m in messages])
    out: list[StaffMessageOut] = []
    for message in messages:
        history = [
            StaffRevisionOut(
                revision_no=1,
                body=message.body,
                edited_by=message.author_staff_id,
                reason=None,
                created_at=message.created_at,
            )
        ]
        history += [
            StaffRevisionOut(
                revision_no=r.revision_no,
                body=r.body,
                edited_by=r.edited_by_staff_id,
                reason=r.reason,
                created_at=r.created_at,
            )
            for r in revisions
            if r.message_id == message.id
        ]
        out.append(
            StaffMessageOut(
                message_id=message.public_id,
                author_type=message.author_type,  # type: ignore[arg-type]
                author_staff_id=message.author_staff_id,
                revisions=history,
                attachments=files.get(message.id, []),
            )
        )
    return out
