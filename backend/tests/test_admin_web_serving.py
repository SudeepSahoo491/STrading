"""The admin API serving the built admin web from its own origin (D-013; SECURITY_MODEL §10):
the strict CSP and the other security headers on every page, client-side routes answered with
``index.html``, files confined to the build directory, and cross-site writes refused before any
handler runs."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from strading.admin_api.main import create_admin_api_app
from strading.admin_api.security import build_csp
from tests.conftest import make_settings

INDEX = (
    '<!doctype html><html><head><script type="module" src="/assets/app.js"></script></head>'
    '<body><div id="root"></div></body></html>'
)


@pytest.fixture
def web(tmp_path: Path) -> TestClient:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(INDEX, encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('admin')", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("outside the build", encoding="utf-8")
    app = create_admin_api_app(
        make_settings(service_name="admin-api", admin_web_dist_dir=str(dist))
    )
    return TestClient(app, base_url="https://admin.test", raise_server_exceptions=False)


def test_pages_carry_the_strict_security_headers(web: TestClient) -> None:
    response = web.get("/")
    assert response.status_code == 200
    assert 'id="root"' in response.text
    csp = response.headers["content-security-policy"]
    assert "script-src 'self'" in csp
    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp
    assert "frame-ancestors 'none'" in csp
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "max-age" in response.headers["strict-transport-security"]


def test_client_routes_fall_back_to_the_app_and_files_are_served(web: TestClient) -> None:
    deep = web.get("/users/USR-AAAAAAAAAAAA")
    assert deep.status_code == 200
    assert 'id="root"' in deep.text
    script = web.get("/assets/app.js")
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]


def test_nothing_outside_the_build_directory_is_served(web: TestClient) -> None:
    for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt"):
        response = web.get(path)
        assert "outside the build" not in response.text, path


def test_the_api_is_not_shadowed_and_writes_to_the_web_are_refused(web: TestClient) -> None:
    api = web.get("/v1/admin/auth/session")
    assert api.status_code in {401, 503}
    assert api.headers["cache-control"] == "no-store"
    assert web.post("/anything").status_code == 404


def test_cross_site_writes_are_refused_before_any_handler(web: TestClient) -> None:
    response = web.post(
        "/v1/admin/auth/login",
        json={"username": "x", "password": "y"},
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CSRF_FAILED"
    assert "x-request-id" in response.headers


def test_the_csp_allows_only_the_identity_providers_it_needs() -> None:
    csp = build_csp(make_settings(admin_firebase_auth_domain="demo-strading.firebaseapp.com"))
    assert "https://demo-strading.firebaseapp.com" in csp
    assert "connect-src 'self' https://identitytoolkit.googleapis.com" in csp
    # Real Google sign-in and reCAPTCHA in the cloud (2026-11-18): the popup's API loader and
    # reCAPTCHA's follow-up check; still no wildcard, no inline script, no other origin.
    script_src = next(d for d in csp.split("; ") if d.startswith("script-src "))
    assert script_src.split()[1:] == [
        "'self'",
        "https://www.google.com/recaptcha/",
        "https://www.gstatic.com/recaptcha/",
        "https://apis.google.com",
    ]
    assert "https://www.google.com/recaptcha/" in next(
        d for d in csp.split("; ") if d.startswith("connect-src ")
    )
    assert "'unsafe-inline'" not in csp
    assert "*" not in csp
    local = build_csp(make_settings(admin_firebase_emulator_url="http://127.0.0.1:9099"))
    assert "http://127.0.0.1:9099" in local
