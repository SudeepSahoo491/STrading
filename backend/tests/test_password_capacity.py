"""F6: password hashing is bounded per process, sized from the container's Cloud Run limits.

Argon2id holds 64 MiB per running hash, and on one vCPU a second hash at once adds memory, not
speed. These tests prove the pool never runs more than its workers, never lets more than its
waiting limit queue, releases capacity on errors and cancellation, never deadlocks, and that an
overload reaches the customer as a calm 503 with Retry-After, never a 500 or internal detail.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from strading.api.main import create_api_app
from strading.customer_auth import passwords, service
from strading.customer_auth.passwords import (
    ARGON2_MEMORY_MIB,
    HASHING_MEMORY_SHARE,
    HashCapacity,
    PasswordWorkOverloaded,
    derive_hash_workers,
)
from tests.conftest import make_settings

pytestmark = pytest.mark.anyio

STRONG = "Plum7harbour!Kite"


class Gauge:
    """A stand-in for Argon2 that records how many run at once and can be held or made to fail."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.running = 0
        self.peak = 0
        self.release = threading.Event()
        self.started = threading.Semaphore(0)

    def work(self, value: str, *, fail: bool = False) -> str:
        with self.lock:
            self.running += 1
            self.peak = max(self.peak, self.running)
        self.started.release()
        try:
            self.release.wait(timeout=5)
            if fail:
                raise RuntimeError("hash failed")
            return value.upper()
        finally:
            with self.lock:
                self.running -= 1


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def gauge() -> Iterator[Gauge]:
    g = Gauge()
    yield g
    g.release.set()


async def _wait_until(predicate: object, limit_seconds: float = 5.0) -> None:
    deadline = time.monotonic() + limit_seconds
    while not predicate():  # type: ignore[operator]
        assert time.monotonic() < deadline, "timed out"
        await asyncio.sleep(0.01)


# ---- sizing from the Cloud Run limits ---------------------------------------------------------
@pytest.mark.parametrize(
    ("cpu", "memory_mib", "workers"),
    [
        (1, 1024, 1),  # the api service: one vCPU, 1 GiB
        (0.5, 512, 1),  # never zero
        (2, 1024, 2),
        (4, 1024, 4),  # a quarter of 1 GiB holds exactly four 64 MiB hashes
        (8, 1024, 4),  # memory caps it
        (2, 256, 1),
    ],
)
def test_workers_follow_cpu_and_never_exceed_a_quarter_of_memory(
    cpu: float, memory_mib: int, workers: int
) -> None:
    assert derive_hash_workers(cpu, memory_mib) == workers


@pytest.mark.parametrize(("cpu", "memory_mib"), [(1, 1024), (2, 2048), (4, 4096), (8, 8192)])
def test_running_hashes_fit_in_the_memory_share(cpu: float, memory_mib: int) -> None:
    workers = derive_hash_workers(cpu, memory_mib)
    assert workers * ARGON2_MEMORY_MIB <= memory_mib * HASHING_MEMORY_SHARE


def test_the_api_sizes_its_pool_from_the_configured_limits() -> None:
    create_api_app(make_settings(container_cpu_limit=1.0, container_memory_limit_mib=1024))
    pool = passwords.hash_capacity()
    assert (pool.workers, pool.limit) == (1, 1 + 8)
    create_api_app(
        make_settings(
            container_cpu_limit=2.0,
            container_memory_limit_mib=2048,
            password_hash_waiting_per_worker=3,
        )
    )
    pool = passwords.hash_capacity()
    assert (pool.workers, pool.limit) == (2, 2 + 6)
    create_api_app(make_settings())  # back to the api service's defaults


# ---- the pool ---------------------------------------------------------------------------------
async def test_never_more_than_the_workers_run_and_extra_callers_are_refused(gauge: Gauge) -> None:
    pool = HashCapacity(workers=2, waiting=3)
    tasks = [asyncio.create_task(pool.run(gauge.work, f"p{i}")) for i in range(5)]
    await _wait_until(lambda: gauge.running == 2)
    await asyncio.sleep(0.1)  # give a third the chance to start, if it could
    assert gauge.running == 2
    assert pool.in_flight == 5
    with pytest.raises(PasswordWorkOverloaded):  # the sixth exceeds workers + waiting
        await pool.run(gauge.work, "p6")
    gauge.release.set()
    assert await asyncio.gather(*tasks) == [f"P{i}" for i in range(5)]
    assert gauge.peak == 2
    assert pool.in_flight == 0
    pool.shutdown()


async def test_a_failing_hash_releases_its_capacity(gauge: Gauge) -> None:
    pool = HashCapacity(workers=1, waiting=0)
    gauge.release.set()
    for _ in range(3):
        with pytest.raises(RuntimeError, match="hash failed"):
            await pool.run(lambda value: gauge.work(value, fail=True), "x")
        assert pool.in_flight == 0
    assert await pool.run(gauge.work, "ok") == "OK"
    pool.shutdown()


async def test_cancellation_never_leaks_a_slot_or_deadlocks(gauge: Gauge) -> None:
    pool = HashCapacity(workers=1, waiting=1)
    running = asyncio.create_task(pool.run(gauge.work, "a"))
    await _wait_until(lambda: gauge.running == 1)
    queued = asyncio.create_task(pool.run(gauge.work, "b"))
    await _wait_until(lambda: pool.in_flight == 2)

    # A queued request that is cancelled is withdrawn at once and frees its slot.
    queued.cancel()
    with pytest.raises(asyncio.CancelledError):
        await queued
    await _wait_until(lambda: pool.in_flight == 1)

    # A request whose hash already runs keeps its slot until the thread ends (memory bound).
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert pool.in_flight == 1
    gauge.release.set()
    await _wait_until(lambda: pool.in_flight == 0)

    # Nothing is stuck: the pool serves again at full capacity.
    assert await asyncio.wait_for(pool.run(gauge.work, "c"), timeout=5) == "C"
    assert await asyncio.wait_for(pool.run(gauge.work, "d"), timeout=5) == "D"
    assert gauge.peak == 1
    pool.shutdown()


async def test_real_argon2_hashing_and_verification_still_work_through_the_pool() -> None:
    passwords.configure_hash_capacity(cpu_limit=1, memory_limit_mib=1024, waiting_per_worker=8)
    stored = await passwords.hash_password(STRONG)
    assert stored.startswith("$argon2id$v=19$m=65536,t=3,p=2$")
    assert await passwords.verify_password(stored, STRONG) is True
    assert await passwords.verify_password(stored, STRONG + "x") is False
    assert await passwords.verify_password(None, STRONG) is False
    assert passwords.hash_capacity().in_flight == 0


async def test_real_hashes_never_exceed_one_at_a_time_on_one_vcpu(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    passwords.configure_hash_capacity(cpu_limit=1, memory_limit_mib=1024, waiting_per_worker=8)
    seen = {"now": 0, "peak": 0}
    lock = threading.Lock()
    real = passwords._HASHER

    class Counted:
        """The real Argon2 hasher, counting how many hashes run at once."""

        def hash(self, value: str) -> str:
            with lock:
                seen["now"] += 1
                seen["peak"] = max(seen["peak"], seen["now"])
            try:
                return real.hash(value)
            finally:
                with lock:
                    seen["now"] -= 1

    monkeypatch.setattr(passwords, "_HASHER", Counted())
    results = await asyncio.gather(*(passwords.hash_password(STRONG) for _ in range(6)))
    assert len(set(results)) == 6  # six distinct salted hashes
    assert seen["peak"] == 1  # 6 x 64 MiB never at once: 64 MiB peak


# ---- what the customer sees when the pool is full -------------------------------------------
def test_overload_is_a_calm_503_with_retry_after(monkeypatch: pytest.MonkeyPatch) -> None:

    async def full(*_: object) -> str:
        raise PasswordWorkOverloaded

    monkeypatch.setattr(passwords, "hash_password", full)
    monkeypatch.setattr(passwords, "verify_password", full)
    error = service._busy()
    assert error.code.value == "SERVICE_UNAVAILABLE"
    assert error.retry_after_seconds == 2

    app = create_api_app(make_settings(public_site_enabled=True))

    @app.get("/test-overload")
    async def overloaded() -> None:
        try:
            await passwords.hash_password(STRONG)
        except PasswordWorkOverloaded:
            raise service._busy() from None

    with TestClient(app) as client:
        response = client.get("/test-overload")
    assert response.status_code == 503
    assert response.headers["retry-after"] == "2"
    body = response.json()
    assert body["success"] is False
    assert body["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert body["error"]["message"] == "Too many requests right now. Please try again in a moment."
    for leak in ("Traceback", "argon2", "PasswordWorkOverloaded", "thread", "/app/"):
        assert leak not in response.text


# ---- regression guards: every hash and verification goes through the pool, exactly once ------
def test_no_password_work_bypasses_the_pool_in_the_source() -> None:
    """No Argon2 call may run outside the bounded pool (for example via asyncio.to_thread)."""
    import inspect  # noqa: PLC0415 - only this guard needs it

    source = inspect.getsource(passwords)
    assert "to_thread" not in source
    assert "run_in_executor" not in source
    for function in (passwords.hash_password, passwords.verify_password):
        body = inspect.getsource(function)
        assert body.count("_capacity.run(") == 1, function.__name__
        assert body.count("return ") == 1, function.__name__


def test_the_service_hashes_and_verifies_exactly_once_per_request() -> None:
    """One hash per registration, one per password recovery (D-136) and one verification per
    sign-in, each mapped to the 503."""
    import inspect  # noqa: PLC0415 - only this guard needs it

    web = service.CustomerWebService
    for method, call in (
        (web.register, "passwords.hash_password("),
        (web.recover_password, "passwords.hash_password("),
        (web.sign_in, "passwords.verify_password("),
    ):
        body = inspect.getsource(method)
        work = body.count("passwords.hash_password(") + body.count("passwords.verify_password(")
        assert work == 1, method.__name__
        assert body.count(call) == 1, method.__name__
        assert body.count("except passwords.PasswordWorkOverloaded:") == 1, method.__name__
    source = inspect.getsource(service)
    assert source.count("passwords.hash_password(") == 2  # registration and recovery only
    assert source.count("passwords.verify_password(") == 1


async def test_a_full_pool_refuses_both_hashing_and_verification(gauge: Gauge) -> None:
    """Behavioural proof that both public functions use the pool: when it is full, neither
    runs any Argon2 work; both raise PasswordWorkOverloaded at once."""
    passwords.configure_hash_capacity(cpu_limit=1, memory_limit_mib=1024, waiting_per_worker=1)
    pool = passwords.hash_capacity()
    holders = [asyncio.create_task(pool.run(gauge.work, f"h{i}")) for i in range(pool.limit)]
    await _wait_until(lambda: pool.in_flight == pool.limit)
    started_before = gauge.peak
    with pytest.raises(PasswordWorkOverloaded):
        await passwords.hash_password(STRONG)
    with pytest.raises(PasswordWorkOverloaded):
        await passwords.verify_password(None, STRONG)
    assert pool.in_flight == pool.limit  # nothing extra was admitted
    gauge.release.set()
    await asyncio.gather(*holders)
    assert gauge.peak == started_before == 1
    passwords.configure_hash_capacity(cpu_limit=1, memory_limit_mib=1024, waiting_per_worker=8)
