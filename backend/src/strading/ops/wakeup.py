"""Event-driven wake-ups for the cloud workers (D-048 item 2, owner D-127 item 5, finding F6).

The transactional outbox stays the **only** source of truth: an event exists if and only if its
business change committed. Pub/Sub and Cloud Tasks carry no business data; they only *wake* a
worker, which then runs the existing idempotent passes against the database:

* **After a commit that wrote outbox events**, ``Database.transaction`` calls the notifier, which
  publishes one small message per topic: ``upload.received`` wakes the media-processor, every
  other event type wakes the jobs worker. A failed publish is logged and never fails the business
  request; the 10-minute safety sweep (Cloud Scheduler) then picks the work up.
* **Timers** (the 29-minute lock, the seller clocks, listing lifetimes) wake the jobs worker
  through a Cloud Task scheduled at the next real deadline (``jobs.schedule``).
* **Push requests** carry a Google-signed OIDC token for a known invoker identity and the exact
  audience; anything else is refused (``PushAuthVerifier``), on top of Cloud Run's own IAM check.

Locally, with no project configured, nothing is published and the workers keep polling.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any, Final, Protocol

import jwt
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

OUTBOX_TYPES_KEY: Final = "strading.outbox_event_types"
UPLOAD_RECEIVED: Final = "upload.received"
GOOGLE_OIDC_JWKS_URL: Final = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS: Final = ("https://accounts.google.com", "accounts.google.com")
_SCOPE: Final = "https://www.googleapis.com/auth/cloud-platform"
_TIMEOUT_SECONDS: Final = 5.0
_MAX_TOKEN_LENGTH: Final = 4096

Poster = Callable[[str, dict[str, Any]], int]


def note_outbox_event(session: AsyncSession, event_type: str) -> None:
    """Remember, for this transaction only, that an outbox event of this type was written."""
    session.info.setdefault(OUTBOX_TYPES_KEY, set()).add(event_type)


def take_outbox_types(session: AsyncSession) -> frozenset[str]:
    return frozenset(session.info.pop(OUTBOX_TYPES_KEY, ()))


class WakeNotifier(Protocol):
    async def notify(self, event_types: frozenset[str]) -> None: ...


def _google_poster() -> Poster:
    """POST JSON with the runtime's own identity (no key file); returns the HTTP status."""
    import google.auth  # noqa: PLC0415 - cloud only
    from google.auth.transport.requests import AuthorizedSession  # noqa: PLC0415

    credentials, _ = google.auth.default(scopes=[_SCOPE])
    session = AuthorizedSession(credentials)  # type: ignore[no-untyped-call]

    def post(url: str, body: dict[str, Any]) -> int:
        response = session.post(url, json=body, timeout=_TIMEOUT_SECONDS)
        return int(response.status_code)

    return post


class PubSubWakeNotifier:
    """Publishes wake-ups (event types only, never payloads) to the two worker topics."""

    def __init__(
        self,
        *,
        project: str,
        events_topic: str,
        uploads_topic: str,
        poster: Poster | None = None,
    ) -> None:
        base = f"https://pubsub.googleapis.com/v1/projects/{project}/topics"
        self._events_url = f"{base}/{events_topic}:publish"
        self._uploads_url = f"{base}/{uploads_topic}:publish"
        self._poster = poster

    def _post(self, url: str, body: dict[str, Any]) -> int:
        if self._poster is None:
            self._poster = _google_poster()
        return self._poster(url, body)

    async def notify(self, event_types: frozenset[str]) -> None:
        targets: list[tuple[str, list[str]]] = []
        if UPLOAD_RECEIVED in event_types:
            targets.append((self._uploads_url, [UPLOAD_RECEIVED]))
        others = sorted(event_types - {UPLOAD_RECEIVED})
        if others:
            targets.append((self._events_url, others))
        for url, types in targets:
            data = base64.b64encode(json.dumps({"event_types": types}).encode()).decode()
            body = {"messages": [{"data": data}]}
            try:
                status = await asyncio.wait_for(
                    asyncio.to_thread(self._post, url, body), timeout=_TIMEOUT_SECONDS * 2
                )
            except Exception as exc:  # noqa: BLE001 - the sweep recovers; never fail the request
                logger.warning("wake_publish_failed", extra={"error_type": type(exc).__name__})
                continue
            if status >= 300:
                logger.warning("wake_publish_failed", extra={"status": status})


def build_wake_notifier(
    project: str | None, events_topic: str | None, uploads_topic: str | None
) -> PubSubWakeNotifier | None:
    if project is None or events_topic is None or uploads_topic is None:
        return None
    return PubSubWakeNotifier(
        project=project, events_topic=events_topic, uploads_topic=uploads_topic
    )


class PushAuthError(Exception):
    """The push request does not carry a valid token for an allowed invoker."""


KeyResolver = Callable[[str], Any]


class PushAuthVerifier:
    """Verifies the Google OIDC token that Pub/Sub, Cloud Tasks and Cloud Scheduler attach."""

    def __init__(
        self,
        *,
        audience: str,
        allowed_emails: Iterable[str],
        key_resolver: KeyResolver | None = None,
    ) -> None:
        self._audience = audience
        self._allowed = frozenset(email.lower() for email in allowed_emails)
        if not self._allowed:
            raise ValueError("At least one invoker identity is required.")
        if key_resolver is None:
            client = jwt.PyJWKClient(
                GOOGLE_OIDC_JWKS_URL, cache_keys=True, lifespan=3600, timeout=5
            )

            def key_resolver(token: str) -> Any:
                return client.get_signing_key_from_jwt(token).key

        self._key_resolver = key_resolver

    async def verify(self, authorization: str | None) -> str:
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token or len(token) > _MAX_TOKEN_LENGTH:
            raise PushAuthError("missing bearer token")
        try:
            key = await asyncio.to_thread(self._key_resolver, token)
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self._audience,
                leeway=30,
                options={"require": ["iss", "aud", "exp", "iat", "email"]},
            )
        except (jwt.PyJWTError, OSError) as exc:
            raise PushAuthError(type(exc).__name__) from None
        email = str(claims.get("email", "")).lower()
        if (
            claims.get("iss") not in GOOGLE_ISSUERS
            or claims.get("email_verified") is not True
            or email not in self._allowed
        ):
            raise PushAuthError("not an allowed invoker")
        return email


class CloudTasksWakeScheduler:
    """Schedules one wake-up task at a deadline; one task per minute at most (named tasks)."""

    def __init__(
        self,
        *,
        queue: str,
        target_url: str,
        invoker_email: str,
        audience: str,
        poster: Poster | None = None,
    ) -> None:
        self._url = f"https://cloudtasks.googleapis.com/v2/{queue}/tasks"
        self._queue = queue
        self._target = target_url
        self._invoker = invoker_email
        self._audience = audience
        self._poster = poster

    def _post(self, url: str, body: dict[str, Any]) -> int:
        if self._poster is None:
            self._poster = _google_poster()
        return self._poster(url, body)

    async def schedule(self, at: datetime) -> bool:
        """``True`` if a task now exists for that minute (created or already there)."""
        minute = int(at.astimezone(UTC).timestamp()) // 60 + 1  # never earlier than the deadline
        body = {
            "task": {
                "name": f"{self._queue}/tasks/wake-{minute}",
                "scheduleTime": datetime.fromtimestamp(minute * 60, UTC).isoformat(),
                "httpRequest": {
                    "httpMethod": "POST",
                    "url": self._target,
                    "headers": {"Content-Type": "application/json"},
                    "body": base64.b64encode(b"{}").decode(),
                    "oidcToken": {
                        "serviceAccountEmail": self._invoker,
                        "audience": self._audience,
                    },
                },
            }
        }
        try:
            status = await asyncio.to_thread(self._post, self._url, body)
        except Exception as exc:  # noqa: BLE001 - the sweep still runs every 10 minutes
            logger.warning("wake_schedule_failed", extra={"error_type": type(exc).__name__})
            return False
        if status in (200, 409):  # 409: this minute's task already exists
            return True
        logger.warning("wake_schedule_failed", extra={"status": status})
        return False
