"""Outcomes of processing a file that are not success (D-047 item 6).

* ``Rejection``: a deterministic verdict about the file. It is final: the upload, version or
  evidence is rejected with a **public** reason code. ``detail`` is internal (for staff and
  the security log) and never reaches the client.
* ``TransientError``: the file could not be processed right now (scanner or storage down,
  a tool timed out). The event is retried with backoff and becomes ``FAILED`` after the
  maximum number of attempts. Nothing ever becomes clean because of an error.
"""

from __future__ import annotations

from typing import Literal

RejectionCode = Literal[
    "TYPE_NOT_ALLOWED",
    "TYPE_MISMATCH",
    "SIZE_EXCEEDED",
    "EXECUTABLE_CONTENT",
    "POLYGLOT",
    "ARCHIVE_UNSAFE",
    "CORRUPT",
    "MALWARE_DETECTED",
    "MISSING_OBJECT",
]
# Rejections that point at an attack or abuse: audited and sent to the security log.
SECURITY_RELEVANT: frozenset[str] = frozenset(
    {"MALWARE_DETECTED", "EXECUTABLE_CONTENT", "POLYGLOT", "ARCHIVE_UNSAFE"}
)


class Rejection(Exception):  # noqa: N818 - a verdict, not an error
    def __init__(self, code: RejectionCode, detail: str = "", *, scanned: bool = False) -> None:
        self.code = code
        self.detail = detail[:500]
        # True when the malware scan had already passed before the rejection.
        self.scanned = scanned
        super().__init__(code)


class TransientError(Exception):
    """Processing could not complete now; retry later."""
