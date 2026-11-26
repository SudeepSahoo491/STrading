"""Products, uploads and rights provenance (PDF §5, §6, §13, §44, §59; D-047, D-048).

* Creating endpoints need a bearer token **and** the ``can_create`` capability (D-031); until
  the consent policy is published they answer ``503`` (Q-040, D-045). They also need an
  ``Idempotency-Key`` (D-041); keys on ``/products/{id}/...`` are scoped to the path.
* Reads need ownership only: another user's product answers ``404`` like a missing one.
* ``GET /v1/products/{id}`` is the owner's view. The public detail of a product on sale is the
  listing detail ``GET /v1/listings/{id}`` (P5, D-052); ``POST /v1/products/{id}/report`` belongs
  to P8 (D-048).
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from strading.api.routes.product_schemas import (
    DeclarationIn,
    EvidenceIn,
    ProductCreateIn,
    UploadIn,
    VersionIn,
)
from strading.api.routes.schemas import error_responses
from strading.auth.context import AuthContext
from strading.auth.dependencies import (
    READ_LIMIT,
    CurrentAuth,
    auth_services,
    authenticated_principal,
    require_capability,
)
from strading.core.envelope import SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.ops.idempotency import IdempotencyGuard, IdempotentOutcome, idempotency
from strading.products.service import LicensedResaleClaims, ProductService
from strading.products.views import (
    DeclarationPolicyOut,
    EvidenceOut,
    FingerprintsOut,
    ProductDeletedOut,
    ProductListOut,
    ProductOut,
    ProvenanceOut,
    RightsOut,
    UploadOut,
    VersionOut,
)

router = APIRouter(prefix="/v1", tags=["products"])

_WRITE_ERRORS = error_responses(401, 403, 404, 409, 429, 503)
_READ_ERRORS = error_responses(401, 404, 503)


def product_service(request: Request) -> ProductService:
    services = auth_services(request)
    return ProductService(
        request.app.state.db,
        services,
        getattr(request.app.state, "storage_services", None),
        request.app.state.settings,
    )


Service = Annotated[ProductService, Depends(product_service)]
Creator = Annotated[AuthContext, Depends(require_capability("can_create"))]


# Keys on /products/{id}/... are scoped to the path (a key reused on another product's
# path is IDEMPOTENCY_KEY_REUSED, never a replay of that product's response).
CreateProductGuard = Annotated[
    IdempotencyGuard, Depends(idempotency("products.create", authenticated_principal))
]
CreateUploadGuard = Annotated[
    IdempotencyGuard, Depends(idempotency("uploads.create", authenticated_principal))
]
AddVersionGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("products.versions.create", authenticated_principal, scope_to_path=True)),
]
DeclareGuard = Annotated[
    IdempotencyGuard,
    Depends(
        idempotency("products.rights_declaration", authenticated_principal, scope_to_path=True)
    ),
]
EvidenceGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("products.rights_evidence", authenticated_principal, scope_to_path=True)),
]
SubmitGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("products.submit", authenticated_principal, scope_to_path=True)),
]
DeleteGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("products.delete", authenticated_principal, scope_to_path=True)),
]


def _claims(body: DeclarationIn) -> LicensedResaleClaims | None:
    if body.licensed_resale is None:
        return None
    data = body.licensed_resale
    expires: date | None = data.external_licence_expires_at
    return LicensedResaleClaims(
        external_rights_holder=data.external_rights_holder,
        external_licence_id=data.external_licence_id,
        external_licence_name=data.external_licence_name,
        claimed_resale_allowed=data.claimed_resale_allowed,
        claimed_transfer_allowed=data.claimed_transfer_allowed,
        external_licence_expires_at=expires.isoformat() if expires else None,
    )


# ---- create ---------------------------------------------------------------------------
@router.post(
    "/products",
    status_code=201,
    response_model=SuccessEnvelope[ProductOut],
    responses=_WRITE_ERRORS,
)
async def create_product(
    body: ProductCreateIn,
    auth: Creator,
    service: Service,
    guard: CreateProductGuard,
) -> Any:
    """Create a DRAFT product. Uploads need an existing product; they never create one."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            201,
            await service.create_product(
                session,
                auth,
                title=body.title,
                description=body.description,
                product_type=body.product_type,
                tags=body.tags,
            ),
        )

    return await guard.run(operation)


@router.post(
    "/uploads",
    status_code=201,
    response_model=SuccessEnvelope[UploadOut],
    responses={**_WRITE_ERRORS, **error_responses(422)},
)
async def create_upload(
    body: UploadIn,
    auth: Creator,
    service: Service,
    guard: CreateUploadGuard,
) -> Any:
    """A short-lived signed PUT URL into quarantine, bound to the type and a maximum size."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            201,
            await service.issue_upload(
                session,
                auth,
                purpose=body.purpose,
                product_public_id=body.product_id,
                content_type=body.content_type,
                file_name=body.file_name,
                size_bytes=body.size_bytes,
            ),
        )

    return await guard.run(operation)


@router.post(
    "/products/{product_id}/versions",
    status_code=201,
    response_model=SuccessEnvelope[VersionOut],
    responses=_WRITE_ERRORS,
)
async def add_version(
    product_id: str,
    body: VersionIn,
    auth: Creator,
    service: Service,
    guard: AddVersionGuard,
) -> Any:
    """Claim an upload as the product's new file; processing starts (D-034)."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            201,
            await service.add_version(
                session, auth, product_public_id=product_id, upload_public_id=body.upload_id
            ),
        )

    return await guard.run(operation)


@router.post(
    "/products/{product_id}/rights-declaration",
    response_model=SuccessEnvelope[RightsOut],
    responses=_WRITE_ERRORS,
)
async def declare_rights(
    product_id: str,
    body: DeclarationIn,
    auth: Creator,
    service: Service,
    guard: DeclareGuard,
) -> Any:
    """Record the rights declaration with the policy version (D-048 item 6)."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            200,
            await service.declare(
                session,
                auth,
                product_public_id=product_id,
                origin_type=body.origin_type,
                declaration_version=body.declaration_version,
                claims=_claims(body),
            ),
        )

    return await guard.run(operation)


@router.post(
    "/products/{product_id}/rights-evidence",
    status_code=201,
    response_model=SuccessEnvelope[EvidenceOut],
    responses=_WRITE_ERRORS,
)
async def add_rights_evidence(
    product_id: str,
    body: EvidenceIn,
    auth: Creator,
    service: Service,
    guard: EvidenceGuard,
) -> Any:
    """Add rights evidence. Evidence is never authoritative (§6)."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            201,
            await service.add_evidence(
                session,
                auth,
                product_public_id=product_id,
                upload_public_id=body.upload_id,
                evidence_type=body.evidence_type,
                supersedes_public_id=body.supersedes_evidence_id,
            ),
        )

    return await guard.run(operation)


@router.post(
    "/products/{product_id}/submit",
    response_model=SuccessEnvelope[ProductOut],
    responses=_WRITE_ERRORS,
)
async def submit_product(
    product_id: str,
    auth: Creator,
    service: Service,
    guard: SubmitGuard,
) -> Any:
    """Submit for moderation. Nothing becomes sellable in P4."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            200, await service.submit(session, auth, product_public_id=product_id)
        )

    return await guard.run(operation)


@router.post(
    "/products/{product_id}/delete",
    response_model=SuccessEnvelope[ProductDeletedOut],
    responses=_WRITE_ERRORS,
)
async def delete_product(
    product_id: str,
    auth: Creator,
    service: Service,
    guard: DeleteGuard,
) -> Any:
    """Delete a product with no open listing (owner D-156). It leaves My products at once; what
    buyers own stays, and the file leaves the server once nothing still needs it."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            200, await service.delete_product(session, auth, product_public_id=product_id)
        )

    return await guard.run(operation)


# ---- reads ----------------------------------------------------------------------------
@router.get(
    "/rights-declarations/current",
    response_model=SuccessEnvelope[DeclarationPolicyOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def current_declaration_policy(
    request: Request, auth: CurrentAuth, service: Service
) -> SuccessEnvelope[DeclarationPolicyOut]:
    """The declaration texts the app must show, and their version."""
    del auth
    db = request.app.state.db
    if db is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    async with db.transaction() as session:
        return success(await service.declaration_policy(session))


@router.get(
    "/me/products",
    response_model=SuccessEnvelope[ProductListOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def my_products(
    auth: CurrentAuth,
    service: Service,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> SuccessEnvelope[ProductListOut]:
    return success(await service.list_products(auth, cursor=cursor, limit=limit))


@router.get(
    "/products/{product_id}",
    response_model=SuccessEnvelope[ProductOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def get_product(
    product_id: str, auth: CurrentAuth, service: Service
) -> SuccessEnvelope[ProductOut]:
    """The owner's view (P4). Other callers get 404 until public detail exists (P5)."""
    return success(await service.get_product(auth, product_id))


@router.get(
    "/products/{product_id}/rights",
    response_model=SuccessEnvelope[RightsOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def get_rights(
    product_id: str, auth: CurrentAuth, service: Service
) -> SuccessEnvelope[RightsOut]:
    return success(await service.rights(auth, product_id))


@router.get(
    "/products/{product_id}/provenance",
    response_model=SuccessEnvelope[ProvenanceOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def get_provenance(
    product_id: str, auth: CurrentAuth, service: Service
) -> SuccessEnvelope[ProvenanceOut]:
    return success(await service.provenance(auth, product_id))


@router.get(
    "/products/{product_id}/fingerprints",
    response_model=SuccessEnvelope[FingerprintsOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def get_fingerprints(
    product_id: str, auth: CurrentAuth, service: Service
) -> SuccessEnvelope[FingerprintsOut]:
    """Owner only: SHA-256 and the kinds computed. Perceptual values and matches stay internal."""
    return success(await service.fingerprints(auth, product_id))
