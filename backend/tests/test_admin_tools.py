"""The one-time bootstrap-token tool refuses to run where it must not (D-082 item 7, D-087 item 11):
outside local, test and dev the token goes to Secret Manager (P12), never to a console."""

from __future__ import annotations

import pytest

from strading.tools.admin_bootstrap_token import main


@pytest.mark.parametrize("env", ["staging", "prod", ""])
def test_refuses_outside_local_test_and_dev(env: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STRADING_ENV", env)
    monkeypatch.setenv("STRADING_DATABASE_URL", "postgresql+asyncpg://x@127.0.0.1:1/none")
    assert main([]) == 2


def test_needs_a_database_and_a_short_lifetime(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STRADING_ENV", "local")
    monkeypatch.delenv("STRADING_DATABASE_URL", raising=False)
    monkeypatch.delenv("STRADING_MIGRATION_DATABASE_URL", raising=False)
    assert main([]) == 2
    monkeypatch.setenv("STRADING_DATABASE_URL", "postgresql+asyncpg://x@127.0.0.1:1/none")
    assert main(["--hours", "25"]) == 2
    assert main(["--hours", "0"]) == 2


SECRET = "projects/strading-dev-uniqueid/secrets/admin-bootstrap-token"


@pytest.fixture
def issued(monkeypatch: pytest.MonkeyPatch) -> str:
    """Replace the database step: the token the tool would create."""
    token = "BOOTSTRAP-not-a-real-token-0123456789"

    async def fake_create(*_: object, **__: object) -> tuple[str, object]:
        from datetime import UTC, datetime  # noqa: PLC0415

        return token, datetime(2026, 11, 11, 12, tzinfo=UTC)

    monkeypatch.setattr("strading.tools.admin_bootstrap_token.create_token", fake_create)
    monkeypatch.setenv("STRADING_MIGRATION_DATABASE_URL", "postgresql+asyncpg://x@/none")
    monkeypatch.delenv("STRADING_DATABASE_URL", raising=False)
    return token


def test_cloud_token_goes_to_secret_manager_and_is_never_printed(
    issued: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("STRADING_ENV", "dev")
    sent: list[tuple[str, dict[str, object]]] = []

    def post(url: str, body: dict[str, object]) -> tuple[int, dict[str, object]]:
        sent.append((url, body))
        return 200, {"name": f"{SECRET}/versions/1"}

    assert main(["--hours", "1", "--to-secret", SECRET], post=post) == 0
    out = capsys.readouterr()
    assert issued not in out.out + out.err  # never in the job's logs
    assert f"{SECRET}/versions/1" in out.out
    assert sent[0][0] == f"https://secretmanager.googleapis.com/v1/{SECRET}:addVersion"


@pytest.mark.parametrize(
    ("env", "args"),
    [
        ("staging", []),  # the cloud never prints a token
        ("prod", ["--to-secret", SECRET]),  # production is not in scope (Phase 14)
        ("dev", ["--to-secret", "projects/strading-dev-uniqueid/secrets/phone-hmac-key"]),
    ],
    ids=["cloud-without-secret", "prod", "other-secret"],
)
def test_cloud_refusals(
    issued: str, env: str, args: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STRADING_ENV", env)
    assert main(args) == 2


def test_a_refused_secret_write_fails_without_printing(
    issued: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("STRADING_ENV", "dev")
    assert main(["--to-secret", SECRET], post=lambda url, body: (403, {})) == 1
    out = capsys.readouterr()
    assert issued not in out.out + out.err
