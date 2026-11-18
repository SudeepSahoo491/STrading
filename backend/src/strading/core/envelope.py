"""The uniform response envelope (PDF §60).

Success: ``{"success": true, "data": {...}, "request_id": "REQ-..."}``
Error:   ``{"success": false, "error": {"code": "...", "message": "..."}, "request_id": "REQ-..."}``

Clients never receive SQL errors, stack traces, secrets, provider credentials, fraud details
or admin notes; error bodies are built only from fixed codes and developer-written messages.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from starlette.responses import JSONResponse

from strading.core.ids import new_request_id
from strading.core.request_context import get_request_id, record_error_code
from strading.domain.money import money_json


class StrictModel(BaseModel):
    """Base for API models: unknown fields are rejected (mass-assignment protection)."""

    model_config = ConfigDict(extra="forbid")


class ErrorDetail(StrictModel):
    """One validation problem: where it is and its type. Input values are never echoed."""

    loc: str
    type: str


class MoneyOut(StrictModel):
    """The API money shape (§55): integer paise plus a preformatted display string."""

    amount_paise: int
    display: str


def money_out(amount_paise: int) -> MoneyOut:
    return MoneyOut(**money_json(amount_paise))


class ErrorBody(StrictModel):
    code: str
    message: str
    details: list[ErrorDetail] | None = None
    # Set on RATE_LIMITED: seconds until the caller may retry (also sent as Retry-After).
    retry_after_seconds: int | None = None
    # Set on UPLOAD_REJECTED: a fixed public reason code (D-047 item 19).
    reason: str | None = None
    # Set on PRICE_LIMIT_EXCEEDED / PRICE_BELOW_MINIMUM: the server-computed limit (§76).
    max_allowed: MoneyOut | None = None
    min_allowed: MoneyOut | None = None


class ErrorEnvelope(StrictModel):
    success: Literal[False] = False
    error: ErrorBody
    request_id: str


class SuccessEnvelope[DataT](StrictModel):
    success: Literal[True] = True
    data: DataT
    request_id: str


def current_request_id() -> str:
    return get_request_id() or new_request_id()


def success[DataT](data: DataT) -> SuccessEnvelope[DataT]:
    return SuccessEnvelope[DataT](data=data, request_id=current_request_id())


def error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    details: list[ErrorDetail] | None = None,
    headers: dict[str, str] | None = None,
    retry_after_seconds: int | None = None,
    reason: str | None = None,
    max_allowed: MoneyOut | None = None,
    min_allowed: MoneyOut | None = None,
) -> JSONResponse:
    body = ErrorEnvelope(
        error=ErrorBody(
            code=code,
            message=message,
            details=details,
            retry_after_seconds=retry_after_seconds,
            reason=reason,
            max_allowed=max_allowed,
            min_allowed=min_allowed,
        ),
        request_id=current_request_id(),
    )
    content: dict[str, Any] = body.model_dump(mode="json", exclude_none=True)
    record_error_code(code)
    return JSONResponse(status_code=status_code, content=content, headers=headers)
