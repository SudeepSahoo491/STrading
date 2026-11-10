"""The media-processor as a Cloud Run service woken by uploads (D-048 item 2; D-127, F6, F7).

    uvicorn --factory strading.media.http:create_media_app --port $PORT

At start-up clamd is started inside the container with signatures from the private mirror
(``media.clamd_runtime``); until it answers with fresh signatures the service is not ready, so no
upload can be processed without a working scanner.

* ``POST /internal/wake``: Pub/Sub push from ``upload-received`` (and the 10-minute sweep). It
  claims and processes pending ``upload.received`` events through the existing idempotent
  consumer (``media.worker.process_pending``). A failure answers ``500`` so Pub/Sub retries; after
  the maximum attempts the message goes to the dead-letter topic and an alert fires.
* ``POST /internal/selftest``: the daily check that the scanner detects EICAR and that its
  signatures are fresh; a failure answers ``500`` and alerts.

Both require a Google-signed OIDC token for this service from an allowed invoker identity.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from strading.auth.security_log import security_event
from strading.core.logging_config import configure_logging
from strading.db.engine import Database
from strading.media.clamav import ClamdScanner
from strading.media.clamd_runtime import self_test, start_clamd
from strading.media.settings import MediaSettings
from strading.media.worker import build_processor, process_pending
from strading.ops.wakeup import PushAuthError, PushAuthVerifier, build_wake_notifier

logger = logging.getLogger(__name__)


def create_media_app(  # noqa: PLR0915 - the service and its three endpoints
    settings: MediaSettings | None = None,
    *,
    verifier: PushAuthVerifier | None = None,
    scanner: ClamdScanner | None = None,
) -> FastAPI:
    settings = settings or MediaSettings()  # values come from the environment
    configure_logging(settings)
    if verifier is None:
        if settings.push_audience is None or not settings.push_invoker_emails:
            raise RuntimeError(
                "STRADING_PUSH_AUDIENCE and STRADING_PUSH_INVOKER_EMAILS are required."
            )
        verifier = PushAuthVerifier(
            audience=settings.push_audience, allowed_emails=settings.push_invoker_emails
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        workdir = Path(tempfile.mkdtemp(prefix="clamav-", dir=settings.media_temp_dir))
        clamd: asyncio.subprocess.Process | None = None
        active = scanner
        if active is None:
            if settings.clamav_mirror_bucket is not None:
                clamd, active = await start_clamd(
                    mirror_bucket=settings.clamav_mirror_bucket,
                    workdir=workdir,
                    max_signature_age_hours=settings.clamav_max_signature_age_hours,
                )
            else:  # local: the ClamAV container
                active = ClamdScanner(settings.clamav_host, settings.clamav_port)
        db = Database(
            settings.database_url.get_secret_value(),
            pool_size=2,
            max_overflow=1,
            cloudsql_instance=settings.cloudsql_instance,
        )
        db.notifier = build_wake_notifier(
            settings.gcp_project_id, settings.wake_topic_events, settings.wake_topic_uploads
        )
        processor, consumer, _ = build_processor(settings, db, active)
        app.state.db, app.state.processor, app.state.consumer = db, processor, consumer
        app.state.scanner, app.state.workdir = active, workdir
        app.state.lock = asyncio.Lock()
        try:
            yield
        finally:
            await db.dispose()
            if clamd is not None and clamd.returncode is None:
                clamd.terminate()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(clamd.wait(), timeout=10)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    async def authorized(request: Request) -> JSONResponse | None:
        try:
            await verifier.verify(request.headers.get("authorization"))
        except PushAuthError as exc:
            security_event("media.wake_rejected", reason=str(exc))
            return JSONResponse({"status": "unauthenticated"}, status_code=401)
        return None

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/internal/wake")
    async def wake(request: Request) -> JSONResponse:
        if (refused := await authorized(request)) is not None:
            return refused
        # One processing loop per instance; concurrent wakes find the work already claimed.
        async with request.app.state.lock:
            try:
                handled = await process_pending(
                    request.app.state.processor, request.app.state.consumer
                )
            except Exception:
                logger.exception("media_wake_failed")
                return JSONResponse({"status": "failed"}, status_code=500)
        return JSONResponse({"status": "ok", "handled": handled})

    @app.post("/internal/selftest")
    async def selftest(request: Request) -> JSONResponse:
        if (refused := await authorized(request)) is not None:
            return refused
        try:
            loaded = await request.app.state.scanner.check_signatures()
            await self_test(request.app.state.scanner, request.app.state.workdir)
        except Exception:
            logger.exception("clamav_selftest_failed")
            return JSONResponse({"status": "failed"}, status_code=500)
        logger.info("clamav_selftest_passed", extra={"signatures": loaded.isoformat()})
        return JSONResponse({"status": "ok", "signatures": loaded.isoformat()})

    return app
