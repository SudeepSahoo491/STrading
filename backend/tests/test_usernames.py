"""Reserved usernames (Q-039): normalization and matching, against the seeded V1 policy."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from pydantic import ValidationError

from strading.auth.usernames import ReservedUsernames, is_reserved

MIGRATION = Path(__file__).parents[1] / "migrations" / "versions" / "0008_orders_payments.py"


def _seeded() -> ReservedUsernames:
    spec = importlib.util.spec_from_file_location("migration_0008", MIGRATION)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    params = next(p for key, p, _ in module.POLICIES if key == "usernames.reserved")
    return ReservedUsernames.model_validate(params)


@pytest.mark.parametrize(
    "name",
    [
        "admin", "ADMIN", "Admin", "adm1n", "Adm1n_", "the_admin", "admin_2026", "SuperAdmin",
        "super_admin", "administrator", "moderator", "the_moderator", "support", "supp0rt",
        "StradingSupport", "support_desk", "staff", "staff_bob", "system", "sys_tem",
        "security", "s3curity", "official", "officia1", "Official_News", "strading",
        "strading_help", "helpdesk", "mod", "Mod_x", "help", "root", "trading", "platform",
        "team", "team_rocket", "r00t",
    ],
)  # fmt: skip
def test_impersonating_names_are_reserved(name: str) -> None:
    assert is_reserved(name, _seeded())


@pytest.mark.parametrize(
    "name",
    [
        "sudeep", "BobTrader", "alice", "model", "modern", "helpful", "rooted", "teams_fan_x",
        "badminton", "bad_minton", "tradingfan", "platformer", "Kalinga_Art", "photo_asha",
    ],
)  # fmt: skip
def test_ordinary_names_stay_available(name: str) -> None:
    assert not is_reserved(name, _seeded())


def test_the_policy_needs_its_terms_in_normalized_form() -> None:
    with pytest.raises(ValidationError):
        ReservedUsernames.model_validate({"prefix_terms": []})
    with pytest.raises(ValidationError):
        ReservedUsernames.model_validate({"prefix_terms": ["Admin"]})  # never mixed case
    with pytest.raises(ValidationError):
        ReservedUsernames.model_validate({"prefix_terms": ["admin"], "extra": 1})
