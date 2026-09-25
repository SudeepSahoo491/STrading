"""Request ID format, uniqueness and time ordering."""

from __future__ import annotations

import re
import time

from strading.core.ids import REQUEST_ID_PATTERN, new_request_id, new_ulid


def test_request_id_format() -> None:
    assert re.fullmatch(REQUEST_ID_PATTERN, new_request_id())


def test_ulids_are_unique() -> None:
    assert len({new_ulid() for _ in range(10_000)}) == 10_000


def test_ulid_timestamp_prefix_is_time_ordered() -> None:
    first = new_ulid()
    time.sleep(0.002)
    second = new_ulid()

    assert first[:10] < second[:10]
