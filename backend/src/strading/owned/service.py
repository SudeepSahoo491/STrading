"""Owned Things use cases (PDF §30, §45; owner decision D-071; engineering specifics D-074).

* **Library.** The caller's owned items, scoped in SQL (IDOR, §50), with the licence status.
* **Open.** ``open_session`` re-checks, on the server, the account, the owned item, the
  licence, the product and its version (§45: "licence, order, account, content and freeze
  status"), then issues a content session bound to the caller's user **and** backend session
  (no device binding), valid for a few minutes. A denial is recorded and answered with a fixed
  code; nothing is ever opened on the client's word.
* **Content.** Each file of the session is served by the API itself (byte ranges for the
  player), after the same checks again and a session match; never a storage URL. Log-out or
  session revocation ends access at once, because every request re-reads the session.
* **Sync.** Returns the authoritative state and whether the app must purge its encrypted
  cache (a revoked, suspended or transferred item).
* **Delivery** (owner D-099). The open session is the one-time delivery of the purchased file
  to the buyer's app. The app verifies every file against the SHA-256 recorded when it was
  checked, commits it to its encrypted store and then confirms with ``confirm_delivery``. The
  server records the confirmation only for files that match, after a session it issued to the
  same user and backend session; a repeated confirmation changes nothing. Once every original
  is delivered the item opens offline from the app's store, and a new content session is
  refused. The server copy of the original is kept while further sales or owed deliveries need
  it (``owned.retention``); this module never deletes anything.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Final, NoReturn

from sqlalchemy import Row, and_, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.auth.context import AuthContext
from strading.auth.services import AuthServices
from strading.core.config import Settings
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.core.pagination import cursor_datetime, encode_cursor, invalid_cursor
from strading.db.engine import Database
from strading.db.models.access import ContentSession, OwnedItemAccessEvent, OwnedItemDelivery
from strading.db.models.evidence import OwnedItem
from strading.db.models.identity import User
from strading.db.models.licences import License
from strading.db.models.products import Product, ProductFile, ProductVersion
from strading.db.public_ids import insert_with_public_id
from strading.owned.content_store import ContentStore, ContentUnavailableError
from strading.owned.retention import server_copy_deleted
from strading.owned.views import (
    ContentFileOut,
    ContentSessionOut,
    DeliveryReceiptIn,
    OwnedItemListOut,
    OwnedItemOut,
    SyncAccessOut,
)

_HOUR: Final = 3600
_LIST: Final = "owned"
# Content whose product is suspended, frozen or removed does not open (§45 freeze status).
_BLOCKED_PRODUCT: Final = frozenset({"SUSPENDED", "FROZEN", "REMOVED"})
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
_ALREADY_DELIVERED: Final = "This item is already on your device."
_NOT_MATCHING: Final = "The received file does not match the purchased product."
_NO_DELIVERY: Final = "Open the item to receive it first."


def _raise_denial(denial: tuple[ErrorCode, str]) -> NoReturn:
    if denial[1] == "ALREADY_DELIVERED":
        raise AppError(denial[0], _ALREADY_DELIVERED)
    raise AppError(denial[0])


def _deliverable_files() -> tuple[Any, ...]:
    """Clean original files whose server copy still exists."""
    return (
        ProductFile.role == "ORIGINAL",
        ProductFile.status == "CLEAN",
        ~server_copy_deleted(),
    )


@dataclass(frozen=True, slots=True)
class ContentResponse:
    status_code: int
    media_type: str
    headers: dict[str, str]
    body: AsyncIterator[bytes] | None = field(default=None)


def _licence_public_id(raw: str) -> str:
    try:
        return normalize_public_id(raw, expected_prefix="LIC")
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None


def _denial(row: Row[Any], account_status: str) -> tuple[ErrorCode, str] | None:
    if account_status != "ACTIVE":
        return ErrorCode.ACCOUNT_RESTRICTED, "ACCOUNT_RESTRICTED"
    if row.access_status != "ACTIVE" or row.licence_status != "ACTIVE":
        return ErrorCode.LICENSE_INACTIVE, "LICENCE_INACTIVE"
    if row.product_status in _BLOCKED_PRODUCT:
        return ErrorCode.CONTENT_ACCESS_DENIED, "PRODUCT_RESTRICTED"
    if row.version_status != "READY":
        return ErrorCode.CONTENT_ACCESS_DENIED, "VERSION_UNAVAILABLE"
    return None


def _item_query() -> Any:
    originals = (
        select(func.count())
        .select_from(ProductFile)
        .where(
            ProductFile.product_version_id == OwnedItem.product_version_id,
            ProductFile.role == "ORIGINAL",
            ProductFile.status == "CLEAN",
        )
        .scalar_subquery()
    )
    delivered = (
        select(func.count())
        .select_from(OwnedItemDelivery)
        .where(OwnedItemDelivery.owned_item_id == OwnedItem.id)
        .scalar_subquery()
    )
    return (
        select(
            OwnedItem.id,
            OwnedItem.access_status,
            OwnedItem.created_at,
            License.id.label("licence_id"),
            License.public_id.label("licence_public_id"),
            License.status.label("licence_status"),
            License.product_version_id,
            Product.public_id.label("product_public_id"),
            Product.title,
            Product.product_type,
            Product.status.label("product_status"),
            ProductVersion.public_id.label("version_public_id"),
            ProductVersion.status.label("version_status"),
            and_(originals > 0, delivered >= originals).label("delivered"),
        )
        .join(License, License.id == OwnedItem.license_id)
        .join(Product, Product.id == OwnedItem.product_id)
        .join(ProductVersion, ProductVersion.id == OwnedItem.product_version_id)
    )


def _item_out(row: Row[Any], account_status: str) -> OwnedItemOut:
    return OwnedItemOut(
        license_id=row.licence_public_id,
        product_id=row.product_public_id,
        title=row.title,
        product_type=row.product_type,
        content_version_id=row.version_public_id,
        access_status=row.access_status,
        licence_status=row.licence_status,
        acquired_at=row.created_at,
        can_open=_denial(row, account_status) is None,
        delivery_status="DELIVERED" if row.delivered else "PENDING",
    )


def parse_range(header: str | None, size: int) -> tuple[int, int] | bool | None:
    """``(start, end)`` for one satisfiable byte range, ``None`` for the whole object (no or an
    ignorable header), or ``False`` when the range cannot be satisfied (``416``)."""
    if header is None:
        return None
    match = _RANGE.fullmatch(header.strip())
    if match is None or (not match.group(1) and not match.group(2)):
        return None  # RFC 9110: a server may ignore a Range it does not understand
    first, last = match.group(1), match.group(2)
    if not first:  # a suffix: the last N bytes
        length = int(last)
        if length == 0:
            return False
        return max(size - length, 0), size - 1
    start = int(first)
    end = min(int(last), size - 1) if last else size - 1
    if start >= size or end < start:
        return False
    return start, end


class OwnedThingsService:
    def __init__(
        self,
        db: Database,
        services: AuthServices,
        settings: Settings,
        store: ContentStore | None,
    ) -> None:
        self._db = db
        self._s = services
        self._settings = settings
        self._store = store

    async def list_items(
        self, auth: AuthContext, *, cursor: str | None, limit: int
    ) -> OwnedItemListOut:
        statement = (
            _item_query()
            .where(OwnedItem.user_id == auth.user_id)
            .order_by(OwnedItem.created_at.desc(), OwnedItem.id.desc())
            .limit(limit + 1)
        )
        if cursor is not None:
            at, row_id = cursor_datetime(cursor, _LIST)
            try:
                marker = uuid.UUID(row_id)
            except ValueError:
                raise invalid_cursor() from None
            statement = statement.where(
                tuple_(OwnedItem.created_at, OwnedItem.id) < tuple_(at, marker)
            )
        async with self._db.transaction() as session:
            rows = (await session.execute(statement)).all()
        page = rows[:limit]
        return OwnedItemListOut(
            items=[_item_out(row, auth.status) for row in page],
            next_cursor=encode_cursor(_LIST, page[-1].created_at, page[-1].id)
            if len(rows) > limit
            else None,
        )

    async def _item(self, session: AsyncSession, auth: AuthContext, licence_id: str) -> Row[Any]:
        row = (
            await session.execute(
                _item_query().where(
                    OwnedItem.user_id == auth.user_id,
                    License.public_id == _licence_public_id(licence_id),
                    License.grantee_user_id == auth.user_id,
                )
            )
        ).one_or_none()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND)
        return row

    async def get_item(self, auth: AuthContext, licence_id: str) -> OwnedItemOut:
        async with self._db.transaction() as session:
            return _item_out(await self._item(session, auth, licence_id), auth.status)

    async def _record(
        self,
        session: AsyncSession,
        auth: AuthContext,
        owned_item_id: uuid.UUID,
        event_type: str,
        *,
        reason: str | None = None,
        content_session_id: uuid.UUID | None = None,
    ) -> None:
        await session.execute(
            pg_insert(OwnedItemAccessEvent).values(
                id=uuid7(),
                owned_item_id=owned_item_id,
                user_id=auth.user_id,
                user_session_id=auth.session_id,
                content_session_id=content_session_id,
                event_type=event_type,
                reason=reason,
            )
        )

    async def _account_status(self, session: AsyncSession, auth: AuthContext) -> str:
        status: str = (
            await session.execute(select(User.status).where(User.id == auth.user_id))
        ).scalar_one()
        return status

    async def open_session(self, auth: AuthContext, licence_id: str) -> ContentSessionOut:
        await self._s.rate_limiter.hit(
            "owned.open",
            auth.user_public_id,
            limit=self._settings.content_open_limit_per_user_per_hour,
            window_seconds=_HOUR,
        )
        ttl = timedelta(seconds=self._settings.content_session_ttl_seconds)
        denial: tuple[ErrorCode, str] | None = None
        async with self._db.transaction() as session:
            row = await self._item(session, auth, licence_id)
            denial = _denial(row, await self._account_status(session, auth))
            if denial is not None:
                await self._record(session, auth, row.id, "OPEN_DENIED", reason=denial[1])
            elif row.delivered:
                # D-099: one delivery per item; the buyer opens the copy on their device.
                denial = (ErrorCode.CONFLICT_STATE, "ALREADY_DELIVERED")
                await self._record(session, auth, row.id, "REDELIVERY_DENIED", reason=denial[1])
            else:
                files = (
                    await session.execute(
                        select(
                            ProductFile.mime_type_detected,
                            ProductFile.size_bytes,
                            ProductFile.sha256,
                        )
                        .where(
                            ProductFile.product_version_id == row.product_version_id,
                            *_deliverable_files(),
                        )
                        .order_by(ProductFile.created_at, ProductFile.id)
                    )
                ).all()
                if not files:
                    denial = (ErrorCode.CONTENT_ACCESS_DENIED, "NO_CONTENT")
                    await self._record(session, auth, row.id, "OPEN_DENIED", reason=denial[1])
                else:
                    session_id = uuid7()
                    expires_at = (await session.execute(select(func.now()))).scalar_one() + ttl
                    public_id = await insert_with_public_id(
                        session,
                        "CSN",
                        lambda pid: pg_insert(ContentSession).values(
                            id=session_id,
                            public_id=pid,
                            owned_item_id=row.id,
                            user_id=auth.user_id,
                            user_session_id=auth.session_id,
                            license_id=row.licence_id,
                            product_version_id=row.product_version_id,
                            expires_at=expires_at,
                        ),
                        constraint="uq_content_sessions_public_id",
                    )
                    await self._record(
                        session,
                        auth,
                        row.id,
                        "OPEN_SESSION_ISSUED",
                        content_session_id=session_id,
                    )
        # The denial is recorded (committed above) before it is answered.
        if denial is not None:
            _raise_denial(denial)
        return ContentSessionOut(
            session_id=public_id,
            license_id=row.licence_public_id,
            expires_at=expires_at,
            files=[
                ContentFileOut(
                    index=index,
                    mime_type=file.mime_type_detected or "application/octet-stream",
                    size_bytes=file.size_bytes,
                    sha256=file.sha256,
                    content_url=f"/v1/content-sessions/{public_id}/files/{index}",
                )
                for index, file in enumerate(files, start=1)
            ],
        )

    async def sync(self, auth: AuthContext, licence_id: str) -> SyncAccessOut:
        async with self._db.transaction() as session:
            row = await self._item(session, auth, licence_id)
            await self._record(session, auth, row.id, "SYNC")
            now = (await session.execute(select(func.now()))).scalar_one()
        return SyncAccessOut(
            license_id=row.licence_public_id,
            access_status=row.access_status,
            licence_status=row.licence_status,
            purge_required=row.access_status != "ACTIVE" or row.licence_status != "ACTIVE",
            checked_at=now,
        )

    async def content(
        self, auth: AuthContext, session_id: str, index: int, range_header: str | None
    ) -> ContentResponse:
        try:
            public_id = normalize_public_id(session_id, expected_prefix="CSN")
        except ValueError:
            raise AppError(ErrorCode.NOT_FOUND) from None
        if index < 1:
            raise AppError(ErrorCode.NOT_FOUND)
        async with self._db.transaction() as session:
            grant = (
                await session.execute(
                    select(
                        ContentSession.id,
                        ContentSession.owned_item_id,
                        ContentSession.product_version_id,
                        (ContentSession.expires_at > func.now()).label("live"),
                    ).where(
                        ContentSession.public_id == public_id,
                        # Bound to this user and this backend session (no device binding).
                        ContentSession.user_id == auth.user_id,
                        ContentSession.user_session_id == auth.session_id,
                    )
                )
            ).one_or_none()
            if grant is None:
                raise AppError(ErrorCode.NOT_FOUND)
            if not grant.live:
                raise AppError(ErrorCode.ACCESS_GRANT_EXPIRED)
            row = (
                await session.execute(
                    _item_query().where(
                        OwnedItem.id == grant.owned_item_id, OwnedItem.user_id == auth.user_id
                    )
                )
            ).one()
            denial = _denial(row, await self._account_status(session, auth))
            if denial is None and row.delivered:
                denial = (ErrorCode.CONFLICT_STATE, "ALREADY_DELIVERED")
            file = (
                await session.execute(
                    select(
                        ProductFile.bucket, ProductFile.object_key, ProductFile.mime_type_detected
                    )
                    .where(
                        ProductFile.product_version_id == grant.product_version_id,
                        *_deliverable_files(),
                    )
                    .order_by(ProductFile.created_at, ProductFile.id)
                    .offset(index - 1)
                    .limit(1)
                )
            ).one_or_none()
        if denial is not None:
            _raise_denial(denial)
        if file is None:
            raise AppError(ErrorCode.NOT_FOUND)
        if self._store is None:
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        try:
            obj = await self._store.stat(file.bucket, file.object_key)
        except ContentUnavailableError:
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE) from None
        headers = {
            "Cache-Control": "no-store, private",
            "Content-Disposition": "inline",
            "X-Content-Type-Options": "nosniff",
            "Accept-Ranges": "bytes",
        }
        media_type = file.mime_type_detected or "application/octet-stream"
        wanted = parse_range(range_header, obj.size)
        if wanted is False:
            headers["Content-Range"] = f"bytes */{obj.size}"
            return ContentResponse(416, media_type, headers)
        start, end = (0, obj.size - 1) if wanted is None or wanted is True else wanted
        if start == 0:
            async with self._db.transaction() as session:
                await self._record(
                    session,
                    auth,
                    grant.owned_item_id,
                    "CONTENT_SERVED",
                    content_session_id=grant.id,
                )
        headers["Content-Length"] = str(end - start + 1)
        status = 200
        if wanted is not None:
            status = 206
            headers["Content-Range"] = f"bytes {start}-{end}/{obj.size}"
        return ContentResponse(
            status,
            media_type,
            headers,
            self._store.read(file.bucket, file.object_key, obj, start, end),
        )

    async def confirm_delivery(
        self, auth: AuthContext, licence_id: str, receipt: DeliveryReceiptIn
    ) -> OwnedItemOut:
        """Record that the buyer's app received, verified and committed every original file
        (D-099). Only files whose hash matches the recorded SHA-256 count, and only after a
        content session this server issued for the item to the same user and backend session.
        A repeated or concurrent confirmation changes nothing (unique index, ``ON CONFLICT``)."""
        try:
            session_public_id = normalize_public_id(receipt.session_id, expected_prefix="CSN")
        except ValueError:
            raise AppError(ErrorCode.NOT_FOUND) from None
        outcome: str | None = None
        async with self._db.transaction() as session:
            row = await self._item(session, auth, licence_id)
            denial = _denial(row, await self._account_status(session, auth))
            content_session_id = (
                await session.execute(
                    select(ContentSession.id).where(
                        ContentSession.public_id == session_public_id,
                        ContentSession.owned_item_id == row.id,
                        ContentSession.user_id == auth.user_id,
                        ContentSession.user_session_id == auth.session_id,
                    )
                )
            ).scalar_one_or_none()
            files = (
                await session.execute(
                    select(ProductFile.id, ProductFile.sha256)
                    .where(
                        ProductFile.product_version_id == row.product_version_id,
                        ProductFile.role == "ORIGINAL",
                        ProductFile.status == "CLEAN",
                    )
                    .order_by(ProductFile.created_at, ProductFile.id)
                )
            ).all()
            claimed = {file.index: file.sha256 for file in receipt.files}
            if row.delivered:
                outcome = None  # already recorded: a retry changes nothing
            elif denial is not None:
                outcome = "DENIED"
            elif content_session_id is None:
                outcome = "NO_SESSION"
            elif (
                not files
                or set(claimed) != set(range(1, len(files) + 1))
                or len(claimed) != len(receipt.files)
                or any(claimed[index] != file.sha256 for index, file in enumerate(files, 1))
            ):
                outcome = "MISMATCH"
                await self._record(
                    session,
                    auth,
                    row.id,
                    "DELIVERY_REJECTED",
                    reason="HASH_MISMATCH",
                    content_session_id=content_session_id,
                )
            else:
                inserted = 0
                for file in files:
                    result = await session.execute(
                        pg_insert(OwnedItemDelivery)
                        .values(
                            id=uuid7(),
                            owned_item_id=row.id,
                            product_file_id=file.id,
                            user_id=auth.user_id,
                            user_session_id=auth.session_id,
                            content_session_id=content_session_id,
                            sha256=file.sha256,
                        )
                        .on_conflict_do_nothing(index_elements=["owned_item_id", "product_file_id"])
                        .returning(OwnedItemDelivery.id)
                    )
                    inserted += 0 if result.scalar_one_or_none() is None else 1
                if inserted:
                    await self._record(
                        session,
                        auth,
                        row.id,
                        "DELIVERY_CONFIRMED",
                        content_session_id=content_session_id,
                    )
            refreshed = await self._item(session, auth, licence_id)
        if outcome == "DENIED" and denial is not None:
            raise AppError(denial[0])
        if outcome == "NO_SESSION":
            raise AppError(ErrorCode.CONFLICT_STATE, _NO_DELIVERY)
        if outcome == "MISMATCH":
            raise AppError(ErrorCode.CONFLICT_STATE, _NOT_MATCHING)
        return _item_out(refreshed, auth.status)
