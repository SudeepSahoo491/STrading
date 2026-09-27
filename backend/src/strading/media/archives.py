"""Archive safety (PDF §73: "control archive extraction, prevent zip bombs/path traversal";
D-034, D-047 item 6).

ZIP is the only container. Nothing is ever extracted to a path taken from the archive:
entries are streamed one at a time into the worker's private temporary directory under
server-generated names, each bounded by its declared size and by the policy's total, then
inspected and deleted. Nothing is ever executed.

Refused (``ARCHIVE_UNSAFE`` unless stated):
* more entries, more nesting, more total uncompressed bytes or a higher compression ratio than
  the ``uploads.rules`` archive limits allow (zip bombs);
* entry names that are absolute, contain ``..``, backslashes, drive letters or NUL, are longer
  than 255 bytes, or collide case-insensitively (path traversal and overwrite tricks);
* symbolic links and encrypted entries (encrypted content cannot be scanned);
* executables, installers and scripts, by content or by name (``EXECUTABLE_CONTENT``),
  including APK/AAB/JAR/MSIX/IPA packages recognized by their manifests;
* for generic archives, inner formats outside ``allowed_inner_formats``.

ZIP-based formats such as EPUB get every check except the inner-format allow-list.
"""

from __future__ import annotations

import re
import shutil
import stat
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from strading.media.errors import Rejection
from strading.media.formats import (
    HEAD_BYTES,
    check_not_executable,
    detect_format,
    validate_structure,
)
from strading.media.registry import FORMATS, GENERIC_ARCHIVE
from strading.products.policies import ArchiveRules

# Only large entries are held to the per-entry ratio: tiny files compress "well" legitimately.
_RATIO_FLOOR_BYTES = 64 * 1024
_MAX_NAME_BYTES = 255
_DRIVE = re.compile(r"^[A-Za-z]:")
_EXECUTABLE_SUFFIXES = frozenset(
    {
        ".exe", ".dll", ".sys", ".scr", ".com", ".cpl", ".ocx", ".msi", ".msp", ".msix",
        ".appx", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf",
        ".wsh", ".hta", ".lnk", ".reg", ".jar", ".apk", ".aab", ".apks", ".xapk", ".dex",
        ".so", ".dylib", ".sh", ".bash", ".zsh", ".csh", ".ksh", ".command", ".py", ".pyc",
        ".pl", ".rb", ".php", ".app", ".dmg", ".pkg", ".deb", ".rpm", ".appimage", ".run",
        ".ipa", ".crx", ".xpi", ".jnlp", ".gadget", ".elf", ".class", ".wasm",
    }
)  # fmt: skip
_PACKAGE_MARKERS = (
    "androidmanifest.xml",
    "classes.dex",
    "meta-inf/manifest.mf",
    "appxmanifest.xml",
    "bundleconfig.pb",
)


@dataclass(slots=True)
class _Budget:
    entries: int = 0
    total_bytes: int = 0
    counter: int = 0
    seen: set[str] = field(default_factory=set)


def _check_name(name: str, seen: set[str]) -> None:
    if not name or "\x00" in name or "\\" in name or len(name.encode("utf-8")) > _MAX_NAME_BYTES:
        raise Rejection("ARCHIVE_UNSAFE", "invalid entry name")
    if name.startswith("/") or _DRIVE.match(name):
        raise Rejection("ARCHIVE_UNSAFE", "absolute entry path")
    if ".." in PurePosixPath(name).parts:
        raise Rejection("ARCHIVE_UNSAFE", "path traversal in entry name")
    key = name.rstrip("/").casefold()
    if key in seen:
        raise Rejection("ARCHIVE_UNSAFE", "duplicate entry name")
    seen.add(key)


def _check_executable_name(name: str) -> None:
    lowered = name.casefold()
    if PurePosixPath(lowered).suffix in _EXECUTABLE_SUFFIXES:
        raise Rejection("EXECUTABLE_CONTENT", "executable or script entry name")
    if lowered.endswith(_PACKAGE_MARKERS) or (
        lowered.startswith("payload/") and ".app/" in lowered
    ):
        raise Rejection("EXECUTABLE_CONTENT", "application package inside the archive")


def inspect_archive(
    path: Path,
    rules: ArchiveRules,
    *,
    workdir: Path,
    generic: bool,
    max_pixels: int,
) -> None:
    """Raise ``Rejection`` unless the archive at ``path`` is safe under ``rules``."""
    budget = _Budget()
    _inspect(
        path, rules, workdir=workdir, generic=generic, depth=1, budget=budget, max_pixels=max_pixels
    )
    archive_bytes = max(path.stat().st_size, 1)
    if budget.total_bytes > _RATIO_FLOOR_BYTES and (
        budget.total_bytes / archive_bytes > rules.max_compression_ratio
    ):
        raise Rejection("ARCHIVE_UNSAFE", "overall compression ratio above the limit")


def _inspect(
    path: Path,
    rules: ArchiveRules,
    *,
    workdir: Path,
    generic: bool,
    depth: int,
    budget: _Budget,
    max_pixels: int,
) -> None:
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise Rejection("ARCHIVE_UNSAFE", f"archive does not parse: {type(exc).__name__}") from None
    with archive:
        infos = archive.infolist()
        budget.entries += len(infos)
        if budget.entries > rules.max_entries:
            raise Rejection("ARCHIVE_UNSAFE", "too many entries")
        seen: set[str] = set()
        for info in infos:
            _check_name(info.filename, seen)
            if info.flag_bits & 0x1:
                raise Rejection("ARCHIVE_UNSAFE", "encrypted entry")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise Rejection("ARCHIVE_UNSAFE", "symbolic link entry")
            if info.is_dir():
                continue
            _check_executable_name(info.filename)
            budget.total_bytes += info.file_size
            if budget.total_bytes > rules.max_total_uncompressed_bytes:
                raise Rejection("ARCHIVE_UNSAFE", "total uncompressed size above the limit")
            if info.file_size > _RATIO_FLOOR_BYTES and (
                info.file_size / max(info.compress_size, 1) > rules.max_compression_ratio
            ):
                raise Rejection("ARCHIVE_UNSAFE", "entry compression ratio above the limit")

            budget.counter += 1
            entry = workdir / f"entry-{depth}-{budget.counter}"  # never the archive's name
            try:
                _extract_bounded(archive, info, entry)
                with entry.open("rb") as handle:
                    check_not_executable(handle.read(HEAD_BYTES))
                if generic:
                    _check_inner(
                        entry,
                        rules,
                        workdir=workdir,
                        depth=depth,
                        budget=budget,
                        max_pixels=max_pixels,
                    )
            finally:
                entry.unlink(missing_ok=True)


def _extract_bounded(archive: zipfile.ZipFile, info: zipfile.ZipInfo, target: Path) -> None:
    written = 0
    try:
        with archive.open(info) as source, target.open("wb") as sink:
            while chunk := source.read(1 << 20):
                written += len(chunk)
                if written > info.file_size:
                    raise Rejection("ARCHIVE_UNSAFE", "entry larger than declared")
                sink.write(chunk)
    except (zipfile.BadZipFile, OSError, EOFError, NotImplementedError) as exc:
        # Bad CRC, truncated data or an unsupported compression method.
        raise Rejection("ARCHIVE_UNSAFE", f"entry does not extract: {type(exc).__name__}") from None


def _check_inner(
    entry: Path,
    rules: ArchiveRules,
    *,
    workdir: Path,
    depth: int,
    budget: _Budget,
    max_pixels: int,
) -> None:
    fmt = detect_format(entry)
    if fmt is None or fmt not in rules.allowed_inner_formats:
        raise Rejection("ARCHIVE_UNSAFE", "inner file type not allowed")
    if FORMATS[fmt].zip_container:
        if depth + 1 > rules.max_depth:
            raise Rejection("ARCHIVE_UNSAFE", "archive nesting too deep")
        nested = workdir / f"nested-{depth}-{budget.counter}"
        nested.mkdir()
        try:
            _inspect(
                entry,
                rules,
                workdir=nested,
                generic=fmt == GENERIC_ARCHIVE,
                depth=depth + 1,
                budget=budget,
                max_pixels=max_pixels,
            )
        finally:
            shutil.rmtree(nested, ignore_errors=True)
        return
    try:
        validate_structure(entry, fmt, max_pixels=max_pixels)
    except Rejection as inner:
        if inner.code == "EXECUTABLE_CONTENT":
            raise
        raise Rejection("ARCHIVE_UNSAFE", f"inner file rejected: {inner.code}") from None
