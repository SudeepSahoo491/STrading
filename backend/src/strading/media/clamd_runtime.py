"""ClamAV inside the media-processor container in the cloud (D-034; D-127 item 5, finding F7).

Locally, compose runs the official ClamAV image next to the worker (TCP). In the cloud there is
one container: at start-up the worker

1. copies the signature files from the **private** mirror bucket (refreshed every 6 hours by the
   ``clamav-mirror`` job, ``python -m strading.media.clamd_runtime update``; downloading from the
   ClamAV CDN on every cold start would hit its rate limits);
2. writes a clamd configuration with the same limits as ``infra/local/clamav/clamd.conf``, on a
   Unix socket, as the worker's own non-root user, so clamd can read the downloaded file by path;
3. starts clamd and waits until it answers, then checks the signature age. Signatures past the
   age limit still count when the mirror's ``mirror-status.json`` confirms (from the last 24
   hours) that they are ClamAV's newest daily release (2026-11-27: ClamAV published nothing for
   over two days, and the age limit alone stopped every upload).

If any step fails, the service never becomes ready and every upload stays in quarantine (the
pipeline treats an unavailable scanner as a retry, never as clean). ``EICAR`` gives the daily
self-test a harmless file every scanner must detect.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import subprocess  # nosec B404 - fixed ClamAV binaries, no shell, no user input
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from strading.media.clamav import ClamdScanner, MirrorStatus
from strading.media.errors import TransientError

logger = logging.getLogger(__name__)

SIGNATURE_FILES: Final = (
    "main.cvd",
    "main.cld",
    "daily.cvd",
    "daily.cld",
    "bytecode.cvd",
    "bytecode.cld",
)
REQUIRED_PREFIXES: Final = ("main.", "daily.")
# Written by the mirror job after every successful freshclam run (no secret in it).
STATUS_FILE: Final = "mirror-status.json"
# How long a read status is reused before the bucket is asked again.
_STATUS_CACHE_SECONDS: Final = 300.0
# The standard anti-virus test string, assembled at run time so the source file itself is
# never flagged by a scanner.
EICAR: Final = (
    "X5O!P%@AP[4" + chr(92) + "PZX54(P^)7CC)7}$" + "EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
).encode("ascii")

CLAMD_CONF: Final = """\
LocalSocket {socket}
DatabaseDirectory {database}
TemporaryDirectory {temp}
Foreground yes
LogTime yes
StreamMaxLength 2048M
MaxFileSize 2048M
MaxScanSize 4000M
MaxRecursion 16
MaxFiles 10000
AlertExceedsMax yes
ConcurrentDatabaseReload no
AlertEncrypted yes
AlertBrokenExecutables yes
SelfCheck 3600
"""

FRESHCLAM_CONF: Final = """\
DatabaseDirectory {database}
DatabaseMirror database.clamav.net
DNSDatabaseInfo current.cvd.clamav.net
Checks 1
Foreground yes
"""


def _client() -> object:
    import google.cloud.storage as storage  # noqa: PLC0415, PLR0402 - cloud only; typed namespace

    return storage.Client()


def download_signatures(bucket: str, target: Path, client: object | None = None) -> list[str]:
    """Copy the mirror's signature files into ``target``; the main and daily sets are required."""
    target.mkdir(parents=True, exist_ok=True)
    storage_client = client if client is not None else _client()
    source = storage_client.bucket(bucket)  # type: ignore[attr-defined]
    fetched = []
    for name in SIGNATURE_FILES:
        blob = source.get_blob(name)
        if blob is not None:
            blob.download_to_filename(str(target / name))
            fetched.append(name)
    for prefix in REQUIRED_PREFIXES:
        if not any(name.startswith(prefix) for name in fetched):
            raise TransientError(f"signature mirror has no {prefix}cvd/cld")
    return fetched


def upload_signatures(bucket: str, source: Path, client: object | None = None) -> list[str]:
    """Upload the current files and remove the ones freshclam replaced (a ``daily.cvd`` left
    beside a newer ``daily.cld`` would otherwise stay in the mirror for good)."""
    storage_client = client if client is not None else _client()
    target = storage_client.bucket(bucket)  # type: ignore[attr-defined]
    uploaded = []
    for name in SIGNATURE_FILES:
        path = source / name
        if path.is_file():
            target.blob(name).upload_from_filename(str(path))
            uploaded.append(name)
    for name in SIGNATURE_FILES:
        if name not in uploaded:
            stale = target.get_blob(name)
            if stale is not None:
                stale.delete()
    return uploaded


def database_version(path: Path) -> int | None:
    """The version in a ``.cvd``/``.cld`` header (``ClamAV-VDB:<time>:<version>:...``)."""
    try:
        with path.open("rb") as handle:
            header = handle.read(512).decode("ascii", "replace")
    except OSError:
        return None
    parts = header.split(":")
    if len(parts) < 3 or parts[0] != "ClamAV-VDB" or not parts[2].isdigit():
        return None
    return int(parts[2])


def daily_version(directory: Path) -> int | None:
    versions = [
        version
        for name in ("daily.cld", "daily.cvd")
        if (version := database_version(directory / name)) is not None
    ]
    return max(versions) if versions else None


def write_mirror_status(bucket: str, status: MirrorStatus, client: object | None = None) -> None:
    storage_client = client if client is not None else _client()
    body = json.dumps(
        {"checked_at": status.checked_at.isoformat(), "daily_version": status.daily_version}
    )
    storage_client.bucket(bucket).blob(STATUS_FILE).upload_from_string(  # type: ignore[attr-defined]
        body, content_type="application/json"
    )


def read_mirror_status(bucket: str, client: object | None = None) -> MirrorStatus | None:
    """The mirror's last confirmation, or ``None`` when absent or unreadable (fail closed)."""
    storage_client = client if client is not None else _client()
    blob = storage_client.bucket(bucket).get_blob(STATUS_FILE)  # type: ignore[attr-defined]
    if blob is None:
        return None
    try:
        data = json.loads(blob.download_as_bytes())
        checked_at = datetime.fromisoformat(data["checked_at"])
        version = data["daily_version"]
    except (ValueError, KeyError, TypeError):
        return None
    if checked_at.tzinfo is None or not isinstance(version, int) or isinstance(version, bool):
        return None
    return MirrorStatus(checked_at=checked_at, daily_version=version)


class MirrorStatusReader:
    """Reads the mirror status at most every few minutes (scans check signatures often)."""

    def __init__(self, bucket: str, client: object | None = None) -> None:
        self._bucket = bucket
        self._client = client
        self._cached: MirrorStatus | None = None
        self._read_at: float | None = None

    async def __call__(self) -> MirrorStatus | None:
        loop = asyncio.get_running_loop()
        if self._read_at is None or loop.time() - self._read_at > _STATUS_CACHE_SECONDS:
            self._cached = await asyncio.to_thread(read_mirror_status, self._bucket, self._client)
            self._read_at = loop.time()
        return self._cached


def write_clamd_conf(directory: Path, *, socket: Path, database: Path, temp: Path) -> Path:
    conf = directory / "clamd.conf"
    conf.write_text(
        CLAMD_CONF.format(socket=socket, database=database, temp=temp), encoding="utf-8"
    )
    return conf


async def start_clamd(
    *,
    mirror_bucket: str,
    workdir: Path,
    max_signature_age_hours: int,
    ready_timeout_seconds: float = 180.0,
) -> tuple[asyncio.subprocess.Process, ClamdScanner]:
    """Fetch signatures, start clamd on a Unix socket and return it with a ready scanner."""
    database, temp = workdir / "db", workdir / "tmp"
    temp.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(download_signatures, mirror_bucket, database)
    socket = workdir / "clamd.sock"
    conf = write_clamd_conf(workdir, socket=socket, database=database, temp=temp)
    process = await asyncio.create_subprocess_exec("clamd", f"--config-file={conf}")
    scanner = ClamdScanner(
        None,
        0,
        socket_path=str(socket),
        scan_by_path=True,
        max_signature_age_hours=max_signature_age_hours,
        latest_release=MirrorStatusReader(mirror_bucket),
    )
    loop = asyncio.get_running_loop()
    deadline = loop.time() + ready_timeout_seconds
    while True:
        if process.returncode is not None:
            raise TransientError("clamd exited during start-up")
        try:
            await scanner.ping()
            break
        except TransientError:
            if loop.time() > deadline:
                process.kill()
                raise
            await asyncio.sleep(1)
    loaded = await scanner.check_signatures()
    logger.info("clamd_ready", extra={"signatures": loaded.isoformat()})
    return process, scanner


async def self_test(scanner: ClamdScanner, workdir: Path) -> None:
    """The scanner must detect EICAR; anything else raises (the caller alerts)."""
    from strading.media.errors import Rejection  # noqa: PLC0415

    with tempfile.TemporaryDirectory(dir=workdir) as directory:
        sample = Path(directory) / "eicar.txt"
        sample.write_bytes(EICAR)
        try:
            await scanner.scan(sample)
        except Rejection as rejection:
            if rejection.code == "MALWARE_DETECTED":
                return
            raise
    raise TransientError("the scanner did not detect the EICAR test file")


def update_mirror(bucket: str) -> int:
    """The ``clamav-mirror`` job: refresh the private mirror from the ClamAV CDN with
    ``freshclam`` (incremental: the current files are fetched from the mirror first)."""
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        database = work / "db"
        database.mkdir()
        try:
            download_signatures(bucket, database)
        except TransientError:
            logger.info("clamav_mirror_empty")  # first run: a full download
        conf = work / "freshclam.conf"
        conf.write_text(FRESHCLAM_CONF.format(database=database), encoding="utf-8")
        # A fixed binary from the image and a config this function wrote: no user input.
        result = subprocess.run(  # noqa: S603  # nosec B603 B607
            ["freshclam", f"--config-file={conf}"],  # noqa: S607
            check=False,
            timeout=900,
        )
        if result.returncode != 0:
            logger.error("clamav_mirror_update_failed", extra={"returncode": result.returncode})
            return 1
        uploaded = upload_signatures(bucket, database)
        # freshclam just asked ClamAV for its newest release, so what it left is the newest.
        version = daily_version(database)
        if version is not None:
            write_mirror_status(
                bucket, MirrorStatus(checked_at=datetime.now(UTC), daily_version=version)
            )
        logger.info("clamav_mirror_updated", extra={"files": uploaded, "daily_version": version})
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ClamAV signature mirror")
    parser.add_argument("command", choices=["update"])
    parser.add_argument("--bucket", required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    return update_mirror(args.bucket)


if __name__ == "__main__":
    raise SystemExit(main())
