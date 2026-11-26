"""Product, upload and rights use cases (PDF §5, §6, §13, §44; D-047, D-048).

* A product is created as a ``DRAFT`` first. An upload needs an existing product owned by the
  caller and never creates one (D-047 item 3, owner clarification 1).
* The API never touches file bytes: it issues a short-lived signed PUT into quarantine, and
  the media-processor validates, scans and fingerprints the file after the upload is
  claimed by ``/versions`` or ``/rights-evidence`` (the ``upload.received`` outbox event).
* Declarations are recorded server-side with the policy version and the SHA-256 of the exact
  text the policy record holds (D-048 item 6). The seller's claims about an external licence
  are evidence only and never become the platform's accepted rights (§6).
* Submit sends a product to moderation. P4 never makes content sellable: approval and
  promotion to the publishable representation belong to moderation (P10).

Every object is looked up with the owner condition in SQL (§50): another user's product,
upload or evidence answers ``404`` exactly like a missing one.
"""

from __future__ import annotations

import base64
import binascii
import logging
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime

from sqlalchemy import func, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.auth.authz import fetch_owned_one
from strading.auth.context import AuthContext
from strading.auth.services import AuthServices
from strading.core.config import Settings
from strading.core.envelope import ErrorDetail
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.db.engine import Database
from strading.db.models.listings import Listing
from strading.db.models.products import (
    ContentMatchSignal,
    ModerationCase,
    Product,
    ProductFile,
    ProductFingerprint,
    ProductVersion,
    RightsDeclaration,
    RightsEvidence,
    RightsProvenance,
    Upload,
)
from strading.db.public_ids import insert_with_public_id
from strading.ops.outbox import enqueue_event
from strading.products.policies import (
    check_upload_request,
    current_declarations,
    current_upload_rules,
    text_sha256,
)
from strading.products.retire import OPEN_LISTING, RETIRABLE, retire
from strading.products.views import (
    AcceptedRightsOut,
    ClaimsOut,
    DeclarationOut,
    DeclarationPolicyOut,
    DeclarationTextsOut,
    EvidenceOut,
    FileFingerprintsOut,
    FingerprintsOut,
    ProductDeletedOut,
    ProductListOut,
    ProductOut,
    ProductSummaryOut,
    ProvenanceNodeOut,
    ProvenanceOut,
    RightsOut,
    UploadOut,
    VersionOut,
)
from strading.storage.services import StorageServices

logger = logging.getLogger(__name__)

_HOUR = 3600
PROVENANCE_MAX_DEPTH = 32
UPLOAD_RECEIVED = "upload.received"


@dataclass(frozen=True, slots=True)
class LicensedResaleClaims:
    external_rights_holder: str | None = None
    external_licence_id: str | None = None
    external_licence_name: str | None = None
    claimed_resale_allowed: bool | None = None
    claimed_transfer_allowed: bool | None = None
    external_licence_expires_at: str | None = None  # ISO date


def _actor(auth: AuthContext) -> Actor:
    return Actor("USER", auth.user_public_id)


def _state_conflict(message: str) -> AppError:
    return AppError(ErrorCode.CONFLICT_STATE, message)


def _public_id(raw: str, prefix: str) -> str:
    try:
        public_id = normalize_public_id(raw)
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None
    if not public_id.startswith(f"{prefix}-"):
        raise AppError(ErrorCode.NOT_FOUND)
    return public_id


def _encode_cursor(created_at: datetime, product_id: uuid.UUID) -> str:
    raw = f"{created_at.isoformat()}|{product_id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        created, _, product_id = raw.partition("|")
        return datetime.fromisoformat(created), uuid.UUID(product_id)
    except (ValueError, UnicodeDecodeError, binascii.Error):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            details=[ErrorDetail(loc="query.cursor", type="invalid_cursor")],
        ) from None


class ProductService:
    def __init__(
        self,
        db: Database,
        auth_services: AuthServices,
        storage: StorageServices | None,
        settings: Settings,
    ) -> None:
        self._db = db
        self._auth = auth_services
        self._storage = storage
        self._settings = settings

    # ---- create ---------------------------------------------------------------------
    async def create_product(
        self,
        session: AsyncSession,
        auth: AuthContext,
        *,
        title: str,
        description: str,
        product_type: str,
        tags: list[str],
    ) -> ProductOut:
        await self._limit(
            "products.create.user", auth, self._settings.product_create_limit_per_user_per_hour
        )
        product_id = uuid7()
        public_id = await insert_with_public_id(
            session,
            "PRD",
            lambda pid: pg_insert(Product).values(
                id=product_id,
                public_id=pid,
                creator_user_id=auth.user_id,
                title=title,
                description=description,
                category=product_type,  # D-048 item 5: category equals product type in V1
                product_type=product_type,
                tags=tags,
            ),
            constraint="uq_products_public_id",
        )
        await session.execute(
            pg_insert(RightsProvenance).values(
                id=uuid7(),
                product_id=product_id,
                creator_user_id=auth.user_id,
                current_rights_holder_user_id=auth.user_id,
            )
        )
        await record_audit(
            session,
            actor=_actor(auth),
            action="product.created",
            resource_type="product",
            resource_id=public_id,
            after={"product_type": product_type, "status": "DRAFT"},
        )
        return await self._product_out(session, await self._owned_product(session, auth, public_id))

    # ---- uploads --------------------------------------------------------------------
    async def issue_upload(
        self,
        session: AsyncSession,
        auth: AuthContext,
        *,
        purpose: str,
        product_public_id: str,
        content_type: str,
        file_name: str,
        size_bytes: int,
    ) -> UploadOut:
        storage = self._require_storage()
        product = await self._owned_product(session, auth, product_public_id)
        allowed_states = {"DRAFT"} if purpose == "PRODUCT_FILE" else {"DRAFT", "PENDING_MODERATION"}
        if product.status not in allowed_states:
            raise _state_conflict("Files can no longer be added to this product.")
        await self._limit(
            "uploads.create.user", auth, self._settings.upload_limit_per_user_per_hour
        )
        now = self._auth.clock()
        pending = (
            await session.execute(
                select(func.count())
                .select_from(Upload)
                .where(
                    Upload.user_id == auth.user_id,
                    Upload.claimed_at.is_(None),
                    Upload.expires_at > now,
                )
            )
        ).scalar_one()
        if pending >= self._settings.max_pending_uploads_per_user:
            raise AppError(
                ErrorCode.RATE_LIMITED, retry_after_seconds=self._settings.upload_url_ttl_seconds
            )

        rules = await current_upload_rules(
            session, max_file_bytes=self._settings.media_max_file_bytes
        )
        if rules is None:
            logger.error("upload_rules_unavailable")
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        allowed = rules.rules.allowed(purpose, product.product_type)
        extension = check_upload_request(
            allowed, content_type=content_type, file_name=file_name, size_bytes=size_bytes
        )

        object_key = f"q/{uuid7()}"
        expires_at = now + storage.upload_ttl
        upload_public_id = await insert_with_public_id(
            session,
            "UPL",
            lambda pid: pg_insert(Upload).values(
                id=uuid7(),
                public_id=pid,
                user_id=auth.user_id,
                purpose=purpose,
                product_id=product.id,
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

    async def add_version(
        self,
        session: AsyncSession,
        auth: AuthContext,
        *,
        product_public_id: str,
        upload_public_id: str,
    ) -> VersionOut:
        product = await self._owned_product(session, auth, product_public_id, lock=True)
        if product.status != "DRAFT":
            raise _state_conflict("A new file can only be added while the product is a draft.")
        upload_id = await self._claim_upload(
            session,
            auth,
            product_id=product.id,
            upload_public_id=upload_public_id,
            purpose="PRODUCT_FILE",
        )
        version_no = (
            int(
                (
                    await session.execute(
                        select(func.coalesce(func.max(ProductVersion.version_no), 0)).where(
                            ProductVersion.product_id == product.id
                        )
                    )
                ).scalar_one()
            )
            + 1
        )
        version_id = uuid7()
        version_public_id = await insert_with_public_id(
            session,
            "VER",
            lambda pid: pg_insert(ProductVersion).values(
                id=version_id,
                public_id=pid,
                product_id=product.id,
                version_no=version_no,
                upload_id=upload_id,
            ),
            constraint="uq_product_versions_public_id",
        )
        await session.execute(
            update(Product)
            .where(Product.id == product.id)
            .values(current_version_id=version_id, updated_at=func.now())
        )
        await enqueue_event(
            session,
            aggregate_type="upload",
            aggregate_id=str(upload_id),
            event_type=UPLOAD_RECEIVED,
            payload={
                "upload_id": str(upload_id),
                "target": "PRODUCT_VERSION",
                "target_id": str(version_id),
            },
        )
        row = (
            await session.execute(select(ProductVersion).where(ProductVersion.id == version_id))
        ).scalar_one()
        return self._version_out(row, version_public_id, preview=None)

    # ---- rights ---------------------------------------------------------------------
    async def declaration_policy(self, session: AsyncSession) -> DeclarationPolicyOut:
        current = await current_declarations(session)
        if current is None:
            logger.error("declaration_policy_unavailable")
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        return DeclarationPolicyOut(
            version=current.version,
            texts=DeclarationTextsOut(
                ORIGINAL_CREATION=current.policy.texts["ORIGINAL_CREATION"],
                LICENSED_RESALE=current.policy.texts["LICENSED_RESALE"],
            ),
        )

    async def declare(
        self,
        session: AsyncSession,
        auth: AuthContext,
        *,
        product_public_id: str,
        origin_type: str,
        declaration_version: int,
        claims: LicensedResaleClaims | None,
    ) -> RightsOut:
        product = await self._owned_product(session, auth, product_public_id, lock=True)
        if product.status != "DRAFT":
            raise _state_conflict(
                "The rights declaration can only change while the product is a draft."
            )
        current = await current_declarations(session)
        if current is None:
            logger.error("declaration_policy_unavailable")
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        if declaration_version != current.version:
            raise _state_conflict("The declaration text has changed. Please read it again.")
        if origin_type == "ORIGINAL_CREATION" and claims is not None:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                details=[ErrorDetail(loc="body.licensed_resale", type="not_allowed")],
            )
        stated = claims or LicensedResaleClaims()
        claims_json = {k: v for k, v in asdict(stated).items() if v is not None} if claims else {}
        provenance_id = (
            await session.execute(
                select(RightsProvenance.id)
                .where(RightsProvenance.product_id == product.id)
                .with_for_update()
            )
        ).scalar_one()
        declaration_id = uuid7()
        await session.execute(
            pg_insert(RightsDeclaration).values(
                id=declaration_id,
                provenance_id=provenance_id,
                product_id=product.id,
                user_id=auth.user_id,
                origin_type=origin_type,
                policy_version=current.version,
                text_sha256=text_sha256(current.policy.texts[origin_type]),  # type: ignore[index]
                claims=claims_json,
            )
        )
        await session.execute(
            update(RightsProvenance)
            .where(RightsProvenance.id == provenance_id)
            .values(
                origin_type=origin_type,
                current_declaration_id=declaration_id,
                claimed_resale_allowed=stated.claimed_resale_allowed,
                claimed_transfer_allowed=stated.claimed_transfer_allowed,
                external_rights_holder=stated.external_rights_holder,
                external_licence_id=stated.external_licence_id,
                external_licence_name=stated.external_licence_name,
                external_licence_expires_at=(
                    datetime.fromisoformat(stated.external_licence_expires_at).date()
                    if stated.external_licence_expires_at
                    else None
                ),
                updated_at=func.now(),
            )
        )
        await record_audit(
            session,
            actor=_actor(auth),
            action="rights.declaration_recorded",
            resource_type="product",
            resource_id=product.public_id,
            after={"origin_type": origin_type, "policy_version": current.version},
        )
        return await self._rights_out(session, product)

    async def add_evidence(
        self,
        session: AsyncSession,
        auth: AuthContext,
        *,
        product_public_id: str,
        upload_public_id: str,
        evidence_type: str,
        supersedes_public_id: str | None,
    ) -> EvidenceOut:
        product = await self._owned_product(session, auth, product_public_id, lock=True)
        if product.status not in {"DRAFT", "PENDING_MODERATION"}:
            raise _state_conflict("Evidence can no longer be added to this product.")
        provenance = (
            await session.execute(
                select(RightsProvenance.id, RightsProvenance.evidence_status).where(
                    RightsProvenance.product_id == product.id
                )
            )
        ).one()
        supersedes_id: uuid.UUID | None = None
        if supersedes_public_id is not None:
            supersedes_id = (
                await session.execute(
                    select(RightsEvidence.id).where(
                        RightsEvidence.public_id == _public_id(supersedes_public_id, "EVD"),
                        RightsEvidence.provenance_id == provenance.id,
                    )
                )
            ).scalar_one_or_none()
            if supersedes_id is None:
                raise AppError(ErrorCode.NOT_FOUND)
            already = (
                await session.execute(
                    select(RightsEvidence.id).where(RightsEvidence.supersedes_id == supersedes_id)
                )
            ).scalar_one_or_none()
            if already is not None:
                raise _state_conflict("That evidence has already been replaced.")
        upload_id = await self._claim_upload(
            session,
            auth,
            product_id=product.id,
            upload_public_id=upload_public_id,
            purpose="RIGHTS_EVIDENCE",
        )
        version_no = (
            int(
                (
                    await session.execute(
                        select(func.coalesce(func.max(RightsEvidence.version_no), 0)).where(
                            RightsEvidence.provenance_id == provenance.id
                        )
                    )
                ).scalar_one()
            )
            + 1
        )
        evidence_id = uuid7()
        await insert_with_public_id(
            session,
            "EVD",
            lambda pid: pg_insert(RightsEvidence).values(
                id=evidence_id,
                public_id=pid,
                provenance_id=provenance.id,
                product_id=product.id,
                submitted_by_user_id=auth.user_id,
                upload_id=upload_id,
                evidence_type=evidence_type,
                version_no=version_no,
                supersedes_id=supersedes_id,
            ),
            constraint="uq_rights_evidence_public_id",
        )
        if provenance.evidence_status != "SUBMITTED":
            await session.execute(
                update(RightsProvenance)
                .where(RightsProvenance.id == provenance.id)
                .values(evidence_status="SUBMITTED", updated_at=func.now())
            )
        await enqueue_event(
            session,
            aggregate_type="upload",
            aggregate_id=str(upload_id),
            event_type=UPLOAD_RECEIVED,
            payload={
                "upload_id": str(upload_id),
                "target": "RIGHTS_EVIDENCE",
                "target_id": str(evidence_id),
            },
        )
        await record_audit(
            session,
            actor=_actor(auth),
            action="rights.evidence_submitted",
            resource_type="product",
            resource_id=product.public_id,
            after={"evidence_type": evidence_type, "version_no": version_no},
        )
        return (await self._evidence(session, [provenance.id], evidence_id=evidence_id))[0]

    # ---- submit ---------------------------------------------------------------------
    async def submit(
        self, session: AsyncSession, auth: AuthContext, *, product_public_id: str
    ) -> ProductOut:
        product = await self._owned_product(session, auth, product_public_id, lock=True)
        if product.status != "DRAFT":
            raise _state_conflict("This product has already been submitted.")
        version = None
        if product.current_version_id is not None:
            version = (
                await session.execute(
                    select(
                        ProductVersion.id, ProductVersion.status, ProductVersion.file_hash_sha256
                    ).where(ProductVersion.id == product.current_version_id)
                )
            ).one()
        if version is None or version.status != "READY":
            # A SOFTWARE draft with no allowed representation can never get here (D-047).
            raise _state_conflict("The product needs an accepted file before it can be submitted.")
        provenance = (
            await session.execute(
                select(RightsProvenance.id, RightsProvenance.origin_type).where(
                    RightsProvenance.product_id == product.id
                )
            )
        ).one()
        if provenance.origin_type == "UNKNOWN":
            raise _state_conflict("Please complete the rights declaration first.")
        processing = (
            await session.execute(
                select(func.count())
                .select_from(RightsEvidence)
                .where(
                    RightsEvidence.provenance_id == provenance.id,
                    RightsEvidence.status == "PENDING",
                )
            )
        ).scalar_one()
        if processing:
            raise _state_conflict("Some evidence is still being checked. Please try again shortly.")

        risk_rows = (
            await session.execute(
                select(
                    ContentMatchSignal.kind,
                    func.count(),
                    func.count().filter(ContentMatchSignal.same_creator.is_(True)),
                )
                .join(ProductFile, ProductFile.id == ContentMatchSignal.product_file_id)
                .where(ProductFile.product_version_id == version.id)
                .group_by(ContentMatchSignal.kind)
            )
        ).all()
        risk_summary = {
            row[0]: {"total": int(row[1]), "same_creator": int(row[2])} for row in risk_rows
        }
        if provenance.origin_type == "ORIGINAL_CREATION":
            # D-118: the seller's declaration and the file checks are enough. A report can still
            # block the product afterwards.
            await session.execute(select(func.core.approve_original_product(product.id)))
            await session.refresh(product)  # the function changed the row outside this object
            await enqueue_event(
                session,
                aggregate_type="product",
                aggregate_id=product.public_id,
                event_type="product.moderated",
                payload={
                    "product_id": product.public_id,
                    "decision": "APPROVED",
                    "automatic": True,
                },
            )
            await record_audit(
                session,
                actor=_actor(auth),
                action="product.approved_automatically",
                resource_type="product",
                resource_id=product.public_id,
                before={"status": "DRAFT"},
                after={"status": "APPROVED", "risk_summary": risk_summary},
            )
            return await self._product_out(
                session, await self._owned_product(session, auth, product.public_id)
            )
        # A claimed licence is only evidence until staff accept it (PDF §6).
        await session.execute(
            update(Product)
            .where(Product.id == product.id)
            .values(status="PENDING_MODERATION", moderation_status="PENDING", updated_at=func.now())
        )
        await session.execute(
            update(RightsProvenance)
            .where(RightsProvenance.id == provenance.id)
            .values(original_file_hash=version.file_hash_sha256, updated_at=func.now())
        )
        case_public_id = await insert_with_public_id(
            session,
            "CASE",
            lambda pid: pg_insert(ModerationCase).values(
                id=uuid7(),
                public_id=pid,
                subject_type="PRODUCT",
                product_id=product.id,
                reason="PRE_PUBLICATION_REVIEW",
                risk_summary=risk_summary,
            ),
            constraint="uq_moderation_cases_public_id",
        )
        await enqueue_event(
            session,
            aggregate_type="product",
            aggregate_id=product.public_id,
            event_type="product.submitted",
            payload={"product_id": product.public_id, "case_id": case_public_id},
        )
        await record_audit(
            session,
            actor=_actor(auth),
            action="product.submitted_for_moderation",
            resource_type="product",
            resource_id=product.public_id,
            before={"status": "DRAFT"},
            after={"status": "PENDING_MODERATION", "case_id": case_public_id},
        )
        return await self._product_out(
            session, await self._owned_product(session, auth, product.public_id)
        )

    # ---- delete (D-156) -------------------------------------------------------------------
    async def delete_product(
        self, session: AsyncSession, auth: AuthContext, *, product_public_id: str
    ) -> ProductDeletedOut:
        """The seller deletes a product with no open listing. It leaves My products at once;
        buyers keep everything they own, and the file leaves the server once nothing needs
        it (retention pass)."""
        product = await self._owned_product(session, auth, product_public_id, lock=True)
        if product.status not in RETIRABLE:
            raise _state_conflict("This product can't be deleted now.")
        if product.id in await _with_open_listing(session, [product.id]):
            raise _state_conflict(
                "This product is listed for sale. Cancel the listing; that deletes it too."
            )
        await retire(
            session,
            product_id=product.id,
            seller_id=auth.user_id,
            reason="SELLER_DELETED",
            actor=_actor(auth),
        )
        return ProductDeletedOut(product_id=product.public_id, status="RETIRED")

    # ---- reads ----------------------------------------------------------------------
    async def get_product(self, auth: AuthContext, product_public_id: str) -> ProductOut:
        async with self._db.transaction() as session:
            return await self._product_out(
                session, await self._owned_product(session, auth, product_public_id)
            )

    async def list_products(
        self, auth: AuthContext, *, cursor: str | None, limit: int
    ) -> ProductListOut:
        async with self._db.transaction() as session:
            statement = (
                select(Product, ProductVersion.status.label("version_status"))
                .outerjoin(ProductVersion, ProductVersion.id == Product.current_version_id)
                .where(Product.creator_user_id == auth.user_id, Product.status != "RETIRED")
                .order_by(Product.created_at.desc(), Product.id.desc())
                .limit(limit + 1)
            )
            if cursor is not None:
                created_at, product_id = _decode_cursor(cursor)
                statement = statement.where(
                    tuple_(Product.created_at, Product.id) < tuple_(created_at, product_id)
                )
            rows = (await session.execute(statement)).all()
            listed = await _with_open_listing(session, [row.Product.id for row in rows[:limit]])
        items = [
            ProductSummaryOut(
                product_id=row.Product.public_id,
                title=row.Product.title,
                product_type=row.Product.product_type,
                status=row.Product.status,
                moderation_status=row.Product.moderation_status,
                current_version_status=row.version_status,
                created_at=row.Product.created_at,
                can_delete=row.Product.status in RETIRABLE and row.Product.id not in listed,
            )
            for row in rows[:limit]
        ]
        next_cursor = None
        if len(rows) > limit:
            last = rows[limit - 1].Product
            next_cursor = _encode_cursor(last.created_at, last.id)
        return ProductListOut(items=items, next_cursor=next_cursor)

    async def rights(self, auth: AuthContext, product_public_id: str) -> RightsOut:
        async with self._db.transaction() as session:
            return await self._rights_out(
                session, await self._owned_product(session, auth, product_public_id)
            )

    async def provenance(self, auth: AuthContext, product_public_id: str) -> ProvenanceOut:
        async with self._db.transaction() as session:
            product = await self._owned_product(session, auth, product_public_id)
            rows = (
                await session.execute(
                    text(
                        """
                        WITH RECURSIVE chain(product_id, depth, path) AS (
                            SELECT CAST(:root AS uuid), 0, ARRAY[CAST(:root AS uuid)]
                            UNION ALL
                            SELECT rp.parent_product_id, c.depth + 1, c.path || rp.parent_product_id
                            FROM chain c
                            JOIN core.rights_provenance rp ON rp.product_id = c.product_id
                            WHERE rp.parent_product_id IS NOT NULL
                              AND NOT rp.parent_product_id = ANY(c.path)
                              AND c.depth < :max_depth
                        )
                        SELECT c.depth, p.id, p.public_id, p.creator_user_id,
                               rp.id AS provenance_id, rp.origin_type, rp.verification_status,
                               rp.source_license_id IS NOT NULL AS has_licence_source,
                               rp.parent_product_id
                        FROM chain c
                        JOIN core.products p ON p.id = c.product_id
                        JOIN core.rights_provenance rp ON rp.product_id = p.id
                        ORDER BY c.depth
                        """
                    ),
                    {"root": str(product.id), "max_depth": PROVENANCE_MAX_DEPTH},
                )
            ).all()
            chain: list[ProvenanceNodeOut] = []
            for row in rows:
                own = row.creator_user_id == auth.user_id
                chain.append(
                    ProvenanceNodeOut(
                        product_id=row.public_id,
                        depth=row.depth,
                        own=own,
                        origin_type=row.origin_type,
                        verification_status=row.verification_status,
                        has_platform_licence_source=row.has_licence_source,
                        declarations=await self._declarations(session, row.provenance_id)
                        if own
                        else None,
                        evidence=await self._evidence(session, [row.provenance_id])
                        if own
                        else None,
                    )
                )
            last = rows[-1]
            listed = {row.id for row in rows}
            truncated = last.parent_product_id is not None and last.parent_product_id not in listed
            if last.parent_product_id is not None and last.parent_product_id in listed:
                logger.warning("provenance_cycle_detected", extra={"product_id": product.public_id})
        return ProvenanceOut(product_id=product.public_id, chain=chain, truncated=truncated)

    async def fingerprints(self, auth: AuthContext, product_public_id: str) -> FingerprintsOut:
        async with self._db.transaction() as session:
            product = await self._owned_product(session, auth, product_public_id)
            files = (
                await session.execute(
                    select(
                        ProductFile.id,
                        ProductFile.role,
                        ProductFile.sha256,
                        ProductFile.created_at,
                        ProductVersion.public_id,
                    )
                    .join(ProductVersion, ProductVersion.id == ProductFile.product_version_id)
                    .where(ProductVersion.product_id == product.id)
                    .order_by(ProductVersion.version_no, ProductFile.role)
                )
            ).all()
            kinds: dict[uuid.UUID, set[str]] = {}
            if files:
                for file_id, kind in (
                    await session.execute(
                        select(ProductFingerprint.product_file_id, ProductFingerprint.kind).where(
                            ProductFingerprint.product_file_id.in_([f.id for f in files])
                        )
                    )
                ).all():
                    kinds.setdefault(file_id, set()).add(kind)
        return FingerprintsOut(
            product_id=product.public_id,
            files=[
                FileFingerprintsOut(
                    version_id=f.public_id,
                    role=f.role,
                    sha256=f.sha256,
                    kinds=sorted(kinds.get(f.id, set())),
                    computed_at=f.created_at,
                )
                for f in files
            ],
        )

    # ---- helpers --------------------------------------------------------------------
    def _require_storage(self) -> StorageServices:
        if self._storage is None:
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        return self._storage

    async def _limit(self, bucket: str, auth: AuthContext, limit: int) -> None:
        await self._auth.rate_limiter.hit(
            bucket, auth.user_public_id, limit=limit, window_seconds=_HOUR
        )

    async def _owned_product(
        self,
        session: AsyncSession,
        auth: AuthContext,
        product_public_id: str,
        *,
        lock: bool = False,
    ) -> Product:
        statement = select(Product).where(
            Product.public_id == _public_id(product_public_id, "PRD"),
            Product.status != "RETIRED",  # D-156: a deleted product is gone for its seller
        )
        if lock:
            statement = statement.with_for_update()
        row = await fetch_owned_one(
            session, statement, owner_column=Product.creator_user_id, auth=auth
        )
        return row[0]

    async def _claim_upload(
        self,
        session: AsyncSession,
        auth: AuthContext,
        *,
        product_id: uuid.UUID,
        upload_public_id: str,
        purpose: str,
    ) -> uuid.UUID:
        """Claim an upload exactly once: same user, product and purpose, unexpired."""
        row = (
            await session.execute(
                select(
                    Upload.id,
                    Upload.product_id,
                    Upload.purpose,
                    Upload.claimed_at,
                    Upload.expires_at,
                    Upload.status,
                )
                .where(
                    Upload.public_id == _public_id(upload_public_id, "UPL"),
                    Upload.user_id == auth.user_id,
                )
                .with_for_update()
            )
        ).one_or_none()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND)
        if (
            row.product_id != product_id
            or row.purpose != purpose
            or row.claimed_at is not None
            or row.status != "ISSUED"
            or row.expires_at <= self._auth.clock()
        ):
            raise _state_conflict("This upload cannot be used here. Please upload the file again.")
        await session.execute(
            update(Upload).where(Upload.id == row.id).values(claimed_at=func.now())
        )
        return uuid.UUID(str(row.id))

    def _version_out(
        self, row: ProductVersion, public_id: str, *, preview: str | None
    ) -> VersionOut:
        return VersionOut(
            version_id=public_id,
            version_no=row.version_no,
            status=row.status,
            rejection_reason=row.rejection_reason,
            preview_url=preview,
            created_at=row.created_at,
            processed_at=row.processed_at,
        )

    async def _product_out(self, session: AsyncSession, product: Product) -> ProductOut:
        versions = (
            (
                await session.execute(
                    select(ProductVersion)
                    .where(ProductVersion.product_id == product.id)
                    .order_by(ProductVersion.version_no.desc())
                )
            )
            .scalars()
            .all()
        )
        previews: dict[uuid.UUID, str] = {}
        if versions and self._storage is not None:
            storage = self._storage
            for version_id, bucket, key in (
                await session.execute(
                    select(
                        ProductFile.product_version_id, ProductFile.bucket, ProductFile.object_key
                    ).where(
                        ProductFile.product_version_id.in_([v.id for v in versions]),
                        ProductFile.role == "PREVIEW",
                        ProductFile.status == "CLEAN",
                    )
                )
            ).all():
                previews[version_id] = storage.signer.signed_get(
                    bucket=bucket, key=key, ttl=storage.preview_ttl
                )
        outs = [self._version_out(v, v.public_id, preview=previews.get(v.id)) for v in versions]
        current = next(
            (o for v, o in zip(versions, outs, strict=True) if v.id == product.current_version_id),
            None,
        )
        return ProductOut(
            product_id=product.public_id,
            title=product.title,
            description=product.description,
            category=product.category,
            product_type=product.product_type,
            tags=list(product.tags),
            status=product.status,
            moderation_status=product.moderation_status,
            current_version=current,
            versions=outs,
            created_at=product.created_at,
            updated_at=product.updated_at,
            can_delete=product.status in RETIRABLE
            and product.id not in await _with_open_listing(session, [product.id]),
        )

    async def _declarations(
        self, session: AsyncSession, provenance_id: uuid.UUID
    ) -> list[DeclarationOut]:
        rows = (
            await session.execute(
                select(
                    RightsDeclaration.origin_type,
                    RightsDeclaration.policy_version,
                    RightsDeclaration.created_at,
                )
                .where(RightsDeclaration.provenance_id == provenance_id)
                .order_by(RightsDeclaration.created_at, RightsDeclaration.id)
            )
        ).all()
        return [
            DeclarationOut(origin_type=r[0], policy_version=r[1], recorded_at=r[2]) for r in rows
        ]

    async def _evidence(
        self,
        session: AsyncSession,
        provenance_ids: list[uuid.UUID],
        *,
        evidence_id: uuid.UUID | None = None,
    ) -> list[EvidenceOut]:
        superseded = RightsEvidence.__table__.alias("superseded")
        statement = (
            select(
                RightsEvidence.public_id,
                RightsEvidence.evidence_type,
                RightsEvidence.version_no,
                RightsEvidence.status,
                RightsEvidence.rejection_reason,
                RightsEvidence.review_status,
                RightsEvidence.created_at,
                superseded.c.public_id.label("supersedes_public_id"),
            )
            .outerjoin(superseded, superseded.c.id == RightsEvidence.supersedes_id)
            .where(RightsEvidence.provenance_id.in_(provenance_ids))
            .order_by(RightsEvidence.version_no)
        )
        if evidence_id is not None:
            statement = statement.where(RightsEvidence.id == evidence_id)
        return [
            EvidenceOut(
                evidence_id=r.public_id,
                evidence_type=r.evidence_type,
                version_no=r.version_no,
                status=r.status,
                rejection_reason=r.rejection_reason,
                review_status=r.review_status,
                supersedes_evidence_id=r.supersedes_public_id,
                created_at=r.created_at,
            )
            for r in (await session.execute(statement)).all()
        ]

    async def _rights_out(self, session: AsyncSession, product: Product) -> RightsOut:
        provenance = (
            await session.execute(
                select(RightsProvenance).where(RightsProvenance.product_id == product.id)
            )
        ).scalar_one()
        declaration = None
        if provenance.current_declaration_id is not None:
            d = (
                await session.execute(
                    select(RightsDeclaration).where(
                        RightsDeclaration.id == provenance.current_declaration_id
                    )
                )
            ).scalar_one()
            declaration = DeclarationOut(
                origin_type=d.origin_type, policy_version=d.policy_version, recorded_at=d.created_at
            )
        return RightsOut(
            product_id=product.public_id,
            origin_type=provenance.origin_type,
            verification_status=provenance.verification_status,
            evidence_status=provenance.evidence_status,
            declaration=declaration,
            claims=ClaimsOut(
                external_rights_holder=provenance.external_rights_holder,
                external_licence_id=provenance.external_licence_id,
                external_licence_name=provenance.external_licence_name,
                claimed_resale_allowed=provenance.claimed_resale_allowed,
                claimed_transfer_allowed=provenance.claimed_transfer_allowed,
                external_licence_expires_at=provenance.external_licence_expires_at,
            ),
            accepted=AcceptedRightsOut(
                resale_allowed=provenance.resale_allowed,
                transfer_allowed=provenance.transfer_allowed,
                derivative_creation_allowed=provenance.derivative_creation_allowed,
                derivative_resale_allowed=provenance.derivative_resale_allowed,
                licence_type_code=provenance.licence_type_code,
            ),
            evidence=await self._evidence(session, [provenance.id]),
        )


async def _with_open_listing(session: AsyncSession, product_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """The products among these with an open ORIGINAL listing (they cannot be deleted)."""
    if not product_ids:
        return set()
    return set(
        (
            await session.execute(
                select(Listing.product_id).where(
                    Listing.product_id.in_(product_ids),
                    Listing.listing_type == "ORIGINAL",
                    Listing.status.in_(OPEN_LISTING),
                )
            )
        ).scalars()
    )
