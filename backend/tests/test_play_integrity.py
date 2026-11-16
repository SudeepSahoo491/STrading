"""The Play Integrity verifier (D-139): what a decoded verdict must contain for a sideloaded
STrading APK, and how Google outages and replays are handled."""

from __future__ import annotations

import base64
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import pytest

from strading.auth.play_integrity import (
    DecodeRejected,
    DecodeUnavailable,
    PlayIntegrityPolicy,
    PlayIntegrityVerifier,
    payload_summary,
    request_hash,
)
from strading.auth.replay import MemoryReplayGuard
from strading.core.errors import AppError, ErrorCode
from tests.attestation_fixtures import PACKAGE, RELEASE_SHA256

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
BINDING = request_hash("POST", "/v1/auth/verify", b'{"nonce":"n"}')
POLICY = PlayIntegrityPolicy(package_name=PACKAGE, signing_cert_sha256=frozenset({RELEASE_SHA256}))


def _digest(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def verdict(**overrides: Any) -> dict[str, Any]:
    """A sideloaded, genuine device as Google's default verdicts describe it."""
    payload: dict[str, Any] = {
        "requestDetails": {
            "requestPackageName": PACKAGE,
            "requestHash": BINDING,
            "timestampMillis": str(int(NOW.timestamp() * 1000) - 5_000),
        },
        "appIntegrity": {
            "appRecognitionVerdict": "UNRECOGNIZED_VERSION",
            "packageName": PACKAGE,
            "certificateSha256Digest": [_digest(RELEASE_SHA256)],
            "versionCode": "7",
        },
        "deviceIntegrity": {"deviceRecognitionVerdict": ["MEETS_DEVICE_INTEGRITY"]},
        "accountDetails": {"appLicensingVerdict": "UNLICENSED"},
    }
    for key, value in overrides.items():
        if isinstance(value, Mapping) and isinstance(payload.get(key), dict):
            payload[key] = {**payload[key], **value}
        else:
            payload[key] = value
    return payload


class Decoder:
    def __init__(self, payload: Mapping[str, Any] | Exception) -> None:
        self.payload = payload
        self.calls = 0

    def __call__(self, token: str) -> Mapping[str, Any]:
        self.calls += 1
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


def verifier(payload: Mapping[str, Any] | Exception) -> PlayIntegrityVerifier:
    return PlayIntegrityVerifier(POLICY, Decoder(payload), MemoryReplayGuard(), clock=lambda: NOW)


async def test_a_genuine_sideloaded_device_passes_without_play_licensing() -> None:
    result = await verifier(verdict()).verify("token-1", binding=BINDING)
    assert result.passed
    assert result.label == "MEETS_DEVICE_INTEGRITY"


async def test_play_recognized_passes_too() -> None:
    payload = verdict(appIntegrity={"appRecognitionVerdict": "PLAY_RECOGNIZED"})
    assert (await verifier(payload).verify("token-2", binding=BINDING)).passed


async def test_a_missing_or_oversized_token_is_a_missing_verdict() -> None:
    v = verifier(verdict())
    assert (await v.verify(None, binding=BINDING)).label == "MISSING"
    assert (await v.verify("", binding=BINDING)).label == "MISSING"
    assert (await v.verify("x" * 20_000, binding=BINDING)).label == "MISSING"


@pytest.mark.parametrize(
    ("overrides", "label"),
    [
        ({"requestDetails": {"requestPackageName": "com.attacker"}}, "PACKAGE_MISMATCH"),
        ({"requestDetails": {"requestHash": "other"}}, "REQUEST_HASH_MISMATCH"),
        ({"requestDetails": {"timestampMillis": "nope"}}, "TIMESTAMP_MISSING"),
        (
            {"requestDetails": {"timestampMillis": str(int(NOW.timestamp() * 1000) - 600_000)}},
            "TOKEN_STALE",
        ),
        ({"deviceIntegrity": {"deviceRecognitionVerdict": None}}, "DEVICE_INTEGRITY_EMPTY"),
        ({"deviceIntegrity": {"deviceRecognitionVerdict": []}}, "DEVICE_INTEGRITY_EMPTY"),
        ({"appIntegrity": {"appRecognitionVerdict": "UNEVALUATED"}}, "APP_UNEVALUATED"),
        ({"appIntegrity": {"packageName": "com.attacker.clone"}}, "APP_PACKAGE_MISMATCH"),
        (
            {"appIntegrity": {"certificateSha256Digest": [_digest(b"\x00" * 32)]}},
            "APP_CERTIFICATE_MISMATCH",
        ),
        ({"requestDetails": None}, "REQUEST_MISSING"),
    ],
)
async def test_each_failing_signal_is_refused_with_its_own_label(
    overrides: dict[str, Any], label: str
) -> None:
    result = await verifier(verdict(**overrides)).verify("token", binding=BINDING)
    assert not result.passed
    assert result.label == label


async def test_app_fields_google_omits_are_not_required() -> None:
    """``packageName`` and ``certificateSha256Digest`` are populated only when the app verdict
    is evaluated; when present they must match, when absent the hardware attestation (D-139)
    carries the app identity."""
    payload = verdict(
        appIntegrity={"appRecognitionVerdict": "UNRECOGNIZED_VERSION"},
    )
    del payload["appIntegrity"]["packageName"]
    del payload["appIntegrity"]["certificateSha256Digest"]
    assert (await verifier(payload).verify("token", binding=BINDING)).passed


async def test_a_token_is_accepted_once() -> None:
    v = verifier(verdict())
    assert (await v.verify("same-token", binding=BINDING)).passed
    again = await v.verify("same-token", binding=BINDING)
    assert not again.passed
    assert again.label == "TOKEN_REPLAYED"


async def test_google_outage_is_503_not_a_failed_verdict() -> None:
    with pytest.raises(AppError) as unavailable:
        await verifier(DecodeUnavailable("http_503")).verify("token", binding=BINDING)
    assert unavailable.value.code == ErrorCode.SERVICE_UNAVAILABLE


async def test_a_token_google_rejects_is_a_failed_verdict() -> None:
    result = await verifier(DecodeRejected("http_400")).verify("token", binding=BINDING)
    assert not result.passed
    assert result.label == "TOKEN_REJECTED"


def test_request_hash_is_stable_and_body_sensitive() -> None:
    assert request_hash("post", "/v1/x", b"a") == request_hash("POST", "/v1/x", b"a")
    assert request_hash("POST", "/v1/x", b"a") != request_hash("POST", "/v1/x", b"b")
    assert request_hash("POST", "/v1/x", b"") != request_hash("GET", "/v1/x", b"")
    assert len(request_hash("GET", "/v1/me", b"")) == 43  # base64url SHA-256, no padding


def test_the_summary_never_carries_request_or_token_data() -> None:
    summary = payload_summary(verdict())
    assert "UNLICENSED" in summary
    assert "MEETS_DEVICE_INTEGRITY" in summary
    assert BINDING not in summary
