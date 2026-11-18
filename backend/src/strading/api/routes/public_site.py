"""The public customer website (firsttracker.in, owner D-131 as amended by D-133), served by the
consumer API.

``/`` and ``/r/<referral code>`` return the same page; ``/site/<file>`` serves its few static
files from the package. Only an explicit allowlist of files is served, never a path from the
request. Every response carries a strict Content-Security-Policy:

* no inline script or style, no ``eval``, no framing of the page, no other origin, except
* what Google/Firebase Phone Authentication needs: the pinned Firebase JS SDK from Google's
  CDN, reCAPTCHA (scripts and its frame), the project's auth domain frame and Google's
  identity endpoints (the same origins the admin web already allows for its phone sign-in).

``Referrer-Policy: strict-origin`` sends Google only the site's origin, never the path, so a
referral code in the address never leaks, while the browser API key's website restriction
(which checks the origin) still works. Customer only: there is no admin page here, and the
Super Admin app and APK are never served. Off unless ``STRADING_PUBLIC_SITE_ENABLED`` is true.
"""

from __future__ import annotations

from functools import lru_cache
from importlib import resources
from typing import Final

from fastapi import APIRouter, Request
from starlette.responses import Response

from strading.core.config import Settings

router = APIRouter(include_in_schema=False)

FIREBASE_SDK: Final = "https://www.gstatic.com/firebasejs/12.19.0/"
_FILES: Final[dict[str, str]] = {
    "site.css": "text/css; charset=utf-8",
    "site.js": "text/javascript; charset=utf-8",
    "app-icon.png": "image/png",
}
_GOOGLE_CONNECT: Final = (
    "https://identitytoolkit.googleapis.com",
    "https://securetoken.googleapis.com",
    "https://www.googleapis.com",
)
_RECAPTCHA_SCRIPTS: Final = (
    "https://www.google.com/recaptcha/",
    "https://www.gstatic.com/recaptcha/",
)
# reCAPTCHA v2 posts a follow-up check to its own endpoint (seen in the 2026-11-18 cloud run).
_RECAPTCHA_CONNECT: Final = ("https://www.google.com/recaptcha/",)
_RECAPTCHA_FRAMES: Final = (
    "https://www.google.com/recaptcha/",
    "https://recaptcha.google.com/recaptcha/",
)


def build_csp(settings: Settings) -> str:
    frames = list(_RECAPTCHA_FRAMES)
    if settings.public_site_firebase_auth_domain:
        frames.append(f"https://{settings.public_site_firebase_auth_domain}")
    directives = [
        "default-src 'none'",
        f"script-src 'self' {FIREBASE_SDK} {' '.join(_RECAPTCHA_SCRIPTS)}",
        "style-src 'self'",
        "img-src 'self'",
        f"connect-src 'self' {' '.join((*_GOOGLE_CONNECT, *_RECAPTCHA_CONNECT))}",
        f"frame-src {' '.join(frames)}",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
        "object-src 'none'",
        "manifest-src 'none'",
    ]
    return "; ".join(directives)


def _headers(settings: Settings) -> dict[str, str]:
    return {
        "Content-Security-Policy": build_csp(settings),
        "X-Content-Type-Options": "nosniff",
        # Origin only, never the path; also what the browser key's referrer restriction needs.
        "Referrer-Policy": "strict-origin",
        "X-Frame-Options": "DENY",
        # HTTPS only, remembered for two years (Phase 13 DAST finding).
        "Strict-Transport-Security": "max-age=63072000; includeSubDomains",
        # reCAPTCHA may open its challenge in a popup.
        "Cross-Origin-Opener-Policy": "same-origin-allow-popups",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    }


@lru_cache(maxsize=8)
def _read(name: str) -> bytes:
    return resources.files("strading.public_site").joinpath(name).read_bytes()


def _page(request: Request) -> Response:
    return Response(
        _read("index.html"),
        media_type="text/html; charset=utf-8",
        headers={**_headers(request.app.state.settings), "Cache-Control": "no-cache"},
    )


@router.get("/")
async def home(request: Request) -> Response:
    return _page(request)


@router.get("/r/{code}")
async def referral(code: str, request: Request) -> Response:
    """The referrer's link. The page shows the code (not editable); the server validates it
    only after the phone is verified (D-069), so nothing here trusts it."""
    del code  # the page reads the code from its own address
    return _page(request)


@router.get("/site/{name}")
async def asset(name: str, request: Request) -> Response:
    headers = _headers(request.app.state.settings)
    media_type = _FILES.get(name)
    if media_type is None:
        return Response(status_code=404, headers=headers)
    return Response(
        _read(name),
        media_type=media_type,
        headers={**headers, "Cache-Control": "public, max-age=3600"},
    )
