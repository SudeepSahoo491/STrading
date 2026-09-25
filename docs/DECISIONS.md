# Architecture Decision Record

Every decision has a **status**:
- **Adopted (PDF):** mandated by `STrading.pdf`. Recorded here so the reason is kept with it.
- **Proposed:** an engineering recommendation that fills a gap the PDF leaves open. It is used as the working default until the owner changes it.
- **Proposed — owner decision required:** resolves a conflict or ambiguity in the PDF. It must be confirmed before the phase it blocks (see [ASSUMPTIONS_AND_OPEN_QUESTIONS.md](ASSUMPTIONS_AND_OPEN_QUESTIONS.md)).

Change a decision by adding a new entry that supersedes the old one. Do not delete old entries.

---

## D-001 — Monorepo layout · Approved by owner (P1, 2026-09-25)
**Decision.** One Git repository:
```
/docs            specification and design documents (this folder)
/backend         FastAPI services (api, admin-api, workers) — shared domain package
/mobile          Flutter Android app
/admin-web       separate admin web frontend
/infra           Terraform + deployment config (no secrets)
/scripts         developer tooling
```
**Reason.** API contracts, database migrations and client code change together, and one reviewable history keeps them consistent. The PDF (§85) asks for a single Git repository with protected `main`.
**Alternatives.** Separate repositories per component, which bring more coordination overhead and contract drift.

## D-002 — Mobile framework: Flutter (Dart), Android first · Approved by owner (P1, 2026-09-25)
**Context.** §2 recommends Flutter "or use the language which will be good". §61 allows another architecture.
**Decision.** Flutter, with Kotlin platform channels for security-critical native pieces: Keystore, `FLAG_SECURE`, Play Integrity, the encrypted media data source and the in-app PDF renderer.
**Reason.**
- It matches the recommended stack and the §61 folder structure.
- One codebase keeps an iOS/web path open later.
- The mature plugins needed here (Firebase Auth, FCM, secure storage) exist.
- The native pieces that need low-level control can be written in Kotlin where required.

**Alternatives.** Native Kotlin/Jetpack Compose: marginally stronger native control and smaller APKs, but Android-only and not the PDF's recommendation. React Native: not recommended by the PDF, with a weaker secure-media story.

## D-003 — Backend stack details · Adopted (PDF) + specifics approved by owner (P1, 2026-09-25)
**Adopted:** Python, FastAPI, REST, Pydantic models, parameterized SQL/ORM, Cloud Run, Cloud SQL PostgreSQL (§2, §49).
**Proposed:**
- Python 3.12+ and PostgreSQL 16
- SQLAlchemy 2.x (async) with explicit transactions
- Alembic migrations
- `uv`/`pip-tools` locked dependencies
- `ruff` + `mypy --strict` + `pytest`
- `testcontainers` with a real PostgreSQL instance for integration tests (never SQLite, because locks, constraints and partial indexes differ)
- Structured JSON logging carrying `request_id`

**Reason.** These are mature tools with good support for concurrency tests and strict typing on financial code.

## D-004 — Security posture vs the "E2EE / custom API gateway" directive · Proposed
**Context.** §0 asks for maximal security and suggests a "middle-tier backend, custom API gateway or E2EE system if needed". §45 and §46 acknowledge that the APK will be inspected.
**Decision.**
- The **backend is the middle tier and the only authority.** The client holds no secrets and no privileged logic.
- Put a **Google Cloud external HTTPS Load Balancer + Cloud Armor (WAF, rate rules, geo/bot rules)** in front of Cloud Run. Cloud Run ingress is restricted to the load balancer.
- Use **TLS 1.2+** with **certificate pinning** in the app. Pin the public keys of the CA or intermediate, keep backup pins, and use a documented rotation plan.
- Require **Play Integrity** attestation for sign-in, session refresh and all money/evidence/listing endpoints.
- Use **short-lived access tokens**, plus **device-bound refresh tokens**. A proof-of-possession signature from a Keystore-held key is required on refresh and on sensitive endpoints; this defeats token replay from stolen storage.
- Do **not** build a custom payload-encryption ("E2EE") layer between app and backend.

**Reason.**
- TLS already encrypts end to end between the app and our own backend.
- A custom layer would need a key inside the APK, which §46 forbids and which reverse engineering would extract anyway.
- Home-made cryptography adds risk without adding authority.
- The real protection is that no client value is trusted (§1).

**Alternatives.** Apigee or Google API Gateway in front of Cloud Run: possible later for quota management, but not needed for V1. App-level E2EE: rejected for the reasons above.

## D-005 — Authentication and sessions · Proposed
**Context.** §2 specifies Firebase Auth / Identity Platform phone OTP. §3 specifies a backend flow `POST /v1/auth/start` → OTP → `POST /v1/auth/verify` with a backend uniqueness check and an **application session**. With Firebase phone auth, the OTP exchange happens on the client through the Firebase SDK.
**Decision.**
1. `POST /v1/auth/start` handles backend pre-checks: normalize to E.164, rate-limit per phone/device/IP, verify a Play Integrity token, check for blocked phone hashes, and return a nonce. The OTP itself is sent by Firebase from the client SDK.
2. The client completes Firebase phone verification and obtains a **Firebase ID token**.
3. `POST /v1/auth/verify` receives `{firebase_id_token, nonce, integrity_token, device_public_key}`. The backend then:
   - verifies the ID token server-side (Admin SDK, checking audience, issuer, expiry and revocation)
   - takes the phone number **from the verified token only**
   - computes `phone_lookup_hash`
   - logs in to the existing account, or creates exactly one new account under the `UNIQUE` constraint
   - issues **its own** access token (JWT, about 10 minutes, signed with an asymmetric Cloud KMS key, containing only the user ID and session ID; roles are loaded from the DB on every request) and an opaque **refresh token** (rotating, stored hashed, bound to `device_public_key`, reuse detection revokes the whole session family)
4. `user_sessions` supports the session list, per-session revoke, logout and suspicious-session invalidation (§48).

**Reason.** Firebase remains the OTP provider. The backend alone decides identity uniqueness, sessions and log-out (§1: the client is never authority for "account log out" or "identity uniqueness").
**Alternatives.**
- Using Firebase ID tokens directly as API tokens: rejected, because revocation and logout would not be backend-authoritative and device binding would be missing.
- A third-party SMS OTP provider called by the backend: possible later behind an `OtpProvider` interface.

## D-006 — Canonical order state machine · Proposed — owner decision required (C-009)
**States:**
```
ORDER_LOCKED          order created, listing locked, instruction snapshot frozen
AWAITING_EVIDENCE     instruction shown; sub-status per party:
                        buyer_evidence:  NONE | SUBMITTED | ADDITIONAL_REQUESTED
                        seller_evidence: NONE | SUBMITTED | ADDITIONAL_REQUESTED | OVERDUE
VERIFYING             both evidence packages present; TransactionVerificationService running
UNDER_REVIEW          no authoritative source / discrepancy → manual admin queue
VERIFIED              verification succeeded (transient; finalization txn runs immediately)
COMPLETED             finalization committed (licence, owned item, ledgers created)
REJECTED              verification failed (no entitlements created)
FROZEN                admin/fraud hold (from any non-terminal state)
EXPIRED               lock timed out without evidence
CANCELLED             buyer/admin cancelled before verification
REVERSED              post-completion refund/dispute reversal applied
```
**Mapping from PDF names:**

| PDF name | Canonical state |
|---|---|
| `PAYMENT_PENDING` / `AWAITING_EVIDENCE` / `PENDING` | `AWAITING_EVIDENCE` |
| `PAYMENT_INSTRUCTION_SHOWN` | UI sub-state of `AWAITING_EVIDENCE` |
| `AWAITING_BUYER_EVIDENCE` / `AWAITING_SELLER_EVIDENCE` | `AWAITING_EVIDENCE` + evidence sub-status |
| `PAYMENT_VERIFIED` / `PAID` | `VERIFIED` → `COMPLETED` |

Settlement states (§18) stay a **separate** state machine on the settlement entity.

All transitions are validated server-side with an explicit transition table, recorded in `order_status_history`, idempotent and audited.

## D-007 — Money, rates, reward units, rounding, behaviour points · Approved by owner (P2, 2026-09-26), reward unit superseded by D-040
- **Currency amounts:** `BIGINT` paise (₹1 = 100). No floating point anywhere, including the client, which receives preformatted strings plus integer minor units.
- **Rates:** integer **basis points** (6.2% = 620 bps; 0.5% = 50 bps; 3.2% = 320 bps).
- **Reward formula:** `reward_paise = round_half_up(price_paise × rate_bps / 10000) + fixed_reward_paise`. Integer arithmetic only: `(price_paise × rate_bps + 5000) // 10000`.
  - Examples: ₹2,000 → 124.00 + 5.00 = **₹129.00**; ₹700 → 43.40 + 5.00 = **₹48.40**.
- **Reward unit:** 1 reward unit = ₹0.01 equivalent. It is a **non-cash platform credit**. The conversion is stored in configuration (`reward_unit_value_paise = 1`) and versioned with the reward policy.
- **Commission:** `round_half_up(gross_paise × 50 / 10000)`. ₹2,000 → ₹10.00.
- **Behaviour points:** stored as **integer tenths** (10.0 = 100, −2 = −20, +0.1 = +1). This makes +0.1 increments exact.
- **Display:** the UI shows rupees (for example "₹48.40" or "₹129"). Paise are never shown as a raw number (§55).

**The owner must confirm C-001** (the formula wins over the mismatched examples).

## D-008 — Ledger-first data model with enforced immutability · Adopted (PDF §52–§54) + Proposed enforcement
- Every value concept has its **own append-only ledger**: rewards, resale capacity (lots, consumptions, reservations, adjustments), referral commissions, seller entitlements/settlements, behaviour events, penalties and adjustments.
- Balances are **derived**, via views or cached projections recomputed from the ledgers.
- **Enforcement:**
  - The application DB role has `INSERT`/`SELECT` only on ledger and audit tables.
  - `UPDATE`/`DELETE` are revoked.
  - A trigger rejects updates and deletes as a second line of defence.
  - Corrections are reversal entries (`reversal_of`) or adjustment entries.
- Status progressions on ledger items (for example commission PENDING → CONFIRMED) are recorded as **new status-event rows**, not row mutation. The exception is narrowly scoped mutable projection tables that are rebuildable from events.

## D-009 — Super-admin "overwrite" implemented as a set-to-target adjustment · Superseded by D-039 (owner decision, P2)
The super admin chooses a target value, for example "set this user's available resale capacity to ₹X". The backend then, in one transaction:
1. locks the user's ledger scope and computes the current derived value
2. writes an immutable adjustment entry `delta = X − current`, carrying `old_derived_state`, `new_derived_state`, the mandatory reason, the case/ticket ID, the actor and a timestamp
3. writes an audit log entry

Step-up MFA is required. The result looks like a direct overwrite to the super admin while history stays intact (§37, §38, §52, §67).
**Alternative:** literal SQL `UPDATE`. Rejected, because it destroys history and contradicts four other sections.

## D-010 — Support message edits create revisions · Proposed — owner decision required (C-005)
- `support_messages` rows are immutable. An admin "edit" inserts a `support_message_revisions` row.
- The user sees the latest revision with an "edited" marker.
- Admins and auditors see every revision.
- Each edit writes an audit entry.

## D-011 — Super Admin bootstrap and recovery · Proposed — owner decision required (Q-020)
**Risk addressed.** "The first person to open the panel becomes Super Admin" would let anyone who finds the URL take control.
**Decision.**
1. A **one-time bootstrap token** is generated by a deliberate operator action: a CLI/Cloud Run job run by the project owner. It is stored only in Secret Manager, expires within hours and is single-use.
2. The first-open screen demands that token. The super admin then:
   - verifies a **Google account (Gmail) via Google Sign-In/OIDC**
   - verifies a **phone number via OTP**
   - sets a username and an Argon2id-hashed password
   - enrols a **TOTP or passkey** as an additional factor
3. After bootstrap the endpoint is permanently disabled. A DB flag is set and a unique constraint allows only one SUPER_ADMIN account.
4. **Recovery** (forgotten username or password):
   - requires **both** Google-account verification and phone OTP
   - then a cooling-off delay, for example 24 hours, with alerts sent to both channels
   - is fully audited
   - username reminders go only to the verified email

**Alternative.** Email OTP instead of Google Sign-In. This needs an email-sending provider (a credential for later).

## D-012 — Admin recruitment by invitation and approval · Proposed (Q-021)
1. The super admin creates an **invitation** that specifies the role, the invitee's email/phone and an expiry.
2. The invitee sets their **own** password and MFA. The super admin never sees it.
3. The account stays `PENDING_APPROVAL` until the super admin **verifies the admin's UID** and approves it. This is the PDF's "Super admin will verify admin's UID and password", met without sharing passwords.
4. Only the super admin can suspend, restore or change the role of admins.
5. Every step is audited.

## D-013 — Admin web application · Proposed
- A separate application in `/admin-web` on a separate domain and a separate Cloud Run service (`admin-api`) with its **own service account**.
- It is never part of the consumer APK (§35, §61).
- **Protection layers:**
  - **Identity-Aware Proxy** in front, restricted to invited admin Google identities
  - application login with password + MFA
  - RBAC checked on every endpoint
  - step-up re-authentication for sensitive actions
  - short session timeout
  - strict CSP and anti-CSRF measures
- It must be responsive (PC + phone, §35).
- **Technology:** React + TypeScript (Vite SPA).

**Reason.** It uses the most mature web-security tooling (CSP, sanitization, testing).
**Alternative.** Flutter Web, for code reuse with the mobile app. It gives weaker control over the DOM, CSP and accessibility.

## D-014 — Asynchronous jobs and timers · Proposed
- **Transactional outbox** (D-033) → dispatcher → **Pub/Sub** topics (notifications, media processing, fraud scoring, certificate generation).
- **Cloud Tasks** schedules per-order timers at 12 h, 48 h and every further 24 h (§17). Each task re-reads the order state and does nothing if it has been resolved.
- **Cloud Scheduler** runs a periodic **sweeper** that finds overdue orders or expired locks that a lost task may have missed.
- Idempotency is guaranteed by `UNIQUE(order_id, rule_code, step_no)` on behaviour events and by state-transition guards.

## D-015 — Resale capacity model configuration and lifecycle · Adopted (PDF §12) + Proposed lifecycle (C-012)
- Config key `resale_capacity.model` = `ITEM_BOUND` (default) | `POOLED`. POOLED is only effective when `FEATURE_FLAG_POOLED_RESALE_CAPACITY = true`. Both models are implemented and tested. The active model is snapshotted onto every listing and sale.
- **Lifecycle:**
  1. **Reserve** capacity when a resale listing is published (`resale_capacity_reservations`).
  2. **Consume** it on a verified sale (`resale_capacity_consumptions`, deterministic FIFO by `lot.created_at, lot_id` for POOLED; the item's own lot for ITEM_BOUND).
  3. **Release** it on cancellation or expiry.

  The sum of active reservations and consumptions can therefore never exceed capacity. Concurrency is controlled with `SELECT … FOR UPDATE` on the user's capacity scope.
- Whether capacity caps ORIGINAL listings is **not decided** (C-011).

## D-016 — Discovery and search · Proposed — owner decision required (C-006)
- The Buy tab shows a **server-randomized feed** of eligible listings inside the selected price band. A fresh seed per refresh gives a random order that is still stable when paging.
- Available filters: category, licence type and "resale permitted".
- **No free-text search box** and no seller username or display name on cards.
- The detail page shows a non-identifying creator summary (for example rating and member-since) rather than the username.
- PostgreSQL FTS + `pg_trgm` (§27) is still used for **admin/moderator search** and for the duplicate-title risk signal.
- If the owner prefers the §25/§27 search bar, the feature can be switched on through a feature flag without a schema change.

## D-017 — V1 transaction verification = manual review adapter · Proposed (Q-029)
- `TransactionVerificationService` has one active adapter, `ManualReviewAdapter`. It never returns "verified" on its own. Every order with both evidence packages goes to `UNDER_REVIEW` in the admin queue.
- **Automated pre-checks create risk signals** that sort and prioritise the queue. They never approve anything:
  - amount claimed ≠ order amount
  - UTR format invalid
  - UTR already used on another order
  - an evidence file hash reused
  - an evidence timestamp before order creation
  - buyer–seller relationship signals (D-018, §41)
- Future adapters (`BankReconciliationAdapter` etc.) go behind the same interface and are enabled per config only when an authorized source exists (§16).

## D-018 — UTR uniqueness and evidence reuse detection · Proposed
- UTRs are normalized (trimmed, upper-cased, digits/letters only).
- A partial unique index guarantees that a UTR can be linked to **at most one COMPLETED order**.
- A UTR submitted on several orders, or an evidence file hash reused, raises a high-severity fraud signal.
- Evidence files are hashed (SHA-256) and perceptually hashed, which catches edited screenshots of the same image.

## D-019 — On-device protection of Owned Things · Proposed (§30, §45)
- Content keys are generated per content session and wrapped by an **Android Keystore** key (hardware-backed where available).
- The cache lives in app-private storage and is encrypted with AES-GCM.
- `FLAG_SECURE` is set on viewer screens (blocks screenshots and screen recording).
- There is no exported `FileProvider` and no share/open-with intents. Only the in-app PDF renderer and the Media3/ExoPlayer encrypted data source are used.
- Visible watermarks overlay the UID/order and, where practical, invisible forensic watermarks are applied server-side (Q-034).
- The app refuses to open content without a fresh server authorization (`open-session`, short TTL).
- Revocation is enforced on sync.
- **Future option:** Widevine DRM for video.

## D-020 — Search technology · Adopted (PDF §2, §27)
PostgreSQL full-text search (`tsvector`) + `pg_trgm`, with indexes on category, price, status, licence and `created_at`. Unpublished, rejected and frozen content is never searchable. A dedicated search engine comes only if scale requires it.

## D-021 — Infrastructure as code and environments · Proposed (§84)
- Terraform in `/infra`.
- **Separate GCP projects** for `dev`, `staging` and `prod`, each with separate databases, buckets, secrets, Firebase projects/FCM configs and admin accounts.
- Terraform state lives in a locked GCS bucket.
- Nothing is applied until the owner explicitly authorizes cloud work.

## D-022 — No long-lived credentials · Proposed (§46, §69–§71)
- **No service-account JSON keys at all.** Cloud Run services use attached service accounts. CI uses Workload Identity Federation.
- Cloud SQL uses **IAM database authentication** through the Cloud SQL connector over private IP, so there are no DB passwords where possible. Where passwords are unavoidable (for example the migration role), they live in Secret Manager.
- The Firebase Admin SDK uses the Cloud Run service identity.
- Secrets are read at runtime from Secret Manager. Local development uses emulators and a git-ignored `.env.local` containing only non-production values.

## D-023 — Identifier formats · Proposed
- **Internal primary keys:** UUIDv7, which is time-ordered and index-friendly.
- **Public identifiers:** prefix + random Crockford Base32, for example `USR7F42K91Q`, `ORD-…`, `LIC-…`, `TKT-…`, `ADJ-…`, `CASE-…`, `REF-…`. They are non-sequential, so they cannot be enumerated.
- Public IDs are unique-indexed. Internal UUIDs are never needed by the client.

## D-024 — Referral sequencing and accountability evaluation · Proposed (C-007)
- `referrals` has `UNIQUE(referred_user_id)` (one referrer), `CHECK(referrer ≠ referred)`, no update grants (immutable) and `sequence_no` per referrer, assigned under a row lock.
- A worker re-evaluates the referrer's rules on every qualifying BLOCKED/FROZEN status event of a referred user:
  - `count_distinct_blocked ≥ 10`
  - "first N" and "N consecutive" windows, with parameters taken from `referral_accountability_policy`
- The worker **creates cases only**. Freezing is an admin decision (§21A: "Admin will control from there").

## D-025 — Database organization and tamper-evident audit · Proposed
- One PostgreSQL instance per environment, split into schemas `core`, `ledger`, `audit`, `ops` (outbox, idempotency, jobs).
- `audit.audit_logs` is append-only (D-008). Each row stores `prev_hash` and `row_hash`, a SHA-256 hash chain, which makes silent edits detectable.
- A periodic job verifies the chain and exports daily digests to a locked, versioned GCS bucket with a retention policy.

## D-026 — Notification channel policy · Proposed — owner decision required (C-010)
- Every notification is written to the in-app **message box** (inbox).
- **FCM push** is sent only for events §80 does not mark "only in the app's side corner message box": payment verified, payment evidence submitted, payment failed, product sold.
- Push text never contains amounts, UTRs or bank details (§80). It says "You have an update on order ORD-…".
- Support replies go to the inbox only, following §80.

## D-027 — Phone-number protection · Adopted (PDF §3) + Proposed mechanism
- E.164 normalization uses `phonenumbers` (libphonenumber).
- `phone_encrypted` uses AES-256-GCM **envelope encryption** with a Cloud KMS key-encryption key.
- `phone_lookup_hash` = HMAC-SHA256 over E.164, with the key held in Secret Manager and versioned so it can be rotated.
- `phone_last4` is stored in plaintext for the UI.
- Decryption is limited to a small audited service function, for example admin identity verification.

## D-028 — Rate limiting and abuse control · Proposed (§49)
- **Edge:** Cloud Armor per-IP rules.
- **Application:** Redis token buckets (Memorystore) per user, device, phone hash and endpoint class.
- OTP start, evidence upload and cancellation get the tightest limits.
- The §17 cancellation rule (> 4 cancels per hour) is **business logic in PostgreSQL**, counted from `order_cancellations`, not only a rate limit.

## D-029 — Order locking via database constraints · Proposed (§17, §56)
- A partial unique index on `orders(listing_id) WHERE status IN ('ORDER_LOCKED','AWAITING_EVIDENCE','VERIFYING','UNDER_REVIEW','FROZEN')` guarantees at most one active order per single-unit listing. This depends on Q-016.
- Lock expiry is set by `lock_expires_at` plus the timer/sweeper (D-014).
- Redis is never the sole lock authority.

## D-030 — Reward override permissions · Proposed — owner decision required (C-004)
- ADMIN may **lower** reward rates, globally or per product, listing or order.
- Only **SUPER_ADMIN** may set a rate **above** the configured global maximum. This requires a reason, an expiry and step-up MFA.
- Every override stores the §10 fields and writes an audit entry.
- The order stores a **snapshot** of the reward config at creation (§14).

## D-031 — Consumer capabilities vs staff RBAC · Proposed (C-008)
- Consumer accounts get **capabilities**: `can_buy`, `can_sell`, `can_create`, gated by terms acceptance, account status and behaviour restrictions. There is no role picker.
- Staff accounts live in `admin_users` and are completely separate from consumer accounts. Their roles are SUPPORT_AGENT, MODERATOR, FINANCE, ADMIN, SUPER_ADMIN, with a permission matrix defined in SECURITY_MODEL.md.

## D-032 — Configuration classes · Proposed (§39, §89)
- **Public UI config** (banners, section order, announcements, filter ranges, support contact): ADMIN may change it. It is audited and served through `GET /v1/config/public`.
- **Economic config** (reward rate, fixed reward, referral rate, capacity model, fee): versioned **policy** records. Changes need FINANCE/ADMIN + SUPER_ADMIN approval and take effect from a scheduled time. The policy version is snapshotted on each transaction.
- **Security config** (feature flags such as pooled capacity or external payment provider, and limits): SUPER_ADMIN only, with step-up authentication. Enabling pooled capacity in production additionally requires a recorded legal-approval reference.
- Every change records actor, old value, new value, timestamp and reason.

## D-033 — Transactional outbox · Adopted (PDF §58) + Proposed mechanism
- `ops.outbox_events(id, aggregate_type, aggregate_id, event_type, payload, created_at, dispatched_at, attempts)` is written inside the business transaction.
- A dispatcher (Cloud Run job or worker) publishes events to Pub/Sub with at-least-once delivery.
- Consumers are idempotent, using event IDs.

## D-034 — Upload scanning and media isolation · Proposed (§44, §73)
- A dedicated `media-processor` Cloud Run service with its own service account. It reads quarantine and writes processed files only (§70).
- It runs **ClamAV** (self-hosted, so no third-party credential) plus type sniffing by magic bytes, not the file extension.
- Archive handling enforces size, depth and entry-count limits, zip-bomb ratio checks and path-traversal-safe extraction.
- Nothing uploaded is ever executed.
- Fingerprints: SHA-256 for all files; pHash for images; Chromaprint for audio (where practical); keyframe pHash for video (where practical).
- A commercial scanner can be added later behind a `MalwareScanner` interface.

## D-036 — Provisional seller settlement record from order creation · Proposed — owner decision required (C-015)
- The settlement/entitlement row is created in the order-creation transaction with status `PENDING_BUYER_EVIDENCE`. Its amounts are provisional (snapshot of the order amount and fee policy), and it has **no completed proceeds**.
- It moves through the §18 states with every transition recorded in `settlement_events`. The 12 h timer can move it to `FROZEN` (§0A, §17).
- Only the §56 finalization transaction can move it to `VERIFIED`/`COMPLETED`.
- If the order is rejected, cancelled or expired, the row ends in `REJECTED`, and proceeds are never recorded.

**Reason.** This satisfies §17 (freeze before verification), §18 (the pre-verification state list) and §56 ("do not mark seller proceeds as completed" for unverified orders) at the same time.

## D-037 — Reward ledger rows are written only at finalization · Adopted (PDF §0A, §14, §56) — clarification
- No reward ledger row, whether purchase reward or seller ₹5 reward, is inserted before the §56 transaction.
- Ledger status `PENDING` is reserved for post-verification holds (§43 "delay reward confirmation").
- "Reward pending" in the UI comes from the order's reward snapshot.

**Reason.** The audit found that a `PENDING` reward status could be misread as permission to write rewards at order time. That would break "no reward finalized while verification is pending".

## D-035 — Naming: `license` in code, "licence" in UI · Proposed
**Context.** The PDF mixes the spellings (`licenses` table and `/v1/licenses` paths, but `licence_transfer_events` and "Licence" in the UI). It also names overlapping tables: `license_transfers` / `licence_transfer_events` and `payment_attempts` / `payment_evidence_submissions`.
**Decision.**
- Code identifiers, tables and API paths use `license`, matching the PDF's API paths.
- User-facing text uses "licence".
- Transfers use a single table, `licence_transfer_events`, kept as the PDF names it for the current model.
- Manual evidence uses a single table, `payment_evidence_submissions`. `payment_attempts` is reserved for a future provider.

## D-038 — Phase 1 engineering specifics · Approved by owner (P1, 2026-09-25)
Choices P1 needed that D-001/D-002/D-003 leave open. None changes a business rule.
- **Toolchain:** Python 3.12 (`backend/.python-version`), dependencies locked with `uv` (`uv.lock`). uv 0.8.4 is pinned in the Dockerfile and CI to match the owner's machine.
- **Settings:** environment variables prefixed `STRADING_`, no secret defaults, connection URLs held as `SecretStr`. `STRADING_ENV` (`local|test|dev|staging|prod`) is **required**, so a misconfigured service cannot start with local behaviour. In `staging`/`prod`, interactive docs and DEBUG logging are rejected at startup.
- **request_id:** always generated by the server as `REQ-` + ULID (time-ordered, random). A client-supplied `X-Request-ID` is ignored, because clients are untrusted. It is returned in the `X-Request-ID` response header and in every envelope, and attached to every log line.
- **Error envelope additions:**
  - generic codes not in the initial list: `METHOD_NOT_ALLOWED` (405), `PAYLOAD_TOO_LARGE` (413), `INTERNAL_ERROR` (500), `SERVICE_UNAVAILABLE` (503). HTTP 400 maps to `VALIDATION_ERROR`.
  - `VALIDATION_ERROR` may carry `error.details: [{loc, type}]` (at most 20 entries, locations cut to 64 characters). Input values are never echoed.
  - `HTTPException.detail` text is never sent to clients; each code has a fixed public message.
- **Unhandled exceptions:** caught by the outermost request middleware, logged server-side with a masked traceback and the request_id, and answered with `INTERNAL_ERROR`. They are never re-raised.
- **Health:** `GET /health/live` never touches dependencies. `GET /health/ready` runs `SELECT 1` on PostgreSQL and `PING` on Redis for whatever is configured, with a timeout (default 2 s). A failure returns `503 SERVICE_UNAVAILABLE`, and which check failed is logged only. These are infrastructure paths outside `/v1`; the load balancer should not expose them publicly (P12).
- **Logging:** one masked JSON line per record (`severity`, `request_id`, `service`, `env`). Masking works by key name and by pattern (tokens, JWTs, `otp=`, URL credentials, phone numbers and long digit runs keep their last 4 digits, e-mail/UPI local parts). Uvicorn's access log is disabled and replaced by our own, which never logs query strings.
- **Local environment:** root `compose.yaml` with `postgres:16.15-alpine` and `redis:7.2.11-alpine`, all bound to 127.0.0.1. Redis is 7.2 to match Memorystore and its BSD licence. PostgreSQL uses local trust auth, so the repository holds no credentials at all. Emulators sit behind the `emulators` profile: `fake-gcs-server` and the Firebase Auth emulator with an offline `demo-strading` project.
- **Secret scanning:** gitleaks v8.30.1 runs from its Docker image, in pre-commit, CI and `scripts/secret-scan.*`, so nothing is installed on the owner's machine.
- **CI:** GitHub Actions workflow with lint, types, tests (integration tests are mandatory there), OpenAPI drift, pip-audit, bandit, semgrep, image build and gitleaks. It is inactive until the owner connects a remote. Actions are pinned to major tags; pin to commit SHAs when the remote exists.

**Reason.** These are fail-closed defaults for an untrusted-client, financially sensitive system, using mature tools. Each one can be revised without touching business logic.

**Tracked follow-ups (from the owner-approved D-038 review; resolve in the named phase):**
- **P2:** bind a correlation ID for non-HTTP work (outbox dispatcher, workers), because request_id is only set by the HTTP middleware; size `audit_logs.request_id` for at least 30 characters (text or varchar(64)); make readiness reuse the application's database engine instead of its own pool; raise `IDEMPOTENCY_KEY_REUSED` as its own `AppError` (it shares HTTP 422 with `VALIDATION_ERROR`).
- **P2/P12:** require `STRADING_DATABASE_URL` in `staging`/`prod`. Readiness currently skips unconfigured dependencies and would report "ready".
- **P3:** decide whether a Redis outage fails open or closed (D-028) and align readiness; add `retry_after` to the error body for `RATE_LIMITED`; refuse `FIREBASE_AUTH_EMULATOR_HOST` outside `local`/`test` with a startup assertion; start the separate security log stream (§68).
- **P4:** `fake-gcs-server` enforces no access control, so "direct object URLs fail (emulator)" cannot be proven locally. Record this as an open question before P4: test that the API never returns raw URLs, and prove bucket privacy on real GCS in staging (P12).
- **P5:** add `max_allowed` to the error body for `PRICE_LIMIT_EXCEEDED`.
- **P6:** decide how UTRs appear in logs (masked, hashed or full); the digit-run mask currently shows only the last 4. Start the payment log stream (§68).
- **P8:** fraud log stream (§68).
- **P12:** Cloud Error Reporting log format; map health endpoints to Cloud Run startup/liveness probes; keep `/health/*` off the public load balancer; pin CI actions to commit SHAs; set up image/dependency update automation.

## D-039 — Super-admin adjustments: set-to-target or delta, and "delete" hides from the admin panel only · Owner decision (P2, 2026-09-26) — supersedes D-009, resolves C-003
The owner decided how §37's "direct overwrite" works:
- The super admin can **enter the value they want** (set-to-target) **or increase/decrease** by an amount (delta).
- The backend writes a **new adjustment row** for the difference, in one transaction, with the before/after derived values, the mandatory reason, the case or ticket ID, the actor and the time. It also writes an audit entry. Step-up authentication and the §37 second-admin approval for high values still apply (P3/P10).
- **Deleting an adjustment hides it from the admin panel's views only.** The adjustment row and its effect on the balance **stay in the backend and on the user's side**; the user's balance does not change. The hide action is itself recorded (actor, time, reason) and audited, so the history stays intact.
- Nothing is ever erased or rewritten, so this fits §38, §52, §54, §67 and D-008.

**Implementation:** the adjustments ledger (P9) and the admin panel (P10). The P2 ledger base supports this unchanged: adjustments are ordinary append-only entries, and "hidden in admin views" is a separate append-only visibility record.
**Owner clarification (2026-09-26, P2 review):**
- "Delete" means **hide the adjustment from the normal admin-panel views only**. The adjustment stays effective and is never removed from the underlying ledger, the history or the user's side.
- **Only SUPER_ADMIN can see hidden adjustment entries.** Every other admin role sees them neither in lists nor in per-user views.
- **SUPER_ADMIN can unhide** a hidden adjustment.
- **Hiding and unhiding are each audited** (actor, time, reason), as new append-only visibility records. The historical adjustment is never erased or rewritten.

## D-040 — 1 reward point = ₹1, stored exactly, shown with two decimals · Owner decision (P2, 2026-09-26) — amends D-007, resolves Q-004 and C-001
- **Reward unit:** **1 reward point = ₹1** (`reward_unit_value_paise = 100`), replacing D-007's ₹0.01. It is still a **non-cash platform credit**.
- **Storage:** reward amounts are stored exactly in **paise** (BIGINT), so fractional points are never lost: ₹700 → 4840 paise → **"48.40 points"**. Display always shows two decimals (Indian digit grouping).
- **Formula (C-001):** the formula `round_half_up(price × 6.2%) + ₹5` is authoritative; the PDF's mismatched examples are typos. Expected values: ₹2,000 → ₹129.00; ₹700 → ₹48.40; ₹5,000 → ₹315.00.
- The rest of D-007 is approved unchanged: paise, basis points, round half up (symmetric for negatives), behaviour points in tenths, no floats.
- Implemented in `backend/src/strading/domain/money.py` (P2).

## D-041 — Phase 2 engineering specifics · Approved by owner (P2, 2026-09-26)
Choices P2 needed that D-008, D-023, D-025, D-032 and D-033 leave open. None changes a business rule.
- **Database roles:** NOLOGIN group roles `strading_migrator` (owns every schema and object), `strading_app`, `strading_admin`, `strading_readonly`. Migration 0001 creates them if missing. Downgrade keeps them, because roles are cluster-wide. Login identities join a group role: IAM users in the cloud (P12), local users in development (`strading_api`, `strading_admin_api`, `strading_reporting`, created by `strading.tools.local_db_users`, which refuses to run outside `local`/`test`).
- **Privileges:**
  - Ledger, audit and configuration tables grant writers `SELECT, INSERT` only.
  - The consumer API may append audit rows but not read them.
  - Configuration is read-only for the consumer API; only the admin role writes it.
  - `ops.idempotency_keys` and `ops.outbox_events` allow UPDATE only on bookkeeping columns (column-level grants). No application role may DELETE there.
  - Reporting cannot read stored idempotent responses.
  - Application roles cannot create objects in any schema.
- **Append-only enforcement:** GRANTs first, then `ops.forbid_mutation()` triggers on UPDATE, DELETE and TRUNCATE, which stop even the owner (D-008).
- **Audit chain (D-025):** a SECURITY DEFINER `BEFORE INSERT` trigger takes a transaction-scoped advisory lock and assigns `chain_position`, `prev_hash`, `row_hash` and `created_at` (clock time), overwriting any client value. The hash is one SQL function (`audit.compute_row_hash`, with timestamps as epoch microseconds), used by both the trigger and the verifier. All audit inserts are serialized; that is acceptable at audit volume. The verifier detects edits, deleted and inserted rows; tail truncation or a full superuser rewrite needs the daily digest export (P12).
- **Idempotency (§57):**
  - The key is claimed with `INSERT … ON CONFLICT DO NOTHING` **inside the business transaction**, so the key, the effect and the stored response commit together.
  - A concurrent duplicate waits, then replays the stored response (`Idempotent-Replayed: true`).
  - The same key with a different body returns `422 IDEMPOTENCY_KEY_REUSED`.
  - A duplicate waiting longer than 10 s returns `409 CONFLICT_STATE`.
  - A failed operation does not consume its key.
  - Keys are UUIDs, scoped by principal and logical endpoint. The fingerprint is SHA-256 over method, endpoint and canonical JSON.
  - Idempotent responses are rendered with sorted keys, so replays are byte-identical.
  - Retention is 7 days by default (`STRADING_IDEMPOTENCY_RETENTION_HOURS`).
- **Outbox (D-033):**
  - Events are written in the business transaction.
  - Dispatch uses `FOR UPDATE SKIP LOCKED`, so parallel dispatchers never double-publish.
  - After 10 failed attempts an event is parked, and only the error *type* is stored.
  - Payload keys that look like secrets are rejected.
  - Each event stores the originating request/correlation ID.
  - Phase 2 has only a logging publisher; Pub/Sub comes in P12.
- **Runtime configuration (D-032):**
  - Append-only and versioned, with `*_current` views; future `effective_from` versions do not apply early.
  - Changes are serialized per key with advisory locks, always in the order pooled flag → capacity model.
  - Only known flags and keys are accepted, each with a fixed class and a mandatory reason. Missing flags read as off.
  - `resale_capacity.model` can be `POOLED` only while the pooled flag is on, and the flag cannot be switched off while the model is `POOLED`.
  - Enabling pooled capacity in `prod` needs a legal-approval reference.
  - Seeds: both flags off, model `ITEM_BOUND`, each with an audit row.
- **Identifiers (D-023):** internal keys are UUIDv7 generated by the application. Public IDs are `PREFIX-` + 12 Crockford Base32 characters (60 random bits, e.g. `ORD-7F42K91QXM3A`), from a fixed prefix registry, normalized on input (O→0, I/L→1). Non-HTTP work uses `JOB-` + ULID correlation IDs via `correlation_scope()`.
- **Ledger base (D-008):** `LedgerEntryMixin` with `reversal_of` UNIQUE, so an entry is reversed at most once, even under concurrency. Reversing a reversal is refused. Balances are derived through `sql_helpers.balance_view`. Migrations reuse the `sql_helpers`, whose emitted SQL must never change.
- **Settings:** `STRADING_DATABASE_URL` is required in `staging`/`prod`. New settings: `STRADING_DATABASE_POOL_SIZE` (5) and `STRADING_IDEMPOTENCY_RETENTION_HOURS` (168). Migrations use a separate `STRADING_MIGRATION_DATABASE_URL`.
- **Local stack:** `compose.yaml` runs a one-shot `migrate` service (Alembic to head, then local users) before the API. The API connects as `strading_api`, a member of `strading_app`, so local development exercises the same least-privilege rules.

**Resolved D-038 follow-ups (P2):**
- `JOB-` correlation IDs for non-HTTP work.
- `audit_logs.request_id` is varchar(64).
- Readiness reuses the app's single database engine.
- `IDEMPOTENCY_KEY_REUSED` is its own code, with an explicit status map.
- The database URL is required in staging/prod.

**New tracked follow-ups:**
- **P3/P6:** encrypt stored idempotent responses for sensitive endpoints (KMS).
- **P3:** replace the test principal resolver with the authenticated principal.
- **P8/P12:** a cleanup job for expired idempotency keys, and alerting on parked outbox events.
- **P9/P10:** implement D-039 hiding in the adjustments ledger and admin panel.
- **P12:** daily audit-digest export, and the Pub/Sub publisher.
