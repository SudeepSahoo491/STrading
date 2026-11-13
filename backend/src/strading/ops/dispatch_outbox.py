"""Outbox dispatcher entrypoint (skeleton, D-033).

    uv run python -m strading.ops.dispatch_outbox --once
    uv run python -m strading.ops.dispatch_outbox --interval 5

Phase 2 publishes through ``LoggingPublisher`` only. In the cloud this becomes a Cloud Run job
publishing to Pub/Sub (P12).
"""

from __future__ import annotations

import argparse
import asyncio
import logging

from strading.core.config import get_settings
from strading.core.logging_config import configure_logging
from strading.db.engine import Database
from strading.ops.outbox import LoggingPublisher, dispatch_pending

logger = logging.getLogger(__name__)


async def _run(once: bool, interval: float) -> None:
    settings = get_settings()
    if settings.database_url is None:
        raise SystemExit("STRADING_DATABASE_URL is required.")
    db = Database(
        settings.database_url.get_secret_value(),
        pool_size=2,
        max_overflow=0,
        cloudsql_instance=settings.cloudsql_instance,
    )
    publisher = LoggingPublisher()
    try:
        while True:
            result = await dispatch_pending(db, publisher)
            logger.info(
                "outbox_dispatch_batch",
                extra={"published": result.published, "failed": result.failed},
            )
            if once:
                return
            await asyncio.sleep(interval)
    finally:
        await db.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Publish pending outbox events.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once", action="store_true", help="dispatch one batch and exit")
    mode.add_argument("--interval", type=float, help="seconds between batches")
    args = parser.parse_args(argv)
    configure_logging(get_settings())
    asyncio.run(_run(args.once, args.interval or 0.0))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
