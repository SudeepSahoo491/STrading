"""Structured logging with request correlation and masking (PDF §68, §86).

Every record carries ``request_id`` (from the request context), ``service`` and ``env``.
The formatter masks the final message, every extra field and any exception text, so no
handler can emit an unmasked value. Query strings are never logged.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any, ClassVar, Protocol

from strading.core.masking import mask_text, mask_value
from strading.core.request_context import get_request_id

_STANDARD_ATTRS = frozenset(
    logging.LogRecord("", 0, "", 0, "", None, None).__dict__.keys()
    | {"message", "asctime", "request_id", "service", "env"}
)
_HANDLER_MARKER = "_strading_handler"
_THIRD_PARTY_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access", "fastapi")


class ContextFilter(logging.Filter):
    """Attach request_id/service/env to every record passing through the handler."""

    def __init__(self, service: str, env: str) -> None:
        super().__init__()
        self._service = service
        self._env = env

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "request_id", None) is None:
            record.request_id = get_request_id()
        record.service = self._service
        record.env = self._env
        return True


def _extras(record: logging.LogRecord) -> dict[str, Any]:
    return {
        key: mask_value(key, value)
        for key, value in record.__dict__.items()
        if key not in _STANDARD_ATTRS and not key.startswith("_")
    }


class JsonFormatter(logging.Formatter):
    """One masked JSON object per line (Cloud Logging reads ``severity``)."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "severity": record.levelname,
            "logger": record.name,
            "message": mask_text(record.getMessage()),
            "service": getattr(record, "service", None),
            "env": getattr(record, "env", None),
            "request_id": getattr(record, "request_id", None),
        }
        payload.update(_extras(record))
        if record.exc_info:
            payload["exception"] = mask_text(self.formatException(record.exc_info))
        return json.dumps(payload, default=str, ensure_ascii=False)


class TextFormatter(logging.Formatter):
    """Human-readable local format; the whole rendered line is masked."""

    default_format: ClassVar[str] = (
        "%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"
    )

    def __init__(self) -> None:
        super().__init__(self.default_format)

    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        extras = _extras(record)
        if extras:
            line = f"{line} {json.dumps(extras, default=str, ensure_ascii=False)}"
        return mask_text(line)


class LoggingSettings(Protocol):
    """What logging needs from a service's settings (the API's or the media worker's)."""

    @property
    def service_name(self) -> str: ...
    @property
    def env(self) -> str: ...
    @property
    def log_json(self) -> bool: ...
    @property
    def log_level(self) -> str: ...


def configure_logging(settings: LoggingSettings) -> None:
    """Install the masked handler on the root logger. Safe to call repeatedly."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _HANDLER_MARKER, False):
            root.removeHandler(handler)

    handler = logging.StreamHandler(sys.stdout)
    setattr(handler, _HANDLER_MARKER, True)
    handler.addFilter(ContextFilter(settings.service_name, settings.env))
    handler.setFormatter(JsonFormatter() if settings.log_json else TextFormatter())
    root.addHandler(handler)
    root.setLevel(settings.log_level)

    # Route server/framework loggers through the masked root handler only.
    for name in _THIRD_PARTY_LOGGERS:
        third_party = logging.getLogger(name)
        third_party.handlers.clear()
        third_party.propagate = True
    # Uvicorn's access log includes query strings; our own access log replaces it.
    logging.getLogger("uvicorn.access").disabled = True
