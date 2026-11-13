"""Test files built in code: valid samples of each format and the P4 malicious fixtures
(EICAR, zip bomb, path traversal, polyglots, executables). Nothing binary is committed.

The EICAR string is the industry-standard antivirus *test* file: harmless, detected by every
scanner. It is assembled at runtime so the repository itself never contains it.
"""

from __future__ import annotations

import contextlib
import io
import struct
import wave
import zipfile
from pathlib import Path

from PIL import Image

EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + b"EICAR-STANDARD-ANTIVIRUS-" + b"TEST-FILE!$H+H*"


def image_bytes(
    fmt: str = "PNG", size: tuple[int, int] = (64, 48), seed: int = 0, **save: object
) -> bytes:
    """A deterministic patterned image (different seeds give visibly different images)."""
    image = Image.new("RGB", size)
    pixels = image.load()
    assert pixels is not None
    for x in range(size[0]):
        for y in range(size[1]):
            pixels[x, y] = (
                (x * 4 + seed * 37) % 256,
                (y * 5 + seed * 11) % 256,
                ((x ^ y) * 3 + seed) % 256,
            )
    buffer = io.BytesIO()
    image.save(buffer, format=fmt, **save)
    return buffer.getvalue()


def smooth_image(fmt: str = "PNG", size: tuple[int, int] = (256, 192), seed: int = 0) -> bytes:
    """A smooth, photo-like image (soft gradients and shapes): what pHash is designed for."""
    from PIL import ImageDraw, ImageFilter  # noqa: PLC0415

    width, height = size
    image = Image.new("RGB", size)
    draw = ImageDraw.Draw(image)
    for y in range(height):
        shade = int(255 * y / height)
        draw.line([(0, y), (width, y)], fill=(shade, (shade + seed * 40) % 256, 255 - shade))
    for index in range(3):
        x = (seed * 53 + index * 71) % (width - 60)
        y = (seed * 29 + index * 47) % (height - 60)
        draw.ellipse([x, y, x + 60, y + 60], fill=((index * 90 + seed * 30) % 256, 40, 200))
    image = image.filter(ImageFilter.GaussianBlur(2))
    buffer = io.BytesIO()
    image.save(buffer, format=fmt)
    return buffer.getvalue()


def epub_with_eicar() -> bytes:
    """An EPUB carrying the EICAR test file as a member: malware hidden inside an allowed
    container. It passes the archive safety checks, so only the malware scanner (which
    unpacks ZIP members) can stop it. EICAR must start its own file to be matched."""
    return epub_bytes({"OEBPS/notes.txt": EICAR})


def pdf_with_eicar() -> bytes:
    """A PDF (a V1 format, D-067) whose embedded-file stream is the EICAR test file: malware
    hidden inside an allowed format. The structure checks pass, so only the malware scanner
    (which extracts PDF streams; EICAR must start its own extracted stream) can stop it."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R /Names << /EmbeddedFiles 4 0 R >> >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 10 10] >>",
        b"<< /Names [(notes.txt) 5 0 R] >>",
        b"<< /Type /Filespec /F (notes.txt) /EF << /F 6 0 R >> >>",
        b"<< /Type /EmbeddedFile /Length "
        + str(len(EICAR)).encode()
        + b" >>\nstream\n"
        + EICAR
        + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n".encode()
    out += b"%%EOF\n"
    return bytes(out)


SVG_CLEAN = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
    b'<rect width="10" height="10" fill="#123456"/></svg>'
)
SVG_SCRIPT = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


def eicar_blocked_by_host(directory: Path, payload: bytes = EICAR) -> bool:
    """True where the host's antivirus refuses to write ``payload`` (e.g. Microsoft Defender).

    Such hosts already prove the point; the EICAR tests then run in CI (Linux) and in the
    media containers (``docker compose --profile media``).
    """
    probe = directory / "eicar-probe.bin"
    try:
        probe.write_bytes(payload)
        return probe.read_bytes() != payload
    except OSError:
        return True
    finally:
        with contextlib.suppress(OSError):
            probe.unlink(missing_ok=True)


def jpeg_with_gps() -> bytes:
    image = Image.open(io.BytesIO(image_bytes("PNG", (200, 150))))
    exif = Image.Exif()
    exif[0x010F] = "Test Camera Maker"  # Make
    gps = {1: "N", 2: (12.0, 58.0, 0.0), 3: "E", 4: (77.0, 35.0, 0.0)}
    exif[0x8825] = gps  # GPSInfo
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", exif=exif)
    return buffer.getvalue()


def pdf_bytes() -> bytes:
    body = (
        b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        b"2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\n"
        b"trailer<</Root 1 0 R>>\n%%EOF\n"
    )
    return body


def wav_bytes(frames: int = 800) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(bytes(frames * 2))
    return buffer.getvalue()


def _box(kind: bytes, payload: bytes = b"") -> bytes:
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def mp4_bytes(brand: bytes = b"isom") -> bytes:
    """Structurally valid ISO-BMFF boxes (not decodable video)."""
    return (
        _box(b"ftyp", brand + b"\x00\x00\x02\x00" + brand)
        + _box(b"moov", _box(b"mvhd", bytes(100)))
        + _box(b"mdat", bytes(64))
    )


def gltf_bytes() -> bytes:
    json_chunk = b'{"asset":{"version":"2.0"}}  '
    chunk = struct.pack("<I4s", len(json_chunk), b"JSON") + json_chunk
    return struct.pack("<4sII", b"glTF", 2, 12 + len(chunk)) + chunk


def mp3_bytes(frames: int = 5) -> bytes:
    # MPEG-1 Layer III, 128 kbit/s, 44.1 kHz, no padding: 417-byte frames.
    header = bytes([0xFF, 0xFB, 0x90, 0x00])
    return (header + bytes(417 - 4)) * frames


def zip_bytes(entries: dict[str, bytes], *, compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def epub_bytes(extra: dict[str, bytes] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(zipfile.ZipInfo("mimetype"), b"application/epub+zip")
        archive.writestr("META-INF/container.xml", b"<container/>")
        archive.writestr(
            "OEBPS/chapter.xhtml", b"<html><body>Hello</body></html>", zipfile.ZIP_DEFLATED
        )
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


def zip_bomb(uncompressed_mb: int = 20) -> bytes:
    """Highly compressible content: ratio about 1000:1."""
    return zip_bytes({"zeros.png": bytes(uncompressed_mb * 1024 * 1024)})


def traversal_zip(name: str = "../../etc/evil.png") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(zipfile.ZipInfo(name), image_bytes())
    return buffer.getvalue()


def symlink_zip() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        info = zipfile.ZipInfo("link.png")
        info.external_attr = 0o120777 << 16
        archive.writestr(info, b"/etc/passwd")
    return buffer.getvalue()


def encrypted_flag_zip() -> bytes:
    data = bytearray(zip_bytes({"secret.png": image_bytes()}, compression=zipfile.ZIP_STORED))
    # Set the "encrypted" flag in the local and central headers.
    for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        position = data.find(signature)
        flags = struct.unpack("<H", data[position + offset : position + offset + 2])[0] | 0x1
        data[position + offset : position + offset + 2] = struct.pack("<H", flags)
    return bytes(data)


def polyglot_png_zip() -> bytes:
    return image_bytes("PNG") + zip_bytes({"payload.txt": b"hidden"})


def polyglot_jpeg_zip() -> bytes:
    return image_bytes("JPEG") + zip_bytes({"payload.txt": b"hidden"})


def png_with_trailing_data() -> bytes:
    return image_bytes("PNG") + b"<html>trailing</html>"


def gif_with_script() -> bytes:
    """A valid GIF whose comment block carries a script tag near the header (GIFAR-style)."""
    return image_bytes("GIF", comment=b"<script>alert(1)</script>")


def pe_executable() -> bytes:
    return b"MZ" + bytes(58) + struct.pack("<I", 64) + b"PE\x00\x00" + bytes(200)


def elf_executable() -> bytes:
    return b"\x7fELF\x02\x01\x01" + bytes(120)


def shell_script() -> bytes:
    return b"#!/bin/sh\necho pwned\n"


def apk_like_zip() -> bytes:
    return zip_bytes(
        {"AndroidManifest.xml": b"<manifest/>", "classes.dex": b"dex\n035" + bytes(64)}
    )


def write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path
