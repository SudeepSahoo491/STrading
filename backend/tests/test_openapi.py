"""The committed OpenAPI contract matches the code and documents the envelope."""

from __future__ import annotations

import json
from pathlib import Path

from strading.tools.export_openapi import DEFAULT_OUTPUT, main, render_schema


def test_committed_schema_is_up_to_date() -> None:
    assert DEFAULT_OUTPUT.read_text(encoding="utf-8") == render_schema(), (
        "OpenAPI schema is stale: run `uv run python -m strading.tools.export_openapi`"
    )


def test_schema_documents_health_and_error_envelope() -> None:
    schema = json.loads(render_schema())

    assert set(schema["paths"]) == {"/health/live", "/health/ready"}
    components = schema["components"]["schemas"]
    assert {"ErrorEnvelope", "ErrorBody", "ErrorDetail"} <= set(components)
    ready_responses = schema["paths"]["/health/ready"]["get"]["responses"]
    assert {"200", "422", "500", "503"} <= set(ready_responses)
    assert "HTTPValidationError" not in components


def test_check_mode_detects_drift(tmp_path: Path) -> None:
    target = tmp_path / "api.json"

    assert main(["--check", "--output", str(target)]) == 1
    assert main(["--output", str(target)]) == 0
    assert main(["--check", "--output", str(target)]) == 0
