"""The committed OpenAPI contract matches the code and documents the envelope."""

from __future__ import annotations

import json
from pathlib import Path

from strading.tools.export_openapi import (
    ADMIN_OUTPUT,
    DEFAULT_OUTPUT,
    main,
    render_admin_schema,
    render_schema,
)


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
        "/v1/device/challenge",
        "/v1/device/register",
        "/v1/auth/refresh",
        "/v1/auth/logout",
        "/v1/auth/sessions",
        "/v1/auth/sessions/{session_id}",
        "/v1/auth/step-up",
        "/v1/me",
        "/v1/consents",
        "/v1/legal-documents/{document_type}",
        # D-119: maintenance mode, read before sign-in.
        "/v1/config/public",
        # D-133: the public website; the phone is proved by Google/Firebase, never a session.
        "/v1/web/auth/config",
        "/v1/web/auth/register/verify-phone",
        "/v1/web/auth/referral-preview",
        "/v1/web/auth/register",
        "/v1/web/auth/phone-check",  # D-143: the account check before a code is sent
        "/v1/web/auth/sign-in",
        "/v1/web/auth/password/recover",
        # P4: products, uploads and rights (D-047 item 1). /report arrived in P8 (D-048).
        "/v1/products",
        "/v1/uploads",
        "/v1/me/products",
        "/v1/rights-declarations/current",
        "/v1/products/{product_id}",
        "/v1/products/{product_id}/versions",
        "/v1/products/{product_id}/rights-declaration",
        "/v1/products/{product_id}/rights-evidence",
        "/v1/products/{product_id}/submit",
        "/v1/products/{product_id}/delete",
        "/v1/products/{product_id}/rights",
        "/v1/products/{product_id}/provenance",
        "/v1/products/{product_id}/fingerprints",
        # P5: listings, the listing limit and listing discovery (D-049, D-052).
        "/v1/listings",
        "/v1/listings/my",
        "/v1/listings/resale-preview",
        "/v1/listings/{listing_id}",
        "/v1/listings/{listing_id}/publish",
        "/v1/listings/{listing_id}/cancel",
        # P6: orders, evidence, verification status and payment destinations (D-063).
        "/v1/listings/{listing_id}/payment-destinations",
        "/v1/orders",
        "/v1/orders/{order_id}",
        "/v1/orders/{order_id}/evidence-uploads",
        "/v1/orders/{order_id}/buyer-payment-evidence",
        "/v1/orders/{order_id}/seller-payment-evidence",
        "/v1/orders/{order_id}/payment-not-received",
        "/v1/orders/{order_id}/verification-status",
        "/v1/orders/{order_id}/verification/request",
        "/v1/orders/{order_id}/cancel",
        "/v1/transaction-verification/{order_id}",
        "/v1/payment-review-cases/{case_id}/evidence-uploads",
        "/v1/payment-review-cases/{case_id}/additional-evidence",
        "/v1/payment-destinations",
        "/v1/payment-destinations/qr-uploads",
        "/v1/payment-destinations/{destination_id}",
        "/v1/payment-destinations/{destination_id}/reactivate",
        # P7: referral attribution at sign-up, the TEAM tab, Owned Things, licences and
        # certificates, and reward display (D-069 to D-074).
        "/v1/auth/referral-preview",
        "/v1/referral/code",
        "/v1/referral/dashboard",
        "/v1/referral/level-a",
        "/v1/referral/level-b",
        "/v1/referral/commission-history",
        "/v1/team",
        "/v1/owned-items",
        "/v1/owned-items/{license_id}",
        "/v1/owned-items/{license_id}/open-session",
        "/v1/owned-items/{license_id}/sync-access",
        "/v1/owned-items/{license_id}/delivery-receipt",
        "/v1/content-sessions/{session_id}/files/{index}",
        "/v1/licenses",
        "/v1/licenses/{license_id}",
        "/v1/licenses/{license_id}/certificate",
        "/v1/certificate-grants/{grant_id}/document",
        "/v1/rewards/summary",
        "/v1/rewards/history",
        "/v1/balance-history",
        "/v1/balance-record",  # the Balance Record (owner, D-084)
        # P8: behaviour points and help requests, and product reports (D-076, D-048).
        "/v1/behaviour/summary",
        "/v1/behaviour/history",
        "/v1/behaviour/help-request",
        "/v1/products/{product_id}/report",
        # P9: support, the Message Box, refund cases and reviews (D-078, D-079).
        "/v1/support/tickets",
        "/v1/support/tickets/{ticket_id}",
        "/v1/support/tickets/{ticket_id}/messages",
        "/v1/support/attachment-uploads",
        "/v1/support/replies/unread",
        "/v1/support/help-resources",
        "/v1/support/tickets/{ticket_id}/replies/read",
        "/v1/notifications",
        "/v1/notifications/{notification_id}/read",
        "/v1/refunds",
        "/v1/refunds/{refund_id}",
        "/v1/refunds/{refund_id}/evidence-uploads",
        "/v1/refunds/{refund_id}/evidence",
        "/v1/products/{product_id}/reviews",
        # The owner's final P9 rules: My Tab's referral milestone boxes (D-080 item 8).
        "/v1/referral/milestones",
        "/v1/referral/milestones/{code}/claim",
        # The welcome bonus the user claims (owner D-124).
        "/v1/promotions/bonus",
        "/v1/promotions/bonus/claim",
    }
    # P8: no behaviour, penalty, risk or restriction write endpoint for consumers (D-076);
    # scores, restrictions, penalties and risk classes are server decisions.
    assert not [
        path
        for path in schema["paths"]
        if any(word in path for word in ("penalt", "risk", "restrict", "fraud", "score"))
    ]
    assert set(schema["paths"]["/v1/behaviour/summary"]) == {"get"}
    assert set(schema["paths"]["/v1/behaviour/history"]) == {"get"}
    assert set(schema["paths"]["/v1/products/{product_id}/report"]) == {"post"}
    report = schema["components"]["schemas"]["ReportIn"]["properties"]
    assert set(report) == {"category", "reason", "listing_id", "attachment_upload_ids"}
    # P9 (§64, D-078): no consumer endpoint requests, approves, completes or issues a refund,
    # and none edits a notification, a staff reply, a review, a broadcast or an approval.
    assert set(schema["paths"]["/v1/refunds"]) == {"get"}
    assert set(schema["paths"]["/v1/refunds/{refund_id}"]) == {"get"}
    assert not [
        path
        for path in schema["paths"]
        if any(
            word in path
            for word in ("approv", "complete", "revision", "broadcast", "alert", "moderat")
        )
    ]
    assert set(schema["paths"]["/v1/notifications"]) == {"get"}
    assert set(schema["paths"]["/v1/notifications/{notification_id}/read"]) == {"post"}
    # Direct ticket replies keep their own unread state (owner, C-8 amended for V1, D-102).
    assert set(schema["paths"]["/v1/support/replies/unread"]) == {"get"}
    assert set(schema["paths"]["/v1/support/tickets/{ticket_id}/replies/read"]) == {"post"}
    assert "section" not in {
        p["name"] for p in schema["paths"]["/v1/notifications"]["get"]["parameters"]
    }
    assert set(schema["paths"]["/v1/support/tickets/{ticket_id}"]) == {"get"}
    assert set(schema["paths"]["/v1/products/{product_id}/reviews"]) == {"get", "post"}
    ticket = schema["components"]["schemas"]["TicketIn"]["properties"]
    assert not {"priority", "status", "user_id", "owner"} & set(ticket)
    review = schema["components"]["schemas"]["ReviewIn"]["properties"]
    assert set(review) == {"order_id", "rating", "text"}
    # D-069: no manual referral-code field; registration accepts only the server-issued
    # confirmation token, and no endpoint records, edits or reassigns a referral. The one write
    # under /referral/ claims a milestone box (D-080 item 8): a capacity credit, never cash.
    register = schema["components"]["schemas"]["RegisterIn"]["properties"]
    assert "referral_confirmation" in register
    assert not {"referral_code", "referrer", "referrer_id", "confirmed"} & set(register)
    claim = "/v1/referral/milestones/{code}/claim"
    assert set(schema["paths"][claim]) == {"post"}
    assert all(
        set(item) == {"get"}
        for path, item in schema["paths"].items()
        if "/referral/" in path and path != claim
    )
    # Licence transfers happen only inside finalization (§77); no withdrawal, wallet or
    # transfer endpoint exists for rewards, commission or the promotional bonus (§22).
    assert not [
        path
        for path in schema["paths"]
        if any(word in path for word in ("transfer", "withdraw", "wallet", "payout", "redeem"))
    ]
    # Owned Things: no download, share, export or offline endpoint (D-071).
    assert not [
        path
        for path in schema["paths"]
        if any(word in path for word in ("download", "share", "export", "offline"))
    ]
    # Verification runs automatically; no consumer or staff endpoint can trigger it (D-063).
    assert "/v1/transaction-verification/{order_id}/run" not in schema["paths"]
    assert set(schema["paths"]["/v1/transaction-verification/{order_id}"]) == {"get"}
    # Discovery is the listing endpoint (D-049 item 3); GET /v1/products is not built.
    assert set(schema["paths"]["/v1/products"]) == {"post"}
    assert set(schema["paths"]["/v1/listings"]) == {"get", "post"}
    assert set(schema["paths"]["/v1/listings/{listing_id}"]) == {"get", "patch"}
    # No buyer hold, sale, control or staff endpoint (service-layer interfaces only until P10).
    assert not [path for path in schema["paths"] if "admin" in path or "hold" in path]
    # The price errors carry the server-computed limit (§76).
    error_body = schema["components"]["schemas"]["ErrorBody"]["properties"]
    assert {"max_allowed", "min_allowed"} <= set(error_body)
    assert "HTTPBearer" in schema["components"]["securitySchemes"]
    components = schema["components"]["schemas"]
    assert {"ErrorEnvelope", "ErrorBody", "ErrorDetail"} <= set(components)
    ready_responses = schema["paths"]["/health/ready"]["get"]["responses"]
    assert {"200", "422", "500", "503"} <= set(ready_responses)
    assert "HTTPValidationError" not in components


def test_check_mode_detects_drift(tmp_path: Path) -> None:
    target = tmp_path / "api.json"
    admin = ["--admin-output", str(tmp_path / "admin.json")]

    assert main(["--check", "--output", str(target), *admin]) == 1
    assert main(["--output", str(target), *admin]) == 0
    assert main(["--check", "--output", str(target), *admin]) == 0


def test_committed_admin_schema_is_up_to_date() -> None:
    assert ADMIN_OUTPUT.read_text(encoding="utf-8") == render_admin_schema(), (
        "Admin OpenAPI schema is stale: run `uv run python -m strading.tools.export_openapi`"
    )


def test_admin_schema_is_admin_only_and_has_no_bearer_scheme() -> None:
    schema = json.loads(render_admin_schema())
    paths = set(schema["paths"])
    assert {"/health/live", "/health/ready"} <= paths
    assert all(p.startswith(("/v1/admin/", "/health/")) for p in paths)
    # Staff authenticate with the admin session cookie only; no bearer scheme is offered.
    assert "HTTPBearer" not in schema.get("components", {}).get("securitySchemes", {})
    assert "/v1/admin/private-overrides" in paths
    assert "/v1/admin/reward-policy" in paths
