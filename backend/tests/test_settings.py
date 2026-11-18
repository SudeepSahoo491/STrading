"""Environment-based settings and their hardening rules."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from strading.api.main import create_api_app
from strading.core.config import Settings, get_settings

DB_URL = "postgresql+asyncpg://nobody@127.0.0.1:1/none"


def test_reads_prefixed_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STRADING_ENV", "dev")
    monkeypatch.setenv("STRADING_LOG_LEVEL", "WARNING")
    monkeypatch.setenv("STRADING_REDIS_URL", "rediss://10.0.0.3:6379/0")
    monkeypatch.setenv("STRADING_REDIS_IAM_AUTH", "true")
    monkeypatch.setenv("STRADING_REDIS_CA_PEM", "-----BEGIN CERTIFICATE-----")
    monkeypatch.setenv("STRADING_TRUSTED_PROXY_HOPS", "1")

    settings = Settings()

    assert settings.env == "dev"
    assert settings.log_level == "WARNING"
    assert settings.redis_url is not None
    assert settings.redis_url.get_secret_value() == "rediss://10.0.0.3:6379/0"
    assert settings.redis_iam_auth is True


@pytest.mark.parametrize(
    "redis",
    [
        {"redis_url": "redis://10.0.0.3:6379/0", "redis_iam_auth": True, "redis_ca_pem": "ca"},
        {"redis_url": "rediss://10.0.0.3:6379/0", "redis_iam_auth": False, "redis_ca_pem": "ca"},
        {"redis_url": "rediss://10.0.0.3:6379/0", "redis_iam_auth": True},
    ],
    ids=["no-tls", "no-iam", "no-ca"],
)
def test_cloud_redis_needs_tls_its_ca_and_iam(redis: dict[str, object]) -> None:
    with pytest.raises(ValidationError, match="Cloud Redis"):
        Settings(env="dev", trusted_proxy_hops=1, **redis)  # type: ignore[arg-type]


def test_connection_urls_are_secret_and_never_rendered() -> None:
    dsn = "postgresql+asyncpg://app:" + "pw-not-real" + "@db/strading"
    settings = Settings(env="test", database_url=dsn)  # type: ignore[arg-type]

    assert "pw-not-real" not in repr(settings)
    assert "pw-not-real" not in str(settings.model_dump())


@pytest.mark.parametrize("env", ["staging", "prod"])
def test_docs_cannot_be_enabled_in_hardened_environments(env: str) -> None:
    with pytest.raises(ValidationError, match="docs"):
        Settings(env=env, docs_enabled=True, database_url=DB_URL)  # type: ignore[arg-type]


@pytest.mark.parametrize("env", ["staging", "prod"])
def test_debug_logging_is_rejected_in_hardened_environments(env: str) -> None:
    with pytest.raises(ValidationError, match="DEBUG"):
        Settings(env=env, log_level="DEBUG", database_url=DB_URL)  # type: ignore[arg-type]


@pytest.mark.parametrize("env", ["staging", "prod"])
def test_database_url_is_required_in_hardened_environments(env: str) -> None:
    with pytest.raises(ValidationError, match="STRADING_DATABASE_URL"):
        Settings(env=env, database_url=None)  # type: ignore[arg-type]


@pytest.mark.parametrize("env", ["dev", "staging", "prod"])
def test_app_registration_is_refused_outside_local_and_test(env: str) -> None:
    """D-143: the customer app only signs in in every real environment."""
    values: dict[str, object] = {
        "env": env,
        "app_registration_enabled": True,
        "database_url": DB_URL,
    }
    with pytest.raises(ValidationError, match="App registration"):
        Settings(**values)  # type: ignore[arg-type]


def test_app_registration_is_off_by_default() -> None:
    assert Settings(env="test").app_registration_enabled is False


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
    # Hardened environments require a database URL; the engine never connects in this test.
    database_url = "postgresql+asyncpg://nobody@127.0.0.1:1/none" if env == "prod" else None
    hops = 0 if env == "local" else 1
    settings = Settings(env=env, database_url=database_url, redis_url=None, trusted_proxy_hops=hops)  # type: ignore[arg-type]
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


def test_refresh_ip_limit_is_generous_short_windowed_and_bounded() -> None:
    """B6 (D-091): carrier-grade NAT puts many phones behind one address, so the default is
    generous with a short window; the range stays bounded."""
    settings = Settings(env="test")
    assert settings.auth_refresh_limit_per_ip == 300
    assert settings.auth_refresh_window_seconds == 60
    with pytest.raises(ValidationError):
        Settings(env="test", auth_refresh_limit_per_ip=0)
    with pytest.raises(ValidationError):
        Settings(env="test", auth_refresh_window_seconds=3601)
