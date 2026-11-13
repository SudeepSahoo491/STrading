"""Customer Care and the Message Box (PDF §24, §32, §80; owner D-010 via D-078, D-026 via D-078,
D-080 item 1). The P9 service layer, unchanged:

* support tickets (owner-only for users; staff here): replies authored as Customer Care,
  revisioned edits of one's own reply (the original kept, the user sees "edited"), status and
  priority;
* targeted Message Box alerts from the server-side template catalogue (validated values only,
  never free-form markup), their revisions, and broadcasts. Push delivery is not part of P10
  (FCM in P11/P12); the Message Box is the channel.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field
from sqlalchemy import select

from strading.admin_api.common import (
    ERRORS,
    Cursor,
    Limit,
    PublicId,
    Reason,
    UserFilter,
    optional_user_id,
    page,
)
from strading.admin_api.deps import Db, require, staff_services
from strading.audit.writer import record_audit
from strading.auth.staff import StaffPrincipal
from strading.core.envelope import StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id
from strading.db.models.evidence import EvidenceFile
from strading.db.models.identity import User
from strading.db.models.notifications import AdminAlert, AdminAlertRevision, Broadcast
from strading.db.models.orders import Order
from strading.db.models.support import SupportAttachment, SupportTicket
from strading.notifications import staff as notices
from strading.notifications.templates import ALERT_TEMPLATES, BROADCAST_CODES, BroadcastCode
from strading.storage.services import StorageServices
from strading.support import staff as support
from strading.support.views import StaffMessageOut

router = APIRouter(prefix="/v1/admin", tags=["admin-support"])

ReadSupport = Annotated[StaffPrincipal, Depends(require("support.read"))]
ManageSupport = Annotated[StaffPrincipal, Depends(require("support.manage"))]
Notify = Annotated[StaffPrincipal, Depends(require("notifications.manage"))]
Status = Annotated[str | None, Query(pattern=r"^[A-Z_]{3,32}$")]
ATTACHMENT_URL_TTL = timedelta(minutes=5)


class AttachmentFileOut(StrictModel):
    url: str
    expires_at: datetime


class TicketItem(StrictModel):
    ticket_id: str
    user_id: str
    category: str
    subject: str
    priority: str
    status: str
    source: str
    last_message_at: datetime | None
    created_at: datetime


class TicketList(StrictModel):
    items: list[TicketItem]
    next_cursor: str | None


class TicketDetail(TicketItem):
    messages: list[StaffMessageOut]
    # D-122 item 1: the order the ticket is about, opened with both parties' evidence.
    related_order_id: str | None = None


class ReplyIn(StrictModel):
    body: Annotated[str, Field(min_length=1, max_length=4000)]
    status_after: Literal["IN_PROGRESS", "AWAITING_USER", "RESOLVED"] = "AWAITING_USER"


class EditIn(StrictModel):
    body: Annotated[str, Field(min_length=1, max_length=4000)]
    reason: Reason


class TicketStatusIn(StrictModel):
    status: support.StaffStatus
    reason: Reason


class PriorityIn(StrictModel):
    priority: support.Priority
    reason: Reason


class AlertIn(StrictModel):
    user_id: Annotated[str, Field(min_length=8, max_length=20)]
    template_code: Annotated[str, Field(min_length=3, max_length=40)]
    params: dict[str, Any] = Field(default_factory=dict)
    reason: Reason
    target_type: (
        Literal["ORDER", "TICKET", "CASE", "REFUND", "PRODUCT", "LISTING", "REPORT"] | None
    ) = None
    target_id: Annotated[str | None, Field(min_length=8, max_length=20)] = None


class AlertReviseIn(StrictModel):
    params: dict[str, Any] = Field(default_factory=dict)
    reason: Reason


class AlertRevisionOut(StrictModel):
    revision_no: int
    title: str
    body: str
    edited_by: str
    reason: str
    created_at: datetime


class AlertOut(StrictModel):
    alert_id: str
    user_id: str
    template_code: str
    title: str
    body: str
    created_by: str
    created_at: datetime
    revisions: list[AlertRevisionOut]


class AlertList(StrictModel):
    items: list[AlertOut]
    next_cursor: str | None


class TemplateOut(StrictModel):
    code: str
    title: str
    body: str
    required: list[str]


class TemplateList(StrictModel):
    alerts: list[TemplateOut]
    broadcasts: list[str]


class BroadcastIn(StrictModel):
    template_code: BroadcastCode
    title: Annotated[str, Field(min_length=1, max_length=120)]
    body: Annotated[str, Field(min_length=1, max_length=2000)]
    reason: Reason
    user_ids: Annotated[list[str] | None, Field(max_length=1000)] = None


class BroadcastOut(StrictModel):
    broadcast_id: str
    template_code: str
    title: str
    body: str
    audience: str
    recipient_count: int
    created_by: str
    created_at: datetime


class BroadcastList(StrictModel):
    items: list[BroadcastOut]
    next_cursor: str | None


def _ticket(ticket: SupportTicket, user: str) -> TicketItem:
    return TicketItem(
        ticket_id=ticket.public_id,
        user_id=user,
        category=ticket.category,
        subject=ticket.subject,
        priority=ticket.priority,
        status=ticket.status,
        source=ticket.source,
        last_message_at=ticket.last_message_at,
        created_at=ticket.created_at,
    )


async def _detail(session: Any, principal: StaffPrincipal, ticket_id: str) -> TicketDetail:
    try:
        public_id = normalize_public_id(ticket_id, expected_prefix="TKT")
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None
    row = (
        await session.execute(
            select(SupportTicket, User.public_id)
            .join(User, User.id == SupportTicket.user_id)
            .where(SupportTicket.public_id == public_id)
        )
    ).one_or_none()
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND)
    messages = await support.staff_messages(session, principal, ticket_public_id=public_id)
    related = None
    if row[0].related_order_id is not None:
        related = (
            await session.execute(
                select(Order.public_id).where(Order.id == row[0].related_order_id)
            )
        ).scalar_one_or_none()
    return TicketDetail(
        **_ticket(row[0], row[1]).model_dump(), messages=messages, related_order_id=related
    )


# ---- attachments (D-121) ---------------------------------------------------------------------
@router.get(
    "/attachments/{attachment_id}/file",
    response_model=SuccessEnvelope[AttachmentFileOut],
    responses=ERRORS,
)
async def view_attachment_file(
    attachment_id: PublicId, request: Request, principal: ReadSupport, db: Db
) -> SuccessEnvelope[AttachmentFileOut]:
    """A 5-minute signed URL to a ticket or report attachment that passed the scan (an audited
    view; never a permanent or public URL)."""
    storage: StorageServices | None = getattr(request.app.state, "storage_services", None)
    if storage is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    try:
        public_id = normalize_public_id(attachment_id, expected_prefix="ATT")
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None
    async with db.transaction() as session:
        row = (
            await session.execute(
                select(EvidenceFile)
                .join(SupportAttachment, SupportAttachment.upload_id == EvidenceFile.upload_id)
                .where(SupportAttachment.public_id == public_id)
            )
        ).scalar_one_or_none()
        if row is None or row.status != "CLEAN":
            raise AppError(ErrorCode.NOT_FOUND)
        await record_audit(
            session,
            actor=principal.actor,
            action="attachment.viewed",
            resource_type="support_attachment",
            resource_id=public_id,
        )
    url = storage.signer.signed_get(bucket=row.bucket, key=row.object_key, ttl=ATTACHMENT_URL_TTL)
    return success(
        AttachmentFileOut(url=url, expires_at=staff_services(request).clock() + ATTACHMENT_URL_TTL)
    )


# ---- support tickets ----------------------------------------------------------------------------
@router.get("/support", response_model=SuccessEnvelope[TicketList], responses=ERRORS)
async def list_tickets(
    principal: ReadSupport,
    db: Db,
    status: Status = None,
    priority: Status = None,
    category: Status = None,
    user_id: UserFilter = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[TicketList]:
    statement = select(SupportTicket, User.public_id.label("user")).join(
        User, User.id == SupportTicket.user_id
    )
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        if uid is not None:
            statement = statement.where(SupportTicket.user_id == uid)
        for column, value in (
            (SupportTicket.status, status),
            (SupportTicket.priority, priority),
            (SupportTicket.category, category),
        ):
            if value is not None:
                statement = statement.where(column == value)
        rows, next_cursor = await page(
            session,
            statement,
            created=SupportTicket.created_at,
            key=SupportTicket.public_id,
            sort="admin_tickets",
            cursor=cursor,
            limit=limit,
        )
    return success(
        TicketList(
            items=[_ticket(row.SupportTicket, row.user) for row in rows], next_cursor=next_cursor
        )
    )


@router.get(
    "/support/tickets/{ticket_id}", response_model=SuccessEnvelope[TicketDetail], responses=ERRORS
)
async def get_ticket(
    ticket_id: PublicId, principal: ReadSupport, db: Db
) -> SuccessEnvelope[TicketDetail]:
    """The ticket with every message and every revision of each staff reply (D-010)."""
    async with db.transaction() as session:
        return success(await _detail(session, principal, ticket_id))


@router.post(
    "/support/tickets/{ticket_id}/messages",
    status_code=201,
    response_model=SuccessEnvelope[TicketDetail],
    responses=ERRORS,
)
async def reply(
    ticket_id: PublicId, body: ReplyIn, principal: ManageSupport, db: Db
) -> SuccessEnvelope[TicketDetail]:
    async with db.transaction() as session:
        await support.reply(
            session,
            principal,
            ticket_public_id=ticket_id,
            body=body.body,
            status_after=body.status_after,
        )
        return success(await _detail(session, principal, ticket_id))


@router.patch(
    "/support/tickets/{ticket_id}/messages/{message_id}",
    response_model=SuccessEnvelope[TicketDetail],
    responses=ERRORS,
)
async def edit_reply(
    ticket_id: PublicId, message_id: PublicId, body: EditIn, principal: ManageSupport, db: Db
) -> SuccessEnvelope[TicketDetail]:
    """A revision of one's own reply; the original stays (D-010)."""
    async with db.transaction() as session:
        await support.edit_reply(
            session, principal, message_public_id=message_id, body=body.body, reason=body.reason
        )
        return success(await _detail(session, principal, ticket_id))


@router.post(
    "/support/tickets/{ticket_id}/status",
    response_model=SuccessEnvelope[TicketDetail],
    responses=ERRORS,
)
async def set_status(
    ticket_id: PublicId, body: TicketStatusIn, principal: ManageSupport, db: Db
) -> SuccessEnvelope[TicketDetail]:
    async with db.transaction() as session:
        await support.set_status(
            session, principal, ticket_public_id=ticket_id, status=body.status, reason=body.reason
        )
        return success(await _detail(session, principal, ticket_id))


@router.post(
    "/support/tickets/{ticket_id}/priority",
    response_model=SuccessEnvelope[TicketDetail],
    responses=ERRORS,
)
async def set_priority(
    ticket_id: PublicId, body: PriorityIn, principal: ManageSupport, db: Db
) -> SuccessEnvelope[TicketDetail]:
    async with db.transaction() as session:
        await support.set_priority(
            session,
            principal,
            ticket_public_id=ticket_id,
            priority=body.priority,
            reason=body.reason,
        )
        return success(await _detail(session, principal, ticket_id))


# ---- Message Box alerts and broadcasts ----------------------------------------------------------
@router.get(
    "/notification-templates", response_model=SuccessEnvelope[TemplateList], responses=ERRORS
)
async def templates(principal: Notify) -> SuccessEnvelope[TemplateList]:
    return success(
        TemplateList(
            alerts=[
                TemplateOut(code=code, title=t.title, body=t.body, required=sorted(t.required))
                for code, t in ALERT_TEMPLATES.items()
            ],
            broadcasts=sorted(BROADCAST_CODES),
        )
    )


async def _alert(session: Any, alert: AdminAlert, user: str) -> AlertOut:
    revisions = (
        await session.execute(
            select(AdminAlertRevision)
            .where(AdminAlertRevision.alert_id == alert.id)
            .order_by(AdminAlertRevision.revision_no)
        )
    ).scalars()
    return AlertOut(
        alert_id=alert.public_id,
        user_id=user,
        template_code=alert.template_code,
        title=alert.title,
        body=alert.body,
        created_by=alert.created_by_staff_id,
        created_at=alert.created_at,
        revisions=[
            AlertRevisionOut(
                revision_no=r.revision_no,
                title=r.title,
                body=r.body,
                edited_by=r.edited_by_staff_id,
                reason=r.reason,
                created_at=r.created_at,
            )
            for r in revisions
        ],
    )


async def _alert_by_public(session: Any, alert_public_id: str) -> AlertOut:
    row = (
        await session.execute(
            select(AdminAlert, User.public_id)
            .join(User, User.id == AdminAlert.user_id)
            .where(AdminAlert.public_id == alert_public_id)
        )
    ).one()
    return await _alert(session, row[0], row[1])


@router.get("/alerts", response_model=SuccessEnvelope[AlertList], responses=ERRORS)
async def list_alerts(
    principal: Notify,
    db: Db,
    user_id: UserFilter = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[AlertList]:
    statement = select(AdminAlert, User.public_id.label("user")).join(
        User, User.id == AdminAlert.user_id
    )
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        if uid is not None:
            statement = statement.where(AdminAlert.user_id == uid)
        rows, next_cursor = await page(
            session,
            statement,
            created=AdminAlert.created_at,
            key=AdminAlert.public_id,
            sort="admin_alerts",
            cursor=cursor,
            limit=limit,
        )
        items = [await _alert(session, row.AdminAlert, row.user) for row in rows]
    return success(AlertList(items=items, next_cursor=next_cursor))


@router.post("/alerts", status_code=201, response_model=SuccessEnvelope[AlertOut], responses=ERRORS)
async def send_alert(body: AlertIn, principal: Notify, db: Db) -> SuccessEnvelope[AlertOut]:
    """A targeted, read-only Message Box alert from the template catalogue (D-078)."""
    async with db.transaction() as session:
        alert_id = await notices.send_alert(
            session,
            principal,
            user_public_id=body.user_id,
            template_code=body.template_code,
            params=body.params,
            reason=body.reason,
            target_type=body.target_type,
            target_id=body.target_id,
        )
        return success(await _alert_by_public(session, alert_id))


@router.patch("/alerts/{alert_id}", response_model=SuccessEnvelope[AlertOut], responses=ERRORS)
async def revise_alert(
    alert_id: PublicId, body: AlertReviseIn, principal: Notify, db: Db
) -> SuccessEnvelope[AlertOut]:
    """A new revision of one's own alert; the user sees the latest with "edited" (D-078)."""
    async with db.transaction() as session:
        await notices.revise_alert(
            session, principal, alert_public_id=alert_id, params=body.params, reason=body.reason
        )
        return success(await _alert_by_public(session, alert_id.upper()))


@router.get("/broadcasts", response_model=SuccessEnvelope[BroadcastList], responses=ERRORS)
async def list_broadcasts(
    principal: Notify, db: Db, cursor: Cursor = None, limit: Limit = 50
) -> SuccessEnvelope[BroadcastList]:
    async with db.transaction() as session:
        rows, next_cursor = await page(
            session,
            select(Broadcast),
            created=Broadcast.created_at,
            key=Broadcast.public_id,
            sort="admin_broadcasts",
            cursor=cursor,
            limit=limit,
        )
    return success(
        BroadcastList(
            items=[
                BroadcastOut(
                    broadcast_id=row.Broadcast.public_id,
                    template_code=row.Broadcast.template_code,
                    title=row.Broadcast.title,
                    body=row.Broadcast.body,
                    audience=row.Broadcast.audience,
                    recipient_count=row.Broadcast.recipient_count,
                    created_by=row.Broadcast.created_by_staff_id,
                    created_at=row.Broadcast.created_at,
                )
                for row in rows
            ],
            next_cursor=next_cursor,
        )
    )


@router.post(
    "/broadcasts", status_code=201, response_model=SuccessEnvelope[BroadcastOut], responses=ERRORS
)
async def send_broadcast(
    body: BroadcastIn, principal: Notify, db: Db
) -> SuccessEnvelope[BroadcastOut]:
    """A read-only announcement to everyone or to listed users (D-078)."""
    async with db.transaction() as session:
        broadcast_id, _ = await notices.send_broadcast(
            session,
            principal,
            template_code=body.template_code,
            title=body.title,
            body=body.body,
            reason=body.reason,
            user_public_ids=body.user_ids,
        )
        row = (
            await session.execute(select(Broadcast).where(Broadcast.public_id == broadcast_id))
        ).scalar_one()
    return success(
        BroadcastOut(
            broadcast_id=row.public_id,
            template_code=row.template_code,
            title=row.title,
            body=row.body,
            audience=row.audience,
            recipient_count=row.recipient_count,
            created_by=row.created_by_staff_id,
            created_at=row.created_at,
        )
    )
