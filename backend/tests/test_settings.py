"""Environment-based settings and their hardening rules."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from strading.api.main import create_api_app
from strading.core.config import Settings, get_settings


def test_reads_prefixed_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STRADING_ENV", "dev")
    monkeypatch.setenv("STRADING_LOG_LEVEL", "WARNING")
    monkeypatch.setenv("STRADING_REDIS_URL", "redis://localhost:6379/0")

    settings = Settings()

    assert settings.env == "dev"
    assert settings.log_level == "WARNING"
    assert settings.redis_url is not None
    assert settings.redis_url.get_secret_value() == "redis://localhost:6379/0"


def test_connection_urls_are_secret_and_never_rendered() -> None:
    dsn = "postgresql+asyncpg://app:" + "pw-not-real" + "@db/strading"
    settings = Settings(env="test", database_url=dsn)  # type: ignore[arg-type]

    assert "pw-not-real" not in repr(settings)
    assert "pw-not-real" not in str(settings.model_dump())


@pytest.mark.parametrize("env", ["staging", "prod"])
def test_docs_cannot_be_enabled_in_hardened_environments(env: str) -> None:
    with pytest.raises(ValidationError):
        Settings(env=env, docs_enabled=True)  # type: ignore[arg-type]


@pytest.mark.parametrize("env", ["staging", "prod"])
def test_debug_logging_is_rejected_in_hardened_environments(env: str) -> None:
    with pytest.raises(ValidationError):
        Settings(env=env, log_level="DEBUG")  # type: ignore[arg-type]


def test_environment_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("STRADING_ENV", raising=False)
    with pytest.raises(ValidationError):
        Settings()


def test_unknown_environment_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(env="production")  # type: ignore[arg-type]


def test_invalid_service_name_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(env="test", service_name="API Service!")


@pytest.mark.parametrize(("env", "enabled"), [("local", True), ("dev", True), ("prod", False)])
def test_docs_default_per_environment(env: str, enabled: bool) -> None:
    settings = Settings(env=env, database_url=None, redis_url=None)  # type: ignore[arg-type]
    assert settings.api_docs_enabled is enabled

    with TestClient(create_api_app(settings)) as client:
        docs = client.get("/docs")
        schema = client.get("/openapi.json")

    assert (docs.status_code == 200) is enabled
    assert (schema.status_code == 200) is enabled
    if not enabled:
        assert schema.json()["error"]["code"] == "NOT_FOUND"


def test_get_settings_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("STRADING_ENV", "test")
    try:
        assert get_settings() is get_settings()
        assert get_settings().env == "test"
    finally:
        get_settings.cache_clear()
