"""The security log stream (PDF §68; D-038 follow-up).

Security events (sign-in, sign-up, logout, revocation, refresh-token reuse, failed identity
or integrity checks, rate limiting) go to the ``strading.security`` logger with
``log_stream="security"``, so a log sink can route them separately (P12). Records pass
through the same masking formatter as every other log line: no phone numbers, tokens or
OTPs. Audit entries (the tamper-evident record) are written separately by the use cases.
"""

from __future__ import annotations

import logging
from typing import Any

SECURITY_LOGGER = "strading.security"
_logger = logging.getLogger(SECURITY_LOGGER)


def security_event(event: str, *, level: int = logging.INFO, **fields: Any) -> None:
    _logger.log(level, event, extra={"log_stream": "security", "security_event": event, **fields})
