"""Archive safety (PDF §73; D-047 item 6; P4 verification: zip bomb, path traversal)."""

from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

import pytest

from strading.media.archives import inspect_archive
from strading.media.errors import Rejection
from strading.products.policies import ArchiveRules
from tests import media_samples as s

PIXELS = 100_000_000


def rules(**overrides: object) -> ArchiveRules:
    values: dict[str, object] = {
        "allowed_for": ["TEMPLATE"],
        "max_depth": 2,
        "max_entries": 50,
        "max_total_uncompressed_bytes": 200 * 1024 * 1024,
        "max_compression_ratio": 100,
        "allowed_inner_formats": ["image/png", "application/pdf", "application/zip"],
    }
    values.update(overrides)
    return ArchiveRules.model_validate(values)


def check(tmp_path: Path, data: bytes, *, generic: bool = True, **rule_overrides: object) -> None:
    path = s.write(tmp_path / "archive.zip", data)
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    inspect_archive(path, rules(**rule_overrides), workdir=work, generic=generic, max_pixels=PIXELS)


def rejected(tmp_path: Path, data: bytes, **kwargs: object) -> str:
    with pytest.raises(Rejection) as caught:
        check(tmp_path, data, **kwargs)  # type: ignore[arg-type]
    return caught.value.code


def test_a_clean_archive_passes_and_leaves_no_extracted_files(tmp_path: Path) -> None:
    check(tmp_path, s.zip_bytes({"docs/a.png": s.image_bytes(), "b.pdf": s.pdf_bytes()}))
    assert list((tmp_path / "work").iterdir()) == []


def test_zip_bomb_is_rejected(tmp_path: Path) -> None:
    assert rejected(tmp_path, s.zip_bomb()) == "ARCHIVE_UNSAFE"


def test_total_uncompressed_limit(tmp_path: Path) -> None:
    data = s.zip_bytes({"a.png": s.image_bytes()}, compression=zipfile.ZIP_STORED)
    assert rejected(tmp_path, data, max_total_uncompressed_bytes=100) == "ARCHIVE_UNSAFE"


@pytest.mark.parametrize(
    "name", ["../evil.png", "a/../../evil.png", "/etc/evil.png", "C:/evil.png"]
)
def test_path_traversal_and_absolute_names_are_rejected(tmp_path: Path, name: str) -> None:
    assert rejected(tmp_path, s.traversal_zip(name)) == "ARCHIVE_UNSAFE"


@pytest.mark.skipif(
    sys.platform == "win32", reason="zipfile rewrites backslashes on Windows; the worker is Linux"
)
def test_backslash_names_are_rejected(tmp_path: Path) -> None:
    raw = s.zip_bytes({"dirXevil.png": s.image_bytes()}).replace(b"dirXevil", b"dir\\evil")
    assert rejected(tmp_path, raw) == "ARCHIVE_UNSAFE"


def test_long_and_duplicate_names_are_rejected(tmp_path: Path) -> None:
    assert rejected(tmp_path, s.traversal_zip("x" * 300 + ".png")) == "ARCHIVE_UNSAFE"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("A.png", s.image_bytes())
        archive.writestr("a.PNG", s.image_bytes(seed=1))
    assert rejected(tmp_path, buffer.getvalue()) == "ARCHIVE_UNSAFE"


def test_symlinks_and_encrypted_entries_are_rejected(tmp_path: Path) -> None:
    assert rejected(tmp_path, s.symlink_zip()) == "ARCHIVE_UNSAFE"
    assert rejected(tmp_path, s.encrypted_flag_zip()) == "ARCHIVE_UNSAFE"


def test_too_many_entries(tmp_path: Path) -> None:
    data = s.zip_bytes({f"f{i}.png": s.image_bytes() for i in range(5)})
    assert rejected(tmp_path, data, max_entries=3) == "ARCHIVE_UNSAFE"


@pytest.mark.parametrize(
    "entries",
    [
        {"setup.exe": b"anything"},
        {"run.sh": b"echo"},
        {"innocent.png": s.pe_executable()},  # executable content under an image name
        {"lib.so": s.elf_executable()},
    ],
)
def test_executables_inside_archives_are_rejected(
    tmp_path: Path, entries: dict[str, bytes]
) -> None:
    assert rejected(tmp_path, s.zip_bytes(entries)) == "EXECUTABLE_CONTENT"


def test_application_packages_are_rejected(tmp_path: Path) -> None:
    assert rejected(tmp_path, s.apk_like_zip()) == "EXECUTABLE_CONTENT"
    jar = s.zip_bytes({"META-INF/MANIFEST.MF": b"Main-Class: X", "X.class": b"\xca\xfe\xba\xbe"})
    assert rejected(tmp_path, jar) == "EXECUTABLE_CONTENT"


def test_inner_formats_must_be_allowed(tmp_path: Path) -> None:
    assert rejected(tmp_path, s.zip_bytes({"notes.txt": b"plain text"})) == "ARCHIVE_UNSAFE"
    assert rejected(tmp_path, s.zip_bytes({"a.wav": s.wav_bytes()})) == "ARCHIVE_UNSAFE"


def test_inner_polyglots_are_rejected(tmp_path: Path) -> None:
    assert rejected(tmp_path, s.zip_bytes({"a.png": s.polyglot_png_zip()})) == "ARCHIVE_UNSAFE"


def test_nesting_depth(tmp_path: Path) -> None:
    inner = s.zip_bytes({"a.png": s.image_bytes()})
    check(tmp_path, s.zip_bytes({"inner.zip": inner}))  # depth 2 allowed
    deeper = s.zip_bytes({"level2.zip": s.zip_bytes({"level3.zip": inner})})
    assert rejected(tmp_path, deeper) == "ARCHIVE_UNSAFE"


def test_epub_gets_safety_checks_but_not_the_inner_allow_list(tmp_path: Path) -> None:
    check(tmp_path, s.epub_bytes(), generic=False)  # xhtml inside is fine for EPUB
    evil = s.epub_bytes({"../escape.xhtml": b"x"})
    assert rejected(tmp_path, evil, generic=False) == "ARCHIVE_UNSAFE"
    assert (
        rejected(tmp_path, s.epub_bytes({"tool.exe": b"MZ"}), generic=False) == "EXECUTABLE_CONTENT"
    )


def test_a_file_that_is_not_an_archive_is_unsafe(tmp_path: Path) -> None:
    assert rejected(tmp_path, b"PK\x03\x04 not really") == "ARCHIVE_UNSAFE"
