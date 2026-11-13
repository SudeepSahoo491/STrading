"""Object I/O for the media-processor (PDF §44, §72; D-047 item 9).

The worker reads the quarantine bucket and writes the approved and preview buckets. Locally
it talks to the storage emulator; in the cloud it uses its own service account through
workload identity (P12). The Google client is synchronous, so calls run in threads.

* Downloads are pinned to the object's generation and bounded by the declared size: a larger
  object is ``SIZE_EXCEEDED`` without being downloaded, a missing one ``MISSING_OBJECT``.
* Uploads use ``if_generation_match=0`` (create only); keys are deterministic, so a retried
  upload of the same result is a no-op rather than an overwrite.
* Anything else from storage is a ``TransientError`` (retried, never clean).
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import google.cloud.storage as storage  # noqa: PLR0402 - typed namespace (D-127)
from google.api_core import exceptions as gexc
from google.auth.credentials import AnonymousCredentials

from strading.media.errors import Rejection, TransientError

_TRANSIENT = (gexc.GoogleAPIError, OSError, ValueError)


class ObjectStore:
    def __init__(self, *, emulator_host: str | None) -> None:
        if emulator_host is not None:
            self._client = storage.Client(
                project="local",
                credentials=AnonymousCredentials(),  # type: ignore[no-untyped-call]
                client_options={"api_endpoint": emulator_host},
            )
        else:  # pragma: no cover - cloud identity arrives in P12
            self._client = storage.Client()

    async def download(self, bucket: str, key: str, target: Path, *, max_bytes: int) -> int:
        """Download to ``target``; returns the object's generation."""

        def work() -> int:
            blob = self._client.bucket(bucket).get_blob(key)
            if blob is None:
                raise Rejection("MISSING_OBJECT", "no object in quarantine")
            if blob.size is None or blob.size > max_bytes:
                raise Rejection("SIZE_EXCEEDED", "object larger than declared")
            # Download through this client's own endpoint, pinned to the generation just read.
            # A fresh handle carries no server-advertised ``mediaLink``, whose host is valid only
            # where the storage server thinks it is reachable (e.g. 127.0.0.1 in an emulator).
            pinned = self._client.bucket(bucket).blob(key, generation=blob.generation)
            pinned.download_to_filename(str(target))
            if target.stat().st_size > max_bytes:
                raise Rejection("SIZE_EXCEEDED", "object larger than declared")
            return int(blob.generation)

        try:
            return await asyncio.to_thread(work)
        except Rejection:
            raise
        except gexc.NotFound:
            raise Rejection("MISSING_OBJECT", "no object in quarantine") from None
        except _TRANSIENT as exc:
            raise TransientError(f"storage download failed: {type(exc).__name__}") from None

    async def upload(self, bucket: str, key: str, source: Path, *, content_type: str) -> None:
        def work() -> None:
            blob = self._client.bucket(bucket).blob(key)
            try:
                blob.upload_from_filename(
                    str(source), content_type=content_type, if_generation_match=0
                )
            except gexc.PreconditionFailed:
                return  # already stored by an earlier attempt (deterministic key)

        try:
            await asyncio.to_thread(work)
        except _TRANSIENT as exc:
            raise TransientError(f"storage upload failed: {type(exc).__name__}") from None

    async def delete(self, bucket: str, key: str, *, generation: int) -> bool:
        def work() -> None:
            self._client.bucket(bucket).blob(key).delete(if_generation_match=generation)

        try:
            await asyncio.to_thread(work)
        except (gexc.NotFound, gexc.PreconditionFailed):
            return True
        except _TRANSIENT:
            return False
        return True

    async def ensure_buckets(self, names: list[str]) -> None:
        """Create missing buckets (the local emulator only; cloud buckets come from IaC)."""

        def work() -> None:
            for name in names:
                if self._client.lookup_bucket(name) is None:
                    self._client.create_bucket(name)

        await asyncio.to_thread(work)
