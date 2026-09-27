"""The uploads.rules and rights.declarations policies fail closed (D-048 items 3 and 6)."""

from __future__ import annotations

from typing import Any

import pytest

from strading.db.models.products import PRODUCT_TYPES
from strading.products.policies import (
    DeclarationPolicy,
    ProductType,
    parse_upload_rules,
    text_sha256,
)

CEILING = 2 * 1024**3
ARCHIVES = {
    "allowed_for": ["TEMPLATE"],
    "max_depth": 2,
    "max_entries": 100,
    "max_total_uncompressed_bytes": 10_000_000,
    "max_compression_ratio": 100,
    "allowed_inner_formats": ["image/png"],
}


def valid(**overrides: Any) -> dict[str, Any]:
    policy: dict[str, Any] = {
        "product_files": {"PHOTO": {"image/png": 1000}, "TEMPLATE": {"application/zip": 5000}},
        "rights_evidence": {"application/pdf": 100},
        "archives": ARCHIVES,
    }
    policy.update(overrides)
    return policy


def test_the_python_and_database_product_vocabularies_agree() -> None:
    assert set(ProductType.__args__) == set(PRODUCT_TYPES)  # type: ignore[attr-defined]


def test_a_valid_policy_parses_and_answers_per_purpose_and_type() -> None:
    rules = parse_upload_rules(valid(), max_file_bytes=CEILING)
    assert rules is not None
    assert rules.allowed("PRODUCT_FILE", "PHOTO") == {"image/png": 1000}
    assert rules.allowed("PRODUCT_FILE", "SOFTWARE") == {}  # not listed: nothing allowed
    assert rules.allowed("RIGHTS_EVIDENCE", "PHOTO") == {"application/pdf": 100}
    assert rules.allowed("PAYMENT_EVIDENCE", "PHOTO") == {}


@pytest.mark.parametrize(
    "params",
    [
        None,
        {},
        valid(product_files={"PHOTO": {"application/x-msdownload": 10}}),  # not in the registry
        valid(product_files={"PHOTO": {"image/png": CEILING + 1}}),  # above the worker ceiling
        valid(product_files={"PHOTO": {"image/png": 0}}),
        valid(archives=None),  # a ZIP format needs archive limits
        valid(product_files={"PHOTO": {"application/zip": 10}}),  # zip not allowed for PHOTO
        valid(product_files={"NOT_A_TYPE": {"image/png": 10}}),
        valid(unexpected="field"),
        valid(archives={**ARCHIVES, "allowed_inner_formats": ["application/zip"], "max_depth": 1}),
        valid(archives={**ARCHIVES, "max_compression_ratio": 0}),
    ],
)
def test_missing_or_malformed_policies_fail_closed(params: dict[str, Any] | None) -> None:
    assert parse_upload_rules(params, max_file_bytes=CEILING) is None


def test_the_declaration_policy_needs_both_texts() -> None:
    DeclarationPolicy.model_validate({"texts": {"ORIGINAL_CREATION": "a", "LICENSED_RESALE": "b"}})
    for texts in ({"ORIGINAL_CREATION": "a"}, {"ORIGINAL_CREATION": "a", "LICENSED_RESALE": ""}):
        with pytest.raises(ValueError, match="validation error"):
            DeclarationPolicy.model_validate({"texts": texts})
    assert len(text_sha256("x")) == 64
