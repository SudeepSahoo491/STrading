"""Play Integrity verification (PDF §45; D-004 for which endpoints require it).

The app sends a Play Integrity token in ``X-Integrity-Token`` on sign-in, sign-up, session
refresh and step-up. P3 builds the interface and a **development stub**:

* ``StubIntegrityVerifier`` accepts exactly the token ``stub-pass`` and rejects everything
  else, including a missing token. Settings refuse the stub outside local/test/dev.
* The real verifier (``play`` mode, D-139) is ``strading.auth.play_integrity.
  PlayIntegrityVerifier``: it decodes tokens through Google's Play Integrity API with the
  service's cloud identity. Without the app's signing-certificate digests it is not built and
  authentication stays unavailable (fail closed). ``binding`` is the request hash the app
  bound into the token (``play_integrity.request_hash``).
"""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from typing import Final, Protocol

MISSING_VERDICT: Final = "MISSING"  # no token was presented
STUB_PASS_TOKEN: Final = "stub-pass"  # noqa: S105 - public dev-stub marker, not a secret
_MAX_TOKEN_LENGTH: Final = 8192


@dataclass(frozen=True, slots=True)
class IntegrityVerdict:
    passed: bool
    label: str  # stored on the session, e.g. "STUB_PASS", "MEETS_DEVICE_INTEGRITY"


class IntegrityVerifier(Protocol):
    async def verify(self, token: str | None, *, binding: str) -> IntegrityVerdict: ...


class StubIntegrityVerifier:
    """Development stand-in. Never used in staging or prod (settings assertion)."""

    def __init__(self, *, allowed: bool) -> None:
        if not allowed:
            raise ValueError("The Play Integrity stub is only allowed in local, test and dev.")

    async def verify(self, token: str | None, *, binding: str) -> IntegrityVerdict:
        del binding  # a real verifier checks the request hash bound into the token
        if token is None or len(token) > _MAX_TOKEN_LENGTH:
            return IntegrityVerdict(passed=False, label=MISSING_VERDICT)
        if hmac.compare_digest(token.encode(), STUB_PASS_TOKEN.encode()):
            return IntegrityVerdict(passed=True, label="STUB_PASS")
        return IntegrityVerdict(passed=False, label="STUB_FAIL")
