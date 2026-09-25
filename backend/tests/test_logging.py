"""Masked structured logging (PDF §68)."""

from __future__ import annotations

import json
import logging
import sys

import pytest

from strading.core.config import Settings
from strading.core.logging_config import JsonFormatter, TextFormatter, configure_logging
from strading.core.masking import REDACTED, mask_digits, mask_mapping, mask_text

# Built at runtime so secret scanners do not flag test fixtures.
FAKE_KEY = "abcDEF" + "123456"
FAKE_JWT = "eyJ" + "hbGciOiJIUzI1NiJ9" + "." + "eyJzdWIiOiIxIn0" + "." + "c2lnbmF0dXJl"


@pytest.mark.parametrize(
    ("raw", "must_not_contain", "must_contain"),
    [
        ("phone +91 98765 43210 logged", "98765", "******3210"),
        ("phone 9876543210 logged", "987654", "******3210"),
        ("phone +919876543210 logged", "9876543", "3210"),
        ("account 123456789012 credited", "12345678", "********9012"),
        ("card 4111 1111 1111 1111 used", "4111 1111", "1111"),
        (f"Authorization: Bearer {FAKE_JWT}", FAKE_JWT, REDACTED),
        (f"token {FAKE_JWT} seen", FAKE_JWT, REDACTED),
        ("password=hunter2&next=1", "hunter2", REDACTED),
        ('{"otp": "482913"}', "482913", REDACTED),
        ("your OTP is 482913", "482913", REDACTED),
        ("api_key: " + FAKE_KEY, FAKE_KEY, REDACTED),
        ("postgresql://app:s3cretpw@db:5432/strading", "s3cretpw", REDACTED),
        ("paid to rahul.kumar@okaxis today", "rahul.kumar", "r***@okaxis"),
        ("mail sudeep@example.com", "sudeep@", "s***@example.com"),
    ],
)
def test_mask_text(raw: str, must_not_contain: str, must_contain: str) -> None:
    masked = mask_text(raw)

    assert must_not_contain not in masked
    assert must_contain in masked


@pytest.mark.parametrize(
    "safe",
    [
        "request_completed",
        "REQ-01M3C820MQJ70B6D9BB1H4181R",
        "2026-09-25T12:18:48.594384+00:00",
        "status 200 in 12.5 ms",
        "order ORD-7F42K91Q moved to UNDER_REVIEW",
    ],
)
def test_mask_text_leaves_ordinary_text_alone(safe: str) -> None:
    assert mask_text(safe) == safe


def test_mask_digits_keeps_last_four() -> None:
    assert mask_digits("+91 98765 43210") == "********3210"
    assert mask_digits("123") == "***"


def test_mask_mapping_by_key_name() -> None:
    masked = mask_mapping(
        {
            "password": "hunter2",
            "refresh_token": "abc",
            "otp": 123456,
            "user_pin": "1234",
            "phone": "+919876543210",
            "account_number": "123456789012",
            "nested": {"api_key": "k", "note": "call 9876543210"},
            "items": [{"secret": "x"}],
            "shipping_city": "Bhubaneswar",
            "count": 3,
        }
    )

    assert masked["password"] == REDACTED
    assert masked["refresh_token"] == REDACTED
    assert masked["otp"] == REDACTED
    assert masked["user_pin"] == REDACTED
    assert masked["phone"] == "********3210"
    assert masked["account_number"] == "********9012"
    assert masked["nested"] == {"api_key": REDACTED, "note": "call ******3210"}
    assert masked["items"] == [{"secret": REDACTED}]
    assert masked["shipping_city"] == "Bhubaneswar"
    assert masked["count"] == 3


def _record(msg: str, **extra: object) -> logging.LogRecord:
    record = logging.LogRecord("strading.test", logging.INFO, __file__, 1, msg, None, None)
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def test_json_formatter_masks_message_extras_and_exception() -> None:
    try:
        raise ValueError("password=hunter2")
    except ValueError:
        exc_info = sys.exc_info()
    record = _record(
        "login for 9876543210",
        request_id="REQ-X",
        service="api",
        env="test",
        phone="+919876543210",
        otp="482913",
    )
    record.exc_info = exc_info

    payload = json.loads(JsonFormatter().format(record))

    assert payload["message"] == "login for ******3210"
    assert payload["phone"] == "********3210"
    assert payload["otp"] == REDACTED
    assert payload["request_id"] == "REQ-X"
    assert payload["severity"] == "INFO"
    assert "hunter2" not in payload["exception"]
    assert "ValueError" in payload["exception"]


def test_text_formatter_masks_the_whole_line() -> None:
    record = _record("otp=482913 for 9876543210", request_id="REQ-Y", token="abc")

    line = TextFormatter().format(record)

    assert "482913" not in line
    assert "9876543210" not in line
    assert '"token": "[REDACTED]"' in line
    assert "[REQ-Y]" in line


def test_configure_logging_is_idempotent_and_routes_uvicorn() -> None:
    settings = Settings(env="test", database_url=None, redis_url=None, log_json=False)
    configure_logging(settings)
    configure_logging(settings)

    ours = [h for h in logging.getLogger().handlers if getattr(h, "_strading_handler", False)]
    assert len(ours) == 1
    assert isinstance(ours[0].formatter, TextFormatter)
    assert logging.getLogger("uvicorn.error").handlers == []
    assert logging.getLogger("uvicorn.error").propagate is True
    assert logging.getLogger("uvicorn.access").disabled is True
