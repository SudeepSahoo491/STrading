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
        "product_files": {"PHOTO": {"image/png": 1000}, "TEMPLATE": {"image/svg+xml": 5000}},
        "rights_evidence": {"application/pdf": 100},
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
    assert rules.allowed("PRODUCT_FILE", "TEMPLATE") == {"image/svg+xml": 5000}


def test_every_v1_format_can_be_allowed_and_nothing_else() -> None:
    from strading.media.registry import FORMATS, V1_FORMATS  # noqa: PLC0415

    codecs = {"video/mp4": {"video": ["h264"], "audio": ["aac"]}}
    codecs["video/x-matroska"] = codecs["video/mp4"]
    everything = valid(product_files={"COURSE": dict.fromkeys(V1_FORMATS, 1000)}, codecs=codecs)
    assert parse_upload_rules(everything, max_file_bytes=CEILING) is not None
    assert {
        "image/jpeg", "image/png", "image/webp", "image/svg+xml", "application/pdf",
        "video/mp4", "video/x-matroska", "audio/mpeg",
    } == V1_FORMATS  # fmt: skip
    for other in set(FORMATS) - V1_FORMATS:  # recognized, but never allowable in V1
        policy = valid(product_files={"COURSE": {other: 1000}}, codecs=codecs)
        assert parse_upload_rules(policy, max_file_bytes=CEILING) is None, other


@pytest.mark.parametrize(
    "params",
    [
        None,
        {},
        valid(product_files={"PHOTO": {"application/x-msdownload": 10}}),  # not in the registry
        valid(product_files={"PHOTO": {"image/png": CEILING + 1}}),  # above the worker ceiling
        valid(product_files={"PHOTO": {"image/png": 0}}),
        valid(archives=ARCHIVES),  # D-067: V1 allows no archives
        valid(product_files={"PHOTO": {"application/zip": 10}}),  # ZIP is not a V1 format
        valid(product_files={"TEMPLATE": {"application/epub+zip": 10}}),  # not a V1 format
        valid(product_files={"MUSIC": {"audio/wav": 10}}),  # WAV is not a V1 format
        valid(product_files={"3D_ASSET": {"model/gltf-binary": 10}}),  # 3D is disabled in V1
        valid(product_files={"PHOTO": {"image/gif": 10}}),  # GIF is not a V1 format
        valid(product_files={"VIDEO": {"video/x-matroska": 10}}),  # MKV needs a codec rule
        valid(payment_evidence={"image/svg+xml": 10}),  # payment screenshots are raster images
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
