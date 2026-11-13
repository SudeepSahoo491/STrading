"""Unit tests for P2 primitives that need no database."""

from __future__ import annotations

import re
import time
import uuid

import pytest

from strading.core.errors import _STATUS_TO_CODE, AppError, ErrorCode, status_for
from strading.core.ids import (
    CORRELATION_ID_PATTERN,
    new_job_id,
    new_public_id,
    normalize_public_id,
    uuid7,
)
from strading.core.request_context import correlation_scope, get_request_id
from strading.db import sql_helpers
from strading.ops.idempotency import _parse_key, fingerprint_request
from strading.ops.outbox import OutboxPayloadError, _check_payload
from strading.tools import local_db_users


# ---------------------------------------------------------------- UUIDv7
def test_uuid7_version_and_variant() -> None:
    value = uuid7()
    assert value.version == 7
    assert value.variant == uuid.RFC_4122


def test_uuid7_is_strictly_increasing_within_a_process() -> None:
    values = [uuid7() for _ in range(20_000)]  # many per millisecond
    assert values == sorted(values)
    assert len(set(values)) == len(values)


def test_uuid7_is_time_ordered_and_unique() -> None:
    first = uuid7()
    time.sleep(0.002)
    second = uuid7()
    assert first.int >> 80 < second.int >> 80
    assert len({uuid7() for _ in range(10_000)}) == 10_000


# ---------------------------------------------------------------- public IDs
def test_public_id_format() -> None:
    public_id = new_public_id("ORD")
    assert re.fullmatch(r"^ORD-[0-9A-HJKMNP-TV-Z]{12}$", public_id)


def test_public_ids_are_unique_and_non_sequential() -> None:
    ids = [new_public_id("LIC") for _ in range(10_000)]
    assert len(set(ids)) == len(ids)
    assert ids != sorted(ids)


def test_unregistered_prefix_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unregistered"):
        new_public_id("XYZ")


def test_normalize_accepts_human_typing() -> None:
    assert normalize_public_id(" ord-7f42k91qxm3a ") == "ORD-7F42K91QXM3A"
    assert normalize_public_id("ORD-7F42K9IQXMOA") == "ORD-7F42K91QXM0A"  # I->1, O->0


@pytest.mark.parametrize(
    "raw", ["ORD7F42K91QXM3A", "ORD-SHORT", "XYZ-7F42K91QXM3A", "ORD-7F42K91QXM3U"]
)
def test_normalize_rejects_malformed(raw: str) -> None:
    with pytest.raises(ValueError, match="Malformed"):
        normalize_public_id(raw)


def test_normalize_can_require_a_type() -> None:
    with pytest.raises(ValueError, match="wrong type"):
        normalize_public_id("ORD-7F42K91QXM3A", expected_prefix="LIC")


# ---------------------------------------------------------------- correlation
def test_correlation_scope_binds_and_resets() -> None:
    assert get_request_id() is None
    with correlation_scope() as correlation_id:
        assert get_request_id() == correlation_id
        assert re.fullmatch(CORRELATION_ID_PATTERN, correlation_id)
        assert correlation_id.startswith("JOB-")
    assert get_request_id() is None


def test_job_ids_are_unique() -> None:
    assert len({new_job_id() for _ in range(1_000)}) == 1_000


# ---------------------------------------------------------------- errors
def test_idempotency_reuse_shares_422_without_hijacking_validation() -> None:
    assert status_for(ErrorCode.IDEMPOTENCY_KEY_REUSED) == 422
    assert _STATUS_TO_CODE[422] is ErrorCode.VALIDATION_ERROR


# ---------------------------------------------------------------- idempotency helpers
def test_fingerprint_depends_on_method_endpoint_and_body() -> None:
    base = fingerprint_request("POST", "orders.create", b'{"a":1}')
    assert base == fingerprint_request("post", "orders.create", b'{ "a" : 1 }')
    assert base != fingerprint_request("PUT", "orders.create", b'{"a":1}')
    assert base != fingerprint_request("POST", "orders.cancel", b'{"a":1}')
    assert base != fingerprint_request("POST", "orders.create", b'{"a":2}')
    assert fingerprint_request("POST", "e", b"not json") != fingerprint_request("POST", "e", b"")


def test_key_parsing() -> None:
    key = uuid.uuid4()
    assert _parse_key(str(key)) == key
    with pytest.raises(AppError):
        _parse_key(None)
    with pytest.raises(AppError):
        _parse_key("123")


# ---------------------------------------------------------------- outbox payload guard
@pytest.mark.parametrize(
    "payload",
    [
        {"password": "x"},
        {"user": {"otp": "1"}},
        {"items": [{"refresh_token": "t"}]},
        {"api_key": 1},
    ],
)
def test_secret_keys_are_rejected_from_outbox_payloads(payload: dict[str, object]) -> None:
    with pytest.raises(OutboxPayloadError):
        _check_payload(payload)


def test_ordinary_payloads_are_accepted() -> None:
    _check_payload({"order_id": "ORD-7F42K91QXM3A", "items": [{"sku": "x"}], "count": 2})


# ---------------------------------------------------------------- SQL helpers
@pytest.mark.parametrize(
    "bad", ["audit_logs", "audit.audit_logs; DROP TABLE x", "Audit.Logs", "a.b.c"]
)
def test_sql_helpers_reject_unsafe_identifiers(bad: str) -> None:
    with pytest.raises(ValueError, match="identifier"):
        sql_helpers.append_only_guard(bad)


def test_append_only_guard_covers_update_delete_and_truncate() -> None:
    statements = " ".join(sql_helpers.append_only_guard("ledger.rewards"))
    assert "BEFORE UPDATE OR DELETE ON ledger.rewards" in statements
    assert "BEFORE TRUNCATE ON ledger.rewards" in statements


def test_append_only_grants_never_grant_update_or_delete() -> None:
    statements = " ".join(sql_helpers.append_only_grants("ledger.rewards"))
    assert "UPDATE" not in statements
    assert "DELETE" not in statements


# ---------------------------------------------------------------- local-only tooling
@pytest.mark.parametrize("env", [None, "dev", "staging", "prod"])
def test_local_db_users_refuses_outside_local_and_test(
    monkeypatch: pytest.MonkeyPatch, env: str | None
) -> None:
    if env is None:
        monkeypatch.delenv("STRADING_ENV", raising=False)
    else:
        monkeypatch.setenv("STRADING_ENV", env)
    monkeypatch.setenv("STRADING_MIGRATION_DATABASE_URL", "postgresql+asyncpg://x@127.0.0.1:1/x")
    assert local_db_users.main() == 2
