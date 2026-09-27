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

    assert set(schema["paths"]) == {
        "/health/live",
        "/health/ready",
        # P3: identity, sessions and account. No password endpoint (D-044).
        "/v1/auth/start",
        "/v1/auth/verify",
        "/v1/auth/register",
        "/v1/auth/refresh",
        "/v1/auth/logout",
        "/v1/auth/sessions",
        "/v1/auth/sessions/{session_id}",
        "/v1/auth/step-up",
        "/v1/me",
        "/v1/consents",
        # P4: products, uploads and rights (D-047 item 1). /report is P8 (D-048).
        "/v1/products",
        "/v1/uploads",
        "/v1/me/products",
        "/v1/rights-declarations/current",
        "/v1/products/{product_id}",
        "/v1/products/{product_id}/versions",
        "/v1/products/{product_id}/rights-declaration",
        "/v1/products/{product_id}/rights-evidence",
        "/v1/products/{product_id}/submit",
        "/v1/products/{product_id}/rights",
        "/v1/products/{product_id}/provenance",
        "/v1/products/{product_id}/fingerprints",
    }
    assert "/v1/products/{product_id}/report" not in schema["paths"]
    # Discovery (GET /v1/products) arrives in P5; P4 only creates.
    assert set(schema["paths"]["/v1/products"]) == {"post"}
    assert "HTTPBearer" in schema["components"]["securitySchemes"]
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
