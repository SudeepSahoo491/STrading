"""Response models for product reviews (PDF §74; D-078)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from strading.core.envelope import StrictModel


class ReviewOut(StrictModel):
    review_id: str
    rating: int
    text: str | None
    reviewer: str
    created_at: datetime


class ReviewSummaryOut(StrictModel):
    count: int
    average_rating: str | None


class ReviewListOut(StrictModel):
    items: list[ReviewOut]
    summary: ReviewSummaryOut
    next_cursor: str | None


class ReviewPostedOut(StrictModel):
    review_id: str
    status: Literal["VISIBLE"]
    message: str = "Thank you for your review."
