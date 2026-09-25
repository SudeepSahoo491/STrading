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

from strading.core.errors import internal_error_response
from strading.core.ids import new_request_id
from strading.core.request_context import bind_request_id, reset_request_id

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
            logger.info(
                "request_completed",
                extra={
                    "method": scope.get("method"),
                    "path": scope.get("path"),
                    "status": status_code,
                    "duration_ms": round((time.perf_counter() - started_at) * 1000, 2),
                },
            )
            reset_request_id(token)
