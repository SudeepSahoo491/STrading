"""ClamAV client protocol, the analysis pipeline with a fake scanner, URL signing, storage
settings and log masking of signed URLs (D-034; D-047 items 3, 5, 6 and 20)."""

from __future__ import annotations

import asyncio
import struct
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from pydantic import SecretStr, ValidationError

from strading.auth.tokens import generate_signing_key_pem
from strading.core.config import Settings
from strading.core.masking import mask_text
from strading.media.clamav import ClamdScanner, ScanResult, signature_date
from strading.media.errors import Rejection, TransientError
from strading.media.pipeline import Analysis, FileContext, analyze
from strading.media.registry import V1_EXTENSIONS
from strading.media.settings import MediaSettings
from strading.media.tools import ToolRunner
from strading.products.policies import ArchiveRules
from strading.storage.services import build_storage_services
from strading.storage.signing import (
    CONTENT_LENGTH_RANGE,
    IamUrlSigner,
    LocalRsaUrlSigner,
    generate_rsa_signing_key_pem,
    load_rsa_signing_key,
)
from tests import media_samples as s
from tests.conftest import make_settings

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# ------------------------------------------------------------------------ fake clamd
async def _fake_clamd(answer: Callable[[bytes], bytes]) -> AsyncIterator[int]:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        command = await reader.readuntil(b"\0")
        if command == b"zPING\0":
            writer.write(b"PONG\0")
        else:
            data = b""
            while True:
                size = struct.unpack(">I", await reader.readexactly(4))[0]
                if size == 0:
                    break
                data += await reader.readexactly(size)
            writer.write(answer(data))
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield port
    finally:
        server.close()
        await server.wait_closed()


def _verdict(data: bytes) -> bytes:
    if s.EICAR in data:
        return b"stream: Eicar-Test-Signature FOUND\0"
    if data.startswith(b"LIMIT"):
        return b"stream: Heuristics.Limits.Exceeded.MaxFileSize FOUND\0"
    if data.startswith(b"BIG"):
        return b"INSTREAM size limit exceeded. ERROR\0"
    if data.startswith(b"ERR"):
        return b"stream: Can't allocate memory ERROR\0"
    return b"stream: OK\0"


@pytest.fixture
async def clamd_port() -> AsyncIterator[int]:
    async for port in _fake_clamd(_verdict):
        yield port


async def test_clamd_client_protocol(tmp_path: Path, clamd_port: int) -> None:
    scanner = ClamdScanner("127.0.0.1", clamd_port, timeout_seconds=5)
    await scanner.ping()
    big_clean = s.write(tmp_path / "clean", b"clean" * 50_000)  # several INSTREAM chunks
    assert await scanner.scan(big_clean) == ScanResult(engine="clamav")
    cases = {b"x" + s.EICAR: "MALWARE_DETECTED", b"LIMIT": "SIZE_EXCEEDED", b"BIG": "SIZE_EXCEEDED"}
    for data, code in cases.items():
        with pytest.raises(Rejection) as caught:
            await scanner.scan(s.write(tmp_path / "f", data))
        assert caught.value.code == code
    with pytest.raises(TransientError):
        await scanner.scan(s.write(tmp_path / "e", b"ERR"))


def _path_verdict(command: bytes, version: bytes) -> bytes:
    if command == b"zVERSION\0":
        return version
    name = command.removeprefix(b"zSCAN ").rstrip(b"\0")
    data = Path(name.decode()).read_bytes()
    if s.EICAR in data:
        return name + b": Eicar-Test-Signature FOUND\0"
    return name + b": OK\0"


async def _fake_path_clamd(version: bytes) -> AsyncIterator[int]:
    """A clamd that answers zVERSION and zSCAN <path> (the in-container cloud mode, F7)."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(_path_verdict(await reader.readuntil(b"\0"), version))
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    try:
        yield server.sockets[0].getsockname()[1]
    finally:
        server.close()
        await server.wait_closed()


def _version_for(when: datetime) -> bytes:
    return f"ClamAV 1.4.3/27812/{when.strftime('%a %b %d %H:%M:%S %Y')}\0".encode()


async def test_scan_by_path_with_fresh_signatures(tmp_path: Path) -> None:
    fresh = _version_for(datetime.now(UTC) - timedelta(hours=3))
    async for port in _fake_path_clamd(fresh):
        scanner = ClamdScanner(
            "127.0.0.1", port, timeout_seconds=5, scan_by_path=True, max_signature_age_hours=48
        )
        assert await scanner.scan(s.write(tmp_path / "ok", b"clean")) == ScanResult("clamav")
        with pytest.raises(Rejection) as caught:
            await scanner.scan(s.write(tmp_path / "bad", b"x" + s.EICAR))
        assert caught.value.code == "MALWARE_DETECTED"


async def test_stale_signatures_never_give_a_clean_result(tmp_path: Path) -> None:
    stale = _version_for(datetime.now(UTC) - timedelta(hours=60))
    async for port in _fake_path_clamd(stale):
        scanner = ClamdScanner(
            "127.0.0.1", port, timeout_seconds=5, scan_by_path=True, max_signature_age_hours=48
        )
        with pytest.raises(TransientError, match="stale"):
            await scanner.scan(s.write(tmp_path / "ok", b"clean"))


async def test_unreadable_signature_version_is_transient(tmp_path: Path) -> None:
    async for port in _fake_path_clamd(b"ClamAV 1.4.3\0"):
        scanner = ClamdScanner("127.0.0.1", port, scan_by_path=True, max_signature_age_hours=48)
        with pytest.raises(TransientError):
            await scanner.scan(s.write(tmp_path / "ok", b"clean"))


def test_signature_date_parsing() -> None:
    parsed = signature_date("ClamAV 1.4.3/27812/Sun Nov  8 09:24:02 2026")
    assert parsed == datetime(2026, 11, 8, 9, 24, 2, tzinfo=UTC)
    assert signature_date("ClamAV 1.4.3") is None
    assert signature_date("ClamAV 1.4.3/1/not a date") is None


def test_the_self_test_sample_is_the_standard_eicar_string() -> None:
    from strading.media.clamd_runtime import EICAR  # noqa: PLC0415

    assert EICAR == s.EICAR


async def test_clamd_unreachable_is_transient_never_clean(tmp_path: Path) -> None:
    scanner = ClamdScanner("127.0.0.1", 1, timeout_seconds=2)
    with pytest.raises(TransientError):
        await scanner.scan(s.write(tmp_path / "f", b"data"))


# -------------------------------------------------------------------------- pipeline
class FakeScanner:
    def __init__(self) -> None:
        self.scanned: list[str] = []

    async def scan(self, path: Path) -> ScanResult:
        if s.EICAR in path.read_bytes():  # noqa: ASYNC240 - a tiny test file
            raise Rejection("MALWARE_DETECTED", "fake: eicar")
        self.scanned.append(path.name)
        return ScanResult(engine="fake")

    async def ping(self) -> None:
        return None


ARCHIVES = ArchiveRules(
    allowed_for=["TEMPLATE"],
    max_depth=2,
    max_entries=100,
    max_total_uncompressed_bytes=50_000_000,
    max_compression_ratio=100,
    allowed_inner_formats=["image/png"],
)


def ctx(
    declared: str,
    allowed: dict[str, int],
    *,
    product_type: str = "PHOTO",
    purpose: str = "PRODUCT_FILE",
    extension: str | None = None,
) -> FileContext:
    """``extension`` defaults to the declared type's usual one (D-067)."""
    default = sorted(V1_EXTENSIONS.get(declared, {".bin"}))[0]
    return FileContext(
        purpose=purpose,
        product_type=product_type,
        declared_type=declared,
        allowed=allowed,
        archives=ARCHIVES,
        declared_extension=default if extension is None else extension,
    )


async def _analyze(
    tmp_path: Path, data: bytes, context: FileContext, scanner: FakeScanner | None = None
) -> Analysis:
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    return await analyze(
        s.write(tmp_path / "original", data),
        context,
        workdir=work,
        scanner=scanner or FakeScanner(),
        tools=ToolRunner(timeout_seconds=30),
        max_pixels=100_000_000,
    )


async def test_a_clean_photo_gets_sha256_phash_and_a_preview(tmp_path: Path) -> None:
    scanner = FakeScanner()
    result = await _analyze(
        tmp_path, s.image_bytes("PNG", (300, 200)), ctx("image/png", {"image/png": 10**6}), scanner
    )
    assert result.mime == "image/png"
    assert [f.kind for f in result.fingerprints] == ["SHA256", "PHASH"]
    assert result.preview is not None
    assert result.preview.exists()
    assert scanner.scanned == ["original"]


async def test_rights_evidence_gets_sha256_only_and_no_preview(tmp_path: Path) -> None:
    context = ctx("image/png", {"image/png": 10**6}, purpose="RIGHTS_EVIDENCE")
    result = await _analyze(tmp_path, s.image_bytes(), context)
    assert [f.kind for f in result.fingerprints] == ["SHA256"]
    assert result.preview is None


async def test_a_template_image_gets_no_preview(tmp_path: Path) -> None:
    result = await _analyze(
        tmp_path, s.image_bytes(), ctx("image/png", {"image/png": 10**6}, product_type="TEMPLATE")
    )
    assert result.preview is None


@pytest.mark.parametrize(
    ("data", "declared", "allowed", "code"),
    [
        (
            s.image_bytes("JPEG"),
            "image/png",
            {"image/png": 10**6},
            "TYPE_MISMATCH",
        ),  # wrong extension
        (s.image_bytes("PNG"), "image/png", {"image/jpeg": 10**6}, "TYPE_NOT_ALLOWED"),
        (b"plain text", "image/png", {"image/png": 10**6}, "TYPE_NOT_ALLOWED"),
        (s.image_bytes("PNG"), "image/png", {"image/png": 10}, "SIZE_EXCEEDED"),
        (s.pe_executable(), "image/png", {"image/png": 10**6}, "EXECUTABLE_CONTENT"),
        (s.polyglot_png_zip(), "image/png", {"image/png": 10**6}, "POLYGLOT"),
    ],
)
async def test_rejections_happen_before_the_malware_scan(
    tmp_path: Path, data: bytes, declared: str, allowed: dict[str, int], code: str
) -> None:
    scanner = FakeScanner()
    with pytest.raises(Rejection) as caught:
        await _analyze(tmp_path, data, ctx(declared, allowed), scanner)
    assert caught.value.code == code
    assert scanner.scanned == []
    assert caught.value.scanned is False


async def test_eicar_reaches_the_scanner_and_is_malware(tmp_path: Path) -> None:
    if s.eicar_blocked_by_host(tmp_path):
        pytest.skip(
            "the host antivirus blocks EICAR files (runs in CI and in the media containers)"
        )
    # EICAR inside an allowed image type would fail detection; a PDF carrying it passes the
    # structural checks and must be stopped by the scanner.
    data = s.pdf_bytes().replace(b"trailer", s.EICAR + b"\ntrailer")
    scanner = FakeScanner()
    with pytest.raises(Rejection) as caught:
        await _analyze(tmp_path, data, ctx("application/pdf", {"application/pdf": 10**6}), scanner)
    assert caught.value.code == "MALWARE_DETECTED"


async def test_a_zip_never_reaches_the_archive_checks_in_v1(tmp_path: Path) -> None:
    """D-067: no archive is a V1 format, so even a hand-made context that allows ZIP refuses it
    on the extension check, before any extraction (archives.py stays unit-tested directly)."""
    context = ctx(
        "application/zip", {"application/zip": 10**7}, product_type="TEMPLATE", extension=".zip"
    )
    for data in (s.zip_bytes({"a.png": s.image_bytes()}), s.zip_bomb()):
        with pytest.raises(Rejection) as caught:
            await _analyze(tmp_path, data, context)
        assert caught.value.code == "TYPE_MISMATCH"


@pytest.mark.parametrize("extension", [".jpg", ".exe", ""])
async def test_the_extension_must_belong_to_the_detected_type(
    tmp_path: Path, extension: str
) -> None:
    context = ctx("image/png", {"image/png": 10**6}, extension=extension)
    with pytest.raises(Rejection) as caught:
        await _analyze(tmp_path, s.image_bytes(), context)
    assert caught.value.code == "TYPE_MISMATCH"


# ------------------------------------------------------------------ signing, settings
def test_signed_put_is_bound_to_type_size_and_expiry() -> None:
    signer = LocalRsaUrlSigner(generate_rsa_signing_key_pem(), endpoint="http://127.0.0.1:4443")
    upload = signer.signed_put(
        bucket="q-bucket",
        key="q/abc",
        content_type="image/png",
        max_bytes=1234,
        ttl=timedelta(minutes=15),
    )
    url = urlparse(upload.url)
    query = parse_qs(url.query)
    assert url.netloc == "127.0.0.1:4443"
    assert url.path == "/q-bucket/q/abc"
    assert query["X-Goog-Algorithm"] == ["GOOG4-RSA-SHA256"]
    assert query["X-Goog-Expires"] == ["900"]
    signed_headers = query["X-Goog-SignedHeaders"][0].split(";")
    assert {"content-type", CONTENT_LENGTH_RANGE, "host"} <= set(signed_headers)
    assert upload.headers == {"Content-Type": "image/png", CONTENT_LENGTH_RANGE: "0,1234"}
    get_url = signer.signed_get(bucket="p", key="k", ttl=timedelta(minutes=5))
    assert "X-Goog-Signature=" in get_url
    assert "X-Goog-Expires=300" in get_url


def test_signing_keys_must_be_rsa() -> None:
    with pytest.raises(ValueError, match="RSA"):
        load_rsa_signing_key(generate_signing_key_pem())
    with pytest.raises(ValueError, match="PEM"):
        load_rsa_signing_key("not a key")
    one_line = generate_rsa_signing_key_pem().replace("\n", "\\n")
    assert "\n" in load_rsa_signing_key(one_line)


def test_cloud_storage_needs_the_service_identity_and_never_a_local_key() -> None:
    services, problems = build_storage_services(
        Settings(
            env="dev",
            trusted_proxy_hops=1,
            storage_bucket_quarantine="aaa",
            storage_bucket_approved="bbb",
            storage_bucket_previews="ccc",
        )
    )
    assert services is None
    assert "STRADING_STORAGE_SIGNER_EMAIL" in problems
    services, problems = build_storage_services(make_settings(storage_bucket_previews=None))
    assert services is None
    assert "STRADING_STORAGE_BUCKET_PREVIEWS" in problems
    services, _ = build_storage_services(make_settings())
    assert services is not None  # test runs generate a key
    with pytest.raises(ValidationError, match="local"):
        Settings(
            env="dev",
            trusted_proxy_hops=1,
            storage_signing_key=SecretStr(generate_rsa_signing_key_pem()),
        )


def test_iam_signer_signs_v4_urls_as_the_service_identity() -> None:
    from google.auth import crypt  # noqa: PLC0415

    email = "strading-api@strading-dev-uniqueid.iam.gserviceaccount.com"
    fake = crypt.RSASigner.from_string(generate_rsa_signing_key_pem(), key_id="k")  # type: ignore[no-untyped-call]
    signer = IamUrlSigner(email, signer=fake)
    upload = signer.signed_put(
        bucket="q-bucket",
        key="u/1",
        content_type="image/png",
        max_bytes=10,
        ttl=timedelta(minutes=5),
    )
    assert upload.url.startswith("https://storage.googleapis.com/q-bucket/u/1?")
    assert (
        "X-Goog-Credential=strading-api%40strading-dev-uniqueid.iam.gserviceaccount.com"
        in upload.url
    )
    assert "x-goog-content-length-range" in upload.url
    assert upload.headers["x-goog-content-length-range"] == "0,10"
    url = signer.signed_get(bucket="p-bucket", key="v/2", ttl=timedelta(minutes=5))
    assert url.startswith("https://storage.googleapis.com/p-bucket/v/2?")
    assert "X-Goog-Signature=" in url


@pytest.mark.parametrize("env", ["dev", "staging", "prod"])
def test_emulator_and_local_signing_are_refused_outside_local_and_test(env: str) -> None:
    db = "postgresql+asyncpg://x@y/z"
    with pytest.raises(ValueError, match="only for local and test"):
        Settings(env=env, database_url=db, storage_public_endpoint="http://127.0.0.1:4443")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="only for local and test"):
        Settings(env=env, database_url=db, storage_signing_key="x")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="only allowed in local and test"):
        MediaSettings(
            env=env,  # type: ignore[arg-type]
            database_url="postgresql+asyncpg://x@y/z",  # type: ignore[arg-type]
            storage_emulator_host="http://gcs:4443",
            storage_bucket_quarantine="aaa",
            storage_bucket_approved="bbb",
            storage_bucket_previews="ccc",
            clamav_host="clamav",
        )


def test_signed_url_parameters_are_masked_in_logs() -> None:
    line = (
        "PUT http://h/b/k?X-Goog-Credential=svc%40x&X-Goog-Signature=abcdef0123&X-Goog-Expires=900"
    )
    masked = mask_text(line)
    assert "abcdef0123" not in masked
    assert "svc%40x" not in masked
    assert "X-Goog-Expires=900" in masked


def test_cloud_content_store_uses_the_runtime_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    from strading.owned import content_store  # noqa: PLC0415

    made: list[dict[str, object]] = []

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            made.append(kwargs)

    monkeypatch.setattr("strading.owned.content_store.storage.Client", FakeClient)
    store = content_store.build_content_store(Settings(env="dev", trusted_proxy_hops=1))
    assert isinstance(store, content_store.GcsContentStore)
    assert made == [{}]  # default credentials: no key file, no emulator


def test_cloud_content_store_without_identity_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from strading.owned import content_store  # noqa: PLC0415

    def no_identity(**_: object) -> None:
        raise RuntimeError("no default credentials")

    monkeypatch.setattr("strading.owned.content_store.storage.Client", no_identity)
    assert content_store.build_content_store(Settings(env="dev", trusted_proxy_hops=1)) is None
