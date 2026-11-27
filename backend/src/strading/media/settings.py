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
from strading.db.engine import CLOUDSQL_INSTANCE_PATTERN

_EMULATOR_ENVIRONMENTS = frozenset({"local", "test"})
_BUCKET = r"^[a-z0-9][a-z0-9._-]{1,61}[a-z0-9]$"


class MediaSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="STRADING_", extra="ignore", frozen=True)

    env: Environment
    service_name: str = Field(default="media-processor", pattern=r"^[a-z][a-z0-9-]{1,31}$")
    log_level: LogLevel = "INFO"
    log_json: bool = True
    database_url: SecretStr
    # Cloud SQL connection name ``<project>:<region>:<instance>`` (D-127): connections then use the
    # Cloud SQL connector, the private IP and IAM database authentication (``db.engine``).
    cloudsql_instance: str | None = Field(default=None, pattern=CLOUDSQL_INSTANCE_PATTERN)
    storage_emulator_host: str | None = Field(
        default=None, pattern=r"^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?$"
    )
    storage_bucket_quarantine: str = Field(pattern=_BUCKET)
    storage_bucket_approved: str = Field(pattern=_BUCKET)
    storage_bucket_previews: str = Field(pattern=_BUCKET)
    # Local: the ClamAV container (TCP). Cloud: clamd inside this container, its signatures
    # copied from the private mirror bucket (D-127, F7); exactly one of the two is set.
    clamav_host: str | None = Field(default=None, min_length=1, max_length=253)
    clamav_mirror_bucket: str | None = Field(default=None, pattern=_BUCKET)
    clamav_max_signature_age_hours: int = Field(default=168, ge=6, le=168)
    clamav_port: int = Field(default=3310, ge=1, le=65535)
    media_poll_interval_seconds: float = Field(default=2.0, gt=0, le=60)
    media_lease_seconds: int = Field(default=600, ge=30, le=3600)
    media_max_attempts: int = Field(default=5, ge=1, le=20)
    media_max_file_bytes: int = Field(default=2 * 1024**3, ge=1024, le=2 * 1024**3)
    media_max_image_pixels: int = Field(default=100_000_000, ge=1_000_000, le=500_000_000)
    near_duplicate_max_distance: int = Field(default=6, ge=0, le=7)
    media_subprocess_timeout_seconds: float = Field(default=120.0, gt=0, le=900)
    media_temp_dir: Path | None = None
    # Cloud wake-ups (D-127, F6): the project and the two Pub/Sub topics. Unset locally, where
    # the workers poll.
    gcp_project_id: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
    wake_topic_events: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]{2,62}$")
    wake_topic_uploads: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]{2,62}$")
    # Push wake-ups in the cloud (D-127, F6): the exact token audience (this service's URL)
    # and the identities allowed to call it (Pub/Sub, Cloud Tasks, Cloud Scheduler).
    push_audience: str | None = Field(
        default=None, pattern=r"^https://[A-Za-z0-9.-]+(/[A-Za-z0-9._~/-]*)?$"
    )
    push_invoker_emails: list[str] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def _environment_rules(self) -> MediaSettings:
        if self.storage_emulator_host is not None and self.env not in _EMULATOR_ENVIRONMENTS:
            raise ValueError("The storage emulator is only allowed in local and test.")
        if self.env in {"staging", "prod"} and self.log_level == "DEBUG":
            raise ValueError("DEBUG logging is not allowed in staging and prod.")
        if (self.clamav_host is None) == (self.clamav_mirror_bucket is None):
            raise ValueError("Set exactly one of STRADING_CLAMAV_HOST and _CLAMAV_MIRROR_BUCKET.")
        if self.clamav_host is not None and not self.emulators_allowed:
            # The cloud scans in-container with the freshness guard, never a remote clamd.
            raise ValueError("A remote ClamAV host is only allowed in local and test.")
        return self

    @property
    def emulators_allowed(self) -> bool:
        return self.env in _EMULATOR_ENVIRONMENTS
