"""The Message Box (PDF §80; owner decisions D-078; engineering specifics D-079).

* ``GET /v1/notifications``: the caller's notifications, targeted admin alerts and broadcast
  announcements, newest first; ``category=REPORT`` is the report section; with the unread count.
* ``POST /v1/notifications/{id}/read``: mark one of the caller's own items read (idempotent).

Every item is read-only and server-generated. Restricted accounts keep access (D-076).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request

from strading.api.routes.schemas import error_responses
from strading.auth.dependencies import READ_LIMIT, CurrentAuth
from strading.core.envelope import SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.notifications.service import MessageBoxService
from strading.notifications.templates import Category
from strading.notifications.views import NotificationListOut, NotificationReadOut

router = APIRouter(prefix="/v1/notifications", tags=["notifications"])
_ERRORS = error_responses(401, 404, 422, 503)


def message_box(request: Request) -> MessageBoxService:
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return MessageBoxService(db)


MessageBox = Annotated[MessageBoxService, Depends(message_box)]


@router.get(
    "",
    response_model=SuccessEnvelope[NotificationListOut],
    responses=_ERRORS,
    dependencies=[READ_LIMIT],
)
async def list_notifications(
    auth: CurrentAuth,
    service: MessageBox,
    category: Category | None = None,
    unread_only: bool = False,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> SuccessEnvelope[NotificationListOut]:
    return success(
        await service.list_items(
            auth, category=category, unread_only=unread_only, cursor=cursor, limit=limit
        )
    )


@router.post(
    "/{notification_id}/read",
    response_model=SuccessEnvelope[NotificationReadOut],
    responses=_ERRORS,
)
async def mark_read(
    notification_id: Annotated[str, Path(max_length=32)], auth: CurrentAuth, service: MessageBox
) -> SuccessEnvelope[NotificationReadOut]:
    return success(await service.mark_read(auth, notification_id))
