"""The attestation status-list cache and the replay guard (D-139)."""

from __future__ import annotations

from collections.abc import Mapping

import pytest

from strading.auth.attestation_status import (
    DEFAULT_MAX_AGE_SECONDS,
    MIN_MAX_AGE_SECONDS,
    STALE_GRACE_SECONDS,
    AttestationStatusList,
    max_age_seconds,
)
from strading.auth.replay import MemoryReplayGuard

pytestmark = pytest.mark.anyio


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Source:
    def __init__(self) -> None:
        self.documents: list[Mapping[str, object] | Exception] = []
        self.cache_control: str | None = "max-age=600"
        self.calls = 0

    def __call__(self) -> tuple[Mapping[str, object], str | None]:
        self.calls += 1
        item = self.documents.pop(0)
        if isinstance(item, Exception):
            raise item
        return item, self.cache_control


def listed(*serials: str) -> dict[str, object]:
    return {"entries": {s: {"status": "REVOKED"} for s in serials}}


async def test_the_list_is_fetched_once_per_max_age() -> None:
    clock, source = Clock(), Source()
    source.documents = [listed("aa"), listed("aa", "bb")]
    status = AttestationStatusList(source, clock=clock)
    assert not status.loaded
    assert await status.current() == {"aa": "REVOKED"}
    clock.now += 599
    assert await status.current() == {"aa": "REVOKED"}
    assert source.calls == 1
    clock.now += 2
    assert await status.current() == {"aa": "REVOKED", "bb": "REVOKED"}
    assert source.calls == 2


async def test_a_failed_refresh_keeps_the_last_copy_for_a_bounded_time() -> None:
    clock, source = Clock(), Source()
    source.documents = [listed("aa"), RuntimeError("down"), RuntimeError("down")]
    status = AttestationStatusList(source, clock=clock)
    await status.current()
    clock.now += 601
    assert await status.current() == {"aa": "REVOKED"}  # stale but within grace
    clock.now += STALE_GRACE_SECONDS
    assert await status.current() is None  # too old to trust; registration waits


async def test_without_any_copy_the_list_is_unavailable_not_empty() -> None:
    source = Source()
    source.documents = [RuntimeError("down")]
    assert await AttestationStatusList(source, clock=Clock()).current() is None


async def test_a_malformed_document_is_treated_like_a_failed_fetch() -> None:
    source = Source()
    source.documents = [{"nope": 1}, listed("cc")]
    status = AttestationStatusList(source, clock=Clock(), initial={"aa": "REVOKED"})
    assert await status.current() == {"aa": "REVOKED"}


@pytest.mark.parametrize(
    ("header", "seconds"),
    [
        (None, DEFAULT_MAX_AGE_SECONDS),
        ("public, max-age=7200", 7200),
        ("max-age=5", MIN_MAX_AGE_SECONDS),
        ("no-cache", DEFAULT_MAX_AGE_SECONDS),
    ],
)
def test_cache_control_sets_the_refresh_interval(header: str | None, seconds: int) -> None:
    assert max_age_seconds(header) == seconds


async def test_the_memory_replay_guard_accepts_a_marker_once_per_ttl() -> None:
    guard = MemoryReplayGuard()
    assert await guard.first_use("s", "m", ttl_seconds=60)
    assert not await guard.first_use("s", "m", ttl_seconds=60)
    assert await guard.first_use("other-scope", "m", ttl_seconds=60)
    await guard.close()
    assert await guard.first_use("s", "m", ttl_seconds=60)
