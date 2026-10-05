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
    assert main([]) == 2
    monkeypatch.setenv("STRADING_DATABASE_URL", "postgresql+asyncpg://x@127.0.0.1:1/none")
    assert main(["--hours", "25"]) == 2
    assert main(["--hours", "0"]) == 2
