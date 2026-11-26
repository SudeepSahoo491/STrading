"""Admin API routers (P10). ``ROUTERS`` is everything the admin API serves under ``/v1/admin``."""

from __future__ import annotations

from fastapi import APIRouter

from strading.admin_api.routes import (
    auth,
    capacity,
    conduct,
    moderation,
    payments,
    refunds,
    rewards,
    staff,
    support,
    system,
    tutorials,
    users,
)

ROUTERS: tuple[APIRouter, ...] = (
    auth.router,
    staff.router,
    users.router,
    payments.router,
    refunds.router,
    moderation.router,
    conduct.router,
    capacity.router,
    rewards.router,
    support.router,
    system.router,
    tutorials.router,
)
