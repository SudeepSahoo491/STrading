"""The branded customer website on Firebase Hosting (owner 2026-11-22): CORS for the website's
own routes from the configured origins only, and the published static copy."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from strading.api.main import create_api_app
from strading.core.config import Settings
from strading.tools import hosting_site
from tests.conftest import make_settings

BRANDED = "https://staging.firsttracker.in"
API = "https://api-1059947366395.asia-south1.run.app"


def _client() -> TestClient:
    return TestClient(
        create_api_app(make_settings(public_site_enabled=True, public_site_cors_origins=[BRANDED]))
    )


def test_a_preflight_from_the_branded_website_is_answered_without_credentials() -> None:
    with _client() as client:
        response = client.options(
            "/v1/web/auth/phone-check",
            headers={
                "Origin": BRANDED,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
    assert response.status_code == 204
    assert response.headers["access-control-allow-origin"] == BRANDED
    assert "POST" in response.headers["access-control-allow-methods"]
    assert "access-control-allow-credentials" not in response.headers


def test_a_website_response_names_the_branded_origin_only() -> None:
    with _client() as client:
        allowed = client.get("/v1/web/auth/config", headers={"Origin": BRANDED})
        other = client.get("/v1/web/auth/config", headers={"Origin": "https://evil.example"})
    assert allowed.headers["access-control-allow-origin"] == BRANDED
    assert "Origin" in allowed.headers["vary"]
    assert "access-control-allow-origin" not in other.headers


def test_other_routes_never_get_cors() -> None:
    with _client() as client:
        app_route = client.get("/v1/config/public", headers={"Origin": BRANDED})
        preflight = client.options(
            "/v1/auth/start",
            headers={"Origin": BRANDED, "Access-Control-Request-Method": "POST"},
        )
    assert "access-control-allow-origin" not in app_route.headers
    assert "access-control-allow-origin" not in preflight.headers


def test_website_origins_must_be_plain_https_origins_in_the_cloud() -> None:
    with pytest.raises(ValidationError, match="must list plain origins"):
        make_settings(public_site_cors_origins=["https://staging.firsttracker.in/path"])
    with pytest.raises(ValidationError, match="website origin must use HTTPS"):
        Settings(
            env="staging",
            database_url="postgresql+asyncpg://nobody@127.0.0.1:1/none",  # type: ignore[arg-type]
            trusted_proxy_hops=1,
            public_site_cors_origins=["http://staging.firsttracker.in"],
        )
    staging = Settings(
        env="staging",
        database_url="postgresql+asyncpg://nobody@127.0.0.1:1/none",  # type: ignore[arg-type]
        trusted_proxy_hops=1,
        public_site_cors_origins=[BRANDED],
    )
    assert staging.public_site_cors_origins == [BRANDED]


def test_the_published_page_names_the_api_and_keeps_the_security_headers() -> None:
    published = hosting_site.files(API)
    page = published["/index.html"].decode("utf-8")
    assert f'<meta name="strading-api" content="{API}">' in page
    assert set(published) == {
        "/index.html",
        "/site/site.css",
        "/site/site.js",
        "/site/app-icon.png",
    }
    config = hosting_site.config(API, "strading-staging-uniqueid.firebaseapp.com")
    headers = config["headers"][0]["headers"]
    assert f"connect-src 'self' {API} " in headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert headers["Strict-Transport-Security"].startswith("max-age=")
    assert config["rewrites"] == [{"glob": "/r/**", "path": "/index.html"}]  # invite links


def test_the_api_served_page_still_calls_its_own_server() -> None:
    from importlib import resources  # noqa: PLC0415

    page = resources.files("strading.public_site").joinpath("index.html").read_text("utf-8")
    assert '<meta name="strading-api" content="">' in page
    script = resources.files("strading.public_site").joinpath("site.js").read_text("utf-8")
    assert "fetch(API_BASE + path" in script
    assert r"/^https:\/\/[a-z0-9.-]+$/" in script  # only a plain https origin is ever used


def test_the_publisher_calls_only_firebase_hosting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(hosting_site.TOKEN_ENV, "test-token")
    for url in (
        "http://firebasehosting.googleapis.com/v1beta1/x",
        "https://evil.example/x",
        "https://firebasehosting.googleapis.com:8443/x",
    ):
        with pytest.raises(SystemExit, match="Refusing"):
            hosting_site._call("GET", url, "t", "p")
    monkeypatch.delenv(hosting_site.TOKEN_ENV)
    with pytest.raises(SystemExit, match="STRADING_HOSTING_TOKEN"):
        hosting_site._token()
