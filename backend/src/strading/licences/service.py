"""Licences and the licence certificate (PDF §6, §30; owner decision D-072; D-074).

* Only the grantee sees a licence (IDOR-scoped in SQL, §50); staff views arrive with P10.
* ``certificate_grant`` issues a short-lived authorization bound to the caller's user and
  backend session. ``certificate_document`` renders the PDF **on request** from the immutable
  licence row and its current status, so the printed status is never stale and nothing is
  stored in a bucket: there is no permanent or public certificate URL. Each view is audited
  with the SHA-256 of the exact bytes served.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, timedelta
from typing import Any, Final

from sqlalchemy import Row, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert

from strading.audit.writer import Actor, record_audit
from strading.auth.context import AuthContext
from strading.auth.services import AuthServices
from strading.core.config import Settings
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.core.masking import mask_username
from strading.core.pagination import cursor_datetime, encode_cursor, invalid_cursor
from strading.db.engine import Database
from strading.db.models.access import CertificateAccessGrant
from strading.db.models.identity import User
from strading.db.models.licences import License
from strading.db.models.products import Product, ProductVersion
from strading.db.public_ids import insert_with_public_id
from strading.licences.certificate_pdf import render_certificate
from strading.licences.views import CertificateGrantOut, LicenceListOut, LicenceOut

_HOUR: Final = 3600
_LIST: Final = "licences"
CERTIFICATE_TITLE: Final = "STrading Platform Licence Certificate"
CERTIFICATE_FOOTER: Final = (
    "This certificate records a STrading platform licence for the listed product version and "
    "licence type. It does not transfer copyright or ownership of the underlying work.",
    "The licence status shown is the status at the time this certificate was generated. The "
    "STrading app always shows the current status.",
)


def _public_id(raw: str, prefix: str) -> str:
    try:
        return normalize_public_id(raw, expected_prefix=prefix)
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None


def _query() -> Any:
    return (
        select(
            License.id,
            License.public_id,
            License.licence_type_code,
            License.status,
            License.licence_version,
            License.permitted_actions,
            License.resale_allowed,
            License.transfer_allowed,
            License.product_file_hash,
            License.platform_terms_version,
            License.licence_hash,
            License.issued_at,
            Product.public_id.label("product_public_id"),
            Product.title,
            ProductVersion.public_id.label("version_public_id"),
            ProductVersion.version_no,
        )
        .join(Product, Product.id == License.product_id)
        .join(ProductVersion, ProductVersion.id == License.product_version_id)
    )


def _out(row: Row[Any]) -> LicenceOut:
    return LicenceOut(
        license_id=row.public_id,
        product_id=row.product_public_id,
        product_title=row.title,
        product_version_id=row.version_public_id,
        product_version_no=row.version_no,
        licence_type_code=row.licence_type_code,
        status=row.status,
        licence_version=row.licence_version,
        permitted_actions=[str(action) for action in row.permitted_actions],
        resale_allowed=row.resale_allowed,
        transfer_allowed=row.transfer_allowed,
        product_file_hash=row.product_file_hash,
        platform_terms_version=row.platform_terms_version,
        licence_hash=row.licence_hash,
        issued_at=row.issued_at,
    )


def certificate_rows(row: Row[Any], owner_username: str) -> list[tuple[str, str]]:
    """The owner-approved certificate fields (D-072), in order."""
    return [
        ("Licence ID", row.public_id),
        ("Product ID", row.product_public_id),
        ("Product name", row.title),
        ("Product version", f"{row.version_public_id} (version {row.version_no})"),
        ("Licence type", row.licence_type_code),
        ("Licence holder", mask_username(owner_username)),
        ("Issued at (UTC)", row.issued_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")),
        ("Licence status", row.status),
        ("Licence version", str(row.licence_version)),
        ("Product content hash", row.product_file_hash or "Not recorded"),
        ("Platform terms version", row.platform_terms_version or "Not recorded"),
        ("Licence hash", row.licence_hash or "Not recorded"),
    ]


class LicenceService:
    def __init__(self, db: Database, services: AuthServices, settings: Settings) -> None:
        self._db = db
        self._s = services
        self._settings = settings

    async def list_licences(
        self, auth: AuthContext, *, cursor: str | None, limit: int
    ) -> LicenceListOut:
        statement = (
            _query()
            .where(License.grantee_user_id == auth.user_id)
            .order_by(License.issued_at.desc(), License.id.desc())
            .limit(limit + 1)
        )
        if cursor is not None:
            at, row_id = cursor_datetime(cursor, _LIST)
            try:
                marker = uuid.UUID(row_id)
            except ValueError:
                raise invalid_cursor() from None
            statement = statement.where(tuple_(License.issued_at, License.id) < tuple_(at, marker))
        async with self._db.transaction() as session:
            rows = (await session.execute(statement)).all()
        page = rows[:limit]
        return LicenceListOut(
            items=[_out(row) for row in page],
            next_cursor=encode_cursor(_LIST, page[-1].issued_at, page[-1].id)
            if len(rows) > limit
            else None,
        )

    async def get_licence(self, auth: AuthContext, licence_id: str) -> LicenceOut:
        async with self._db.transaction() as session:
            row = (
                await session.execute(
                    _query().where(
                        License.public_id == _public_id(licence_id, "LIC"),
                        License.grantee_user_id == auth.user_id,
                    )
                )
            ).one_or_none()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND)
        return _out(row)

    async def certificate_grant(self, auth: AuthContext, licence_id: str) -> CertificateGrantOut:
        await self._s.rate_limiter.hit(
            "licences.certificate",
            auth.user_public_id,
            limit=self._settings.certificate_limit_per_user_per_hour,
            window_seconds=_HOUR,
        )
        ttl = timedelta(seconds=self._settings.certificate_grant_ttl_seconds)
        async with self._db.transaction() as session:
            licence = (
                await session.execute(
                    select(License.id).where(
                        License.public_id == _public_id(licence_id, "LIC"),
                        License.grantee_user_id == auth.user_id,
                    )
                )
            ).scalar_one_or_none()
            if licence is None:
                raise AppError(ErrorCode.NOT_FOUND)
            expires_at = (await session.execute(select(func.now()))).scalar_one() + ttl
            public_id = await insert_with_public_id(
                session,
                "CRT",
                lambda pid: pg_insert(CertificateAccessGrant).values(
                    id=uuid7(),
                    public_id=pid,
                    license_id=licence,
                    user_id=auth.user_id,
                    user_session_id=auth.session_id,
                    expires_at=expires_at,
                ),
                constraint="uq_certificate_access_grants_public_id",
            )
        return CertificateGrantOut(
            certificate_url=f"/v1/certificate-grants/{public_id}/document", expires_at=expires_at
        )

    async def certificate_document(self, auth: AuthContext, grant_id: str) -> bytes:
        public_id = _public_id(grant_id, "CRT")
        async with self._db.transaction() as session:
            grant = (
                await session.execute(
                    select(
                        CertificateAccessGrant.license_id,
                        (CertificateAccessGrant.expires_at > func.now()).label("live"),
                    ).where(
                        CertificateAccessGrant.public_id == public_id,
                        CertificateAccessGrant.user_id == auth.user_id,
                        CertificateAccessGrant.user_session_id == auth.session_id,
                    )
                )
            ).one_or_none()
            if grant is None:
                raise AppError(ErrorCode.NOT_FOUND)
            if not grant.live:
                raise AppError(ErrorCode.ACCESS_GRANT_EXPIRED)
            row = (
                await session.execute(
                    _query().where(
                        License.id == grant.license_id, License.grantee_user_id == auth.user_id
                    )
                )
            ).one_or_none()
            if row is None:
                raise AppError(ErrorCode.NOT_FOUND)
            username = (
                await session.execute(select(User.username).where(User.id == auth.user_id))
            ).scalar_one()
            document = render_certificate(
                CERTIFICATE_TITLE, certificate_rows(row, username), CERTIFICATE_FOOTER
            )
            await record_audit(
                session,
                actor=Actor("USER", auth.user_public_id),
                action="licence.certificate_viewed",
                resource_type="licence",
                resource_id=row.public_id,
                after={
                    "grant_id": public_id,
                    "status": row.status,
                    "document_sha256": hashlib.sha256(document).hexdigest(),
                },
            )
        return document
