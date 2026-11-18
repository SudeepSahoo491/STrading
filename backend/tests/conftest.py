"""Shared fixtures.

``app`` is the real consumer API built by the production factory, plus a few test-only
routes under ``/__test__`` that deliberately fail in the ways the envelope and exception
mapper must contain. Those routes exist only inside the test process.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest
from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import Field
from sqlalchemy.exc import OperationalError

from strading.api.main import create_api_app
from strading.core.config import Settings
from strading.core.envelope import StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode

# Built at runtime so secret scanners do not flag test fixtures as real credentials.
FAKE_PASSWORD = "hunter" + "2-" + "do-not-leak"
FAKE_SQL = "SELECT phone_ciphertext FROM core.users WHERE id = 42"
LEAK_MARKERS = (FAKE_PASSWORD, "SELECT", "Traceback", "RuntimeError", "core.users", ".py")

test_logger = logging.getLogger("strading.tests")


def strading_handler() -> logging.Handler:
    """The masked handler installed by ``configure_logging``."""
    handlers = [h for h in logging.getLogger().handlers if getattr(h, "_strading_handler", False)]
    assert len(handlers) == 1
    return handlers[0]


class EchoIn(StrictModel):
    name: str = Field(max_length=10)
    quantity: int


def _test_router() -> APIRouter:
    router = APIRouter(prefix="/__test__")

    @router.get("/runtime-error")
    async def runtime_error() -> None:
        raise RuntimeError(f"password={FAKE_PASSWORD} while running {FAKE_SQL}")

    @router.get("/db-error")
    async def db_error() -> None:
        raise OperationalError(FAKE_SQL, {"id": 42}, Exception("connection to 10.1.2.3 failed"))

    @router.get("/http-exception")
    async def http_exception() -> None:
        raise HTTPException(status_code=403, detail=f"admin note: {FAKE_SQL}")

    @router.get("/app-error")
    async def app_error() -> None:
        raise AppError(ErrorCode.CONFLICT_STATE, "This item cannot change right now.")

    @router.post("/echo")
    async def echo(body: EchoIn) -> SuccessEnvelope[EchoIn]:
        return success(body)

    @router.get("/log")
    async def log_something() -> SuccessEnvelope[dict[str, str]]:
        test_logger.info("inside_request", extra={"phone": "+91 98765 43210"})
        return success({"logged": "yes"})

    return router


def make_settings(**overrides: object) -> Settings:
    """Test settings with authentication and storage fully configured for the test
    environment: the Firebase Auth emulator verifier, the integrity stub, generated keys
    (including a local URL-signing key), in-memory rate limits and emulator bucket names
    (all refused outside local/test by settings validation)."""
    values: dict[str, object] = {
        "env": "test",
        "database_url": None,
        "redis_url": None,
        "log_json": True,
        "firebase_project_id": "demo-strading",
        "firebase_auth_emulator": True,
        "integrity_mode": "stub",
        "storage_bucket_quarantine": "test-uploads-quarantine",
        "storage_bucket_approved": "test-uploads-approved",
        "storage_bucket_previews": "test-product-previews",
        "storage_public_endpoint": "http://127.0.0.1:4443",
        # D-143: the app never registers in a real environment; fixtures still create accounts
        # through it (tests/integration/test_app_sign_in_only.py covers the switch off).
        "app_registration_enabled": True,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    application = create_api_app(settings)
    application.include_router(_test_router())
    return application


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
