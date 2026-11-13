"""Customer passwords (owner D-131): Argon2id, a strong-password policy and a blocklist.

* **Hashing**: Argon2id (``argon2-cffi``) at OWASP's baseline or stronger (64 MiB, 3 passes,
  2 lanes), off the event loop on a bounded pool sized from the container's limits, so a burst
  of sign-ins can never exhaust memory (F6). A separate hasher instance from the staff one, so
  customer and staff credentials share no code path (D-082 is unchanged).
* **Never stored or logged in plain text**, never returned to a client. Verification of an
  unknown account runs against a dummy hash, so the answer takes the same time either way.
* **Policy**: 10 to 128 characters; letters and digits both present; at least 6 different
  characters; no leading or trailing spaces or control characters; not containing the phone's
  digits or the username; not a common or known-breached password (an embedded list of the most
  common ones plus simple patterns). Passwords are **not** unique across customers.
* **Confirmation** is checked on the server too (``check_confirmation``).
"""

from __future__ import annotations

import asyncio
import math
import re
import secrets
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from functools import lru_cache
from importlib import resources
from typing import Any, Final, TypeVar

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

T = TypeVar("T")

MIN_LENGTH: Final = 10
MAX_LENGTH: Final = 128
ALGORITHM: Final = "argon2id"

_HASHER: Final = PasswordHasher(
    time_cost=3, memory_cost=64 * 1024, parallelism=2, hash_len=32, salt_len=16, type=Type.ID
)
# Keyboard and counting runs that make a password guessable even when it is long.
_RUNS: Final = (
    "0123456789",
    "9876543210",
    "abcdefghijklmnopqrstuvwxyz",
    "qwertyuiop",
    "asdfghjkl",
    "zxcvbnm",
)


class PasswordPolicyError(ValueError):
    """The password does not meet the policy. The message is safe to show to the customer."""


@lru_cache(maxsize=1)
def _common_passwords() -> frozenset[str]:
    text = (
        resources.files("strading.customer_auth")
        .joinpath("common_passwords.txt")
        .read_text(encoding="utf-8")
    )
    return frozenset(
        line.strip().casefold() for line in text.splitlines() if line.strip() and line[0] != "#"
    )


def _normalized_core(password: str) -> str:
    """The password without digits, symbols and case, for the "common word" check."""
    return re.sub(r"[^a-z]", "", password.casefold())


def validate_new_password(password: str, *, phone_digits: str = "", username: str = "") -> str:
    """Return the password if it meets the policy, else raise ``PasswordPolicyError``."""
    if not MIN_LENGTH <= len(password) <= MAX_LENGTH:
        raise PasswordPolicyError(f"Use {MIN_LENGTH} to {MAX_LENGTH} characters.")
    if password.strip() != password or not password.isprintable():
        raise PasswordPolicyError("Don't start or end with a space, and don't use control keys.")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"[0-9]", password):
        raise PasswordPolicyError("Use both letters and numbers.")
    if len(set(password)) < 6:
        raise PasswordPolicyError("Use more different characters.")
    folded = password.casefold()
    if folded in _common_passwords() or _normalized_core(password) in _common_passwords():
        raise PasswordPolicyError("This password is too common. Choose another one.")
    if any(run[i : i + 6] in folded for run in _RUNS for i in range(len(run) - 5)):
        raise PasswordPolicyError("Avoid keyboard or number sequences.")
    digits = re.sub(r"\D", "", phone_digits)[-10:]
    if len(digits) >= 6 and (digits in password or digits[-6:] in password):
        raise PasswordPolicyError("Don't use your phone number in the password.")
    if username and len(username) >= 3 and username.casefold() in folded:
        raise PasswordPolicyError("Don't use your username in the password.")
    if "strading" in folded or "firsttracker" in folded:
        raise PasswordPolicyError("Don't use the app's name in the password.")
    return password


def check_confirmation(password: str, confirmation: str) -> None:
    if not secrets.compare_digest(password.encode("utf-8"), confirmation.encode("utf-8")):
        raise PasswordPolicyError("The two passwords don't match.")


# ---- bounded hashing capacity (F6) -----------------------------------------------------------
# Each Argon2id hash holds ARGON2_MEMORY_MIB for its whole run, and on one vCPU a second hash at
# once gives no extra throughput (measured: 1 at a time ~0.35 s; 2 at once ~0.45 s each, +128 MiB;
# 8 at once ~0.56 s each, +513 MiB). Unbounded, the 40 requests one instance accepts could ask for
# ~2.5 GiB in a 1 GiB container. So hashing runs on its own small thread pool sized from the
# container's configured limits, with a bounded number waiting; beyond that the caller gets
# PasswordWorkOverloaded (the API answers 503 with Retry-After), never an out-of-memory crash.
ARGON2_MEMORY_MIB: Final = 64
HASHING_MEMORY_SHARE: Final = 0.25  # at most a quarter of the container's memory for hashing


class PasswordWorkOverloaded(RuntimeError):  # noqa: N818 - a condition, not a programming error
    """Too many password hashes are running or waiting in this process right now."""


def derive_hash_workers(cpu_limit: float, memory_limit_mib: int) -> int:
    """Concurrent hashes for a container with these Cloud Run limits: one per whole vCPU (more
    adds memory, not speed), and never more than a quarter of the memory allows."""
    by_cpu = max(1, math.floor(cpu_limit))
    by_memory = max(1, math.floor(memory_limit_mib * HASHING_MEMORY_SHARE / ARGON2_MEMORY_MIB))
    return min(by_cpu, by_memory)


class HashCapacity:
    """A bounded pool for Argon2 work: ``workers`` run at once, at most ``waiting`` more queue.

    A slot is released when the work itself ends (done callback), not when the awaiting request
    ends: a cancelled request whose hash already started keeps its slot until the thread is done,
    so memory stays bounded; one still queued is withdrawn at once. Exceptions release too."""

    def __init__(self, workers: int, waiting: int) -> None:
        if workers < 1 or waiting < 0:
            raise ValueError("workers must be at least 1 and waiting at least 0")
        self.workers = workers
        self.limit = workers + waiting
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="argon2")
        self._lock = threading.Lock()
        self._in_flight = 0

    @property
    def in_flight(self) -> int:
        with self._lock:
            return self._in_flight

    def _release(self, _: Future[Any]) -> None:
        with self._lock:
            self._in_flight -= 1

    async def run(self, fn: Callable[..., T], *args: object) -> T:
        with self._lock:
            if self._in_flight >= self.limit:
                raise PasswordWorkOverloaded
            self._in_flight += 1
        try:
            work = self._executor.submit(fn, *args)
        except BaseException:
            with self._lock:
                self._in_flight -= 1
            raise
        work.add_done_callback(self._release)
        # Cancelling the awaiting request cancels the work only if it has not started yet.
        return await asyncio.wrap_future(work)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)


_capacity = HashCapacity(workers=1, waiting=8)


def configure_hash_capacity(
    *, cpu_limit: float, memory_limit_mib: int, waiting_per_worker: int
) -> HashCapacity:
    """Size this process's hashing pool from the container's limits (called at app start)."""
    global _capacity
    workers = derive_hash_workers(cpu_limit, memory_limit_mib)
    old, _capacity = _capacity, HashCapacity(workers, workers * waiting_per_worker)
    old.shutdown()
    return _capacity


def hash_capacity() -> HashCapacity:
    return _capacity


async def hash_password(password: str) -> str:
    return await _capacity.run(_HASHER.hash, password)


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    return _HASHER.hash(secrets.token_urlsafe(16))


def _verify(stored_hash: str | None, password: str) -> bool:
    try:
        return _HASHER.verify(stored_hash or _dummy_hash(), password) and stored_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


async def verify_password(stored_hash: str | None, password: str) -> bool:
    """``True`` only for the right password. ``None`` (no password) costs the same time."""
    return await _capacity.run(_verify, stored_hash, password)
