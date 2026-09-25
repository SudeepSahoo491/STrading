"""Generate the consumer API OpenAPI schema into ``backend/openapi/api-v1.json``.

Usage (from ``backend/``):
    uv run python -m strading.tools.export_openapi          # write the schema
    uv run python -m strading.tools.export_openapi --check  # fail if the file is stale

The committed schema is the reviewable API contract; CI runs ``--check``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from strading.api.main import create_api_app
from strading.core.config import Settings

DEFAULT_OUTPUT = Path(__file__).resolve().parents[3] / "openapi" / "api-v1.json"


def render_schema() -> str:
    # Fixed, dependency-free settings: the schema must not depend on the local environment.
    settings = Settings(env="test", database_url=None, redis_url=None, log_json=True)
    schema = create_api_app(settings).openapi()
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--check", action="store_true", help="fail if the file is out of date")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)

    rendered = render_schema()
    output: Path = args.output
    if args.check:
        current = output.read_text(encoding="utf-8") if output.exists() else ""
        if current != rendered:
            sys.stderr.write(
                f"{output} is out of date. Run: uv run python -m strading.tools.export_openapi\n"
            )
            return 1
        sys.stdout.write(f"{output} is up to date.\n")
        return 0

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(rendered, encoding="utf-8", newline="\n")
    sys.stdout.write(f"Wrote {output}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
