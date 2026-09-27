"""Settings for the media-processor worker (D-047 items 11 and 20).

The worker has its own settings class so it never loads the API's secrets: no phone keys, no
token signing key, no URL-signing key. It connects as its own database login (a member of
``strading_media``) and, in the cloud, runs as its own service account (P12).
"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from strading.core.config import Environment, LogLevel

_EMULATOR_ENVIRONMENTS = frozenset({"local", "test"})
_BUCKET = r"^[a-z0-9][a-z0-9._-]{1,61}[a-z0-9]$"


class MediaSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="STRADING_", extra="ignore", frozen=True)

    env: Environment
    service_name: str = Field(default="media-processor", pattern=r"^[a-z][a-z0-9-]{1,31}$")
    log_level: LogLevel = "INFO"
    log_json: bool = True
    database_url: SecretStr
    storage_emulator_host: str | None = Field(
        default=None, pattern=r"^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?$"
    )
    storage_bucket_quarantine: str = Field(pattern=_BUCKET)
    storage_bucket_approved: str = Field(pattern=_BUCKET)
    storage_bucket_previews: str = Field(pattern=_BUCKET)
    clamav_host: str = Field(min_length=1, max_length=253)
    clamav_port: int = Field(default=3310, ge=1, le=65535)
    media_poll_interval_seconds: float = Field(default=2.0, gt=0, le=60)
    media_lease_seconds: int = Field(default=600, ge=30, le=3600)
    media_max_attempts: int = Field(default=5, ge=1, le=20)
    media_max_file_bytes: int = Field(default=2 * 1024**3, ge=1024, le=2 * 1024**3)
    media_max_image_pixels: int = Field(default=100_000_000, ge=1_000_000, le=500_000_000)
    near_duplicate_max_distance: int = Field(default=6, ge=0, le=7)
    media_subprocess_timeout_seconds: float = Field(default=120.0, gt=0, le=900)
    media_temp_dir: Path | None = None

    @model_validator(mode="after")
    def _environment_rules(self) -> MediaSettings:
        if self.storage_emulator_host is not None and self.env not in _EMULATOR_ENVIRONMENTS:
            raise ValueError("The storage emulator is only allowed in local and test.")
        if self.env in {"staging", "prod"} and self.log_level == "DEBUG":
            raise ValueError("DEBUG logging is not allowed in staging and prod.")
        return self

    @property
    def emulators_allowed(self) -> bool:
        return self.env in _EMULATOR_ENVIRONMENTS
