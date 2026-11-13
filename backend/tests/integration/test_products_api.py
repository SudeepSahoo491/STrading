"""Products, uploads and rights end to end (PDF §5, §6, §13, §44; D-047, D-048), against real
PostgreSQL, the storage emulator and ClamAV. The media worker runs in-process as the
``strading_media`` login.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest

from strading.products.policies import DECLARATION_POLICY_KEY
from tests import media_samples as s
from tests.integration.conftest import Clamd, DbUrls, GcsEmulator
from tests.integration.db_helpers import execute, expect_sqlstate
from tests.integration.product_helpers import (
    BUCKETS,
    DECLARATION_TEXTS,
    P4Env,
    Seller,
    idem,
    p4_env,
    publish,
    publish_test_policies,
    withdraw_policy,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ALICE, BOB = "+919876543210", "+919812345678"
ORIGINAL = {"origin_type": "ORIGINAL_CREATION", "declaration_version": 1}


@pytest.fixture
async def env(db_urls: DbUrls, gcs_emulator: GcsEmulator, clamd: Clamd) -> AsyncIterator[P4Env]:
    await publish_test_policies(db_urls)
    async with p4_env(db_urls, gcs_emulator, clamd) as environment:
        yield environment


async def _ready_product(
    env: P4Env, seller: Seller, product_type: str = "PHOTO", data: bytes | None = None
) -> str:
    product_id = await env.api.product_id(seller, product_type)
    upload_id = await env.api.uploaded(
        seller, product_id, data or s.smooth_image(seed=5), "image/png"
    )
    response = await env.api.add_version(seller, product_id, upload_id)
    assert response.status_code == 201, response.text
    await env.run_worker()
    return product_id


# ------------------------------------------------------------------------ full flow
async def test_create_upload_process_declare_submit(env: P4Env) -> None:  # noqa: PLR0915
    alice = await env.api.seller(ALICE, "alice")
    created = await env.api.create(alice, "PHOTO", tags=["Nature", "nature", " sky "])
    assert created.status_code == 201, created.text
    product = created.json()["data"]
    assert product["status"] == "DRAFT"
    assert product["moderation_status"] == "NOT_SUBMITTED"
    assert product["category"] == product["product_type"] == "PHOTO"
    assert product["tags"] == ["nature", "sky"]
    product_id = product["product_id"]

    policy = await env.api.get(alice, "/v1/rights-declarations/current")
    assert policy.json()["data"] == {"version": 1, "texts": DECLARATION_TEXTS}  # exact PDF §6

    image = s.smooth_image(seed=7)
    grant_response = await env.api.upload(alice, product_id, "image/png", len(image))
    assert grant_response.status_code == 201, grant_response.text
    grant = grant_response.json()["data"]
    assert grant["method"] == "PUT"
    assert grant["upload_id"].startswith("UPL-")
    query = parse_qs(urlparse(grant["signed_put_url"]).query)
    assert query["X-Goog-Expires"] == ["900"]
    assert "X-Goog-Signature" in query
    assert grant["required_headers"]["x-goog-content-length-range"] == f"0,{len(image)}"
    assert (await env.api.put_bytes(grant, image)).status_code == 200

    version = await env.api.add_version(alice, product_id, grant["upload_id"])
    assert version.status_code == 201, version.text
    assert version.json()["data"]["status"] == "PROCESSING"
    assert await env.run_worker() == 1

    view = (await env.api.get(alice, f"/v1/products/{product_id}")).json()["data"]
    current = view["current_version"]
    assert current["status"] == "READY"
    assert current["version_no"] == 1
    preview = current["preview_url"]
    assert "X-Goog-Signature=" in preview
    assert "X-Goog-Expires=300" in preview
    async with httpx2.AsyncClient() as storage:
        fetched = await storage.get(preview)
    assert fetched.status_code == 200
    assert fetched.content[:3] == b"\xff\xd8\xff"

    fingerprints = (await env.api.get(alice, f"/v1/products/{product_id}/fingerprints")).json()[
        "data"
    ]
    original = next(f for f in fingerprints["files"] if f["role"] == "ORIGINAL")
    assert original["kinds"] == ["PHASH", "SHA256"]
    assert len(original["sha256"]) == 64
    assert set(original) == {
        "version_id",
        "role",
        "sha256",
        "kinds",
        "computed_at",
    }  # no pHash value

    early = await env.api.submit(alice, product_id)
    assert early.status_code == 409  # no declaration yet: UNKNOWN is never submitted

    declared = await env.api.declare(alice, product_id, ORIGINAL)
    assert declared.status_code == 200, declared.text
    rights = declared.json()["data"]
    assert rights["origin_type"] == "ORIGINAL_CREATION"
    assert rights["declaration"]["policy_version"] == 1
    assert rights["verification_status"] == "PENDING"
    assert set(rights["accepted"].values()) == {None}  # nothing accepted in P4

    submitted = await env.api.submit(alice, product_id)
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["data"]["status"] == "APPROVED"  # D-118: no approval for ORIGINAL
    assert (await env.api.declare(alice, product_id, ORIGINAL)).status_code == 409
    assert (await env.api.upload(alice, product_id, "image/png", 10)).status_code == 409

    rows = await execute(
        env.db_urls.migrator,
        "SELECT p.status, rp.verification_status, rp.original_file_hash = v.file_hash_sha256, "
        "d.policy_version, d.text_sha256 = encode(sha256(convert_to(:text, 'UTF8')), 'hex') "
        "FROM core.products p "
        "JOIN core.rights_provenance rp ON rp.product_id = p.id "
        "JOIN core.product_versions v ON v.id = p.current_version_id "
        "JOIN core.rights_declarations d ON d.id = rp.current_declaration_id "
        "WHERE p.public_id = :pid",
        {"pid": product_id, "text": DECLARATION_TEXTS["ORIGINAL_CREATION"]},
    )
    assert rows == [("APPROVED", "ACCEPTED", True, 1, True)]
    cases = await execute(env.db_urls.migrator, "SELECT count(*) FROM core.moderation_cases")
    assert cases == [(0,)]
    audit = await execute(
        env.db_urls.admin, "SELECT action FROM audit.audit_logs ORDER BY chain_position"
    )
    actions = [a[0] for a in audit]
    for action in (
        "product.created",
        "rights.declaration_recorded",
        "product.approved_automatically",
    ):
        assert action in actions
    # The consumer role cannot change a status by itself, and the function refuses anything but
    # a ready ORIGINAL draft.
    await expect_sqlstate(
        env.db_urls.app,
        "UPDATE core.products SET status = 'FROZEN' WHERE status = 'APPROVED'",
        "42501",
    )
    await expect_sqlstate(
        env.db_urls.app, "SELECT core.approve_original_product(id) FROM core.products", "42501"
    )


# ------------------------------------------------------------------- fail closed
async def test_creating_products_fails_closed_without_a_consent_policy(
    db_urls: DbUrls, gcs_emulator: GcsEmulator, clamd: Clamd
) -> None:
    async with p4_env(db_urls, gcs_emulator, clamd) as env:
        alice = Seller(await env.api.auth.sign_up(ALICE, "alice"), env.api)
        response = await env.api.create(alice)
    assert response.status_code == 503  # Q-040: no consent policy, no capability


async def test_uploads_fail_closed_without_an_uploads_policy(
    db_urls: DbUrls, gcs_emulator: GcsEmulator, clamd: Clamd
) -> None:
    await publish_test_policies(db_urls, uploads=False)
    await withdraw_policy(db_urls, "uploads.rules")  # migrations seed one (D-065)
    async with p4_env(db_urls, gcs_emulator, clamd) as env:
        alice = await env.api.seller(ALICE, "alice")
        product_id = await env.api.product_id(alice)
        response = await env.api.upload(alice, product_id, "image/png", 100)
        assert response.status_code == 503
        await publish(
            db_urls, "uploads.rules", {"product_files": {"PHOTO": {"image/x-unknown": 1}}}
        )
        assert (await env.api.upload(alice, product_id, "image/png", 100)).status_code == 503


async def test_declarations_fail_closed_with_an_invalid_active_policy(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    product_id = await env.api.product_id(alice)
    await publish(env.db_urls, DECLARATION_POLICY_KEY, {"texts": {"ORIGINAL_CREATION": "only one"}})
    assert (await env.api.get(alice, "/v1/rights-declarations/current")).status_code == 503
    body = {**ORIGINAL, "declaration_version": 2}
    assert (await env.api.declare(alice, product_id, body)).status_code == 503


async def test_storage_unavailable_answers_503(
    db_urls: DbUrls, gcs_emulator: GcsEmulator, clamd: Clamd
) -> None:
    await publish_test_policies(db_urls)
    async with p4_env(db_urls, gcs_emulator, clamd, storage_bucket_previews=None) as env:
        alice = await env.api.seller(ALICE, "alice")
        product_id = await env.api.product_id(alice)
        assert (await env.api.upload(alice, product_id, "image/png", 100)).status_code == 503


# --------------------------------------------------------------- authorization
async def test_uploads_need_an_existing_product_owned_by_the_caller(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    bob = await env.api.seller(BOB, "bob")
    alices = await env.api.product_id(alice)
    before = await execute(env.db_urls.migrator, "SELECT count(*) FROM core.products")
    for product_id in (alices, "PRD-0000000000AA"):
        response = await env.api.upload(bob, product_id, "image/png", 100)
        assert response.status_code == 404, response.text
    assert await execute(env.db_urls.migrator, "SELECT count(*) FROM core.products") == before
    assert await execute(env.db_urls.migrator, "SELECT count(*) FROM core.uploads") == [(0,)]


async def test_every_product_endpoint_hides_other_users_products(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    bob = await env.api.seller(BOB, "bob")
    product_id = await env.api.product_id(alice)
    upload_id = await env.api.uploaded(alice, product_id, s.image_bytes(), "image/png")
    for path in ("", "/rights", "/provenance", "/fingerprints"):
        assert (await env.api.get(bob, f"/v1/products/{product_id}{path}")).status_code == 404
    assert (await env.api.add_version(bob, product_id, upload_id)).status_code == 404
    assert (await env.api.declare(bob, product_id, ORIGINAL)).status_code == 404
    assert (await env.api.submit(bob, product_id)).status_code == 404
    body = {"upload_id": upload_id, "evidence_type": "OTHER"}
    assert (await env.api.evidence(bob, product_id, body)).status_code == 404
    # Bob cannot claim Alice's upload for his own product either.
    bobs = await env.api.product_id(bob)
    assert (await env.api.add_version(bob, bobs, upload_id)).status_code == 404
    listing = (await env.api.get(bob, "/v1/me/products")).json()["data"]["items"]
    assert [item["product_id"] for item in listing] == [bobs]


async def test_anonymous_callers_are_refused(env: P4Env) -> None:
    client = env.api.client
    assert (await client.post("/v1/products", json={}, headers=idem())).status_code == 401
    assert (await client.get("/v1/me/products")).status_code == 401
    assert (await client.get("/v1/rights-declarations/current")).status_code == 401


# ------------------------------------------------------------------ upload rules
async def test_uploads_are_bound_and_claimed_once(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    first = await env.api.product_id(alice)
    second = await env.api.product_id(alice)
    upload_id = await env.api.uploaded(alice, first, s.image_bytes(), "image/png")
    assert (await env.api.add_version(alice, second, upload_id)).status_code == 409  # other product
    body = {"upload_id": upload_id, "evidence_type": "OTHER"}
    assert (await env.api.evidence(alice, first, body)).status_code == 409  # other purpose
    assert (await env.api.add_version(alice, first, upload_id)).status_code == 201
    assert (await env.api.add_version(alice, first, upload_id)).status_code == 409  # used

    expired = await env.api.uploaded(alice, first, s.image_bytes(seed=2), "image/png")
    await execute(
        env.db_urls.migrator,
        "UPDATE core.uploads SET created_at = now() - interval '2 hours', "
        "expires_at = now() - interval '1 hour' WHERE public_id = :u",
        {"u": expired},
    )
    assert (await env.api.add_version(alice, first, expired)).status_code == 409


async def test_type_and_size_are_checked_when_the_url_is_issued(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    photo = await env.api.product_id(alice)
    software = await env.api.product_id(alice, "SOFTWARE")
    cases = [
        (photo, "application/pdf", 100, "TYPE_NOT_ALLOWED"),
        (photo, "image/png", 6 * 1024 * 1024, "SIZE_EXCEEDED"),
        (software, "application/x-msdownload", 100, "TYPE_NOT_ALLOWED"),
        (software, "application/vnd.android.package-archive", 100, "TYPE_NOT_ALLOWED"),
    ]
    for product_id, content_type, size, reason in cases:
        response = await env.api.upload(alice, product_id, content_type, size)
        assert response.status_code == 422, response.text
        assert response.json()["error"] == {
            "code": "UPLOAD_REJECTED",
            "message": "This file cannot be accepted.",
            "reason": reason,
        }


async def test_a_software_draft_without_an_allowed_representation_cannot_be_submitted(
    env: P4Env,
) -> None:
    alice = await env.api.seller(ALICE, "alice")
    product_id = await env.api.product_id(alice, "SOFTWARE")  # SOFTWARE stays a valid type
    # D-067: SOFTWARE is disabled by policy, so no file of any kind is accepted for it.
    for content_type in ("application/zip", "application/pdf", "image/png"):
        refused = await env.api.upload(alice, product_id, content_type, 100)
        assert refused.status_code == 422
        assert refused.json()["error"]["reason"] == "TYPE_NOT_ALLOWED"
    await env.api.declare(alice, product_id, ORIGINAL)
    assert (await env.api.submit(alice, product_id)).status_code == 409  # no READY version


async def test_the_file_name_extension_must_match_the_declared_type(env: P4Env) -> None:
    """D-067: extension, declared type and (later) detected type must all agree."""
    alice = await env.api.seller(ALICE, "alice")
    photo = await env.api.product_id(alice)
    for file_name in ("photo.jpg", "photo.png.exe", "photo", "../photo.png", "photo.PNG "):
        response = await env.api.upload(alice, photo, "image/png", 100, file_name=file_name)
        if file_name == "photo.PNG ":
            assert response.status_code == 201, response.text  # case and spaces are normalized
            continue
        assert response.status_code == 422, (file_name, response.text)
        assert response.json()["error"]["reason"] == "EXTENSION_MISMATCH"
    extension = await execute(
        env.db_urls.migrator,
        "SELECT declared_extension FROM core.uploads WHERE purpose = 'PRODUCT_FILE'",
    )
    assert extension == [(".png",)]  # only the extension is kept, never the name


async def test_pending_upload_limit(
    db_urls: DbUrls, gcs_emulator: GcsEmulator, clamd: Clamd
) -> None:
    await publish_test_policies(db_urls)
    async with p4_env(db_urls, gcs_emulator, clamd, max_pending_uploads_per_user=2) as env:
        alice = await env.api.seller(ALICE, "alice")
        product_id = await env.api.product_id(alice)
        for _ in range(2):
            assert (await env.api.upload(alice, product_id, "image/png", 10)).status_code == 201
        limited = await env.api.upload(alice, product_id, "image/png", 10)
        assert limited.status_code == 429
        assert limited.headers["Retry-After"]


# --------------------------------------------------------- declarations, evidence
async def test_declarations_are_validated_and_claims_stay_evidence(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    product_id = await env.api.product_id(alice)
    stale = {**ORIGINAL, "declaration_version": 7}
    assert (await env.api.declare(alice, product_id, stale)).status_code == 409
    mixed = {**ORIGINAL, "licensed_resale": {"external_licence_name": "Stock licence"}}
    assert (await env.api.declare(alice, product_id, mixed)).status_code == 422
    for origin in ("UNKNOWN", "PLATFORM_CREATED"):
        body = {"origin_type": origin, "declaration_version": 1}
        assert (await env.api.declare(alice, product_id, body)).status_code == 422
    forged = {**ORIGINAL, "verification_status": "ACCEPTED"}
    assert (await env.api.declare(alice, product_id, forged)).status_code == 422

    licensed = {
        "origin_type": "LICENSED_RESALE",
        "declaration_version": 1,
        "licensed_resale": {
            "external_rights_holder": "Studio X",
            "external_licence_name": "Extended resale licence",
            "claimed_resale_allowed": True,
            "external_licence_expires_at": "2030-01-31",
        },
    }
    response = await env.api.declare(alice, product_id, licensed)
    assert response.status_code == 200, response.text
    rights = response.json()["data"]
    assert rights["claims"]["claimed_resale_allowed"] is True
    assert rights["accepted"]["resale_allowed"] is None  # a claim never becomes a right
    assert rights["accepted"]["licence_type_code"] is None  # free text is never the code
    history = await execute(env.db_urls.migrator, "SELECT count(*) FROM core.rights_declarations")
    assert history == [(1,)]


async def test_rights_evidence_is_processed_versioned_and_never_authoritative(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    product_id = await env.api.product_id(alice)
    upload = await env.api.uploaded(
        alice, product_id, s.pdf_bytes(), "application/pdf", purpose="RIGHTS_EVIDENCE"
    )
    first = await env.api.evidence(
        alice, product_id, {"upload_id": upload, "evidence_type": "LICENCE_DOCUMENT"}
    )
    assert first.status_code == 201, first.text
    evidence_id = first.json()["data"]["evidence_id"]
    await env.run_worker()
    replacement = await env.api.uploaded(
        alice, product_id, s.image_bytes(), "image/png", purpose="RIGHTS_EVIDENCE"
    )
    body = {
        "upload_id": replacement,
        "evidence_type": "LICENCE_DOCUMENT",
        "supersedes_evidence_id": evidence_id,
    }
    second = await env.api.evidence(alice, product_id, body)
    assert second.status_code == 201, second.text
    assert second.json()["data"]["version_no"] == 2
    again = await env.api.uploaded(
        alice, product_id, s.image_bytes(seed=3), "image/png", purpose="RIGHTS_EVIDENCE"
    )
    assert (
        await env.api.evidence(alice, product_id, {**body, "upload_id": again})
    ).status_code == 409
    await env.run_worker()
    rights = (await env.api.get(alice, f"/v1/products/{product_id}/rights")).json()["data"]
    assert [(e["version_no"], e["status"], e["review_status"]) for e in rights["evidence"]] == [
        (1, "CLEAN", "PENDING"),
        (2, "CLEAN", "PENDING"),
    ]
    assert rights["evidence_status"] == "SUBMITTED"
    assert rights["verification_status"] == "PENDING"


# ------------------------------------------------------------------- provenance
async def test_provenance_returns_the_complete_lineage_and_survives_cycles(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    bob = await env.api.seller(BOB, "bob")
    root = await env.api.product_id(alice)
    middle = await env.api.product_id(bob)
    leaf = await env.api.product_id(alice)
    await env.api.declare(alice, leaf, ORIGINAL)
    link = (
        "UPDATE core.rights_provenance SET parent_product_id = "
        "(SELECT id FROM core.products WHERE public_id = :parent) "
        "WHERE product_id = (SELECT id FROM core.products WHERE public_id = :child)"
    )
    await execute(env.db_urls.migrator, link, {"parent": middle, "child": leaf})
    await execute(env.db_urls.migrator, link, {"parent": root, "child": middle})

    chain = (await env.api.get(alice, f"/v1/products/{leaf}/provenance")).json()["data"]
    assert [(n["product_id"], n["depth"], n["own"]) for n in chain["chain"]] == [
        (leaf, 0, True),
        (middle, 1, False),
        (root, 2, True),
    ]
    assert chain["truncated"] is False
    assert chain["chain"][0]["declarations"][0]["policy_version"] == 1
    assert chain["chain"][1]["declarations"] is None  # nothing about Bob's product beyond status
    assert "alice" not in str(chain["chain"][1])
    assert "bob" not in str(chain)

    await execute(env.db_urls.migrator, link, {"parent": leaf, "child": root})  # a cycle
    cyclic = (await env.api.get(alice, f"/v1/products/{leaf}/provenance")).json()["data"]
    assert [n["product_id"] for n in cyclic["chain"]] == [leaf, middle, root]


# ------------------------------------------------------------------ misc contract
async def test_mass_assignment_and_category_rules(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    for extra in (
        {"status": "APPROVED"},
        {"creator_user_id": "USR-X"},
        {"original_price_paise": 100},
    ):
        assert (await env.api.create(alice, **extra)).status_code == 422
    assert (await env.api.create(alice, "PHOTO", category="VIDEO")).status_code == 422
    assert (await env.api.create(alice, "PHOTO", category="PHOTO")).status_code == 201
    assert (await env.api.create(alice, title="bad\x00title")).status_code == 422


async def test_idempotent_replay_and_path_scoped_keys(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    key = idem()
    headers = {**alice.headers, **key}
    body = {"title": "Once", "product_type": "PHOTO"}
    first = await env.api.client.post("/v1/products", json=body, headers=headers)
    replay = await env.api.client.post("/v1/products", json=body, headers=headers)
    assert first.status_code == replay.status_code == 201
    assert replay.headers.get("Idempotent-Replayed") == "true"
    assert replay.content == first.content
    assert await execute(env.db_urls.migrator, "SELECT count(*) FROM core.products") == [(1,)]

    one = first.json()["data"]["product_id"]
    two = await env.api.product_id(alice)
    declare_key = {**alice.headers, **idem()}
    first_declaration = await env.api.client.post(
        f"/v1/products/{one}/rights-declaration", json=ORIGINAL, headers=declare_key
    )
    assert first_declaration.status_code == 200
    # Same key and body on another product's path: refused, never a replay of product one.
    other = await env.api.client.post(
        f"/v1/products/{two}/rights-declaration", json=ORIGINAL, headers=declare_key
    )
    assert other.status_code == 422
    assert other.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    # A failed request never consumes its key (D-041): the retry runs for real.
    retry_key = {**alice.headers, **idem()}
    for _ in range(2):
        failed = await env.api.client.post(f"/v1/products/{two}/submit", headers=retry_key)
        assert failed.status_code == 409
        assert failed.headers.get("Idempotent-Replayed") is None


async def test_my_products_pagination(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    created = [await env.api.product_id(alice) for _ in range(3)]
    page = (await env.api.get(alice, "/v1/me/products?limit=2")).json()["data"]
    assert [i["product_id"] for i in page["items"]] == created[::-1][:2]
    rest = (
        await env.api.get(alice, f"/v1/me/products?limit=2&cursor={page['next_cursor']}")
    ).json()["data"]
    assert [i["product_id"] for i in rest["items"]] == [created[0]]
    assert rest["next_cursor"] is None
    assert (await env.api.get(alice, "/v1/me/products?cursor=%%%bad")).status_code == 422


# --------------------------------------------------------------- Q-041 raw URLs
_URL = re.compile(r"https?://[^\s\"']+")


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


async def test_the_api_never_returns_raw_bucket_urls_or_object_keys(env: P4Env) -> None:
    """Q-041 / D-048 item 7: only short-lived signed URLs ever leave the API."""
    alice = await env.api.seller(ALICE, "alice")
    product_id = await _ready_product(env, alice)
    await env.api.declare(alice, product_id, ORIGINAL)
    await env.api.uploaded(
        alice, product_id, s.pdf_bytes(), "application/pdf", purpose="RIGHTS_EVIDENCE"
    )
    await env.api.submit(alice, product_id)
    for path in ("", "/rights", "/provenance", "/fingerprints"):
        await env.api.get(alice, f"/v1/products/{product_id}{path}")
    await env.api.get(alice, "/v1/me/products")

    keys = [
        row[0]
        for row in await execute(env.db_urls.migrator, "SELECT object_key FROM core.product_files")
    ]
    keys += [
        row[0] for row in await execute(env.db_urls.migrator, "SELECT object_key FROM core.uploads")
    ]
    assert keys
    checked = 0
    for response in env.api.responses:
        if not response.headers.get("content-type", "").startswith("application/json"):
            continue
        for text in _strings(response.json()):
            urls = _URL.findall(text)
            for url in urls:
                query = parse_qs(urlparse(url).query)
                assert "X-Goog-Signature" in query, url
                assert "X-Goog-Expires" in query, url
                checked += 1
            outside_urls = _URL.sub("", text)
            assert BUCKETS["storage_bucket_approved"] not in text  # never exposed, even signed
            for bucket in BUCKETS.values():
                assert bucket not in outside_urls
            for key in keys:
                assert key not in outside_urls
    assert checked >= 2  # at least the upload URL and the preview URL were inspected
