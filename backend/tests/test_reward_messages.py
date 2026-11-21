"""Reward messages name their exact amount with paise (owner, 2026-11-22)."""

from __future__ import annotations

from strading.domain.money import format_inr_with_paise
from strading.notifications.templates import (
    AMOUNT_TEMPLATES,
    EXACT_AMOUNT_TEMPLATES,
    SYSTEM_TEMPLATES,
)


def test_amounts_always_show_paise() -> None:
    assert format_inr_with_paise(1126) == "₹11.26"
    assert format_inr_with_paise(500) == "₹5.00"
    assert format_inr_with_paise(212_900) == "₹2,129.00"
    assert format_inr_with_paise(1) == "₹0.01"


def test_reward_templates_name_the_amount_in_title_and_body() -> None:
    for code, text in (
        ("PURCHASE_REWARD_ADDED", "Purchase reward added: ₹11.26"),
        ("SALE_REWARD_ADDED", "Sale reward added: ₹5.00"),
    ):
        assert code in AMOUNT_TEMPLATES
        assert code in EXACT_AMOUNT_TEMPLATES
        template = SYSTEM_TEMPLATES[code]
        amount = "₹11.26" if code == "PURCHASE_REWARD_ADDED" else "₹5.00"
        assert template.title.format(amount=amount) == text
        assert template.body.format(amount=amount) == text
        assert not template.push  # amounts stay in the app, never in a push provider
        assert "capacity" not in (template.title + template.body).lower()
