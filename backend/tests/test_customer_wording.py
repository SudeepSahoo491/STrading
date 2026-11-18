"""Owner request #14 (2026-11-18): the word "admin" never appears in text customers see.

Customers read the behaviour rules and every error message the API can return. Professional
wording names the STrading authority team or STrading staff instead.
"""

from __future__ import annotations

import re

from strading.behaviour.views import RULES_TEXT
from strading.core.errors import _CATALOGUE

ADMIN = re.compile(r"\badmins?\b", re.IGNORECASE)


def test_the_behaviour_rules_never_say_admin() -> None:
    assert not ADMIN.search(RULES_TEXT)
    assert "STrading authority team" in RULES_TEXT


def test_no_error_message_says_admin() -> None:
    for code, (_status, message) in _CATALOGUE.items():
        assert not ADMIN.search(message), code
