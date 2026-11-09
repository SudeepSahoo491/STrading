"""Reads approved product files for Owned Things content sessions (D-071, D-074).

The API streams the bytes itself, so the app never receives a bucket name, an object key or a
storage URL of any kind (owner D-071: "never expose raw GCS/object-storage URLs"). Locally the
store talks to the storage emulator; in the cloud it will use the API's own service identity
(D-127, F5): it reads only the approved bucket its IAM grant allows. Without a configured
store, opening content answers ``503`` (fail closed).

The Google client is synchronous, so each chunk is read in a thread, pinned to the object
generation seen when the size was read.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Final, Protocol

import google.cloud.storage as storage  # noqa: PLR0402 - typed namespace (D-127)
from google.api_core import exceptions as gexc
from google.auth.credentials import AnonymousCredentials

from strading.core.config import Settings
from strading.owned.retention import StorageDeleteError

CHUNK_BYTES: Final = 1024 * 1024
logger = logging.getLogger(__name__)


class ContentUnavailableError(Exception):
    """The object is missing or storage failed; the caller answers without details."""


@dataclass(frozen=True, slots=True)
class StoredObject:
    size: int
    generation: int


class ContentStore(Protocol):
    async def stat(self, bucket: str, key: str) -> StoredObject: ...

    def read(
        self, bucket: str, key: str, obj: StoredObject, start: int, end: int
    ) -> AsyncIterator[bytes]: ...


class GcsContentStore:
    """Reads originals for delivery and, in the retention pass only, deletes them (D-099)."""

    def __init__(self, *, emulator_host: str | None) -> None:
        if emulator_host is not None:
            self._client = storage.Client(
                project="local",
                credentials=AnonymousCredentials(),  # type: ignore[no-untyped-call]
                client_options={"api_endpoint": emulator_host},
            )
        else:  # the cloud: the runtime's own service identity, never a key file
            self._client = storage.Client()

    async def stat(self, bucket: str, key: str) -> StoredObject:
        def work() -> StoredObject:
            blob = self._client.bucket(bucket).get_blob(key)
            if blob is None or blob.size is None or blob.generation is None:
                raise ContentUnavailableError("missing object")
            return StoredObject(int(blob.size), int(blob.generation))

        try:
            return await asyncio.to_thread(work)
        except ContentUnavailableError:
            raise
        except (gexc.GoogleAPIError, OSError, ValueError):
            raise ContentUnavailableError("storage failed") from None

    async def read(
        self, bucket: str, key: str, obj: StoredObject, start: int, end: int
    ) -> AsyncIterator[bytes]:
        """Yield bytes ``start``..``end`` (inclusive) in chunks."""
        blob = self._client.bucket(bucket).blob(key, generation=obj.generation)
        position = start
        while position <= end:
            last = min(position + CHUNK_BYTES - 1, end)
            try:
                chunk: bytes = await asyncio.to_thread(
                    blob.download_as_bytes, start=position, end=last
                )
            except (gexc.GoogleAPIError, OSError, ValueError):
                raise ContentUnavailableError("storage failed") from None
            if not chunk:
                return
            yield chunk
            position += len(chunk)

    async def delete(self, bucket: str, key: str) -> bool:
        """Delete one object: True when deleted, False when it was already absent."""

        def work() -> bool:
            try:
                self._client.bucket(bucket).blob(key).delete()
            except gexc.NotFound:
                return False
            return True

        try:
            return await asyncio.to_thread(work)
        except (gexc.GoogleAPIError, OSError, ValueError):
            raise StorageDeleteError("storage delete failed") from None


def build_content_store(settings: Settings) -> ContentStore | None:
    if settings.emulators_allowed:
        if settings.storage_emulator_host is None:
            return None  # local without the emulator: content stays unavailable
        return GcsContentStore(emulator_host=settings.storage_emulator_host)
    try:
        return GcsContentStore(emulator_host=None)
    except Exception:  # no runtime identity: unavailable (503), never a fallback
        logger.exception("content_store_unavailable")
        return None
