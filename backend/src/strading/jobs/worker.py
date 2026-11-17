"""Order-jobs worker entrypoint (P6; D-014 local implementation until Cloud Tasks, P12).

    python -m strading.jobs.worker            # poll forever (compose service "order-jobs")
    python -m strading.jobs.worker --once     # run every job once, then exit

Each pass runs, in order: order expiry (29-minute lock), evidence acceptance, the seller
evidence timers, automatic verification and commission confirmation
(``strading.payments.jobs``), then the P9 notification passes: the Message Box projection and
the push deliveries (``strading.notifications.jobs``), and the retention of product originals
no longer needed on the server (``strading.owned.retention``, D-099). The first-1000 bonus is
never a job (D-074). Every job is idempotent and uses row locks or unique keys, so several
workers (or a retried pass) never double-apply.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import signal

from strading.auth.attestation_status import AttestationStatusList
from strading.auth.device_keys import revoke_listed
from strading.core.logging_config import configure_logging
from strading.db.engine import Database
from strading.jobs.settings import JobsSettings
from strading.notifications import jobs as notification_jobs
from strading.owned.content_store import GcsContentStore
from strading.owned.retention import DeletionStore, retention_pass
from strading.payments.evidence_retention import evidence_retention_pass
from strading.payments.jobs import run_once

logger = logging.getLogger(__name__)


def deletion_store(settings: JobsSettings) -> DeletionStore | None:
    if settings.env in {"local", "test"}:
        if settings.storage_emulator_host is None:
            return None  # local runs without the emulator delete nothing
        return GcsContentStore(emulator_host=settings.storage_emulator_host)
    return GcsContentStore(emulator_host=None)  # the cloud: the worker's own identity (F5)


_attestation_status = AttestationStatusList()


async def device_key_sweep(
    db: Database, status_list: AttestationStatusList | None = None
) -> dict[str, object]:
    """D-139: revoke device keys whose attestation chain is on Google's status list. The list
    is fetched as often as its ``Cache-Control`` allows; an unavailable list sweeps nothing."""
    revoked = await (status_list or _attestation_status).current()
    if revoked is None:
        return {"device_keys_revoked": 0, "attestation_status": "unavailable"}
    from datetime import UTC, datetime  # noqa: PLC0415

    count = await revoke_listed(db, dict(revoked), now=datetime.now(UTC))
    return {"device_keys_revoked": count}


async def run_pass(db: Database, store: DeletionStore | None) -> dict[str, object]:
    """One pass of every job (the poll loop locally; one wake-up in the cloud)."""
    counts = await run_once(db)
    counts.update(await notification_jobs.run_once(db))
    counts.update(await retention_pass(db, store))
    counts.update(await evidence_retention_pass(db, store))
    counts.update(await device_key_sweep(db))
    logger.info("order_jobs_pass", extra={"counts": counts})
    return counts


async def run(settings: JobsSettings, *, once: bool) -> None:
    db = Database(
        settings.database_url.get_secret_value(),
        pool_size=2,
        max_overflow=1,
        cloudsql_instance=settings.cloudsql_instance,
    )
    store = deletion_store(settings)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError, RuntimeError):  # Windows dev shells
            loop.add_signal_handler(signum, stop.set)
    try:
        logger.info("order_jobs_started")
        while not stop.is_set():
            try:
                await run_pass(db, store)
            except Exception:
                logger.exception("order_jobs_loop_error")
            if once:
                break
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=settings.jobs_poll_interval_seconds)
    finally:
        await db.dispose()
        logger.info("order_jobs_stopped")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="STrading order jobs")
    parser.add_argument("--once", action="store_true", help="run every job once and exit")
    args = parser.parse_args(argv)
    settings = JobsSettings()  # values come from the environment
    configure_logging(settings)
    asyncio.run(run(settings, once=args.once))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
