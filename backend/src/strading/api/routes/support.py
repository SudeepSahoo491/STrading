"""Customer support (PDF §32; owner decisions D-078; engineering specifics D-079).

* ``POST /v1/support/tickets``: open a ticket in one of the ten §32 categories.
* ``GET /v1/support/tickets`` and ``GET /v1/support/tickets/{id}``: the caller's own tickets
  (others get ``404``), with each message's latest revision and an "edited" marker.
* ``POST /v1/support/tickets/{id}/messages``: add a message (and up to five attachments).
* ``POST /v1/support/attachment-uploads``: a signed upload for a support or report attachment
  (the approved V1 formats and sizes; checked again by the media pipeline).
* ``GET /v1/support/replies/unread`` and ``POST /v1/support/tickets/{id}/replies/read``: the
  unread state of staff replies, which live in the ticket conversation, not in the Message Box
  (owner, C-8 amended for V1, D-102).
* ``GET /v1/support/help-resources``: the community (Telegram) link and the tutorial videos,
  each through a short-lived signed URL (owner, D-155).

Ticket, message and upload mutations need an ``Idempotency-Key``; marking replies read is
idempotent by nature, like marking a notification read. Restricted accounts keep full access
(D-076). Priority, status and the ticket owner are server values; the client cannot set them.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import Field, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from strading.api.routes.order_schemas import FileIn
from strading.api.routes.schemas import error_responses
from strading.auth.dependencies import (
    READ_LIMIT,
    CurrentAuth,
    auth_services,
    authenticated_principal,
)
from strading.core.envelope import StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.ops.idempotency import IdempotencyGuard, IdempotentOutcome, idempotency
from strading.products.views import UploadOut
from strading.support.tickets import SupportService
from strading.support.tutorials import HelpResourcesOut, help_resources
from strading.support.uploads import UploadGrants
from strading.support.views import (
    RepliesReadOut,
    ReplyStatusOut,
    TicketCategory,
    TicketDetailOut,
    TicketListOut,
)

router = APIRouter(prefix="/v1/support", tags=["support"])
_WRITE_ERRORS = error_responses(401, 404, 409, 422, 429, 503)
_READ_ERRORS = error_responses(401, 404, 422, 503)

Subject = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Body = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
TicketId = Annotated[str, Path(max_length=32)]
UploadIds = Annotated[list[Annotated[str, Field(max_length=32)]], Field(max_length=5)]


class TicketIn(StrictModel):
    category: TicketCategory
    subject: Subject
    message: Body
    related_order_id: str | None = Field(default=None, max_length=32)
    attachment_upload_ids: UploadIds = Field(default_factory=list)


class MessageIn(StrictModel):
    message: Body
    attachment_upload_ids: UploadIds = Field(default_factory=list)


def upload_grants(request: Request) -> UploadGrants:
    return UploadGrants(
        auth_services(request),
        getattr(request.app.state, "storage_services", None),
        request.app.state.settings,
    )


def support_service(request: Request) -> SupportService:
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return SupportService(db, upload_grants(request))


Support = Annotated[SupportService, Depends(support_service)]
TicketGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("support.ticket_create", authenticated_principal, scope_to_path=False)),
]
MessageGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("support.message_create", authenticated_principal, scope_to_path=True)),
]
UploadGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("support.attachment_upload", authenticated_principal)),
]


@router.post(
    "/tickets",
    status_code=201,
    response_model=SuccessEnvelope[TicketDetailOut],
    responses=_WRITE_ERRORS,
)
async def create_ticket(
    body: TicketIn, auth: CurrentAuth, service: Support, guard: TicketGuard
) -> Any:
    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            201,
            await service.create_ticket(
                session,
                auth,
                category=body.category,
                subject=body.subject,
                message=body.message,
                related_order_id=body.related_order_id,
                attachment_upload_ids=body.attachment_upload_ids,
            ),
        )

    return await guard.run(operation)


@router.get(
    "/tickets",
    response_model=SuccessEnvelope[TicketListOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def list_tickets(
    auth: CurrentAuth,
    service: Support,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> SuccessEnvelope[TicketListOut]:
    return success(await service.list_tickets(auth, cursor=cursor, limit=limit))


@router.get(
    "/tickets/{ticket_id}",
    response_model=SuccessEnvelope[TicketDetailOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def get_ticket(
    ticket_id: TicketId, auth: CurrentAuth, service: Support
) -> SuccessEnvelope[TicketDetailOut]:
    return success(await service.get_ticket(auth, ticket_id))


@router.get(
    "/replies/unread",
    response_model=SuccessEnvelope[ReplyStatusOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def reply_status(auth: CurrentAuth, service: Support) -> SuccessEnvelope[ReplyStatusOut]:
    """Whether a staff reply in the caller's own tickets is still unread (D-102)."""
    return success(await service.reply_status(auth))


@router.post(
    "/tickets/{ticket_id}/replies/read",
    response_model=SuccessEnvelope[RepliesReadOut],
    responses=_READ_ERRORS,
)
async def mark_replies_read(
    ticket_id: TicketId, auth: CurrentAuth, service: Support
) -> SuccessEnvelope[RepliesReadOut]:
    """Marks the staff replies of the caller's own ticket read once its conversation was
    shown (D-102). Idempotent, like marking a notification read, so no ``Idempotency-Key``;
    another user's ticket is ``404``."""
    return success(await service.mark_replies_read(auth, ticket_id))


@router.post(
    "/tickets/{ticket_id}/messages",
    status_code=201,
    response_model=SuccessEnvelope[TicketDetailOut],
    responses=_WRITE_ERRORS,
)
async def post_message(
    ticket_id: TicketId,
    body: MessageIn,
    auth: CurrentAuth,
    service: Support,
    guard: MessageGuard,
) -> Any:
    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            201,
            await service.post_message(
                session,
                auth,
                ticket_id,
                message=body.message,
                attachment_upload_ids=body.attachment_upload_ids,
            ),
        )

    return await guard.run(operation)


@router.post(
    "/attachment-uploads",
    status_code=201,
    response_model=SuccessEnvelope[UploadOut],
    responses=_WRITE_ERRORS,
)
async def attachment_upload(
    body: FileIn, auth: CurrentAuth, service: Support, guard: UploadGuard
) -> Any:
    """A signed PUT for one attachment, bound to the caller; used by a ticket message or a
    product report within the upload's lifetime."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            201,
            await service.issue_attachment_upload(
                session,
                auth,
                content_type=body.content_type,
                file_name=body.file_name,
                size_bytes=body.size_bytes,
            ),
        )

    return await guard.run(operation)


@router.get(
    "/help-resources",
    response_model=SuccessEnvelope[HelpResourcesOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def get_help_resources(auth: CurrentAuth, request: Request) -> Any:
    """The Telegram link and the tutorial videos for Customer Care (D-155). Any signed-in
    member; the video links expire after an hour and the app asks again on each visit."""
    del auth  # signed in is enough; nothing here is personal
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    async with db.transaction() as session:
        return success(
            await help_resources(
                session,
                getattr(request.app.state, "storage_services", None),
                now=datetime.now(UTC),
            )
        )
