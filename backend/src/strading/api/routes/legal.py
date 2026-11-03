"""``/v1/legal-documents/{document_type}``: the text behind a consent (owner D-109, resolves D-1).

The text comes from the versioned policy ``legal.documents``. The ``version`` it returns is what
the app compares with ``terms_required`` from ``/v1/me``, so nobody can accept a text they were
not shown. Acceptance itself stays ``POST /v1/consents``.
"""

from __future__ import annotations

from typing import Annotated, Any, Final

from fastapi import APIRouter, Path, Request

from strading.api.routes.schemas import error_responses
from strading.auth.capabilities import DocumentType
from strading.auth.dependencies import READ_LIMIT, CurrentAuth
from strading.core.envelope import StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.runtime_config import get_current_policy

LEGAL_POLICY_KEY: Final = "legal.documents"

router = APIRouter(prefix="/v1", tags=["account"])


class LegalDocumentOut(StrictModel):
    document_type: str
    version: str
    title: str
    body: str  # plain text with `###` headings, `- ` bullets and `**bold**`


@router.get(
    "/legal-documents/{document_type}",
    response_model=SuccessEnvelope[LegalDocumentOut],
    responses=error_responses(401, 404, 422, 503),
    dependencies=[READ_LIMIT],
)
async def legal_document(
    document_type: Annotated[DocumentType, Path()],
    auth: CurrentAuth,
    request: Request,
) -> SuccessEnvelope[LegalDocumentOut]:
    async with request.app.state.db.transaction() as session:
        current = await get_current_policy(session, LEGAL_POLICY_KEY)
    documents: dict[str, Any] = current[1].get("documents", {}) if current else {}
    document = documents.get(document_type)
    if document is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return success(
        LegalDocumentOut(
            document_type=document_type,
            version=document["version"],
            title=document["title"],
            body=document["body"],
        )
    )
