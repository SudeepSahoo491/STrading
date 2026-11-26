"""The tutorial behind the customer app's Home Tutorial button (owner decision D-155, change
request #21). SUPER_ADMIN only, a fresh step-up for every change, every change audited.

Each of the three slots is a heading with an optional text and an optional MP4 video (at least
one of the two); a slot appears in the app only once it has one.

* ``GET /tutorials``: the three slots, with a short-lived preview link for each video.
* ``POST /tutorials/{slot}/uploads``: a signed PUT for one MP4 (at most 300 MiB) straight into
  the private tutorials bucket. Nothing is shown to members yet.
* ``POST /tutorials/{slot}``: save the slot: its heading, its text (empty keeps none) and, with
  ``upload_id``, the uploaded video (checked first: it exists, its size, the MP4 signature).
  Without ``upload_id`` the slot keeps the video it has. A replaced video's file is deleted.
* ``POST /tutorials/{slot}/remove-video``: remove only the video (the slot goes if it has no
  text).
* ``POST /tutorials/{slot}/remove``: remove the slot and its video file.

Members see a change the next time the app asks: no app release is needed.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, Protocol

from fastapi import APIRouter, Depends, Path, Request
from pydantic import Field, StringConstraints
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from strading.admin_api.common import ERRORS, guard
from strading.admin_api.deps import Db, require
from strading.audit.writer import record_audit
from strading.auth.staff import StaffPrincipal
from strading.core.envelope import StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.db.models.support import TutorialItem
from strading.ops.idempotency import IdempotencyGuard, IdempotentOutcome
from strading.owned.content_store import ContentStore, ContentUnavailableError, StoredObject
from strading.owned.retention import StorageDeleteError
from strading.storage.services import StorageServices
from strading.support.tutorials import (
    MAX_BODY_CHARS,
    MAX_VIDEO_BYTES,
    PLAYBACK_TTL,
    SLOTS,
    UPLOAD_TTL,
    VIDEO_CONTENT_TYPE,
    is_mp4_header,
    object_key,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/admin", tags=["admin-tutorials"])

ConfigRead = Annotated[StaffPrincipal, Depends(require("config.read"))]
ConfigManage = Annotated[StaffPrincipal, Depends(require("config.manage", step_up=True))]
UploadGuard = Annotated[IdempotencyGuard, Depends(guard("tutorials.upload"))]
SaveGuard = Annotated[IdempotencyGuard, Depends(guard("tutorials.save"))]
RemoveVideoGuard = Annotated[IdempotencyGuard, Depends(guard("tutorials.remove_video"))]
RemoveGuard = Annotated[IdempotencyGuard, Depends(guard("tutorials.remove"))]
Slot = Annotated[int, Path(ge=1, le=3)]
Heading = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^\x00-\x1f\x7f]+$"
    ),
]
Body = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_BODY_CHARS)]


class TutorialSlotOut(StrictModel):
    slot: int
    heading: str | None
    body: str | None
    has_video: bool
    size_bytes: int | None
    preview_url: str | None
    updated_by: str | None
    updated_at: datetime | None


class TutorialSlotsOut(StrictModel):
    items: list[TutorialSlotOut]
    max_bytes: int = MAX_VIDEO_BYTES
    max_body_chars: int = MAX_BODY_CHARS
    content_type: str = VIDEO_CONTENT_TYPE
    available: bool


class TutorialUploadIn(StrictModel):
    content_type: Literal["video/mp4"]
    size_bytes: Annotated[int, Field(ge=1, le=MAX_VIDEO_BYTES)]


class TutorialUploadOut(StrictModel):
    upload_id: str
    method: Literal["PUT"] = "PUT"
    signed_put_url: str
    required_headers: dict[str, str]
    expires_at: datetime


class TutorialSaveIn(StrictModel):
    heading: Heading
    # Empty or null: no text.
    body: Body | None = None
    # A newly uploaded video for this slot; omit to keep the slot's current video.
    upload_id: uuid.UUID | None = None


class TutorialStore(ContentStore, Protocol):
    """Reads a stored video's size and first bytes, and deletes replaced files."""

    async def delete(self, bucket: str, key: str) -> bool: ...


def _bucket(request: Request) -> str | None:
    storage: StorageServices | None = getattr(request.app.state, "storage_services", None)
    return storage.buckets.tutorials if storage is not None else None


def _storage(request: Request) -> tuple[StorageServices, str]:
    storage: StorageServices | None = getattr(request.app.state, "storage_services", None)
    if storage is None or storage.buckets.tutorials is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE, "Tutorial video storage is not set up.")
    return storage, storage.buckets.tutorials


def _store(request: Request) -> TutorialStore:
    store: TutorialStore | None = getattr(request.app.state, "tutorial_store", None)
    if store is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE, "Tutorial video storage is not set up.")
    return store


async def _slots(session: AsyncSession, request: Request) -> TutorialSlotsOut:
    storage: StorageServices | None = getattr(request.app.state, "storage_services", None)
    bucket = _bucket(request)
    rows = {row.slot: row for row in (await session.execute(select(TutorialItem))).scalars()}
    items = []
    for slot in SLOTS:
        row = rows.get(slot)
        preview = None
        if row is not None and row.object_key is not None and storage and bucket:
            preview = storage.signer.signed_get(bucket=bucket, key=row.object_key, ttl=PLAYBACK_TTL)
        items.append(
            TutorialSlotOut(
                slot=slot,
                heading=None if row is None else row.heading,
                body=None if row is None else row.body,
                has_video=row is not None and row.object_key is not None,
                size_bytes=None if row is None else row.size_bytes,
                preview_url=preview,
                updated_by=None if row is None else row.updated_by,
                updated_at=None if row is None else row.updated_at,
            )
        )
    return TutorialSlotsOut(items=items, available=bucket is not None)


async def _delete_file(request: Request, key: str) -> None:
    """Best effort: the row is the truth; an orphaned file is only storage, never shown."""
    store: TutorialStore | None = getattr(request.app.state, "tutorial_store", None)
    bucket = _bucket(request)
    if store is None or bucket is None:
        return
    try:
        await store.delete(bucket, key)
    except StorageDeleteError:
        logger.warning("tutorial_file_delete_failed", extra={"object_key": key})


async def _checked_video(request: Request, slot: int, upload_id: uuid.UUID) -> tuple[str, int]:
    """The uploaded file's key and size, after checking it is there and is an MP4."""
    _, bucket = _storage(request)
    store = _store(request)
    key = object_key(slot, upload_id)
    try:
        stored: StoredObject = await store.stat(bucket, key)
    except ContentUnavailableError:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "The video was not uploaded. Upload it again."
        ) from None
    if not 0 < stored.size <= MAX_VIDEO_BYTES:
        raise AppError(ErrorCode.VALIDATION_ERROR, "The video is larger than 300 MB.")
    head = b""
    try:
        async for chunk in store.read(bucket, key, stored, 0, 11):
            head += chunk
    except ContentUnavailableError:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE) from None
    if not is_mp4_header(head):
        await _delete_file(request, key)
        raise AppError(ErrorCode.VALIDATION_ERROR, "This file is not an MP4 video.")
    return key, stored.size


async def _locked(session: AsyncSession, slot: int) -> TutorialItem | None:
    return (
        await session.execute(
            select(TutorialItem).where(TutorialItem.slot == slot).with_for_update()
        )
    ).scalar_one_or_none()


def _snapshot(row: TutorialItem | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {"heading": row.heading, "has_text": row.body is not None, "file": row.object_key}


@router.get("/tutorials", response_model=SuccessEnvelope[TutorialSlotsOut], responses=ERRORS)
async def list_tutorials(principal: ConfigRead, db: Db, request: Request) -> Any:
    """The three tutorial slots and what members see in each."""
    async with db.transaction() as session:
        return success(await _slots(session, request))


@router.post(
    "/tutorials/{slot}/uploads",
    status_code=201,
    response_model=SuccessEnvelope[TutorialUploadOut],
    responses=ERRORS,
)
async def issue_upload(
    slot: Slot,
    body: TutorialUploadIn,
    principal: ConfigManage,
    idem: UploadGuard,
    request: Request,
) -> Any:
    """A signed PUT for one MP4. The video is not shown until the slot is saved with it."""
    storage, bucket = _storage(request)

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        upload_id = uuid.uuid4()
        signed = storage.signer.signed_put(
            bucket=bucket,
            key=object_key(slot, upload_id),
            content_type=VIDEO_CONTENT_TYPE,
            max_bytes=body.size_bytes,
            ttl=UPLOAD_TTL,
        )
        await record_audit(
            session,
            actor=principal.actor,
            action="tutorial.upload_issued",
            resource_type="tutorial",
            resource_id=f"slot{slot}",
            after={"upload_id": str(upload_id), "size_bytes": body.size_bytes},
        )
        return IdempotentOutcome(
            201,
            TutorialUploadOut(
                upload_id=str(upload_id),
                signed_put_url=signed.url,
                required_headers=signed.headers,
                expires_at=datetime.now(UTC) + UPLOAD_TTL,
            ),
        )

    return await idem.run(operation)


@router.post(
    "/tutorials/{slot}", response_model=SuccessEnvelope[TutorialSlotsOut], responses=ERRORS
)
async def save_tutorial(
    slot: Slot,
    body: TutorialSaveIn,
    principal: ConfigManage,
    idem: SaveGuard,
    request: Request,
) -> Any:
    """Save the slot's heading and text and, with ``upload_id``, its new video."""
    text = body.body or None
    video = None if body.upload_id is None else await _checked_video(request, slot, body.upload_id)
    replaced: list[str] = []

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        row = await _locked(session, slot)
        before = _snapshot(row)
        key, size = video if video is not None else (None, None)
        if video is None and row is not None:
            key, size = row.object_key, row.size_bytes
        if text is None and key is None:
            raise AppError(ErrorCode.VALIDATION_ERROR, "Add a text or a video to this slot.")
        if row is None:
            row = TutorialItem(slot=slot)
            session.add(row)
        elif video is not None and row.object_key is not None and row.object_key != key:
            replaced.append(row.object_key)
        row.heading = body.heading
        row.body = text
        row.object_key = key
        row.size_bytes = size
        row.updated_by = principal.staff_id
        row.updated_at = datetime.now(UTC)
        await session.flush()
        await record_audit(
            session,
            actor=principal.actor,
            action="tutorial.saved",
            resource_type="tutorial",
            resource_id=f"slot{slot}",
            before=before,
            after=_snapshot(row),
        )
        return IdempotentOutcome(200, await _slots(session, request))

    response = await idem.run(operation)
    for old in replaced:
        await _delete_file(request, old)
    return response


@router.post(
    "/tutorials/{slot}/remove-video",
    response_model=SuccessEnvelope[TutorialSlotsOut],
    responses=ERRORS,
)
async def remove_tutorial_video(
    slot: Slot,
    principal: ConfigManage,
    idem: RemoveVideoGuard,
    request: Request,
) -> Any:
    """Remove only the slot's video; a slot without text goes with it."""
    removed: list[str] = []

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        row = await _locked(session, slot)
        if row is None or row.object_key is None:
            raise AppError(ErrorCode.NOT_FOUND, "There is no video in this slot.")
        before = _snapshot(row)
        removed.append(row.object_key)
        after: dict[str, Any] | None = None
        if row.body is None:
            await session.delete(row)
        else:
            row.object_key = None
            row.size_bytes = None
            row.updated_by = principal.staff_id
            row.updated_at = datetime.now(UTC)
            after = _snapshot(row)
        await session.flush()
        await record_audit(
            session,
            actor=principal.actor,
            action="tutorial.video_removed",
            resource_type="tutorial",
            resource_id=f"slot{slot}",
            before=before,
            after=after,
        )
        return IdempotentOutcome(200, await _slots(session, request))

    response = await idem.run(operation)
    for old in removed:
        await _delete_file(request, old)
    return response


@router.post(
    "/tutorials/{slot}/remove", response_model=SuccessEnvelope[TutorialSlotsOut], responses=ERRORS
)
async def remove_tutorial(
    slot: Slot,
    principal: ConfigManage,
    idem: RemoveGuard,
    request: Request,
) -> Any:
    """Remove the slot from the app; its video file is deleted."""
    removed: list[str] = []

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        row = (
            await session.execute(
                delete(TutorialItem)
                .where(TutorialItem.slot == slot)
                .returning(TutorialItem.heading, TutorialItem.object_key)
            )
        ).one_or_none()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND, "This slot is already empty.")
        if row.object_key is not None:
            removed.append(row.object_key)
        await record_audit(
            session,
            actor=principal.actor,
            action="tutorial.removed",
            resource_type="tutorial",
            resource_id=f"slot{slot}",
            before={"heading": row.heading, "file": row.object_key},
        )
        return IdempotentOutcome(200, await _slots(session, request))

    response = await idem.run(operation)
    for old in removed:
        await _delete_file(request, old)
    return response
