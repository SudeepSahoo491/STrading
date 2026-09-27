"""The format registry: what the detector recognizes (D-047 item 5).

This is a **capability**, not a policy. The ``uploads.rules`` policy (D-048 item 3) chooses
which of these formats each product type accepts and their size limits; it can never name a
format outside this registry.

**There are no executable or installer formats here.** PE, ELF, Mach-O, DEX/APK, JAR, MSI
and scripts are detected and rejected as ``EXECUTABLE_CONTENT``, including inside archives,
so a SOFTWARE product cannot upload executables until the owner answers the rest of Q-024.

Kept free of heavy imports: the consumer API validates policies with it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

FormatKind = Literal["image", "video", "audio", "document", "archive", "model"]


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
        FormatSpec("video/mp4", "video"),
        FormatSpec("video/quicktime", "video"),
        FormatSpec("video/webm", "video"),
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


def is_known(mime: str) -> bool:
    return mime in FORMATS
