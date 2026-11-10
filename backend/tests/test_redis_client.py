"""The cloud Redis client: TLS against the instance CA and IAM tokens (D-127 item 3)."""

from __future__ import annotations

from typing import Any

import pytest

from strading.core.redis_client import GoogleIamCredentials, redis_client

pytestmark = pytest.mark.anyio


class FakeGoogleCredentials:
    def __init__(self) -> None:
        self.valid = False
        self.token: str | None = None
        self.refreshes = 0

    def refresh(self, _request: Any) -> None:
        self.refreshes += 1
        self.token = f"ya29.token-{self.refreshes}"
        self.valid = True


async def test_iam_credentials_send_a_fresh_token_and_reuse_a_valid_one() -> None:
    google = FakeGoogleCredentials()
    provider = GoogleIamCredentials(google)
    assert await provider.get_credentials_async() == ("ya29.token-1",)
    assert provider.get_credentials() == ("ya29.token-1",)  # still valid: no refresh
    google.valid = False  # expired
    assert await provider.get_credentials_async() == ("ya29.token-2",)


def test_tls_needs_the_ca_and_is_verified() -> None:
    with pytest.raises(ValueError, match="CA"):
        redis_client("rediss://10.0.0.3:6379/0", timeout_seconds=1)
    client = redis_client(
        "rediss://10.0.0.3:6379/0",
        timeout_seconds=1,
        iam_auth=True,
        ca_pem="-----BEGIN CERTIFICATE-----",
        credentials=GoogleIamCredentials(FakeGoogleCredentials()),
    )
    kwargs = client.connection_pool.connection_kwargs
    assert kwargs["ssl_cert_reqs"] == "required"
    assert kwargs["ssl_ca_data"] == "-----BEGIN CERTIFICATE-----"
    assert isinstance(kwargs["credential_provider"], GoogleIamCredentials)


def test_local_redis_stays_plain() -> None:
    kwargs = redis_client(
        "redis://localhost:6379/0", timeout_seconds=1
    ).connection_pool.connection_kwargs
    assert "credential_provider" not in kwargs
    assert "ssl_ca_data" not in kwargs
