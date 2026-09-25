"""Environment-based settings.

Values come only from environment variables prefixed ``STRADING_``. No secret has a default
or lives in code: connection URLs are ``SecretStr`` and are never logged. Production secrets
are injected at runtime from Secret Manager (D-022); local development uses a git-ignored
``.env.local`` loaded explicitly by the developer (``uv run --env-file .env.local ...``).
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["local", "test", "dev", "staging", "prod"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]

# Interactive docs and the live OpenAPI endpoint are only served outside staging/prod.
_DOCS_ENVIRONMENTS: frozenset[str] = frozenset({"local", "test", "dev"})
_HARDENED_ENVIRONMENTS: frozenset[str] = frozenset({"staging", "prod"})


class Settings(BaseSettings):
    """Runtime configuration for one backend service."""

    model_config = SettingsConfigDict(
        env_prefix="STRADING_",
        extra="forbid",
        frozen=True,
    )

    # Required, no default: a service that is missing its environment must not start with
    # permissive (local) behaviour such as interactive docs.
    env: Environment
    service_name: str = Field(default="api", pattern=r"^[a-z][a-z0-9-]{1,31}$")
    log_level: LogLevel = "INFO"
    log_json: bool = True
    docs_enabled: bool | None = None
    database_url: SecretStr | None = None
    redis_url: SecretStr | None = None
    readiness_timeout_seconds: float = Field(default=2.0, gt=0, le=10)
    database_pool_size: int = Field(default=5, ge=1, le=50)
    idempotency_retention_hours: int = Field(default=168, ge=24, le=24 * 90)

    @model_validator(mode="after")
    def _enforce_environment_rules(self) -> Settings:
        if self.env in _HARDENED_ENVIRONMENTS:
            if self.docs_enabled:
                raise ValueError("Interactive API docs must stay disabled in staging and prod.")
            if self.log_level == "DEBUG":
                raise ValueError("DEBUG logging is not allowed in staging and prod.")
            if self.database_url is None:
                raise ValueError("STRADING_DATABASE_URL is required in staging and prod.")
        return self

    @property
    def api_docs_enabled(self) -> bool:
        if self.docs_enabled is None:
            return self.env in _DOCS_ENVIRONMENTS
        return self.docs_enabled


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Settings read once from the process environment."""
    return Settings()
