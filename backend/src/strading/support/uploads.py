"""Upload grants and claims for the P9 evidence purposes (owner decisions D-078; D-079).

* ``SUPPORT_ATTACHMENT``: a file for a support message or a product report. The grant is bound
  to the caller only; the upload is bound to exactly one message or report when it is claimed.
* ``REFUND_EVIDENCE``: the seller's proof of a refund, bound to the refund case's order.

The grant checks the declared type, the file-name extension and the size against the current
``uploads.rules`` version (D-067); the media pipeline repeats every check against the detected
type, probes codecs, scans for malware and hashes the file (SHA-256) before anything is
accepted. Files go to private storage through a short-lived signed PUT and never get a public
URL; there is no download path for users.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any, Final

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.auth.context import AuthContext
from strading.auth.services import AuthServices
from strading.core.config import Settings
from strading.core.envelope import ErrorDetail
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.db.models.products import Upload
from strading.db.public_ids import insert_with_public_id
from strading.ops.outbox import enqueue_event
from strading.products.policies import check_upload_request, current_upload_rules
from strading.products.views import UploadOut
from strading.storage.services import StorageServices

logger = logging.getLogger(__name__)

UPLOAD_RECEIVED: Final = "upload.received"
MAX_FILES: Final = 5
UPLOADS_PER_HOUR: Final = 30
_HOUR: Final = 3600


def public_id(raw: str, prefix: str) -> str:
    try:
        return normalize_public_id(raw, expected_prefix=prefix)
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None


def check_file_count(upload_ids: list[str], *, minimum: int = 0) -> None:
    if not minimum <= len(upload_ids) <= MAX_FILES or len(set(upload_ids)) != len(upload_ids):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            details=[ErrorDetail(loc="body.attachment_upload_ids", type="invalid")],
        )


class UploadGrants:
    def __init__(
        self, auth_services: AuthServices, storage: StorageServices | None, settings: Settings
    ) -> None:
        self._auth = auth_services
        self._storage = storage
        self._settings = settings

    def now(self) -> datetime:
        return self._auth.clock()

    async def limit(self, auth: AuthContext, bucket: str, limit: int) -> None:
        await self._auth.rate_limiter.hit(
            bucket, auth.user_public_id, limit=limit, window_seconds=_HOUR
        )

    async def issue(
        self,
        session: AsyncSession,
        auth: AuthContext,
        *,
        purpose: str,
        order_id: uuid.UUID | None,
        content_type: str,
        file_name: str,
        size_bytes: int,
    ) -> UploadOut:
        if self._storage is None:
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        storage = self._storage
        await self.limit(auth, "uploads.p9", UPLOADS_PER_HOUR)
        rules = await current_upload_rules(
            session, max_file_bytes=self._settings.media_max_file_bytes
        )
        if rules is None:
            logger.error("upload_rules_unavailable")
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        extension = check_upload_request(
            rules.rules.allowed(purpose, ""),
            content_type=content_type,
            file_name=file_name,
            size_bytes=size_bytes,
        )
        object_key = f"q/{uuid7()}"
        expires_at = self.now() + storage.upload_ttl
        upload_public_id = await insert_with_public_id(
            session,
            "UPL",
            lambda pid: pg_insert(Upload).values(
                id=uuid7(),
                public_id=pid,
                user_id=auth.user_id,
                purpose=purpose,
                order_id=order_id,
                declared_content_type=content_type,
                declared_extension=extension,
                declared_size_bytes=size_bytes,
                object_key=object_key,
                uploads_policy_version=rules.version,
                expires_at=expires_at,
            ),
            constraint="uq_uploads_public_id",
        )
        signed = storage.signer.signed_put(
            bucket=storage.buckets.quarantine,
            key=object_key,
            content_type=content_type,
            max_bytes=size_bytes,
            ttl=storage.upload_ttl,
        )
        return UploadOut(
            upload_id=upload_public_id,
            method="PUT",
            signed_put_url=signed.url,
            required_headers=signed.headers,
            expires_at=expires_at,
        )

    async def claim(
        self,
        session: AsyncSession,
        auth: AuthContext,
        *,
        upload_public_id: str,
        purpose: str,
        order_id: uuid.UUID | None,
    ) -> uuid.UUID:
        """Claim an upload exactly once: the caller's own, this purpose (and order), unexpired
        and not yet processed. Another user's upload is ``NOT_FOUND`` (no existence leak)."""
        row = (
            await session.execute(
                select(
                    Upload.id,
                    Upload.purpose,
                    Upload.order_id,
                    Upload.claimed_at,
                    Upload.expires_at,
                    Upload.status,
                )
                .where(
                    Upload.public_id == public_id(upload_public_id, "UPL"),
                    Upload.user_id == auth.user_id,
                )
                .with_for_update()
            )
        ).one_or_none()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND)
        if (
            row.purpose != purpose
            or row.order_id != order_id
            or row.claimed_at is not None
            or row.status != "ISSUED"
            or row.expires_at <= self.now()
        ):
            raise AppError(
                ErrorCode.CONFLICT_STATE, "This upload cannot be used here. Please upload again."
            )
        await session.execute(
            update(Upload).where(Upload.id == row.id).values(claimed_at=func.now())
        )
        return uuid.UUID(str(row.id))


def insert_with(model: Any, values: dict[str, Any]) -> Callable[[str], Any]:
    """A public-ID insert builder for ``insert_with_public_id`` (safe inside loops)."""

    def build(pid: str) -> Any:
        return pg_insert(model).values(public_id=pid, **values)

    return build


async def announce_upload(
    session: AsyncSession, *, upload_id: uuid.UUID, target: str, target_id: uuid.UUID
) -> None:
    """Hand the claimed upload to the media pipeline (the P4 ``upload.received`` contract)."""
    await enqueue_event(
        session,
        aggregate_type="upload",
        aggregate_id=str(upload_id),
        event_type=UPLOAD_RECEIVED,
        payload={"upload_id": str(upload_id), "target": target, "target_id": str(target_id)},
    )
