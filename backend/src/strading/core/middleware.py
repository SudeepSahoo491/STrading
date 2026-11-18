"""Request context middleware (PDF §49, §60, §86).

A pure ASGI middleware, installed outermost among application middlewares, that:

* generates a server-side ``request_id`` for every HTTP request. A client-supplied
  ``X-Request-ID`` is never trusted or echoed: clients are untrusted and could otherwise
  forge or collide correlation IDs;
* binds it to the request context (logs, envelope, later audit/outbox rows) and returns it
  in the ``X-Request-ID`` response header;
* writes one access-log line per request (method, path without query string, status,
  duration);
* converts any unhandled exception into a masked server-side log entry plus a generic
  ``INTERNAL_ERROR`` envelope. The exception is not re-raised, so nothing downstream can
  render a stack trace.
"""

from __future__ import annotations

import logging
import time

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from strading.core.envelope import error_response
from strading.core.errors import (
    ErrorCode,
    default_message,
    internal_error_response,
    status_for,
)
from strading.core.ids import new_request_id
from strading.core.request_context import (
    bind_audit_client,
    bind_request_id,
    bind_request_outcome,
    reset_request_id,
)

REQUEST_ID_HEADER = "X-Request-ID"

logger = logging.getLogger("strading.request")


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = new_request_id()
        token = bind_request_id(request_id)
        bind_audit_client(None)
        outcome = bind_request_outcome()
        scope.setdefault("state", {})["request_id"] = request_id
        response_started = False
        status_code = 500
        started_at = time.perf_counter()

        async def send_with_request_id(message: Message) -> None:
            nonlocal response_started, status_code
            if message["type"] == "http.response.start":
                response_started = True
                status_code = int(message["status"])
                message.setdefault("headers", [])
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            logger.exception("unhandled_exception", extra={"path": scope.get("path")})
            if not response_started:
                await internal_error_response()(scope, receive, send_with_request_id)
        finally:
            extra: dict[str, object] = {
                "method": scope.get("method"),
                "path": scope.get("path"),
                "status": status_code,
                "duration_ms": round((time.perf_counter() - started_at) * 1000, 2),
            }
            # Which refusal it was (for example TYPE_NOT_ALLOWED), never the message.
            if status_code >= 400 and "error_code" in outcome:
                extra["error_code"] = outcome["error_code"]
            logger.info("request_completed", extra=extra)
            reset_request_id(token)


class _BodyTooLargeError(Exception):
    """Raised inside ``receive`` when a streamed body passes the limit."""


class RequestSizeLimitMiddleware:
    """Request-body size limit for every HTTP request (PDF §49 "Request size limits").

    * A declared ``Content-Length`` above the limit is refused before any byte is read.
    * A body without a usable length (chunked transfer) is counted as it streams, and the
      request is refused as soon as it passes the limit, so nothing large is buffered.
    * A malformed or repeated ``Content-Length`` is HTTP 400 with ``VALIDATION_ERROR``.

    Refusals use the standard envelope (``413 PAYLOAD_TOO_LARGE``). Installed inside
    ``RequestContextMiddleware``, so refusals carry the request_id and are access-logged.
    The API accepts JSON only: files go straight to storage through signed URLs (P4) and
    never pass through the API.
    """

    def __init__(self, app: ASGIApp, *, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = _declared_length(scope)
        if declared == -1:
            # Broken request framing: HTTP 400 with the generic validation code (D-038).
            await _refuse(ErrorCode.VALIDATION_ERROR, scope, receive, send, status_code=400)
            return
        if declared is not None and declared > self.max_body_bytes:
            await _refuse(ErrorCode.PAYLOAD_TOO_LARGE, scope, receive, send)
            return

        received = 0
        exceeded = False
        response_started = False

        async def limited_receive() -> Message:
            nonlocal received, exceeded
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body_bytes:
                    exceeded = True
                    raise _BodyTooLargeError
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal response_started
            if exceeded and not response_started:
                # The framework may turn the aborted body read into its own error response;
                # it is replaced by the 413 below.
                return
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except _BodyTooLargeError:
            if response_started:
                raise
        if exceeded and not response_started:
            await _refuse(ErrorCode.PAYLOAD_TOO_LARGE, scope, receive, send)


def _declared_length(scope: Scope) -> int | None:
    """``Content-Length`` as an int, ``None`` if absent, ``-1`` if malformed or repeated."""
    values = [v for k, v in scope.get("headers", []) if k.lower() == b"content-length"]
    if not values:
        return None
    if len(values) > 1 or not values[0].strip().isdigit():
        return -1
    return int(values[0])


async def _refuse(
    code: ErrorCode, scope: Scope, receive: Receive, send: Send, *, status_code: int | None = None
) -> None:
    response = error_response(
        status_code=status_code or status_for(code), code=code, message=default_message(code)
    )
    await response(scope, receive, send)
