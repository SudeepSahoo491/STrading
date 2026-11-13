"""Generate the OpenAPI schemas: the consumer API into ``backend/openapi/api-v1.json`` and the
admin API (P10) into ``backend/openapi/admin-api-v1.json``.

Usage (from ``backend/``):
    uv run python -m strading.tools.export_openapi          # write both schemas
    uv run python -m strading.tools.export_openapi --check  # fail if either file is stale

The committed schemas are the reviewable API contracts; CI runs ``--check``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from strading.admin_api.main import create_admin_api_app
from strading.api.main import create_api_app
from strading.core.config import Settings

DEFAULT_OUTPUT = Path(__file__).resolve().parents[3] / "openapi" / "api-v1.json"
ADMIN_OUTPUT = Path(__file__).resolve().parents[3] / "openapi" / "admin-api-v1.json"


def _settings(service: str) -> Settings:
    # Fixed, dependency-free settings: the schema must not depend on the local environment.
    # The contract documents every route the consumer API can serve, so the customer website's
    # /v1/web/auth/* routes are included; a deployment serves them only when the site is on.
    return Settings(
        env="test",
        service_name=service,
        database_url=None,
        redis_url=None,
        log_json=True,
        public_site_enabled=True,
    )


def render_schema() -> str:
    schema = create_api_app(_settings("api")).openapi()
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def render_admin_schema() -> str:
    schema = create_admin_api_app(_settings("admin-api")).openapi()
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--check", action="store_true", help="fail if a file is out of date")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--admin-output", type=Path, default=ADMIN_OUTPUT)
    args = parser.parse_args(argv)

    stale = False
    for output, rendered in (
        (args.output, render_schema()),
        (args.admin_output, render_admin_schema()),
    ):
        if args.check:
            current = output.read_text(encoding="utf-8") if output.exists() else ""
            if current != rendered:
                sys.stderr.write(
                    f"{output} is out of date. "
                    "Run: uv run python -m strading.tools.export_openapi\n"
                )
                stale = True
            else:
                sys.stdout.write(f"{output} is up to date.\n")
            continue
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered, encoding="utf-8", newline="\n")
        sys.stdout.write(f"Wrote {output}\n")
    return 1 if stale else 0


if __name__ == "__main__":
    raise SystemExit(main())
