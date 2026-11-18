"""Per-request context shared by logging, the envelope, audit rows and outbox events.

HTTP requests bind a ``REQ-`` ID in the request middleware. Work that does not start from an
HTTP request (outbox dispatcher, workers, timers) must open a ``correlation_scope()`` so its
logs and audit rows still carry a correlation ID (``JOB-...``).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

from strading.core.ids import new_job_id

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
_audit_client: ContextVar[dict[str, str] | None] = ContextVar("audit_client", default=None)


def get_audit_client() -> dict[str, str] | None:
    """Which staff session and device made this request (P11A, D-106), or ``None``."""
    return _audit_client.get()


def bind_audit_client(client: dict[str, str] | None) -> None:
    """Set by the admin API after it authenticated an Android session; audit rows include it."""
    _audit_client.set(client)


def get_request_id() -> str | None:
    return _request_id.get()


# The error code a refused request answered with, for the access-log line (Phase 13: a 4xx
# must say which refusal it was). A mutable holder per request, so the middleware sees it
# even when the handler ran in a copied context.
_outcome: ContextVar[dict[str, str] | None] = ContextVar("request_outcome", default=None)


def bind_request_outcome() -> dict[str, str]:
    """Start a fresh holder for this request; the middleware reads it when the request ends."""
    holder: dict[str, str] = {}
    _outcome.set(holder)
    return holder


def record_error_code(code: str) -> None:
    """Remember the envelope's error code for this request's access-log line."""
    holder = _outcome.get()
    if holder is not None:
        holder["error_code"] = str(code)


def bind_request_id(request_id: str) -> Token[str | None]:
    """Bind the ID for the current request; returns a token for ``reset_request_id``."""
    return _request_id.set(request_id)


def reset_request_id(token: Token[str | None]) -> None:
    _request_id.reset(token)


@contextmanager
def correlation_scope(correlation_id: str | None = None) -> Iterator[str]:
    """Bind a correlation ID (default: a new ``JOB-`` ID) for non-HTTP work."""
    token = bind_request_id(correlation_id or new_job_id())
    try:
        yield _request_id.get() or ""
    finally:
        reset_request_id(token)
