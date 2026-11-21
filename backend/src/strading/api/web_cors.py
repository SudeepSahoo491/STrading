"""CORS for the website's own routes, only from its branded origins (owner, 2026-11-22).

The customer website can be served from Firebase Hosting on the branded domain
(``https://staging.firsttracker.in``) while its script calls this API directly, so the API keeps
seeing the visitor's own address for its per-IP limits. Browsers then need CORS:

* only paths under ``/v1/web/`` (the website's routes), never the app's or anything else;
* only the exact configured origins (``public_site_cors_origins``); any other origin gets no
  CORS header, so the browser blocks the response;
* no credentials (the website sends no cookies, ``credentials: "omit"``); simple methods only;
* a preflight is answered here, before rate limits and maintenance, with no body.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

PREFIX: Final = "/v1/web/"
_METHODS: Final = "GET, POST"
_HEADERS: Final = "content-type"
_MAX_AGE: Final = "600"


class WebCorsMiddleware:
    def __init__(self, app: ASGIApp, *, origins: Iterable[str]) -> None:
        self.app = app
        self.origins = frozenset(origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(PREFIX):
            await self.app(scope, receive, send)
            return
        origin = Headers(scope=scope).get("origin")
        allowed = origin is not None and origin in self.origins
        if scope["method"] == "OPTIONS" and allowed:
            preflight = Response(
                status_code=204,
                headers={
                    "Access-Control-Allow-Origin": str(origin),
                    "Access-Control-Allow-Methods": _METHODS,
                    "Access-Control-Allow-Headers": _HEADERS,
                    "Access-Control-Max-Age": _MAX_AGE,
                    "Vary": "Origin",
                },
            )
            await preflight(scope, receive, send)
            return
        if not allowed:
            await self.app(scope, receive, send)
            return

        async def send_with_cors(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Access-Control-Allow-Origin"] = str(origin)
                headers.add_vary_header("Origin")
            await send(message)

        await self.app(scope, receive, send_with_cors)
