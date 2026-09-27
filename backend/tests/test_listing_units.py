"""P5 unit tests: policies, FIFO allocation, the worked examples, the lot-eligibility contract,
price limits, staff authorization, control rules and request validation (no database)."""

from __future__ import annotations

import importlib.util
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import ValidationError

from strading.api.routes.listing_schemas import ListingCreateIn, ListingLimitIn, ListingUpdateIn
from strading.auth.context import AuthContext
from strading.auth.staff import MODERATION_ROLES, StaffPrincipal, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.domain.money import purchase_reward_paise
from strading.listings import controls
from strading.listings.capacity import (
    CapacityError,
    allocate_fifo,
    allocate_with_shortfall,
    lot_eligibility,
)
from strading.listings.policies import (
    parse_licence_types,
    parse_price_bands,
    parse_price_rules,
)
from strading.listings.service import check_price, reward_out

MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "migrations"
    / "versions"
    / "0007_listings_and_capacity.py"
)


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("m0007", MIGRATION)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


M0007 = _migration()
A, B, C = (uuid.UUID(int=n) for n in (1, 2, 3))


# ---- policies (seeded by migration 0007) ---------------------------------------------------
def test_the_seeded_policies_parse_and_hold_the_owner_values() -> None:
    rules = parse_price_rules(M0007.PRICE_RULES)
    assert rules is not None
    assert (rules.min_price_paise, rules.max_price_paise) == (10_100, 1_000_000)  # ₹101, ₹10,000
    bands = parse_price_bands(M0007.PRICE_BANDS)
    assert bands is not None
    assert [b.band_id for b in bands.bands] == ["100_500", "500_1999", "2000_10000"]
    types = parse_licence_types(M0007.LICENCE_TYPES)
    assert types is not None
    assert set(types.codes) == {"PERSONAL_NO_RESALE", "PERSONAL_RESALE"}  # D-051: no commercial
    assert types.codes["PERSONAL_RESALE"].resale_allowed is True
    assert types.codes["PERSONAL_RESALE"].transfer_allowed is True
    assert types.codes["PERSONAL_NO_RESALE"].resale_allowed is False
    assert all(
        not t.derivative_creation_allowed and not t.derivative_resale_allowed
        for t in types.codes.values()
    )


def test_the_p8_control_list_matches_the_database_function() -> None:
    assert M0007.P8_CONTROLS == controls.P8_CONTROLS


@pytest.mark.parametrize(
    "params",
    [
        None,
        {},
        {"min_price_paise": 10_100},
        {"min_price_paise": 20_000, "max_price_paise": 10_000},
        {"min_price_paise": True, "max_price_paise": 1_000_000},
        {"min_price_paise": 10_100, "max_price_paise": 1_000_000, "extra": 1},
        {
            "min_price_paise": 10_100,
            "max_price_paise": 1_000_000,
            "category_max_price_paise": {"CAR": 5},
        },
    ],
)
def test_malformed_price_rules_fail_closed(params: dict[str, Any] | None) -> None:
    assert parse_price_rules(params) is None


def test_a_category_maximum_can_only_lower_the_global_one() -> None:
    rules = parse_price_rules(
        {
            "min_price_paise": 10_100,
            "max_price_paise": 1_000_000,
            "category_max_price_paise": {"PHOTO": 50_000},
        }
    )
    assert rules is not None
    assert rules.max_for("PHOTO") == 50_000
    assert rules.max_for("VIDEO") == 1_000_000


@pytest.mark.parametrize(
    "params",
    [
        {"bands": []},
        {"bands": [{"min_paise": 50_050, "max_paise": 60_000}]},  # not whole rupees
        {"bands": [{"min_paise": 60_000, "max_paise": 50_000}]},
        {"bands": [{"min_paise": 100, "max_paise": 200}, {"min_paise": 100, "max_paise": 200}]},
    ],
)
def test_malformed_bands_fail_closed(params: dict[str, Any]) -> None:
    assert parse_price_bands(params) is None


def test_a_resellable_licence_type_must_be_transferable() -> None:
    entry = dict(M0007.LICENCE_TYPES["codes"]["PERSONAL_RESALE"])
    entry["transfer_allowed"] = False
    assert parse_licence_types({"codes": {"PERSONAL_RESALE": entry}}) is None
    entry = dict(
        M0007.LICENCE_TYPES["codes"]["PERSONAL_RESALE"], permitted_actions=["COMMERCIAL_USE"]
    )
    assert parse_licence_types({"codes": {"PERSONAL_RESALE": entry}}) is None


# ---- worked examples and FIFO (§12, §78; owner rule Q) ------------------------------------
def test_formula_lots_follow_the_approved_reward() -> None:
    # C-001/D-040: the formula wins over the PDF's ₹47 and ₹125 examples.
    lot1 = 70_000 + purchase_reward_paise(70_000)
    lot2 = 200_000 + purchase_reward_paise(200_000)
    assert (lot1, lot2) == (74_840, 212_900)  # ₹748.40 and ₹2,129
    allocations = allocate_fifo(80_000, [(A, lot1), (B, lot2)])
    assert [(a.lot_id, a.amount_paise) for a in allocations] == [(A, 74_840), (B, 5_160)]
    assert lot2 - allocations[1].amount_paise == 207_740


def test_the_pdf_lot_table_as_given() -> None:
    # PDF §12 LOT-001 ₹747, LOT-002 ₹2,125 (input values): ₹800 → ₹747 + ₹53, ₹2,072 left.
    allocations = allocate_fifo(80_000, [(A, 74_700), (B, 212_500)])
    assert [a.amount_paise for a in allocations] == [74_700, 5_300]
    assert 212_500 - 5_300 == 207_200


def test_fifo_is_deterministic_skips_empty_lots_and_never_overdraws() -> None:
    lots = [(A, 0), (B, 30_000), (C, 30_000)]
    first = allocate_fifo(45_000, lots)
    assert first == allocate_fifo(45_000, lots)
    assert [(a.lot_id, a.amount_paise) for a in first] == [(B, 30_000), (C, 15_000)]
    with pytest.raises(CapacityError):
        allocate_fifo(60_001, lots)
    with pytest.raises(CapacityError):
        allocate_fifo(0, lots)


def test_the_pool_credit_is_taken_after_the_lots_and_a_deficit_never_pays() -> None:
    # D-054: lots first (FIFO), then a positive pool credit; a deficit is skipped, not "paid".
    allocations = allocate_fifo(40_000, [(A, 20_000), (None, 30_000)])
    assert [(a.lot_id, a.amount_paise) for a in allocations] == [(A, 20_000), (None, 20_000)]
    with pytest.raises(CapacityError):
        allocate_fifo(25_000, [(A, 20_000), (None, -5_000)])


def test_a_shortfall_is_reported_instead_of_raised() -> None:
    # D-054: an over-committed sale still completes; the uncovered part becomes a deficit.
    allocations, shortfall = allocate_with_shortfall(80_000, [(A, 50_000), (None, 0)])
    assert [(a.lot_id, a.amount_paise) for a in allocations] == [(A, 50_000)]
    assert shortfall == 30_000


# ---- the capacity-lot eligibility contract (D-049 item 13) ---------------------------------
def _eligibility(**changes: Any) -> Any:
    facts: dict[str, Any] = {
        "order_status": "COMPLETED",
        "licence_found": True,
        "licence_status": "ACTIVE",
        "resale_allowed": True,
        "product_status": "APPROVED",
        "buyer_status": "ACTIVE",
    }
    facts.update(changes)
    return lot_eligibility(**facts)


def test_only_a_completed_purchase_with_an_active_resellable_licence_is_eligible() -> None:
    assert _eligibility().eligible
    cases: dict[str, dict[str, Any]] = {
        "ORDER_NOT_COMPLETED": {"order_status": "VERIFYING"},
        "LICENCE_NOT_FOUND": {"licence_found": False},
        "LICENCE_NOT_ACTIVE": {"licence_status": "REVOKED"},
        "NO_RESALE_PERMISSION": {"resale_allowed": False},
        "PRODUCT_RESTRICTED": {"product_status": "FROZEN"},
        "ACCOUNT_RESTRICTED": {"buyer_status": "SUSPENDED"},
    }
    for reason, change in cases.items():
        result = _eligibility(**change)
        assert not result.eligible
        assert reason in result.reasons
    assert not _eligibility(resale_allowed=None).eligible  # unknown is never a permission


# ---- price limits (§8, §76; D-049 item 12) -------------------------------------------------
def test_price_limits_carry_the_server_limit() -> None:
    check_price(10_100, min_paise=10_100, max_paise=212_900)
    check_price(212_900, min_paise=10_100, max_paise=212_900)
    with pytest.raises(AppError) as low:
        check_price(10_000, min_paise=10_100, max_paise=212_900)
    assert low.value.code is ErrorCode.PRICE_BELOW_MINIMUM
    assert low.value.min_allowed_paise == 10_100
    with pytest.raises(AppError) as high:
        check_price(213_000, min_paise=10_100, max_paise=212_900)  # §78: ₹2,130 over ₹2,129
    assert high.value.code is ErrorCode.PRICE_LIMIT_EXCEEDED
    assert high.value.max_allowed_paise == 212_900
    with pytest.raises(AppError) as none:
        check_price(10_100, min_paise=10_100, max_paise=0)  # zero capacity: nothing sellable
    assert none.value.max_allowed_paise == 0


def test_the_reward_label_uses_the_approved_formula() -> None:
    reward = reward_out(200_000)
    assert reward.amount_paise == 12_900
    assert reward.label == "₹129 (6.2% + ₹5)"
    assert reward_out(70_000).display == "₹48.40"


def test_price_errors_return_the_limit_in_the_envelope(client: TestClient) -> None:
    router = APIRouter()

    @router.get("/probe-limit")
    async def probe() -> None:
        raise AppError(ErrorCode.PRICE_LIMIT_EXCEEDED, max_allowed_paise=212_900)

    client.app.include_router(router)  # type: ignore[attr-defined]
    body = client.get("/probe-limit").json()
    assert body["error"]["code"] == "PRICE_LIMIT_EXCEEDED"
    assert body["error"]["max_allowed"] == {"amount_paise": 212_900, "display": "₹2,129"}
    assert "min_allowed" not in body["error"]


# ---- staff authorization (D-031; D-049 item 5) ---------------------------------------------
def test_only_staff_with_a_moderation_role_pass() -> None:
    moderator = StaffPrincipal("ADM-1", frozenset({"MODERATOR"}))
    assert require_staff_role(moderator, MODERATION_ROLES) is moderator
    consumer = AuthContext(A, "USR-1", B, "SES-1", "ACTIVE", datetime.now(UTC))
    for principal in (StaffPrincipal("ADM-2", frozenset({"SUPPORT_AGENT"})), consumer, None):
        with pytest.raises(AppError) as refused:
            require_staff_role(principal, MODERATION_ROLES)
        assert refused.value.code is ErrorCode.FORBIDDEN
    with pytest.raises(ValueError, match="staff role"):
        StaffPrincipal("ADM-3", frozenset())
    with pytest.raises(ValueError, match="staff role"):
        StaffPrincipal("ADM-4", frozenset({"OWNER"}))  # type: ignore[arg-type]


# ---- controls (D-049 item 9) ---------------------------------------------------------------
def test_pending_control_never_counts_as_passed() -> None:
    passed = dict.fromkeys(controls.P8_CONTROLS, "PASSED")
    assert controls.all_passed({**passed, "CAPACITY": "PASSED"})
    assert not controls.all_passed({**passed, "FRAUD_RISK": "PENDING_CONTROL"})
    assert not controls.all_passed({"CAPACITY": "PASSED"})  # P8 controls missing
    assert not controls.all_passed({**passed, "CAPACITY": "FAILED"})
    assert controls.any_failed({**passed, "CAPACITY": "FAILED"})


# ---- request validation (mass assignment, §50) ---------------------------------------------
BASE = {
    "listing_type": "ORIGINAL",
    "product_id": "PRD-000000000001",
    "licence_type_code": "PERSONAL_RESALE",
    "price_paise": 20_000,
}


@pytest.mark.parametrize(
    "extra",
    [
        {"max_price_paise": 1},
        {"capacity": 1},
        {"verified": True},
        {"approved": True},
        {"resale_allowed": True},
        {"moderation_passed": True},
        {"role": "ADMIN"},
        {"status": "PUBLISHED"},
        {"seller_user_id": "USR-000000000001"},
    ],
)
def test_client_authority_fields_are_refused(extra: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ListingCreateIn.model_validate({**BASE, **extra})


@pytest.mark.parametrize("price", [True, 1.5, "20000", 0, -5, 10**12])
def test_prices_are_strict_positive_integers(price: Any) -> None:
    with pytest.raises(ValidationError):
        ListingCreateIn.model_validate({**BASE, "price_paise": price})


def test_the_listing_subject_matches_the_listing_type() -> None:
    ListingCreateIn.model_validate(BASE)
    resale = {"listing_type": "RESALE", "source_license_id": "LIC-000000000001", "price_paise": 1}
    ListingCreateIn.model_validate(resale)
    for bad in (
        {**BASE, "source_license_id": "LIC-000000000001"},
        {k: v for k, v in BASE.items() if k != "licence_type_code"},
        {**resale, "licence_type_code": "PERSONAL_RESALE"},
        {**resale, "product_id": "PRD-000000000001"},
    ):
        with pytest.raises(ValidationError):
            ListingCreateIn.model_validate(bad)
    with pytest.raises(ValidationError):
        ListingLimitIn.model_validate({"listing_type": "RESALE", "product_id": "PRD-000000000001"})


def test_updates_are_metadata_or_draft_price_only() -> None:
    assert ListingUpdateIn.model_validate({"display_title": "New"}).model_fields_set == {
        "display_title"
    }
    for bad in (
        {},
        {"price_paise": None},
        {"product_id": "PRD-000000000001"},
        {"version_id": "VER-1"},
    ):
        with pytest.raises(ValidationError):
            ListingUpdateIn.model_validate(bad)
