# ruff: noqa: N818  # the decoder outcomes are not errors of this service
"""The Play Integrity API verifier (D-139; option C of Q-064), Cloud-Console path only.

The app makes a **standard** request whose ``requestHash`` binds the token to the request it
protects (``request_hash(method, path, body)``). The backend decodes the token on Google's
servers (``playintegrity.googleapis.com/v1/<package>:decodeIntegrityToken``) with the
service's own identity and then checks, in this order:

1. ``requestDetails.requestPackageName`` is the STrading package and ``requestHash`` is the one
   this request computes; ``timestampMillis`` is within the freshness window.
2. The token is seen for the first time (the replay guard; Google also clears verdicts of a
   token decoded repeatedly).
3. ``deviceIntegrity.deviceRecognitionVerdict`` contains ``MEETS_DEVICE_INTEGRITY``.
4. ``appIntegrity``: for a sideloaded APK the recognition verdict is ``UNRECOGNIZED_VERSION``
   (never ``PLAY_RECOGNIZED``) and that is accepted. ``UNEVALUATED`` is not. When Google returns
   ``packageName`` and ``certificateSha256Digest`` (documented: whenever the verdict is not
   ``UNEVALUATED``), they must match the expected package and one of the release certificates.
5. ``accountDetails.appLicensingVerdict`` is ignored: it is ``UNLICENSED`` for every sideloaded
   install and proves nothing about the device or the app.

A transient failure at Google (network, 5xx, 429 quota) is a ``503 SERVICE_UNAVAILABLE``: the
request is not served, but nothing is recorded against the session (the caller cannot tell a
compromised device from an outage, so it must not). An invalid or failing token is a failed
verdict (``INTEGRITY_CHECK_FAILED``; on refresh and step-up it revokes the session, B5).
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Protocol

from strading.auth.integrity import MISSING_VERDICT, IntegrityVerdict
from strading.auth.replay import ReplayGuard
from strading.core.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)

DEVICE_OK: Final = "MEETS_DEVICE_INTEGRITY"
APP_UNRECOGNIZED: Final = "UNRECOGNIZED_VERSION"
APP_RECOGNIZED: Final = "PLAY_RECOGNIZED"
_MAX_TOKEN_LENGTH: Final = 16_384
_SCOPE: Final = "https://www.googleapis.com/auth/playintegrity"
_REPLAY_SCOPE: Final = "play_integrity"


def request_hash(method: str, path: str, body: bytes) -> str:
    """The ``requestHash`` the app sets: base64url, no padding, of SHA-256 over
    ``"<METHOD>\\n<path>\\n<sha256 hex of the body>"``. Stable, never contains plain data."""
    body_digest = hashlib.sha256(body).hexdigest()
    digest = hashlib.sha256(f"{method.upper()}\n{path}\n{body_digest}".encode()).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


class TokenDecoder(Protocol):
    """Decodes one token at Google; raises :class:`DecodeUnavailable` on transient failure and
    :class:`DecodeRejected` when Google refuses the token itself."""

    def __call__(self, token: str) -> Mapping[str, Any]: ...


class DecodeUnavailable(Exception):
    """Google could not be reached or answered 429/5xx."""


class DecodeRejected(Exception):
    """Google answered 4xx for this token (malformed, wrong project, expired)."""


class GoogleTokenDecoder:
    """``decodeIntegrityToken`` through the runtime identity (workload identity in the cloud)."""

    def __init__(self, package_name: str, *, timeout_seconds: float = 10.0) -> None:
        self._url = f"https://playintegrity.googleapis.com/v1/{package_name}:decodeIntegrityToken"
        self._timeout = timeout_seconds
        self._session: Any = None

    def _authorized_session(self) -> Any:
        if self._session is None:
            import google.auth  # noqa: PLC0415 - cloud only
            from google.auth.transport.requests import AuthorizedSession  # noqa: PLC0415

            credentials, _ = google.auth.default(scopes=[_SCOPE])
            self._session = AuthorizedSession(credentials)  # type: ignore[no-untyped-call]
        return self._session

    def __call__(self, token: str) -> Mapping[str, Any]:
        try:
            response = self._authorized_session().post(
                self._url, json={"integrity_token": token}, timeout=self._timeout
            )
        except Exception as exc:
            raise DecodeUnavailable(type(exc).__name__) from exc
        if response.status_code == 429 or response.status_code >= 500:
            raise DecodeUnavailable(f"http_{response.status_code}")
        if response.status_code != 200:
            raise DecodeRejected(f"http_{response.status_code}")
        try:
            document = response.json()
        except ValueError as exc:
            raise DecodeUnavailable("malformed_response") from exc
        payload = document.get("tokenPayloadExternal") if isinstance(document, dict) else None
        if not isinstance(payload, dict):
            raise DecodeRejected("no_payload")
        return payload


@dataclass(frozen=True, slots=True)
class PlayIntegrityPolicy:
    package_name: str
    signing_cert_sha256: frozenset[bytes]  # accepted release certificate digests
    max_token_age_seconds: int = 300
    token_replay_ttl_seconds: int = 900


def _b64url_decode(value: str) -> bytes | None:
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, TypeError):
        return None


class PlayIntegrityVerifier:
    """``IntegrityVerifier`` for ``STRADING_INTEGRITY_MODE=play``."""

    def __init__(
        self,
        policy: PlayIntegrityPolicy,
        decoder: TokenDecoder,
        replay: ReplayGuard,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._policy = policy
        self._decode = decoder
        self._replay = replay
        self._clock = clock

    async def verify(self, token: str | None, *, binding: str) -> IntegrityVerdict:
        """``binding`` is the ``request_hash`` of the request being protected."""
        if token is None or not token or len(token) > _MAX_TOKEN_LENGTH:
            return IntegrityVerdict(passed=False, label=MISSING_VERDICT)
        import asyncio  # noqa: PLC0415

        try:
            payload = await asyncio.to_thread(self._decode, token)
        except DecodeUnavailable as exc:
            logger.error(  # noqa: TRY400 - no traceback: the cause is in error_type
                "play_integrity_unavailable", extra={"error_type": str(exc)[:64]}
            )
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE) from None
        except DecodeRejected as exc:
            logger.warning("play_integrity_rejected", extra={"error_type": str(exc)[:64]})
            return IntegrityVerdict(passed=False, label="TOKEN_REJECTED")
        verdict = self._evaluate(payload, binding)
        if verdict.passed and not await self._replay.first_use(
            _REPLAY_SCOPE, token, ttl_seconds=self._policy.token_replay_ttl_seconds
        ):
            return IntegrityVerdict(passed=False, label="TOKEN_REPLAYED")
        return verdict

    def _evaluate(  # noqa: PLR0911 - one check per verdict field
        self, payload: Mapping[str, Any], binding: str
    ) -> IntegrityVerdict:
        request = payload.get("requestDetails")
        if not isinstance(request, Mapping):
            return IntegrityVerdict(passed=False, label="REQUEST_MISSING")
        if request.get("requestPackageName") != self._policy.package_name:
            return IntegrityVerdict(passed=False, label="PACKAGE_MISMATCH")
        if request.get("requestHash") != binding:
            return IntegrityVerdict(passed=False, label="REQUEST_HASH_MISMATCH")
        try:
            issued_ms = int(request.get("timestampMillis", ""))
        except (TypeError, ValueError):
            return IntegrityVerdict(passed=False, label="TIMESTAMP_MISSING")
        age = self._clock().timestamp() - issued_ms / 1000
        if age > self._policy.max_token_age_seconds or age < -60:
            return IntegrityVerdict(passed=False, label="TOKEN_STALE")

        device = payload.get("deviceIntegrity")
        labels = device.get("deviceRecognitionVerdict") if isinstance(device, Mapping) else None
        if not isinstance(labels, list) or DEVICE_OK not in labels:
            return IntegrityVerdict(passed=False, label="DEVICE_INTEGRITY_EMPTY")

        app = payload.get("appIntegrity")
        recognition = app.get("appRecognitionVerdict") if isinstance(app, Mapping) else None
        if recognition not in {APP_UNRECOGNIZED, APP_RECOGNIZED} or not isinstance(app, Mapping):
            return IntegrityVerdict(passed=False, label="APP_UNEVALUATED")
        package = app.get("packageName")
        if package is not None and package != self._policy.package_name:
            return IntegrityVerdict(passed=False, label="APP_PACKAGE_MISMATCH")
        digests = app.get("certificateSha256Digest")
        if digests is not None:
            decoded = {_b64url_decode(d) for d in digests if isinstance(d, str)}
            if not decoded or not (decoded <= self._policy.signing_cert_sha256):
                return IntegrityVerdict(passed=False, label="APP_CERTIFICATE_MISMATCH")
        return IntegrityVerdict(passed=True, label=DEVICE_OK)


def payload_summary(payload: Mapping[str, Any]) -> str:
    """A short, non-sensitive description of a verdict for logs and reports."""
    device = payload.get("deviceIntegrity")
    app = payload.get("appIntegrity")
    account = payload.get("accountDetails")
    return json.dumps(
        {
            "device": device.get("deviceRecognitionVerdict")
            if isinstance(device, Mapping)
            else None,
            "app": app.get("appRecognitionVerdict") if isinstance(app, Mapping) else None,
            "licensing": account.get("appLicensingVerdict")
            if isinstance(account, Mapping)
            else None,
        },
        sort_keys=True,
    )
