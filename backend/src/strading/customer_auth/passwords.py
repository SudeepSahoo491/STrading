"""Customer passwords (owner D-131): Argon2id, a strong-password policy and a blocklist.

* **Hashing**: Argon2id (``argon2-cffi``) at OWASP's baseline or stronger (64 MiB, 3 passes,
  2 lanes), off the event loop. A separate hasher instance from the staff one, so customer and
  staff credentials share no code path (D-082 is unchanged).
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
import re
import secrets
from functools import lru_cache
from importlib import resources
from typing import Final

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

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


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_HASHER.hash, password)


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
    return await asyncio.to_thread(_verify, stored_hash, password)
