"""Response models for support tickets (PDF §32; D-078). Staff identities are never shown to
users: a staff reply is authored by "Customer Care"."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from strading.core.envelope import StrictModel

TicketCategory = Literal[
    "PAYMENT",
    "PURCHASE",
    "SALE",
    "REWARD",
    "COMMISSION",
    "LICENCE",
    "COPYRIGHT",
    "FRAUD",
    "ACCOUNT",
    "OTHER",
]
TicketStatus = Literal["OPEN", "IN_PROGRESS", "AWAITING_USER", "RESOLVED", "CLOSED"]
TicketPriority = Literal["LOW", "NORMAL", "HIGH", "URGENT"]
AttachmentStatus = Literal["PROCESSING", "ACCEPTED", "REJECTED"]


class AttachmentOut(StrictModel):
    attachment_id: str
    content_type: str
    size_bytes: int
    status: AttachmentStatus
    rejection_reason: str | None = None


class MessageOut(StrictModel):
    message_id: str
    author: Literal["USER", "CUSTOMER_CARE"]
    body: str
    edited: bool
    edited_at: datetime | None
    created_at: datetime
    attachments: list[AttachmentOut]


class TicketOut(StrictModel):
    ticket_id: str
    category: TicketCategory
    subject: str
    priority: TicketPriority
    status: TicketStatus
    related_order_id: str | None
    related_case_id: str | None
    created_at: datetime
    updated_at: datetime
    last_message_at: datetime


class TicketDetailOut(TicketOut):
    messages: list[MessageOut]


class TicketListOut(StrictModel):
    items: list[TicketOut]
    next_cursor: str | None


class ReplyStatusOut(StrictModel):
    """Whether any staff reply in the caller's own tickets is still unread (D-102)."""

    has_unread_replies: bool


class RepliesReadOut(StrictModel):
    """The answer after the replies of one ticket were marked read: the ticket and whether
    unread replies remain in the caller's other tickets (D-102)."""

    ticket_id: str
    has_unread_replies: bool


class StaffRevisionOut(StrictModel):
    revision_no: int
    body: str
    edited_by: str | None
    reason: str | None
    created_at: datetime


class StaffMessageOut(StrictModel):
    """The staff view (P10 endpoint): every revision of a reply, the original first."""

    message_id: str
    author_type: Literal["USER", "STAFF"]
    author_staff_id: str | None
    revisions: list[StaffRevisionOut]
    attachments: list[AttachmentOut]
