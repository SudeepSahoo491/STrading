"""Short-lived V4 signed URLs for private buckets (PDF §44, §72; D-047 item 3).

The API never handles file bytes and never returns a bucket name, an object key or an
unsigned object URL. Clients get only:

* a **signed PUT** into the quarantine bucket, bound to the exact ``Content-Type`` and to a
  maximum size through the signed ``x-goog-content-length-range`` header, so storage itself
  refuses another type or a larger body;
* a **signed GET** for a preview, valid for a few minutes.

Signing sits behind ``UrlSigner``. ``LocalRsaUrlSigner`` signs with a local-only RSA key for
the storage emulator (local and test only, refused elsewhere by settings). In the cloud
``IamUrlSigner`` gets the signature from IAM ``signBlob`` for the service's own identity, with
no key file anywhere (D-127, F4): the identity may sign only for itself, and only the API's
identity may create objects in the quarantine bucket.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Protocol

import google.auth
import google.cloud.storage as storage  # noqa: PLR0402 - typed namespace (D-127)
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from google.auth import crypt, iam
from google.auth.transport.requests import Request as AuthRequest
from google.oauth2 import service_account

CONTENT_LENGTH_RANGE = "x-goog-content-length-range"
# The local signer's identity. Nothing is ever sent to Google with it.
LOCAL_SIGNER_EMAIL = "local-signer@strading.invalid"
# A URL the offline signer requires but never calls; not a credential.
_UNUSED_TOKEN_URI = "https://oauth2.googleapis.com/token"  # noqa: S105  # nosec B105


@dataclass(frozen=True, slots=True)
class SignedUpload:
    url: str
    method: str
    headers: dict[str, str]


class UrlSigner(Protocol):
    def signed_put(
        self, *, bucket: str, key: str, content_type: str, max_bytes: int, ttl: timedelta
    ) -> SignedUpload: ...

    def signed_get(self, *, bucket: str, key: str, ttl: timedelta) -> str: ...


def load_rsa_signing_key(pem: str) -> str:
    """Validate an RSA private key (PEM, or one line with literal ``\\n``); returns the PEM."""
    if "\n" not in pem and "\\n" in pem:
        pem = pem.replace("\\n", "\n")
    try:
        key = serialization.load_pem_private_key(pem.encode("ascii"), password=None)
    except (ValueError, TypeError):
        raise ValueError("The storage signing key is not a valid PEM private key.") from None
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
        raise ValueError("The storage signing key must be an RSA key of at least 2048 bits.")
    return pem


def generate_rsa_signing_key_pem() -> str:
    """A new RSA-2048 key in PEM form (local tooling and tests only)."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")


GOOGLE_STORAGE_ENDPOINT = "https://storage.googleapis.com"
_CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"


class _CredentialUrlSigner:
    """V4 signing with a signer-backed credential; the anonymous client never makes a request."""

    def __init__(self, signer: crypt.Signer, *, email: str, endpoint: str) -> None:
        self._credentials = service_account.Credentials(  # type: ignore[no-untyped-call]
            signer=signer, service_account_email=email, token_uri=_UNUSED_TOKEN_URI
        )
        self._endpoint = endpoint.rstrip("/")
        self._client = storage.Client.create_anonymous_client()

    def signed_put(
        self, *, bucket: str, key: str, content_type: str, max_bytes: int, ttl: timedelta
    ) -> SignedUpload:
        headers = {"Content-Type": content_type, CONTENT_LENGTH_RANGE: f"0,{max_bytes}"}
        url = (
            self._client.bucket(bucket)
            .blob(key)
            .generate_signed_url(
                version="v4",
                method="PUT",
                expiration=ttl,
                credentials=self._credentials,
                content_type=content_type,
                headers={CONTENT_LENGTH_RANGE: headers[CONTENT_LENGTH_RANGE]},
                api_access_endpoint=self._endpoint,
            )
        )
        return SignedUpload(url=url, method="PUT", headers=headers)

    def signed_get(self, *, bucket: str, key: str, ttl: timedelta) -> str:
        url: str = (
            self._client.bucket(bucket)
            .blob(key)
            .generate_signed_url(
                version="v4",
                method="GET",
                expiration=ttl,
                credentials=self._credentials,
                api_access_endpoint=self._endpoint,
            )
        )
        return url


class LocalRsaUrlSigner(_CredentialUrlSigner):
    """Signs URLs for the storage emulator with a local-only key (local and test only)."""

    def __init__(self, pem: str, *, endpoint: str) -> None:
        signer = crypt.RSASigner.from_string(  # type: ignore[no-untyped-call]
            load_rsa_signing_key(pem), key_id="local"
        )
        super().__init__(signer, email=LOCAL_SIGNER_EMAIL, endpoint=endpoint)


class IamUrlSigner(_CredentialUrlSigner):
    """Signs through IAM ``signBlob`` as the service's own identity (cloud; no key file).

    ``signer`` replaces the IAM signer in tests; in the cloud it is built from the runtime's
    default credentials (the Cloud Run service identity)."""

    def __init__(
        self,
        service_account_email: str,
        *,
        signer: crypt.Signer | None = None,
        endpoint: str = GOOGLE_STORAGE_ENDPOINT,
    ) -> None:
        if signer is None:
            credentials, _ = google.auth.default(scopes=[_CLOUD_PLATFORM_SCOPE])
            signer = iam.Signer(AuthRequest(), credentials, service_account_email)  # type: ignore[no-untyped-call]
        super().__init__(signer, email=service_account_email, endpoint=endpoint)
