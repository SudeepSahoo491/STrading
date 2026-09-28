"""Settings for the order-jobs worker (P6; D-014, D-060).

The worker has its own settings class, so it never loads the API's secrets: no phone keys, no
payment-data keys, no token or URL-signing keys (it never decrypts payment details). It
connects as its own database login, a member of ``strading_admin`` (the role that holds the
finalization grants, as P5 anticipated), and in the cloud runs as its own service account.
"""

from __future__ import annotations

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from strading.core.config import Environment, LogLevel


class JobsSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="STRADING_", extra="ignore", frozen=True)

    env: Environment
    service_name: str = Field(default="order-jobs", pattern=r"^[a-z][a-z0-9-]{1,31}$")
    log_level: LogLevel = "INFO"
    log_json: bool = True
    database_url: SecretStr
    jobs_poll_interval_seconds: float = Field(default=5.0, gt=0, le=300)

    @model_validator(mode="after")
    def _environment_rules(self) -> JobsSettings:
        if self.env in {"staging", "prod"} and self.log_level == "DEBUG":
            raise ValueError("DEBUG logging is not allowed in staging and prod.")
        return self
