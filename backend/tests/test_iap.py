"""IAP in front of the admin API (D-127 item 4; F2, F3): the assertion check and the gate."""

from __future__ import annotations

import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from pydantic import SecretStr
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from strading.core.config import Settings
from strading.staff.iap import (
    IAP_HEADER,
    IapMiddleware,
    IapTokenError,
    IapVerifier,
    iap_identity,
)
from strading.staff.services import build_staff_services

AUDIENCE = "/projects/14537563512/locations/asia-south1/services/admin-api"
KEY = ec.generate_private_key(ec.SECP256R1())
OTHER_KEY = ec.generate_private_key(ec.SECP256R1())


pytestmark = pytest.mark.anyio


def assertion(*, key: Any = KEY, alg: str = "ES256", **overrides: Any) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": "https://cloud.google.com/iap",
        "aud": AUDIENCE,
        "sub": "accounts.google.com:1234567890",
        "email": "Owner@Gmail.com",
        "iat": now,
        "exp": now + 600,
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm=alg)


def verifier() -> IapVerifier:
    return IapVerifier(audience=AUDIENCE, key_resolver=lambda _token: KEY.public_key())


async def test_a_valid_assertion_gives_the_google_account() -> None:
    identity = await verifier().verify(assertion())
    assert identity.subject == "1234567890"
    assert identity.email == "owner@gmail.com"


@pytest.mark.parametrize(
    "token",
    [
        None,
        "",
        "not.a.jwt",
        "x" * 5000,
        assertion(key=OTHER_KEY),  # forged: another key
        assertion(aud="/projects/1/global/backendServices/2"),  # another IAP resource
        assertion(iss="https://accounts.google.com"),
        assertion(exp=int(time.time()) - 120, iat=int(time.time()) - 900),  # expired
        assertion(exp=None),
        assertion(sub="1234567890"),  # not a Google account subject
        assertion(sub="accounts.google.com:"),
        assertion(email=None),
        jwt.encode({"aud": AUDIENCE}, "secret-not-real-0123456789abcdef", algorithm="HS256"),
    ],
    ids=[
        "none",
        "empty",
        "garbage",
        "oversized",
        "forged",
        "other-audience",
        "other-issuer",
        "expired",
        "no-expiry",
        "bare-subject",
        "empty-subject",
        "no-email",
        "hs256",
    ],
)
async def test_bad_assertions_are_refused(token: str | None) -> None:
    with pytest.raises(IapTokenError):
        await verifier().verify(token)


def _app(*, required: bool, verifier_: IapVerifier | None) -> Starlette:
    async def whoami(request: Request) -> JSONResponse:
        identity = iap_identity(request.scope)
        return JSONResponse({"subject": identity.subject if identity else None})

    app = Starlette(
        routes=[Route("/v1/admin/x", whoami), Route("/health/live", whoami)],
    )
    return IapMiddleware(app, required=required, verifier=verifier_)  # type: ignore[return-value]


def test_gate_refuses_requests_without_a_valid_assertion() -> None:
    client = TestClient(_app(required=True, verifier_=verifier()))
    missing = client.get("/v1/admin/x")
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "UNAUTHENTICATED"
    assert (
        client.get("/v1/admin/x", headers={IAP_HEADER: assertion(key=OTHER_KEY)}).status_code == 401
    )
    ok = client.get("/v1/admin/x", headers={IAP_HEADER: assertion()})
    assert ok.status_code == 200
    assert ok.json() == {"subject": "1234567890"}


def test_health_probes_pass_without_iap() -> None:
    client = TestClient(_app(required=True, verifier_=verifier()))
    assert client.get("/health/live").status_code == 200


def test_required_but_unconfigured_fails_closed() -> None:
    client = TestClient(_app(required=True, verifier_=None))
    response = client.get("/v1/admin/x", headers={IAP_HEADER: assertion()})
    assert response.status_code == 503


def test_local_and_test_have_no_gate() -> None:
    client = TestClient(_app(required=False, verifier_=None))
    assert client.get("/v1/admin/x").json() == {"subject": None}


@pytest.mark.parametrize("env", ["dev", "staging", "prod"])
def test_every_cloud_environment_needs_the_iap_audience(env: str) -> None:
    """DEV enforces exactly what STAGING does (D-127 item 4; finding F2)."""
    settings = Settings(
        env=env,  # type: ignore[arg-type]
        database_url=SecretStr("postgresql+asyncpg://nobody@127.0.0.1:1/none"),
        trusted_proxy_hops=1,
    )
    _, problems = build_staff_services(settings)
    assert "STRADING_ADMIN_IAP_AUDIENCE" in problems


def test_the_audience_must_be_an_exact_iap_resource() -> None:
    with pytest.raises(ValueError, match="admin_iap_audience"):
        Settings(env="test", admin_iap_audience="admin-api")
    Settings(env="test", admin_iap_audience="/projects/1/global/backendServices/22")
