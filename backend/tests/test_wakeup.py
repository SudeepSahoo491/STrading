"""Event-driven wake-ups (D-127, F6): routing, push authentication and timer tasks."""

from __future__ import annotations

import base64
import json
import time
from datetime import UTC, datetime
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from strading.ops.wakeup import (
    CloudTasksWakeScheduler,
    PubSubWakeNotifier,
    PushAuthError,
    PushAuthVerifier,
    build_wake_notifier,
)

pytestmark = pytest.mark.anyio

AUDIENCE = "https://jobs-worker-abc-el.a.run.app"
INVOKER = "pubsub-push@strading-dev-uniqueid.iam.gserviceaccount.com"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class Recorder:
    def __init__(self, status: int = 200) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.status = status

    def __call__(self, url: str, body: dict[str, Any]) -> int:
        self.calls.append((url, body))
        return self.status


def _types(body: dict[str, Any]) -> list[str]:
    data = body["messages"][0]["data"]
    return list(json.loads(base64.b64decode(data))["event_types"])


async def test_uploads_wake_the_media_processor_and_the_rest_wake_the_jobs_worker() -> None:
    poster = Recorder()
    notifier = PubSubWakeNotifier(
        project="strading-dev-uniqueid",
        events_topic="outbox-events",
        uploads_topic="upload-received",
        poster=poster,
    )
    await notifier.notify(frozenset({"upload.received", "order.created", "evidence.submitted"}))
    urls = [url for url, _ in poster.calls]
    assert urls == [
        "https://pubsub.googleapis.com/v1/projects/strading-dev-uniqueid/topics/upload-received:publish",
        "https://pubsub.googleapis.com/v1/projects/strading-dev-uniqueid/topics/outbox-events:publish",
    ]
    assert _types(poster.calls[0][1]) == ["upload.received"]
    assert _types(poster.calls[1][1]) == ["evidence.submitted", "order.created"]


async def test_a_failed_publish_never_fails_the_business_request() -> None:
    def broken(url: str, body: dict[str, Any]) -> int:
        raise OSError("network down")

    notifier = PubSubWakeNotifier(
        project="p-1234", events_topic="e-1", uploads_topic="u-1", poster=broken
    )
    await notifier.notify(frozenset({"order.created"}))  # logged, not raised
    await PubSubWakeNotifier(
        project="p-1234", events_topic="e-1", uploads_topic="u-1", poster=Recorder(503)
    ).notify(frozenset({"order.created"}))


def test_no_project_means_no_notifier() -> None:
    assert build_wake_notifier(None, "outbox-events", "upload-received") is None
    assert (
        build_wake_notifier("strading-dev-uniqueid", "outbox-events", "upload-received") is not None
    )


def _token(*, key: Any = KEY, **overrides: Any) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": "https://accounts.google.com",
        "aud": AUDIENCE,
        "email": INVOKER,
        "email_verified": True,
        "iat": now,
        "exp": now + 3600,
        "sub": "1",
    }
    claims.update(overrides)
    return "Bearer " + jwt.encode({k: v for k, v in claims.items() if v is not None}, key, "RS256")


def _verifier() -> PushAuthVerifier:
    return PushAuthVerifier(
        audience=AUDIENCE, allowed_emails=[INVOKER], key_resolver=lambda _t: KEY.public_key()
    )


async def test_push_from_the_allowed_invoker_is_accepted() -> None:
    assert await _verifier().verify(_token()) == INVOKER


@pytest.mark.parametrize(
    "authorization",
    [
        None,
        "",
        "Basic abc",
        "Bearer ",
        _token(key=OTHER),
        _token(aud="https://another-service.a.run.app"),
        _token(iss="https://evil.example"),
        _token(email="someone@strading-dev-uniqueid.iam.gserviceaccount.com"),
        _token(email_verified=False),
        _token(exp=int(time.time()) - 600),
        _token(email=None),
    ],
    ids=[
        "none",
        "empty",
        "basic",
        "empty-bearer",
        "forged",
        "other-audience",
        "other-issuer",
        "unknown-invoker",
        "unverified",
        "expired",
        "no-email",
    ],
)
async def test_push_without_a_valid_invoker_token_is_refused(authorization: str | None) -> None:
    with pytest.raises(PushAuthError):
        await _verifier().verify(authorization)


def test_a_verifier_needs_an_invoker() -> None:
    with pytest.raises(ValueError, match="invoker"):
        PushAuthVerifier(audience=AUDIENCE, allowed_emails=[])


async def test_timer_tasks_are_named_per_minute_and_never_early() -> None:
    poster = Recorder()
    scheduler = CloudTasksWakeScheduler(
        queue="projects/strading-dev-uniqueid/locations/asia-south1/queues/order-timers",
        target_url=f"{AUDIENCE}/internal/wake",
        invoker_email=INVOKER,
        audience=AUDIENCE,
        poster=poster,
    )
    due = datetime(2026, 11, 9, 10, 15, 30, tzinfo=UTC)
    assert await scheduler.schedule(due) is True
    url, body = poster.calls[0]
    assert url == (
        "https://cloudtasks.googleapis.com/v2/projects/strading-dev-uniqueid/locations/"
        "asia-south1/queues/order-timers/tasks"
    )
    task = body["task"]
    assert task["scheduleTime"] == "2026-11-09T10:16:00+00:00"  # rounded up, never before
    assert task["name"].endswith(f"/tasks/wake-{int(due.timestamp()) // 60 + 1}")
    assert task["httpRequest"]["oidcToken"] == {
        "serviceAccountEmail": INVOKER,
        "audience": AUDIENCE,
    }
    poster.status = 409  # the same minute again: already scheduled, still fine
    assert await scheduler.schedule(due) is True
    poster.status = 500
    assert await scheduler.schedule(due) is False
