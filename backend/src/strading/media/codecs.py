"""Stream-codec validation for video uploads (D-065; owner's P6 instruction 11C).

The container type and the extension prove nothing about the streams inside, so the codecs are
read from the file with ``ffprobe`` (through the isolated ``ToolRunner``) and compared with the
upload policy's codec rule for that format:

* at least one video stream, and every video stream uses an allowed codec (``h264``);
* every audio stream uses an allowed codec (``aac``); a video without audio is accepted;
* ``data`` streams (timecode and phone metadata tracks) are ignored; any other stream type
  (subtitles, attachments, unknown) is refused.

A missing rule, an unreadable probe or a disallowed codec rejects the file with the public
``TYPE_NOT_ALLOWED`` or ``CORRUPT`` code; the codec names stay in the internal detail. A missing
``ffprobe`` is a ``TransientError`` (retried, never accepted): the check fails closed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from strading.media.errors import Rejection
from strading.media.fingerprints import DEMUXERS
from strading.media.tools import ToolRunner
from strading.products.policies import CodecRule

_IGNORED_STREAMS = frozenset({"data"})


@dataclass(frozen=True, slots=True)
class Stream:
    kind: str
    codec: str


def parse_streams(output: bytes) -> list[Stream]:
    """The streams in ``ffprobe -show_entries stream=codec_type,codec_name -of json``."""
    try:
        document: Any = json.loads(output.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Rejection("CORRUPT", "codec probe output unreadable") from None
    streams = document.get("streams") if isinstance(document, dict) else None
    if not isinstance(streams, list):
        raise Rejection("CORRUPT", "codec probe found no streams")
    return [
        Stream(str(item.get("codec_type", "")), str(item.get("codec_name", "")))
        for item in streams
        if isinstance(item, dict)
    ]


def check_streams(streams: list[Stream], rule: CodecRule | None) -> None:
    """Raise a ``Rejection`` unless the streams satisfy ``rule`` (see the module docstring)."""
    if rule is None:
        raise Rejection("TYPE_NOT_ALLOWED", "no codec rule for this format")
    videos = [s for s in streams if s.kind == "video"]
    if not videos:
        raise Rejection("TYPE_NOT_ALLOWED", "no video stream")
    for stream in streams:
        if stream.kind == "video" and stream.codec not in rule.video:
            raise Rejection("TYPE_NOT_ALLOWED", f"video codec {stream.codec!r} not allowed")
        if stream.kind == "audio" and stream.codec not in rule.audio:
            raise Rejection("TYPE_NOT_ALLOWED", f"audio codec {stream.codec!r} not allowed")
        if stream.kind not in {"video", "audio"} and stream.kind not in _IGNORED_STREAMS:
            raise Rejection("TYPE_NOT_ALLOWED", f"stream type {stream.kind!r} not allowed")


async def check_codecs(path: Path, mime: str, rule: CodecRule | None, tools: ToolRunner) -> None:
    if rule is None:
        raise Rejection("TYPE_NOT_ALLOWED", "no codec rule for this format")
    demuxer = DEMUXERS.get(mime)
    if demuxer is None:
        raise Rejection("TYPE_NOT_ALLOWED", "no demuxer for this format")
    probe = await tools.run(
        "ffprobe",
        "-v", "error", "-protocol_whitelist", "file", "-f", demuxer,
        "-show_entries", "stream=codec_type,codec_name", "-of", "json",
        str(path),
    )  # fmt: skip
    if probe.returncode != 0:
        raise Rejection("CORRUPT", "codec probe failed")
    check_streams(parse_streams(probe.stdout), rule)
