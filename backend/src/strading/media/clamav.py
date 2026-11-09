"""Malware scanning (D-034): a self-hosted ClamAV ``clamd``, so no third-party credential.

``ClamdScanner`` streams the file over TCP with the ``INSTREAM`` command. Outcomes:

* ``stream: OK``: clean;
* ``stream: <signature> FOUND``: infected (``MALWARE_DETECTED``). A file clamd could not scan
  completely (``Heuristics.Limits.Exceeded``, because ``AlertExceedsMax`` is on) is refused as
  ``SIZE_EXCEEDED``, never passed;
* the stream-size limit: ``SIZE_EXCEEDED``;
* anything else, or no answer: ``TransientError``, so the file is retried and never clean.

In the cloud (D-127, finding F7) clamd runs **inside** the media-processor container
(``media.clamd_runtime``) on a Unix socket and scans the downloaded file **by path**
(``zSCAN``), so a large upload is held once in memory, not twice. Before scanning, the age of
the loaded signatures is checked (``zVERSION``): signatures older than the limit make every scan
a ``TransientError``, so nothing is ever marked clean with stale definitions (fail closed).

A commercial scanner can replace it later behind ``MalwareScanner`` (D-034).
"""

from __future__ import annotations

import asyncio
import logging
import os
import struct
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from strading.media.errors import Rejection, TransientError

_CHUNK = 64 * 1024
_LIMITS_SIGNATURE = "Heuristics.Limits.Exceeded"
_VERSION_CACHE_SECONDS = 300.0
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ScanResult:
    engine: str


class MalwareScanner(Protocol):
    async def scan(self, path: Path) -> ScanResult:
        """Return on a clean result; raise ``Rejection`` or ``TransientError`` otherwise."""
        ...

    async def ping(self) -> None: ...


def signature_date(version: str) -> datetime | None:
    """The signature database date in a ``zVERSION`` answer, e.g.
    ``ClamAV 1.4.3/27812/Sun Nov  8 09:24:02 2026`` (``None`` if it cannot be read)."""
    parts = version.split("/")
    if len(parts) < 3:
        return None
    try:
        return datetime.strptime(" ".join(parts[2].split()), "%a %b %d %H:%M:%S %Y").replace(
            tzinfo=UTC
        )
    except ValueError:
        return None


class ClamdScanner:
    def __init__(
        self,
        host: str | None,
        port: int,
        *,
        timeout_seconds: float = 300.0,
        socket_path: str | None = None,
        scan_by_path: bool = False,
        max_signature_age_hours: int | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout_seconds
        self._socket = socket_path
        self._by_path = scan_by_path
        self._max_age_hours = max_signature_age_hours
        self._checked_at: float | None = None  # never checked: the first scan always checks

    async def _connect(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if self._socket is not None:
            return await asyncio.open_unix_connection(self._socket)
        return await asyncio.open_connection(self._host, self._port)

    async def check_signatures(self, *, now: datetime | None = None) -> datetime:
        """The loaded signature date; ``TransientError`` if unreadable or too old."""
        loaded = signature_date(await self._command(b"zVERSION\0"))
        if loaded is None:
            raise TransientError("clamd signature version unreadable")
        age_hours = ((now or datetime.now(UTC)) - loaded).total_seconds() / 3600
        if self._max_age_hours is not None and age_hours > self._max_age_hours:
            logger.error("clamav_signatures_stale", extra={"age_hours": int(age_hours)})
            raise TransientError("clamd signatures are stale")
        return loaded

    async def _command(self, payload: bytes, path: Path | None = None) -> str:
        try:
            async with asyncio.timeout(self._timeout):
                reader, writer = await self._connect()
                try:
                    writer.write(payload)
                    if path is not None:
                        with path.open("rb") as handle:
                            while chunk := handle.read(_CHUNK):
                                writer.write(struct.pack(">I", len(chunk)) + chunk)
                                await writer.drain()
                        writer.write(struct.pack(">I", 0))
                    await writer.drain()
                    answer = await reader.readuntil(b"\0")
                finally:
                    writer.close()
                    await writer.wait_closed()
        except (
            OSError,
            TimeoutError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
        ) as exc:
            raise TransientError(f"clamd unavailable: {type(exc).__name__}") from None
        return answer.rstrip(b"\0").decode("utf-8", "replace").strip()

    async def ping(self) -> None:
        if await self._command(b"zPING\0") != "PONG":
            raise TransientError("clamd did not answer PONG")

    async def scan(self, path: Path) -> ScanResult:
        if self._max_age_hours is not None and (
            self._checked_at is None or time.monotonic() - self._checked_at > _VERSION_CACHE_SECONDS
        ):
            await self.check_signatures()
            self._checked_at = time.monotonic()
        if self._by_path:
            # clamd reads the worker's own file in the same container (one copy in memory).
            name = os.path.abspath(path)  # noqa: ASYNC240 - no I/O, string work only
            if "\0" in name or "\n" in name:
                raise TransientError("unscannable path")
            raw = await self._command(b"zSCAN " + name.encode() + b"\0")
            answer = raw.removeprefix(f"{name}:").strip()
        else:
            answer = (await self._command(b"zINSTREAM\0", path)).removeprefix("stream:").strip()
        if answer.endswith("OK") and "FOUND" not in answer:
            return ScanResult(engine="clamav")
        if answer.endswith("FOUND"):
            signature = answer.removesuffix("FOUND").strip()
            if signature.startswith(_LIMITS_SIGNATURE):
                raise Rejection("SIZE_EXCEEDED", f"scan limits exceeded: {signature}")
            raise Rejection("MALWARE_DETECTED", f"clamav: {signature}")
        if "size limit exceeded" in answer.lower():
            raise Rejection("SIZE_EXCEEDED", "clamd stream limit exceeded")
        raise TransientError("clamd returned an error")
