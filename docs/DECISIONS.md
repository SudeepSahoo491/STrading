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

## D-005 — Authentication and sessions · Approved by owner (P3 prerequisites, 2026-09-26), except device binding (D-004); see D-042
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

**Owner approval (2026-09-26).** Approved:
- the backend-owned session architecture: Firebase Authentication proves the phone/OTP identity, and the backend is the authority for logged-in state, sessions, logout, revocation and suspicious-session invalidation
- short-lived access tokens
- rotating refresh tokens with reuse detection
- a 30-day refresh-token lifetime (D-042)

**Not approved by this entry:** binding refresh tokens to `device_public_key`, and the proof-of-possession signature. Both belong to D-004, which stays **Proposed** and is tracked separately (D-042).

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
- **Public identifiers:** prefix + random Crockford Base32. They are non-sequential, so they cannot be enumerated. **The exact format is set by D-041 (approved):** `PREFIX-` + 12 characters, for example `USR-7F42K91QXM3A`, `ORD-…`, `LIC-…`. The PDF's `USR7F42K91Q` (§3) is an illustrative example ("e.g."), not a format rule.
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

## D-031 — Consumer capabilities vs staff RBAC · Approved by owner (P3 prerequisites, 2026-09-26) — resolves C-008
- Consumer accounts get **capabilities**: `can_buy`, `can_sell`, `can_create`, gated by terms acceptance, account status and behaviour restrictions. There is no role picker.
- Staff accounts live in `admin_users` and are completely separate from consumer accounts. Their roles are SUPPORT_AGENT, MODERATOR, FINANCE, ADMIN, SUPER_ADMIN, with a permission matrix defined in SECURITY_MODEL.md.

**Owner approval (2026-09-26):**
- Consumers have capabilities, not selectable roles. Account state, terms acceptance and any applicable restrictions control them. §4's CUSTOMER, SELLER and CREATOR are read as the capabilities `can_buy`, `can_sell` and `can_create`.
- Staff identities are separate from consumer accounts and use the documented staff role model above, including FINANCE (§36).
- The detailed FINANCE permission matrix is left to P10, as documented. The matrix in SECURITY_MODEL.md stays a proposal until then.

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

## D-042 — Session token lifetimes, and device binding kept under D-004 · Engineering decision approved by owner (P3 prerequisites, 2026-09-26) — amends D-005
**Context.** D-005 set a lifetime for the access token (about 10 minutes) but not for the refresh token. Q-018 listed token lifetimes as unset. D-005's device binding depends on D-004, which is not approved.
**Decision.**
- **Refresh-token lifetime: 30 days.** This is the initial documented engineering choice. It is a backend setting, not a client value, and any change is recorded as a new decision.
- **Access-token lifetime:** short-lived, about 10 minutes (D-005).
- **Rotation:** every refresh issues a new refresh token and invalidates the one presented.
- **Reuse detection:** presenting an already-rotated refresh token revokes the whole session family. It is recorded as a security audit event.
- **Revocation:** logout, per-session revoke and suspicious-session invalidation end the session on the server immediately (§48).
- **Device binding stays separate.** Binding refresh tokens to a Keystore-held key, and the proof-of-possession signature on refresh and sensitive endpoints, are **part of D-004, which remains Proposed**. They are not treated as approved here. Until D-004 is decided:
  - P3 builds rotation, reuse detection and revocation without device proof-of-possession
  - the device-proof mechanism is a tracked follow-up; if D-004 is approved it is added as an additive change (a new session column plus a request check)
  - Play Integrity verification is still built in P3, because §45 requires it in its own right. Which endpoints require it stays as D-004 proposes until D-004 is decided.

**Owner confirmation (P3 start, 2026-09-26).** The 30 days are measured **from each successful refresh-token rotation**. Each rotated token gets a fresh 30-day expiry, so a session stays alive while it is refreshed at least once every 30 days. There is no absolute maximum session age. The lifetime affects only the session. It never affects account existence or the one-account-per-phone rule.

**Tracked follow-ups:**
- **D-004:** device-bound refresh tokens and proof-of-possession (owner decision).

## D-043 — Username rules · Owner decision (P3 prerequisites, 2026-09-26) — resolves Q-035
**Owner decision:**
- A username is **required during initial sign-up**. No account exists without one.
- Usernames are **unique**, and uniqueness is **case-insensitive**.
- **Length:** 3–30 characters.
- **Allowed characters:** ASCII letters, digits and underscore.
- The username **must begin with a letter**. As a pattern: `^[A-Za-z][A-Za-z0-9_]{2,29}$`.
- **Normal users cannot change their username** after the account is created.
- An authorized admin or the Super Admin may rename a username **only through an audited administrative action**. The admin panel and the action itself are built in P10.

**Engineering consequences (proposed, for owner review):**
- **Database:**
  - `core.users.username` is `citext NOT NULL UNIQUE`, with a `CHECK` constraint on the pattern.
  - The value is stored as entered and compared case-insensitively, so `SudeepDev` and `sudeepdev` cannot both exist.
  - The consumer API's database role gets no `UPDATE` on `username`, so "users cannot change it" is also enforced by the database. Only the admin role can rename.
- **Sign-up flow (amends D-005 step 3).** The backend learns whether a phone is new only after the OTP is verified, so the username cannot be collected earlier without revealing whether a number is registered. Therefore:
  - For an existing phone, `POST /v1/auth/verify` logs in as before.
  - For a new phone, it creates **no account**. It returns `REGISTRATION_REQUIRED` with a short-lived, single-use sign-up ticket bound to the verified phone.
  - `POST /v1/auth/register {signup_ticket, username, referral_code?}` then creates the user, the auth identity and the first session in **one transaction**. `UNIQUE(phone_lookup_hash)` still guarantees one account per phone.
  - A taken username returns `409 USERNAME_UNAVAILABLE`. Validation errors never echo the input.
- **Admin rename (P10):** the action needs a reason, and writes the old value, the new value and the actor to the audit log.

**Not decided by this entry:**
- **Reserved names:** whether names such as `admin`, `support` or `strading` are blocked (Q-039).
- **Licences:** a username can change through an admin rename, and §6 associates the licence with the buyer's UID and username. Whether licences store a snapshot of the username at issue, or show the current one, is left to the licence phase (tracked follow-up, P5/P6).

## D-044 — Consumer authentication is OTP-only in V1 · Owner decision (P3 prerequisites, 2026-09-26) — resolves Q-010
- Consumer sign-in and recovery use **phone OTP only** in V1, matching §3's "Preferred V1 model".
- **No consumer passwords in P3:** no password column, hashing library, or change or reset endpoints.
- §59's `POST /v1/auth/password/change` is **not implemented in V1**. The route is not registered.
- §48's "change password" step-up case does not apply to consumers in V1.
- Consumer passwords may be added later as an **additive** feature, through a new owner decision that follows §3's rules: Argon2id hashes only, reset only after phone OTP, recent authentication for a change, rate limits, and older sessions invalidated.
- **Staff passwords** (§36, D-011, D-012) are unaffected and are still built in P10.

## D-045 — Phase 3 engineering specifics · Approved by owner (2026-09-26), except the cloud phone-key custody model (item 14, open for P12)
Choices P3 needed that D-005, D-027, D-028, D-031, D-042, D-043 and D-044 leave open. None changes a business rule.
- **Tables (migration `0005_identity_and_sessions`):**
  - `core.users`, `core.user_auth_identities`, `core.devices`, `core.user_sessions`, `core.refresh_tokens`, `core.auth_challenges`, `core.consent_records`.
  - A session is one row per signed-in device (the refresh-token family). Each refresh token is its own row in `refresh_tokens`. Rotation marks the presented row `rotated_at` and inserts its successor, so a rotated token coming back is detected as reuse.
  - The login nonce and the sign-up ticket share `auth_challenges` (`kind` = `LOGIN_NONCE` or `SIGNUP_TICKET`). Only SHA-256 hashes of these secrets are stored.
  - `citext` gives the case-insensitive unique username. The pattern `CHECK` runs on `username::text`, because the citext regex operator is case-insensitive and case folding could let look-alikes such as the Kelvin sign or long s match `[A-Za-z]`. The database rejects both (tested).
- **Privileges** (the D-041 pattern):
  - No role can DELETE identity rows.
  - The consumer API may INSERT and SELECT `users` but never update it. Only the admin role may update `username`, `status` and `updated_at` (P10).
  - Updates on sessions, refresh tokens, challenges and devices are column-level bookkeeping only.
  - Reporting cannot read phone ciphertext, lookup hashes, token or challenge hashes, or device fingerprints.
  - The admin role cannot read refresh tokens or challenges.
  - `consent_records` is append-only.
- **Tokens:**
  - The access token is an ES256 JWT (`typ: at+jwt`, `kid`), 10 minutes by default (`STRADING_ACCESS_TOKEN_TTL_SECONDS`). It carries only `sub` (the user's public ID) and `sid` (the session's public ID, new prefix `SES`). The session and user are re-read on every request, so revocation is immediate without a deny-list.
  - Refresh tokens, nonces and tickets are 256-bit random values with the type prefixes `rt_`, `ln_` and `st_`.
  - The nonce and the ticket live 10 minutes each (settings).
  - Two concurrent refreshes with the same token count as reuse and revoke the session (strict D-042). An app must not retry a refresh in parallel.
- **Sign-up contract (D-043):** `verify` returns `outcome: REGISTRATION_REQUIRED` with a sign-up ticket for a new phone. `register` creates the user, auth identity, device and session in one transaction. Unique-violation mapping: username → `409 USERNAME_UNAVAILABLE`; phone or Firebase UID → `409 CONFLICT_STATE`. A failed register rolls back and keeps the ticket usable, so the user can pick another name.
- **Firebase verification:**
  - The production verifier checks RS256 against Google's public `securetoken` keys, then issuer, audience, expiry, `iat`, `auth_time`, subject, `sign_in_provider = phone` and `phone_number`.
  - The emulator verifier accepts the Firebase Auth emulator's unsigned tokens only when `STRADING_FIREBASE_AUTH_EMULATOR=true`. Settings refuse that, and any `FIREBASE_AUTH_EMULATOR_HOST`, outside `local`/`test` (closes the D-038 follow-up).
  - A Firebase UID already linked to a different account is refused and logged.
  - **Not yet done:** Firebase's own revocation and disabled-user check. It needs Admin API credentials through workload identity (P12). Backend sessions remain the revocation authority meanwhile.
- **Play Integrity (§45):**
  - Required on `start`, `verify`, `register`, `refresh` and `step-up`.
  - The development stub accepts only the token `stub-pass`. Settings refuse it in `staging`/`prod`.
  - The real Play Integrity API verifier needs a cloud identity (P12). Until then `STRADING_INTEGRITY_MODE=play` leaves authentication unavailable (fail closed).
- **Phones (D-027):**
  - libphonenumber normalizes to E.164. The allowed regions follow A-001 (India only by default).
  - Storage is AES-256-GCM (random 96-bit nonce, purpose-bound associated data), HMAC-SHA256 as the lookup hash, and the last four digits. Key versions are stored with each value.
  - Locally the keys come from `.env.local` (API run on the host) or, for Docker Compose, the `local-keys` volume (D-046), both generated by `strading.tools.local_keys`, which never replaces or prints existing keys. In test runs the keys are random per process. **Cloud key custody is not decided** (item 14, Q-042, P12). A cached KMS-wrapped data key was proposed, but it would let the consumer API decrypt phones, while D-027 limits decryption to an audited function.
- **Rate limits (D-028):**
  - Fixed one-hour windows in Redis, keyed by hashed identities: `start` 5 per phone; `start`, `verify` and `register` 300 per IP address (generous, because of carrier-grade NAT); step-up 10 per user.
  - **Redis outage policy: fail closed** for authentication (`503`), aligned with readiness (closes the D-038 follow-up).
  - `RATE_LIMITED` carries `retry_after_seconds` and a `Retry-After` header (closes the D-038 follow-up).
  - The in-memory limiter is for local and test runs only.
- **Availability:**
  - If a required auth setting is missing (keys, Firebase project, a real integrity verifier, Redis outside local/test), authentication endpoints answer `503` and `/health/ready` fails. Only setting *names* are logged.
  - Compose's API reads the optional `backend/.env.local` (git-ignored). *Superseded by D-046: compose generates local-only keys in a volume.*
- **Capabilities and terms (D-031, §0A):**
  - Capabilities are derived on every request from status (`ACTIVE` only), accepted consents and restrictions (P8).
  - Which documents each capability needs, and their current versions, come from the versioned policy `consent.requirements`, published through runtime configuration. The code holds no document list or version.
  - **With no published policy, every capability is off** and gated endpoints answer `503`. A malformed policy also fails closed.
  - A new document version requires acceptance again.
  - Non-active accounts can still sign in (the app shows the restricted screen) but have no capabilities. `DELETED` accounts cannot sign in.
- **Step-up (§48):** `POST /v1/auth/step-up` needs a Firebase ID token for the same phone with `auth_time` within 5 minutes. It records `step_up_at` on the session, and `require_step_up` accepts it for 5 minutes (settings).
- **Errors added:** `SESSION_REVOKED` (401), `STEP_UP_REQUIRED` (403), `INTEGRITY_CHECK_FAILED` (403), `TERMS_NOT_ACCEPTED` (403), `ACCOUNT_RESTRICTED` (403), `USERNAME_UNAVAILABLE` (409), `SIGNUP_TICKET_INVALID` (401).
- **Security log stream (§68):** logger `strading.security` with `log_stream="security"` (closes the D-038 follow-up). Security events are also audited in the hash chain: account created, login, logout, session revoked, refresh-token reuse, step-up, consent accepted. Token refreshes are not audited, because of audit volume.
- **Object-level authorization (§50):** `strading.auth.authz` puts the owner condition in the SQL `WHERE`. Another user's object answers `404`, like a missing one.
- **Idempotency (P2 change, documented):**
  - `strading.auth.dependencies.authenticated_principal` is the real `PrincipalResolver` (closes the D-041 follow-up).
  - The idempotency dependency now authenticates **before** validating the `Idempotency-Key` header, so anonymous callers get `401`, not `422`.
  - Replay, fingerprint and scoping semantics are unchanged.
- **New device:** the first sign-in from a new installation emits the outbox event `user.new_device_sign_in` (§80 security alert, delivered in P9).

**Review (P0→P3 audit, 2026-09-26).**
- **Restates explicit owner approvals** (no new approval needed):
  - backend-owned sessions, with Firebase only proving the phone (D-005);
  - short-lived access tokens (about 10 minutes, per D-005's approved text);
  - rotating refresh tokens with reuse detection, lasting 30 days from each successful rotation (D-042);
  - no device proof-of-possession while D-004 is proposed;
  - the D-043 username rules, now also enforced by the database;
  - capabilities controlled by account state, terms and restrictions, with no role picker, and separate staff identities (D-031);
  - OTP-only consumer authentication (D-044).
- **Put to the owner for approval** (outcome below):
  - the sign-up ticket and `/v1/auth/register` contract;
  - parallel refreshes counting as reuse;
  - the rate-limit numbers and the fail-closed Redis policy;
  - the integrity stub and emulator as startup settings;
  - non-active accounts can sign in without capabilities;
  - the consent-policy mechanism (content still open in Q-040);
  - the 5-minute step-up window;
  - the new error codes;
  - authenticating before the idempotency key check (a P2 change);
  - the table and grant layout.

**Tracked follow-ups:**
- **P12:** the Play Integrity API verifier; Firebase revocation and disabled-user checks through workload identity; KMS signing for access tokens (with `kid` rotation); the phone-key custody model (**open**, Q-042); the Secret Manager HMAC key; trusted proxy headers for client IP addresses; the `citext` extension needs a migration identity allowed to create trusted extensions on Cloud SQL.
- **P6:** encrypt stored idempotent responses for sensitive endpoints (moved from P3, because no P3 endpoint is idempotent).
- **P7:** capture the referral code at registration (Q-019). **P8:** behaviour restrictions and blocking cases feed `restricted_capabilities`; a behaviour account is created at sign-up.
- **P8/P12:** a cleanup job for expired `auth_challenges` and rotated or expired `refresh_tokens`.
- **P10:** the audited admin username rename (D-043), and admin session revocation.
- **Owner:** Q-039 (reserved usernames) and Q-040 (consent documents and capability mapping).

**Owner approval (2026-09-26), by item number of the final review list:**
- **Approved (items 1–13 and 15–17):**
  1. the sign-up ticket and `/v1/auth/register` contract;
  2. parallel refreshes count as reuse;
  3. the rate limits (`start` 5/phone/hour; `start`, `verify`, `register` 300/IP/hour; step-up 10/user/hour);
  4. authentication fails closed when Redis is down;
  5. the integrity stub and Firebase emulator as startup settings refused outside local/test (the stub also in dev);
  6. non-active accounts sign in without capabilities, and `DELETED` accounts cannot sign in;
  7. the `consent.requirements` policy mechanism (content still open in Q-040);
  8. the 5-minute step-up window;
  9. the seven new error codes;
  10. authentication before the idempotency key check (the P2 change);
  11. the table and grant layout;
  12. the token details (ES256, `SES-`, `rt_`/`ln_`/`st_`, 10-minute nonce and ticket);
  13. the phone storage mechanism (AES-256-GCM, HMAC-SHA256, last 4, key versions, A-001 regions);
  15. the Firebase revocation check deferred to P12;
  16. the security log stream, the audited events and the new-device outbox event;
  17. the deferrals (idempotent-response encryption to P6; challenge and token cleanup to P8/P12).
- **Not approved, stays open for P12 (item 14):** the cloud phone-key custody model. The cached KMS-wrapped data-key model is **not** approved (Q-042).
- **Still unresolved:** D-004, Q-039, Q-040, Q-041.

## D-046 — P0→P3 audit fixes and tracked follow-ups · Approved by owner (2026-09-26)
Engineering choices made while fixing the P0→P3 audit defects. No business rule changes.
- **B1: request-size limit (PDF §49 "Request size limits").**
  - A middleware on every HTTP request limits the body to `STRADING_MAX_REQUEST_BODY_BYTES`: default **64 KiB**, allowed range 1 KiB–1 MiB.
  - A declared `Content-Length` above the limit is refused before reading. A streamed (chunked) body is counted as it arrives and refused once it passes the limit.
  - The answer is the existing `413 PAYLOAD_TOO_LARGE` envelope. A malformed or repeated `Content-Length` is HTTP 400 `VALIDATION_ERROR` (the D-038 mapping for HTTP 400).
  - **Why 64 KiB:** the consumer API accepts JSON only, and its largest P3 request (an ID token of up to 4 KiB plus small fields) is far below it. Files never pass through the API (signed URLs, P4). It is an engineering default, not a business limit. A route that genuinely needs more gets a documented, per-route exception.
- **B2: one-command local start.**
  - A one-shot `local-keys` compose service runs `strading.tools.local_keys` into the named volume `local-keys` on first start and reuses the keys afterwards. The API loads them before starting. `docker compose down -v` deletes the keys together with the local database they encrypt.
  - The tool refuses to run unless `STRADING_ENV` is `local`/`test`, creates its file owner-readable only, and never prints keys.
  - Keys never enter the repository. The image only gains an empty, app-owned mount point `/app/local-keys`, which is unused in the cloud.
  - The host-run API reuses the same keys by copying them into the git-ignored `backend/.env.local` (README).
- **B3: local secret scan.**
  - Git history, staged changes (pre-commit) and CI still use the strict `.gitleaks.toml`.
  - Only the working-tree scan in `scripts/secret-scan.*` uses `.gitleaks.worktree.toml`: the strict config plus one path exception, `backend/.env.local`. The scripts use it only while that file is git-ignored and untracked; otherwise they scan strictly.
  - Verified: planted fake secrets in an untracked file and in another ignored file are still detected.

**Tracked follow-ups from the audit (B4–B8), with the phase that owns each:**

| # | Follow-up | Owner phase |
|---|---|---|
| B4 | **Blocked-phone pre-check at `/v1/auth/start` (part of approved D-005).** There is no block-list source yet; it matters once accounts can be deleted or banned. Add a blocked-phone-hash check with an audited block list. Its answer must look identical to a normal one (enumeration resistance). | **P8** (fraud decisions), with Q-022 (account deletion) |
| B5 | **Suspicious-session invalidation triggers beyond refresh reuse** (SECURITY_MODEL §5). Integrity failure and impossible-travel or ASN changes on sensitive actions revoke the session with reason `SUSPICIOUS`. A phone change revokes every session. | **P8**, all triggers. The phone-change session revocation was assigned to P8 by the owner. The phone-change flow itself is not built in P3 |
| B6 | **An application rate limit on the public `/v1/auth/refresh`** (a per-IP bucket, generous because of carrier-grade NAT). General per-IP limits for every endpoint come from Cloud Armor (D-028). | App bucket **before P11** mobile integration; edge rules **P12** |
| B7 | **One Redis client per process.** Readiness should probe the rate limiter's own client instead of opening a second connection pool, as the database already does (D-038). | **P12** (Memorystore wiring), or earlier if Redis code is touched |
| B8 | **Retry on public-ID collision.** A shared helper retries an insert once on a unique violation of `public_id`, as the ID module documents; user and session inserts do not retry yet. The chance is negligible (60 random bits). | **P4** (the first phase adding more public-ID tables) |
| — | **`core.user_status_events`** must exist before any status change (see DATABASE_MODEL). | **P8** (P10 reuses it) |

D-004 (device proof), Q-039 (reserved usernames) and Q-040 (consent documents and capability mapping) stay unresolved.

**Owner approval (2026-09-26):**
- **Approved (items 18–21):**
  - the request-size limit (64 KiB default, range 1 KiB–1 MiB, 413 envelope, 400 for a malformed or repeated `Content-Length`);
  - the local-keys compose volume and the local/test-only key tool;
  - the working-tree-only secret-scan exception for the git-ignored, untracked `backend/.env.local`;
  - the owner phases for B4–B8 and `user_status_events`.
- **Item 22:** the phone-change session-revocation follow-up is assigned to **P8**. The phone-change flow is not implemented in P3.
- **Still unresolved:** D-004, Q-039, Q-040, Q-041.
