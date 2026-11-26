"""Build the API's storage services from settings, failing closed (D-047 item 3).

With no signer or bucket configured, the upload and preview endpoints answer
``503 SERVICE_UNAVAILABLE`` and ``/health/ready`` fails. Only setting *names* are logged.

* ``local`` and ``test``: a local-only RSA key signs URLs for the storage emulator. Test runs
  may omit the key: one is generated for the process.
* ``dev``, ``staging``, ``prod``: IAM ``signBlob`` as the service's own identity
  (``STRADING_STORAGE_SIGNER_EMAIL``), with no key file (D-127, F4).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from functools import lru_cache

from strading.core.config import Settings
from strading.storage.signing import (
    IamUrlSigner,
    LocalRsaUrlSigner,
    UrlSigner,
    generate_rsa_signing_key_pem,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Buckets:
    quarantine: str
    approved: str
    previews: str
    # D-155: the private tutorial videos; optional (without it Customer Care shows none).
    tutorials: str | None = None


@dataclass(frozen=True, slots=True)
class StorageServices:
    signer: UrlSigner
    buckets: Buckets
    upload_ttl: timedelta
    preview_ttl: timedelta


@lru_cache(maxsize=1)
def _test_key() -> str:
    return generate_rsa_signing_key_pem()


def build_storage_services(settings: Settings) -> tuple[StorageServices | None, list[str]]:
    problems: list[str] = []
    names = {
        "STRADING_STORAGE_BUCKET_QUARANTINE": settings.storage_bucket_quarantine,
        "STRADING_STORAGE_BUCKET_APPROVED": settings.storage_bucket_approved,
        "STRADING_STORAGE_BUCKET_PREVIEWS": settings.storage_bucket_previews,
    }
    problems += [name for name, value in names.items() if value is None]

    signer: UrlSigner | None = None
    if not settings.emulators_allowed:
        if settings.storage_signer_email is None:
            problems.append("STRADING_STORAGE_SIGNER_EMAIL")
        else:
            try:
                signer = IamUrlSigner(settings.storage_signer_email)
            except Exception:  # no runtime identity: unavailable, never a local fallback
                logger.exception("storage_signer_unavailable")
                problems.append("storage URL signing (no runtime identity)")
    elif settings.storage_public_endpoint is None:
        problems.append("STRADING_STORAGE_PUBLIC_ENDPOINT")
    else:
        key = (
            settings.storage_signing_key.get_secret_value()
            if settings.storage_signing_key is not None
            else (_test_key() if settings.env == "test" else None)
        )
        if key is None:
            problems.append("STRADING_STORAGE_SIGNING_KEY")
        else:
            try:
                signer = LocalRsaUrlSigner(key, endpoint=settings.storage_public_endpoint)
            except ValueError:
                problems.append("STRADING_STORAGE_SIGNING_KEY (invalid)")

    quarantine = settings.storage_bucket_quarantine
    approved = settings.storage_bucket_approved
    previews = settings.storage_bucket_previews
    if problems or signer is None or quarantine is None or approved is None or previews is None:
        logger.warning("storage_unavailable", extra={"missing_settings": problems})
        return None, problems
    return (
        StorageServices(
            signer=signer,
            buckets=Buckets(
                quarantine=quarantine,
                approved=approved,
                previews=previews,
                tutorials=settings.storage_bucket_tutorials,
            ),
            upload_ttl=timedelta(seconds=settings.upload_url_ttl_seconds),
            preview_ttl=timedelta(seconds=settings.preview_url_ttl_seconds),
        ),
        [],
    )
