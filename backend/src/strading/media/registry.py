"""The format registry: what the detector recognizes (D-047 item 5).

This is a **capability**, not a policy. The ``uploads.rules`` policy (D-048 item 3) chooses
which of these formats each product type accepts and their size limits; it can never name a
format outside this registry.

**The V1 allowlist (owner, D-067).** Whatever the detector can recognize, a V1 policy may only
name ``V1_FORMATS``: JPEG, PNG, WebP, SVG (strictly validated), PDF, MP4 and MKV (both H.264
video + AAC audio, probed) and MP3. Every other recognized format (GIF, WAV, FLAC, Ogg, M4A,
MOV, WebM, EPUB, ZIP, GLB) is detected only so that it is refused with a precise reason. Each
V1 format also has its accepted file-name extensions: the extension, the declared type and the
detected type must all agree.

**There are no executable or installer formats here.** PE, ELF, Mach-O, DEX/APK, JAR, MSI
and scripts are detected and rejected as ``EXECUTABLE_CONTENT``, including inside archives,
so a SOFTWARE product cannot upload executables until the owner answers the rest of Q-024.

Kept free of heavy imports: the consumer API validates policies with it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

FormatKind = Literal["image", "vector", "video", "audio", "document", "archive", "model"]


@dataclass(frozen=True, slots=True)
class FormatSpec:
    mime: str
    kind: FormatKind
    # ZIP containers always get the archive safety checks (D-047 item 6).
    zip_container: bool = False


FORMATS: Final[dict[str, FormatSpec]] = {
    spec.mime: spec
    for spec in (
        FormatSpec("image/jpeg", "image"),
        FormatSpec("image/png", "image"),
        FormatSpec("image/webp", "image"),
        FormatSpec("image/gif", "image"),
        # Vector, never decoded as a raster image; strictly validated XML (D-067).
        FormatSpec("image/svg+xml", "vector"),
        FormatSpec("video/mp4", "video"),
        FormatSpec("video/quicktime", "video"),
        FormatSpec("video/webm", "video"),
        FormatSpec("video/x-matroska", "video"),
        FormatSpec("audio/mpeg", "audio"),
        FormatSpec("audio/wav", "audio"),
        FormatSpec("audio/flac", "audio"),
        FormatSpec("audio/ogg", "audio"),
        FormatSpec("audio/mp4", "audio"),
        FormatSpec("application/pdf", "document"),
        FormatSpec("application/epub+zip", "document", zip_container=True),
        FormatSpec("application/zip", "archive", zip_container=True),
        FormatSpec("model/gltf-binary", "model"),
    )
}
GENERIC_ARCHIVE: Final = "application/zip"

# D-067: the only formats a V1 upload policy may allow, with their accepted extensions.
V1_EXTENSIONS: Final[dict[str, frozenset[str]]] = {
    "image/jpeg": frozenset({".jpg", ".jpeg"}),
    "image/png": frozenset({".png"}),
    "image/webp": frozenset({".webp"}),
    "image/svg+xml": frozenset({".svg"}),
    "application/pdf": frozenset({".pdf"}),
    "video/mp4": frozenset({".mp4"}),
    "video/x-matroska": frozenset({".mkv"}),
    "audio/mpeg": frozenset({".mp3"}),
}
V1_FORMATS: Final[frozenset[str]] = frozenset(V1_EXTENSIONS)
_MAX_FILE_NAME = 255


def file_extension(file_name: str) -> str | None:
    """The lower-case extension of a plain file name (``".jpg"``), or ``None`` when the name
    is unusable: empty, too long, containing a path separator or a control character, or
    without exactly one meaningful extension. The name itself is never stored."""
    name = file_name.strip()
    if not name or len(name) > _MAX_FILE_NAME or "/" in name or "\\" in name:
        return None
    if any(ord(char) < 32 or ord(char) == 127 for char in name):
        return None
    stem, dot, suffix = name.rpartition(".")
    if not dot or not stem.strip(". ") or not suffix or not suffix.isalnum() or len(suffix) > 8:
        return None
    return f".{suffix.lower()}"


def extension_matches(mime: str, extension: str | None) -> bool:
    """Whether a V1 format accepts this extension (unknown formats accept none)."""
    return extension is not None and extension in V1_EXTENSIONS.get(mime, frozenset())


def is_known(mime: str) -> bool:
    return mime in FORMATS
