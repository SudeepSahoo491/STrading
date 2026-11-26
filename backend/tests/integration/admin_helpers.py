"""Helpers for the P10 admin API integration tests.

* ``FakeClock`` drives the staff services (TOTP steps, idle and absolute session limits, the
  24-hour recovery wait) and the Firebase emulator verifier together, so time can move forward
  without sleeping. Authenticator codes are computed from the enrolled secret at the fake time;
  each use advances the clock one step, because a code is never accepted twice.
* ``google_token`` builds Firebase Auth emulator tokens for a Google sign-in (unsigned, exactly
  like the emulator's), so the real ``EmulatorTokenVerifier`` runs.
* ``AdminClient`` talks to the admin API over ``https://`` (the session cookie is ``Secure``) and
  sends the CSRF token on every state-changing request.
"""

from __future__ import annotations

import base64
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
from fastapi import FastAPI

from strading.admin_api.main import create_admin_api_app
from strading.auth.firebase import EmulatorTokenVerifier
from strading.db.engine import Database
from strading.staff.auth import issue_bootstrap_token
from strading.staff.crypto import TOTP_STEP_SECONDS, totp_code, totp_step
from strading.staff.services import StaffServices
from tests.conftest import make_settings
from tests.integration.auth_helpers import PROJECT, _segment, emulator_token
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database

BASE_URL = "https://admin.test"
PASSWORD = "Correct-Horse-Battery-77"
SUPER_PHONE = "+919812300001"
PRIMARY = ("super.primary@gmail.com", "g-super-primary")
SECONDARY = ("super.secondary@gmail.com", "g-super-secondary")


class FakeClock:
    """Starts 10 minutes behind real time: each authenticator use moves it 30 s forward, and
    values compared with the database's own ``now()`` (a policy's effective time, an override's
    start) must not lie in the database's future."""

    def __init__(self, start: datetime | None = None) -> None:
        self.now = start or datetime.now(UTC) - timedelta(minutes=10)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def google_token(
    email: str, subject: str, *, now: datetime, verified: bool = True, **overrides: Any
) -> str:
    claims: dict[str, Any] = {
        "iss": f"https://securetoken.google.com/{PROJECT}",
        "aud": PROJECT,
        "sub": f"fb-{subject}",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=1)).timestamp()),
        "auth_time": int(now.timestamp()),
        "email": email,
        "email_verified": verified,
        "firebase": {
            "sign_in_provider": "google.com",
            "identities": {"google.com": [subject], "email": [email]},
        },
    }
    claims.update(overrides)
    return f"{_segment({'alg': 'none', 'typ': 'JWT'})}.{_segment(claims)}."


def phone_token(phone: str, *, now: datetime) -> str:
    return emulator_token(phone, now=now)


def code_for(secret: str, clock: FakeClock) -> str:
    """The authenticator code at the fake time, then one step forward (codes never repeat)."""
    clock.advance(TOTP_STEP_SECONDS)
    raw = base64.b32decode(secret + "=" * (-len(secret) % 8))
    return totp_code(raw, totp_step(clock.now))


ACTION_PASSWORD = "Action-Pass-Strong-77"  # local test value (D-121)


@dataclass
class Credentials:
    username: str
    password: str
    totp_secret: str
    phone: str
    primary: tuple[str, str]
    secondary: tuple[str, str] | None
    staff_id: str = ""


class AdminClient:
    def __init__(self, client: httpx2.AsyncClient, app: FastAPI, clock: FakeClock) -> None:
        self.http = client
        self.action_set: set[str] = set()
        self.app = app
        self.clock = clock
        self.csrf: str | None = None

    @property
    def services(self) -> StaffServices:
        services: StaffServices = self.app.state.staff_services
        return services

    def _headers(self, extra: dict[str, str] | None) -> dict[str, str]:
        headers = dict(extra or {})
        if self.csrf is not None:
            headers.setdefault("X-CSRF-Token", self.csrf)
        return headers

    async def get(self, path: str, **kwargs: Any) -> httpx2.Response:
        return await self.http.get(
            path, headers=self._headers(kwargs.pop("headers", None)), **kwargs
        )

    async def post(self, path: str, json: Any = None, **kwargs: Any) -> httpx2.Response:
        return await self.http.post(
            path, json=json, headers=self._headers(kwargs.pop("headers", None)), **kwargs
        )

    async def patch(self, path: str, json: Any = None, **kwargs: Any) -> httpx2.Response:
        return await self.http.patch(
            path, json=json, headers=self._headers(kwargs.pop("headers", None)), **kwargs
        )

    async def put(self, path: str, json: Any = None, **kwargs: Any) -> httpx2.Response:
        return await self.http.put(
            path, json=json, headers=self._headers(kwargs.pop("headers", None)), **kwargs
        )

    async def delete(self, path: str, json: Any = None, **kwargs: Any) -> httpx2.Response:
        del json  # DELETE has no body
        return await self.http.delete(
            path, headers=self._headers(kwargs.pop("headers", None)), **kwargs
        )

    async def ok(
        self, method: str, path: str, json: Any = None, status: int = 200, **kw: Any
    ) -> Any:
        response = (
            await getattr(self, method)(path, json=json, **kw)
            if method != "get"
            else (await self.get(path, **kw))
        )
        assert response.status_code == status, (path, response.status_code, response.text)
        return response.json()["data"]

    # ---- flows ---------------------------------------------------------------------------
    async def step(self, flow: str, kind: str, token: str) -> httpx2.Response:
        field_name = "firebase_id_token" if kind == "phone" else "google_id_token"
        return await self.post(
            f"/v1/admin/auth/flow/{kind}", {"flow_token": flow, field_name: token}
        )

    async def phone(self, flow: str, number: str) -> httpx2.Response:
        return await self.step(flow, "phone", phone_token(number, now=self.clock.now))

    async def google(self, flow: str, account: tuple[str, str]) -> httpx2.Response:
        return await self.step(flow, "google", google_token(*account, now=self.clock.now))

    async def enrol(self, flow: str) -> str:
        data = await self.ok("post", "/v1/admin/auth/flow/authenticator", {"flow_token": flow})
        assert data["otpauth_uri"].startswith("otpauth://totp/")
        return str(data["secret"])

    async def login(self, creds: Credentials) -> dict[str, Any]:
        start = await self.ok(
            "post",
            "/v1/admin/auth/login",
            {"username": creds.username, "password": creds.password},
            status=201,
        )
        flow = start["flow_token"]
        assert start["next_step"] == "PHONE"
        assert (await self.phone(flow, creds.phone)).status_code == 200
        assert (await self.google(flow, creds.primary)).status_code == 200
        data = await self.ok(
            "post",
            "/v1/admin/auth/login/complete",
            {"flow_token": flow, "totp_code": code_for(creds.totp_secret, self.clock)},
        )
        self.csrf = data["csrf_token"]
        return dict(data)

    async def set_action_password(self, creds: Credentials) -> None:
        """D-121: the separate action password, set once with the sign-in password."""
        self.clock.advance(31)  # a fresh authenticator step
        await self.ok(
            "post",
            "/v1/admin/auth/action-password",
            {
                "password": creds.password,
                "totp_code": code_for(creds.totp_secret, self.clock),
                "action_password": ACTION_PASSWORD,
            },
        )
        self.action_set.add(creds.username)
        self.clock.advance(31)

    async def step_up(self, creds: Credentials) -> None:
        if creds.username not in self.action_set:
            await self.set_action_password(creds)
        await self.ok(
            "post",
            "/v1/admin/auth/step-up",
            {
                "action_password": ACTION_PASSWORD,
                "totp_code": code_for(creds.totp_secret, self.clock),
            },
        )


def build_admin_app(db: Database, clock: FakeClock, **settings: Any) -> FastAPI:
    app = create_admin_api_app(make_settings(service_name="admin-api", **settings))
    app.state.db = db
    services: StaffServices = app.state.staff_services
    services.clock = clock
    services.identity = EmulatorTokenVerifier(project_id=PROJECT, allowed=True, clock=clock)
    return app


@dataclass
class AdminEnv:
    app: FastAPI
    db: Database
    db_urls: DbUrls
    clock: FakeClock
    clients: list[AdminClient] = field(default_factory=list)

    @asynccontextmanager
    async def client(self) -> AsyncIterator[AdminClient]:
        transport = httpx2.ASGITransport(app=self.app)
        async with httpx2.AsyncClient(transport=transport, base_url=BASE_URL) as http:
            yield AdminClient(http, self.app, self.clock)

    async def bootstrap_token(self) -> str:
        async with self.db.transaction() as session:
            return await issue_bootstrap_token(session, now=self.clock.now)


@asynccontextmanager
async def admin_env(db_urls: DbUrls, **settings: Any) -> AsyncIterator[AdminEnv]:
    async with database(db_urls.staff, pool_size=10) as db:
        clock = FakeClock()
        yield AdminEnv(build_admin_app(db, clock, **settings), db, db_urls, clock)


async def bootstrap(
    env: AdminEnv, client: AdminClient, *, username: str = "owner_admin"
) -> Credentials:
    """Run the full first-run setup (D-082 item 7) and return the Super Admin's credentials."""
    start = await client.ok(
        "post", "/v1/admin/bootstrap", {"bootstrap_token": await env.bootstrap_token()}, status=201
    )
    flow = start["flow_token"]
    assert start["next_step"] == "PHONE"
    assert (await client.phone(flow, SUPER_PHONE)).status_code == 200
    assert (await client.google(flow, PRIMARY)).status_code == 200
    assert (await client.google(flow, SECONDARY)).status_code == 200
    secret = await client.enrol(flow)
    account = await client.ok(
        "post",
        "/v1/admin/bootstrap/complete",
        {
            "flow_token": flow,
            "username": username,
            "password": PASSWORD,
            "totp_code": code_for(secret, env.clock),
        },
        status=201,
    )
    return Credentials(
        username=username,
        password=PASSWORD,
        totp_secret=secret,
        phone=SUPER_PHONE,
        primary=PRIMARY,
        secondary=SECONDARY,
        staff_id=account["staff_id"],
    )


@asynccontextmanager
async def super_admin(
    db_urls: DbUrls, **settings: Any
) -> AsyncIterator[tuple[AdminEnv, AdminClient, Credentials]]:
    """An admin env with the Super Admin bootstrapped, signed in and freshly stepped up."""
    async with admin_env(db_urls, **settings) as env, env.client() as client:
        creds = await bootstrap(env, client)
        await client.login(creds)
        await client.step_up(creds)
        yield env, client, creds


def random_suffix() -> str:
    return secrets.token_hex(3)


ADMIN_PHONE = "+919812300077"
ADMIN_GMAIL = ("new.admin@gmail.com", "g-new-admin")


async def accept_invitation(
    env: AdminEnv, invitee: AdminClient, token: str, *, username: str = "ops_admin"
) -> Credentials:
    """The invitee's side (D-012 item 2): invited phone, invited Gmail, own authenticator and
    own password. Returns the new ADMIN's credentials (``PENDING_APPROVAL``)."""
    start = await invitee.ok(
        "post", "/v1/admin/invitations/accept", {"invitation_token": token}, status=201
    )
    flow = start["flow_token"]
    assert (await invitee.phone(flow, ADMIN_PHONE)).status_code == 200
    assert (await invitee.google(flow, ADMIN_GMAIL)).status_code == 200
    secret = await invitee.enrol(flow)
    account = await invitee.ok(
        "post",
        "/v1/admin/invitations/accept/complete",
        {
            "flow_token": flow,
            "username": username,
            "password": PASSWORD,
            "totp_code": code_for(secret, env.clock),
        },
        status=201,
    )
    assert account["status"] == "PENDING_APPROVAL"
    return Credentials(
        username=username,
        password=PASSWORD,
        totp_secret=secret,
        phone=ADMIN_PHONE,
        primary=ADMIN_GMAIL,
        secondary=None,
        staff_id=account["staff_id"],
    )


async def recruit_admin(env: AdminEnv, boss: AdminClient, invitee: AdminClient) -> Credentials:
    """Invite, accept and approve one ADMIN (zero permissions, D-083 item 1)."""
    invitation = await boss.ok(
        "post",
        "/v1/admin/invitations",
        {
            "email": ADMIN_GMAIL[0],
            "phone": ADMIN_PHONE,
            "expires_in_hours": 24,
            "reason": "Test recruitment",
        },
        status=201,
    )
    creds = await accept_invitation(env, invitee, invitation["invitation_token"])
    approved = await boss.ok(
        "post", f"/v1/admin/admins/{creds.staff_id}/approve", {"reason": "UID checked"}
    )
    assert approved["status"] == "ACTIVE"
    assert approved["capabilities"] == []
    return creds
