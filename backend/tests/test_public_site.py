"""The public customer website (owner D-131 as amended by D-133): its pages and its
``/v1/web/auth/*`` routes exist only when enabled (one switch for the whole feature), a
strict CSP that allows only Firebase Phone Authentication's origins, the required content and
responsive layout, Firebase's official web SDK for the SMS code, and nothing secret, admin-related
or MSG91 in what the browser receives."""

from __future__ import annotations

import re
from importlib import resources

import pytest
from fastapi import FastAPI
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


# The website's API: every route, with a well-formed body for the ones that take one.
WEB_AUTH_ROUTES: dict[tuple[str, str], dict[str, object] | None] = {
    ("GET", "/v1/web/auth/config"): None,
    ("POST", "/v1/web/auth/register/verify-phone"): {"firebase_id_token": "x.y.z"},
    ("POST", "/v1/web/auth/referral-preview"): {
        "signup_ticket": "sut_example",
        "referral_code": "REF-ABCDEFGHJKMN",
    },
    ("POST", "/v1/web/auth/register"): {
        "signup_ticket": "sut_example",
        "username": "newcustomer",
        "password": "Plum7harbour!Kite",
        "password_confirmation": "Plum7harbour!Kite",
        "referral_confirmation": None,
    },
    ("POST", "/v1/web/auth/phone-check"): {"phone": "+919876543210"},
    ("POST", "/v1/web/auth/sign-in"): {
        "firebase_id_token": "x.y.z",
        "password": "Plum7harbour!Kite",
    },
    ("POST", "/v1/web/auth/password/recover"): {
        "firebase_id_token": "x.y.z",
        "password": "Plum7harbour!Kite",
        "password_confirmation": "Plum7harbour!Kite",
    },
}
WEB_PAGES = ("/", "/r/REF-ABCDEFGHJKMN", "/site/site.js", "/site/site.css", "/site/app-icon.png")


def _website_routes(app: FastAPI) -> set[tuple[str, str]]:
    """The website operations the app really serves, read from its own route table."""
    return {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        if path.startswith("/v1/web/")
        for method in operations
    }


def _assert_the_website_is_absent(app: FastAPI) -> None:
    assert _website_routes(app) == set()
    with TestClient(app) as client:
        for (method, path), body in WEB_AUTH_ROUTES.items():
            # Not registered at all: 404 like any unknown path, never 401, 422 or 200.
            response = client.request(method, path, json=body)
            assert response.status_code == 404, (method, path)
            assert response.json()["success"] is False
        for path in WEB_PAGES:
            assert client.get(path).status_code == 404, path
        # The app's own sign-in is still registered.
        assert "/v1/auth/start" in app.openapi()["paths"]
        assert client.post("/v1/auth/start", json={}).status_code != 404


@pytest.mark.parametrize(
    "settings",
    [
        {},  # unset: the default
        {"public_site_enabled": False},
        # The Firebase values alone never switch the website on.
        {"public_site_enabled": False, **FIREBASE_WEB},
        FIREBASE_WEB,
    ],
    ids=["unset", "false", "false-with-firebase-config", "unset-with-firebase-config"],
)
def test_the_whole_website_is_unavailable_unless_enabled(settings: dict[str, object]) -> None:
    _assert_the_website_is_absent(create_api_app(make_settings(**settings)))


@pytest.mark.parametrize("value", [None, "false", "0"])
def test_the_environment_flag_unset_or_false_keeps_the_website_off(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv("STRADING_PUBLIC_SITE_ENABLED", raising=False)
    else:
        monkeypatch.setenv("STRADING_PUBLIC_SITE_ENABLED", value)
    settings = make_settings()
    assert settings.public_site_enabled is False
    _assert_the_website_is_absent(create_api_app(settings))


def test_the_environment_flag_true_registers_exactly_the_website_routes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STRADING_PUBLIC_SITE_ENABLED", "true")
    app = create_api_app(make_settings(**FIREBASE_WEB))
    assert _website_routes(app) == set(WEB_AUTH_ROUTES)
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/v1/web/auth/config").status_code == 200
        # Every route is registered. (This app has no database, so the POSTs can't succeed
        # here; their behaviour is proved against PostgreSQL in test_customer_web_auth.py.)
        for (method, path), body in WEB_AUTH_ROUTES.items():
            assert client.request(method, path, json=body).status_code != 404, path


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
            assert page.headers["referrer-policy"] == "strict-origin"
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
    # C-017 (owner, 2026-11-15): no "Earn up to ₹10,000/day" headline; cautious wording only.
    assert "Earn up to" not in html
    assert "/day" not in html
    assert 'id="earnings-disclaimer"' in html
    assert "Some sellers may earn up to ₹10,000 in a day through successful sales." in html
    assert "are not guaranteed" in html
    for promise in ("guaranteed income", "guaranteed profit", "assured", "investment returns"):
        assert promise not in html.lower(), promise
    assert 'src="/site/app-icon.png"' in html
    assert "Join Our Community" in html
    assert html.count("t.me/") == 1  # only the owner's Telegram link (Q-075)
    assert "telegram.me" not in html.lower()
    assert 'id="reg-password"' in html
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
        "rec-phone",
        "rec-code",
        "rec-password",
        "rec-password2",
        "rec-submit",
    ):
        assert f'id="{field}"' in html
    assert html.count('data-toggle="') == 5  # independent show/hide on every password field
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
    assert '"/v1/web/auth/password/recover"' in js
    # D-143: the browser sends a phone number to exactly one route, the account check that
    # runs before a sign-in or recovery code is sent. Every other route gets only the token.
    with_phone = re.findall(r'api\("(/v1/web/auth/[^"]+)",\s*\{[^}]*phone:', js)
    assert with_phone == ["/v1/web/auth/phone-check"]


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


def test_referrers_carry_only_the_site_origin_never_a_path() -> None:
    """The browser API key is restricted to the site's origin, so the page must send its origin
    to Google; it must never send the path (a referral code) or a query. ``strict-origin`` does
    exactly that, and also sends nothing over a downgrade to plain HTTP. The header and the HTML
    meta tag must agree, so neither can loosen the other."""
    allowed = "strict-origin"
    loose = {"unsafe-url", "no-referrer-when-downgrade", "origin-when-cross-origin", "same-origin"}
    with _client(**FIREBASE_WEB) as client:
        for path in ("/", "/r/REF-ABCDEFGHJKMN", "/site/site.js", "/site/missing.js"):
            policy = client.get(path).headers["referrer-policy"]
            assert policy == allowed, path
    metas = re.findall(r'<meta\s+name="referrer"\s+content="([^"]+)"', _file("index.html"))
    assert metas == [allowed]
    assert not loose & {allowed, *metas}
    # The script never sets a looser policy or a referrer of its own.
    script = _file("site.js")
    assert "referrerPolicy" not in script
    assert "referrer:" not in script


def test_the_served_files_contain_no_credential_or_internal_detail() -> None:
    """Everything the browser downloads is public. It must hold no key, token, password, private
    key, service account, internal address or admin route; the Firebase web configuration
    reaches the page only at run time, from the config endpoint."""
    patterns = {
        "google api key": r"AIza[0-9A-Za-z_-]{30,}",
        "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
        "service account": r"[a-z0-9-]+@[a-z0-9-]+\.iam\.gserviceaccount\.com",
        "bearer token": r"(?i)bearer\s+[A-Za-z0-9._-]{20,}",
        "jwt": r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.",
        "database url": r"(?i)postgres(ql)?(\+\w+)?://",
        "cloud run host": r"[a-z0-9-]+\.run\.app",
        "private address": (
            r"\b(10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+)\b"
        ),
        "admin route": r"/v1/admin",
        "web app id": r"\d+:\d+:web:[0-9a-f]{6,}",
    }
    for name in ("index.html", "site.js", "site.css"):
        text = _file(name)
        for label, pattern in patterns.items():
            assert not re.search(pattern, text), (name, label)
    # The only server data the page reads: the public config and the website routes.
    assert set(re.findall(r'"(/v1/[a-z/-]+)"', _file("site.js"))) <= {
        "/v1/web/auth/config",
        "/v1/web/auth/register/verify-phone",
        "/v1/web/auth/referral-preview",
        "/v1/web/auth/register",
        "/v1/web/auth/phone-check",
        "/v1/web/auth/sign-in",
        "/v1/web/auth/password/recover",
    }


def test_the_telegram_button_opens_the_owners_community_link() -> None:
    """Q-075 (owner, 2026-11-23): the Telegram button opens exactly the owner's community link in
    a new tab, without passing the page (or an invite code in /r/<code>) to Telegram."""
    html = _file("index.html")
    js = _file("site.js")
    section = html[
        html.index('<section class="telegram"') : html.index(
            "</section>", html.index('<section class="telegram"')
        )
    ]
    assert (
        '<a class="tg-button" id="tg-button" href="https://t.me/+ECFGOe8BAiBiY2M1" '
        'target="_blank" rel="noopener noreferrer"'
    ) in section
    assert section.count("href=") == 1
    assert "disabled" not in section
    assert "onclick" not in section.lower()
    assert "soon" not in section.lower()
    assert "available soon" not in html.lower()
    assert "tg-button" not in js  # plain link; no script handler
    assert "telegram" not in js.lower()
    css = _file("site.css")
    tg_rule = css[css.index(".tg-button {") : css.index("}", css.index(".tg-button {"))]
    assert "pointer-events: none" not in tg_rule
    assert "cursor: pointer" in tg_rule


def test_the_website_explains_the_username_rule_before_sending() -> None:
    """Owner report (2026-11-25): a username with a space or a leading number came back as the
    generic "The request is invalid." The page now checks the D-043 rule first and says what to
    change; the server still checks it."""
    from strading.db.models.identity import USERNAME_PATTERN  # noqa: PLC0415

    html = _file("index.html")
    js = _file("site.js")
    assert 'id="reg-username-hint"' in html
    assert "no spaces" in html
    assert 'aria-describedby="reg-username-hint"' in html
    # The page uses exactly the server's pattern.
    assert f"const USERNAME_RULE = /{USERNAME_PATTERN}/;" in js
    assert "can't have spaces" in js
    assert "must start with an English letter" in js
    # A server-side refusal of the username field shows the rule, not the generic text.
    assert 'detail.loc === "body.username"' in js
    assert "usernameProblem(" in js
