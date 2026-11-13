"""Content-based type detection and structural validation (PDF §44, §73; D-047 item 5).

The file extension and the client's declared type are never trusted:

1. ``check_not_executable``: executables, installers and scripts (PE, ELF, Mach-O, Java
   class, DEX, OLE/MSI, WebAssembly, ``#!`` scripts) are rejected as ``EXECUTABLE_CONTENT``.
2. ``detect_format``: magic bytes identify one format of the registry, or nothing.
3. ``validate_structure``: the file must parse as that format and **end where the format
   ends**. Data appended after the end marker, or a second format's signature where it does
   not belong (a ZIP directory at the end of an image, a PDF header in a non-PDF, HTML or
   script markers), is rejected as ``POLYGLOT``; a file that does not parse is ``CORRUPT``.

Only headers, trailers and box/chunk tables are read here (seeks, not whole-file reads);
images are fully decoded by Pillow with an explicit pixel limit.
"""

from __future__ import annotations

import re
import struct
import zipfile
from pathlib import Path

from strading.media.errors import Rejection

HEAD_BYTES = 4096
_TAIL_BYTES = 65_536 + 22  # the ZIP end-of-central-directory record plus a maximal comment

_EXECUTABLE_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"MZ", "PE/DOS executable"),
    (b"\x7fELF", "ELF executable"),
    (b"\xfe\xed\xfa\xce", "Mach-O executable"),
    (b"\xfe\xed\xfa\xcf", "Mach-O executable"),
    (b"\xce\xfa\xed\xfe", "Mach-O executable"),
    (b"\xcf\xfa\xed\xfe", "Mach-O executable"),
    (b"\xca\xfe\xba\xbe", "Mach-O universal binary or Java class"),
    (b"dex\n", "Android DEX"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "OLE compound file (MSI or macro document)"),
    (b"\x00asm", "WebAssembly module"),
    (b"#!", "script"),
)
# Markers that make an image or media file render as markup somewhere (content sniffing).
_MARKUP = re.compile(rb"(?i)<(script|html|\?php|svg|iframe)[\s>/]")
_VIDEO_BRANDS = frozenset(
    {
        b"isom", b"iso2", b"iso3", b"iso4", b"iso5", b"iso6", b"iso7", b"iso8", b"iso9",
        b"mp41", b"mp42", b"avc1", b"dash", b"M4V ", b"M4VH", b"M4VP", b"MSNV", b"mmp4",
        b"f4v ",
    }
)  # fmt: skip
_AUDIO_BRANDS = frozenset({b"M4A ", b"M4B ", b"M4P ", b"F4A "})

# MPEG audio frame header tables (kbit/s; sample rates in Hz).
_BITRATES = {
    (1, 1): (0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448),
    (1, 2): (0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),
    (1, 3): (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    (2, 1): (0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256),
    (2, 2): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
    (2, 3): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
_SAMPLE_RATES = {1: (44100, 48000, 32000), 2: (22050, 24000, 16000), 25: (11025, 12000, 8000)}


def read_head(path: Path, size: int = HEAD_BYTES) -> bytes:
    with path.open("rb") as handle:
        return handle.read(size)


def _read_tail(path: Path, size: int = _TAIL_BYTES) -> tuple[bytes, int]:
    total = path.stat().st_size
    with path.open("rb") as handle:
        handle.seek(max(0, total - size))
        return handle.read(), total


def executable_kind(head: bytes) -> str | None:
    for magic, label in _EXECUTABLE_MAGIC:
        if head.startswith(magic):
            return label
    return None


def check_not_executable(head: bytes) -> None:
    label = executable_kind(head)
    if label is not None:
        raise Rejection("EXECUTABLE_CONTENT", label)


# ------------------------------------------------------------------------ detection
def _mp3_frame_length(header: bytes) -> int | None:
    if len(header) < 4 or header[0] != 0xFF or header[1] & 0xE0 != 0xE0:
        return None
    version_bits = (header[1] >> 3) & 0x03
    layer_bits = (header[1] >> 1) & 0x03
    if version_bits == 1 or layer_bits == 0:
        return None
    version = {3: 1, 2: 2, 0: 25}[version_bits]
    layer = 4 - layer_bits
    bitrate_index = header[2] >> 4
    rate_index = (header[2] >> 2) & 0x03
    if bitrate_index in (0, 15) or rate_index == 3:
        return None
    bitrate = _BITRATES[(1 if version == 1 else 2, layer)][bitrate_index] * 1000
    sample_rate = _SAMPLE_RATES[version][rate_index]
    padding = (header[2] >> 1) & 0x01
    if layer == 1:
        return (12 * bitrate // sample_rate + padding) * 4
    if layer == 3 and version != 1:
        return 72 * bitrate // sample_rate + padding
    return 144 * bitrate // sample_rate + padding


def _is_mp3(path: Path, head: bytes) -> bool:
    offset = 0
    if head.startswith(b"ID3") and len(head) >= 10:
        size = 0
        for byte in head[6:10]:
            if byte & 0x80:
                return False
            size = (size << 7) | byte
        offset = 10 + size
    with path.open("rb") as handle:
        for _ in range(3):  # three consecutive valid frames
            handle.seek(offset)
            length = _mp3_frame_length(handle.read(4))
            if not length or length < 4:
                return False
            offset += length
    return True


def _zip_flavour(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            first = infos[0] if infos else None
            if (
                first is not None
                and first.filename == "mimetype"
                and first.file_size <= 64
                and archive.read(first) == b"application/epub+zip"
            ):
                return "application/epub+zip"
    except (zipfile.BadZipFile, OSError, KeyError, ValueError, RuntimeError):
        return "application/zip"  # validate_structure reports the damage
    return "application/zip"


def detect_format(path: Path) -> str | None:  # noqa: PLR0911, PLR0912 - one branch per format
    """The registry format these bytes are, or ``None``. Never uses names or declared types."""
    head = read_head(path, 64)
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return "audio/wav"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand == b"qt  ":
            return "video/quicktime"
        if brand in _AUDIO_BRANDS:
            return "audio/mp4"
        if brand in _VIDEO_BRANDS:
            return "video/mp4"
        return None
    if head.startswith(b"\x1a\x45\xdf\xa3"):  # EBML: the DocType names the flavour
        if b"webm" in head:
            return "video/webm"
        return "video/x-matroska" if b"matroska" in head else None
    if head.startswith(b"fLaC"):
        return "audio/flac"
    if head.startswith(b"OggS"):
        return "audio/ogg"
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return _zip_flavour(path)
    if head.startswith(b"glTF") and len(head) >= 12 and struct.unpack("<I", head[4:8])[0] == 2:
        return "model/gltf-binary"
    if (head.startswith(b"ID3") or head[:1] == b"\xff") and _is_mp3(path, read_head(path)):
        return "audio/mpeg"
    if _is_svg(read_head(path)):
        return "image/svg+xml"
    return None


_XML_PROLOGUE = re.compile(r"\A(?:\s+|<\?xml[^>]*\?>|<!--.*?-->|<!DOCTYPE[^>]*>)*", re.DOTALL)


def _is_svg(head: bytes) -> bool:
    """XML whose first element is ``<svg`` (after a declaration, comments or a DOCTYPE, which
    validation then refuses). Text that is not UTF-8 is not an SVG here."""
    try:
        text = head.removeprefix(b"\xef\xbb\xbf").decode("utf-8")
    except UnicodeDecodeError:
        return False
    match = _XML_PROLOGUE.match(text)
    rest = text[match.end() if match else 0 :]
    return rest.startswith("<svg") and rest[4:5] in (" ", ">", "\n", "\r", "\t", "/")


# ----------------------------------------------------------------------- validation
def _trailing_zip(tail: bytes, total: int) -> bool:
    """A structurally valid ZIP end-of-central-directory record ending the file."""
    base = total - len(tail)
    position = tail.rfind(b"PK\x05\x06")
    while position != -1:
        if position + 22 <= len(tail):
            comment_length = struct.unpack("<H", tail[position + 20 : position + 22])[0]
            if base + position + 22 + comment_length == total:
                return True
        position = tail.rfind(b"PK\x05\x06", 0, position)
    return False


def _no_foreign_markers(path: Path, mime: str) -> None:
    head = read_head(path, 1024)
    if mime != "application/pdf" and b"%PDF-" in head:
        raise Rejection("POLYGLOT", "PDF header inside another format")
    if _MARKUP.search(head):
        raise Rejection("POLYGLOT", "markup or script marker in the file header")
    tail, total = _read_tail(path)
    if _trailing_zip(tail, total):
        raise Rejection("POLYGLOT", "ZIP archive appended to the file")


def _png_end(path: Path) -> None:
    total = path.stat().st_size
    with path.open("rb") as handle:
        handle.seek(8)
        while True:
            header = handle.read(8)
            if len(header) < 8:
                raise Rejection("CORRUPT", "PNG ends before IEND")
            length, chunk = struct.unpack(">I4s", header)
            if handle.tell() + length + 4 > total:
                raise Rejection("CORRUPT", "PNG chunk overruns the file")
            handle.seek(length + 4, 1)
            if chunk == b"IEND":
                break
        if handle.tell() != total:
            raise Rejection("POLYGLOT", "data after the PNG end")


def _riff_size(path: Path, label: str) -> None:
    total = path.stat().st_size
    declared = struct.unpack("<I", read_head(path, 8)[4:8])[0] + 8
    if total > declared + (declared & 1):  # a RIFF chunk may carry one pad byte
        raise Rejection("POLYGLOT", f"data after the {label} RIFF chunk")
    if total < declared:
        raise Rejection("CORRUPT", f"{label} shorter than its RIFF size")


def _iso_bmff(path: Path) -> None:
    total = path.stat().st_size
    seen: set[bytes] = set()
    with path.open("rb") as handle:
        position = 0
        while position < total:
            handle.seek(position)
            header = handle.read(8)
            if len(header) < 8:
                raise Rejection("POLYGLOT", "trailing bytes after the last box")
            size, box = struct.unpack(">I4s", header)
            if size == 1:
                large = handle.read(8)
                if len(large) < 8:
                    raise Rejection("CORRUPT", "truncated box header")
                size = struct.unpack(">Q", large)[0]
            elif size == 0:
                size = total - position
            if size < 8 or position + size > total:
                if b"moov" in seen:  # a complete movie followed by bytes that are not a box
                    raise Rejection("POLYGLOT", "data after the last box")
                raise Rejection("CORRUPT", "box overruns the file")
            seen.add(box)
            position += size
    if b"moov" not in seen:
        raise Rejection("CORRUPT", "no movie header")


def _pdf_end(path: Path) -> None:
    tail, _ = _read_tail(path, 2048)
    if not tail.rstrip(b" \t\r\n\x00").endswith(b"%%EOF"):
        raise Rejection("POLYGLOT" if b"%%EOF" in tail else "CORRUPT", "data after the PDF end")


def _zip_end(path: Path) -> None:
    tail, total = _read_tail(path)
    if not _trailing_zip(tail, total):
        raise Rejection("POLYGLOT", "data after the ZIP end")
    try:
        with zipfile.ZipFile(path) as archive:
            archive.infolist()
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise Rejection("CORRUPT", f"ZIP does not parse: {type(exc).__name__}") from None


def _gltf(path: Path) -> None:
    total = path.stat().st_size
    declared = struct.unpack("<I", read_head(path, 12)[8:12])[0]
    if declared != total:
        raise Rejection("POLYGLOT" if total > declared else "CORRUPT", "glTF length mismatch")


def _image(path: Path, mime: str, max_pixels: int) -> None:
    from PIL import Image, UnidentifiedImageError  # noqa: PLC0415 - worker-only dependency

    expected = {"image/jpeg": "JPEG", "image/png": "PNG", "image/gif": "GIF", "image/webp": "WEBP"}

    def check(image: Image.Image) -> None:
        if image.format != expected[mime]:
            raise Rejection("TYPE_MISMATCH", f"decoder sees {image.format}")
        width, height = image.size
        if width * height > max_pixels:
            raise Rejection("SIZE_EXCEEDED", "image pixel count above the limit")

    try:
        with Image.open(path) as image:
            check(image)
            image.verify()
        with Image.open(path) as image:
            image.load()
    except Rejection:
        raise
    except Image.DecompressionBombError:
        raise Rejection("SIZE_EXCEEDED", "decompression bomb") from None
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, struct.error) as exc:
        raise Rejection("CORRUPT", f"image does not decode: {type(exc).__name__}") from None
    if mime == "image/jpeg":
        tail, _ = _read_tail(path, 1 << 20)
        if not tail.rstrip(b"\x00").endswith(b"\xff\xd9"):
            raise Rejection("POLYGLOT", "data after the JPEG end")
    elif mime == "image/png":
        _png_end(path)
    elif mime == "image/gif":
        tail, _ = _read_tail(path, 64)
        if not tail.rstrip(b"\x00").endswith(b"\x3b"):
            raise Rejection("POLYGLOT", "data after the GIF trailer")
    elif mime == "image/webp":
        _riff_size(path, "WebP")


def _svg(path: Path) -> None:
    from strading.media.svg import validate_svg  # noqa: PLC0415 - worker-only dependency

    head = read_head(path, 1024)
    if b"%PDF-" in head:
        raise Rejection("POLYGLOT", "PDF header inside an SVG")
    tail, total = _read_tail(path)
    if _trailing_zip(tail, total):
        raise Rejection("POLYGLOT", "ZIP archive appended to the SVG")
    validate_svg(path)


def validate_structure(path: Path, mime: str, *, max_pixels: int) -> None:
    """Raise ``Rejection`` unless the file is exactly one well-formed ``mime``."""
    if mime == "image/svg+xml":  # markup by nature: its own strict validator (D-067)
        _svg(path)
        return
    zip_based = mime in ("application/zip", "application/epub+zip")
    if not zip_based:
        _no_foreign_markers(path, mime)
    if mime.startswith("image/"):
        _image(path, mime, max_pixels)
    elif mime == "audio/wav":
        _riff_size(path, "WAV")
    elif mime in ("video/mp4", "video/quicktime", "audio/mp4"):
        _iso_bmff(path)
    elif mime == "application/pdf":
        _pdf_end(path)
    elif zip_based:
        _zip_end(path)
    elif mime == "model/gltf-binary":
        _gltf(path)
    # WebM, MKV, FLAC, Ogg and MP3 have no end marker: the foreign-marker checks above apply and
    # the decoders (fingerprints) must accept the file.
