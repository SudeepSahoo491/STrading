# STrading — Staged Implementation Plan

**Current status: Phases 0 and 1 are complete (P1 merged to `develop`). Phase 2 is complete and committed on branch `feature/p2-database-foundation` (not yet merged to `develop`). P3 has not started.**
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
- A money library: paise integers, basis-point rates, round-half-up, formatting. Property-based tests (Hypothesis).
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

## Phase 3 — Identity, sessions and authorization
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

### P3 status (2026-09-26): implemented; decisions approved; awaiting the commit instruction
- **Built:** migration `0005_identity_and_sessions` (7 tables, citext); `strading.auth` (phone vault, tokens, Firebase verifiers, integrity stub, rate limits, capabilities, object-level authorization, security log, use cases, dependencies); `/v1/auth/start|verify|register|refresh|logout|sessions|sessions/{id}|step-up`, `/v1/me`, `/v1/consents`; `strading.tools.local_keys`; compose wiring. Engineering choices are in **D-045** (approved except item 14) and **D-046** (approved).
- **Verified by tests:** all the verification items above, plus: real Firebase Auth emulator tokens end to end; forged, expired, foreign-key and algorithm-confusion access tokens rejected; every protected `/v1` route rejects anonymous and forged callers; IDOR on sessions; step-up freshness and phone match; the terms gate and capabilities; database grants, CHECKs and append-only consents; the Redis limiter and its fail-closed outage policy; no phone numbers or secrets in logs or audit rows.
- **Not in P3 (by decision):** consumer passwords (D-044); device proof-of-possession (D-004, still proposed); the admin rename (P10); referral capture (P7); behaviour restrictions (P8).
- **Owner decisions (2026-09-26):** D-045 approved except item 14 (cloud phone-key custody, open as Q-042 for P12); D-046 approved; the phone-change session revocation is assigned to P8.
- **Still open for the owner:** D-004 (device proof); Q-039 (reserved usernames); Q-040 (consent documents and capability mapping; until a policy is published every capability is off; needed during P4); Q-041 (storage-emulator limits for P4 verification); Q-042 (cloud phone-key custody, P12).
- **P0→P3 audit (2026-09-26):** defects B1–B3 fixed (request-size limit, one-command local start, local secret scan; D-046). B4–B8 are tracked follow-ups with owners in D-046. Documentation inconsistencies corrected.
- **Needs the cloud (P12):** the Play Integrity API verifier; Firebase revocation checks; KMS/Secret Manager keys. Until then staging and prod keep authentication unavailable (fail closed).

---

## Phase 4 — Products, uploads, media pipeline and rights provenance
**Goal:** secure upload, scanning, fingerprinting and the provenance model.
**Prerequisites:** P3. 🟡 Q-024 (allowed types/software), Q-018 (size limits). 🟢 Q-034 (watermarking). 🟡 Q-040 (capability mapping, needed during P4), Q-041 (storage-emulator verification).
**Carried-in follow-ups:** B8, the public-ID collision retry helper (D-046).
**Scope**
- `products`, `product_versions`, `product_files`, `product_fingerprints`, `rights_provenance`, `rights_evidence`, `moderation_cases`.
- `POST /v1/uploads` (signed PUT URL to quarantine, content-type and size bound), `POST /v1/products`, `/versions`, `/rights-declaration`, `/rights-evidence`, `/submit`, `GET /rights`, `/provenance`.
- Media-processor worker (D-034): magic-byte type checks, SHA-256, ClamAV, perceptual/audio/video fingerprints where practical, preview generation, archive safety limits. Uses the local storage emulator.
- Duplicate and near-duplicate risk signals (a fingerprint match is a signal, not a verdict, §6).
- `UNKNOWN` origin can never be published (DB check + service rule).

**Verification**
- Malicious fixtures (EICAR test file, zip bomb, path-traversal archive, polyglot file, oversize file, wrong extension) are all rejected.
- Raw uploads are never reachable without a signed URL. Test that direct object URLs fail (emulator).
- Declarations are recorded server-side with the policy version.
- Provenance chain queries return complete lineage.

---

## Phase 5 — Listings, pricing, discovery and resale capacity
**Goal:** the rights gate, price rules, both capacity models and discovery.
**Prerequisites:** P4. 🔴 **C-011** (capacity on ORIGINAL listings?), **Q-016** (single-unit vs multi-copy listings), **C-006** (discovery model), **C-012**/D-015 (reservation lifecycle), **C-001** (examples vs formula). 🟡 C-002 (price bands), Q-018 (min/max price).
**Scope**
- `listings`, `resale_capacity_lots`, `resale_capacity_reservations`, `resale_capacity_consumptions`, `resale_capacity_adjustments`.
- `POST /v1/listings`, `GET /v1/listings/my`, `GET /v1/listings/{id}`, `/publish`, `/cancel`, `/resale-preview` (returns the maximum allowed price), and the `PRICE_LIMIT_EXCEEDED` error (§76).
- The 7-condition resale permission check (§6) and the rights gate (§28).
- ITEM_BOUND and POOLED models behind configuration, with deterministic FIFO (§12).
- Discovery feed per D-016 (or search per §27 if the owner chooses): exclude unpublished, rejected and frozen listings; price bands from remote config.

**Verification**
- Worked examples from §12/§78 reproduced with formula-corrected values.
- Concurrent listings cannot over-reserve capacity (race test).
- The pooled model is inert when the flag is false. The item-bound model is enforced.
- The client-supplied max price is ignored (a test sends a forged value).

---

## Phase 6 — Orders, manual payment, evidence, verification and purchase finalization
**Goal:** the core money path, done exactly as the PDF requires.
**Prerequisites:** P5. 🔴 **C-009**/D-006 (state machine), **Q-005** (timers/deadlines), **Q-017** (platform fee), **Q-029** (V1 verification = manual), **Q-012** (destination approval), **Q-003** (seller ₹5 trigger), **C-004**/D-030 (override permissions), **C-015**/D-036 (settlement record timing), **Q-036** (verification when the seller never submits evidence), **Q-038** (which staff roles may verify payments). 🟢 Q-001 is noted but does not block the backend.
**Scope**
- `payout_destinations` (up to 5 per seller, encrypted bank data), `manual_payment_instructions` (frozen snapshot per order), `orders`, `order_status_history`, `order_cancellations`, `payment_evidence_submissions`, `evidence_files`, `transaction_verification_records`, `payment_verification_events`, `payment_review_cases`, `reward_configs`, `reward_overrides`, `reward_ledger`, `seller_entitlements` (+ events), `licenses`, `licence_transfer_events`, `owned_items`.
- `POST /v1/orders` (lock, snapshots, idempotent), `GET /v1/orders`, `GET /v1/orders/{id}`, buyer/seller evidence endpoints, `GET /verification-status`, `/verification/request`, `/cancel` (the 4-per-hour rule), `/v1/transaction-verification/{order_id}` run/get, `/v1/payment-review-cases/{id}/additional-evidence`.
- `TransactionVerificationService` + `ManualReviewAdapter` (D-017), UTR uniqueness and evidence-reuse signals (D-018).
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

---

## Phase 7 — Post-purchase: Owned Things delivery, licences, referrals and commissions
**Goal:** protected content access and one-level referral economics.
**Prerequisites:** P6. 🟡 **Q-008** (commission added to capacity?), **Q-019** (referral capture/visibility), Q-018 (commission confirmation delay). 🟢 Q-023 (offline mode is off).
**Scope**
- `POST /v1/owned-items/{id}/open-session`, `/sync-access`, `GET /v1/owned-items`, `owned_item_access_events`, `local_content_cache_metadata` (metadata only). Short-lived content sessions and wrapped keys. Watermark parameters.
- `GET /v1/licenses`, `/{id}`, `/{id}/certificate` (certificates worker), `POST /v1/licenses/{id}/transfer/resale` (internal, invoked by finalization).
- `referrals` (immutable, `sequence_no`, D-024), referral codes and links, `referral_commissions` + status events + reversals (§19–§21). Level A/B read APIs. `GET /v1/team`.
- `GET /v1/rewards/summary|history`, balance-history aggregation with the five separate categories (§31).

**Verification**
- Revoked licence → `open-session` is denied and sync marks the item revoked.
- Content session tokens expire and cannot be used by another user or device.
- No Level-B commission can ever be produced (tests over deep referral trees).
- Self-referral and a second referrer are rejected at the DB level.
- Commission reversal creates new rows. The original row is unchanged.

---

## Phase 8 — Behaviour system, timers, referral accountability and fraud engine
**Goal:** the parallel control systems.
**Prerequisites:** P7. 🔴 **C-007** (referral thresholds), **Q-006** (point mechanics), **Q-011** (false-UTR penalty). 🟡 Q-007 (recovery triggers), Q-013 (destination-unavailable threshold).
**Carried-in follow-ups (D-045, D-046):**
- `core.user_status_events`, built before any status change;
- B4, the blocked-phone pre-check;
- B5, suspicious-session invalidation: integrity failure, impossible travel or ASN change, and phone-change session revocation;
- behaviour restrictions feeding `restricted_capabilities`;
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

---

## Phase 9 — Support, reports, reviews, notifications, refunds and disputes
**Prerequisites:** P8. 🔴 **Q-014** (refund semantics). 🟡 **C-005**/D-010 (message revisions), **C-010**/D-026 (channels).
**Scope**
- `support_tickets`, `support_messages` (+ revisions), `content_reports` (value + copyright categories), `reviews` (eligibility and anti-manipulation), `notifications` inbox, FCM notifier (emulated or logged locally), `refunds`, `pricing_disputes`, `adjustments` (+ approvals).
- Refund and dispute use cases produce reversal and adjustment entries only (§38, §64).

**Verification**
- A complaint never changes any balance automatically (§11).
- Reviews need a completed purchase. A seller cannot review their own product.
- Notification text contains no sensitive details (a test inspects payloads).
- Refunds reverse reward, commission and capacity through new entries, and history is intact.

---

## Phase 10 — Admin API and Admin Web
**Prerequisites:** P9. 🔴 **Q-020**/D-011 (super admin bootstrap), **Q-021**/D-012 (recruitment). 🟡 Q-018 (high-value approval threshold, session timeout).
**Scope**
- `admin_users`, `admin_roles`, `admin_invitations`, `admin_mfa_factors`, `admin_sessions`, `admin_actions`, `approval_requests`.
- Bootstrap (one-time token), MFA, invitations, step-up, second-admin approvals, remote config/feature flags (D-032).
- All `/v1/admin/*` endpoints (§59) plus the proposed action endpoints (see API_CONTRACT.md).
- Admin web (D-013): queues for verification, moderation, reports, cases and support; per-user ledger views (A-002); the audit viewer; system health.

**Verification**
- A consumer token is rejected on admin-api.
- Each admin role can reach only the permissions in its matrix (a test per role per endpoint).
- High-value adjustments are blocked without a second approver, and the approver must differ from the requester.
- Bootstrap can run only once. Replaying or re-using the token fails.
- XSS/CSRF test suite passes. The CSP is enforced.

---

## Phase 11 — Flutter Android app
It can start in parallel after P3 using a mocked API from the OpenAPI schema, but it is integrated feature by feature as the backend phases complete.
**Prerequisites:** 🔴 **Q-015** (reference screenshots), **C-006** (discovery UI). 🟡 C-002, C-014.
**Carried-in follow-ups:** B6, a per-IP rate limit on `/v1/auth/refresh`, built before mobile integration (D-046).
**Scope:** everything in [UI_SPEC.md](UI_SPEC.md):
- auth, the 5 tabs, product detail, the checkout/evidence flow and states, the sell wizard, team, my, Owned Things
- the secure viewer (D-019), message box, support, behaviour history, balance history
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

## Phase 12 — Infrastructure and delivery (cloud)
**Prerequisites:** the owner explicitly authorizes cloud work and supplies project, billing and domains **through the console or their own tooling, never by pasting secrets into chat**. 🟡 Q-042 (phone-key custody).
**Carried-in follow-ups (D-045, D-046):**
- the Play Integrity API verifier;
- Firebase revocation and disabled-user checks;
- KMS access-token signing with `kid` rotation;
- the phone-key custody chosen in Q-042;
- the Secret Manager HMAC key;
- trusted proxy headers;
- a migration identity that can create `citext`;
- B6 edge rate limits;
- B7, a single Redis client for readiness and the rate limiter.
**Scope:** Terraform for dev/staging (D-021): projects, VPC, private Cloud SQL, buckets with public-access prevention, Secret Manager entries (values set by the owner), KMS, Cloud Run services, service accounts per §70, Cloud Tasks/Pub/Sub/Scheduler, load balancer + Cloud Armor + IAP, log sinks, alerts, backups/PITR. CI/CD with Workload Identity Federation.
**Verification**
- IaC plan reviewed by the owner before apply.
- Automated checks: no public buckets, no public DB IP, no service-account keys exist, every SA has least privilege (policy tests).
- Staging smoke tests end to end. A restore drill succeeds (§83).

---

## Phase 13 — Security assurance and legal gates
**Scope:** DAST, API fuzzing, dependency and container scanning, load and concurrency testing on staging, a threat-model review (all 28 threats, SECURITY_MODEL.md), a **professional penetration test** (§81), privacy review (§66) and account-deletion flow (Q-022).
**Gates:**
- Q-001 (store/billing compliance).
- Q-002 (counsel sign-off on the reward, commission and capacity model; pooled flag stays off until approval).
- Q-009 (no withdrawal).

---

## Phase 14 — Production readiness
Prod environment, production secrets set by the owner, monitoring and on-call alerts, DR plan tested, the admin team onboarded through invitations, and staffing for the manual verification queue (Q-029). Launch requires the owner's explicit go-ahead.

---

## What must be verified before Phase 1 starts
1. The owner has issued **`START IMPLEMENTATION`**.
2. The owner has reviewed these docs, especially the **conflicts C-001…C-014**, and either answered them or accepted the proposed defaults *for the phases they block*. P1 itself is only blocked by D-001, D-002 and D-003.
3. **Git:** the owner approves `git init` in `F:\STrading` and decides whether and where to create a remote (GitHub). Docs and the PDF form the first commit. Decide whether `STrading.pdf` should be committed at all: it may be sensitive business material, so a private repo is recommended.
4. Local toolchain available on the dev machine: Python 3.12+, Docker Desktop (for PostgreSQL/Redis/emulators), Node.js (Firebase emulators, admin web), Flutter SDK + Android SDK (for P11). Nothing is installed without the owner's approval.
5. Confirm **A-001** (India/INR only) and **A-002** (per-user admin views).
