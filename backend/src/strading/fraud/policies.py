"""The versioned ``fraud.risk`` policy (engineering thresholds, D-077; PDF §40, §43, §75).

The thresholds only classify risk: LOW and MEDIUM are signals; HIGH sends a listing or a
referrer's commission to admin review. Nothing here punishes a user (§40). Price anomaly
detection is statistical (a robust z-score of the log price within the product type) and never
a per-category price limit (owner D-076 item 5).
"""

from __future__ import annotations

from typing import Final

from pydantic import BaseModel, ConfigDict, Field

RISK_KEY: Final = "fraud.risk"


class FraudRiskPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    price_lookback_days: int = Field(strict=True, ge=1, le=3650)
    price_min_sample: int = Field(strict=True, ge=5, le=100_000)
    price_medium_z_x100: int = Field(strict=True, ge=100, le=10_000)
    price_high_z_x100: int = Field(strict=True, ge=100, le=10_000)
    jump_window_days: int = Field(strict=True, ge=1, le=3650)
    jump_medium_bps: int = Field(strict=True, ge=10_001, le=10_000_000)
    jump_high_bps: int = Field(strict=True, ge=10_001, le=10_000_000)
    signal_lookback_days: int = Field(strict=True, ge=1, le=3650)
    mediums_for_high: int = Field(strict=True, ge=2, le=100)
    referral_burst_count: int = Field(strict=True, ge=2, le=10_000)
    referral_burst_hours: int = Field(strict=True, ge=1, le=24 * 365)
    device_cluster_accounts: int = Field(strict=True, ge=2, le=1000)
    destination_cluster_accounts: int = Field(strict=True, ge=2, le=1000)
    accumulation_window_days: int = Field(strict=True, ge=1, le=3650)
    commission_accumulation_paise: int = Field(strict=True, ge=1)
    reward_accumulation_paise: int = Field(strict=True, ge=1)
    payment_abuse_window_days: int = Field(strict=True, ge=1, le=3650)
    payment_abuse_help_requests: int = Field(strict=True, ge=1, le=1000)
