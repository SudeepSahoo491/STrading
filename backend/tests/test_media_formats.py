"""Content-based type detection, structure validation and executable/polyglot refusal
(D-047 item 5; P4 verification: wrong extension, polyglot, executables)."""

from __future__ import annotations

from pathlib import Path

import pytest

from strading.media.errors import Rejection
from strading.media.formats import (
    check_not_executable,
    detect_format,
    executable_kind,
    validate_structure,
)
from strading.media.registry import FORMATS
from tests import media_samples as s

PIXELS = 100_000_000


@pytest.mark.parametrize(
    ("data", "mime"),
    [
        (s.image_bytes("PNG"), "image/png"),
        (s.image_bytes("JPEG"), "image/jpeg"),
        (s.image_bytes("GIF"), "image/gif"),
        (s.image_bytes("WEBP"), "image/webp"),
        (s.wav_bytes(), "audio/wav"),
        (s.mp4_bytes(), "video/mp4"),
        (s.mp4_bytes(b"qt  "), "video/quicktime"),
        (s.mp4_bytes(b"M4A "), "audio/mp4"),
        (s.pdf_bytes(), "application/pdf"),
        (s.zip_bytes({"a.png": s.image_bytes()}), "application/zip"),
        (s.epub_bytes(), "application/epub+zip"),
        (s.gltf_bytes(), "model/gltf-binary"),
        (s.mp3_bytes(), "audio/mpeg"),
        (b"fLaC" + bytes(40), "audio/flac"),
        (b"OggS" + bytes(40), "audio/ogg"),
        (b"\x1a\x45\xdf\xa3" + b"\x42\x82\x84webm" + bytes(40), "video/webm"),
    ],
)
def test_detection_uses_content_and_every_detected_format_is_registered(
    tmp_path: Path, data: bytes, mime: str
) -> None:
    detected = detect_format(s.write(tmp_path / "upload.bin", data))
    assert detected == mime
    assert detected in FORMATS


@pytest.mark.parametrize(
    "data",
    [
        b"just some text",
        b"<svg xmlns='http://www.w3.org/2000/svg'></svg>",
        b"\x1a\x45\xdf\xa3" + b"matroska" + bytes(40),  # not WebM
        b"\x00\x00\x00\x18ftypheic" + bytes(40),  # HEIC is not in the registry
        b"\xff\xfb\x90\x00" + bytes(10),  # a lone MPEG frame header is not an MP3
        b"",
    ],
)
def test_unknown_content_is_not_detected(tmp_path: Path, data: bytes) -> None:
    assert detect_format(s.write(tmp_path / "f", data)) is None


@pytest.mark.parametrize(
    "data",
    [
        s.pe_executable(),
        s.elf_executable(),
        s.shell_script(),
        b"dex\n035\x00",
        b"\xca\xfe\xba\xbe",
        b"\x00asm\x01",
    ],
)
def test_executables_and_scripts_are_refused(data: bytes) -> None:
    assert executable_kind(data) is not None
    with pytest.raises(Rejection) as caught:
        check_not_executable(data)
    assert caught.value.code == "EXECUTABLE_CONTENT"


def test_registry_has_no_executable_or_installer_formats() -> None:
    """D-047 item 5: SOFTWARE cannot upload executables until Q-024 is answered."""
    forbidden = ("exe", "msdownload", "x-elf", "java-archive", "android", "x-sh", "msi", "wasm")
    assert not any(word in mime for mime in FORMATS for word in forbidden)


@pytest.mark.parametrize(
    ("data", "mime"),
    [
        (s.image_bytes("PNG"), "image/png"),
        (s.image_bytes("JPEG"), "image/jpeg"),
        (s.image_bytes("GIF"), "image/gif"),
        (s.image_bytes("WEBP"), "image/webp"),
        (s.wav_bytes(), "audio/wav"),
        (s.mp4_bytes(), "video/mp4"),
        (s.pdf_bytes(), "application/pdf"),
        (s.zip_bytes({"a.png": s.image_bytes()}), "application/zip"),
        (s.gltf_bytes(), "model/gltf-binary"),
    ],
)
def test_well_formed_files_pass_structure_validation(
    tmp_path: Path, data: bytes, mime: str
) -> None:
    validate_structure(s.write(tmp_path / "f", data), mime, max_pixels=PIXELS)


@pytest.mark.parametrize(
    ("data", "mime", "code"),
    [
        (s.polyglot_png_zip(), "image/png", "POLYGLOT"),
        (s.polyglot_jpeg_zip(), "image/jpeg", "POLYGLOT"),
        (s.png_with_trailing_data(), "image/png", "POLYGLOT"),
        (s.gif_with_script(), "image/gif", "POLYGLOT"),
        (s.pdf_bytes() + b"PK\x03\x04 appended archive", "application/pdf", "POLYGLOT"),
        (
            s.image_bytes("PNG")[:120] + b"%PDF-1.4" + s.image_bytes("PNG")[120:],
            "image/png",
            "POLYGLOT",
        ),
        (s.mp4_bytes() + b"trailing", "video/mp4", "POLYGLOT"),
        (s.wav_bytes() + b"extra-bytes", "audio/wav", "POLYGLOT"),
        (s.gltf_bytes() + b"extra", "model/gltf-binary", "POLYGLOT"),
        (s.zip_bytes({"a.png": s.image_bytes()}) + b"tail", "application/zip", "POLYGLOT"),
        (s.mp3_bytes() + s.zip_bytes({"x": b"y"}), "audio/mpeg", "POLYGLOT"),
        (s.image_bytes("PNG")[:60], "image/png", "CORRUPT"),
        (b"%PDF-1.4\nno end marker", "application/pdf", "CORRUPT"),
        (s.mp4_bytes()[:30], "video/mp4", "CORRUPT"),
    ],
)
def test_polyglots_and_damaged_files_are_rejected(
    tmp_path: Path, data: bytes, mime: str, code: str
) -> None:
    with pytest.raises(Rejection) as caught:
        validate_structure(s.write(tmp_path / "f", data), mime, max_pixels=PIXELS)
    assert caught.value.code == code


def test_image_pixel_bombs_are_refused(tmp_path: Path) -> None:
    path = s.write(tmp_path / "big.png", s.image_bytes("PNG", (400, 300)))
    with pytest.raises(Rejection) as caught:
        validate_structure(path, "image/png", max_pixels=100_000)
    assert caught.value.code == "SIZE_EXCEEDED"


def test_a_declared_type_that_differs_from_the_decoder_is_a_mismatch(tmp_path: Path) -> None:
    # JPEG bytes validated as PNG: the decoder disagrees.
    with pytest.raises(Rejection) as caught:
        validate_structure(
            s.write(tmp_path / "f", s.image_bytes("JPEG")), "image/png", max_pixels=PIXELS
        )
    assert caught.value.code in {"TYPE_MISMATCH", "CORRUPT"}
