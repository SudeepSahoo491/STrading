"""Media-processor entrypoint (D-034; D-048 item 2).

    python -m strading.media.worker            # poll forever (compose "media" profile)
    python -m strading.media.worker --once     # process what is pending, then exit

Until P12 it polls the outbox for ``upload.received`` and claims events idempotently; with
Pub/Sub the same ``MediaProcessor.handle`` receives pushed events. Each event runs under its
own ``JOB-`` correlation ID.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import signal
from datetime import timedelta

from strading.core.logging_config import configure_logging
from strading.core.request_context import correlation_scope
from strading.db.engine import Database
from strading.media.clamav import ClamdScanner, MalwareScanner
from strading.media.consumer import EventConsumer
from strading.media.objects import ObjectStore
from strading.media.processor import MediaConfig, MediaProcessor
from strading.media.settings import MediaSettings
from strading.media.tools import ToolRunner

logger = logging.getLogger(__name__)


def build_processor(
    settings: MediaSettings, db: Database, scanner: MalwareScanner | None = None
) -> tuple[MediaProcessor, EventConsumer, ObjectStore]:
    from PIL import Image  # noqa: PLC0415 - worker-only dependency

    # Pillow's own bomb guard as a second line behind the explicit pixel check.
    Image.MAX_IMAGE_PIXELS = settings.media_max_image_pixels
    consumer = EventConsumer(db, lease=timedelta(seconds=settings.media_lease_seconds))
    store = ObjectStore(emulator_host=settings.storage_emulator_host)
    processor = MediaProcessor(
        db,
        consumer,
        store,
        scanner or ClamdScanner(settings.clamav_host, settings.clamav_port),
        ToolRunner(timeout_seconds=settings.media_subprocess_timeout_seconds),
        MediaConfig(
            quarantine=settings.storage_bucket_quarantine,
            approved=settings.storage_bucket_approved,
            previews=settings.storage_bucket_previews,
            temp_dir=settings.media_temp_dir,
            max_attempts=settings.media_max_attempts,
            max_file_bytes=settings.media_max_file_bytes,
            max_image_pixels=settings.media_max_image_pixels,
            near_duplicate_max_distance=settings.near_duplicate_max_distance,
        ),
    )
    return processor, consumer, store


async def process_pending(processor: MediaProcessor, consumer: EventConsumer) -> int:
    """Handle claimable events until none is left; returns how many were handled."""
    handled = 0
    while (claim := await consumer.claim()) is not None:
        with correlation_scope():
            outcome = await processor.handle(claim)
        logger.info(
            "media_event_handled", extra={"event_id": str(claim.event_id), "outcome": outcome}
        )
        handled += 1
    return handled


async def run(settings: MediaSettings, *, once: bool) -> None:
    db = Database(
        settings.database_url.get_secret_value(),
        pool_size=2,
        max_overflow=1,
        cloudsql_instance=settings.cloudsql_instance,
    )
    processor, consumer, store = build_processor(settings, db)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError, RuntimeError):  # Windows dev shells
            loop.add_signal_handler(signum, stop.set)
    try:
        if settings.emulators_allowed:
            await store.ensure_buckets(
                [
                    settings.storage_bucket_quarantine,
                    settings.storage_bucket_approved,
                    settings.storage_bucket_previews,
                ]
            )
        logger.info("media_worker_started")
        while not stop.is_set():
            try:
                await process_pending(processor, consumer)
            except Exception:
                logger.exception("media_worker_loop_error")
            if once:
                break
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=settings.media_poll_interval_seconds)
    finally:
        await db.dispose()
        logger.info("media_worker_stopped")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="STrading media-processor")
    parser.add_argument("--once", action="store_true", help="process pending events and exit")
    args = parser.parse_args(argv)
    settings = MediaSettings()  # values come from the environment
    configure_logging(settings)
    asyncio.run(run(settings, once=args.once))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
