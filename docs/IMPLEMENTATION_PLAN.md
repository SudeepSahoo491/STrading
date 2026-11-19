# STrading — Staged Implementation Plan

**Current status: Phases 0 to 10 are complete and merged into `develop` (with the private-override work, PR #4, the Q-061 read limit, PR #5, and P10, PR #6; `develop` at `62d193a`). The P11 UI design is approved and frozen (D-088, [`docs/design/`](design/)); the consumer app is distributed as an APK only (D-089). P11 implementation is underway, one owner-authorized feature gate at a time, on separate feature branches that are not merged into `develop`: Foundation (D-090), Authentication (D-091 to D-093), Home + Buy (D-094, D-095), SELL Core (D-096) and TEAM + MY Core (D-098) are reported complete; Owned Things, the secure viewers and the certificate (G1, D-099, `feature/p11-owned-things-viewers`) and Customer Care with its floating button (G2, D-100, `feature/p11-customer-care-ui`) and the Message Box (G3, D-101, D-102, `feature/p11-message-box`) are implemented and device-checked; D-103 lists the device checks still open. Later work built orders, checkout, payment evidence, refunds and the seller workflow (D-109 to D-124). **P11 and Phase 11A are complete by the owner's decision (2026-11-03, D-125)**; the release-stage items are carried into Phases 12–14. P12, P13 and P14 have not started; each needs its listed prerequisites and the owner's own go-ahead.**
Implementation starts only when the owner gives the explicit command **`START IMPLEMENTATION`**. After that, work goes one phase at a time. Each phase ends with its verification checklist, a short report and a stop for owner review before the next phase begins.

**Rules for every phase**
- Build nothing outside the phase's scope. Do not start the next phase automatically.
- Resolve the 🔴 open questions listed for the phase first, or get the owner's explicit approval to use the proposed default (see [ASSUMPTIONS_AND_OPEN_QUESTIONS.md](ASSUMPTIONS_AND_OPEN_QUESTIONS.md)).
- No secrets in the repository. No cloud resources before P12 unless the owner explicitly authorizes them. Local development uses emulators and containers only.
- Every financial or authorization rule ships with tests: unit tests plus PostgreSQL-backed integration tests. Concurrency-sensitive code also gets race tests.
- Update `docs/` when a decision changes. Record new decisions in DECISIONS.md.
- Definition of done for any phase:
  - lint (`ruff`/`dart analyze`/`eslint`) passes
  - type checks (`mypy --strict`/TS strict) pass
  - tests pass
  - the OpenAPI schema is regenerated and reviewed
  - no TODOs remain in security paths
  - the phase report is delivered

---

## Phase 0 — Documentation and architecture ✅
**Deliverables:** `CLAUDE.md`, `docs/*.md`.
**Verification:** the docs were cross-checked against all 89 pages of the PDF (see the validation notes in the Phase 0 report).

---

## Phase 1 — Repository foundation and backend skeleton ✅
**Goal:** a safe, reproducible project skeleton with no business features.
**Prerequisites**
- The owner has said `START IMPLEMENTATION`.
- `git init` has been run locally (owner approval). The remote repo is created by the owner (no automation).
- D-001 (layout), D-002 (Flutter) and D-003 (backend stack) are confirmed.

**Scope**
- Monorepo folders (D-001). `.gitignore` covers `.env*`, keys, `google-services.json`, keystores and dumps (§85). `.gitattributes`, an `.editorconfig`, and pre-commit hooks for secret scanning (e.g. gitleaks), formatting and linting.
- `/backend`:
  - FastAPI app factory and settings loader (environment only, no secrets in code)
  - the response envelope (§60), `request_id` middleware (§86), an exception mapper that never leaks internals (§49)
  - structured logging with a masking filter (§68)
  - health/readiness endpoints
  - an OpenAPI generation script
- `docker-compose` for local PostgreSQL 16 + Redis, with a local GCS emulator and the Firebase Auth emulator (planned).
- CI workflow definitions: lint, type-check, test, dependency audit, SAST (e.g. bandit/semgrep), secret scan. They are committed but only activated when the owner connects a remote.

**Verification**
- `pytest` green, covering the envelope format, error masking (no stack trace in the body) and `request_id` propagation.
- Secret scan passes on the whole repo.
- A fresh clone plus one documented command produces a running local API.

---

## Phase 2 — Database foundation and ledger primitives ✅
**Goal:** the persistence patterns every later feature depends on.
**Prerequisites:** P1. ✅ **C-003** decided (D-039) and ✅ **Q-004** confirmed (D-007 + D-040: units and rounding).
**Scope**
- Alembic set up with schemas `core`, `ledger`, `audit`, `ops` (D-025) and separate DB roles (app, admin, migration, read-only) with grants.
- `audit.audit_logs`: append-only, hash-chained, with an update/delete-blocking trigger (D-008, D-025).
- `ops.idempotency_keys` + middleware/dependency (§57): key + request fingerprint + stored response; conflicting reuse returns 422.
- `ops.outbox_events` + dispatcher skeleton (D-033).
- `core.policy_versions`, `core.remote_configs`, `core.feature_flags` with audit-on-change (§39, §89, D-032). Seed flags: `FEATURE_FLAG_POOLED_RESALE_CAPACITY=false`, `FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER=false`, `resale_capacity.model=ITEM_BOUND`.
- A money library: paise integers, basis-point rates, round-half-up, formatting. Property-based tests (Hypothesis). *(Rate rounding changed to round down to the paisa in P5, D-053.)*
- A generic append-only ledger base (entry, reversal) and the derived-balance view pattern.
- Public ID generator (D-023).

**Verification**
- Migration up/down tests on a fresh DB.
- The app role cannot UPDATE or DELETE ledger/audit rows; tests assert that permission is denied.
- Audit hash-chain verification detects a manual tamper in a test.
- An idempotency replay returns an identical response. Concurrent duplicate requests create exactly one record (race test).
- Reward formula tests: ₹2,000 → 12900 paise; ₹700 → 4840; ₹5,000 → 31500 (per D-007/D-040; C-001 resolved: the formula wins).


### P2 → P3 boundary (audit of 2026-09-26)
**Result: P2 contains only the database foundation and ledger primitives.** A search of all P2 source, migrations and tests found **no** P3 functionality: no users, sessions, phone identity, authentication, tokens, passwords, consent, RBAC or authorization.
- **P2 creates exactly six tables:** `audit.audit_logs`, `ops.idempotency_keys`, `ops.outbox_events`, `core.feature_flags`, `core.remote_configs`, `core.policy_versions`. It also creates the three `*_current` views, three SQL functions (`ops.forbid_mutation`, `audit.compute_row_hash`, `audit.chain_audit_row`) and four NOLOGIN group roles.
- **P2 exposes only `/health/live` and `/health/ready`.** They are unauthenticated by design (infrastructure; kept off the public load balancer, P12). Every P3 endpoint must authenticate.
- **P2 placeholders that P3 fills, without P2 implementing them:**
  - the idempotency `PrincipalResolver` (the only stand-in lives in `tests/integration/test_idempotency.py`, never in `src/`)
  - the audit `Actor` label (`USER`/`ADMIN`/`SYSTEM` plus ID; it identifies, it does not authenticate)
  - `runtime_config` writes, which perform **no authorization** (documented); callers enforce it (P3 framework, P10 admin API). The database already limits config writes to the admin role.

**P3 must build on these P2 components and must not recreate them:**

| Need in P3 | Use this P2 component |
|---|---|
| DB access and transactions | `strading.db.engine.Database` (`app.state.db`, `transaction()`); one engine per process |
| New tables | new Alembic revisions chained after `0004_runtime_config`; `strading.db.base.Base`; `sql_helpers.owned_by_migrator`; column-level grants to `strading.db.roles` groups, following the `ops.*` pattern |
| Append-only P3 tables (`consent_records`, `user_status_events`, session history if kept as rows) | `sql_helpers.append_only_guard` + `append_only_grants` |
| Internal and public IDs | `strading.core.ids.uuid7`, `new_public_id("USR")` |
| Security audit (login, logout, session revoke, refresh-token reuse, step-up) | `strading.audit.record_audit` with `Actor("USER", <public_id>)` |
| Side effects (e.g. "new device" notification) | `strading.ops.outbox.enqueue_event` |
| Retries of mutating auth endpoints | `strading.ops.idempotency.idempotency(...)`, with the **real authenticated principal** as resolver |
| Security switches that staff change at runtime | `strading.runtime_config` flags; add new keys to `KNOWN_FLAGS`. *P3 note:* the dev integrity stub and the Firebase emulator are **not** runtime flags: they are startup settings with an environment assertion (refused outside local/test/dev and local/test), as the P3 scope requires ("disabled in non-dev builds by config assertion"), so no one can switch them on in production at runtime (D-045) |
| Errors | `AppError` + `ErrorCode`; add `SESSION_REVOKED`, `STEP_UP_REQUIRED`, `INTEGRITY_CHECK_FAILED`, `TERMS_NOT_ACCEPTED` there (IDOR still returns `NOT_FOUND`) |
| Log masking of phone numbers and tokens | `strading.core.masking` (P1); extend patterns additively, never weaken |
| Correlation for background work | `strading.core.request_context.correlation_scope` |
| Test infrastructure | `tests/integration/conftest.py` (`db_urls`, migrated template, per-role logins) and `db_helpers.py` |

**Must stay untouched by P3** unless a documented dependency requires a change, recorded as a D- entry:
- migrations `0001`–`0004` (never edit an applied migration; add new revisions)
- the SQL emitted by the existing `sql_helpers` functions
- the audit hash-chain trigger and function, and the audit writer's masking
- `domain/money.py`, `db/ledger.py`
- the idempotency and outbox semantics
- the `runtime_config` rules (capacity model and pooled flag)
- the ID formats

**Allowed additive extension points:** `ErrorCode` members, new `Settings` fields (secrets as `SecretStr` with no default), `KNOWN_FLAGS`/`KNOWN_REMOTE_CONFIGS`, `PUBLIC_ID_PREFIXES`, new masking patterns, and routers/dependencies passed to `create_app`.

**Notes for P3 design:**
- **Audit volume:** audit inserts are serialized by the chain lock. Audit security-relevant events (login, logout, revoke, reuse detection, step-up), not every token refresh or request; access logs cover the rest.
- **Masking by key name:** audit snapshots and log fields whose key contains `token`, `secret`, `otp`, `password`, `pin`, `card` or `signature` are fully redacted, and `phone`/`account` keys keep only the last 4 digits. Name non-secret fields accordingly (e.g. `family_id`, not `token_family_id`), or they will be redacted.
- **Principal format:** the idempotency principal and the audit `actor_id` must be unambiguous across user and staff identities (e.g. `USR-…` vs a staff prefix). Staff get a registered public-ID prefix in P10.
- **Follow-ups that landed in P3 (status after P3, D-045):**
  - from D-038: ✅ Redis outage policy (fail closed); ✅ `retry_after_seconds` on `RATE_LIMITED`; ✅ `FIREBASE_AUTH_EMULATOR_HOST` refused outside `local`/`test`; ✅ security log stream
  - from D-041: ✅ real principal resolver (`authenticated_principal`); ➡ encrypted idempotent responses **moved to P6** (no P3 endpoint is idempotent)

---

## Phase 3 — Identity, sessions and authorization ✅
**Goal:** phone-verified, one-account-per-phone identity, and backend-authoritative sessions and RBAC.
**Prerequisites:** P2 (see the P2 → P3 boundary above; P3 reuses the P2 components listed there).
- ✅ Approved by the owner on 2026-09-26:
  - D-005, except device binding
  - D-042 (30-day refresh tokens, measured from each successful rotation)
  - D-043 (username rules; resolves Q-035)
  - D-031 (resolves C-008)
  - D-044 (OTP-only in V1; resolves Q-010)
- Still open:
  - D-004's device proof: stays Proposed and is not built in P3 unless approved
  - 🟡 Q-039 (reserved usernames)
  - 🟡 the D-043 sign-up contract (`/v1/auth/register` with a sign-up ticket), proposed for owner review

**Scope**
- `users`, `user_auth_identities`, `user_sessions`, `consent_records`, `devices`.
- E.164 normalization, envelope-encrypted phone, HMAC lookup hash, last-4 (§3, D-027). Local development uses local test keys only.
- `POST /v1/auth/start`, `POST /v1/auth/verify` (Firebase ID-token verification against the **emulator** locally), `POST /v1/auth/register` (D-043), `POST /v1/auth/refresh`, `POST /v1/auth/logout`, `GET/DELETE /v1/auth/sessions`, `GET /v1/me`.
- Username rules enforced in the database and the API (D-043). The consumer API role cannot update `username`.
- Access JWT (a local signing key in dev; KMS in the cloud later), rotating refresh tokens (30 days, D-042) with reuse detection. No device proof-of-possession unless D-004 is approved.
- **Not in P3:** consumer passwords and `/v1/auth/password/change` (D-044); the admin username rename (P10).
- A Play Integrity verification interface with a dev stub that is **disabled in non-dev builds by config assertion**.
- An RBAC/capability framework plus an object-level authorization helper, with tests for IDOR patterns (§50).
- Step-up authentication framework (§48). Terms acceptance gate (§0A: mandatory rules accepted before use).

**Verification**
- A concurrent sign-up with the same phone creates exactly one user (race test on the `UNIQUE` constraint).
- Two concurrent sign-ups with usernames that differ only in case produce exactly one account; the other gets `USERNAME_UNAVAILABLE`.
- Invalid usernames are rejected by the API and by the database `CHECK`: too short or too long, a leading digit or underscore, non-ASCII characters, symbols.
- The consumer API's database role cannot change a username.
- A new phone gets no account until `/v1/auth/register` succeeds. A sign-up ticket cannot be reused.
- A refresh token past 30 days is rejected.
- A phone in a different format (spaces, `0` prefix, `+91`) maps to the same hash.
- The phone and OTP never appear in logs (log-capture test).
- A refresh-token replay revokes the session family. Logout invalidates tokens server-side.
- Authorization tests: every endpoint rejects anonymous callers and other users' objects.

### P3 status (2026-09-26): complete and merged into `develop` (PR #1, merge commit `6c8ac82`; CI green)
- **Built:** migration `0005_identity_and_sessions` (7 tables, citext); `strading.auth` (phone vault, tokens, Firebase verifiers, integrity stub, rate limits, capabilities, object-level authorization, security log, use cases, dependencies); `/v1/auth/start|verify|register|refresh|logout|sessions|sessions/{id}|step-up`, `/v1/me`, `/v1/consents`; `strading.tools.local_keys`; compose wiring. Engineering choices are in **D-045** (approved except item 14) and **D-046** (approved).
- **Verified by tests:** all the verification items above, plus: real Firebase Auth emulator tokens end to end; forged, expired, foreign-key and algorithm-confusion access tokens rejected; every protected `/v1` route rejects anonymous and forged callers; IDOR on sessions; step-up freshness and phone match; the terms gate and capabilities; database grants, CHECKs and append-only consents; the Redis limiter and its fail-closed outage policy; no phone numbers or secrets in logs or audit rows.
- **Not in P3 (by decision):** consumer passwords (D-044); device proof-of-possession (D-004, still proposed); the admin rename (P10); referral capture (P7); behaviour restrictions (P8).
- **Owner decisions (2026-09-26):** D-045 approved except item 14 (cloud phone-key custody, open as Q-042 for P12); D-046 approved; the phone-change session revocation is assigned to P8.
- **Still open for the owner:** D-004 (device proof); Q-039 (reserved usernames); Q-040 (consent documents and capability mapping; until a policy is published every capability is off; needed during P4); Q-041 (storage-emulator limits for P4 verification; resolved since by D-048 item 7); Q-042 (cloud phone-key custody, P12).
- **P0→P3 audit (2026-09-26):** defects B1–B3 fixed (request-size limit, one-command local start, local secret scan; D-046). B4–B8 are tracked follow-ups with owners in D-046. Documentation inconsistencies corrected.
- **Needs the cloud (P12):** the Play Integrity API verifier; Firebase revocation checks; KMS/Secret Manager keys. Until then staging and prod keep authentication unavailable (fail closed).

---

## Phase 4 — Products, uploads, media pipeline and rights provenance ✅
**Goal:** secure upload, scanning, fingerprinting and the provenance model.
**Prerequisites:** P3 ✅.
- ✅ Decided by the owner on 2026-09-26 (D-048):
  - D-034 approved as written;
  - the worker polls the existing outbox (no Pub/Sub emulator; Pub/Sub in P12);
  - the `uploads.rules` policy, failing closed (Q-024 in part, Q-018 upload items);
  - platform-controlled licence-type codes, with no legal categories invented in P4;
  - category equals product type in V1;
  - a rights-declaration policy V1 with the PDF wording;
  - the Q-041 verification split.
- ✅ **D-047 (the P4 engineering specifics) is approved by the owner with clarifications (2026-09-26):**
  - `POST /v1/products` creates the draft first, and `POST /v1/uploads` needs an existing product owned by the caller (another user's product → `404`);
  - SOFTWARE drafts may exist but cannot become submit-ready unless `uploads.rules` allows a representation (Q-024 stays open);
  - the declaration text is read from the seeded policy record, never hard-coded;
  - the media pipeline runs under `docker compose --profile media`;
  - P4 processing never makes content sellable (promotion to `product-files` is P10).
- 🟡 Runtime dependencies that do not block the build:
  - Q-040: creating products stays off until the consent policy is published;
  - the `uploads.rules` values: uploads stay off until the owner publishes a policy.
- 🟢 Q-034: watermarking is deferred, and P4 previews have no watermark.
- **Carried-in follow-ups:** B8, the public-ID collision retry helper (D-046).

**Scope**
- Tables:
  - `products`, `product_versions`, `product_files`, `uploads`, `product_fingerprints`, `rights_provenance`, `rights_evidence`, `moderation_cases`;
  - added by D-047: `fingerprint_bands`, `content_match_signals`, `rights_declarations`, `ops.event_consumptions`.
- Endpoints:
  - `POST /v1/uploads`: a signed PUT URL into quarantine, bound to the content type and size;
  - `POST /v1/products`;
  - per product: `/versions`, `/rights-declaration`, `/rights-evidence`, `/submit` (POST); `/rights`, `/provenance`, `/fingerprints` (GET; `/fingerprints` for the owner and internal use, D-048);
  - added by D-047: `GET /v1/products/{id}` (the owner's view in P4), `GET /v1/me/products`, `GET /v1/rights-declarations/current`.
- Local stack (D-047 item 21, owner clarification):
  - `docker compose up`: the API, database and emulators only;
  - `docker compose --profile media up --build`: the complete P4 media pipeline (adds ClamAV and the media-processor).
- Media-processor worker (D-034, approved):
  - its own database role and identity;
  - magic-byte type checks, SHA-256, ClamAV;
  - perceptual, audio and video fingerprints where practical;
  - previews without a watermark;
  - archive safety limits;
  - locally it claims `upload.received` from the outbox and uses the storage emulator.
- The `uploads.rules` policy (fails closed) and the `rights.declarations` policy V1 (§6 wording, published by the migration).
- Duplicate and near-duplicate risk signals: a fingerprint match is a signal, not a verdict (§6).
- `UNKNOWN` origin can never be published (DB check + service rule).
- **Not in P4:**
  - `GET /v1/products` discovery (P5);
  - `POST /v1/products/{id}/report` (P8, D-048);
  - moderation decisions and promotion to `product-files` (P10);
  - watermarking (Q-034).

**Verification**
- Malicious fixtures are all rejected: the EICAR test file, a zip bomb, a path-traversal archive, a polyglot file, an oversize file and a wrong extension (a declared type that differs from the detected one).
- **Raw uploads are never reachable without a signed URL (split by the owner, D-048 item 7).**
  - P4 tests that the API never returns raw bucket or object URLs, bucket names or object keys; only short-lived signed URLs.
  - The emulator's lack of access control is not treated as proof.
  - Bucket privacy and signed access are proven on real Cloud Storage in P12/staging.
- Declarations are recorded server-side with the policy version.
- Provenance chain queries return complete lineage.
- With no `uploads.rules` or `rights.declarations` policy, the affected endpoints fail closed.
- A SOFTWARE draft with no allowed representation cannot be submitted. Executable and installer files are rejected, including inside archives.
- Processing produces hashes, fingerprints and previews but never a sellable product: no product reaches `APPROVED` and nothing is written to `product-files` in P4.
- **The P4 verification suite runs explicitly with the media profile enabled** (`docker compose --profile media up --build`, with real ClamAV and the storage emulator), as well as through the automated tests.

---

### P4 status (2026-09-27): complete and merged into `develop` (PR #2, commit `14dae2b`, merge commit `bbfa94f`; CI green)
- **Built:**
  - migration `0006_products_and_rights`: 12 tables, the `strading_media` role, guard triggers, the `ops.media_events` view and the seeded rights-declaration policy V1;
  - `strading.products` (policies, use cases, views);
  - `strading.storage` (signed URLs);
  - `strading.media` (format registry and detection, archive safety, ClamAV client, fingerprints, previews, leased outbox consumer, processor, worker entrypoint);
  - `/v1/products`, `/v1/uploads`, `/v1/me/products`, `/v1/rights-declarations/current` and the product sub-resources (versions, rights declaration, rights evidence, submit, rights, provenance, fingerprints);
  - the Dockerfile `media` target, the compose `media` profile with emulators started by default, and the CI media-profile job.
  - Implementation notes are in D-047.
- **Verified by tests:** every P4 verification item above.
- **Verification run (2026-09-27, local):**
  - Media profile, staged with `scripts/verify-p4-media.sh`: the media E2E tests passed 10 of 10, with unchanged timeouts. They cover a clean photo processed, declared and submitted; EICAR, zip bomb, path traversal, polyglot, wrong extension, oversize and executable all rejected; video keyframes and Chromaprint audio; and only signed URLs leaving the API. All 11 `upload.received` events of the run were consumed once (`DONE`, first attempt), and none were left unclaimed.
  - Full suite with real PostgreSQL: 560 passed, 15 skipped, 0 failed, 93% coverage. The skips are the 10 E2E tests (run separately above) and 5 tests for the host: EICAR ×2 (the host antivirus), ffmpeg/fpcalc ×2 (not installed on the host; the same fingerprints pass in the media containers) and one Linux-only archive-name test. CI runs these 5.
  - The unit suite in a Linux container (uv 0.8.4, Python 3.12, locked dependencies): 348 passed, none skipped, including the EICAR and backslash-name tests.
  - ruff, mypy (strict), bandit, pip-audit, the OpenAPI drift check, the gitleaks secret scan, Semgrep (`p/python`, `p/security-audit`), pre-commit and `git diff --check` pass.
  - Semgrep flagged one P4 model helper that built status server defaults with `text(f"'{default}'")`. The values were constants, but the helper now passes the plain string, which SQLAlchemy quotes itself. The DDL is identical, and the migration model-drift, product DB and product API tests passed again (38 of 38).
- **Still open for the owner:** D-004, Q-039, Q-040 (a runtime dependency: creating products stays off until the consent policy is published), Q-042, the rest of Q-024 (the `uploads.rules` values, and whether executables may ever be sold), Q-043 and Q-044.

---

## Phase 5 — Listings, pricing, discovery and resale capacity ✅
**Goal:** the rights gate, price rules, both capacity models, the one-copy listing lifecycle and discovery.
**Prerequisites:** P4 ✅ (merged).
- ✅ Decided by the owner on 2026-09-27 (**D-049**):
  - C-011: ORIGINAL and RESALE listings both use the capacity ceiling;
  - Q-016: one copy per listing, locked atomically on Buy;
  - C-006: a listing discovery endpoint with the PDF price bands and server-side price sorting (supersedes D-016);
  - C-012: D-015's reserve → consume → release lifecycle, plus the buyer lock;
  - a service-layer staff approval use case, with no admin API before P10;
  - per-listing moderation (ORIGINAL needs moderation eligibility; RESALE of an authorized product does not);
  - the licence tables move into P5; licence instances and capacity lots are created only in P6;
  - payment destinations stay in P6;
  - P8 controls are recorded as `PENDING_CONTROL`, never as passed;
  - C-002: the bands ₹100–₹500, ₹500–₹1,999, ₹2,000–₹10,000 (discovery only);
  - Q-018: listing price ₹101 minimum, ₹10,000 maximum;
  - the capacity-lot eligibility contract.
  - ✅ C-001 was resolved in P2 (D-040): tests use formula values.
- ✅ Decided by the owner with the P5 go-ahead on 2026-09-27 (**D-051**):
  - Q-043: only `PERSONAL_NO_RESALE` and `PERSONAL_RESALE` in V1 (D-050 approved in part);
  - Q-045: POOLED is the intended V1 model, for ORIGINAL and RESALE listings; zero capacity means no sellable listing; the §12 legal gate stays;
  - Q-046: a pending required control is fail closed: not published, not discoverable.
- ✅ Resolved from the PDF and the owner's rules while building P5 (**D-052**): Q-047 (the buyer hold across P5/P6) and Q-048 (discovery and edit details).
- 🟡 Still open, not blocking: Q-049 (may accepted `LICENSED_RESALE` provenance be listed as ORIGINAL? P5 implements the stricter owner rule A); the rest of Q-018 (the large-value-listing step-up threshold: P5 applies no step-up to listings and picks no value).
- 🟡 Runtime only: Q-040 (the consent policy, so `can_sell`), the rest of Q-024 (SOFTWARE representations).

**Scope**
- Tables:
  - `listings` (one copy each), `listing_status_events`, `listing_control_results`;
  - `resale_capacity_lots`, `resale_capacity_reservations` (+ events), `resale_capacity_consumptions`, `resale_capacity_adjustments`;
  - moved in from P6 (D-049 item 7): `licenses`, `license_status_events`, `licence_transfer_events`. They are the read model for the RESALE gate; **P5 writes no licence rows**.
- Versioned policies, seeded with owner-approved values and failing closed: `listing.price_rules` V1 (₹101 minimum, ₹10,000 maximum), `discovery.price_bands` V1 (exactly the three PDF bands) and `licence.types` V1 (the two `PERSONAL_*` codes, D-051).
- Endpoints:
  - `POST /v1/listings`, `GET /v1/listings/my`, `GET /v1/listings/{id}`, `PATCH /v1/listings/{id}` (display metadata; the price only in `DRAFT`), `POST /v1/listings/{id}/publish`, `POST /v1/listings/{id}/cancel`, `POST /v1/listings/resale-preview` (the maximum allowed price, D-052), and the `PRICE_LIMIT_EXCEEDED` and `PRICE_BELOW_MINIMUM` errors (§76);
  - discovery: `GET /v1/listings` with a `price_band` filter and `price_asc`/`price_desc` sorting, server-side (D-052).
- The listing state machine of DATABASE_MODEL §5: publishing reserves capacity; the listing-side atomic hold, release and sold transitions for Buy, with race tests at the service layer (P6's order creation calls the hold, D-052).
- The 7-condition resale permission check (§6) and the rights gate (§28), using implemented controls; P8 controls recorded as `PENDING_CONTROL` (D-049 item 9).
- The effective maximum price = the lower of the policy maximum and the available capacity (D-049 item 12). Client-supplied maximums are ignored.
- ITEM_BOUND and POOLED models behind configuration, with deterministic FIFO (§12). The capacity-lot eligibility rule (D-049 item 13), implemented and tested for P6 to apply.
- A service-layer staff approval use case (product moderation and rights acceptance), with internal staff authorization and no endpoint (D-049 item 5).
- **Not in P5:**
  - multi-copy listings;
  - free-text search;
  - `POST /v1/orders` and payment instructions (P6);
  - payment destinations (P6);
  - licence issuance and capacity-lot creation (P6 finalization);
  - admin moderation API and UI (P10);
  - P8 behaviour, fraud and copyright engines.

**Verification**
- Worked examples from §12/§78 reproduced with formula-corrected values.
- Concurrent listings cannot over-reserve capacity (race test).
- Concurrent Buy locks on one listing: exactly one wins (race test); a cancelled order makes the listing available again; a sale makes it unavailable permanently.
- The pooled model is inert when the flag is false. The item-bound model is enforced.
- The client-supplied max price is ignored (a test sends a forged value). ₹100 is rejected and ₹101 accepted; ₹10,000 is accepted and ₹10,000.01 rejected; above the available capacity is rejected with `max_allowed`.
- Discovery returns only available listings, filters by band and sorts by price on the server, and reflects a lock or sale on the next refresh.
- A RESALE metadata update can never change the product version, file or source licence.
- A `PENDING_CONTROL` check is never treated as passed: the listing stays in `PENDING_CONTROLS`, is not discoverable and cannot be published by any role (D-051 item 3).
- The capacity-lot eligibility rule accepts only COMPLETED + active licence + resale permission + no disqualifying restriction.
- The staff approval use case refuses consumers and staff without the moderation role; no new endpoint exists for it.
- P5 code creates no licence and no capacity lot (tests seed them through the test harness).

### P5 status (2026-09-27): COMPLETE and merged into `develop` (PR #3, commits `f9df0e7` and `f0aa3b0`, merge commit `a56a3b0`; CI green on the PR and on the merge commit)
- **Built:**
  - migration `0007_listings_and_capacity`: the licence read model (3 tables), listings with status events and control results, the append-only capacity ledger (lots, reservations and their closures, consumptions, adjustments) with the derived `resale_capacity_lot_balances` view, two guard triggers, the control functions, column grants and the three seeded policies;
  - `strading.listings` (policies, capacity, controls, service, lifecycle, staff, views) and `strading.auth.staff`;
  - the endpoints above; the P6 interfaces (hold, release, expiry, sale completion, lot issuance), the P8 interface (control results) and the P10 staff use cases (moderation decision, listing freeze), with no endpoints.
  - Engineering details are in D-052.
- **Verified by tests** (unit, PostgreSQL integration, concurrency and one P4 → P5 end-to-end test through the real media pipeline): every P5 verification item above, including the formula-based and the PDF-table worked examples, concurrent publications stopping exactly at capacity, exactly one of many concurrent buyers holding a listing, stale holds, cancel and expiry, the capacity-lot eligibility contract, the pooled flag gate, PENDING_CONTROL never published, and discovery excluding every unavailable listing. Full results are in the P5 report.
- **Owner clarifications during P5:** rate results round down to the paisa (D-053); capacity deficits carry forward, admin credits are consumable, over-committed sales complete with the extra deducted automatically as a flagged deficit, and seller overpayments are deducted once per order through a P6 interface (D-054).
- **Not in P5 (by decision):** orders and payment instructions, payment destinations, verification and finalization (P6); purchase-derived licences and capacity lots (P6); P8 behaviour, fraud and copyright engines; the admin API (P10); free-text search; multi-copy listings.
- **Still open for the owner:** Q-049; the rest of Q-018 (the large-value-listing step-up threshold); Q-040 (runtime); the rest of Q-024; D-004, Q-039, Q-042, Q-044.

---

## Phase 6 — Orders, manual payment, evidence, verification and purchase finalization ✅
**Goal:** the core money path, done exactly as the PDF requires.
**Prerequisites:** P5. ✅ C-009 resolved by D-055 (order state machine) and Q-005 by D-056 (timers; 29-minute order lock), Q-017 by D-057 (no platform fee in V1), Q-029 by D-058 (V1 verification is manual staff review only), Q-036 by D-059 (never complete without seller evidence), owner 2026-09-27. Then, with the P6 go-ahead (owner, 2026-09-27): D-060 (automatic evidence matching, an owner exception to PDF §1/§15/§91, superseding D-058 items a–c), D-061 (C-015: the provisional settlement record), D-062 (Q-003 (seller ₹5(as balance) trigger as per the master pdf): a `SELLER_EVIDENCE_REWARD` of 5 points at `COMPLETED`; Q-012: no destination approval system; Q-013: 3 distinct buyers within 1 hour pause a destination; Q-038: FINANCE/ADMIN/SUPER_ADMIN; Q-006 a: floor 4). C-004/D-030 is deferred to P10 (P6 only reads reward overrides). 🟢 Q-001 is noted but does not block the backend.
**Scope**
- `payout_destinations` (up to 5 per seller, encrypted bank data), `manual_payment_instructions` (frozen snapshot per order), `orders`, `order_status_history`, `order_cancellations`, `payment_evidence_submissions`, `evidence_files`, `transaction_verification_records`, `payment_verification_events`, `payment_review_cases`, `reward_configs`, `reward_overrides`, `reward_ledger`, `seller_entitlements` (+ events), `owned_items`. The `licenses` and `licence_transfer_events` tables are built in P5 (D-049 item 7); **P6 creates the purchase-derived licence instances and transfers** in finalization, and creates capacity lots only under the D-049 item 13 eligibility contract. P6 also wires `POST /v1/orders` to the P5 listing hold (D-052), adds payment destinations to listings (D-049 item 8), and calls `deduct_seller_overpayment` whenever verification establishes that the seller received more than the order amount (D-054).
- `POST /v1/orders` (lock, snapshots, idempotent), `GET /v1/orders`, `GET /v1/orders/{id}`, buyer/seller evidence endpoints, `GET /verification-status`, `/verification/request`, `/cancel` (the 4-per-hour rule), `/v1/transaction-verification/{order_id}` run/get, `/v1/payment-review-cases/{id}/additional-evidence`.
- `TransactionVerificationService` + `ManualReviewAdapter` (D-017, D-058), UTR uniqueness and evidence-reuse signals (D-018).
- **The finalization transaction (§56).** It is called only by (a) an authorized staff approval use case, exposed in P10 and tested here via the service layer, or (b) a future authorized reconciliation adapter returning VERIFIED. There is none in V1.
- Provisional settlement record created at order creation (D-036). Reward rows are written only in finalization (D-037).
- The `PaymentProvider`, `PayoutProvider` and `BillingRouter` interfaces as **empty abstractions with feature flags off** (§87, §88, §90).

**Verification (must all pass)**
- No licence, owned item, reward, capacity lot, commission or completed settlement exists for any order that is not COMPLETED. This is a property test over random state sequences.
- A double-submitted evidence or approval request creates exactly one set of records (idempotency + race tests).
- Two buyers pressing BUY at once: exactly one order is locked.
- A seller changing their destination does not change the snapshot on a running order.
- A forged client `verified=true`, status, price or reward is ignored.
- IDOR: a buyer cannot read the seller's other destinations or another user's orders. A seller sees only the instruction for their own order.
- Cancellation #5 within one hour is rejected.

### P6 status (2026-09-29): COMPLETE and merged into `develop` (`feature/p6-orders-payment-verification`, commits `3a8cd56` and `05a80b1`, merge commit `db1db73`; CI green on the feature branch)
- **Built:**
  - migration `0008_orders_payments` (tables, guards, grants and seeded policies in DATABASE_MODEL §7–§8);
  - `strading.orders` (policies, state, transitions, rewards, service, evidence, views);
  - `strading.payments`: the vault, destinations, matching, fraud signals, verification, review, finalization, behaviour, jobs and providers;
  - the evidence OCR and integrity analysis in the media-processor;
  - the `order-jobs` worker;
  - the endpoints in API_CONTRACT §6–§7.
- **Engineering details** are in D-063. Differences from the scope list above, by owner decision or D-063:
  - reward configuration is the versioned `rewards.config` policy, not a `reward_configs` table;
  - the seller entitlement is `ledger.settlements` (D-061);
  - there are no destination approvals (D-062);
  - verification is automatic matching with staff review only on problems (D-060, superseding the manual-only D-058 items a–c);
  - `/v1/transaction-verification/{id}/run` and `GET /v1/listings/{id}/payment-instruction` are not built.
- **Verified by tests** (unit, PostgreSQL integration, concurrency, a property test over random action sequences, and the evidence pipeline with the real media-processor): every verification item above, plus the D-055 to D-062 rules. Full results are in the P6 report.
- **Not in P6 (by decision):**
  - referral commission (P7);
  - behaviour accounts, recovery points, false-UTR penalties and the full fraud engine (P8);
  - refunds (P9);
  - admin endpoints (P10);
  - the Flutter app (P11);
  - Cloud Tasks and KMS envelope encryption (P12).
- **Owner decisions after verification (2026-09-28, D-064):** Q-003 and Q-012 confirmed (Q-012 adds: no deletion of a destination an open order depends on); C-004 resolved in part (SUPER_ADMIN override, delegable to ADMIN); Q-038 escalation through the SUPER_ADMIN queue; the Q-018 owner values.
- **P6 review (2026-09-28, D-065):**
  - resale capacity = purchase lot + confirmed commission + ₹5 sale rewards; the ₹5 credit is written at finalization, and the commission credit interface is ready for P7 (Q-050 and Q-008 resolved; no checkout credit);
  - reward overrides target one product or listing only;
  - `uploads.rules` v1 (engineering defaults and owner values), `listing.step_up` and `previews.rules` are seeded;
  - codecs are probed for video;
  - Q-049, Q-040, Q-024, D-004, Q-039, Q-042 and Q-044 are resolved;
  - an over- or underpayment is never added or deducted automatically; staff approval of an overpayment records the excess only (D-066, owner);
  - a mismatch is held in `VERIFYING` with no automatic staff case; review opens only on a party's help request or staff acting on a customer's request (D-068, Q-051);
  - the strict V1 upload allowlist with extension checks and SVG validation (D-067); orders record `consent_policy_version` (Q-040 in-flight rule); reserved usernames are enforced at sign-up (Q-039 implemented).
- **Fixes made in the review:**
  - the destination removal check with its race tests (D-064 item 9a);
  - the listing step-up with boundary tests (9e);
  - the published evidence values (9f);
  - H.264/AAC probing (9g).
- **Follow-ups assigned to later phases (not P6):**
  - the review assignment check and override delegation (P10; D-064 items 9b and 9c);
  - the commission capacity credit call (P7);
  - restriction handling for open orders (P8);
  - page, clip and teaser previews within `previews.rules` (later P4 work);
  - multi-asset COURSE bundles (a multi-file product version; owner decision required, D-067);
  - any format beyond the V1 allowlist (owner approval required, D-067);
  - KMS phone-key custody (P12, Q-042).
- **Still open for the owner:**
  - the rest of C-004 (a hard ceiling for raising a rate above the maximum; the second approval is removed by D-080; P10) *(resolved by D-085)*;
  - Q-006 (b)–(d) (P8);
  - Q-019 (P7) — *resolved 2026-09-29 by D-069; Q-052, opened by D-070, resolved by D-073*;
  - the consent document texts and versions (legal content, published before launch; Phase 14);
  - the 🟢 items in ASSUMPTIONS.

---

## Phase 7 — Post-purchase: Owned Things delivery, licences, referrals and commissions ✅
**Goal:** protected content access and one-level referral economics.
**Prerequisites:** P6. ✅ **Q-008** resolved (D-065 item 1): a `CONFIRMED` commission calls `capacity.credit_capacity(source="REFERRAL_COMMISSION")` and a reversal after confirmation calls `reverse_capacity_credit`, both already built and tested in P6; a cancelled commission is never credited. ✅ **Q-019** resolved (D-069): no manual code field; attribution only from a referrer's deep link, explicitly confirmed by the user, recorded at account creation; Level B masked, no amounts. ✅ **D-019** approved (D-071): online authorization only, no offline viewing, no device binding. ✅ **D-024** approved (D-069 item 6). ✅ **C-014** confirmed (D-072). ✅ The licence certificate content is set (D-072). ✅ **Q-052** resolved (D-073): the first-1000 bonus slot is taken when a new account completes registration (OTP, mandatory terms, registration transaction); freezes lock it, a permanent ban revokes it. ✅ The commission confirmation delay is 7 days after `COMPLETED` (owner, D-064 item 6, versioned policy, stored on each commission) *(superseded by D-080 item 5: credited immediately)*. ✅ No reward-credit payment exists (D-065 item 1), so the commission base is the completed purchase value minus the other §20 exclusions. ✅ Q-023 resolved (D-071): V1 has no offline viewing.
**Scope**
- `POST /v1/owned-items/{id}/open-session`, `/sync-access`, `GET /v1/owned-items`, `owned_item_access_events`, `local_content_cache_metadata` (metadata only). Short-lived content sessions bound to the user and backend session (no device binding) and wrapped keys; no offline access (D-071). Watermarking stays deferred (D-048).
- `GET /v1/licenses`, `/{id}`, `/{id}/certificate` (certificates worker; the PDF with the D-072 fields, regenerated on status changes, served through a short-lived grant, never a bucket URL), `POST /v1/licenses/{id}/transfer/resale` (internal, invoked by finalization).
- `referrals` (immutable, `sequence_no`, D-024), referral codes and links, `referral_commissions` + status events + reversals (§19–§21). Level A/B read APIs (Level A: username, eligible-transaction count and own commission; Level B: masked usernames and counts only; never phone numbers). `GET /v1/team`.
- Referral attribution (D-069): `POST /v1/auth/referral-preview` and the confirmed `referral` field of `POST /v1/auth/register`, recorded in the account-creation transaction; no manual code entry. The accountability data (serials, permanent history) is kept for P8.
- The first-1000 promotional bonus (D-070, D-073, D-075): the grant in the transaction where a newly registered account accepts its last mandatory terms document (no worker), the atomic `remaining_slots` counter, the `PROMOTIONAL_BONUS` capacity credit, append-only grant events, and the lock, unlock and revoke service interfaces (called from account-status changes in P8 and P10); the service-layer remaining count for the admin dashboard (P10).
- `GET /v1/rewards/summary|history`, balance-history aggregation with the five separate categories (§31). "Total Reward Earned Today" and "Total Reward" show purchase rewards and confirmed commission separately (D-072); the ₹5 and the promotional bonus are their own history lines.

**Verification**
- Revoked licence → `open-session` is denied and sync marks the item revoked.
- Content session tokens expire and cannot be used by another user or device.
- No Level-B commission can ever be produced (tests over deep referral trees).
- Self-referral and a second referrer are rejected at the DB level.
- Commission reversal creates new rows. The original row is unchanged.
- An attribution without explicit confirmation, or for an existing account, is never recorded; a blocked code at registration leaves the ticket usable.
- Level-B responses never contain a phone number, an amount or a commission.
- The certificate is refused to anyone but the grantee, has no permanent URL, and shows the current licence status.
- Promotion (D-073):
  - concurrent completions at the last slots never grant more than 1000, or twice to one user;
  - amounts stay within ₹300–₹500;
  - no slot for a duplicate phone, a failed or rolled-back registration, or an account that has not accepted every mandatory document;
  - a lock and an unlock net to zero, a repeated delivery changes nothing, and nothing follows a revocation;
  - the grant row is never updated or deleted.

### P7 status (2026-09-29): COMPLETE and merged into `develop` (`feature/p7-referrals-owned-things`, commits `9d6a6a6` and `f83f37d`, merge commit `1c0d969`; CI green on the feature branch)
Built to D-069 to D-073 and D-075, with the engineering specifics in D-074.
- **Migration `0009_referrals_promotions_access`** (reversible): referral codes, attribution offers and referrals; immutable commissions with append-only status events; the first-1000 campaign, eligibility, grants and grant events; content sessions, access events and certificate grants. Database guards, grants and seeds as listed in D-074.
- **APIs:**
  - `POST /v1/auth/referral-preview`, and `referral_confirmation` on `POST /v1/auth/register`;
  - `GET /v1/referral/code|dashboard|level-a|level-b|commission-history` and `GET /v1/team`;
  - `GET /v1/owned-items`, `GET /v1/owned-items/{license_id}`, `POST …/open-session`, `POST …/sync-access` and `GET /v1/content-sessions/{id}/files/{index}`;
  - `GET /v1/licenses`, `GET /v1/licenses/{id}`, `GET …/certificate` and `GET /v1/certificate-grants/{id}/document`;
  - `GET /v1/rewards/summary`, `GET /v1/rewards/history` and `GET /v1/balance-history`.
- **Worker:** the order-jobs pass also confirms due commissions. The first-1000 bonus has **no** worker: it is claimed in the consent transaction that accepts the final terms document, through the `SECURITY DEFINER` function `ledger.claim_first_1000_bonus` (owner correction, D-075). The account status is not an eligibility condition; an already restricted account's grant starts `LOCKED` (or `REVOKED` for a permanent restriction) in the same transaction.
- **Finalization:** records `platform_terms_version` and `licence_version` on new licences, and the pending commission.
- **Hooks for P8 and P10 (service layer only, no endpoints):**
  - `referrals.accountability.direct_referrals`, `referrer_of` and `set_code_status`;
  - `referrals.commissions.cancel_or_reverse_for_order`;
  - `promotions.first_1000.apply_account_status`, `lock_bonus`, `unlock_bonus`, `revoke_bonus` and `campaign_status` (the claim itself is `claim_on_terms_completed`, called by `/v1/consents`).
- **Not built, by decision:** `/v1/earnings/summary` (covered by `/v1/rewards/summary`), `local_content_cache_metadata` (no device state), the certificates worker and bucket (rendered on request), any offline access, any referral write endpoint, and any licence-transfer endpoint.
- **Tests added:** 29 unit test cases (`test_p7_units.py`) and 39 PostgreSQL integration tests: attribution 9, commissions 9, promotion 11, Owned Things 8, licences and rewards 2. They include the race tests (concurrent sign-ups under one referrer, concurrent commission confirmations, concurrent grants at the last slots) and the 1,000-grant ceiling.
- **Existing tests adjusted for P7:**
  - capacity credits now reference real confirmed commissions (a new guard requires them);
  - the test template starts with the promotion closed so the random bonus never changes other tests' figures, and the promotion tests reopen it;
  - the seed audit counts (22, in the permissions and audit-chain tests) and the public-route list include P7;
  - the OpenAPI test lists the P7 paths and forbids transfer, withdrawal, wallet, download, share, export and offline endpoints.
- **Still open, not blocking:**
  - the rest of C-007 (P8);
  - Q-053 (the bonus on account deletion);
  - the referral App Link domain (before P11);
  - non-WinAnsi characters print as `?` on certificates;
  - Owned Things content in the cloud needs the P12 service identity;
  - legal review of the promotion (Q-002 d).

---

## Phase 8 — Behaviour system, timers, referral accountability and fraud engine ✅
**Goal:** the parallel control systems.
**Prerequisites:** P7. C-007, Q-006, Q-007 and Q-011 were resolved by the owner at the P8 go-ahead (D-076); Q-013 by D-062.
**Carried-in follow-ups (D-045, D-046):**
- `core.user_status_events`, built before any status change;
- `POST /v1/products/{id}/report` and the `content_reports` table it writes, moved here from P9 by the owner (D-048). A report creates a review case only;
- B4, the blocked-phone pre-check;
- B5, suspicious-session invalidation: integrity failure, impossible travel or ASN change, and phone-change session revocation;
- behaviour restrictions feeding `restricted_capabilities`;
- every account-status change calls the P7 promotional-bonus lock, unlock and revoke interfaces (D-073);
- a behaviour account created at sign-up;
- the cleanup job for expired challenges and tokens (or P12).
**Scope**
- `behaviour_accounts`, `behaviour_events` (tenths, D-007), `behaviour_penalty_cases`, `buyer_false_utr_incidents`, `referral_accountability_cases`, `admin_intervention_cases`.
- Cloud Tasks-style timer abstraction with a local implementation, plus a sweeper (D-014): 12 h freeze and −2, 48 h −2, each further 24 h −2; a case at ≤ 4 points.
- Recovery events (+0.1) per the confirmed triggers.
- Fraud signals and cases (§40–§43, §75): self-trade related-account signals, circular-trade graph checks (A↔B repeats, A→B→C→A), referral-farming signals, price anomaly bands (LOW/MEDIUM/HIGH), velocity rules (sales velocity itself excluded per §75).
- `GET /v1/behaviour/summary|history`.

**Verification**
- Timer idempotency: duplicate or late task deliveries never double-deduct.
- Point arithmetic is exact in tenths, with bounds per the Q-006 answers.
- The referral threshold triggers on any 10 (non-chronological), plus the confirmed "first N / consecutive N" rules.
- Restoring a referred account does not delete history.
- No automatic punishment comes from a single heuristic. Signals create cases only.


### P8 status (2026-09-29): COMPLETE and merged into `develop` (`feature/p8-behaviour-fraud`, commit `44d7a09`, merge commit `c99f76b`; CI green on the feature branch)
Built to the owner's D-076, with the engineering specifics in D-077.
- **Migration `0010_behaviour_fraud_controls`** (reversible): status history and the trusted status function, restrictions, behaviour accounts, help requests, referral-accountability cases and items, false-UTR incidents, the account penalty ledger, risk review cases, listing risk assessments, product reports, session security events, blocked phones; one active session per account; the retired `PERMANENTLY_RESTRICTED`.
- **APIs:** `GET /v1/behaviour/summary`, `GET /v1/behaviour/history`, `POST /v1/behaviour/help-request`, `POST /v1/products/{id}/report`; `/v1/me` gains `behaviour_points_display`; orders show the buyer's `outstanding_penalty`; refresh and step-up revoke on a failed integrity verdict.
- **Worker:** the order-jobs pass also runs the listing checks; the seller timers restrict at the 4.0 floor; commission confirmation waits while the referrer is under a HIGH-risk review.
- **Finalization:** +0.1 behaviour recovery for the buyer and the seller.
- **Service-layer staff use cases (no endpoints until P10):** `behaviour.staff.restore_points` and `keep_restricted`; `referrals.accountability.decide_case`; `penalties.false_utr.mark_false_utr`, `apply_penalty`, `decide_no_penalty`, `record_settlement`, `reverse_penalty`; `fraud.listing_checks.decide_listing_review`; `reports.staff.escalate` and `close`; `accounts.phones.block_phone` and `lift_phone_block`; `accounts.status.change_status`, `restrict`, `lift`.
- **Resolved during P8:** Q-054 (owner: no penalty formula; the admin enters the exact amount on the penalty case).
- **Still open:** Q-055 (the IP-location/ASN source, P12), Q-056 (report files and review signals, P9).

---

## Phase 9 — Support, reports, reviews, notifications, refunds and disputes ✅
**Prerequisites:** P8. Q-014 (refund semantics), C-005/D-010 (message revisions) and C-010/D-026 (channels) were resolved by the owner at the P9 go-ahead (D-078).
**Scope**
- `support_tickets`, `support_messages` (+ revisions), `content_reports` follow-up (the table and `POST /v1/products/{id}/report` are built in P8, D-048; P9 adds the report status in the message box), `reviews` (eligibility and anti-manipulation), `notifications` inbox, FCM notifier (emulated or logged locally), `refunds`, `pricing_disputes`, `adjustments` (+ approvals).
- Refund and dispute use cases produce reversal and adjustment entries only (§38, §64).

**Verification**
- A complaint never changes any balance automatically (§11).
- Reviews need a completed purchase. A seller cannot review their own product.
- Notification text contains no sensitive details (a test inspects payloads).
- Refunds reverse reward, commission and capacity through new entries, and history is intact.

### P9 status (2026-10-04): COMPLETE and merged into `develop` (`feature/p9-support-refunds-notifications`, commits `1d23f44` and `dc0aa32`, merge commits `c629f1f` and `b030a31`; CI green on `b030a31`) with the owner's final P9 rules
Built to the owner's D-078 and D-080, with the engineering specifics in D-079 and D-081.
- **Migrations:** `0011_support_refunds_notices` (reversible): support tickets, messages, reply revisions and attachments; notifications, push deliveries, the projection watermark, targeted alerts and revisions, broadcasts and recipients; refund cases and events, seller holds, refund evidence, the seller refund-obligation ledger, adjustments; product reviews and moderation events. Seeds `uploads.rules` v2. `0012_final_p9_rules` (reversible): commission guards without the delay and `referrals.commission` v2; referral milestones and claims with the trusted claim function and the `REFERRAL_MILESTONE` capacity source; the OCR fields; the review cases' paid amount and shortfall.
- **APIs:** `POST/GET /v1/support/tickets`, `GET /v1/support/tickets/{id}`, `POST /v1/support/tickets/{id}/messages`, `POST /v1/support/attachment-uploads`, `GET /v1/notifications`, `POST /v1/notifications/{id}/read`, `GET /v1/refunds`, `GET /v1/refunds/{id}`, `POST /v1/refunds/{id}/evidence-uploads`, `POST /v1/refunds/{id}/evidence`, `GET/POST /v1/products/{id}/reviews`, `GET /v1/referral/milestones`, `POST /v1/referral/milestones/{code}/claim`; `POST /v1/products/{id}/report` accepts attachments; the order view shows an underpayment's shortfall.
- **Worker:** the order-jobs pass projects the Message Box and delivers pushes (logged locally; FCM in P11/P12); it no longer confirms commissions.
- **Owner's final rules (D-080):** SUPER_ADMIN is the only active staff role and ADMIN has no permission yet; no second-approval threshold anywhere; payment evidence read from many UPI and bank apps (date, time, payer, payee, UPI/bank identifiers, status) and compared with the other screenshot and the frozen instruction, failing safe to review; the 0.5 % commission credited when the purchase completes; over- and underpayment freeze the seller-side settlement and open review automatically (an underpayment fails until the remainder is verified); three referral milestone boxes in My Tab.
- **Integrations:** the P6 payment help request and the P8 case help request open linked tickets; report case closure announces the outcome; purchase-reward totals count refund reversals.
- **Service-layer staff use cases (no endpoints until P10):** `support.staff`, `notifications.staff`, `refunds.staff`, `adjustments.capacity`, `reviews.staff`, and every earlier staff use case, all SUPER_ADMIN only.
- **Secret SUPER_ADMIN capacity override (D-080 item 3, Q-058 resolved):** hidden from users, ADMIN, histories and reports, with no ordinary ledger entry; one tamper-evident security record per override in its own hash chain, SUPER_ADMIN only; no delete path (Q-059 resolved by D-083 item 2).
- **Owner clarification after the merge (2026-10-04, D-084; branch `feature/p9-private-override`):** two capacity mechanisms. Method 1 (recorded adjustment) appears one row per adjustment in the admin history and the user's new **Balance Record** (`GET /v1/balance-record`: Income/Expense tabs, chips, signed amounts, exact times, remaining selling capacity; recorded events only). Method 2 (private override) is delta only, never in any history, with hide/unhide and revoke/reinstate recorded in their own hash chain (migration `0013_private_override_actions`).
- **Not built:** device push-token registration and the FCM sender (P11/P12); admin endpoints (P10); account deletion (Q-022, Q-053).
- **Corrections during verification (2026-10-04):** the evidence-pipeline test's synthetic screenshots now show the seller's UPI ID and a time after the order (with real Tesseract in CI the D-080 item 4 checks correctly held the old fixture; commit `dc0aa32`); the P9 audit-seed count in `test_permissions`; the P6 under/overpayment test uses a fresh UTR per order (a reused UTR correctly holds the order); the open-ticket partial index predicate is a literal (SAST); the "UPI Ref No" OCR label no longer leaks into the reference.
- **Still open:** Q-055 (P12), Q-057 (a seller's refund obligation at purchase time), Q-059 and C-004 were resolved at the P10 prerequisite audit (D-083, D-085).

---

## Phase 10 — Admin API and Admin Web ✅
**Prerequisites:** P9 ✅ (merged, CI green). ✅ Q-020 resolved by D-082 (Super Admin identity: password, Firebase phone OTP, Google OIDC with the primary of two trusted Gmail accounts, authenticator app; recovery with phone and both Gmail accounts, 24-hour wait). ✅ Q-021 and Q-059 resolved by D-083; ✅ C-004 resolved by D-085 (an override never exceeds the global maximum; SUPER_ADMIN may change the global reward rate as a versioned policy). ✅ Owner values: web session 15 minutes idle and 8 hours absolute, Android admin app up to 12 hours (D-064 item 6, D-083 item 3); SUPER_ADMIN is the only active staff role and there is no second approval (D-080 items 1 and 2).
**Owner decisions to build here:** the SUPER_ADMIN payment-review queue (SUPER_ADMIN decides every case, D-080 item 1; assignment returns only if the owner delegates review to ADMIN); the reward-rate override for one product or listing, never above the global maximum (D-064 item 3, D-065 item 2, D-085), and the SUPER_ADMIN global reward-rate change as a new versioned policy with an effective time (D-085), with the delegation record but no delegation granted; ADMIN invitation, approval and suspension with zero permissions (D-083 item 1); the Super Admin panel's **Normal Balance/Capacity Adjustments** and separate **Private Balance Overrides** sections on the D-084 service layer (signed delta, hide/unhide, revoke/reinstate; D-083 item 2); the Super Admin authentication and recovery of D-082; admin sessions ready for the separate Android Super Admin app (D-083 items 3 and 4); configuration per D-083 item 6; the `uploads.rules` publish flow, if the evidence values were not seeded earlier (D-064 item 7).
**Scope**
- `admin_users`, `admin_roles` (`SUPER_ADMIN`, `ADMIN`), `admin_invitations`, `admin_mfa_factors`, `admin_sessions`, `admin_actions`, and the record of the permissions the owner later delegates to ADMIN.
- Bootstrap (one-time token), the D-082 factors and recovery, invitations, step-up, remote config/feature flags (D-032 as reconciled by D-083 item 6). No second-admin approval (D-080 item 2).
- All `/v1/admin/*` endpoints (§59) plus the proposed action endpoints (see API_CONTRACT.md).
- Admin web (D-013): queues for verification, moderation, reports, cases and support; per-user ledger views (A-002); the audit viewer; system health.

**Verification**
- A consumer token is rejected on admin-api.
- SUPER_ADMIN reaches every staff endpoint; an ADMIN reaches none until a permission is delegated (a test per endpoint).
- Bootstrap can run only once. Replaying or re-using the token fails.
- XSS/CSRF test suite passes. The CSP is enforced.

### P10 status (2026-10-05): COMPLETE and merged into `develop` (`feature/p10-admin-api-web` from `develop` at `5339f70`, commits `b3532b1`, `d2b070d` and `b792cdc`, PR #6, merge commit `62d193a`; CI green on the PR and on `develop`)
Built to the owner's P10 instruction and decisions D-080, D-082 to D-086, with the engineering specifics in **D-087**.
- **Migration `0014_staff_identity`** (reversible): the `strading_staff` role; `core.admin_users`, `admin_user_events`, `admin_totp_factors`, `admin_sessions`, `admin_auth_flows`, `admin_bootstrap_tokens`, `admin_invitations`, `admin_recovery_requests`, `admin_security_alerts`, `admin_capability_grants`; `audit.adjustment_visibility_events` (D-039); `core.reward_overrides.public_id` and the override ceiling trigger (D-085).
- **admin-api** (`strading.admin_api`): 129 operations under `/v1/admin` (contract `backend/openapi/admin-api-v1.json`): the bootstrap, sign-in, step-up, logout, password, sessions, recovery and invitation flows; staff management; users (summary, Balance Record view, freezes and blocks, phone blocks, rename, audited phone reveal); orders, payments, payment evidence (signed views), the review queue and decisions, cancellation, open-review, the verification re-run, false UTR; refunds, pricing disputes and obligations; moderation, listings, reports, reviews, fraud signals and risk reviews; behaviour, intervention cases, referral accountability and penalties; Method 1 adjustments with hide/unhide and the Private Balance Overrides section (Method 2); rewards, commissions, the global reward policy and overrides; Customer Care, alerts and broadcasts; licences and Owned Things; audit and its verification; configuration and feature flags; dashboard and system health.
- **Staff identity and security** (`strading.staff`): Argon2id passwords; the D-082 factors in order through single-use flows; RFC 6238 authenticator; cookie sessions with 15 minutes idle and 8 hours absolute; CSRF tokens and an origin check; step-up (password + authenticator); recovery with phone and both Gmail accounts, a 24-hour wait and alerts per channel; invitations and approval with zero permissions; central capabilities with nothing delegable; consumer tokens refused.
- **Admin web** (`admin-web/`, React + TypeScript + Vite): sign-in, bootstrap, invitation and recovery flows (Firebase phone OTP and Google sign-in); dashboard; payment reviews; orders; refunds and disputes; moderation, reports, reviews, fraud; behaviour; referral accountability; Customer Care; the Message Box; users and per-user ledgers with the Balance Record; balance and capacity (Method 1 and Method 2 as separate sections); reward configuration; staff; audit; configuration; system health; the account page. Served by admin-api with a strict CSP.
- **Corrections:** Method 1 before/after values and `SET_TO_TARGET` now use the recorded capacity, so a private override never shows in ordinary history (D-084 consistency, D-087 item 17); the order snapshot is capped by the global reward policy in force (D-085).
- **Tooling:** `strading.tools.admin_bootstrap_token` (local/test/dev; Secret Manager in P12), the staff key in `local_keys`, the staff login in `local_db_users`, the Compose `admin-api` service, both OpenAPI contracts in `export_openapi`, and the `admin-web` CI job.
- **Not built (later phases or open):** the Android Super Admin app and its rotating session (Phase 11A, Q-060); IAP verification and the Secret Manager bootstrap delivery (P12); delivery of security alerts to the phone and Gmail (Q-062); the §39 public UI configuration keys (Q-063, with P11); FCM (P11/P12).

---

## Phase 11 — Flutter Android app ✅ (closed by the owner, 2026-11-03, D-125)
**P11 closed (owner, 2026-11-03, D-125):** COMPLETE by the owner's decision after the D-124 changes were verified on the phone and every automated check passed (backend 1530 passed / 22 skipped (Windows media-tool skips, covered by CI's Linux job); app `flutter test` 541/541, `flutter analyze` clean; Super Admin 117/117; gitleaks no leaks). Checks from earlier gates that were not re-run are accepted by the owner, not re-verified. Carried into Phases 12–14 (they need cloud, release signing or production services): the release build with R8 and signing (Q-064, D-089), the release-APK string scan, the pinning MITM test, App Links and fresh-install referral (D-6, Q-065), push registration (D-10), the Play Integrity scope (Q-066), session replaced (Q-067), maintenance banners' public keys (Q-063), D-097 automatic approval, and the D-4 display fields still listed above.
It can start in parallel after P3 using a mocked API from the OpenAPI schema, but it is integrated feature by feature as the backend phases complete.
**Prerequisites:** ✅ Q-015 (resolved by D-088). ✅ C-006 (D-049). 🟡 C-002 (the other §25 filters wait for the owner). ✅ C-014 (D-072). ✅ The owner's explicit P11 implementation go-ahead (the foundation, 2026-10-05, D-090); every later feature gate needs, and so far has had, its own go-ahead.
**Visual design (frozen, D-088):** [`docs/design/`](design/) (P11_UI_DECISIONS, P11_UI_DESIGN_SYSTEM, P11_UI_SCREEN_SPEC, P11_UI_STATE_SPEC). UI_SPEC defines behaviour, wording and data.
**Open dependencies (none resolved; details in `docs/design/P11_UI_DECISIONS.md` §3 D). Contract additions need the owner's approval before they are built.**
- *A. Before any Flutter implementation:* ✅ the owner's explicit P11 implementation go-ahead (given for the foundation on 2026-10-05, D-090; each feature gate since has had its own go-ahead).
- *B. Before particular P11 features:*
  - ✅ B6, the per-IP rate limit on `/v1/auth/refresh` (approved, D-046): built on `feature/p11-auth` (owner go-ahead 2026-10-06; D-091) before auth integration.
  - ~~D-1, consent-document text delivery~~: resolved by D-109.
  - ~~D-5, the payment-route conflict between UI_SPEC §6 and D-062~~: resolved by D-110.
  - ~~D-3, the seller-evidence deadline~~: built, D-110.
  - D-4 display fields and `next_action` on order summaries (found in the P11 readiness audit): before the active-order strip, the Sell hub and the affected display elements.
  - ~~The Message Box section filter (C-8)~~: not needed in V1 (C-8 amended, D-102).
  - Q-063, the public UI configuration keys and endpoint: before maintenance and banner integration.
  - D-6, the referral link domain: before verified App Links (which also need the release signing certificate, Q-064).
  - Q-065, fresh-install referral attribution without the Play Install Referrer: before fresh-install referral (the already-installed-app referral flow does not depend on it).
- *C. Before security hardening:* Q-066, which consumer endpoints require a Play Integrity verdict; Q-064 before any production or non-dev integrity work (local and dev use only the existing integrity stub).
- *D. Before release:* the release signing and APK distribution decision (Q-064, D-089) and the owner's authorization to build an APK.
**Carried-in follow-ups:** B6 (listed under B above; built, D-091).
**P11 foundation status (2026-10-05):** implemented on `feature/p11-foundation` (not merged; D-090): the Flutter project (`mobile/`, `com.strading.app`, API 24, no release signing), the Cyprus Clay tokens, clay rules and reusable components, the value-amount components, the shell and routing (5 tabs, Message Box), the API client (envelope, typed failures, idempotent actions, read retries, offline detection, redacted logging), Keystore-backed token storage and session cleanup, the integrity abstraction (local/test/dev stub only), the pinning policy (no pins shipped) and FLAG_SECURE support. `flutter analyze` clean; unit and widget tests pass. Feature work waits for the next explicit gate.
**P11 authentication status (2026-10-06):** implemented on `feature/p11-auth` (from `feature/p11-foundation` at `c5e14d4`; not merged): B6 (D-091) and the consumer sign-in (D-092): splash and session restore, phone, code and username steps through the local Firebase Auth emulator, refresh and sign out, the session-ended, session-unavailable, integrity, terms-gate (D-1 open: nothing can be accepted) and restricted-account states. Session replaced waits for Q-067. Every other feature waits for its own gate.
**P11 authentication device verification (2026-10-07, D-093):** debug APK on an Android 16 phone over USB (`adb reverse`); every sign-in state verified on the device; nine Android/accessibility defects found and fixed with regression tests; no release build, AAB, keystore or production Firebase.
**P11 HOME and BUY on `feature/p11-home-buy` (2026-10-07, D-094; not merged):** HOME (identity, Total Purchase Rewards, Bought/Sold/Listed), BUY discovery (server bands and sort), product detail, reviews, product report and the Buy confirmation entry, which stops before checkout (no order, no route choice: D-5). Waiting on contract fields (D-4): the Bought licence pill and resale badge, the Sold settlement status and the live active-order strip. Report attachments wait for the upload gate; review posting waits for MY (since built as the review composer in TEAM + MY CORE, D-098, which waits on a review-eligibility field).
**P11 HOME and BUY device verification (2026-10-11, D-095):** debug APK on the Android 16 phone; every HOME and BUY state verified on the device; four device defects (F1 reading order, F3 unlabelled overflow, F4 sheets under the tab bar, F5 large-text actions) fixed with regression tests; owner instructions: the report confirmation no longer adds the "not illegal" line, and one's own listing stays visible but can never be bought (already enforced).
**P11 SELL CORE (2026-10-12, D-096, branch `feature/p11-sell`):** Sell hub, the 11-step listing wizard (product, signed upload with server checks, rights declaration and evidence, moderation; then licence and price with the server limit, payment destinations, preview, publish), My products, My listings with edit, publish and cancel, payment destinations (bank, UPI, QR; remove, reactivate) and step-up with the same idempotency key. Seller active orders, resale listings (`resale_eligible`, D-4) and checkout stay in later gates. Owner decision D-097 (automatic approval of new products when the checks pass) is a separate backend step after SELL CORE.
**P11 TEAM + MY CORE (2026-10-12, D-098, branch `feature/p11-team-my-core`):** TEAM (referral code, dashboard, Level A and Level B, commission history, milestones link), MY core (rewards panel, behaviour points with history, rules and help request, promotional bonus line, milestone boxes with claim, Balance Record, purchases, sales, reward and commission histories, sessions, privacy, account settings, Terms and Privacy Policy access (text pending D-1), log out) and the review composer (waiting on a review-eligibility field). Owned Things, Customer Care, refunds, Message Box, Orders and the D-097 backend step stay in later gates.
**P11 G1 Owned Things, secure viewers and certificate (2026-10-13, D-099, branch `feature/p11-owned-things-viewers`):** the Owned Things library under MY and the offline library at start; one hash-verified delivery per item into the encrypted app-private store (AndroidKeyStore-sealed per-item keys, authenticated 256 KiB chunks, `noBackupFilesDir`) confirmed by `POST /v1/owned-items/{id}/delivery-receipt`; offline viewing of delivered items (photo, SVG, PDF with text selection and intercepted links, video and audio through a native ExoPlayer data source that decrypts in memory); the online-only certificate; persistent sign-in (no refresh lifetime by default) with an offline library at start; migration `0015_device_delivery_sessions`; the audited retention pass for server originals (nothing is deleted until a product-ending flow exists, Q-069); the pinned PDFium checksum in the Gradle build. Automated tests pass (Flutter, Kotlin JVM, backend lint and types). **Device check (combined G1–G3, 2026-10-20/21):** an Owned Things crash was found; it is fixed and the corrected build was rechecked on the phone (D-103, with the checks still open; not committed). Open: Q-068 (re-delivery after reinstall or on a new phone), Q-069.
**P11 G2 Customer Care and its floating button (2026-10-20, D-100, branch `feature/p11-customer-care-ui` from G1 `528a011`):** the C-9 extended floating button on MY (collapses on scroll, hidden offline, kept while restricted), the ticket list with status pills, the new-ticket form (ten categories, subject and message as `TicketIn` requires, up to five attachments through the signed upload with the D-078 limits), the thread with the user's and Customer Care's bubbles, Edited markers, attachment status only and the pinned composer, closed tickets without a composer, the discard-draft confirmation, and no success shown before the server's answer. No backend contract changed. Automated tests pass; **device-checked 2026-10-21 (open checks in D-103).** G3 (Message Box) has not started; refunds stay a later gate.
**P11 G3 Message Box + Customer Care unread dot (2026-10-20, D-101, D-102, branch `feature/p11-message-box` from G2 `a07e9c6`):** the top-right button with the server's unread badge on every tab, one chronological inbox for every category (C-8 amended for V1: no section tabs or filter), cursor paging without repeats, unread dot and word, Edited, alert and announcement cards, all states, read-on-open confirmed by the server, safe navigation (ticket → Customer Care thread, product and listing → seller screens; other targets stay in the Message Box), refresh on resume and reconnect without polling. Direct staff ticket replies are not Message Box rows: the server excludes them from the list and `unread_count`, and the Customer Care button on MY shows a red dot from `GET /v1/support/replies/unread`, cleared through `POST /v1/support/tickets/{id}/replies/read` after a thread is shown. Automated tests pass; device-checked 2026-10-21 (announcement contrast fixed; open checks in D-103).
**P11 overall status (2026-10-21, historical; closed as complete on 2026-11-03, D-125):** not complete at that date. Done (on their own feature branches, none merged into `develop`): Foundation, Authentication, Home + Buy, SELL Core, TEAM + MY Core, G1 Owned Things, G2 Customer Care and G3 Message Box; each screen gate had a physical-device check (D-093, D-095, D-096, D-098, D-103). The owner closed the G1, G2 and G3 device gates on 2026-11-01 (D-104): the checks still open in D-103 were accepted by the owner, not rerun. **To do later**, each behind its own owner go-ahead:
- ~~Owned Things library, the secure viewers and the licence certificate~~ implemented as G1 (D-099, D-103). "Sell this item" built (D-116).
- ~~Message Box~~ implemented as G3 (D-101, D-102, D-103).
- ~~Customer Care (tickets, messages, attachments)~~ implemented as G2 (D-100). Refunds (buyer case status, seller refund instruction and evidence) remain.
- ~~Orders, checkout, buyer payment instruction and evidence, order status, the seller active-order workflow, seller evidence, "payment not received" and refunds~~ built (D-109, D-110; see `docs/reports/P11_PAYMENT_FLOW_RECOVERY_REPORT.md`).
- D-097 automatic approval of new products: a backend step that needs its own explicit authorization.
- Release-stage and integration items: maintenance and banners (Q-063), App Links and referral attribution (D-6, Q-064, Q-065), session replaced (Q-067), push registration (D-10), the Play Integrity scope (Q-066), and the release build with R8 and signing (Q-064, D-089). The Phase 11 verification items that need these (release APK inspection, pinning MITM test, deep-link tests) are outstanding.
- Missing backend fields recorded by the gates (settlement status on Sold rows, the licence line and `resale_eligible` were built, D-116): D-4 display fields (Owned Things last sync time, allowed product types, enum-typed statuses), `next_action` on order summaries, the D-3 seller-evidence deadline, a listing's current payment destinations, a "destination in use" flag, a licence-type catalogue, a review-eligibility field on orders, the D-1 consent-text endpoint and the C-8 section filter.
- Open decisions, unresolved: D-1, D-3, D-4, C-8, D-5, D-6, Q-001, Q-063, Q-064, Q-065, Q-066, Q-067 (and Q-060 for Phase 11A).
**Scope:** everything in [UI_SPEC.md](UI_SPEC.md):
- auth, the 5 tabs, product detail, the checkout/evidence flow and states, the sell wizard, team, my, Owned Things
- the secure viewer (D-019), message box, support, behaviour history, the Balance Record (D-084: Income/Expense tabs, chips, remaining selling capacity, empty states)
- terms acceptance, Play Integrity, pinning, Keystore storage
- a release build with R8

**Verification**
- Widget and integration tests for every state in §62.
- "Payment Successful" never appears unless the backend status is COMPLETED.
- Release APK inspection: no secrets or keys (automated string scan), obfuscation applied.
- Pinning test: a MITM proxy is rejected.
- Secure-storage test: tokens are not readable from app files.
- Deep-link tests.
- `FLAG_SECURE` is active on viewers. No share/export intents exist.
- Offline mode: only Owned Things is visible.

---

## Phase 11A — Android Super Admin app (owner, D-083 item 4) ✅ (closed by the owner, 2026-11-03, D-125)
**P11A closed (owner, 2026-11-03, D-125):** COMPLETE by the owner's decision; all 22 workspaces, the four-factor sign-in, step-up, the action password and the D-121–D-124 pages were exercised on the phone; `flutter analyze` clean and 117/117 tests (format with `dart format -l 120`). Accepted by the owner without a re-run: logout, password change, device revoke and recovery on the device. Q-060 (distribution and device security) stays open for Phase 14.
**Prerequisites:** P10 (the admin-api and its sessions); 🟡 Q-060 (distribution and device security).
**Scope:** a separate Android app for the Super Admin only, never part of the consumer APK (§61), on the admin-api: the D-082 login and recovery, the 12-hour rotating-refresh session (D-083 item 3), step-up for sensitive actions, and the Super Admin panel's queues and actions.
**Verification:** the consumer APK contains no admin code (automated scan); logout revokes the session; re-login is required after 12 hours; a password or factor change revokes the app's session.

**Status:** implemented on the local branch `feature/p11a-super-admin-app` in the worktree `D:\STrading-p11a-worktree` (nothing committed; D-105 item 1). See D-106, D-107, the [workspace UI architecture](phase-11a/P11A_UI_ARCHITECTURE.md) and [the verification record](testing/P11A_VERIFICATION.md).

---

## Phase 12 — Infrastructure and delivery (cloud) — COMPLETE (2026-11-18)
**Phase 12 status:** complete. DEV and STAGING run in Google Cloud through Terraform and the CI/CD pipeline; Q-064 Option C, certificate pinning, IAP for the Super Admin, the customer website and APK download, and the owner's STAGING acceptance with every change request built and deployed. Restore drill passed (2026-11-15); rollback drill passed (2026-11-18). Details: `docs/reports/PHASE_12_COMPLETION_REPORT.md`. Items carried forward are listed there (§4 to Phase 13, §5 to Phase 14).
**Prerequisites:** the owner explicitly authorizes cloud work and supplies project, billing and domains **through the console or their own tooling, never by pasting secrets into chat**. 🟡 Q-042 (phone-key custody).
**Carried-in follow-ups (D-045, D-046):**
- the Play Integrity API verifier, **dependent on Q-064**: the consumer app is distributed as an APK only (D-089), and how integrity is attested for an APK not installed from Google Play is unresolved;
- Firebase revocation and disabled-user checks;
- KMS access-token signing with `kid` rotation;
- the phone-key custody resolved in Q-042 (D-065 item 5): KMS envelope encryption, the consumer API encrypt-only, decryption only in an audited function, separate least-privilege permissions, versioned keys;
- the Secret Manager HMAC key;
- trusted proxy headers;
- a migration identity that can create `citext`;
- B6 edge rate limits;
- B7, a single Redis client for readiness and the rate limiter;
- the P6 payment-data keys through Secret Manager, then KMS envelope encryption (D-063);
- production-style images that contain Tesseract, FFmpeg, fpcalc/Chromaprint and ClamAV access, with a CI build-time check, so the Phase 14 runtime checklist (D-064 item 8) can pass in staging.
- GitHub branch hygiene (owner, 2026-10-21): `feature/p1-foundation` and `feature/p2-database-foundation` still show their failed CI run of 2026-09-25 (a setup-uv pin that did not exist, fixed by `hotfix/ci-first-run`; their code is green in `develop` and `main`). Re-running cannot turn those old runs green; decide here whether to keep or delete the two branch names.
**Scope:** Terraform for dev/staging (D-021): projects, VPC, private Cloud SQL, buckets with public-access prevention, Secret Manager entries (values set by the owner), KMS, Cloud Run services, service accounts per §70, Cloud Tasks/Pub/Sub/Scheduler, load balancer + Cloud Armor + IAP, log sinks, alerts, backups/PITR. CI/CD with Workload Identity Federation.
**Verification**
- IaC plan reviewed by the owner before apply.
- Automated checks: no public buckets, no public DB IP, no service-account keys exist, every SA has least privilege (policy tests).
- Staging smoke tests end to end. A restore drill succeeds (§83).

---

## Phase 13 — Security assurance and legal gates — COMPLETE for engineering (2026-11-19); lawyer review and professional penetration test held by the owner
**Phase 13 status:** dependency, container and static scanning in CI; DAST (ZAP baseline: 0 failures, 2 warnings fixed); API fuzzing over every consumer endpoint in CI; a live load test (3,684 requests, 0 errors); the 28-threat review; the privacy review; account deletion decided (owner only, D-146); the Phase 12 carry-overs done. Report: `docs/reports/PHASE_13_SECURITY_ASSURANCE_REPORT.md`. Held by the owner: counsel review (Q-001, Q-002, Q-009, C-017) and a professional penetration test (§81).
**Scope:** DAST, API fuzzing, dependency and container scanning, load and concurrency testing on staging, a threat-model review (all 28 threats, SECURITY_MODEL.md), a **professional penetration test** (§81), privacy review (§66) and account-deletion flow (Q-022).
**Added by Phase 12 (2026-11-16):**
- D-139 device integrity: penetration-test the device-key enrolment and proof of possession (replay, clock skew, key substitution, chain forgery with a leaked attestation key, Frida/hooking on a genuine device); widen the physical-device compatibility matrix to at least three popular Indian-market models.
- Q-066: decide which endpoint classes require a fresh Play Integrity verdict (today: sign-in, refresh, step-up and the gated money mutations; the device-key proof covers every request).
- Legal: counsel review of C-017 (earnings wording) and of APK-only distribution terms; Q-001, Q-002, Q-009 gates unchanged.
- Play Integrity quota: 10,000 decodes a day off Play; add a quota alert and a load test of sign-in and refresh against it.
**Gates:**
- Q-001 (store/billing compliance).
- Q-002 (counsel sign-off on the reward, commission and capacity model; pooled flag stays off until approval).
- Q-009 (no withdrawal).

---

## Phase 14 — Production readiness — COMPLETE (2026-11-19)
**Phase 14 status (D-146):** no separate production project: `strading-staging-uniqueid` is the live environment, with no added fixed cost. Released develop `50d159b` = main `e3d06b1` (update prompt #18, `STrading.apk` #19, invite links, upload bursts, readiness fix); live deploy verified. The checklist below was verified on the live environment (report §2). Customer app 0.1.1 (build 3) built by the owner and published on the website with the update prompt (latest 3, minimum 3). Report: `docs/reports/PHASE_14_PRODUCTION_READINESS_REPORT.md`. The original plan text below is kept as history.
Prod environment, production secrets set by the owner, monitoring and on-call alerts, DR plan tested, the admin team onboarded through invitations, and staffing for the payment review queue (D-060, D-064 item 4). Launch requires the owner's explicit go-ahead.
**Added by Phase 12 (2026-11-16) — the production release (the owner moved it here):**
- **No production cloud project exists yet** (only `strading-dev-uniqueid` and `strading-staging-uniqueid`). Create `envs/prod` from the STAGING module (Model B or with the edge load balancer, which sets `STRADING_TRUSTED_PROXY_HOPS=2` automatically, D-138), a PROD Firebase/Identity Platform configuration, PROD secrets seeded fresh, PROD IAP with its own Web and Android OAuth clients, budget alerts, and the PROD WIF deploy path promoting the STAGING-accepted digests unchanged.
- Domain and DNS (`firsttracker.in`, owner): API host, App Links `assetlinks.json` and the certificate pins the APK needs (`requiresPinning` in staging and prod builds).
- `STRADING_INTEGRITY_MODE=play` with `STRADING_INTEGRITY_SIGNING_CERT_SHA256` = the release certificate only; Play Integrity API enabled in the PROD project (its project number goes into the release APK as `STRADING_CLOUD_PROJECT_NUMBER`).
- Release APK: signed with the owner's release keystore (D-127 item 8), package `com.strading.app`, certificate SHA-256 checked against the backend policy before publication; published with its SHA-256 checksum; Super Admin APK likewise.
- Production acceptance: real sign-in, enrolment, essential customer operations and Super Admin access; backup and restore drill on PROD; rollback drill.
- **Phone sign-in app check (D-142):** the apps are installed from the website, not the Play Store, so Firebase's default check always falls back to a browser reCAPTCHA page, which the customer app does not contain. PROD must have, before any phone sign-in: the `recaptchaenterprise` API and the Identity Platform agent role (Terraform), and the Identity Platform setting `recaptchaConfig` = `phoneEnforcementState: ENFORCE`, `useSmsBotScore: true`, `managedRules: [{endScore: 0.3, action: BLOCK}]` (API call, recorded in D-142). Check on a phone that the code arrives with no browser page.
- **Pooled resale capacity (D-144, owner):** switch `FEATURE_FLAG_POOLED_RESALE_CAPACITY` on with the owner's approval reference, then set `resale_capacity.model = POOLED`, before launch. Bonuses, manual adjustments and private overrides then count toward the maximum listing price.
- **PROD IAP (Phase 12 finding):** the IAP web client must be in `programmatic_clients` from day one, or the Super Admin phone app is refused. The owner runs the full-settings script; never `gcloud iap settings set` by Claude.

### Runtime-dependency and evidence-policy checklist (owner, D-064 item 8) — every item must pass before production
The requirement is that the **deployed Linux containers** contain these dependencies. The developer's Windows machine never has to install them permanently; local checks run in containers.

**OCR**
- [ ] Tesseract is present in the OCR runtime image (the media-processor image).
- [ ] The deployed Tesseract version and its language data (`eng`) are pinned and documented.
- [ ] The OCR integration tests (`tests/test_evidence_ocr.py` with `STRADING_REQUIRE_MEDIA_TOOLS=1`, so they cannot skip) pass **inside the production-style container**.

**Media, audio and video**
- [ ] FFmpeg/ffprobe is present where required (video frames, MP4 additional evidence).
- [ ] fpcalc/Chromaprint is present where required (audio fingerprints).
- [ ] Their versions are pinned and documented.

**Malware scanning**
- [ ] ClamAV is running and reachable wherever the evidence and media pipeline needs it, with signature updates working.
- [ ] The EICAR tests pass in the production-style environment.

**Evidence processing**
- [ ] The payment-screenshot policy (`uploads.rules` → `payment_evidence`) is published before any payment evidence is accepted.
- [ ] The seller QR-image policy (`payment_qr`) is published.
- [ ] The additional-evidence policy (`additional_evidence`) is published.
- [ ] OCR and screenshot-integrity processing are available in the deployed media-processor.
- [ ] With a required policy unpublished, uploads still fail closed (a staging test proves it).
- [ ] The codec probe (`ffprobe`) is present and the codec tests (MP4 and MKV) pass inside the production-style image.
- [ ] `defusedxml` is installed in the media image and the SVG validation tests pass there.
- [ ] The upload policy in production is the V1 allowlist (the validator refuses anything wider).

**Consent and identity (D-065)**
- [ ] The owner has published the legal documents (TERMS, PRIVACY, BEHAVIOUR_RULES, SELLER_TERMS, LICENCE_TERMS) and the `consent.requirements` policy; until then every capability is off.
- [ ] The reserved-username policy is published and enforced at sign-up (Q-039).
- [ ] Phone numbers use the P12 KMS custody (Q-042): the consumer API cannot decrypt them.

**Google Cloud deployment**
- [ ] The production Docker images actually contain the required binaries and libraries (checked by a build-time test in CI, not assumed).
- [ ] Staging runs the same production-style images.
- [ ] The full P4/P6 integration, evidence and media checks, including the compose/e2e media pipeline tests, pass in staging before a production release.

---

## What must be verified before Phase 1 starts
1. The owner has issued **`START IMPLEMENTATION`**.
2. The owner has reviewed these docs, especially the **conflicts C-001…C-014**, and either answered them or accepted the proposed defaults *for the phases they block*. P1 itself is only blocked by D-001, D-002 and D-003.
3. **Git:** the owner approves `git init` in `F:\STrading` and decides whether and where to create a remote (GitHub). Docs and the PDF form the first commit. Decide whether `STrading.pdf` should be committed at all: it may be sensitive business material, so a private repo is recommended.
4. Local toolchain available on the dev machine: Python 3.12+, Docker Desktop (for PostgreSQL/Redis/emulators), Node.js (Firebase emulators, admin web), Flutter SDK + Android SDK (for P11). Nothing is installed without the owner's approval.
5. Confirm **A-001** (India/INR only) and **A-002** (per-user admin views).
