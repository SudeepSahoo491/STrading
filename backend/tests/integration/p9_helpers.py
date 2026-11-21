"""Helpers for the P9 integration tests (owner decisions D-078; D-079)."""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx2

from strading.auth.staff import StaffPrincipal
from strading.notifications import jobs as notification_jobs
from strading.notifications.delivery import PushMessage
from strading.products.policies import UPLOAD_RULES_KEY
from tests.integration.auth_helpers import Account
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute
from tests.integration.order_helpers import (
    P6_UPLOAD_RULES,
    RUPEE,
    P6Env,
    p6_env,
    simulate_media,
)
from tests.integration.p8_helpers import SUPER as _SUPER_ADMIN
from tests.integration.product_helpers import MB, publish
from tests.integration.referral_helpers import completed_purchase

PRICE = 2129 * RUPEE
SUPER = _SUPER_ADMIN  # the one active staff role (D-080 item 1)
# A second SUPER_ADMIN identity, only to prove that staff edit their own replies and alerts.
SUPER2 = StaffPrincipal("STF-SUPER-2", frozenset({"SUPER_ADMIN"}))
P9_UPLOAD_RULES: dict[str, Any] = {
    **P6_UPLOAD_RULES,
    "support_attachments": {
        "image/png": 8 * MB,
        "image/svg+xml": 8 * MB,
        "application/pdf": 15 * MB,
    },
}


@asynccontextmanager
async def p9_env(db_urls: DbUrls) -> AsyncIterator[P6Env]:
    async with p6_env(db_urls) as env:
        await publish(db_urls, UPLOAD_RULES_KEY, P9_UPLOAD_RULES)
        yield env


class RecordingSender:
    """A push sender that records what would leave the backend."""

    name = "TEST"

    def __init__(self, *, fail: bool = False) -> None:
        self.sent: list[PushMessage] = []
        self.fail = fail

    async def send(self, message: PushMessage) -> None:
        if self.fail:
            raise ConnectionError("push provider unavailable")
        self.sent.append(message)


async def run_notifier(db_urls: DbUrls, sender: RecordingSender | None = None) -> dict[str, int]:
    async with database(db_urls.admin) as admin:
        return await notification_jobs.run_once(admin, sender or RecordingSender())


async def notifications(db_urls: DbUrls, account: Account) -> list[dict[str, Any]]:
    rows = await execute(
        db_urls.migrator,
        "SELECT n.template_code, n.kind, n.category, n.push_eligible, n.source_type, "
        "n.target_type, n.target_public_id, n.public_id, n.read_at FROM core.notifications n "
        "JOIN core.users u ON u.id = n.user_id WHERE u.public_id = :u ORDER BY n.created_at, n.id",
        {"u": account.public_id},
    )
    keys = (
        "template",
        "kind",
        "category",
        "push",
        "source",
        "target_type",
        "target",
        "public_id",
        "read_at",
    )
    return [dict(zip(keys, row, strict=True)) for row in rows]


def templates(rows: list[dict[str, Any]]) -> list[str]:
    return [row["template"] for row in rows]


async def attachment_upload(
    env: P6Env,
    account: Account,
    *,
    content_type: str = "image/png",
    file_name: str = "proof.png",
    size_bytes: int = 1000,
) -> httpx2.Response:
    return await env.api.post(
        "/v1/support/attachment-uploads",
        account,
        {"content_type": content_type, "file_name": file_name, "size_bytes": size_bytes},
    )


async def upload_id(env: P6Env, account: Account, **kwargs: Any) -> str:
    response = await attachment_upload(env, account, **kwargs)
    assert response.status_code == 201, response.text
    return str(response.json()["data"]["upload_id"])


async def open_ticket(
    env: P6Env,
    account: Account,
    *,
    category: str = "PAYMENT",
    related_order_id: str | None = None,
    attachments: list[str] | None = None,
    message: str = "I paid but something went wrong.",
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "category": category,
        "subject": "Help with my order",
        "message": message,
        "attachment_upload_ids": attachments or [],
    }
    if related_order_id is not None:
        body["related_order_id"] = related_order_id
    response = await env.api.post("/v1/support/tickets", account, body)
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()["data"]
    return data


async def purchase(
    env: P6Env, *, price: int = PRICE, licence_type: str = "PERSONAL_RESALE"
) -> tuple[Account, Account, str, Any]:
    """A seller, a buyer and their COMPLETED order."""
    seller = await env.member(f"sel{secrets.token_hex(3)}")
    buyer = await env.member(f"buy{secrets.token_hex(3)}")
    order_id, order_uuid = await completed_purchase(
        env, seller, buyer, price=price, licence_type=licence_type
    )
    return seller, buyer, order_id, order_uuid


async def process_upload(db_urls: DbUrls, upload_public_id: str, *, status: str = "CLEAN") -> None:
    """What the media-processor writes for one clean or rejected upload."""
    await simulate_media(db_urls, upload_public_id, status=status)


async def one(db_urls: DbUrls, sql: str, params: dict[str, Any] | None = None) -> Any:
    rows = await execute(db_urls.migrator, sql, params)
    return rows[0][0] if rows else None
