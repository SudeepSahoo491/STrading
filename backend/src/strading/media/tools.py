"""Running media parsers safely (D-047 item 6: parser isolation).

``ffmpeg``, ``ffprobe`` and ``fpcalc`` parse untrusted files, so each run:

* uses a fixed argument list and never a shell;
* receives only a local temporary path, never a URL (``ffmpeg`` also gets a forced demuxer
  and ``-protocol_whitelist file``);
* has a wall-clock timeout, and on Linux runs under ``prlimit`` with CPU-time and
  address-space limits;
* has no standard input and bounded output.

A missing tool or a timeout is a ``TransientError``; a non-zero exit means the file does not
decode (``CORRUPT``), decided by the caller.
"""

from __future__ import annotations

import asyncio
import shutil
from dataclasses import dataclass

from strading.media.errors import TransientError

_MAX_OUTPUT = 16 * 1024 * 1024
_MEMORY_LIMIT_BYTES = 3 * 1024**3


@dataclass(frozen=True, slots=True)
class ToolResult:
    returncode: int
    stdout: bytes


class ToolRunner:
    def __init__(self, *, timeout_seconds: float) -> None:
        self._timeout = timeout_seconds
        self._prlimit = shutil.which("prlimit")

    @staticmethod
    def available(name: str) -> bool:
        return shutil.which(name) is not None

    async def run(self, name: str, *args: str) -> ToolResult:
        executable = shutil.which(name)
        if executable is None:
            raise TransientError(f"{name} is not installed")
        argv = [executable, *args]
        if self._prlimit is not None:
            cpu = str(int(self._timeout) + 5)
            argv = [self._prlimit, f"--cpu={cpu}", f"--as={_MEMORY_LIMIT_BYTES}", "--", *argv]
        # Fixed argument list, no shell, local paths only (see the module docstring).
        process = await asyncio.create_subprocess_exec(  # nosemgrep
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        chunks: list[bytes] = []
        try:
            async with asyncio.timeout(self._timeout):
                received = 0
                while process.stdout is not None and (chunk := await process.stdout.read(65_536)):
                    received += len(chunk)
                    if received <= _MAX_OUTPUT:
                        chunks.append(chunk)
                await process.wait()
        except TimeoutError:
            process.kill()
            await process.wait()
            raise TransientError(f"{name} timed out") from None
        return ToolResult(process.returncode or 0, b"".join(chunks))
