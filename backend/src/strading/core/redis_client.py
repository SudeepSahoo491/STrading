"""The Redis client for rate limits and readiness (D-046; D-127 item 3).

Locally Redis runs in compose without TLS or a password. In the cloud the store is Memorystore
for Valkey on a private endpoint, with:

* **in-transit TLS** (``rediss://``), verified against the instance's own CA certificate
  (``STRADING_REDIS_CA_PEM``, a public certificate from Terraform; never a secret);
* **IAM authentication** (``STRADING_REDIS_IAM_AUTH``): each new connection sends a short-lived
  OAuth access token of the service's own identity, so no static password exists anywhere.

The store only holds rate-limit counters and short-lived nonces; losing it never loses data.
"""

from __future__ import annotations

import asyncio
from typing import Any

from redis.asyncio import Redis
from redis.credentials import CredentialProvider

_SCOPE = "https://www.googleapis.com/auth/cloud-platform"


class GoogleIamCredentials(CredentialProvider):
    """The runtime identity's access token as the AUTH password (refreshed when it expires)."""

    def __init__(self, credentials: Any = None) -> None:
        if credentials is None:
            import google.auth  # noqa: PLC0415 - cloud only

            credentials, _ = google.auth.default(scopes=[_SCOPE])
        self._credentials = credentials

    def _token(self) -> str:
        if not self._credentials.valid:
            from google.auth.transport.requests import Request  # noqa: PLC0415

            self._credentials.refresh(Request())
        return str(self._credentials.token)

    def get_credentials(self) -> tuple[str]:
        return (self._token(),)

    async def get_credentials_async(self) -> tuple[str]:
        return (await asyncio.to_thread(self._token),)


def redis_client(
    url: str,
    *,
    timeout_seconds: float,
    iam_auth: bool = False,
    ca_pem: str | None = None,
    credentials: CredentialProvider | None = None,
) -> Redis:
    options: dict[str, Any] = {
        "socket_connect_timeout": timeout_seconds,
        "socket_timeout": timeout_seconds,
    }
    if url.startswith("rediss://"):
        if ca_pem is None:
            raise ValueError("A TLS Redis URL needs the server CA certificate.")
        options["ssl_ca_data"] = ca_pem
        options["ssl_cert_reqs"] = "required"
        # Memorystore's certificate names the instance, not the private IP clients dial.
        options["ssl_check_hostname"] = False
    if iam_auth:
        options["credential_provider"] = credentials or GoogleIamCredentials()
    return Redis.from_url(url, **options)
