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
from strading.db.engine import CLOUDSQL_INSTANCE_PATTERN


class JobsSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="STRADING_", extra="ignore", frozen=True)

    env: Environment
    service_name: str = Field(default="order-jobs", pattern=r"^[a-z][a-z0-9-]{1,31}$")
    log_level: LogLevel = "INFO"
    log_json: bool = True
    database_url: SecretStr
    # Cloud SQL connection name ``<project>:<region>:<instance>`` (D-127): connections then use the
    # Cloud SQL connector, the private IP and IAM database authentication (``db.engine``).
    cloudsql_instance: str | None = Field(default=None, pattern=CLOUDSQL_INSTANCE_PATTERN)
    jobs_poll_interval_seconds: float = Field(default=5.0, gt=0, le=300)
    # D-099 retention pass: the storage emulator in local and test; in the cloud the worker's own
    # service identity (D-127, F5).
    storage_emulator_host: str | None = Field(default=None, pattern=r"^https?://[A-Za-z0-9.:-]+$")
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
    # Timers (F6): the Cloud Tasks queue (``projects/<p>/locations/<l>/queues/<q>``), the URL
    # the task calls and the identity whose token it carries.
    tasks_queue: str | None = Field(
        default=None,
        pattern=r"^projects/[a-z][a-z0-9-]{4,28}[a-z0-9]/locations/[a-z0-9-]+/queues/[a-z][a-z0-9-]{0,99}$",
    )
    tasks_invoker_email: str | None = None
    wake_url: str | None = Field(default=None, pattern=r"^https://[A-Za-z0-9.-]+/internal/wake$")

    @model_validator(mode="after")
    def _environment_rules(self) -> JobsSettings:
        if self.env in {"staging", "prod"} and self.log_level == "DEBUG":
            raise ValueError("DEBUG logging is not allowed in staging and prod.")
        if self.env not in {"local", "test"} and self.storage_emulator_host is not None:
            raise ValueError("The storage emulator is allowed in local and test only.")
        return self
