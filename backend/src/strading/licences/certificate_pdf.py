"""A minimal, deterministic single-page PDF for licence certificates (owner decision D-072).

Written here instead of adding a PDF library: the certificate is a fixed list of labelled
lines, and a few dozen lines of code are easier to review than a new dependency. The output
is byte-for-byte reproducible for the same licence state (no creation date, no random ID), so
its SHA-256 can be recorded and compared.

Text uses the standard Helvetica font with WinAnsi (cp1252) encoding. A character outside it
(for example a Devanagari product title) is printed as ``?``; the product ID beside the title
always identifies the product exactly. Embedding a Unicode font is a later improvement.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

_PAGE_WIDTH: Final = 595  # A4 in points
_PAGE_HEIGHT: Final = 842
_MARGIN: Final = 56


def _pdf_text(value: str) -> str:
    encoded = value.encode("cp1252", errors="replace").decode("latin-1")
    escaped = encoded.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    # Control characters never reach a content stream.
    return "".join(ch if ch >= " " else " " for ch in escaped)


def _wrap(value: str, width: int) -> list[str]:
    if len(value) <= width:
        return [value]
    return [value[i : i + width] for i in range(0, len(value), width)]


def render_certificate(title: str, rows: Sequence[tuple[str, str]], footer: Sequence[str]) -> bytes:
    """``rows`` are ``(label, value)`` pairs; long values (hashes) wrap onto more lines."""
    lines: list[str] = [
        "BT",
        f"/F2 18 Tf {_MARGIN} {_PAGE_HEIGHT - 80} Td ({_pdf_text(title)}) Tj",
        "ET",
    ]
    y = _PAGE_HEIGHT - 130
    for label, value in rows:
        lines += ["BT", f"/F2 10 Tf {_MARGIN} {y} Td ({_pdf_text(label)}) Tj", "ET"]
        for part in _wrap(value, 64):
            lines += ["BT", f"/F1 10 Tf {_MARGIN + 170} {y} Td ({_pdf_text(part)}) Tj", "ET"]
            y -= 14
        y -= 8
    y -= 10
    for note in footer:
        for part in _wrap(note, 95):
            lines += ["BT", f"/F1 8 Tf {_MARGIN} {y} Td ({_pdf_text(part)}) Tj", "ET"]
            y -= 11
    stream = "\n".join(lines).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_PAGE_WIDTH} {_PAGE_HEIGHT}] "
            "/Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>"
        ).encode("latin-1"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(out)
