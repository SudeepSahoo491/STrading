"""Versioned behaviour policies (§89; owner decisions D-062, D-076). Both fail closed.

* ``behaviour.rules`` (migration 0008): start 10.0, floor 4.0, the intervention case at 4.0.
* ``behaviour.recovery`` (migration 0010, owner D-076 item 3): +0.1 per completed purchase or
  verified completed sale, the daily anti-farming cap (initially +1.0 per UTC day), the hard
  maximum 10.0 and the first admin restoration of exactly +0.5.

The hard bounds 4.0 and 10.0 are also database constraints, so no policy can move them.
"""

from __future__ import annotations

from typing import Final

from pydantic import BaseModel, ConfigDict, Field, model_validator

RECOVERY_KEY: Final = "behaviour.recovery"
HARD_FLOOR_TENTHS: Final = 40
HARD_MAX_TENTHS: Final = 100


class RecoveryPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    recovery_step_tenths: int = Field(strict=True, ge=1, le=10)
    daily_recovery_cap_tenths: int = Field(strict=True, ge=0, le=60)
    max_points_tenths: int = Field(strict=True, ge=HARD_FLOOR_TENTHS, le=HARD_MAX_TENTHS)
    first_restore_tenths: int = Field(strict=True, ge=1, le=60)

    @model_validator(mode="after")
    def _consistent(self) -> RecoveryPolicy:
        if self.max_points_tenths != HARD_MAX_TENTHS:
            raise ValueError("The behaviour maximum is 10.0 (owner D-076).")
        return self
