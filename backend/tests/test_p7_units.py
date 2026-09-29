"""P7 pure rules: masking, referral codes, byte ranges, the commission policy and the licence
certificate PDF (D-069 to D-074). No database. The first-1000 amount is drawn inside the
database claim; its bounds and spread are tested in ``test_promotion_first_1000``."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from strading.core.masking import mask_username
from strading.domain.money import referral_commission_paise
from strading.licences.certificate_pdf import render_certificate
from strading.licences.service import CERTIFICATE_FOOTER, CERTIFICATE_TITLE, certificate_rows
from strading.owned.service import parse_range
from strading.referrals.codes import normalize_code, share_link
from strading.referrals.commissions import CommissionPolicy


@pytest.mark.parametrize(
    ("username", "masked"),
    [("sudeep", "su***p"), ("BobTrader", "Bo***r"), ("abc", "a***"), ("abcd", "ab***d")],
)
def test_usernames_are_masked_to_a_hint(username: str, masked: str) -> None:
    assert mask_username(username) == masked


def test_masking_never_reveals_the_middle() -> None:
    name = "Kalinga_Artist_2026"
    assert mask_username(name) == "Ka***6"
    assert "linga" not in mask_username(name)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("REF-7F42K91QXM3A", "REF-7F42K91QXM3A"),
        ("  ref-7f42k91qxm3a ", "REF-7F42K91QXM3A"),
        ("REF-A7H3", None),  # the PDF's example is illustrative, not a valid V1 code
        ("REF-7F42K91QXM3U", None),  # U is not Crockford Base32
        ("USR-7F42K91QXM3A", None),
        ("REF-7F42K91QXM3A' OR 1=1", None),
        ("R" * 500, None),
    ],
)
def test_referral_codes_are_normalized_or_refused(raw: str, expected: str | None) -> None:
    assert normalize_code(raw) == expected


def test_the_share_link_needs_the_owners_domain() -> None:
    assert share_link(None, "REF-7F42K91QXM3A") is None
    assert (
        share_link("https://strading.example/app/", "REF-7F42K91QXM3A")
        == "https://strading.example/app/r/REF-7F42K91QXM3A"
    )


def test_commission_is_half_a_percent_rounded_down() -> None:
    assert referral_commission_paise(200_000) == 1_000  # ₹2,000 → ₹10 (§21)
    assert referral_commission_paise(10_100) == 50  # the ₹101 minimum → ₹0.50 (never zero)
    assert referral_commission_paise(212_999) == 1_064  # 1,064.995 paise → 1,064


def test_the_commission_policy_allows_one_level_only() -> None:
    CommissionPolicy.model_validate(
        {"rate_bps": 50, "confirmation_delay_hours": 168, "max_levels": 1}
    )
    for bad in (
        {"rate_bps": 50, "confirmation_delay_hours": 168, "max_levels": 2},
        {"rate_bps": 0, "confirmation_delay_hours": 168, "max_levels": 1},
        {"rate_bps": 50, "confirmation_delay_hours": 0, "max_levels": 1},
        {"rate_bps": 50, "confirmation_delay_hours": 168, "max_levels": 1, "extra": True},
        {"rate_bps": "50", "confirmation_delay_hours": 168, "max_levels": 1},
    ):
        with pytest.raises(ValidationError):
            CommissionPolicy.model_validate(bad)


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, None),
        ("bytes=0-99", (0, 99)),
        ("bytes=100-", (100, 999)),
        ("bytes=-100", (900, 999)),
        ("bytes=900-5000", (900, 999)),
        ("bytes=1000-", False),
        ("bytes=-0", False),
        ("bytes=5-2", False),
        ("bytes=0-1,5-9", None),  # several ranges: served whole (RFC 9110 allows ignoring)
        ("items=0-1", None),
        ("bytes=-", None),
    ],
)
def test_byte_ranges(header: str | None, expected: object) -> None:
    assert parse_range(header, 1000) == expected


def _licence_row(**overrides: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "public_id": "LIC-7F42K91QXM3A",
        "product_public_id": "PRD-7F42K91QXM3B",
        "title": "Sunset (over) the ghats \\ special",
        "version_public_id": "VER-7F42K91QXM3C",
        "version_no": 2,
        "licence_type_code": "PERSONAL_RESALE",
        "issued_at": datetime(2026, 9, 29, 10, 30, tzinfo=UTC),
        "status": "ACTIVE",
        "licence_version": 1,
        "product_file_hash": "a" * 64,
        "platform_terms_version": "2026-10",
        "licence_hash": "b" * 64,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_the_certificate_has_every_owner_approved_field() -> None:
    rows = certificate_rows(_licence_row(), "sudeep")  # type: ignore[arg-type]
    labels = [label for label, _ in rows]
    assert labels == [
        "Licence ID",
        "Product ID",
        "Product name",
        "Product version",
        "Licence type",
        "Licence holder",
        "Issued at (UTC)",
        "Licence status",
        "Licence version",
        "Product content hash",
        "Platform terms version",
        "Licence hash",
    ]
    values = dict(rows)
    assert values["Licence holder"] == "su***p"  # masked owner identity (D-072)
    assert values["Issued at (UTC)"] == "2026-09-29 10:30:00"
    assert "sudeep" not in " ".join(values.values())


def test_the_certificate_pdf_is_valid_deterministic_and_escaped() -> None:
    rows = certificate_rows(_licence_row(), "sudeep")  # type: ignore[arg-type]
    first = render_certificate(CERTIFICATE_TITLE, rows, CERTIFICATE_FOOTER)
    second = render_certificate(CERTIFICATE_TITLE, rows, CERTIFICATE_FOOTER)
    assert first == second  # reproducible: no dates or random IDs inside
    assert first.startswith(b"%PDF-1.4")
    assert first.rstrip().endswith(b"%%EOF")
    assert b"LIC-7F42K91QXM3A" in first
    assert b"su***p" in first
    assert b"Sunset \\(over\\) the ghats \\\\ special" in first  # PDF string escaping
    assert b"a" * 64 in first  # a 64-character hash fits on one line
    xref = int(first.rsplit(b"startxref\n", 1)[1].split(b"\n")[0])
    assert first[xref : xref + 4] == b"xref"


def test_the_certificate_replaces_unencodable_text() -> None:
    rows = certificate_rows(_licence_row(title="सूर्यास्त"), "sudeep")  # type: ignore[arg-type]
    document = render_certificate(CERTIFICATE_TITLE, rows, CERTIFICATE_FOOTER)
    assert b"????????" in document
    assert b"PRD-7F42K91QXM3B" in document  # the product ID still identifies it exactly
