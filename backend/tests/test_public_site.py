"""The public customer website (owner D-131 as amended by D-133): served only when enabled, a
strict CSP that allows only Firebase Phone Authentication's origins, the required content and
responsive layout, Firebase's official web SDK for the SMS code, and nothing secret, admin-related
or MSG91 in what the browser receives."""

from __future__ import annotations

import re
from importlib import resources

from fastapi.testclient import TestClient

from strading.api.main import create_api_app
from strading.api.routes.public_site import FIREBASE_SDK
from tests.conftest import make_settings

FIREBASE_WEB = {
    "public_site_firebase_api_key": "AIzaTestOnlyNotAKey123",
    "public_site_firebase_auth_domain": "demo-strading.firebaseapp.com",
    "public_site_firebase_app_id": "1:123456789:web:abc123",
}


def _client(**settings: object) -> TestClient:
    return TestClient(create_api_app(make_settings(public_site_enabled=True, **settings)))


def _file(name: str) -> str:
    return resources.files("strading.public_site").joinpath(name).read_text(encoding="utf-8")


def test_the_site_is_off_by_default() -> None:
    with TestClient(create_api_app(make_settings())) as client:
        assert client.get("/").status_code == 404
        assert client.get("/site/site.js").status_code == 404


def test_the_page_and_referral_links_are_served_with_a_strict_policy() -> None:
    with _client(**FIREBASE_WEB) as client:
        for path in ("/", "/r/REF-ABCDEFGHJKMN"):
            page = client.get(path)
            assert page.status_code == 200
            assert page.headers["content-type"].startswith("text/html")
            csp = page.headers["content-security-policy"]
            assert "unsafe-inline" not in csp
            assert "unsafe-eval" not in csp
            assert "frame-ancestors 'none'" in csp
            # Only what Firebase Phone Authentication needs, pinned to one SDK version.
            assert f"script-src 'self' {FIREBASE_SDK}" in csp
            assert FIREBASE_SDK == "https://www.gstatic.com/firebasejs/12.19.0/"
            assert "https://www.google.com/recaptcha/" in csp
            assert "https://demo-strading.firebaseapp.com" in csp
            assert "https://identitytoolkit.googleapis.com" in csp
            assert "msg91" not in csp.lower()
            assert page.headers["referrer-policy"] == "no-referrer"
            assert page.headers["x-frame-options"] == "DENY"
        for name, kind in (
            ("site.css", "text/css"),
            ("site.js", "text/javascript"),
            ("app-icon.png", "image/png"),
        ):
            asset = client.get(f"/site/{name}")
            assert asset.status_code == 200
            assert asset.headers["content-type"].startswith(kind)
        # Only the allowlisted files: never a path from the request.
        for path in ("/site/index.html", "/site/..%2F__init__.py", "/site/../api/main.py"):
            assert client.get(path).status_code == 404


def test_the_config_endpoint_gives_only_public_firebase_identifiers() -> None:
    with _client(**FIREBASE_WEB) as client:
        data = client.get("/v1/web/auth/config").json()["data"]
    assert data["firebase"] == {
        "api_key": "AIzaTestOnlyNotAKey123",
        "auth_domain": "demo-strading.firebaseapp.com",
        "project_id": "demo-strading",  # the existing project of the app
        "app_id": "1:123456789:web:abc123",
    }
    with _client() as client:
        assert client.get("/v1/web/auth/config").json()["data"]["firebase"] is None


def test_the_page_has_the_required_content() -> None:
    html = _file("index.html")
    assert "Earn up to ₹10,000/day" in html
    assert 'id="earnings-disclaimer"' in html
    assert "never guaranteed" in html
    assert 'src="/site/app-icon.png"' in html
    assert "Join Our Community" in html
    assert "t.me/" not in html  # no invented Telegram link
    assert 'id="tab-register"' in html
    assert 'id="tab-login"' in html
    for field in (
        "reg-phone",
        "reg-code",
        "reg-password",
        "reg-password2",
        "referral-code",
        "login-phone",
        "login-code",
        "login-password",
        "login-submit",
        "forgot-open",
        "recaptcha-container",
    ):
        assert f'id="{field}"' in html
    assert html.count('data-toggle="') == 3  # independent show/hide on every password field
    assert "<script>" not in html  # nothing inline (CSP)
    assert "style=" not in html
    assert '<script type="module" src="/site/site.js">' in html
    # The referral code is shown, never an input the customer can edit.
    assert '<input id="referral' not in html.replace('id="referral-confirm"', "")


def test_the_layout_is_responsive() -> None:
    html = _file("index.html")
    css = _file("site.css")
    assert 'name="viewport" content="width=device-width, initial-scale=1' in html
    assert "@media (max-width: 360px)" in css  # small phones: stacked code row
    assert "@media (min-width: 900px)" in css  # desktop
    assert "max-width: 480px" in css  # a readable column, never wider than the screen
    assert "overflow-x: hidden" in css
    assert "prefers-reduced-motion" in css


def test_the_website_uses_firebase_phone_authentication_only() -> None:
    js = _file("site.js")
    for call in (
        "RecaptchaVerifier",
        "signInWithPhoneNumber",
        ".confirm(",
        "getIdToken",
        "signOut",
    ):
        assert call in js, call
    assert f'const SDK = "{FIREBASE_SDK}";' in js
    assert "inMemoryPersistence" in js  # no Firebase session kept in the browser
    assert '"/v1/web/auth/register/verify-phone"' in js
    assert '"/v1/web/auth/sign-in"' in js
    # The browser never sends a phone number of its own to this server.
    assert not re.search(r'api\("/v1/web/auth/[^"]+",\s*\{[^}]*phone:', js)


def test_the_browser_never_receives_a_secret_or_an_admin_surface() -> None:
    combined = "\n".join(_file(name) for name in ("index.html", "site.js", "site.css")).lower()
    for forbidden in ("msg91", "authkey", "/v1/admin", "superadmin", "super-admin", ".apk"):
        assert forbidden not in combined, forbidden


def test_the_site_is_never_served_by_the_admin_api() -> None:
    from strading.admin_api.main import create_admin_api_app  # noqa: PLC0415

    admin = create_admin_api_app(make_settings(service_name="admin-api", public_site_enabled=True))
    paths = {getattr(route, "path", "") for route in admin.routes}
    assert "/r/{code}" not in paths
    assert "/site/{name}" not in paths
    assert not any(path.startswith("/v1/web") for path in paths)
