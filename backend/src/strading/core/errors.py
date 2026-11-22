"""Safe exception mapping (PDF §49, §60).

Every failure leaves the API as an error envelope with a stable ``code`` and a fixed,
user-safe ``message``. Framework ``HTTPException.detail`` strings, exception messages, SQL
text and stack traces are never sent to the client; unexpected errors are logged
server-side (masked) under the request_id and answered with ``INTERNAL_ERROR``.

Generic codes arrived in P1; identity and session codes in P3; upload codes in P4; listing codes
in P5; order, payment and evidence codes in P6.
"""

from __future__ import annotations

import logging
from enum import StrEnum
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

from strading.core.envelope import ErrorDetail, MoneyOut, error_response
from strading.domain.money import money_json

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
    MAINTENANCE_MODE = "MAINTENANCE_MODE"  # D-119: the SUPER_ADMIN switched maintenance on
    # P3: identity, sessions and authorization.
    SESSION_REVOKED = "SESSION_REVOKED"
    STEP_UP_REQUIRED = "STEP_UP_REQUIRED"
    INTEGRITY_CHECK_FAILED = "INTEGRITY_CHECK_FAILED"
    TERMS_NOT_ACCEPTED = "TERMS_NOT_ACCEPTED"
    ACCOUNT_RESTRICTED = "ACCOUNT_RESTRICTED"
    USERNAME_UNAVAILABLE = "USERNAME_UNAVAILABLE"
    SIGNUP_TICKET_INVALID = "SIGNUP_TICKET_INVALID"
    # D-143: no account uses this phone number (the app signs in only; register on the website).
    PHONE_NOT_REGISTERED = "PHONE_NOT_REGISTERED"
    # P4: uploads (D-047 item 19). Carries ``error.reason``.
    UPLOAD_REJECTED = "UPLOAD_REJECTED"
    # P5: listings (§76; D-049). The price codes carry the server-computed limit.
    RIGHTS_NOT_VERIFIED = "RIGHTS_NOT_VERIFIED"
    RESALE_NOT_PERMITTED = "RESALE_NOT_PERMITTED"
    PRICE_LIMIT_EXCEEDED = "PRICE_LIMIT_EXCEEDED"
    PRICE_BELOW_MINIMUM = "PRICE_BELOW_MINIMUM"
    LISTING_UNAVAILABLE = "LISTING_UNAVAILABLE"
    ORDER_ALREADY_LOCKED = "ORDER_ALREADY_LOCKED"
    # P6: orders, manual payment and evidence (§14–§18; D-055 to D-062).
    PAYMENT_ROUTE_UNAVAILABLE = "PAYMENT_ROUTE_UNAVAILABLE"
    CANCEL_LIMIT_REACHED = "CANCEL_LIMIT_REACHED"
    # D-151: the same two accounts may place at most 2 orders a day between them.
    PAIR_DAILY_LIMIT_REACHED = "PAIR_DAILY_LIMIT_REACHED"
    EVIDENCE_WINDOW_CLOSED = "EVIDENCE_WINDOW_CLOSED"
    DESTINATION_LIMIT_REACHED = "DESTINATION_LIMIT_REACHED"
    DESTINATION_IN_USE = "DESTINATION_IN_USE"
    # P7: referrals, Owned Things and licence certificates (D-069, D-071, D-072).
    REFERRAL_UNAVAILABLE = "REFERRAL_UNAVAILABLE"
    LICENSE_INACTIVE = "LICENSE_INACTIVE"
    CONTENT_ACCESS_DENIED = "CONTENT_ACCESS_DENIED"
    ACCESS_GRANT_EXPIRED = "ACCESS_GRANT_EXPIRED"
    # P10: the admin API (D-082, D-083, D-087).
    ADMIN_SIGN_IN_FAILED = "ADMIN_SIGN_IN_FAILED"
    ACTION_PASSWORD_REQUIRED = "ACTION_PASSWORD_REQUIRED"  # noqa: S105  # nosec B105 - an error code
    ADMIN_FLOW_INVALID = "ADMIN_FLOW_INVALID"
    ADMIN_DEVICE_REVOKED = "ADMIN_DEVICE_REVOKED"
    STAFF_STEP_UP_REQUIRED = "STAFF_STEP_UP_REQUIRED"
    CSRF_FAILED = "CSRF_FAILED"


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
    ErrorCode.MAINTENANCE_MODE: (503, "STrading is under maintenance. Please try again later."),
    ErrorCode.SESSION_REVOKED: (401, "This session has ended. Please sign in again."),
    ErrorCode.STEP_UP_REQUIRED: (403, "Please verify your phone number again to continue."),
    ErrorCode.INTEGRITY_CHECK_FAILED: (403, "This device could not be verified."),
    ErrorCode.TERMS_NOT_ACCEPTED: (403, "Please read and accept the required terms first."),
    ErrorCode.ACCOUNT_RESTRICTED: (403, "Your account is restricted. Please contact support."),
    ErrorCode.USERNAME_UNAVAILABLE: (409, "This username is not available."),
    ErrorCode.SIGNUP_TICKET_INVALID: (
        401,
        "Your sign-up session has expired. Please verify your phone number again.",
    ),
    ErrorCode.PHONE_NOT_REGISTERED: (
        404,
        "No STrading account is registered with this phone number. "
        "Please register on the STrading website first.",
    ),
    ErrorCode.UPLOAD_REJECTED: (422, "This file cannot be accepted."),
    ErrorCode.RIGHTS_NOT_VERIFIED: (
        409,
        "This product's rights and moderation must be approved before it can be listed.",
    ),
    ErrorCode.RESALE_NOT_PERMITTED: (403, "This item cannot be resold."),
    ErrorCode.PRICE_LIMIT_EXCEEDED: (422, "The price is above the maximum you can set."),
    ErrorCode.PRICE_BELOW_MINIMUM: (422, "The price is below the minimum listing price."),
    ErrorCode.LISTING_UNAVAILABLE: (409, "This listing is no longer available."),
    ErrorCode.ORDER_ALREADY_LOCKED: (409, "Order already locked."),
    ErrorCode.PAYMENT_ROUTE_UNAVAILABLE: (
        409,
        "This payment method is not available for this listing right now.",
    ),
    ErrorCode.CANCEL_LIMIT_REACHED: (
        429,
        "You cannot cancel more orders right now. Please try again later.",
    ),
    ErrorCode.PAIR_DAILY_LIMIT_REACHED: (
        409,
        "You can trade with this member at most 2 times a day. Please try again tomorrow.",
    ),
    ErrorCode.EVIDENCE_WINDOW_CLOSED: (
        409,
        "The time to submit payment evidence for this order has ended.",
    ),
    ErrorCode.DESTINATION_LIMIT_REACHED: (
        409,
        "You can keep at most 5 payment destinations. Remove one first.",
    ),
    ErrorCode.DESTINATION_IN_USE: (
        409,
        "An open order uses this payment destination. Try again when that order has ended.",
    ),
    ErrorCode.REFERRAL_UNAVAILABLE: (
        409,
        "This referral link is not available. You can continue without a referral.",
    ),
    ErrorCode.LICENSE_INACTIVE: (403, "This licence is no longer active."),
    ErrorCode.CONTENT_ACCESS_DENIED: (
        403,
        "This item cannot be opened right now. Please contact support.",
    ),
    ErrorCode.ACCESS_GRANT_EXPIRED: (403, "This access has expired. Please open it again."),
    ErrorCode.ADMIN_SIGN_IN_FAILED: (401, "The sign-in details are not correct."),
    ErrorCode.ACTION_PASSWORD_REQUIRED: (409, "Set your action password first."),
    ErrorCode.ADMIN_DEVICE_REVOKED: (409, "This device key can no longer be used."),
    ErrorCode.ADMIN_FLOW_INVALID: (
        401,
        "This verification is invalid or has expired. Please start again.",
    ),
    ErrorCode.STAFF_STEP_UP_REQUIRED: (
        403,
        "Please confirm your password and authenticator code to continue.",
    ),
    ErrorCode.CSRF_FAILED: (403, "This request could not be verified. Please reload the page."),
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
        retry_after_seconds: int | None = None,
        reason: str | None = None,
        max_allowed_paise: int | None = None,
        min_allowed_paise: int | None = None,
    ) -> None:
        self.code = code
        self.message = message or default_message(code)
        self.status_code = status_code or status_for(code)
        self.details = details
        self.retry_after_seconds = retry_after_seconds
        self.reason = reason
        self.max_allowed_paise = max_allowed_paise
        self.min_allowed_paise = min_allowed_paise
        super().__init__(code.value)


def _money(amount_paise: int | None) -> MoneyOut | None:
    return None if amount_paise is None else MoneyOut(**money_json(amount_paise))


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
    headers = None
    if exc.retry_after_seconds is not None:
        headers = {"Retry-After": str(exc.retry_after_seconds)}
    return error_response(
        status_code=exc.status_code,
        code=exc.code,
        message=exc.message,
        details=exc.details,
        retry_after_seconds=exc.retry_after_seconds,
        reason=exc.reason,
        max_allowed=_money(exc.max_allowed_paise),
        min_allowed=_money(exc.min_allowed_paise),
        headers=headers,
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
