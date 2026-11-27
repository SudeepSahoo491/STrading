"""Analyze one downloaded file (D-034; D-047 items 5 to 8). Pure of storage and database.

Order (a rejection at any step is final; an error is retried):

1. executables, installers and scripts are refused (``EXECUTABLE_CONTENT``);
2. the type is detected from content; it must equal the declared type, and the file-name
   extension recorded at the upload grant must belong to it (``TYPE_MISMATCH``, D-067)
   and be allowed for this purpose and product type by the upload's policy version
   (``TYPE_NOT_ALLOWED``), within its size limit (``SIZE_EXCEEDED``);
3. the structure must be exactly that format (``POLYGLOT``, ``CORRUPT``); a video's stream
   codecs must match the policy's codec rule (``TYPE_NOT_ALLOWED``, D-065);
4. ZIP containers pass the archive checks (``ARCHIVE_UNSAFE``);
5. SHA-256;
6. ClamAV (``MALWARE_DETECTED``). **Nothing is clean without a completed clean scan;**
7. fingerprints and the preview (product files only; evidence gets SHA-256 only).

Steps 6 and 7 run **at the same time** (2026-11-27, owner: scanning must be fast): the file was
already decoded by step 3, and nothing derived from it is used unless the scan is clean. A scan
rejection or error always wins over a fingerprint rejection. ``timings`` receives each step's
duration in seconds for the ``media_timings`` log line.
"""

from __future__ import annotations

import asyncio
import tempfile
import time
from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass, field
from pathlib import Path

from strading.media.archives import inspect_archive
from strading.media.clamav import MalwareScanner, ScanResult
from strading.media.codecs import check_codecs
from strading.media.errors import Rejection
from strading.media.fingerprints import (
    Fingerprint,
    audio_fingerprint,
    frame_fingerprints,
    image_fingerprint,
    sha256_file,
    video_frames,
)
from strading.media.formats import (
    check_not_executable,
    detect_format,
    read_head,
    validate_structure,
)
from strading.media.previews import IMAGE_PREVIEW_TYPES, VIDEO_PREVIEW_TYPES, make_preview
from strading.media.registry import FORMATS, GENERIC_ARCHIVE, extension_matches
from strading.media.tools import ToolRunner
from strading.products.policies import ArchiveRules, CodecRule


@dataclass(frozen=True, slots=True)
class Analysis:
    mime: str
    size_bytes: int
    sha256: str
    scan_engine: str
    fingerprints: list[Fingerprint] = field(default_factory=list)
    preview: Path | None = None


@dataclass(frozen=True, slots=True)
class FileContext:
    purpose: str
    product_type: str
    declared_type: str
    allowed: Mapping[str, int]
    archives: ArchiveRules | None
    codecs: Mapping[str, CodecRule] = field(default_factory=dict)
    declared_extension: str | None = None


async def analyze(
    path: Path,
    context: FileContext,
    *,
    workdir: Path,
    scanner: MalwareScanner,
    tools: ToolRunner,
    max_pixels: int,
    timings: MutableMapping[str, float] | None = None,
) -> Analysis:
    spent: MutableMapping[str, float] = timings if timings is not None else {}
    started = time.perf_counter()
    size = path.stat().st_size  # noqa: ASYNC240 - metadata of a local temporary file
    check_not_executable(read_head(path))
    mime = detect_format(path)
    if mime is None:
        raise Rejection("TYPE_NOT_ALLOWED", "unrecognized file type")
    if mime != context.declared_type:
        raise Rejection("TYPE_MISMATCH", f"declared {context.declared_type}, detected {mime}")
    if not extension_matches(mime, context.declared_extension):
        raise Rejection("TYPE_MISMATCH", f"extension {context.declared_extension!r} is not {mime}")
    if mime not in context.allowed:
        raise Rejection("TYPE_NOT_ALLOWED", f"{mime} not allowed here")
    if size > context.allowed[mime]:
        raise Rejection("SIZE_EXCEEDED", "above the policy limit")
    validate_structure(path, mime, max_pixels=max_pixels)
    if FORMATS[mime].kind == "video":
        await check_codecs(path, mime, context.codecs.get(mime), tools)
    if FORMATS[mime].zip_container:
        if context.archives is None:
            raise Rejection("ARCHIVE_UNSAFE", "no archive limits in the policy")
        extract_dir = Path(tempfile.mkdtemp(prefix="archive-", dir=workdir))
        inspect_archive(
            path,
            context.archives,
            workdir=extract_dir,
            generic=mime == GENERIC_ARCHIVE,
            max_pixels=max_pixels,
        )
    digest = sha256_file(path)
    spent["validate"] = time.perf_counter() - started

    async def scanned() -> ScanResult:
        begin = time.perf_counter()
        try:
            return await scanner.scan(path)
        finally:
            spent["scan"] = time.perf_counter() - begin

    async def derived() -> tuple[list[Fingerprint], Path | None]:
        begin = time.perf_counter()
        try:
            return await _derivatives(path, mime, context, workdir, tools)
        finally:
            spent["derive"] = time.perf_counter() - begin

    scan, extras = await asyncio.gather(scanned(), derived(), return_exceptions=True)
    if isinstance(scan, BaseException):  # malware or an unavailable scanner decides first
        raise scan
    if isinstance(extras, BaseException):
        if isinstance(extras, Rejection):
            extras.scanned = True  # the file was scanned clean; its content was refused
        raise extras
    prints, preview = extras
    return Analysis(
        mime=mime,
        size_bytes=size,
        sha256=digest,
        scan_engine=scan.engine,
        fingerprints=[Fingerprint(kind="SHA256", value=digest), *prints],
        preview=preview,
    )


async def _derivatives(
    path: Path, mime: str, context: FileContext, workdir: Path, tools: ToolRunner
) -> tuple[list[Fingerprint], Path | None]:
    """Fingerprints and the preview of a product file (evidence gets SHA-256 only). The image
    work runs in a thread so it overlaps the scan."""
    prints: list[Fingerprint] = []
    preview: Path | None = None
    if context.purpose != "PRODUCT_FILE":
        return prints, preview
    kind = FORMATS[mime].kind
    if kind == "image":
        prints.append(await asyncio.to_thread(image_fingerprint, path))
        if context.product_type in IMAGE_PREVIEW_TYPES:
            preview = await asyncio.to_thread(make_preview, path, workdir / "preview.jpg")
    elif kind == "video":
        frames_dir = Path(tempfile.mkdtemp(prefix="frames-", dir=workdir))
        frames = await video_frames(path, mime, tools, frames_dir)
        prints += await asyncio.to_thread(frame_fingerprints, frames)
        if context.product_type in VIDEO_PREVIEW_TYPES:
            preview = await asyncio.to_thread(make_preview, frames[0], workdir / "preview.jpg")
    elif kind == "audio":
        prints.append(await audio_fingerprint(path, tools))
    return prints, preview
