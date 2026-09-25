"""Safe exception mapping (PDF §49, §60).

Every failure leaves the API as an error envelope with a stable ``code`` and a fixed,
user-safe ``message``. Framework ``HTTPException.detail`` strings, exception messages, SQL
text and stack traces are never sent to the client; unexpected errors are logged
server-side (masked) under the request_id and answered with ``INTERNAL_ERROR``.

Only generic codes live here; feature codes (``PAYMENT_PENDING``...) arrive with their phase.
"""

from __future__ import annotations

import logging
from enum import StrEnum
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

from strading.core.envelope import ErrorDetail, error_response

logger = logging.getLogger(__name__)

_MAX_DETAILS = 20
_MAX_LOC_LENGTH = 64


class ErrorCode(StrEnum):
    UNAUTHENTICATED = "UNAUTHENTICATED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    CONFLICT_STATE = "CONFLICT_STATE"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"
    RATE_LIMITED = "RATE_LIMITED"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"


# HTTP status and the fixed public message for each code.
_CATALOGUE: dict[ErrorCode, tuple[int, str]] = {
    ErrorCode.UNAUTHENTICATED: (401, "Authentication is required."),
    ErrorCode.FORBIDDEN: (403, "You do not have permission to perform this action."),
    ErrorCode.NOT_FOUND: (404, "The requested resource was not found."),
    ErrorCode.METHOD_NOT_ALLOWED: (405, "This method is not allowed for this resource."),
    ErrorCode.CONFLICT_STATE: (409, "The request conflicts with the current state."),
    ErrorCode.PAYLOAD_TOO_LARGE: (413, "The request is too large."),
    ErrorCode.VALIDATION_ERROR: (422, "The request is invalid."),
    ErrorCode.IDEMPOTENCY_KEY_REUSED: (
        422,
        "This Idempotency-Key was already used with a different request.",
    ),
    ErrorCode.RATE_LIMITED: (429, "Too many requests. Please try again later."),
    ErrorCode.INTERNAL_ERROR: (500, "An unexpected error occurred. Please try again later."),
    ErrorCode.SERVICE_UNAVAILABLE: (503, "The service is temporarily unavailable."),
}

# Explicit: several codes share a status (422), so framework HTTP errors map to the generic one.
_STATUS_TO_CODE: dict[int, ErrorCode] = {
    400: ErrorCode.VALIDATION_ERROR,
    401: ErrorCode.UNAUTHENTICATED,
    403: ErrorCode.FORBIDDEN,
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
    409: ErrorCode.CONFLICT_STATE,
    413: ErrorCode.PAYLOAD_TOO_LARGE,
    422: ErrorCode.VALIDATION_ERROR,
    429: ErrorCode.RATE_LIMITED,
    500: ErrorCode.INTERNAL_ERROR,
    503: ErrorCode.SERVICE_UNAVAILABLE,
}


def status_for(code: ErrorCode) -> int:
    return _CATALOGUE[code][0]


def default_message(code: ErrorCode) -> str:
    return _CATALOGUE[code][1]


class AppError(Exception):
    """A deliberate, client-safe failure. ``message`` must be written for end users."""

    def __init__(
        self,
        code: ErrorCode,
        message: str | None = None,
        *,
        status_code: int | None = None,
        details: list[ErrorDetail] | None = None,
    ) -> None:
        self.code = code
        self.message = message or default_message(code)
        self.status_code = status_code or status_for(code)
        self.details = details
        super().__init__(code.value)


def internal_error_response() -> Response:
    code = ErrorCode.INTERNAL_ERROR
    return error_response(status_code=status_for(code), code=code, message=default_message(code))


def _validation_details(errors: Any) -> list[ErrorDetail]:
    details: list[ErrorDetail] = []
    for error in list(errors)[:_MAX_DETAILS]:
        loc = ".".join(str(part) for part in error.get("loc", ()))[:_MAX_LOC_LENGTH]
        details.append(ErrorDetail(loc=loc, type=str(error.get("type", "invalid"))[:64]))
    return details


async def _handle_app_error(_: Request, exc: Exception) -> Response:
    if not isinstance(exc, AppError):
        return internal_error_response()
    return error_response(
        status_code=exc.status_code, code=exc.code, message=exc.message, details=exc.details
    )


async def _handle_validation_error(_: Request, exc: Exception) -> Response:
    if not isinstance(exc, RequestValidationError):
        return internal_error_response()
    code = ErrorCode.VALIDATION_ERROR
    return error_response(
        status_code=status_for(code),
        code=code,
        message=default_message(code),
        details=_validation_details(exc.errors()),
    )


async def _handle_http_exception(_: Request, exc: Exception) -> Response:
    if not isinstance(exc, StarletteHTTPException):
        return internal_error_response()
    code = _STATUS_TO_CODE.get(exc.status_code)
    if code is None:
        code = ErrorCode.INTERNAL_ERROR if exc.status_code >= 500 else ErrorCode.VALIDATION_ERROR
    headers = {"Allow": exc.headers["Allow"]} if exc.headers and "Allow" in exc.headers else None
    # exc.detail is deliberately ignored: it can carry internal text.
    return error_response(
        status_code=exc.status_code, code=code, message=default_message(code), headers=headers
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
