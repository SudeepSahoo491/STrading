"""Helpers for P3 integration tests: emulator-format ID tokens and an API client.

Tokens are built exactly like the Firebase Auth emulator's (unsigned, ``alg: none``), so the
tests exercise the real ``EmulatorTokenVerifier``. A separate test runs the real emulator.
"""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
from fastapi import FastAPI

from strading.api.main import create_api_app
from strading.auth.integrity import STUB_PASS_TOKEN
from strading.auth.services import AuthServices
from strading.db.engine import Database
from tests.conftest import make_settings

PROJECT = "demo-strading"
INTEGRITY = {"X-Integrity-Token": STUB_PASS_TOKEN}


def _segment(data: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


def emulator_token(
    phone: str,
    *,
    uid: str | None = None,
    auth_time: datetime | None = None,
    now: datetime | None = None,
    **overrides: Any,
) -> str:
    now = now or datetime.now(UTC)
    auth_time = auth_time or now
    claims: dict[str, Any] = {
        "iss": f"https://securetoken.google.com/{PROJECT}",
        "aud": PROJECT,
        "sub": uid or f"uid-{phone[-10:]}",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=1)).timestamp()),
        "auth_time": int(auth_time.timestamp()),
        "phone_number": phone,
        "firebase": {"sign_in_provider": "phone", "identities": {"phone": [phone]}},
    }
    claims.update(overrides)
    return f"{_segment({'alg': 'none', 'typ': 'JWT'})}.{_segment(claims)}."


def client_info(installation: uuid.UUID | None = None) -> dict[str, str]:
    return {
        "installation_id": str(installation or uuid.uuid4()),
        "platform": "ANDROID",
        "app_version": "1.0.0",
    }


def bearer(access_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token}"}


@dataclass
class Account:
    phone: str
    username: str
    public_id: str
    access_token: str
    refresh_token: str
    installation: uuid.UUID
    extra: dict[str, Any] = field(default_factory=dict)


class AuthApi:
    def __init__(self, client: httpx2.AsyncClient, services: AuthServices) -> None:
        self.client = client
        self.services = services

    async def start(self, phone: str) -> str:
        response = await self.client.post(
            "/v1/auth/start", json={"phone": phone}, headers=INTEGRITY
        )
        assert response.status_code == 200, response.text
        return str(response.json()["data"]["nonce"])

    async def verify(
        self, phone: str, *, installation: uuid.UUID | None = None, token: str | None = None
    ) -> httpx2.Response:
        nonce = await self.start(phone)
        return await self.client.post(
            "/v1/auth/verify",
            json={
                "firebase_id_token": token or emulator_token(phone),
                "nonce": nonce,
                "client": client_info(installation),
            },
            headers=INTEGRITY,
        )

    async def register(
        self, ticket: str, username: str, *, installation: uuid.UUID | None = None
    ) -> httpx2.Response:
        return await self.client.post(
            "/v1/auth/register",
            json={
                "signup_ticket": ticket,
                "username": username,
                "client": client_info(installation),
            },
            headers=INTEGRITY,
        )

    async def ticket(self, phone: str) -> str:
        response = await self.verify(phone)
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["outcome"] == "REGISTRATION_REQUIRED"
        return str(data["signup_ticket"])

    async def sign_up(self, phone: str, username: str) -> Account:
        installation = uuid.uuid4()
        response = await self.register(
            await self.ticket(phone), username, installation=installation
        )
        assert response.status_code == 201, response.text
        data = response.json()["data"]
        return Account(
            phone=phone,
            username=username,
            public_id=data["user"]["public_id"],
            access_token=data["tokens"]["access_token"],
            refresh_token=data["tokens"]["refresh_token"],
            installation=installation,
        )

    async def sign_in(self, phone: str, *, installation: uuid.UUID | None = None) -> dict[str, Any]:
        response = await self.verify(phone, installation=installation)
        assert response.status_code == 200, response.text
        data: dict[str, Any] = response.json()["data"]
        assert data["outcome"] == "SIGNED_IN"
        return data

    async def refresh(self, refresh_token: str) -> httpx2.Response:
        return await self.client.post(
            "/v1/auth/refresh", json={"refresh_token": refresh_token}, headers=INTEGRITY
        )


def build_app(db: Database, **settings: Any) -> FastAPI:
    app = create_api_app(make_settings(**settings))
    app.state.db = db
    return app


@asynccontextmanager
async def api_client(app: FastAPI) -> AsyncIterator[AuthApi]:
    transport = httpx2.ASGITransport(app=app)
    async with httpx2.AsyncClient(transport=transport, base_url="http://test") as client:
        yield AuthApi(client, app.state.auth_services)
