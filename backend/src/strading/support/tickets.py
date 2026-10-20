"""Customer support tickets (PDF §32; owner decisions D-078; engineering specifics D-079).

* A user opens a ticket in one of the ten §32 categories with a subject, a first message and up
  to five attachments, optionally about one of their own orders. Priority and status are server
  values; the client never sets them.
* Only the ticket's owner sees it (others get ``404``, §50). Staff replies appear in the owner's
  view as "Customer Care", with the latest revision and an "edited" marker (D-010).
* A user's message moves a ticket waiting on them, or resolved, back to ``OPEN``; a closed
  ticket takes no messages (open a new one).
* Restricted accounts keep full access: support never needs a consumer capability (D-076).
* ``open_linked_ticket`` is the hook for the P6 payment help request and the P8 case help
  request: one open ticket per source, joined when the request repeats.
"""

from __future__ import annotations

import uuid
from typing import Any, Final

from sqlalchemy import func, or_, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.auth.context import AuthContext
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.core.pagination import cursor_datetime, encode_cursor, invalid_cursor
from strading.db.engine import Database
from strading.db.models.notifications import Notification
from strading.db.models.orders import Order
from strading.db.models.support import SupportMessage, SupportMessageRevision, SupportTicket
from strading.db.public_ids import insert_with_public_id
from strading.notifications.templates import DIRECT_REPLY_TEMPLATE
from strading.products.views import UploadOut
from strading.support import attachments
from strading.support.uploads import UploadGrants, public_id
from strading.support.views import (
    MessageOut,
    RepliesReadOut,
    ReplyStatusOut,
    TicketDetailOut,
    TicketListOut,
    TicketOut,
)

TICKETS_PER_HOUR: Final = 10
MESSAGES_PER_HOUR: Final = 60
_LIST_SORT: Final = "tickets"
# A user's message reopens a ticket that waits on them or was resolved.
_REOPEN_ON_USER_MESSAGE: Final = frozenset({"AWAITING_USER", "RESOLVED"})


def _ticket_out(ticket: SupportTicket, order_public_id: str | None) -> dict[str, Any]:
    return {
        "ticket_id": ticket.public_id,
        "category": ticket.category,
        "subject": ticket.subject,
        "priority": ticket.priority,
        "status": ticket.status,
        "related_order_id": order_public_id,
        "related_case_id": ticket.related_case_ref,
        "created_at": ticket.created_at,
        "updated_at": ticket.updated_at,
        "last_message_at": ticket.last_message_at,
    }


async def _insert_message(
    session: AsyncSession,
    ticket_id: uuid.UUID,
    *,
    body: str,
    user_id: uuid.UUID | None = None,
    staff_id: str | None = None,
) -> tuple[uuid.UUID, str]:
    message_id = uuid7()
    message_public = await insert_with_public_id(
        session,
        "MSG",
        lambda pid: pg_insert(SupportMessage).values(
            id=message_id,
            public_id=pid,
            ticket_id=ticket_id,
            author_type="USER" if user_id is not None else "STAFF",
            author_user_id=user_id,
            author_staff_id=staff_id,
            body=body,
        ),
        constraint="uq_support_messages_public_id",
    )
    return message_id, message_public


async def open_linked_ticket(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    user_public_id: str,
    source: str,
    source_ref: str,
    category: str,
    subject: str,
    body: str,
    related_order_id: uuid.UUID | None = None,
    related_case_ref: str | None = None,
) -> tuple[str, bool]:
    """Open (or join) the ticket for a P6/P8 help request. Returns ``(ticket_id, created)``."""
    existing = (
        await session.execute(
            select(SupportTicket.public_id).where(
                SupportTicket.source == source,
                SupportTicket.source_ref == source_ref,
                SupportTicket.status.in_(("OPEN", "IN_PROGRESS", "AWAITING_USER")),
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing, False
    ticket_id = uuid7()
    ticket_public = await insert_with_public_id(
        session,
        "TKT",
        lambda pid: (
            pg_insert(SupportTicket)
            .values(
                id=ticket_id,
                public_id=pid,
                user_id=user_id,
                category=category,
                subject=subject,
                source=source,
                source_ref=source_ref,
                related_order_id=related_order_id,
                related_case_ref=related_case_ref,
            )
            .on_conflict_do_nothing(
                index_elements=["source", "source_ref"],
                index_where=text(
                    "source_ref IS NOT NULL AND status IN ('OPEN', 'IN_PROGRESS', 'AWAITING_USER')"
                ),
            )
        ),
        constraint="uq_support_tickets_public_id",
    )
    created = (
        await session.execute(select(SupportTicket.id).where(SupportTicket.id == ticket_id))
    ).scalar_one_or_none() is not None
    if not created:  # a concurrent request opened it first
        joined = (
            await session.execute(
                select(SupportTicket.public_id).where(
                    SupportTicket.source == source,
                    SupportTicket.source_ref == source_ref,
                    SupportTicket.status.in_(("OPEN", "IN_PROGRESS", "AWAITING_USER")),
                )
            )
        ).scalar_one()
        return joined, False
    await _insert_message(session, ticket_id, body=body, user_id=user_id)
    await record_audit(
        session,
        actor=Actor("USER", user_public_id),
        action="support.ticket_created",
        resource_type="support_ticket",
        resource_id=ticket_public,
        after={"category": category, "source": source, "source_ref": source_ref},
    )
    return ticket_public, True


class SupportService:
    def __init__(self, db: Database, grants: UploadGrants) -> None:
        self._db = db
        self._grants = grants

    # ---- tickets ------------------------------------------------------------------------------
    async def create_ticket(
        self,
        session: AsyncSession,
        auth: AuthContext,
        *,
        category: str,
        subject: str,
        message: str,
        related_order_id: str | None,
        attachment_upload_ids: list[str],
    ) -> TicketDetailOut:
        await self._grants.limit(auth, "support.tickets", TICKETS_PER_HOUR)
        order_uuid: uuid.UUID | None = None
        if related_order_id is not None:
            order_uuid = (
                await session.execute(
                    select(Order.id).where(
                        Order.public_id == public_id(related_order_id, "ORD"),
                        or_(
                            Order.buyer_user_id == auth.user_id,
                            Order.seller_user_id == auth.user_id,
                        ),
                    )
                )
            ).scalar_one_or_none()
            if order_uuid is None:
                raise AppError(ErrorCode.NOT_FOUND)
        ticket_id = uuid7()
        ticket_public = await insert_with_public_id(
            session,
            "TKT",
            lambda pid: pg_insert(SupportTicket).values(
                id=ticket_id,
                public_id=pid,
                user_id=auth.user_id,
                category=category,
                subject=subject,
                related_order_id=order_uuid,
            ),
            constraint="uq_support_tickets_public_id",
        )
        message_id, _ = await _insert_message(
            session, ticket_id, body=message, user_id=auth.user_id
        )
        await attachments.bind(
            session,
            self._grants,
            auth,
            attachment_upload_ids,
            ticket_id=ticket_id,
            message_id=message_id,
        )
        await record_audit(
            session,
            actor=Actor("USER", auth.user_public_id),
            action="support.ticket_created",
            resource_type="support_ticket",
            resource_id=ticket_public,
            after={
                "category": category,
                "source": "USER",
                "attachments": len(attachment_upload_ids),
            },
        )
        return await self._detail(session, auth, ticket_public)

    async def list_tickets(
        self, auth: AuthContext, *, cursor: str | None, limit: int
    ) -> TicketListOut:
        statement = (
            select(SupportTicket, Order.public_id.label("order_public_id"))
            .outerjoin(Order, Order.id == SupportTicket.related_order_id)
            .where(SupportTicket.user_id == auth.user_id)
            .order_by(SupportTicket.created_at.desc(), SupportTicket.id.desc())
            .limit(limit + 1)
        )
        if cursor is not None:
            at, row_id = cursor_datetime(cursor, _LIST_SORT)
            try:
                marker = uuid.UUID(row_id)
            except ValueError:
                raise invalid_cursor() from None
            statement = statement.where(
                tuple_(SupportTicket.created_at, SupportTicket.id) < tuple_(at, marker)
            )
        async with self._db.transaction() as session:
            rows = (await session.execute(statement)).all()
        page = rows[:limit]
        return TicketListOut(
            items=[TicketOut(**_ticket_out(row[0], row.order_public_id)) for row in page],
            next_cursor=encode_cursor(_LIST_SORT, page[-1][0].created_at, page[-1][0].id)
            if len(rows) > limit
            else None,
        )

    async def get_ticket(self, auth: AuthContext, ticket_public_id: str) -> TicketDetailOut:
        async with self._db.transaction() as session:
            return await self._detail(session, auth, ticket_public_id)

    async def post_message(
        self,
        session: AsyncSession,
        auth: AuthContext,
        ticket_public_id: str,
        *,
        message: str,
        attachment_upload_ids: list[str],
    ) -> TicketDetailOut:
        ticket = await self._own_ticket(session, auth, ticket_public_id, lock=True)
        if ticket.status == "CLOSED":
            raise AppError(
                ErrorCode.CONFLICT_STATE, "This ticket is closed. Please open a new ticket."
            )
        await self._grants.limit(auth, "support.messages", MESSAGES_PER_HOUR)
        message_id, message_public = await _insert_message(
            session, ticket.id, body=message, user_id=auth.user_id
        )
        await attachments.bind(
            session,
            self._grants,
            auth,
            attachment_upload_ids,
            ticket_id=ticket.id,
            message_id=message_id,
        )
        new_status = "OPEN" if ticket.status in _REOPEN_ON_USER_MESSAGE else ticket.status
        await session.execute(
            update(SupportTicket)
            .where(SupportTicket.id == ticket.id)
            .values(status=new_status, last_message_at=func.now(), updated_at=func.now())
            .execution_options(synchronize_session=False)
        )
        await record_audit(
            session,
            actor=Actor("USER", auth.user_public_id),
            action="support.user_message_posted",
            resource_type="support_ticket",
            resource_id=ticket.public_id,
            before={"status": ticket.status},
            after={
                "status": new_status,
                "message_id": message_public,
                "attachments": len(attachment_upload_ids),
            },
        )
        return await self._detail(session, auth, ticket_public_id, refresh=True)

    async def issue_attachment_upload(
        self,
        session: AsyncSession,
        auth: AuthContext,
        *,
        content_type: str,
        file_name: str,
        size_bytes: int,
    ) -> UploadOut:
        return await self._grants.issue(
            session,
            auth,
            purpose=attachments.PURPOSE,
            order_id=None,
            content_type=content_type,
            file_name=file_name,
            size_bytes=size_bytes,
        )

    # ---- staff replies: unread state (D-102) -----------------------------------------------
    async def reply_status(self, auth: AuthContext) -> ReplyStatusOut:
        async with self._db.transaction() as session:
            return ReplyStatusOut(has_unread_replies=await _unread_replies(session, auth))

    async def mark_replies_read(self, auth: AuthContext, ticket_public_id: str) -> RepliesReadOut:
        """Marks the staff replies of the caller's own ticket read. Idempotent; another user's
        ticket (or an unknown one) is ``404`` and changes nothing."""
        async with self._db.transaction() as session:
            ticket = await self._own_ticket(session, auth, ticket_public_id)
            await session.execute(
                update(Notification)
                .where(
                    Notification.user_id == auth.user_id,
                    Notification.template_code == DIRECT_REPLY_TEMPLATE,
                    Notification.target_type == "TICKET",
                    Notification.target_public_id == ticket.public_id,
                    Notification.read_at.is_(None),
                )
                .values(read_at=func.now())
                .execution_options(synchronize_session=False)
            )
            remaining = await _unread_replies(session, auth)
        return RepliesReadOut(ticket_id=ticket.public_id, has_unread_replies=remaining)

    # ---- reads --------------------------------------------------------------------------------
    async def _own_ticket(
        self, session: AsyncSession, auth: AuthContext, ticket_public_id: str, *, lock: bool = False
    ) -> SupportTicket:
        statement = select(SupportTicket).where(
            SupportTicket.public_id == public_id(ticket_public_id, "TKT"),
            SupportTicket.user_id == auth.user_id,
        )
        if lock:
            statement = statement.with_for_update()
        ticket = (await session.execute(statement)).scalar_one_or_none()
        if ticket is None:
            raise AppError(ErrorCode.NOT_FOUND)
        return ticket

    async def _detail(
        self,
        session: AsyncSession,
        auth: AuthContext,
        ticket_public_id: str,
        *,
        refresh: bool = False,
    ) -> TicketDetailOut:
        ticket = await self._own_ticket(session, auth, ticket_public_id)
        if refresh:
            await session.refresh(ticket)
        return await ticket_detail(session, ticket)


async def _unread_replies(session: AsyncSession, auth: AuthContext) -> bool:
    """Uses the partial unread index on ``core.notifications``."""
    row = (
        await session.execute(
            select(Notification.id)
            .where(
                Notification.user_id == auth.user_id,
                Notification.read_at.is_(None),
                Notification.template_code == DIRECT_REPLY_TEMPLATE,
            )
            .limit(1)
        )
    ).first()
    return row is not None


async def ticket_detail(session: AsyncSession, ticket: SupportTicket) -> TicketDetailOut:
    """The owner's view: each message's latest revision, marked edited (D-010)."""
    order_public_id = None
    if ticket.related_order_id is not None:
        order_public_id = (
            await session.execute(
                select(Order.public_id).where(Order.id == ticket.related_order_id)
            )
        ).scalar_one()
    latest = (
        select(
            SupportMessageRevision.message_id,
            func.max(SupportMessageRevision.revision_no).label("revision_no"),
        )
        .group_by(SupportMessageRevision.message_id)
        .subquery()
    )
    rows = (
        await session.execute(
            select(
                SupportMessage.id,
                SupportMessage.public_id,
                SupportMessage.author_type,
                SupportMessage.body,
                SupportMessage.created_at,
                SupportMessageRevision.body.label("revised_body"),
                SupportMessageRevision.created_at.label("revised_at"),
            )
            .outerjoin(latest, latest.c.message_id == SupportMessage.id)
            .outerjoin(
                SupportMessageRevision,
                (SupportMessageRevision.message_id == latest.c.message_id)
                & (SupportMessageRevision.revision_no == latest.c.revision_no),
            )
            .where(SupportMessage.ticket_id == ticket.id)
            .order_by(SupportMessage.created_at, SupportMessage.id)
        )
    ).all()
    files = await attachments.views_for(session, message_ids=[row.id for row in rows])
    messages = [
        MessageOut(
            message_id=row.public_id,
            author="USER" if row.author_type == "USER" else "CUSTOMER_CARE",
            body=row.revised_body if row.revised_body is not None else row.body,
            edited=row.revised_body is not None,
            edited_at=row.revised_at,
            created_at=row.created_at,
            attachments=files.get(row.id, []),
        )
        for row in rows
    ]
    return TicketDetailOut(**_ticket_out(ticket, order_public_id), messages=messages)
