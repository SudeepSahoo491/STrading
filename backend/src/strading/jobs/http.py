"""The jobs worker as a Cloud Run service woken by events (D-127, finding F6).

    uvicorn --factory strading.jobs.http:create_jobs_app --port $PORT

``POST /internal/wake`` runs one pass of every job (``jobs.worker.run_pass``) and then schedules
a Cloud Task for the next timer deadline (``jobs.schedule``). It is called by:

* Pub/Sub push (``outbox-events``: a commit wrote events), with retries and a dead-letter topic;
* Cloud Tasks, at the next timer deadline;
* Cloud Scheduler, every 10 minutes (safety sweep) and daily (retention).

Every call must carry a Google-signed OIDC token for this service's URL from one of the allowed
invoker identities; Cloud Run also refuses unauthenticated callers and the service accepts only
internal traffic. The request body is never trusted: it is a wake-up, not an instruction. A pass
that fails answers ``500`` so the caller retries.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from strading.auth.security_log import security_event
from strading.core.logging_config import configure_logging
from strading.core.request_context import correlation_scope
from strading.db.engine import Database
from strading.jobs.schedule import next_wake_at, uploads_waiting
from strading.jobs.settings import JobsSettings
from strading.jobs.worker import deletion_store, run_pass
from strading.ops.wakeup import (
    UPLOAD_RECEIVED,
    CloudTasksWakeScheduler,
    PushAuthError,
    PushAuthVerifier,
    build_wake_notifier,
)

logger = logging.getLogger(__name__)
MAX_WAKE_BODY_BYTES = 64 * 1024


def create_jobs_app(
    settings: JobsSettings | None = None,
    *,
    verifier: PushAuthVerifier | None = None,
    scheduler: CloudTasksWakeScheduler | None = None,
) -> FastAPI:
    settings = settings or JobsSettings()  # values come from the environment
    configure_logging(settings)
    if verifier is None:
        if settings.push_audience is None or not settings.push_invoker_emails:
            raise RuntimeError(
                "STRADING_PUSH_AUDIENCE and STRADING_PUSH_INVOKER_EMAILS are required."
            )
        verifier = PushAuthVerifier(
            audience=settings.push_audience, allowed_emails=settings.push_invoker_emails
        )
    if (
        scheduler is None
        and settings.tasks_queue is not None
        and settings.tasks_invoker_email is not None
        and settings.wake_url is not None
        and settings.push_audience is not None
    ):
        scheduler = CloudTasksWakeScheduler(
            queue=settings.tasks_queue,
            target_url=settings.wake_url,
            invoker_email=settings.tasks_invoker_email,
            audience=settings.push_audience,
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(
            settings.database_url.get_secret_value(),
            pool_size=3,
            max_overflow=1,
            cloudsql_instance=settings.cloudsql_instance,
        )
        db.notifier = build_wake_notifier(
            settings.gcp_project_id, settings.wake_topic_events, settings.wake_topic_uploads
        )
        app.state.db = db
        app.state.store = deletion_store(settings)
        try:
            yield
        finally:
            await db.dispose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/internal/wake")
    async def wake(request: Request) -> JSONResponse:
        try:
            invoker = await verifier.verify(request.headers.get("authorization"))
        except PushAuthError as exc:
            security_event("worker.wake_rejected", reason=str(exc))
            return JSONResponse({"status": "unauthenticated"}, status_code=401)
        if int(request.headers.get("content-length") or 0) > MAX_WAKE_BODY_BYTES:
            return JSONResponse({"status": "too_large"}, status_code=413)
        db: Database = request.app.state.db
        with correlation_scope():
            try:
                counts = await run_pass(db, request.app.state.store)
            except Exception:
                logger.exception("order_jobs_wake_failed", extra={"invoker": invoker})
                return JSONResponse({"status": "failed"}, status_code=500)
            scheduled = None
            if scheduler is not None:
                due = await next_wake_at(db)
                if due is not None and await scheduler.schedule(due):
                    scheduled = due.isoformat()
            # The safety net for uploads: a lost wake-up never leaves a file waiting, and the
            # media-processor (which loads ClamAV on start) is never woken without work.
            uploads = await uploads_waiting(db)
            if uploads and db.notifier is not None:
                await db.notifier.notify(frozenset({UPLOAD_RECEIVED}))
        return JSONResponse(
            {"status": "ok", "counts": counts, "next_wake": scheduled, "uploads_waiting": uploads}
        )

    return app
