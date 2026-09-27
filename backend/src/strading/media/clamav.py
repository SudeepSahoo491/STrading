"""Malware scanning (D-034): a self-hosted ClamAV ``clamd``, so no third-party credential.

``ClamdScanner`` streams the file over TCP with the ``INSTREAM`` command. Outcomes:

* ``stream: OK``: clean;
* ``stream: <signature> FOUND``: infected (``MALWARE_DETECTED``). A file clamd could not scan
  completely (``Heuristics.Limits.Exceeded``, because ``AlertExceedsMax`` is on) is refused as
  ``SIZE_EXCEEDED``, never passed;
* the stream-size limit: ``SIZE_EXCEEDED``;
* anything else, or no answer: ``TransientError``, so the file is retried and never clean.

A commercial scanner can replace it later behind ``MalwareScanner`` (D-034).
"""

from __future__ import annotations

import asyncio
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from strading.media.errors import Rejection, TransientError

_CHUNK = 64 * 1024
_LIMITS_SIGNATURE = "Heuristics.Limits.Exceeded"


@dataclass(frozen=True, slots=True)
class ScanResult:
    engine: str


class MalwareScanner(Protocol):
    async def scan(self, path: Path) -> ScanResult:
        """Return on a clean result; raise ``Rejection`` or ``TransientError`` otherwise."""
        ...

    async def ping(self) -> None: ...


class ClamdScanner:
    def __init__(self, host: str, port: int, *, timeout_seconds: float = 300.0) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout_seconds

    async def _command(self, payload: bytes, path: Path | None = None) -> str:
        try:
            async with asyncio.timeout(self._timeout):
                reader, writer = await asyncio.open_connection(self._host, self._port)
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
        answer = await self._command(b"zINSTREAM\0", path)
        if answer.endswith("OK") and "FOUND" not in answer:
            return ScanResult(engine="clamav")
        if answer.endswith("FOUND"):
            signature = answer.removeprefix("stream:").removesuffix("FOUND").strip()
            if signature.startswith(_LIMITS_SIGNATURE):
                raise Rejection("SIZE_EXCEEDED", f"scan limits exceeded: {signature}")
            raise Rejection("MALWARE_DETECTED", f"clamav: {signature}")
        if "size limit exceeded" in answer.lower():
            raise Rejection("SIZE_EXCEEDED", "clamd stream limit exceeded")
        raise TransientError("clamd returned an error")
