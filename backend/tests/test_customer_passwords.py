"""Customer password hashing and policy (owner D-131)."""

from __future__ import annotations

import pytest

from strading.customer_auth import passwords
from strading.customer_auth.passwords import PasswordPolicyError

pytestmark = pytest.mark.anyio

GOOD = "Plum7harbour!Kite"


@pytest.mark.parametrize(
    "password",
    [
        "Short1x",  # too short
        "x" * 129,  # too long
        " Plum7harbour!Kite",  # leading space
        "PlumharbourKite",  # no digit
        "1234567890123",  # no letter
        "aaaa1111aaaa",  # too few different characters
        "Password2024!",  # a common word with digits and symbols
        "Krishna@2024",  # a common Indian name
        "Abcdefgh1234",  # a run
        "Qwertyuiop9!",  # a keyboard row
        "STrading2026!x",  # the app's name
    ],
)
def test_weak_passwords_are_refused(password: str) -> None:
    with pytest.raises(PasswordPolicyError):
        passwords.validate_new_password(password)


def test_the_phone_number_and_username_are_refused() -> None:
    with pytest.raises(PasswordPolicyError):
        passwords.validate_new_password("Kite9876500011x", phone_digits="+919876500011")
    with pytest.raises(PasswordPolicyError):
        passwords.validate_new_password("Moonriver77!x", username="moonriver")


def test_a_strong_password_is_accepted_and_passwords_need_not_be_unique() -> None:
    assert passwords.validate_new_password(GOOD, phone_digits="+919876500011", username="kite_user")
    # The same password for two customers is fine (D-131): nothing compares across accounts.
    assert passwords.validate_new_password(GOOD, username="someone_else")


def test_confirmation_is_checked_exactly() -> None:
    passwords.check_confirmation(GOOD, GOOD)
    with pytest.raises(PasswordPolicyError):
        passwords.check_confirmation(GOOD, GOOD.lower())


async def test_argon2id_hash_and_verify() -> None:
    stored = await passwords.hash_password(GOOD)
    assert stored.startswith("$argon2id$v=19$m=65536,t=3,p=2$")
    assert GOOD not in stored
    assert await passwords.verify_password(stored, GOOD)
    assert not await passwords.verify_password(stored, GOOD + "x")
    # No stored hash (unknown account or no password): refused after the same work.
    assert not await passwords.verify_password(None, GOOD)
    assert not await passwords.verify_password("not-a-hash", GOOD)
    # Two hashes of one password differ (random salt).
    assert stored != await passwords.hash_password(GOOD)


def test_the_customer_hasher_is_not_the_staff_hasher() -> None:
    from strading.staff import crypto  # noqa: PLC0415 - the comparison only

    assert passwords._HASHER is not crypto._HASHER  # isolation check
