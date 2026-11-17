"""Browser-facing protections of the admin host (§49; SECURITY_MODEL §10; D-013; D-087).

* **Security headers on every response**: a strict Content-Security-Policy (no inline script,
  no ``eval``, no plugins, no framing, no foreign forms), ``X-Frame-Options: DENY``,
  ``nosniff``, no referrer, a locked-down Permissions-Policy, cross-origin isolation of the
  window and resources, HSTS, and ``no-store`` for API responses (staff data is never cached).
* **Origin check (CSRF defence in depth)**: a state-changing request whose ``Origin`` is not
  the admin web's own (or a configured admin origin), or that the browser marks
  ``Sec-Fetch-Site: cross-site``, is refused before any handler runs. The session cookie is
  ``SameSite=Strict`` and every state-changing request also needs the session's CSRF token.
* **The admin web** (``admin-web/dist``) is served by the admin API from its own origin, so the
  session cookie never crosses origins and no CORS is needed. Unknown paths outside the API
  return the single-page app; nothing outside the build directory is ever served.

The CSP allows only what the admin web needs to sign in with Firebase Phone Auth and Google
(D-082): Google's identity endpoints, reCAPTCHA and the project's auth domain (the Firebase web
configuration is public, per environment). Locally the Firebase Auth emulator replaces them.
"""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Final

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import FileResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from strading.core.config import Settings
from strading.core.envelope import error_response
from strading.core.errors import ErrorCode, default_message, status_for

_UNSAFE: Final = frozenset({b"POST", b"PUT", b"PATCH", b"DELETE"})
_GOOGLE_CONNECT: Final = (
    "https://identitytoolkit.googleapis.com",
    "https://securetoken.googleapis.com",
    "https://www.googleapis.com",
)
_RECAPTCHA: Final = ("https://www.google.com/recaptcha/", "https://www.gstatic.com/recaptcha/")
# Found in the first real cloud bootstrap (2026-11-18): Firebase's Google sign-in popup loads
# Google's API loader, and reCAPTCHA v2 posts a follow-up check to its own endpoint.
_GOOGLE_SIGN_IN_SCRIPTS: Final = ("https://apis.google.com",)
_RECAPTCHA_CONNECT: Final = ("https://www.google.com/recaptcha/",)


def build_csp(settings: Settings) -> str:
    connect = ["'self'", *_GOOGLE_CONNECT, *_RECAPTCHA_CONNECT]
    frames = ["https://www.google.com/recaptcha/", "https://recaptcha.google.com/recaptcha/"]
    if settings.admin_firebase_auth_domain:
        frames.append(f"https://{settings.admin_firebase_auth_domain}")
    if settings.admin_firebase_emulator_url:
        connect.append(settings.admin_firebase_emulator_url)
        frames.append(settings.admin_firebase_emulator_url)
    directives = [
        "default-src 'none'",
        f"script-src 'self' {' '.join((*_RECAPTCHA, *_GOOGLE_SIGN_IN_SCRIPTS))}",
        "style-src 'self'",
        "img-src 'self' data:",
        "font-src 'self'",
        f"connect-src {' '.join(connect)}",
        f"frame-src {' '.join(frames)}",
        "form-action 'self'",
        "frame-ancestors 'none'",
        "base-uri 'none'",
        "object-src 'none'",
        "manifest-src 'self'",
    ]
    return "; ".join(directives)


def security_headers(settings: Settings) -> dict[str, str]:
    return {
        "Content-Security-Policy": build_csp(settings),
        "X-Frame-Options": "DENY",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": (
            "camera=(), microphone=(), geolocation=(), payment=(), usb=(), "
            "interest-cohort=(), browsing-topics=()"
        ),
        "Cross-Origin-Opener-Policy": "same-origin-allow-popups",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Strict-Transport-Security": "max-age=63072000; includeSubDomains",
    }


def _error(code: ErrorCode) -> Response:
    return error_response(status_code=status_for(code), code=code, message=default_message(code))


def _own_origin(scope: Scope, headers: Headers) -> str | None:
    host = headers.get("host")
    if not host:
        return None
    scheme = scope.get("scheme", "https")
    return f"{scheme}://{host}"


class AdminSecurityMiddleware:
    """Adds the security headers and refuses cross-site state-changing requests."""

    def __init__(self, app: ASGIApp, *, settings: Settings) -> None:
        self.app = app
        self._headers = security_headers(settings)
        self._allowed = frozenset(settings.admin_allowed_origins)

    def _cross_site(self, scope: Scope) -> bool:
        if scope.get("method", "").encode() not in _UNSAFE:
            return False
        headers = Headers(scope=scope)
        if headers.get("sec-fetch-site", "").lower() == "cross-site":
            return True
        origin = headers.get("origin")
        if origin is None:
            return False  # not a browser cross-origin request; the CSRF token still applies
        return origin not in self._allowed and origin != _own_origin(scope, headers)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        api = path.startswith("/v1/") or path.startswith("/health/")

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in self._headers.items():
                    headers[name] = value
                if api:
                    headers["Cache-Control"] = "no-store"
            await send(message)

        if self._cross_site(scope):
            response = _error(ErrorCode.CSRF_FAILED)
            await response(scope, receive, send_with_headers)
            return
        await self.app(scope, receive, send_with_headers)


class AdminWebApp:
    """Serves the built admin web from one directory: real files as themselves, anything else
    (client-side routes) as ``index.html``. Paths are resolved and confined to the directory."""

    def __init__(self, directory: str) -> None:
        self._root = Path(directory).resolve()

    def _resolve(self, path: str) -> Path | None:
        relative = path.lstrip("/")
        candidate = (self._root / relative).resolve() if relative else self._root / "index.html"
        if not candidate.is_relative_to(self._root):
            return None
        if candidate.is_file():
            return candidate
        index = self._root / "index.html"
        return index if index.is_file() else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") not in {"GET", "HEAD"}:
            response: Response = _error(ErrorCode.NOT_FOUND)
            await response(scope, receive, send)
            return
        target = self._resolve(scope.get("path", "/"))
        if target is None:
            response = _error(ErrorCode.NOT_FOUND)
        else:
            media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            cache = "no-cache" if target.name == "index.html" else "public, max-age=31536000"
            response = FileResponse(target, media_type=media_type, headers={"Cache-Control": cache})
        await response(scope, receive, send)
