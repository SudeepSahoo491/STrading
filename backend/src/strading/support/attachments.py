"""Support and report attachments (owner decisions D-078; D-079).

An attachment is the caller's own ``SUPPORT_ATTACHMENT`` upload, claimed once and bound to one
message (of a ticket the caller owns) or one product report (the caller's own), at most five
per message or report; a database guard repeats every rule. The media pipeline then validates,
scans and hashes the file. Users see only the metadata and processing status of their own
attachments; files are never served back through the consumer API.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.auth.context import AuthContext
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.db.models.products import Upload
from strading.db.models.support import MAX_ATTACHMENTS, SupportAttachment
from strading.db.public_ids import insert_with_public_id
from strading.support.uploads import UploadGrants, announce_upload, check_file_count, insert_with
from strading.support.views import AttachmentOut

PURPOSE = "SUPPORT_ATTACHMENT"
_STATUS = {
    "ISSUED": "PROCESSING",
    "CLEAN": "ACCEPTED",
    "REJECTED": "REJECTED",
    "FAILED": "REJECTED",
}


async def bind(
    session: AsyncSession,
    grants: UploadGrants,
    auth: AuthContext,
    upload_public_ids: list[str],
    *,
    ticket_id: uuid.UUID | None = None,
    message_id: uuid.UUID | None = None,
    report_id: uuid.UUID | None = None,
) -> list[str]:
    """Claim and bind the uploads; returns the attachment public IDs."""
    check_file_count(upload_public_ids)
    if report_id is not None and upload_public_ids:
        existing = (
            await session.execute(
                select(func.count())
                .select_from(SupportAttachment)
                .where(SupportAttachment.report_id == report_id)
            )
        ).scalar_one()
        if existing + len(upload_public_ids) > MAX_ATTACHMENTS:
            raise AppError(
                ErrorCode.CONFLICT_STATE, f"A report takes at most {MAX_ATTACHMENTS} attachments."
            )
    bound: list[str] = []
    for upload_public_id in upload_public_ids:
        upload_id = await grants.claim(
            session, auth, upload_public_id=upload_public_id, purpose=PURPOSE, order_id=None
        )
        attachment_id = uuid7()
        try:
            attachment_public = await insert_with_public_id(
                session,
                "ATT",
                insert_with(
                    SupportAttachment,
                    {
                        "id": attachment_id,
                        "upload_id": upload_id,
                        "owner_user_id": auth.user_id,
                        "ticket_id": ticket_id,
                        "message_id": message_id,
                        "report_id": report_id,
                    },
                ),
                constraint="uq_support_attachments_public_id",
            )
        except IntegrityError:  # the database guard (a concurrent binding over the limit)
            raise AppError(ErrorCode.CONFLICT_STATE, "This attachment cannot be added.") from None
        await announce_upload(session, upload_id=upload_id, target=PURPOSE, target_id=attachment_id)
        bound.append(attachment_public)
    if bound:
        await record_audit(
            session,
            actor=Actor("USER", auth.user_public_id),
            action="support.attachments_bound",
            resource_type="support_message" if message_id is not None else "content_report",
            resource_id=str(message_id or report_id),
            after={"attachments": bound},
        )
    return bound


async def views_for(
    session: AsyncSession,
    *,
    message_ids: Sequence[uuid.UUID] = (),
    report_id: uuid.UUID | None = None,
) -> dict[uuid.UUID, list[AttachmentOut]]:
    """Attachment metadata grouped by message (or by report); no storage location leaves here."""
    if not message_ids and report_id is None:
        return {}
    key = SupportAttachment.message_id if report_id is None else SupportAttachment.report_id
    condition = (
        SupportAttachment.message_id.in_(message_ids)
        if report_id is None
        else SupportAttachment.report_id == report_id
    )
    rows = (
        await session.execute(
            select(
                key.label("owner"),
                SupportAttachment.public_id,
                Upload.declared_content_type,
                Upload.declared_size_bytes,
                Upload.status,
                Upload.rejection_reason,
            )
            .join(Upload, Upload.id == SupportAttachment.upload_id)
            .where(condition)
            .order_by(SupportAttachment.created_at, SupportAttachment.id)
        )
    ).all()
    grouped: dict[uuid.UUID, list[AttachmentOut]] = defaultdict(list)
    for row in rows:
        grouped[row.owner].append(
            AttachmentOut(
                attachment_id=row.public_id,
                content_type=row.declared_content_type,
                size_bytes=row.declared_size_bytes,
                status=_STATUS.get(row.status, "PROCESSING"),  # type: ignore[arg-type]
                rejection_reason=row.rejection_reason,
            )
        )
    return grouped
