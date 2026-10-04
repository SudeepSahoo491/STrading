"""Database guards for P4 (D-047 items 2, 11 and 14): grants, triggers and CHECKs.

* The consumer API cannot write processing results, accepted rights or moderation decisions.
* UNKNOWN provenance can never be accepted, and no product becomes APPROVED without accepted
  provenance, whoever writes it.
* The media-processor reaches only upload work and results.
"""

from __future__ import annotations

import uuid

import pytest

from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import (
    PERMISSION_DENIED,
    RAISE_EXCEPTION,
    execute,
    expect_sqlstate,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CHECK_VIOLATION = "23514"
ACCEPT = "UPDATE core.rights_provenance SET verification_status = 'ACCEPTED' WHERE id = '{}'"
SET_ORIGIN = "UPDATE core.rights_provenance SET origin_type = '{}' WHERE id = '{}'"
FILE_ROW = (
    "INSERT INTO core.product_files (id, product_version_id, role, upload_id, bucket, "
    "object_key, status, scan_status) VALUES (gen_random_uuid(), '{}', 'ORIGINAL', '{}', "
    "'b', 'k', 'CLEAN', '{}')"
)


async def _seed(db_urls: DbUrls) -> dict[str, str]:
    ids = {
        name: str(uuid.uuid4())
        for name in ("user", "product", "provenance", "upload", "version", "file")
    }
    await execute(
        db_urls.migrator,
        "INSERT INTO core.users (id, public_id, username, phone_encrypted, phone_key_version, "
        "phone_lookup_hash, phone_hmac_key_version, phone_last4) VALUES "
        "(:user, 'USR-000000000001', 'alice', '\\x00', 1, '\\x01', 1, '1234')",
        ids,
    )
    await execute(
        db_urls.app,
        "INSERT INTO core.products (id, public_id, creator_user_id, title, category, product_type) "
        "VALUES (:product, 'PRD-000000000001', :user, 'A photo', 'PHOTO', 'PHOTO')",
        ids,
    )
    await execute(
        db_urls.app,
        "INSERT INTO core.rights_provenance (id, product_id, creator_user_id, "
        "current_rights_holder_user_id) VALUES (:provenance, :product, :user, :user)",
        ids,
    )
    await execute(
        db_urls.app,
        "INSERT INTO core.uploads (id, public_id, user_id, purpose, product_id, "
        "declared_content_type, declared_size_bytes, object_key, uploads_policy_version, "
        "expires_at) "
        "VALUES (:upload, 'UPL-000000000001', :user, 'PRODUCT_FILE', :product, 'image/png', 10, "
        "'q/x', 1, now() + interval '15 minutes')",
        ids,
    )
    await execute(
        db_urls.app,
        "INSERT INTO core.product_versions (id, public_id, product_id, version_no, upload_id) "
        "VALUES (:version, 'VER-000000000001', :product, 1, :upload)",
        ids,
    )
    return ids


async def test_the_consumer_api_cannot_set_statuses_or_results(db_urls: DbUrls) -> None:
    ids = await _seed(db_urls)
    forbidden = [
        # Column-level INSERT grants: statuses and results always take their defaults.
        "INSERT INTO core.products (id, public_id, creator_user_id, title, category, product_type, "
        f"status) VALUES (gen_random_uuid(), 'PRD-000000000002', '{ids['user']}', 't', 'PHOTO', "
        "'PHOTO', 'APPROVED')",
        f"UPDATE core.uploads SET status = 'CLEAN' WHERE id = '{ids['upload']}'",
        f"UPDATE core.product_versions SET status = 'READY' WHERE id = '{ids['version']}'",
        FILE_ROW.format(ids["version"], ids["upload"], "CLEAN"),
        ACCEPT.format(ids["provenance"]),
        f"UPDATE core.rights_provenance SET resale_allowed = true WHERE id = '{ids['provenance']}'",
        f"UPDATE core.products SET licence_type_code = 'X' WHERE id = '{ids['product']}'",
        "SELECT scan_detail FROM core.product_files",
        "SELECT detail FROM core.product_fingerprints",
        f"DELETE FROM core.products WHERE id = '{ids['product']}'",
        "DELETE FROM core.uploads",
    ]
    for statement in forbidden:
        await expect_sqlstate(db_urls.app, statement, PERMISSION_DENIED)


async def test_the_consumer_api_may_only_move_draft_to_pending_moderation(db_urls: DbUrls) -> None:
    ids = await _seed(db_urls)
    product = f"WHERE id = '{ids['product']}'"
    for status in ("APPROVED", "FROZEN", "SUSPENDED", "REMOVED"):
        await expect_sqlstate(
            db_urls.app, f"UPDATE core.products SET status = '{status}' {product}", "42501"
        )
    await expect_sqlstate(
        db_urls.app, f"UPDATE core.products SET moderation_status = 'APPROVED' {product}", "42501"
    )
    await execute(
        db_urls.app,
        "UPDATE core.products SET status = 'PENDING_MODERATION', "
        f"moderation_status = 'PENDING' {product}",
    )
    await expect_sqlstate(
        db_urls.app, f"UPDATE core.products SET status = 'DRAFT' {product}", "42501"
    )
    for origin in ("PLATFORM_CREATED", "UNKNOWN"):
        await execute(
            db_urls.app,
            SET_ORIGIN.format("ORIGINAL_CREATION", ids["provenance"]),
        )
        await expect_sqlstate(
            db_urls.app,
            SET_ORIGIN.format(origin, ids["provenance"]),
            "42501",
        )


async def test_unknown_origin_can_never_be_published(db_urls: DbUrls) -> None:
    ids = await _seed(db_urls)
    approve = f"UPDATE core.products SET status = 'APPROVED' WHERE id = '{ids['product']}'"
    # Not even the admin role (or the owner) can approve without accepted provenance.
    await expect_sqlstate(db_urls.admin, approve, CHECK_VIOLATION)
    await expect_sqlstate(db_urls.migrator, approve, CHECK_VIOLATION)
    await expect_sqlstate(
        db_urls.admin,
        ACCEPT.format(ids["provenance"]),
        CHECK_VIOLATION,  # UNKNOWN + ACCEPTED
    )
    await execute(
        db_urls.migrator,
        f"UPDATE core.rights_provenance SET origin_type = 'ORIGINAL_CREATION', "
        f"verification_status = 'ACCEPTED' WHERE id = '{ids['provenance']}'",
    )
    await execute(db_urls.admin, approve)  # accepted, declared provenance: allowed


async def test_database_checks(db_urls: DbUrls) -> None:
    ids = await _seed(db_urls)
    await expect_sqlstate(
        db_urls.app,
        "INSERT INTO core.products (id, public_id, creator_user_id, title, category, product_type) "
        f"VALUES (gen_random_uuid(), 'PRD-000000000003', '{ids['user']}', 't', 'VIDEO', 'PHOTO')",
        CHECK_VIOLATION,  # D-048 item 5
    )
    await expect_sqlstate(
        db_urls.app,
        "INSERT INTO core.products (id, public_id, creator_user_id, title, category, product_type) "
        f"VALUES (gen_random_uuid(), 'PRD-000000000004', '{ids['user']}', '   ', 'PHOTO', 'PHOTO')",
        CHECK_VIOLATION,
    )
    await expect_sqlstate(
        db_urls.migrator,
        FILE_ROW.format(ids["version"], ids["upload"], "NOT_SCANNED"),
        CHECK_VIOLATION,  # nothing is CLEAN without a clean scan
    )


async def _seed_write_once(db_urls: DbUrls, ids: dict[str, str]) -> None:
    """One row in every write-once table (row-level guards fire only on existing rows)."""
    statements = [
        FILE_ROW.format(ids["version"], ids["upload"], "NOT_SCANNED").replace(
            "'CLEAN', 'NOT_SCANNED'", "'REJECTED', 'NOT_SCANNED'"
        ),
        "INSERT INTO core.product_files (id, product_version_id, role, bucket, object_key, status, "
        f"scan_status) VALUES (gen_random_uuid(), '{ids['version']}', 'PREVIEW', 'b', 'p', "
        "'FAILED', 'ERROR')",
        "INSERT INTO core.product_fingerprints (id, product_file_id, kind, value, value_int) "
        "SELECT gen_random_uuid(), id, 'PHASH', '00', 0 FROM core.product_files LIMIT 1",
        "INSERT INTO core.fingerprint_bands (fingerprint_id, band_no, band_value) "
        "SELECT id, 0, 0 FROM core.product_fingerprints",
        "INSERT INTO core.content_match_signals (id, product_file_id, matched_product_file_id, "
        "kind, distance, same_creator) SELECT gen_random_uuid(), a.id, b.id, 'NEAR_PHASH', 1, "
        "true FROM core.product_files a, core.product_files b WHERE a.id <> b.id LIMIT 1",
        "INSERT INTO core.rights_declarations (id, provenance_id, product_id, user_id, "
        f"origin_type, policy_version, text_sha256) VALUES (gen_random_uuid(), "
        f"'{ids['provenance']}', '{ids['product']}', '{ids['user']}', 'ORIGINAL_CREATION', 1, "
        f"'{'0' * 64}')",
    ]
    for statement in statements:
        await execute(db_urls.migrator, statement)


@pytest.mark.parametrize(
    "table",
    [
        "core.rights_declarations",
        "core.product_files",
        "core.product_fingerprints",
        "core.content_match_signals",
        "core.fingerprint_bands",
    ],
)
async def test_write_once_tables_block_even_the_owner(db_urls: DbUrls, table: str) -> None:
    await _seed_write_once(db_urls, await _seed(db_urls))
    assert (await execute(db_urls.migrator, f"SELECT count(*) FROM {table}"))[0][0] >= 1
    await expect_sqlstate(db_urls.migrator, f"DELETE FROM {table}", RAISE_EXCEPTION)
    column = "band_no" if table == "core.fingerprint_bands" else "created_at"
    await expect_sqlstate(
        db_urls.migrator, f"UPDATE {table} SET {column} = {column}", RAISE_EXCEPTION
    )
    await expect_sqlstate(db_urls.migrator, f"TRUNCATE {table} CASCADE", RAISE_EXCEPTION)
    await expect_sqlstate(db_urls.app, f"DELETE FROM {table}", PERMISSION_DENIED)


async def test_the_media_role_reaches_only_upload_work_and_results(db_urls: DbUrls) -> None:
    ids = await _seed(db_urls)
    await execute(db_urls.media, "SELECT count(*) FROM ops.media_events")
    await execute(db_urls.media, "SELECT id, public_id, product_type FROM core.products")
    await execute(
        db_urls.media, f"UPDATE core.uploads SET status = 'REJECTED' WHERE id = '{ids['upload']}'"
    )
    forbidden = [
        "SELECT * FROM ops.outbox_events",  # only the upload.received view
        "SELECT phone_encrypted FROM core.users",
        "SELECT phone_lookup_hash FROM core.users",
        "SELECT * FROM core.user_sessions",
        "SELECT * FROM core.refresh_tokens",
        "SELECT * FROM core.consent_records",
        "SELECT title FROM core.products",
        f"UPDATE core.products SET status = 'APPROVED' WHERE id = '{ids['product']}'",
        ACCEPT.format(ids["provenance"]),
        "INSERT INTO core.policy_versions (policy_key, version, params, effective_from, "
        "approved_by, reason) VALUES ('uploads.rules', 99, '{}', now(), 'x', 'x')",
        "DELETE FROM core.uploads",
        "SELECT * FROM audit.audit_logs",
    ]
    for statement in forbidden:
        await expect_sqlstate(db_urls.media, statement, PERMISSION_DENIED)


async def test_reporting_cannot_read_internal_scan_details(db_urls: DbUrls) -> None:
    await execute(db_urls.readonly, "SELECT id, status, rejection_reason FROM core.product_files")
    for statement in (
        "SELECT scan_detail FROM core.product_files",
        "SELECT scan_detail FROM core.rights_evidence",
        "SELECT detail FROM core.product_fingerprints",
    ):
        await expect_sqlstate(db_urls.readonly, statement, PERMISSION_DENIED)


async def test_the_declaration_policy_v1_is_seeded_with_the_pdf_wording(db_urls: DbUrls) -> None:
    rows = await execute(
        db_urls.app,
        "SELECT version, params->'texts'->>'ORIGINAL_CREATION', "
        "params->'texts'->>'LICENSED_RESALE' "
        "FROM core.policy_versions_current WHERE policy_key = 'rights.declarations'",
    )
    assert rows == [
        (
            1,
            "I confirm that I created this content myself and own or control the rights necessary "
            "to sell and distribute it through this marketplace.",
            "I acquired a licence that explicitly permits resale/redistribution/transfer.",
        )
    ]
    # Licence types: only the two owner-approved codes, seeded by 0007 (D-051); P4 invented none.
    codes = await execute(
        db_urls.app,
        "SELECT jsonb_object_keys(params->'codes') FROM core.policy_versions_current "
        "WHERE policy_key = 'licence.types' ORDER BY 1",
    )
    assert codes == [("PERSONAL_NO_RESALE",), ("PERSONAL_RESALE",)]
    # D-065 seeds the V1 uploads.rules (engineering defaults and owner values), recorded as
    # version 1; P9 seeds version 2, which adds only the support attachments (D-078). No consent
    # documents are invented: their texts are legal (Q-040, D-065).
    seeded = await execute(
        db_urls.app,
        "SELECT version, params->'product_files'->'SOFTWARE' FROM core.policy_versions "
        "WHERE policy_key = 'uploads.rules' ORDER BY version",
    )
    assert seeded == [(1, {}), (2, {})]  # SOFTWARE delivery stays disabled (Q-024)
    for key in ("consent.requirements",):
        assert (
            await execute(
                db_urls.app, "SELECT 1 FROM core.policy_versions WHERE policy_key = :k", {"k": key}
            )
            == []
        )
