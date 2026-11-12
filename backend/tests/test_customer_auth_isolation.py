"""Customer website changes can never affect Super Admin authentication, and no MSG91
integration remains (owner D-133).

* No staff or admin-API module imports the customer website package, and the customer package
  imports nothing from the staff sign-in.
* The admin API's routes, OpenAPI document and sign-in configuration are identical whatever the
  customer website settings.
* The Super Admin phone step still takes only a Firebase ID token.
* No source file, setting or route refers to MSG91.
"""

from __future__ import annotations

import ast
from pathlib import Path

from fastapi.testclient import TestClient

from strading.admin_api.main import create_admin_api_app
from strading.api.main import create_api_app
from strading.core.config import Settings
from tests.conftest import make_settings

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "strading"
CUSTOMER_PACKAGES = ("strading.customer_auth", "strading.api.routes.customer_auth")


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
        elif isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return names


def test_staff_and_admin_code_never_import_customer_credentials() -> None:
    checked = 0
    for package in ("staff", "admin_api"):
        for path in (SRC / package).rglob("*.py"):
            checked += 1
            leaked = {n for n in _imports(path) if n.startswith(CUSTOMER_PACKAGES)}
            assert not leaked, (path, leaked)
    assert checked > 20  # the scan really ran


def test_customer_credentials_never_import_the_staff_sign_in() -> None:
    for path in (SRC / "customer_auth").rglob("*.py"):
        leaked = {
            n for n in _imports(path) if n.startswith(("strading.staff", "strading.admin_api"))
        }
        assert not leaked, (path, leaked)


def _admin(**customer: object) -> dict[str, object]:
    app = create_admin_api_app(make_settings(service_name="admin-api", **customer))
    with TestClient(app) as client:
        config = client.get("/v1/admin/auth/config")
    return {
        "routes": sorted(
            (getattr(r, "path", ""), tuple(sorted(getattr(r, "methods", None) or ())))
            for r in app.routes
        ),
        "openapi": app.openapi(),
        "config_status": config.status_code,
        "config": config.json().get("data"),
    }


def test_the_admin_api_is_identical_whatever_the_website_settings() -> None:
    baseline = _admin()
    with_site = _admin(
        public_site_enabled=True,
        public_site_firebase_api_key="AIzaTestOnlyNotAKey123",
        public_site_firebase_auth_domain="demo-strading.firebaseapp.com",
        web_phone_token_max_age_seconds=60,
    )
    assert baseline == with_site


def test_the_super_admin_phone_step_accepts_only_a_firebase_token() -> None:
    schema = create_admin_api_app(make_settings(service_name="admin-api")).openapi()
    body = schema["paths"]["/v1/admin/auth/flow/phone"]["post"]["requestBody"]["content"]
    ref = body["application/json"]["schema"]["$ref"].rsplit("/", 1)[-1]
    model = schema["components"]["schemas"][ref]
    assert "firebase_id_token" in model["properties"]
    assert not {"code", "challenge_id", "password", "otp"} & set(model["properties"])
    assert model.get("additionalProperties") is False


def test_no_msg91_integration_remains() -> None:
    for folder in (SRC, ROOT / "migrations"):
        for path in folder.rglob("*"):
            if path.is_file() and path.suffix in {".py", ".js", ".html", ".css", ".txt"}:
                assert "msg91" not in path.read_text(encoding="utf-8").lower(), path
    assert not [name for name in Settings.model_fields if "msg91" in name or "sms_provider" in name]
    app = create_api_app(make_settings(public_site_enabled=True))
    assert not [path for path in app.openapi()["paths"] if "msg91" in path.lower()]
