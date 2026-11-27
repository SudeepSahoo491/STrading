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

## D-004 — Security posture vs the "E2EE / custom API gateway" directive · Resolved (D-065 item 5, 2026-09-28): adopted except the device-bound refresh tokens and proof-of-possession, which are **not required in V1** (optional future hardening)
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

## D-006 — Canonical order state machine · Superseded by D-055 (owner decision, 2026-09-27)
**Superseded.** The owner approved D-055: separate buyer and seller evidence states in that order, `ORDER_LOCKED` as a UI label only, and no `REVERSED` order state in P6. The proposal is kept for the record:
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

## D-007 — Money, rates, reward units, rounding, behaviour points · Approved by owner (P2, 2026-09-26), reward unit superseded by D-040, rate rounding superseded by D-053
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

## D-011 — Super Admin bootstrap and recovery · Approved by the owner with changes (**D-082**, 2026-10-04; resolves Q-020): two trusted Gmail accounts, Google OIDC only, no email OTP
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

## D-012 — Admin recruitment by invitation and approval · Approved by the owner (D-083 item 1, 2026-10-04; resolves Q-021): built in P10, every ADMIN with zero permissions
1. The super admin creates an **invitation** that specifies the role, the invitee's email/phone and an expiry.
2. The invitee sets their **own** password and MFA. The super admin never sees it.
3. The account stays `PENDING_APPROVAL` until the super admin **verifies the admin's UID** and approves it. This is the PDF's "Super admin will verify admin's UID and password", met without sharing passwords.
4. Only the super admin can suspend, restore or change the role of admins.
5. Every step is audited.

## D-013 — Admin web application · Proposed; **built in P10** at the owner's P10 instruction (2026-10-05; specifics in D-087) *(D-083 item 4 adds a separate Android Super Admin app on the same admin-api, Phase 11A)*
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

## D-014 — Asynchronous jobs and timers · Proposed (P4 upload trigger decided by the owner, D-048 item 2)
- **Transactional outbox** (D-033) → dispatcher → **Pub/Sub** topics (notifications, media processing, fraud scoring, certificate generation).
- **Cloud Tasks** schedules per-order timers at 12 h, 48 h and every further 24 h (§17). Each task re-reads the order state and does nothing if it has been resolved.
- **Cloud Scheduler** runs a periodic **sweeper** that finds overdue orders or expired locks that a lost task may have missed.
- Idempotency is guaranteed by `UNIQUE(order_id, rule_code, step_no)` on behaviour events and by state-transition guards.
- **P4 amendment (owner, D-048 item 2):** until P12, the media-processor does not use Pub/Sub. It polls the existing outbox and claims `upload.received` events idempotently (D-047 item 10). There is no local Pub/Sub emulator. The Pub/Sub and Cloud Tasks wiring is deferred to P12. The rest of D-014 stays Proposed.

## D-015 — Resale capacity model configuration and lifecycle · Adopted (PDF §12); lifecycle approved by owner (D-049 item 4, 2026-09-27), with the buyer lock added
- Config key `resale_capacity.model` = `ITEM_BOUND` (default) | `POOLED`. POOLED is only effective when `FEATURE_FLAG_POOLED_RESALE_CAPACITY = true`. Both models are implemented and tested. The active model is snapshotted onto every listing and sale.
- **Lifecycle:**
  1. **Reserve** capacity when a resale listing is published (`resale_capacity_reservations`).
  2. **Consume** it on a verified sale (`resale_capacity_consumptions`, deterministic FIFO by `lot.created_at, lot_id` for POOLED; the item's own lot for ITEM_BOUND).
  3. **Release** it on cancellation or expiry.

  The sum of active reservations and consumptions can therefore never exceed capacity. Concurrency is controlled with `SELECT … FOR UPDATE` on the user's capacity scope.
- ~~Whether capacity caps ORIGINAL listings is **not decided** (C-011).~~ Decided by the owner (D-049 item 1): ORIGINAL and RESALE listings both use the capacity ceiling. How it applies to an ORIGINAL product under ITEM_BOUND is still open (Q-045).
- **Buyer lock (owner, D-049 items 2 and 4).** Every listing is one copy. A buyer's Buy atomically moves the listing from `PUBLISHED` to `LOCKED`, so it leaves discovery at once, and exactly one concurrent buyer can win. A cancelled order returns it to `PUBLISHED` when it is still eligible. A verified sale moves it to `SOLD` and consumes the reservation. Every transition is recorded append-only. The full state machine is in DATABASE_MODEL §5; the reading that a cancelled order keeps the seller's reservation active is Q-047.

## D-016 — Discovery and search · Superseded by D-049 item 3 (owner decision, 2026-09-27)
**Superseded.** The owner chose a listing discovery endpoint with the PDF price-filter bands and server-side ascending or descending price sorting, and rejected the random feed below. No free-text search in P5. The proposal is kept for the record:
- The Buy tab shows a **server-randomized feed** of eligible listings inside the selected price band. A fresh seed per refresh gives a random order that is still stable when paging.
- Available filters: category, licence type and "resale permitted".
- **No free-text search box** and no seller username or display name on cards.
- The detail page shows a non-identifying creator summary (for example rating and member-since) rather than the username.
- PostgreSQL FTS + `pg_trgm` (§27) is still used for **admin/moderator search** and for the duplicate-title risk signal.
- If the owner prefers the §25/§27 search bar, the feature can be switched on through a feature flag without a schema change.

## D-017 — V1 transaction verification = manual review adapter · Approved by owner with one check removed (D-058, 2026-09-27)
*D-058 records the owner's approval and the V1 business fact (no authoritative reconciliation source). The "evidence timestamp before order creation" check below is removed.*
- `TransactionVerificationService` has one active adapter, `ManualReviewAdapter`. It never returns "verified" on its own. Every order with both evidence packages goes to `UNDER_REVIEW` in the admin queue.
- **Automated pre-checks create risk signals** that sort and prioritise the queue. They never approve anything:
  - amount claimed ≠ order amount
  - UTR format invalid
  - UTR already used on another order
  - an evidence file hash reused
  - ~~an evidence timestamp before order creation~~ (removed by the owner, D-058: not a PDF requirement)
  - buyer–seller relationship signals (D-018, §41)
- Future adapters (`BankReconciliationAdapter` etc.) go behind the same interface and are enabled per config only when an authorized source exists (§16).

## D-018 — UTR uniqueness and evidence reuse detection · Proposed
- UTRs are normalized (trimmed, upper-cased, digits/letters only).
- A partial unique index guarantees that a UTR can be linked to **at most one COMPLETED order**.
- A UTR submitted on several orders, or an evidence file hash reused, raises a high-severity fraud signal.
- Evidence files are hashed (SHA-256) and perceptually hashed, which catches edited screenshots of the same image.

## D-019 — On-device protection of Owned Things · **Approved by owner** (P7 prerequisites, 2026-09-29, with the online/offline distinction of **D-071**; the watermark bullet stays deferred, D-048) (§30, §45)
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
- *Owner (D-049 item 3): this technology decision stands, but P5 has no free-text search. P5 discovery uses the price-filter bands and price sorting only, until the owner approves free-text search.*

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

## D-024 — Referral sequencing and accountability evaluation · **Approved by owner** (P7 prerequisites, 2026-09-29, **D-069** item 6; the P8 rule definitions still follow C-007) (C-007)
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
- A partial unique index on `orders(listing_id) WHERE status IN ('AWAITING_BUYER_EVIDENCE','AWAITING_SELLER_EVIDENCE','VERIFYING','UNDER_REVIEW','FROZEN')` (the open D-055 states) guarantees at most one active order per single-unit listing. This depends on Q-016. *Q-016 is resolved (D-049 item 2): every listing is one copy, so this applies to every listing. D-029 itself stays Proposed until P6.*
- Lock expiry is set by `lock_expires_at` plus the timer/sweeper (D-014).
- Redis is never the sole lock authority.

## D-030 — Reward override permissions · Proposed (C-004) — **superseded by D-064 item 3** (owner, 2026-09-28)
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

## D-032 — Configuration classes · Proposed (§39, §89) *(reconciled with D-080 by D-083 item 6 and D-085: SUPER_ADMIN only, no approvals; the global reward rate is SUPER_ADMIN-editable, the commission and fee are fixed by owner decisions)*
- **Public UI config** (banners, section order, announcements, filter ranges, support contact): ADMIN may change it. It is audited and served through `GET /v1/config/public`.
- **Economic config** (reward rate, fixed reward, referral rate, capacity model, fee): versioned **policy** records. Changes need FINANCE/ADMIN + SUPER_ADMIN approval and take effect from a scheduled time. The policy version is snapshotted on each transaction.
- **Security config** (feature flags such as pooled capacity or external payment provider, and limits): SUPER_ADMIN only, with step-up authentication. Enabling pooled capacity in production additionally requires a recorded legal-approval reference.
- Every change records actor, old value, new value, timestamp and reason.

## D-033 — Transactional outbox · Adopted (PDF §58) + Proposed mechanism
- `ops.outbox_events(id, aggregate_type, aggregate_id, event_type, payload, created_at, dispatched_at, attempts)` is written inside the business transaction.
- A dispatcher (Cloud Run job or worker) publishes events to Pub/Sub with at-least-once delivery.
- Consumers are idempotent, using event IDs.

## D-034 — Upload scanning and media isolation · Approved by owner as written (P4 prerequisites, 2026-09-26; D-048)
- A dedicated `media-processor` Cloud Run service with its own service account. It reads quarantine and writes processed files only (§70).
- It runs **ClamAV** (self-hosted, so no third-party credential) plus type sniffing by magic bytes, not the file extension.
- Archive handling enforces size, depth and entry-count limits, zip-bomb ratio checks and path-traversal-safe extraction.
- Nothing uploaded is ever executed.
- Fingerprints: SHA-256 for all files; pHash for images; Chromaprint for audio (where practical); keyframe pHash for video (where practical).
- A commercial scanner can be added later behind a `MalwareScanner` interface.
- **Owner approval (D-048 item 1):** approved as written. The allowed types and limits come from the versioned `uploads.rules` policy (D-048 item 3); the P4 specifics are in D-047.

## D-036 — Provisional seller settlement record from order creation · Approved by owner as tightened (D-061, 2026-09-27)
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
- The rest of D-007 is approved unchanged: paise, basis points, round half up (symmetric for negatives), behaviour points in tenths, no floats. *The half-up rounding of rate results was superseded by D-053 (round down to the paisa).*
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
| B6 | **An application rate limit on the public `/v1/auth/refresh`** (a per-IP bucket, generous because of carrier-grade NAT). General per-IP limits for every endpoint come from Cloud Armor (D-028). | App bucket **before P11** mobile integration (✅ built on `feature/p11-auth`, D-091); edge rules **P12** |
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

## D-047 — Phase 4 engineering specifics · Approved by owner with clarifications (P4, 2026-09-26)
Choices P4 needs that D-034, D-048, D-023, D-031, D-032, D-033, D-041 and D-045 leave open. **None changes a business rule.** The items are numbered so they can be approved one by one. Numbers marked *engineering default* are abuse or safety limits, not business limits, and can be changed by setting.

1. **Endpoints in P4.**
   - From the PDF (§59): `POST /v1/products`, `POST /v1/products/{id}/versions`, `/rights-declaration`, `/rights-evidence`, `/submit`, `GET /v1/products/{id}/rights`, `/provenance`, `/fingerprints` (D-048).
   - Proposed: `POST /v1/uploads`. `GET /v1/products/{id}`: in P4, **the owner's view only**. The public detail of published products arrives with discovery in P5; until then other callers get `404`. `GET /v1/me/products`: the seller's own products for the Sell flow (cursor pagination). `GET /v1/rights-declarations/current`: the active declaration texts and version, which the app must show before declaring.
   - **Not in P4:** discovery `GET /v1/products` (P5); `/report` (P8, D-048); reviews (P9); moderation decisions and promotion to `product-files` (P10, admin API); listings (P5).
2. **Tables (migration `0006_products_and_rights`).**
   - `core.products`:
     - `public_id` (`PRD`, already registered) and `creator_user_id`;
     - `title` (1–120 characters), `description` (at most 5,000), `tags` (at most 10, each 1–30 characters, lower-cased), all *engineering defaults*;
     - `category` and `product_type`, with `CHECK (category = product_type)` for V1 (D-048 item 5);
     - `current_version_id`, `licence_type_code` (NULL; nothing sets it in P4, D-048 item 4), `original_price_paise` (NULL until the listing, P5);
     - `status`, `moderation_status`, a generated `search_vector`, `created_at`, `updated_at`.
     - Indexes as in DATABASE_MODEL, plus `(creator_user_id, created_at)`. This needs the `pg_trgm` extension, a trusted extension like `citext`.
     - **Statuses used in P4:** `DRAFT` and `PENDING_MODERATION`. `APPROVED`, `REJECTED`, `SUSPENDED`, `FROZEN` and `REMOVED` are set later (P8, P10). `PROCESSING` is dropped from the product status because processing belongs to a version. `moderation_status`: `NOT_SUBMITTED`, `PENDING`, `APPROVED`, `REJECTED`.
   - `core.product_versions`:
     - `public_id` (`VER`, new), `product_id`, `version_no` (`UNIQUE(product_id, version_no)`, assigned under a row lock on the product);
     - `status`: `PROCESSING`, `READY`, `REJECTED` or `FAILED`;
     - `rejection_reason`, `file_hash_sha256` (set when `READY`), `created_at`, `processed_at`.
   - `core.uploads`:
     - `public_id` (`UPL`, new), `user_id`, `purpose`, `product_id` (the upload is bound to one product);
     - `declared_content_type`, `declared_size_bytes`;
     - `object_key`, which the server generates (`q/<uuid7>`). **No client file name is collected or stored anywhere.**
     - `uploads_policy_version`, `status` (`ISSUED`, `CLAIMED`, `CLEAN`, `REJECTED` or `FAILED`), `expires_at`, `claimed_at`, `created_at`.
     - P4 accepts only the purposes `PRODUCT_FILE` and `RIGHTS_EVIDENCE`. `PAYMENT_EVIDENCE` and `ADDITIONAL_EVIDENCE` are refused until P6.
   - `core.product_files`:
     - `product_version_id`, `role` (`ORIGINAL` or `PREVIEW`), `upload_id` (for `ORIGINAL`);
     - `bucket`, `object_key`, `mime_type_detected`, `size_bytes`, `sha256`;
     - `scan_status` (`PENDING`, `CLEAN`, `INFECTED`, `ERROR`) and `rejection_reason` (a public code);
     - `scan_detail` (engine and signature names), which is internal: the consumer API cannot read it.
     - The role `SOURCE_EVIDENCE` is dropped, because rights evidence keeps its own file columns.
   - `core.product_fingerprints`:
     - `product_file_id`, `kind` (`SHA256`, `PHASH`, `AUDIO_CHROMAPRINT`, `VIDEO_FRAME_PHASH`), `value`, `frame_index` (video), `created_at`.
     - Near-duplicate search on the 64-bit pHash splits each hash into 8 bands of 8 bits in `core.fingerprint_bands`, indexed on `(band_no, band_value)`. By the pigeonhole principle, two hashes within Hamming distance 7 share at least one band. The candidates are then compared exactly (`bit_count`). The banding should be revisited at scale (P12).
   - `core.content_match_signals` (new):
     - `product_file_id`, `matched_product_file_id`, `kind` (`EXACT_SHA256`, `NEAR_PHASH`, `EXACT_AUDIO`, `NEAR_VIDEO_FRAME`), `distance`, `same_creator`, `created_at`.
     - Append-only. **A signal, not a verdict** (§5, §6).
     - Read by moderation (P10) and fraud (P8), **never returned to consumers.**
     - A re-upload by the same creator is recorded with `same_creator = true` (§6: "repeated re-upload detection (no problem with it)").
   - `core.rights_provenance`: one row per product, created with the product as `origin_type = UNKNOWN`, `verification_status = PENDING`.
     - The seller's **claims are kept apart from the platform's accepted values** (§6: external licences are evidence only):
       - claimed: `claimed_resale_allowed`, `claimed_transfer_allowed`, and external licence metadata `external_rights_holder`, `external_licence_id`, `external_licence_name`, `external_licence_expires_at`;
       - authoritative, NULL until staff accept the rights (P10): `resale_allowed`, `transfer_allowed`, `derivative_creation_allowed`, `derivative_resale_allowed`, `licence_type_code`.
     - Links:
       - `source_license_id`, a platform licence (the foreign key is added in P6 with `licenses`);
       - `parent_product_id`, a foreign key to `products`;
       - `current_declaration_id`.
     - `original_file_hash` is set at submit.
     - `CHECK (NOT (origin_type = 'UNKNOWN' AND verification_status = 'ACCEPTED'))`.
   - `core.rights_declarations` (new, append-only):
     - `provenance_id`, `product_id`, `user_id`, `origin_type` (`ORIGINAL_CREATION` or `LICENSED_RESALE`), `policy_version`, `text_sha256`, `claims` (the validated licensed-resale fields), `created_at`.
     - Declaring again before submit adds a row and moves `current_declaration_id`.
   - `core.rights_evidence`:
     - `public_id` (`EVD`, new), `provenance_id`, `submitted_by_user_id`, `upload_id`, `evidence_type`, `version_no`, `supersedes_id`;
     - the file columns: `bucket`, `object_key`, `mime_type_detected`, `size_bytes`, `sha256`, `scan_status`, `rejection_reason`, and the internal `scan_detail`;
     - `review_status` (`PENDING`; staff decide in P10), `reviewed_by_admin_id`, `reviewed_at`, `created_at`.
     - Evidence types come from §6: `LICENCE_DOCUMENT`, `PURCHASE_RECEIPT`, `SOURCE_FILE`, `PROJECT_FILE`, `CREATION_METADATA`, `EARLIER_VERSION`, `OTHER`.
     - Replacing evidence adds a version that supersedes the old one (§16 pattern). No row is ever deleted.
   - `core.moderation_cases`:
     - `public_id` (`CASE`, already registered), `subject_type` (`PRODUCT`; `LISTING` from P5), `product_id`, `reason` (`PRE_PUBLICATION_REVIEW`);
     - `status` (`OPEN`), `risk_summary` (internal counts of match signals), `assigned_admin_id`, `decision`, `decided_at`, `created_at`.
     - At most one open case per product (partial unique index).
   - `ops.event_consumptions` (new, item 10).
3. **Upload issuance and signed URLs.**
   - `POST /v1/uploads` takes `{purpose, product_id, content_type, size_bytes}` (`product_id` is added to the documented contract) and requires:
     - the caller owns the product (otherwise `404`), and the product is `DRAFT`;
     - the declared type is allowed for that purpose and product type by the active `uploads.rules` policy, and the declared size is within its limit. Otherwise it answers `422 UPLOAD_REJECTED` with a reason.
   - The answer is `{upload_id, signed_put_url, required_headers, expires_at}`.
   - The URL is a V4 signed PUT into `uploads-quarantine`:
     - it expires after 15 minutes (`STRADING_UPLOAD_URL_TTL_SECONDS`, range 60–3600);
     - it signs `content-type` (exact) and `x-goog-content-length-range: 0,<size_bytes>`, so storage refuses another type or a larger body;
     - it is never logged (the masking formatter redacts `X-Goog-Signature`).
   - **Signing behind a `UrlSigner` interface.**
     - Locally, an RSA key `STRADING_STORAGE_SIGNING_KEY`, generated by `strading.tools.local_keys` (local/test only, D-046).
     - In the cloud, the IAM Credentials `signBlob` call through workload identity, with no key file (P12).
     - With no signer or bucket configured, the upload and preview endpoints answer `503`, and only the setting names are logged.
   - **The API never reads uploaded bytes** and never returns bucket names, object keys or unsigned object URLs.
   - **An upload is claimed exactly once** by `/versions` or `/rights-evidence`:
     - it must belong to the same user, product and purpose, be unexpired and be `ISSUED`;
     - the claim writes the outbox event `upload.received` in the same transaction.
   - An expired or already-claimed upload answers `409 CONFLICT_STATE`.
   - **Rate limits** (Redis, failing closed, like D-045), all *engineering defaults*:
     - `POST /v1/uploads`: 60 per user per hour, and at most 20 unexpired, unclaimed uploads per user;
     - `POST /v1/products`: 30 per user per hour.
4. **The `uploads.rules` policy (D-048 item 3).** Its parameters are shown below. **The values are examples, not defaults. No policy is seeded; tests publish an explicit test policy.**
   ```json
   {"product_files": {"PHOTO": {"image/jpeg": 52428800, "image/png": 52428800}, "EBOOK": {"application/epub+zip": 104857600}},
    "rights_evidence": {"application/pdf": 10485760, "image/jpeg": 10485760},
    "archives": {"allowed_for": ["TEMPLATE"], "max_depth": 2, "max_entries": 1000,
                 "max_total_uncompressed_bytes": 1073741824, "max_compression_ratio": 100,
                 "allowed_inner_formats": ["image/png", "application/pdf"]}}
   ```
   - A product type missing from `product_files` accepts no uploads.
   - Formats must come from the format registry (item 5). A limit above the worker ceiling `STRADING_MEDIA_MAX_FILE_BYTES` (2 GiB, *engineering default*) makes the policy invalid.
   - `archives` is required as soon as any allowed format is a ZIP container.
   - A missing or malformed policy means `POST /v1/uploads` answers `503`.
   - The upload records the policy version at issuance, and the worker applies **that** version, so a policy change never alters an upload in flight.
5. **The format registry: what the detector recognizes (a capability, not a policy).**
   - Formats:
     - images: JPEG, PNG, WebP, GIF;
     - video: MP4/QuickTime (ISO-BMFF brands), WebM;
     - audio: MP3, WAV, FLAC, Ogg, M4A;
     - documents and containers: PDF, EPUB, ZIP, glTF binary.
   - Detection uses our own magic-byte signatures plus structural validation (a full Pillow decode for images; the PDF header and trailer; the ZIP central directory; ISO-BMFF `ftyp`; RIFF, Ogg, FLAC, MPEG frames; the glTF header). There is no `libmagic` dependency.
   - **The registry has no executable or installer formats.** PE, ELF, Mach-O, DEX/APK, JAR, MSI, and shebang or shell scripts are detected and rejected as `EXECUTABLE_CONTENT`, including inside archives. So a SOFTWARE product cannot upload executables until the owner answers the rest of Q-024. Allowing them would need a new registry entry.
   - **Mismatch and polyglot checks:**
     - The declared content type must equal the detected one (`TYPE_MISMATCH`). This covers "wrong extension", since no file name is collected.
     - Data after a format's end marker (JPEG EOI, PNG IEND, the GIF trailer, PDF `%%EOF` plus whitespace) is rejected as `POLYGLOT`, and so is a second format's signature where it does not belong (a ZIP end-of-central-directory record in a non-ZIP, a PDF header near the start of a non-PDF).
6. **The media-processor pipeline (D-034), in order.**
   1. Claim the event (item 10).
   2. Stream the object from quarantine into a private temporary directory, aborting as soon as it passes the declared size (`SIZE_EXCEEDED`); a missing object is `MISSING_OBJECT`.
   3. Detect the type, then check the allow-list (`TYPE_NOT_ALLOWED`), the mismatch and polyglot rules, and executables.
   4. Apply the archive rules (below).
   5. Compute SHA-256.
   6. Run the ClamAV scan.
   7. Compute fingerprints and match signals.
   8. Generate the preview.
   9. Copy the clean original to `uploads-approved`.
   10. Record the results, mark the consumption done and write the outbox event, all in one transaction.
   11. Delete the quarantine object.
   - **Rejection codes (public):** `TYPE_NOT_ALLOWED`, `TYPE_MISMATCH`, `SIZE_EXCEEDED`, `EXECUTABLE_CONTENT`, `POLYGLOT`, `ARCHIVE_UNSAFE`, `CORRUPT`, `MALWARE_DETECTED`, `MISSING_OBJECT`.
     - Signature names, scanner versions and match signals stay internal.
     - Rejected objects stay in quarantine for investigation until the lifecycle rule (P12).
   - **Transient failures** (scanner or storage down) retry with backoff. After 5 attempts (`STRADING_MEDIA_MAX_ATTEMPTS`) the file becomes `FAILED`, and the seller can add a new version.
   - **Fail closed:** nothing becomes `CLEAN` without a completed ClamAV scan that answered OK.
   - **Archive rules.** ZIP is the only container. Archives are inspected in memory with bounded reads and never extracted to disk. The limits come from the policy:
     - entry count, nesting depth, total uncompressed size, and the compression ratio both per entry and overall;
     - names: absolute paths, `..`, backslashes, drive letters, NUL, names over 255 bytes and case-insensitive duplicates are refused;
     - symlink entries and encrypted entries (which cannot be scanned) are refused;
     - inner formats must be in `allowed_inner_formats`.
     - ZIP-based formats such as EPUB always get these checks, even where generic archives are not allowed.
   - **ClamAV:**
     - `clamd` over TCP `INSTREAM`, with a small in-house client;
     - `clamd` is configured with `AlertExceedsMax yes`, so a file too large or too deep to scan fully is rejected, never passed;
     - its `StreamMaxLength` is at least the policy maximum.
   - **Parser isolation:**
     - `ffmpeg` and `fpcalc` run as subprocesses with fixed argument lists and no shell, a timeout (120 s), CPU and memory limits, and local temporary paths only;
     - Pillow's decompression-bomb limit is set explicitly (`STRADING_MEDIA_MAX_IMAGE_PIXELS`, 100 megapixels, *engineering default*);
     - nothing uploaded is ever executed.
7. **Fingerprints and signals.**
   - Every file gets SHA-256.
   - Images get pHash (the `imagehash` library).
   - Audio gets a Chromaprint fingerprint via `fpcalc`: the stored value is the SHA-256 of the raw fingerprint, for exact matches, and the compressed fingerprint is kept internally for later comparison (P8).
   - Video gets up to 8 evenly spaced keyframes via `ffmpeg`, each stored as a `VIDEO_FRAME_PHASH` row.
   - Other formats get SHA-256 only.
   - Matches against other files are recorded as signals. A near duplicate is a pHash distance of at most `STRADING_NEAR_DUPLICATE_MAX_DISTANCE` (6, *engineering default*, tunable by fraud).
   - **A match never rejects an upload by itself.**
   - Rights evidence gets SHA-256 only, for reuse signals (the D-018 pattern).
8. **Previews (no watermark in P4, D-048).**
   - PHOTO and GRAPHIC: a JPEG of at most 1024 px on the longest side, quality 80, with **all metadata stripped** (EXIF, including GPS).
   - VIDEO: one poster frame in the same format.
   - **Other types get no preview in P4**, and the app shows a type placeholder. How much of a PDF, audio file or course may be shown needs an owner decision (Q-044).
   - Previews go to `product-previews`. The owner's view returns them as signed GET URLs valid for 5 minutes (`STRADING_PREVIEW_URL_TTL_SECONDS`).
9. **Storage layout.**
   - `uploads-quarantine` holds raw uploads.
   - `uploads-approved` holds clean originals, and clean rights evidence under the prefix `rights-evidence/`, which only the admin API will read (P10).
   - `product-previews` holds previews.
   - Promotion to `product-files` happens on moderation approval (P10).
   - Locally the worker creates the emulator buckets at startup (local/test only).
10. **The worker trigger (D-048 item 2).**
    - The new table `ops.event_consumptions` has `consumer`, `event_id`, `status`, `attempts`, `lease_token`, `lease_expires_at`, `last_error_type` and `completed_at`, with primary key `(consumer, event_id)`.
    - The worker polls every 2 s and claims an `upload.received` event with `INSERT … ON CONFLICT DO UPDATE … WHERE status <> 'DONE' AND lease_expires_at < now() RETURNING`. The lease lasts 10 minutes and carries a fresh token, so a crashed worker's event is picked up again.
    - The result is committed only if the lease token still matches and the file is still `PENDING`, together with `status = 'DONE'`. Delivery is at least once and the effect happens once.
    - The general dispatcher keeps publishing the same event independently and never consumes it.
    - In P12, a Pub/Sub push delivers the event ID to the same handler, which uses the same table.
11. **Worker identity (D-034).**
    - A new NOLOGIN role `strading_media`, with the local login user `strading_media_worker` (via `strading.tools.local_db_users`).
    - **Grants:**
      - `SELECT` on a view `ops.media_events` (only `upload.received` rows), not on the outbox table;
      - bookkeeping on `ops.event_consumptions`;
      - column-limited `SELECT` on uploads, product versions and files, rights evidence, and `products(id, product_type, creator_user_id)`;
      - `UPDATE` of status and result columns only;
      - `INSERT` into previews in `product_files`, fingerprints, bands, match signals, the outbox and audit.
    - **No access** to users, phone columns, sessions, tokens, consents, or runtime-config writes. No `DELETE` anywhere.
    - The consumer API role cannot write scan results (no `UPDATE` on scan columns).
    - The worker has its own settings class, which loads **no** phone or token keys.
    - It has its own image target, `media`, in the Dockerfile. That target adds `ffmpeg` and `libchromaprint-tools`; the API image gains nothing.
    - In the cloud it gets its own service account (P12).
12. **Rights-declaration policy V1 (D-048 item 6).**
    - The key is `rights.declarations`. Version 1 is published by migration `0006`, with an audit row (actor `SYSTEM`, reason citing D-048), and holds the §6 wording:
      - `ORIGINAL_CREATION`: "I confirm that I created this content myself and own or control the rights necessary to sell and distribute it through this marketplace."
      - `LICENSED_RESALE`: "I acquired a licence that explicitly permits resale/redistribution/transfer."
    - §6's short form "I created this product and control the necessary rights." is not used, because the §6 ORIGINAL_CREATION block is the full declaration.
    - The client sends `declaration_version`:
      - a stale version answers `409 CONFLICT_STATE`;
      - a missing policy answers `503`;
      - `PLATFORM_CREATED` and `UNKNOWN` cannot be declared (`422`).
    - Stored: the policy version and the SHA-256 of the exact text.
13. **Provenance and rights reads.**
    - `GET /provenance` returns the lineage from the product up the `parent_product_id` chain (a recursive query, cycle-safe, depth at most 32). For each product it gives:
      - the origin type, verification status, declaration history (version and time) and evidence summary (type, status, time);
      - `source_license_id` links once licences exist (P6).
    - Parent products owned by others show only their public ID, origin type and verification status, **never another user's identity**.
    - `GET /rights` returns the current summary: claims and accepted values, kept separate.
    - In P4 no consumer endpoint sets `parent_product_id`; P5/P6 flows do. The lineage query is tested on seeded chains.
14. **Submit, and the database guard for "UNKNOWN is never published".**
    - `POST /submit` requires:
      - the product is `DRAFT` and its current version is `READY`;
      - a declaration exists (the origin is not `UNKNOWN`);
      - no rights evidence is still processing.
    - Evidence is **not** required for LICENSED_RESALE, because §6 says "where available".
    - Submit sets `PENDING_MODERATION`, fills `original_file_hash`, opens a moderation case, and writes the outbox event `product.submitted` and an audit entry.
    - Afterwards, versions and declarations answer `409 CONFLICT_STATE`. Rights evidence may still be added, because §6 lets the platform request more.
    - **DB guard:**
      - a trigger on `products` refuses `status = 'APPROVED'` unless the provenance has `origin_type <> 'UNKNOWN'` and `verification_status = 'ACCEPTED'`;
      - a `CHECK` on the provenance forbids `UNKNOWN` together with `ACCEPTED`.
15. **Authorization.**
    - Every P4 endpoint needs a bearer token.
    - The creating endpoints (products, uploads, versions, declaration, evidence, submit) also need `can_create` (D-031). Until the Q-040 consent policy is published, they answer `503`, per D-045.
    - The reads (owner view, my products, rights, provenance, fingerprints) need ownership only, so a seller whose terms lapsed can still see their drafts.
    - The owner condition is in the SQL `WHERE`, and other users' products answer `404`.
    - Staff access goes through the admin API (P10).
    - `/fingerprints` shows the owner, per file: the role, SHA-256, the kinds computed and the time. It does **not** show perceptual values or match signals (§41, fraud-sensitive).
16. **Idempotency.** Every P4 `POST` requires `Idempotency-Key` (the D-041 semantics).
17. **B8: public-ID collision retry.**
    - `strading.db.public_ids.insert_with_public_id` runs the insert in a SAVEPOINT. On a unique violation of that table's `public_id` constraint (named `uq_<table>_public_id`), it retries once with a new ID. Every other violation propagates.
    - It is used for every P4 public-ID insert, and retrofitted to the P3 user and session inserts. Their behaviour is unchanged apart from the retry.
18. **Identifiers.** New prefixes: `UPL`, `VER` and `EVD`. `PRD` and `CASE` already exist. Declarations, files, fingerprints and signals are internal only.
19. **Errors.**
    - `UPLOAD_REJECTED` (422) carries `error.reason`, one of the item 6 codes, or `TYPE_NOT_ALLOWED` / `SIZE_EXCEEDED` at issuance.
    - A missing policy answers `503 SERVICE_UNAVAILABLE`, and a wrong state answers `409 CONFLICT_STATE`.
    - There are no other new codes.
20. **Settings (new).**
    - Storage:
      - `STRADING_STORAGE_EMULATOR_HOST`, refused outside local/test like the Firebase emulator;
      - the bucket names;
      - `STRADING_STORAGE_SIGNING_KEY`, local/test only;
      - `STRADING_UPLOAD_URL_TTL_SECONDS` (900) and `STRADING_PREVIEW_URL_TTL_SECONDS` (300).
    - Worker: `STRADING_CLAMAV_HOST` and `STRADING_CLAMAV_PORT`, `STRADING_MEDIA_POLL_INTERVAL_SECONDS` (2), `STRADING_MEDIA_LEASE_SECONDS` (600), `STRADING_MEDIA_MAX_ATTEMPTS` (5), `STRADING_MEDIA_MAX_FILE_BYTES` (2 GiB), `STRADING_MEDIA_MAX_IMAGE_PIXELS` (100,000,000), `STRADING_NEAR_DUPLICATE_MAX_DISTANCE` (6).
    - Storage and the signer are required in `dev`, `staging` and `prod`.
21. **Local stack and tests.**
    - A new compose profile `media` runs:
      - `gcs-emulator` (also in `emulators`);
      - `clamav` (a pinned `clamav/clamav` image, which bundles signatures; `freshclam` updates them at start when online; about 1.5–2 GB of RAM);
      - `media-processor` (the `media` image target, login `strading_media_worker`, no auth keys mounted).
    - The default `docker compose up` stays light and offline. Without the profile, uploads are issued but never processed, and versions stay `PROCESSING`; the README documents `--profile media`.
    - **Tests:**
      - real PostgreSQL, real `fake-gcs-server` and real ClamAV through testcontainers, with ClamAV's `freshclam` disabled so runs are offline and deterministic;
      - unit tests use a fake scanner;
      - CI's integration job pulls the ClamAV image.
22. **Events, audit and logs.**
    - Outbox events: `upload.received` (at claim), `upload.processed` (status and reason, for notifications in P9), `product.submitted`, `content.match_signal` (for P8).
    - Audited: product created, declaration recorded, evidence submitted, submitted for moderation, and an upload rejected as malware or executable.
    - The security log records `MALWARE_DETECTED`, `EXECUTABLE_CONTENT`, `POLYGLOT` and `ARCHIVE_UNSAFE` rejections, with the user's public ID, the upload ID and the reason. There is no file name to log.
23. **Mapping to the P4 verification list.**
    | Check | Result |
    |---|---|
    | EICAR test file | `MALWARE_DETECTED` (real ClamAV) |
    | Zip bomb | `ARCHIVE_UNSAFE` |
    | Path-traversal archive | `ARCHIVE_UNSAFE` |
    | Polyglot | `POLYGLOT` |
    | Oversize, declared | refused at `/v1/uploads` |
    | Oversize, actual | `SIZE_EXCEEDED` in the worker |
    | Wrong extension | `TYPE_MISMATCH` |
    | Q-041 split | a test scans every P4 response for unsigned bucket URLs, bucket names and object keys |
    | Declarations | stored with the policy version |
    | Provenance | the lineage is complete on seeded chains |
24. **Follow-ups (not P4).**
    - watermarking (Q-034) and PDF/audio/course previews (Q-044);
    - promotion to `product-files` and moderation decisions (P10);
    - the quarantine lifecycle rule, the bucket-privacy proof, `signBlob` and Pub/Sub (P12);
    - fraud use of match signals (P8);
    - executable SOFTWARE formats (the rest of Q-024);
    - the licence-type code list and semantics (Q-043, P5/P6).

**Owner approval (2026-09-26): D-047 is approved, with these clarifications.**
1. **Item 3, products before uploads:**
   - `POST /v1/products` creates a `DRAFT` product first.
   - `POST /v1/uploads` requires an existing `product_id` owned by the caller. **Uploads never create products implicitly.**
   - Another user's product ID is rejected. Per §50 and D-045, it answers `404 NOT_FOUND`, exactly like a missing product.
2. **Item 5, SOFTWARE:**
   - SOFTWARE stays a valid `product_type`, because the master PDF defines it (§5).
   - The current `uploads.rules` must reject executable and installer formats, including inside archives.
   - SOFTWARE drafts may exist, but they cannot become submit-ready or publishable unless the active `uploads.rules` policy permits an allowed representation. In practice, submit needs a `READY` version, and a version becomes `READY` only from an upload the policy allows.
   - **Q-024 stays open** for the eventual software and archive policy.
3. **Item 12, the rights-declaration policy:**
   - Version 1 is seeded as a versioned policy record (`rights.declarations`) with the exact master-PDF wording.
   - **Application code reads the active policy record.** The declaration text is never hard-coded in service logic; only the migration seed holds it.
   - A missing or invalid active policy fails closed.
4. **Item 21, the local stack:**
   - The media worker stays behind `docker compose --profile media`. Documented as:
     - `docker compose up`: the API, database and emulators only;
     - `docker compose --profile media up --build`: the complete P4 media pipeline (adds ClamAV and the media-processor).
   - Today the storage and Firebase Auth emulators sit behind the `emulators` profile. P4 aligns `compose.yaml` and the README with the owner's description.
   - **The P4 verification suite must run explicitly with the media profile enabled.**
5. **Processing stays separate from publication:**
   - P4 may process quarantine uploads and produce hashes, fingerprints and previews.
   - **It must not make content publicly sellable.**
   - Promotion into the authoritative, publishable `product_files` representation (the `product-files` bucket) stays in the later moderation and admin phase (P10), as documented in items 9 and 24.

**Still unresolved:** D-004, Q-039, Q-040 (a runtime policy dependency), Q-042, Q-043, Q-044, and the rest of Q-024.

**Implementation notes (P4 build, 2026-09-26).** None of these changes a decision; they tighten the approved items or correct a detail found while building:
- **Stricter write paths (item 11).**
  - The consumer API has column-level `INSERT` grants, so every status, scan result and hash takes its database default.
  - An upload's claim is recorded as `claimed_at`. `uploads.status` is `ISSUED`, `CLEAN`, `REJECTED` or `FAILED`, and only the worker writes it.
  - `product_files` rows (originals and previews) are inserted only by the worker, never by the API.
  - `rights_evidence` is created by the API with metadata only; the worker fills the file columns.
  - `product_files` and `rights_evidence` gained a `status` (`PENDING`, `CLEAN`, `REJECTED`, `FAILED`) next to `scan_status`. `scan_status` also allows `NOT_SCANNED`, for files rejected before the scan.
  - A `CHECK` makes `CLEAN` impossible without a clean scan and a hash.
  - `product_versions` records its `upload_id` (unique).
- **Database guards (item 14).**
  - Besides the publication trigger, the consumer API role may only move a product from `DRAFT` to `PENDING_MODERATION`, so it can never unfreeze, suspend or approve.
  - It may only record a declarable origin and "evidence submitted".
  - `rights_declarations`, `product_files`, `product_fingerprints`, `fingerprint_bands` and `content_match_signals` are write-once, blocked even for the owner.
- **Moderation case ID length.** `moderation_cases.public_id` is 20 characters, because `CASE-` plus 12 characters is 17. A test caught this.
- **pHash (item 7)** is the `imagehash` algorithm implemented with NumPy (a 2-D DCT-II), so the worker needs no SciPy.
- **Archives (item 6).** Entries are not held in memory. Each one is streamed into the worker's private temporary directory under a server-generated name, bounded by its declared size and the policy total, inspected, then deleted. Nothing is ever extracted to a path taken from the archive.
- **Idempotency (item 16).** Keys on `/products/{id}/...` are scoped to the path, so a key reused on another product's path is refused (`IDEMPOTENCY_KEY_REUSED`) instead of replaying the other product's response. This is an opt-in flag; the P2 default is unchanged.
- **Signals (item 7).** Match signals are computed for product files. Rights evidence gets SHA-256; evidence-reuse signals come with payment evidence (P6, D-018).
- **Readiness.** The API has a `storage` readiness check (configuration only, no network call).
- **Local stack (item 21).**
  - The storage emulator keeps its objects in a named volume, and its buckets are created at start.
  - The emulator has two addresses, never mixed. The worker reaches it inside the Docker network (`STRADING_STORAGE_EMULATOR_HOST=http://gcs-emulator:4443`, the emulator's `-external-url`). The API signs client URLs for the host address (`STRADING_STORAGE_PUBLIC_ENDPOINT=http://127.0.0.1:4443`, routed by `-public-host`).
  - The worker downloads a quarantine object through a fresh handle pinned to the generation it read, so it never follows the download link the server advertises. That link pointed at `127.0.0.1` inside the container, and following it would also allow a swapped object to be read.
  - PostgreSQL's health check has a 300-second start period: startup grace only, not a test timeout. On small machines crash recovery can outlast the default window while ClamAV loads.
  - ClamAV runs with `ConcurrentDatabaseReload no`, which halves its memory peak during a signature reload.
  - `scripts/verify-p4-media.sh` runs the media-profile verification in explicit stages (start, wait for ClamAV, wait for the worker, test, diagnose on failure, clean up). The CI `media-e2e` job uses the same stages. No stage changes a test or its timeouts.
- **`.gitignore`.** A bare `media/` rule silently excluded the whole worker package, from Git and also from ruff, which honours `.gitignore`. An explicit `!backend/src/strading/media/` exception keeps it tracked and linted.
- **Local EICAR.**
  - ClamAV matches the EICAR signature only at the start of a scanned file, so the fixture is an EICAR member inside an EPUB (a ZIP container), which ClamAV unpacks. An EICAR string embedded in a PDF is not reported.
  - Where the host antivirus blocks the EICAR file (Microsoft Defender on the owner's machine), the EICAR unit and integration tests skip locally. They run in CI and in the media-profile verification, where the host never writes the file to disk.

## D-048 — P4 prerequisites: upload pipeline, policies, licence types, categories and rights declarations · Owner decision (P4 prerequisites, 2026-09-26) — approves D-034, amends D-014 for P4
The owner decided the P4 blockers:
1. **D-034 is approved as written:**
   - a separate media-processor worker identity;
   - content (magic-byte) validation;
   - SHA-256;
   - ClamAV;
   - pHash;
   - a Chromaprint audio fingerprint where practical;
   - a video/keyframe fingerprint where practical;
   - preview generation;
   - archive safety limits.
2. **Upload-to-worker architecture in P4:**
   - It uses the existing outbox (D-033, D-041). The worker locally polls and claims `upload.received` events idempotently.
   - There is no new local Pub/Sub emulator.
   - Production Pub/Sub or Cloud Tasks wiring is deferred to P12. D-014 otherwise stays Proposed.
3. **Q-024 and Q-018 (upload limits):**
   - A versioned `uploads.rules` policy controls the allowed product and file types, the size limits, whether archives are allowed, and the archive depth, entry-count and compression-ratio limits.
   - **With no active policy, uploads fail closed.** No production defaults are invented.
   - Tests may use an explicit test policy.
4. **Licence types:**
   - Versioned, platform-controlled licence-type codes are used.
   - A free-text `licence_type` is **not** the authoritative platform value. An external licence's name or type is evidence metadata only.
   - P4 invents no legal licence categories. Platform licence semantics are finalized in the later listing and licence phase (Q-043).
5. **Product categories:**
   - The V1 category vocabulary **equals** the product-type vocabulary.
   - The separate `category` and `product_type` fields stay where the contract needs them, and both must hold the same normalized V1 value.
   - A richer taxonomy may come later.
6. **Rights declarations:**
   - A versioned rights-declaration policy, version 1, is published with the authoritative wording of the master PDF (§6).
   - Each declaration is stored server-side with its policy version.
   - With no active policy, a submission fails closed.
7. **Q-041 (resolved):**
   - P4 tests that the API never returns raw bucket or object URLs.
   - The local emulator's privacy is **not** treated as proof of production security.
   - Real private Cloud Storage with signed access is verified in P12/staging.

**Smaller scope decisions:**
- `GET /v1/products/{id}/fingerprints` is added in P4, with owner and internal authorization.
- `POST /v1/products/{id}/report` is assigned to **P8**.
- Watermarking is deferred: P4 previews carry no watermark (Q-034 stays open).
- D-047 holds the P4 engineering specifics (approved by the owner with clarifications, 2026-09-26).

**Still unresolved:** D-004, Q-039, Q-040 (only as a runtime policy dependency: creating products stays off until the consent policy is published), Q-042.

## D-049 — P5 prerequisites: listings, capacity, discovery, price limits, licences and controls · Owner decision (P5 prerequisites, 2026-09-27) — resolves C-006, C-011, C-012 and Q-016; resolves C-002 and Q-018 in part; supersedes D-016; amends D-015
The owner decided the P5 blockers found in the P5 prerequisite audit:
1. **C-011: ORIGINAL listings use the capacity ceiling.**
   - ORIGINAL and RESALE listings both use the backend-authoritative resale-capacity ceiling. A user may choose to sell an ORIGINAL item or resell an existing eligible item.
   - The backend alone is authoritative for the total available capacity, and the effective listing ceiling is enforced server-side.
   - Capacity is never presented as a cash or wallet balance.
   - The `FEATURE_FLAG_POOLED_RESALE_CAPACITY` legal gate is preserved. ITEM_BOUND stays the safer production model unless the pooled model is explicitly enabled through that gate.
   - How the ceiling applies to an ORIGINAL product under ITEM_BOUND, and to a user with no eligible purchases, is still open (**Q-045**).
2. **Q-016: one copy per listing.**
   - Every listing represents one sale (one copy). Multi-copy listings are **not** built in P5.
   - Once a buyer presses Buy and the order is created, the listing becomes unavailable to other buyers immediately.
   - A successful transaction makes the listing unavailable permanently.
   - A cancelled order releases the listing, so it can become available again.
   - A seller can create another listing for the same or another eligible product.
3. **C-006: discovery.**
   - P5 uses a **listing discovery endpoint**. The earlier random-feed proposal (D-016) is **not** used.
   - Without a price filter, results support price sorting: ascending (lower → higher) and descending (higher → lower).
   - The API is backend-authoritative and excludes unavailable, unpublished, frozen and rejected listings.
   - The PDF price-filter bands are used exactly: **₹100–₹500, ₹500–₹1,999, ₹2,000–₹10,000**. They are discovery filters, not hard listing-price limits.
   - The API contract supports selecting a price filter and refreshing the results.
   - No additional search technology and no free-text search in P5. D-020 (PostgreSQL search technology) is preserved, but free-text search is not part of P5 unless the owner approves it later.
   - **Departure from the PDF, recorded:** the §42 owner note says products "come randomly automatically after each refresh". This decision replaces that random order with price bands and price sorting. The rest of the §42 note stands: no seller username or display name on listing cards, and no typing of product names or usernames. SECURITY_MODEL §12 and §13 (threat 11) record the effect on the anti-collusion measures.
4. **C-012: the reservation lifecycle (D-015 kept).**
   - The seller's publication reserves the required resale capacity.
   - A buyer's Buy atomically locks the one-copy listing, so it disappears from discovery immediately.
   - A successful verified sale consumes the relevant reservation and capacity.
   - A cancellation releases the listing and makes it available again, according to the PDF cancellation rules.
   - Concurrent Buy attempts allow exactly **one** active buyer per listing. Race protection is not weakened.
   - Every reservation, consumption and release stays auditable. No history is deleted.
5. **Staff approval before P10.**
   - P5 adds **no** staff-facing or admin approval API, and no temporary customer-facing or fake admin endpoint.
   - P5 implements and tests a **service-layer staff approval use case** that is sufficient for P5 tests and requires the correct staff authorization internally.
   - P10 exposes the complete Admin API and UI workflow.
6. **Per-listing moderation.**
   - A new ORIGINAL listing requires moderation eligibility before it is publishable.
   - A RESALE listing of an already-authorized product does **not** need a second content-moderation pass merely because the owner or listing changed.
   - RESALE display metadata (title, description, display fields) may be changed without re-moderating the already-authorized underlying product.
   - A seller must **never** be able to replace the underlying product file or content through a metadata update. Any underlying-content change is a product, version or rights operation and must pass the applicable provenance, rights and security gates.
   - Moderation eligibility is checked before the listing is created and published. The exact state machine is recorded in API_CONTRACT §3 and DATABASE_MODEL §5.
7. **Licences and the capacity-lot model.**
   - The licence data model moves into **P5**, so the RESALE rights gate reads authoritative licence data. P5 owns the licence tables and the read model the resale authorization check needs.
   - **P6** owns purchase finalization and the creation of purchase-derived licence instances. **P5 must not fabricate purchased licences.**
   - Capacity lots are created **only** from an eligible completed purchase, in the P6 finalization transaction (item 13).
   - A purchase that gives no applicable resale right creates no resale capacity merely because payment completed.
   - An eligible purchase's capacity = the authoritative purchase amount + the authoritative reward result of the approved reward system (D-007, D-040).
   - Capacity accounting stays append-only, with deterministic FIFO consumption.
8. **Payment destinations stay entirely in P6.** P5 implements no payout-destination management, no payment integration and no payment-provider code. The listing contract gains a destination field only if it genuinely needs an extension point; otherwise the dependency is deferred to P6 entirely.
9. **Behaviour, fraud and copyright controls.**
   - P5 uses every control implemented so far.
   - Controls whose engines are assigned to P8 are represented explicitly as **`PENDING_CONTROL`**, a non-approved state.
   - P5 must **never** read "P8 is not implemented yet" as "control passed", and no P5 publication path may claim final approval while a required control is `PENDING_CONTROL`. No fake P8 results.
   - P8 replaces the pending controls with authoritative behaviour, fraud and copyright decisions.
   - Whether a listing whose only missing controls are `PENDING_CONTROL` may appear in discovery is still open (**Q-046**).
10. **Q-043: licence-type codes.** No legal meaning is hard-coded. A versioned, platform-controlled licence-type registry is proposed in **D-050**, marked PROPOSED FOR OWNER REVIEW. The code is an identifier; the permissions (resale, transfer, permitted actions, expiry and so on) are explicit policy data. The P5 schema and API support the controlled code, with no free-text authority.
11. **C-002: discovery bands.** Exactly ₹100–₹500, ₹500–₹1,999, ₹2,000–₹10,000. The top band is **not** extended to ₹30,000, and the bands are **not** hard listing-price rules.
12. **Q-018: hard listing-price limits.**
    - Minimum listing price **₹101**; maximum listing price **₹10,000**. Both are backend-enforced.
    - The effective maximum for a listing = the lower of the configured global or category maximum and the user's authoritative available resale capacity where capacity applies.
    - Client-supplied maximum-price calculations are ignored.
    - The values live in versioned policy configuration (§89).
13. **Capacity-lot eligibility contract (P5/P6).** A purchase produces a capacity lot only when **all** hold:
    - the purchase is `COMPLETED`;
    - an active platform licence was issued for it;
    - the licence carries an applicable resale permission;
    - no disqualifying product, licence or account restriction applies.

    This is an explicit, tested contract: P5 implements and tests the rule, and P6 applies it in finalization. The PDF rule stands: a purchase alone never creates resale rights (§0A, §6).

**Additional behaviour (owner):**
- Buy makes the listing unavailable atomically; a second concurrent buyer never obtains the same listing.
- If the buyer's order is cancelled under the approved cancellation rules, the listing becomes available again.
- A discovery refresh reflects the current availability.
- Price filters and price sorting are server-side query semantics, never client-side filtering of an untrusted dataset.
- Cards and detail responses never expose unpublished, frozen or rejected listings.

**Recorded readings for owner confirmation** (each is also listed in its open question):
- **Order cancellation vs capacity.** Item 4's "cancellation releases" is read as releasing the buyer's hold: the listing returns from `LOCKED` to `PUBLISHED` and the seller's capacity reservation stays active, because the listing is available again. Only a seller cancellation, a staff removal or a sale ends the reservation (**Q-047**).
- **Where Buy lives.** Order creation is P6 (`POST /v1/orders`), and it includes the payment instruction P5 must not build (item 8). P5 therefore builds the listing-side atomic lock, unlock and sold transitions with their race tests at the service layer, and P6's order creation calls the lock in its own transaction (**Q-047**).
- **Discovery path.** The listing discovery endpoint is `GET /v1/listings`. PDF §59 names `GET /v1/products` for discovery; that list endpoint is not built. `GET /v1/products/{id}` stays the product-detail family (**Q-048**).
- **Price limits** are inclusive: ₹101 ≤ price ≤ ₹10,000.
- **Band edges** are applied exactly as written, as inclusive ranges, so a ₹500 listing appears under both of the first two filters (**Q-048**).
- **Tests.** P5 application code creates no licences and no capacity lots. Integration tests insert licence and lot rows directly through the test harness, as the P4 tests publish test policies, to exercise the RESALE gate and the capacity checks.
- **Staff roles for the service-layer approval** are those in the "Product/listing moderation" row of the SECURITY_MODEL matrix (MODERATOR, ADMIN, SUPER_ADMIN). That matrix stays a proposal until P10 (D-031).

**Still open for P5:** Q-043 (the D-050 proposal), Q-045, Q-046, Q-047, Q-048, the rest of Q-018 (including the large-value-listing step-up threshold), Q-040 (runtime), and the rest of Q-024.

## D-050 — Licence-type code registry and proposed V1 codes · Approved by owner in part (D-051, 2026-09-27): the registry and the two `PERSONAL_*` codes only (Q-043)
**Owner (D-051):** V1 has only `PERSONAL_NO_RESALE` and `PERSONAL_RESALE`. The two `COMMERCIAL_*` codes below are **not** adopted. The proposal is kept for the record.

**Nothing here is a final legal meaning.** The owner (and counsel where needed) must approve the codes and their meaning before they are published.

**Proposed mechanism:**
- A versioned policy `licence.types`, in the same pattern as `uploads.rules` and `rights.declarations` (D-048). For each code it holds: a display name, `permitted_actions`, `resale_allowed`, `transfer_allowed`, `derivative_creation_allowed`, `derivative_resale_allowed`, the term, the platform terms version it refers to, and whether the code may be offered on new listings.
- The code is only an identifier. The permission values are policy data.
- Listings and licences store the code **and** the policy version. A licence copies the permission values at issuance, so a later policy change never rewrites an existing licence (§6: licences are never rewritten).
- With no active policy, an ORIGINAL listing cannot be created, because no code can be offered (fail closed). A code the resale gate cannot resolve never counts as permitting resale.
- Free text is never authoritative. An external licence's name stays evidence only (D-048 item 4).
- An ORIGINAL listing offers one active code, chosen by the seller from the registry. A RESALE listing inherits the code of the licence being resold; a reseller can never upgrade it.

**Proposed V1 codes (engineering semantics only):**

| Code | Proposed meaning | `permitted_actions` | Resale | Transfer | Derivative creation | Derivative resale | Term |
|---|---|---|---|---|---|---|---|
| `PERSONAL_NO_RESALE` | Personal, non-commercial use in the app. Cannot be resold. | `VIEW_IN_APP`, `PERSONAL_USE` | no | no | no | no | perpetual until revoked |
| `PERSONAL_RESALE` | As above, and may be resold through the marketplace. The licence moves to the buyer and the seller's licence ends (§6 transfer chain). | `VIEW_IN_APP`, `PERSONAL_USE` | yes | yes | no | no | perpetual until revoked |
| `COMMERCIAL_NO_RESALE` | Personal and commercial use. Cannot be resold. | `VIEW_IN_APP`, `PERSONAL_USE`, `COMMERCIAL_USE` | no | no | no | no | perpetual until revoked |
| `COMMERCIAL_RESALE` | Personal and commercial use, and may be resold through the marketplace as a transfer. | `VIEW_IN_APP`, `PERSONAL_USE`, `COMMERCIAL_USE` | yes | yes | no | no | perpetual until revoked |

**Notes for the owner's review:**
- Only the two `*_RESALE` codes could ever satisfy the capacity-lot eligibility contract (D-049 item 13).
- Every derivative flag is `no`. §6 requires explicit derivative rights, and none are proposed until their legal meaning is defined.
- No fixed-term codes are proposed for V1.
- **Tension to resolve:** under §0A, Owned Things are viewed in the app only, with no download, share or export. What `COMMERCIAL_USE` can mean for content the buyer cannot take out of the app is exactly what the owner and counsel must define, or the two `COMMERCIAL_*` codes can be dropped from V1.
- The product card's "Licence: Transferable" indicator (§25) would be derived from `transfer_allowed`.

## D-051 — P5 go-ahead: pooled capacity, licence types and fail-closed controls · Owner decision (P5 implementation instruction, 2026-09-27) — resolves Q-043, Q-045, Q-046; amends D-049 items 1 and 9; approves D-050 in part
The owner started P5 and decided the questions left open by D-049:
1. **Q-043 / D-050 — licence types.** V1 has exactly two platform licence types: `PERSONAL_NO_RESALE` and `PERSONAL_RESALE`. There is no commercial-use licence in V1. They are STrading platform licences: they grant no copyright ownership and no external commercial rights. The versioned `licence.types` registry of D-050 is adopted for these two codes (seeded by migration 0007).
2. **Q-045 — the intended model is POOLED.**
   - POOLED capacity is the intended V1 business model, and ORIGINAL and RESALE listings both use the pooled ceiling.
   - The §12 legal gate stays: `FEATURE_FLAG_POOLED_RESALE_CAPACITY` is FALSE in production until legal counsel approves. Legal approval has **not** happened.
   - The P2 configuration rules stay: POOLED can only be configured while the flag is on. The model is never silently substituted: POOLED without the flag grants no capacity, and ITEM_BOUND applies only when it is the configured model.
   - Zero eligible capacity means a user cannot create a sellable listing. There is no free ceiling. Consequence, recorded: while the configured model is ITEM_BOUND, an ORIGINAL product (which has no purchased-item lot) has no capacity, so ORIGINAL listings fail closed until the pooled model is lawfully enabled.
   - This amends D-049 item 1 ("ITEM_BOUND stays the safer production model"): ITEM_BOUND stays the *configured default* while the legal gate is closed; it is not the intended model.
3. **Q-046 — pending controls fail closed.** A listing with a required control in `PENDING_CONTROL` is **not** published and **not** discoverable. P5 never treats "P8 is not implemented" as a pass and never fabricates a P8 result. Consequence, recorded: in real use no listing reaches discovery before P8 supplies authoritative results.
4. **The ORIGINAL rights gate (owner rule A).** An ORIGINAL listing needs the seller's authoritative, accepted `ORIGINAL_CREATION` provenance, an eligible product and version, the moderation path and sufficient capacity. Q-049 records how this compares with PDF §7 and §28.
5. **Confirmed from D-049:** one copy per listing; RESALE of an authorized product needs no second moderation; metadata edits never swap content; payment destinations stay in P6; P8 controls are never fabricated; ₹101 minimum and ₹10,000 maximum; the three PDF discovery bands with price sorting; no random feed; no free-text search in P5; capacity lots only from eligible completed purchases (P6).
6. **Q-047 and Q-048** are resolved from the PDF and these decisions in D-052.

## D-052 — Phase 5 engineering specifics · Implementation decision (P5, 2026-09-27) — resolves Q-047, Q-048; implements D-049 and D-051
The engineering choices made to implement D-049 and D-051. None changes a business rule; the owner reviews them with the P5 PR.

**Resolutions (Q-047, Q-048).**
- **The buyer hold (Q-047).** P5 builds the listing-side hold as a service interface (`listings.lifecycle.hold_listing`) with race tests; P6's `POST /v1/orders` calls it inside its own transaction. There is no P5 buy endpoint, because order creation includes the payment instruction P5 must not build (D-049 item 8). The hold takes a caller-supplied expiry (order timers are Q-005, P6) and returns a server-generated **hold token**; releasing the hold and completing the sale need the token, so a stale caller can never undo a newer hold. An expired hold is available again: discovery and a new hold treat it as available, and `expire_holds` tidies the state for a future sweeper (D-014).
- **What a cancelled order releases (Q-047).** The buyer's hold only: the listing returns to `PUBLISHED`, and the seller's capacity reservation stays active, because the listing is available again. A seller cancellation or a staff removal releases the reservation; a sale consumes it. A released listing is shown and buyable only while its seller, product and licence are still eligible (checked live by discovery and by the hold), so no separate "ineligible" state is needed.
- **Discovery (Q-048).** `GET /v1/listings`, the owner's "listing discovery endpoint" (PDF §59 names `GET /v1/products`; that list endpoint is not built). Default order: newest published first (§27's "freshness"; P5 has no relevance or review signals). `price_asc` and `price_desc` work with or without a band. Bands apply exactly as written, inclusive at both ends, so a ₹500 listing appears under both of the first two filters; prices are in paise, so ₹1,999.01–₹1,999.99 falls in no band but appears unfiltered. No other §25 filter in P5 (category, licence type, rating, newest, popular and resale-permitted wait for an owner decision). Unknown query parameters are ignored; there is no search parameter. Paging uses an opaque server cursor bound to the sort.
- **Detail page (Q-048).** `GET /v1/listings/{id}` shows the §26 fields (preview, title, type, description, file information, price, licence, resale rights, purchase reward with the verbatim disclaimer, version) and **no seller identity** (§42). The creator-information section stays empty in P5.
- **Metadata and price edits (Q-048).** `PATCH /v1/listings/{id}` edits the display title and description of ORIGINAL and RESALE listings (owner rule J) in `DRAFT`, `PENDING_CONTROLS` and `PUBLISHED`, without re-moderation. The price changes only in `DRAFT`, because the reservation is sized to it (also enforced by the database trigger). No edit can change the product, version, file, licence code or source licence (no column grant).
- **The listing-limit preview.** `POST /v1/listings/resale-preview` (the owner's path; the listing does not exist yet while the price is typed, §13 step 7) returns `max_allowed`, `min_allowed`, `within_limit` and an explanation worded as a listing limit, never a balance (§79).

**Schema (migration 0007).**
- Licence tables (`licenses`, `license_status_events`, `licence_transfer_events`) with the registry code, its policy version and the permission snapshot; read-only in P5.
- `listings` with the `hold_*` columns (buyer, token, reference, expiry, time) and `sale_order_id`; a `CHECK` that the hold columns are set exactly while `LOCKED` and never to the seller; one non-terminal listing per licence (partial unique index).
- Append-only `listing_status_events` and `listing_control_results`.
- Capacity: immutable lots (`UNIQUE(source_order_id)`, `UNIQUE(source_license_id)`, total = principal + reward); reservations (one per listing) whose end is a separate unique **closure** row (`CONSUMED` or `RELEASED`), so the whole ledger is append-only; consumptions (`UNIQUE(sale_order_id, lot_id)`); adjustments (P10). `ledger.resale_capacity_lot_balances` derives the remaining capacity.
- Foreign keys to `core.orders` are added in P6 (the columns exist now).

**Guards.** A trigger keeps new listings `DRAFT`, limits the consumer API role to the P5 transitions, keeps terminal states closed, allows `SOLD` only from `LOCKED`, fixes the price after `DRAFT`, and requires `core.listing_controls_passed` for `PUBLISHED` (every P8 control passed and no latest `FAILED`), for every role including the owner. A second trigger stops the consumer API role from recording a P8 control as anything but `PENDING_CONTROL`. Column grants: the API role writes only the P5 listing columns, reservations and closures; the admin role writes decisions, sale completion, lots, consumptions and adjustments; nobody writes licences in P5.

**Concurrency.** Capacity reads and writes for one user run under a transaction-scoped advisory lock on that user (`pg_advisory_xact_lock(hashtextextended('capacity:<user>', 0))`, the runtime-configuration pattern) instead of D-015's `SELECT … FOR UPDATE`: there is no mutable capacity row to lock, and the advisory lock also serializes the first reservation of a user with no lots. Lock order: listing row, then capacity scope. The hold locks the listing row and re-checks availability, so exactly one concurrent buyer wins.

**Capacity model reading.** `effective_capacity_model` returns POOLED only with the flag on, ITEM_BOUND when configured, and nothing otherwise. Under ITEM_BOUND a RESALE listing is bounded by the lot of the licence it resells (also capped by the user's overall availability, so capacity reserved under another model is never counted twice); an ORIGINAL listing has no capacity. FIFO consumption takes lots oldest first (`created_at`, then id).

**Interfaces for later phases (no endpoints).** P6: `hold_listing`, `release_hold`, `expire_holds`, `complete_sale` (consumes FIFO, marks `SOLD`) and `issue_lot_for_completed_purchase` (reads the licence facts from the database and applies the D-049 item 13 contract; returns nothing for an ineligible purchase). P8: `record_control_result` (publishes when every control has passed, freezes when one fails); the outbox event `listing.publication_requested` lists the pending controls. P10: `decide_product_moderation` and `freeze_listing` (a staff principal with MODERATOR, ADMIN or SUPER_ADMIN, per the proposed SECURITY_MODEL matrix).

**Errors.** `PRICE_LIMIT_EXCEEDED` (422, `max_allowed`), `PRICE_BELOW_MINIMUM` (422, `min_allowed`), `RIGHTS_NOT_VERIFIED` (409), `RESALE_NOT_PERMITTED` (403), `LISTING_UNAVAILABLE` (409, for P6). A missing or malformed P5 policy answers `503` (fail closed).

**Abuse limits** (engineering defaults, not business limits): 30 listing creations and 600 listing-limit previews per user per hour.

**Tests.** P5 code creates no licence and no lot. Integration tests seed licences and approved products through the test harness (as the table owner) and issue lots through the real P6 interface on the admin role; P8 results are recorded only through the P8 interface on the admin role.

## D-053 — Rate results round down to the paisa · Owner decision (P5, 2026-09-27) — supersedes D-007's half-up rounding for rate calculations
- **Every rate calculation drops any fraction of a paisa (rounds down):** the purchase reward (6.2% + ₹5), the referral commission (0.5%) and any other basis-point rate. The owner's example: ₹2,129 × 6.2% + ₹5 = ₹136.998 → **₹136.99**, not ₹137.00.
- Formula: `reward_paise = round_down(price_paise × rate_bps / 10000) + fixed_reward_paise`, in integer arithmetic `(price_paise × rate_bps) // 10000` for non-negative amounts. When a rate is applied to a negative amount (a reversal), the fraction of a paisa is dropped symmetrically, so a recomputed reversal equals the exact negation. This concerns fractions of a paisa only; balances themselves may be negative and are never clamped (D-054).
- Whole-paisa results are unchanged: ₹2,000 → ₹129.00, ₹700 → ₹48.40, ₹5,000 → ₹315.00 (D-040's expected values stand). The referral commission on ₹2,000 stays ₹10.00; on ₹2,129 it is ₹10.64 (1,064.5 paise → 1,064).
- Implemented in `backend/src/strading/domain/money.py` (`round_down_div`, `apply_rate_bps`), a documented change to a P2 component. `round_half_up_div` stays available but no rate uses it.
- Everything else in D-007 and D-040 stands: paise, basis points, 1 point = ₹1, behaviour points in tenths, no floats. The P6 reward configuration records the rounding rule as `DOWN_PAISE`.

## D-054 — Capacity deficits carry forward; over-commitment and seller overpayment are deducted automatically · Owner decision (P5, 2026-09-27) — clarifies D-039 for capacity; builds on D-015; **item 4 superseded by D-066 (2026-09-28): an overpayment is never deducted automatically**
The owner explained how a user's value balance (the resale capacity, "total value for selling items", §35/§37) behaves:
1. **Deficits carry forward.** An admin may deduct value from the seller's side or any side (for example after a person sent too much money and asked support for help). The derived total may reach zero or go **negative**. It is never clamped or reset in the ledger; later eligible purchases first offset the deficit, because every figure is a sum of append-only entries. Only the usable listing ceiling is floored at zero, so a user with zero or negative capacity cannot list.
2. **Admin credits are usable.** A positive adjustment not tied to a purchase lot (for example §35 "raise the value") counts towards the ceiling and is consumable: a pooled sale takes the lots first (FIFO), then the credit (a consumption row without a lot).
3. **Over-commitment is identified and deducted automatically.** Publication already reserves capacity, so two listings can never be published beyond the available capacity (race-tested). If capacity falls after publication (a correction) and the listings sell, the sale still completes: the part the lots and credit cannot cover is recorded as a consumption without a lot, which becomes a deficit on the seller that later purchases offset. The system flags it (audit `capacity.deficit_recorded`, outbox `capacity.deficit_recorded`) for staff review. `capacity.position` reports the total, the reserved amount and the over-committed amount for monitoring.
4. **Seller overpayment is deducted.** Whenever extra payment reaches the seller's side, that extra amount is deducted from the seller's capacity by an automatic SYSTEM adjustment (`deduct_seller_overpayment`), recorded once per order (a unique source index), and flagged when it leaves a deficit. **P6 verification decides that an overpayment happened and its amount** and calls this interface; P5 has no caller.

**Schema (migration 0007, amended before merge):** `resale_capacity_consumptions.lot_id` may be NULL (drawn from the pool credit or recorded as a deficit); `resale_capacity_adjustments` gains `actor_type` (`ADMIN` or `SYSTEM`; `admin_id` only for ADMIN), `source_type` (`SELLER_OVERPAYMENT`) and `source_ref` (the order), with a unique index on the source.

**Rounding is separate.** D-053's "symmetric, towards zero" note only concerns the fraction of a paisa when a rate is applied to a negative amount (so a reversal equals the exact negation). It never clamps a balance to zero.

## D-055 — Canonical order state machine · Owner decision (P6 prerequisites, 2026-09-27) — resolves C-009; supersedes D-006
The owner approved the PDF-consistent order state machine and all five points below. Settlement states (§18) stay a separate state machine on the settlement record (C-015).

**Stored order states** (the §62 names, without the two UI-only labels):

| State | PDF source | Meaning |
|---|---|---|
| `AWAITING_BUYER_EVIDENCE` | §14 `PAYMENT_PENDING / AWAITING_EVIDENCE`, §62, §0A `PENDING` | The initial state. Order created, listing locked (P5 `hold_listing`), payment instruction frozen, all in one transaction. The buyer pays outside the app and submits a UTR and screenshot. |
| `AWAITING_SELLER_EVIDENCE` | §62, §15, §9, §0A `PENDING` | The buyer's evidence is in; waiting for the seller's UTR and screenshot. |
| `VERIFYING` | §62, §15, §18 | Both evidence packages are in; `TransactionVerificationService` runs. |
| `UNDER_REVIEW` | §15, §62, §91 | No authoritative source or a discrepancy; staff decide. Requests for stronger evidence (§15) happen here without a state change. |
| `VERIFIED` | §15 `PAYMENT_VERIFIED`, §56, §77 `PAID` | Recorded in the status history only, always followed by `COMPLETED` in the same §56 finalization transaction. No committed "verified but not finalized" order exists. |
| `COMPLETED` | §56, §91 | Finalized: licence, owned item, reward, capacity lot and settlement. The listing becomes `SOLD` (P5 `complete_sale`). |
| `REJECTED` | §15, §62 | Verification failed; no entitlement is created. |
| `EXPIRED` | §62, §56 | Abandoned before the buyer submitted evidence. |
| `CANCELLED` | §62, §17, §59 | Cancelled before verification. |
| `FROZEN` | §62, §0A, §21A | Admin or fraud hold from any open state; returns to the previous state or ends in `REJECTED` or `CANCELLED`. |

**PDF name mapping.** `PENDING` (§0A) and `PAYMENT_PENDING` (§14) cover the pre-verification states, and the app shows "pending" for all four of them. `PAYMENT_VERIFIED` (§15) and `PAID` (§77) are `VERIFIED`. `ORDER_LOCKED` and `PAYMENT_INSTRUCTION_SHOWN` (§62, §91) are UI labels the app shows during `AWAITING_BUYER_EVIDENCE`, not stored states; other buyers see the P5 listing state `LOCKED`.

**Transitions:**
```
(Buy) ─► AWAITING_BUYER_EVIDENCE ─(buyer UTR + screenshot)─► AWAITING_SELLER_EVIDENCE
         │  └─(timeout)─► EXPIRED                              │
         └─(buyer cancel)─► CANCELLED               (seller UTR + screenshot)
                                                               ▼
                                        VERIFYING ─(no source / mismatch)─► UNDER_REVIEW
                                            │                                  │         │
                                            └─(authoritative match)─┐  (staff approves) (staff rejects)
                                                                    ▼          ▼          ▼
                                                     VERIFIED ─► COMPLETED    ...      REJECTED
any open state ─(admin/fraud)─► FROZEN ─► back to the previous state, or REJECTED / CANCELLED
```
Every transition is checked server-side against one transition table, written to `order_status_history`, idempotent and audited (§56, §57). Terminal states: `COMPLETED`, `REJECTED`, `EXPIRED`, `CANCELLED`.

**Owner-approved points:**
- **(a)** Buyer evidence comes first. The seller-evidence endpoint is unavailable (`CONFLICT_STATE`) until the buyer's evidence is submitted (§9, §15, §91). D-006's "either side first" sub-statuses are dropped.
- **(b)** The buyer may cancel only while the order is `AWAITING_BUYER_EVIDENCE` (the §17 limit of 4 cancellations per hour applies). After the buyer's evidence is submitted, cancellation requires staff handling with a reason, because money may already have been sent.
- **(c)** `REJECTED` releases the listing (P5 `release_hold`), because no completed sale or entitlement exists. `EXPIRED` and `CANCELLED` release it too (§17). The seller's capacity reservation stays active (D-052).
- **(d)** Automatic expiry applies only to `AWAITING_BUYER_EVIDENCE`. Once the buyer's evidence is submitted, the order never expires automatically and the listing hold must not lapse. P5's hold has a fixed `hold_expires_at`, and `hold_listing` accepts a listing whose hold has expired, so P6 must extend the hold when the buyer's evidence arrives (a listings-module code addition, no migration). The lock duration is Q-005 (resolved by D-056: 29 minutes, the owner's value).
- **(e)** No `REVERSED` order state in P6. The refund and reversal lifecycle is decided in the refund phase (P9, Q-014).

**Still open and handled separately:** the timers and deadlines (Q-005, since resolved by D-056), what happens when the seller never submits evidence (Q-036, since resolved by D-059), whether `VERIFYING` can reach `VERIFIED` without staff in V1 (Q-029, D-017; since resolved by D-058: never in V1), and the settlement record's timing (C-015, D-036).

## D-056 — Order timers and deadlines · Owner decision (P6 prerequisites, 2026-09-27) — resolves Q-005; builds on D-055
**Order lock and buyer evidence deadline: 29 minutes (owner's value).** The PDF requires a lock period that expires safely (§56) and an instruction `expires_at` (§88), but gives no duration; **29 minutes is the owner's explicit P6 decision, not a PDF value.**
- There is one buyer timer. The 29-minute order lock is also the buyer's evidence deadline. If the backend has not accepted the buyer's required UTR + screenshot evidence within 29 minutes of order creation, the order becomes `EXPIRED`, the listing is released (P5 `release_hold`) and the payment instruction expires according to its `expires_at`.
- "Accepted" means the backend has committed a valid buyer evidence submission; the screenshot upload and its scan therefore fall inside the 29 minutes.
- The duration is stored as **versioned policy configuration** (§89 "manual payment/evidence policy"), stamped on each order, and never hard-coded in Flutter or in the API. The app only shows the backend's `lock_expires_at`. P6 fails closed without the policy (no order can be opened), as `uploads.rules` does in P4.

**Seller evidence timer.** It starts when the backend accepts the buyer's required UTR + screenshot evidence and the order enters `AWAITING_SELLER_EVIDENCE` (D-055 item a). That moment is T+0 in §17 (the order is still pending, §0A). The actions are exactly the PDF's (§0A, §17, §18, §21A):

| Time after T+0 | Action |
|---|---|
| 12 h | freeze the associated seller entitlement/settlement; −2 behaviour points; audit and behaviour event; in-app message to the seller |
| 48 h | −2 more |
| every further 24 h (72 h, 96 h, …) | −2 more |
| points reach 4 or below | open an `ADMIN_INTERVENTION` case (§21A) |

- The 12, 48 and 24 hour values and the −2 step are PDF values, stored in the versioned "seller evidence timeout policy" (§89).
- Timer actions are server-generated, idempotent (one row per order, rule and step), append-only and auditable.
- Once the seller's evidence is submitted, further timeout deductions stop for that order. They also stop when staff end the order.

**No automatic unfreeze.** A seller entitlement/settlement frozen at 12 hours is never unfrozen automatically. Late seller evidence may proceed through verification and review; the behaviour deductions already made remain (append-only, restored only through the §18 admin route); restoration and final settlement are handled through the staff decision and the §56 finalization path.

**Still open and handled separately:** what the 12-hour freeze acts on before verification (C-015, D-036) and what happens when the seller never submits evidence (Q-036, since resolved by D-059).

## D-057 — No platform fee in V1 · Owner decision (P6 prerequisites, 2026-09-27) — resolves Q-017
The PDF provides a `platform fee` field on the seller entitlement (§88) and a versioned "marketplace fee" policy (§89), but no amount, payer or collection method, and under the manual model the buyer pays the seller directly (§0A, §13, §14, §18), so the platform never holds the money. The owner decided:
- **The marketplace/platform fee is ₹0 in V1.** It is a versioned policy (§89 "marketplace fee") whose V1 value is zero, and every order and settlement is stamped with that policy version.
- **Settlement records still include the platform-fee field, explicitly zero** (§88). The fee is recorded, never omitted.
- **Gross seller entitlement is the verified order amount.**
- **System/payment charge is zero** in the current no-gateway V1 model, unless an actually applicable payment or system charge is defined later (by a new decision). Ordinary deductions keep the §88 wording "System/Payment Charge"; "Chargeback" is reserved for an actual payment dispute.
- **Net entitlement is derived** from the recorded gross amount minus the zero V1 platform fee and charges.
- **The buyer pays exactly the order amount** to the seller's frozen bank/UPI payment destination (§13, §14). Nothing is added on the buyer's side.
- **No collection mechanism is built:** no invoice, seller debt or fee receivable, and no deduction from reward, referral commission or resale capacity for a platform fee. The five value concepts stay separate (§0).
- **A future non-zero marketplace fee requires a new owner decision** specifying the amount or rate, who pays, the collection mechanism and the policy version, with legal review (§89).
- The §89 "System Chargeback rule" concerns disputes and reversals and stays with refunds (P9, Q-014).

## D-058 — V1 payment verification is manual staff verification only · Owner decision (P6 prerequisites, 2026-09-27) — resolves Q-029; approves D-017 with one check removed; items (a)–(c) superseded by D-060
*Items (a), (b) and (c) are superseded by the owner's D-060 (automatic evidence matching, staff only on problems). The business fact and items (d)–(g) stand as D-060 describes.*
**Business fact confirmed by the owner:** STrading has **no** authorized bank/PSP statement, reconciliation API or other authoritative payment-reconciliation source for V1. By §1 and §15, V1 payment verification is therefore manual staff verification only.

- **(a) Manual adapter only.** `TransactionVerificationService` uses `ManualReviewAdapter` only in V1. It never autonomously returns `VERIFIED`. Once both evidence packages are in, the order moves `VERIFYING` → `UNDER_REVIEW` (D-055). The PDF sets no time limit on `UNDER_REVIEW`.
- **(b) Evidence never verifies by itself.** Matching UTRs, matching amounts, screenshots, seller evidence, buyer evidence or any client success flag never verify an order automatically (§15 critical rule; §82 threat 23, collusive evidence). They are evidence and signals only.
- **(c) Pre-checks are signals only.** They sort and prioritize the review queue and never independently approve, reject, punish or release an order (§40). Users never see them (§16, §60). V1 pre-checks: the amount claimed differs from the order amount (§14, §17); an invalid UTR format (§89 UTR verification policy); a UTR already used on another order (§82; the uniqueness rule is D-018); a reused evidence file hash (§16 step 5); buyer–seller relationship and self-trade signals (§41). **D-017's "evidence timestamp before order creation" check is removed**: it is not a PDF requirement and relies on metadata the user controls.
- **(d) Staff outcomes.**
  1. **Approve** → `VERIFIED` → `COMPLETED` in the single §56 finalization transaction, which re-checks the order, the evidence and the buyer's and seller's account status first.
  2. **Reject** → `REJECTED`, and the listing is released per D-055 (c). A false-UTR incident is recorded where the case requires it (§18; the incident definition is Q-011, P8).
  3. **Request additional evidence** (§15) → the order stays `UNDER_REVIEW`, using the payment-review case (`POST /v1/payment-review-cases/{id}/additional-evidence`) and the support conversation.

  Every decision is audited, including "verification manually overridden" (§67); staff need step-up authentication (SECURITY_MODEL).
- **(e) Amount actually received.** The reviewer records the amount actually received, confirmed from the evidence, on the verification record:
  - equal to the order amount → normal approval;
  - greater than the order amount → approval is allowed; the excess is recorded, and `deduct_seller_overpayment` (D-054) runs once per order during finalization *(superseded by D-066: nothing is deducted automatically)*. Returning the excess to the buyer is a refund matter (P9);
  - less than the order amount → **never verified or completed**. Staff request more evidence or reject. No partial completion.
- **(f) Where the decision lives.** P6 contains the service-layer staff verification use case and its tests; the staff-facing admin endpoint is deferred to P10. Q-038 decides which staff roles may perform the decision.
- **(g) Future automated adapters** (for example a bank or PSP reconciliation adapter) plug into the same interface and require an authoritative source, legal and technical availability, an explicit owner decision and configuration enablement (§16). Never scrape consumer banking apps or bypass authentication.

## D-059 — When the seller never submits the required evidence · Owner decision (P6 prerequisites, 2026-09-27) — resolves Q-036; builds on D-055, D-056, D-058
The PDF describes the seller's escalation in detail but not how such an order ends. The owner approved the proposal with one correction (item e).
- **(a) Never complete an order without the required seller-side payment evidence** (§0A overrides older sections). There is no exception allowing staff to complete an order on buyer evidence alone, even with stronger buyer evidence. The buyer receives no licence, owned item, reward or capacity (§0A, §56).
- **(b) The PDF escalation continues** until the requirement is resolved (D-056): 12 h freeze the seller entitlement/settlement and −2 behaviour points; 48 h −2; every further 24 h −2; at 4 points or fewer an `ADMIN_INTERVENTION` case (§21A). All actions are server-generated, idempotent, append-only and audited. Staff may message the seller and request evidence through the in-app message box and support (§15, §18).
- **(c) No automatic cancellation; staff may end the order.** An unresolved order may be ended by staff as `CANCELLED` with an explicit audited reason such as `SELLER_EVIDENCE_MISSING` (D-055 item b). This:
  - does not count against the buyer's §17 limit of 4 self-cancellations per hour;
  - does not penalize the buyer merely because the seller failed to provide evidence (no false-UTR incident);
  - stops further timeout deductions (D-056); deductions already made remain;
  - releases the listing only when the seller and listing are otherwise eligible to return to discovery (P5 eligibility is checked live).

  Staff may also move the order to `FROZEN` while investigating (D-055).
- **(d) Refunds stay outside P6.** The buyer paid the seller directly, so the platform cannot return the money itself. P6 records the cancellation, its reason and the audit information needed for the later admin-controlled refund investigation (§64, P9, Q-014). No refund logic is implemented in P6.
- **(e) "Payment not received" is a statement, not evidence (owner correction).** The seller may submit a "payment not received" statement. The system records it append-only as a seller-side statement and review signal (a verification event, audited, visible to staff). It is **not** written as a payment evidence submission, and:
  - it is not equivalent to the required UTR + screenshot/confirmation;
  - it does not satisfy the seller evidence requirement;
  - it does not stop the seller timeout;
  - it does not verify the payment and does not change the order state;
  - staff must investigate and resolve the case through the defined D-055 paths: request evidence (§15, §18), `FROZEN`, then `REJECTED` (with a false-UTR incident where the buyer cannot establish a genuine payment, §18) or `CANCELLED`.

  No new evidence or verification state is introduced; the PDF supports none.

## D-060 — Automatic buyer ↔ seller evidence matching, staff only on problems · Owner V1 exception (P6, 2026-09-27; *what happens after a failed match is refined by D-068: held, review only on request*) — supersedes D-058 items (a), (b) and (c); overrides PDF §1, the §15 critical rule and §91 rule 3 by explicit owner decision
**This is an explicit owner exception to the PDF.** The PDF says that without an authoritative reconciliation source an order must go to manual/admin verification, and that a UTR or screenshot is never proof (§1, §15, §91 rule 3). D-058 recorded that V1 has **no** authorized bank/PSP statement or reconciliation source; that fact stands. The owner nevertheless decided that in V1 the system collects the buyer's and the seller's payment details and **matches them automatically, not by a human**; staff intervene only when a problem occurs.

**What automatic matching is, and is not.** It compares what two parties submitted and analyses their screenshots. **It is not bank or payment confirmation and never proves that money moved.** The owner accepts the remaining risk: two unlinked accounts that invent the same fresh UTR and matching screenshots can pass. The anti-collusion signals below reduce that risk; they cannot remove it.

**Evidence collected (owner, P6 instruction section 6).**
- Buyer: UTR/reference, amount paid, payment route (bank, UPI or QR) and a payment screenshot.
- Seller: UTR/reference, amount received, payment route and a payment screenshot.
- Typed fields and the raw evidence are stored separately and never overwritten (a replacement is a new version, §16 step 9). Every file is authenticated to its submitter, bound to the order, the user and the buyer/seller role, type- and size-checked, malware-scanned, SHA-256 hashed, stored privately with no public URL, and audited (§16). Reuse is detectable.

**OCR (owner requirement; not in the PDF).** Server-side OCR runs on every payment screenshot, only after authentication, type and size validation, malware scanning, evidence binding and hashing. It extracts, where reliably readable, the UTR/reference, the amount, the route/provider, the transaction date/time and the beneficiary/payee. OCR values are stored apart from the typed values (`BUYER_TYPED_*` / `BUYER_OCR_*`, `SELLER_TYPED_*` / `SELLER_OCR_*`) and never replace them. The engine, engine version, extraction time, extracted values, confidences, detected fields and result are stored and audited. **OCR is a consistency and risk signal, never proof.** The transaction date/time is stored for staff only and is not a blocking check (the owner removed the timestamp check in D-058).

**Screenshot integrity analysis (owner requirement).** An `EvidenceIntegrityService` produces **risk signals** of possible editing: re-encoding or compression inconsistencies, suspicious local regions, copy/move (clone) patterns and duplicated regions, inconsistent edges or resampling, text/layout and screenshot-template anomalies, suspicious metadata where present, and near-duplicate or reused evidence. It never declares an image legally fake, metadata is never proof, and it **cannot reliably detect every AI-generated or AI-edited screenshot**. The analysis version, signals, risk score, status and timestamps are stored.

**Automatic completion.** `VERIFYING` → `VERIFIED` → `COMPLETED` in **one** §56 finalization transaction, allowed only when every control passes:
1. buyer UTR = seller UTR after canonical normalization;
2. buyer amount = seller amount;
3. buyer amount = the frozen order amount;
4. seller amount = the frozen order amount;
5. OCR can confidently read the UTR and the amount on both screenshots, and every confidently read OCR value is consistent with the typed values;
6. the payment route matches the frozen payment instruction;
7. the UTR is unique (never used on another order);
8. neither screenshot is reused from another order;
9. the buyer and the seller did not submit identical evidence;
10. no self-trade signal;
11. no related-account signal;
12. no circular-trading signal;
13. neither account is frozen, blocked, restricted or red-flagged;
14. the seller's evidence arrived before the 12-hour seller freeze;
15. the seller has not made a "payment not received" statement (D-059 item e);
16. no other blocking fraud or risk signal, and the integrity analysis raised no blocking signal.

The finalization transaction re-checks the order state, the evidence state, the account statuses and every security condition immediately before writing final records.

**Problem path.** Any failed, conflicting or uncertain control sends the order to `UNDER_REVIEW` and opens a payment-review case. The system **never rejects automatically** and never punishes on one heuristic (§40). Staff approve (the same finalization transaction), reject (`REJECTED`, the listing released per D-055 item c) or request additional evidence (D-058 item d).
- OCR that cannot read a required field (UTR or amount), has insufficient confidence, or reads a different UTR, amount or contradictory payment information → `UNDER_REVIEW`, never an automatic rejection or completion.
- An integrity result that is suspicious, contradictory or uncertain → `UNDER_REVIEW`.
- **Underpayment** (any amount below the order amount) never completes automatically; staff request evidence or reject; no partial entitlement (D-058 item e).
- **Overpayment** never completes automatically either. Staff establish the amount actually received; on approval the order completes, the amount received is recorded, and P5 `deduct_seller_overpayment` deducts exactly the verified excess, once per order, with audit and outbox records (D-054) *(superseded by D-066: the excess is recorded only; no automatic deduction)*. Returning the excess to the buyer is P9.

**Anti-collusion (owner: verification is a major anti-collusion mechanism).** Internal signals for repeated buyer ↔ seller pairs, repeated or near-identical UTRs, repeated evidence hashes and reused screenshots, shared devices and related accounts (only data the existing security model already collects), shared payout destinations (§40, §41), reciprocal and circular trading (§42), repetitive amounts or timing, and rapid buyer/seller role switching. **Signal → risk flag → investigation:** a signal never labels a user fraudulent by itself.

**Discovery privacy.** There is no product or seller search by username, no username-based filtering or ranking, and no seller identity in discovery (D-049 item 3 stands). Internally the backend compares buyer and seller identities for self-trade, related-account and circular-trading detection; those relationships are never shown to users.

**Architecture.** Separate services: `TransactionVerificationService` (adapter-based), `EvidenceService`, `EvidenceIntegrityService`, `EvidenceOCRService`, `PaymentMatchService`, `FraudSignalService`, `ManualReviewAdapter`, `PaymentReviewCaseService` and `SettlementFinalizationService`. Verification logic is deterministic and testable outside any route. Verification results distinguish at least `MATCHED`, `MISMATCHED`, `INCONCLUSIVE`, `UNDER_REVIEW`, `REJECTED` and `VERIFIED`. Internal scores are never shown to users.

**Future sources (D-058 item g stands).** An authorized bank/PSP/reconciliation adapter may be added only when legally and technically available, explicitly approved and enabled by configuration. Never scrape PhonePe, Google Pay, Paytm or any banking app, never bypass authentication, and never present a screenshot as bank confirmation.

**What stays from D-058:** the business fact (no authoritative source), item (d) staff outcomes, item (e) amount rules (overpayment now staff-only as above), item (f) the staff use case at the service layer with the endpoint in P10 (roles per D-062 item 4), and item (g).

## D-061 — The provisional seller settlement record · Owner decision (P6, 2026-09-27) — resolves C-015; approves D-036 as tightened
The owner approved Decision 6 as proposed:
- **(a)** One settlement record per order, created in the order-creation transaction in `PENDING_BUYER_EVIDENCE`, so §0A, §17, §18 and §38 can act on it before verification. Its existence is not completed proceeds; only `COMPLETED` means the seller's proceeds are recorded (§56).
- **(b)** The amounts never need rewriting: the order amount is frozen at creation (§14), and under D-057 gross = the verified order amount, platform fee = ₹0, system/payment charge = ₹0, net = gross. The record carries those figures and the fee-policy version from the start; only its status changes, and every change is an append-only `settlement_events` row. An overpayment does not change the gross (D-054, D-060).
- **(c)** Its states follow the order, using only the §18 names: `AWAITING_BUYER_EVIDENCE` → `PENDING_BUYER_EVIDENCE`; `AWAITING_SELLER_EVIDENCE` → `PENDING_SELLER_EVIDENCE`; `VERIFYING` → `VERIFYING`; `UNDER_REVIEW` → `UNDER_REVIEW`; the 12-hour seller timeout and a staff or fraud freeze → `FROZEN`; `COMPLETED` → a `VERIFIED` event then a `COMPLETED` event in the one §56 transaction; `REJECTED`, `CANCELLED` or `EXPIRED` → `REJECTED` with the order's reason recorded; `REVERSED` exists but has no P6 transition (refunds, P9).
- **(d)** A frozen settlement stays frozen (D-056 item d): later order progress does not unfreeze it; it leaves `FROZEN` only through a staff decision (the §56 approval, or ending the order).
- **(e)** Nothing else is created early: no reward, licence, owned item, capacity lot or commission before §56 (D-037).
- **(f)** An `EXPIRED` or `CANCELLED` order ends its settlement as `REJECTED` with the order's reason; the word does not mean the seller did anything wrong.
- **(g)** `VERIFIED` and `COMPLETED` happen together in finalization: the buyer paid the seller directly, so there is no later payout step.

## D-062 — P6 prerequisite answers · Owner decisions (P6, 2026-09-27) — resolves Q-003, Q-012, Q-013, Q-038 and Q-006(a); item 4 superseded by D-064 item 4; item 1's "no resale capacity" superseded by D-065 item 1 (2026-09-28) · *item 5's "no restriction" superseded by **D-076** item 3 (automatic restriction at the floor)*
1. **Seller ₹5 (Q-003).** A `SELLER_EVIDENCE_REWARD` entry in the seller's reward ledger for submitting a genuine UTR and screenshot: 5 non-cash reward points (1 point = ₹1, D-040), credited **only when the order is `COMPLETED`** (§24 "after the UTR verification successfully done"; D-037), shown as a reward. The seller receives it in the in-app message box as a "Bonus for successful selling" (the message box is built later; P6 records the outbox event). It creates no resale capacity.
2. **Payment destinations (Q-012): no approval system.** When listing a product, the seller supplies bank beneficiary details, UPI IDs or a UPI QR code, or several of them (§0A, §13 step 8). The details are saved server-side, encrypted and masked on read, so the seller never retypes them. A seller keeps at most 5 non-removed destinations (§13, §88). Adding, removing or re-activating a destination changes payout details and requires step-up authentication (§48). At BUY the buyer chooses the payment route (§0A); the backend freezes **exactly one** healthy destination of that route on the order (§13, §18, §88: one active instruction per order). A running order never changes its destination. If no healthy destination of the route exists, no order is created.
3. **Destination health (Q-013).** When **3 distinct buyers** cancel within **1 hour**, citing that the destination is not working, the destination stops being used for new orders (§13); later orders automatically use another healthy destination of the seller. When the seller re-activates the destination with step-up, its count restarts. The threshold and the window are versioned policy.
4. **Review roles (Q-038).** FINANCE, ADMIN and SUPER_ADMIN may approve or reject orders in the `UNDER_REVIEW` queue. SUPPORT_AGENT may only request additional evidence.
5. **Behaviour floor (Q-006 a).** Behaviour points never go below **4**. Reaching 4 red-flags the account: an `ADMIN_INTERVENTION` case opens (§0A, §21A). Later timer steps are still recorded, with no further points taken. Q-006 (b)–(d) stay open for P8.
6. **P6 scope (owner's P6 instruction).** P6 builds what the seller-evidence timers need (behaviour events with derived points, the floor and the intervention-case record) and the anti-collusion signals the matcher needs. P8 keeps the rest: behaviour accounts at sign-up, recovery points (Q-007), false-UTR incidents and penalties (Q-011), referral accountability, restrictions and the full fraud engine with cases and scoring. C-004 (who may exceed the 6.2% reward) is deferred to P10: P6 only reads reward overrides, and nothing can create one before the admin API exists.

## D-063 — Phase 6 engineering specifics · Implementation decision (P6, 2026-09-28) — implements D-055 to D-062 · *(the problem path to `UNDER_REVIEW` is refined by D-068: a mismatch is held and review opens only on request; the overpayment deduction is removed by D-066; the upload groups are superseded by D-067)*
The engineering choices made to implement D-055 to D-062. None changes an owner decision; the owner reviews them with the P6 PR.

**Schema (migration 0008).** One migration. It adds:
- payout destinations (`core.payout_destinations`) and the per-listing selection (`core.listing_payment_destinations`);
- destination health events;
- orders, their append-only status history and cancellations;
- the frozen instruction snapshot (`core.manual_payment_instructions`, one per order);
- evidence files, submissions (versioned per order and role), OCR results and integrity results;
- seller "payment not received" statements;
- verification records and events, review cases with their evidence, and payments (a UTR backs at most one payment; `SYSTEM_MATCH` requires an exact amount);
- owned items and reward overrides (read-only in P6);
- `ledger.reward_ledger` with the derived `ledger.reward_balances` view;
- `ledger.settlements` and settlement events;
- `ledger.behaviour_events`, `core.admin_intervention_cases` and `core.fraud_signals`.

It adds the P6 foreign keys to the P5 columns (`listings.sale_order_id`, licence and capacity order references) and lets `core.uploads` target an order (`order_id`, purpose `PAYMENT_QR`, `product_id` nullable, a CHECK that each purpose has exactly its target). Guards run for every role:
- `core.guard_order`: legal transitions only, terminal states closed, money and snapshot columns fixed;
- `ledger.guard_settlement`: D-061 transitions, fee fixed at zero (D-057);
- `core.guard_payout_destination`: at most 5 non-removed destinations per seller under an advisory lock, and immutable details;
- `core.guard_evidence_submission`.

Ledgers and histories are append-only. Review-case and intervention-case public IDs are 20 characters (`CASE-…`).

**Roles.**
- The consumer API role creates orders and evidence and reads its own data.
- The admin role runs the jobs and staff use cases. The local order-jobs worker (`python -m strading.jobs.worker`, the compose `order-jobs` service, a login in the admin role) polls until Cloud Tasks and Cloud Scheduler arrive (D-014, P12).
- The media role writes evidence files, OCR results and integrity results.

**Payment destinations (D-062 items 2 and 3).**
- A destination belongs to the seller. A listing offers a chosen, ordered subset of them (`PUT /v1/listings/{id}/payment-destinations`); the public listing detail lists only the offered routes.
- At BUY the backend takes the first healthy destination of the chosen route in that order.
- It copies the destination's ciphertext, masked values and IFSC into the order's instruction snapshot, so removing or changing a destination never touches a running order.
- The health rule counts distinct buyers whose `DESTINATION_NOT_WORKING` cancellations fall after the destination's last reactivation.
- Details are sealed by `PaymentDataVault` (see SECURITY_MODEL §7).

**The hold (D-055 item d).** Order creation calls P5's `hold_listing` with the 29-minute expiry. When the buyer's evidence is accepted, the new P5 interface `pin_hold` extends the hold far into the future (the table requires an expiry while `LOCKED`), so a buyer who may have paid never loses the listing. The order's end releases the hold or completes the sale, still with the token.

**Evidence pipeline (D-060).**
- Screenshots go through the P4 upload path: signed PUT, quarantine, ClamAV and format checks. Then the media-processor runs Tesseract OCR (`tesseract … tsv`, English, page mode 6) and the integrity analysis.
- The worker accepts a submission only when the file is clean and, for the buyer, still inside the 29-minute window.
- OCR extracts the UTR (labelled 12-digit references and similar), the amount (₹, Rs, INR), the route and a date string. The date string is stored but never compared (D-058).
- The integrity analysis records these signals, each with a weight:
  - `EDITING_SOFTWARE_METADATA`;
  - `ELA_REGION_INCONSISTENT` (error-level analysis at the estimated JPEG quality, skipped where it is unreliable);
  - `LOW_QUALITY_RECOMPRESSION`;
  - `RE_ENCODED_FROM_JPEG` (a PNG carrying JPEG noise);
  - `CLONE_REGION` (repeated textured blocks);
  - `ANALYSIS_LIMITED`.
- The score is compared with the `verification.matching` policy's block and review thresholds.
- Crop and resampling detectors were tried and dropped: they flagged ordinary phone screenshots.
- None of these outputs proves that money moved.

**Evidence reuse.** A perceptual hash is stored but **never blocks**: two different screenshots from the same payment app measured distance 0. Reuse is therefore detected by an identical file (SHA-256) on another order, or by a UTR read by OCR that belongs to another order's submission or payment. "Buyer and seller sent the same file" also uses the SHA-256.

**Matching and signals.**
- `payments.matching` is a pure, deterministic function of the gathered facts. It runs the D-060 controls and returns `MATCHED`, `MISMATCHED` or `INCONCLUSIVE`; only `MATCHED` goes to finalization, and everything else opens or updates a review case.
- `FraudSignalService` records the anti-collusion signals the matcher needs, using only data already held: device-fingerprint hashes, coarse networks, destination HMACs and order history. The signals include self-trade, shared device or payout destination, reciprocal and circular trades, a repeated pair, a near-duplicate UTR (one edit apart), rapid resale and role switching.
- Blocking signals stop automatic completion only; no signal rejects or punishes anyone (§40).
- Thresholds are the versioned `fraud.signals` policy (engineering defaults). The full engine is P8.

**Finalization (§56).** `payments.finalization.finalize` runs inside the caller's transaction as a savepoint and re-checks every precondition first. If a check fails at that moment, it rolls back its own writes and the order goes to `UNDER_REVIEW` instead. In one transaction it writes:
- `VERIFIED` history, the verification record and the payment;
- `COMPLETED`, and the settlement `COMPLETED`;
- a licence (or the §6 transfer chain) and the owned item;
- P5's `complete_sale`;
- the buyer's purchase reward and the seller's `SELLER_EVIDENCE_REWARD` from the order's reward snapshot;
- the capacity lot through P5's `issue_lot_for_completed_purchase`;
- on the staff path only, the D-054 overpayment deduction *(removed by D-066)*;
- outbox events.

Staff decisions (`payments.review`) are service-layer use cases with a staff principal (no endpoint until P10):
- approve and reject (FINANCE, ADMIN, SUPER_ADMIN);
- request evidence (also SUPPORT_AGENT);
- cancel, freeze and unfreeze.

**Behaviour (D-062 items 5 and 6).** There is no behaviour account table in P6. The current score is 10 plus the sum of the user's behaviour events (tenths). Each timer step is recorded once per order and step (`UNIQUE`), with the floor applied at 4. The first event reaching 4 opens one `ADMIN_INTERVENTION` case.

**Policies (seeded, versioned, fail closed).**

| Policy | Values |
|---|---|
| `orders.manual_payment` | 1740 s |
| `orders.seller_evidence_timeouts` | 12 h, 48 h, 24 h, −2 each |
| `orders.cancellation` | 4 per 3600 s |
| `payments.destination_health` | 3 per 3600 s |
| `behaviour.rules` | start 10, floor 4, case at 4 |
| `rewards.config` | 620 bps + 500 paise; seller 500 paise; round down |
| `marketplace.fee` | 0 |
| `verification.matching` | matcher version, OCR confidence 60, integrity block 40, review 20 |
| `fraud.signals` | engineering defaults |

The P4 `uploads.rules` policy gains three groups: `payment_evidence` and `payment_qr` (images only), and `additional_evidence` (no archives). They are not seeded: like the rest of that policy (D-048; the values are Q-018), payment uploads fail closed until the owner sets them.

**Endpoints not built.**
- `GET /v1/listings/{id}/payment-instruction`: the seller uses `GET /v1/orders/{id}`.
- `POST /v1/transaction-verification/{id}/run`: verification is automatic; the staff re-run is P10.
- `POST /v1/orders/{id}/verification/request` exists for the PDF contract and returns the current status.

**Provider abstractions (§87, §88, §90).** `payments.providers` defines `PaymentProvider` and `PayoutProvider` as protocols with no implementation, and a `BillingRouter` that returns `MANUAL_EXTERNAL` (the value recorded in `orders.payment_mode`). If `FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER` is ever switched on, order creation answers `503` instead of falling back, because no provider exists. Choosing a provider needs an owner decision and legal review.

**Abuse limits (engineering defaults).** Per user per hour: 30 order creations, 60 evidence requests and 20 destination changes. The QR signed URL lives 300 s.

**Tests.** P6 code is the only creator of licences, lots and rewards. The P4/P5 test helpers now attach seeded licences to a stub order row, because the new foreign keys require one. Tesseract tests run where the binary exists (the media image and CI) and skip elsewhere.

## D-064 — Remaining P6 owner decisions and V1 policy values · Owner decisions (P6, 2026-09-28; items 3, 5 and 9 corrected by D-065) — resolves C-004 in part, Q-037 and Q-038 (again); confirms Q-003 and Q-012; resolves most of Q-018; opens Q-050; supersedes D-030 and D-062 item 4
Recorded after P6 was implemented and verified. **Each item separates what the PDF requires from what the owner chose.** Numbers the PDF does not give are owner V1 policy values, stored as versioned policy configuration (§89); they are not PDF quotations. Historical orders, evidence and ledger rows keep the policy version that governed them, and a required policy that is missing or unpublished fails closed.

**1. The seller's ₹5 reward (Q-003; confirms D-062 item 1).**
- *PDF:* §9, "For every time after the buyer made the payment the seller will submit an UTR and screenshot he will also get fixed reward 5"; §24, "for seller after the UTR verification successfully done he will receive that notification of +5 reward".
- *Owner:* for every successfully completed sale (the seller submitted the required evidence, payment verification succeeded, the order is `COMPLETED`), the seller receives a fixed ₹5 reward. It is the seller's platform reward, not a cash payout and not a seller cash balance.
  - It is calculated server-side and recorded in the reward ledger (`SELLER_EVIDENCE_REWARD`).
  - It is written once per completed sale, inside the authoritative finalization transaction and never before it (D-037).
  - Repeated verification or finalization never writes a second one (the unique index on order and entry type).
  - UI wording: "reward", never investment, profit or interest.
- *Implementation:* already built in P6 as described; no change.

**2. Seller payment destinations (Q-012; confirms D-062 items 2 and 3, adds item e).**
- *PDF:* §13 step 8 and §88: bank beneficiary (name, account number, IFSC), UPI ID/VPA, optional QR code; the backend chooses and freezes the exact instruction for each order; up to 5 destinations; only one destination/instruction is active for a given order; a pending order never silently changes its beneficiary; a destination reported unavailable stops being used for new orders according to configured policy. §0A and §21 speak of "approved"/"verified" destinations.
- *Owner (V1):*
  - a. While preparing a listing, the seller may enter bank, UPI or QR details. They are saved and reused; at most 5 per seller.
  - b. **No human approval or verification workflow** for a newly entered destination (the PDF's "approved"/"verified" wording is satisfied by the backend's structural checks, not by staff review). The backend still validates required fields, types and formats, encrypts and restricts sensitive bank data, checks ownership and authentication, and audits every change.
  - c. For each order the backend chooses **one** currently usable destination and freezes the exact instruction into the order. An existing order never switches its beneficiary.
  - d. An unavailable destination stops being used for new orders; future orders use another healthy destination; with none, no new payment order is created for that listing. The threshold stays versioned policy (3 distinct buyers within 1 hour, D-062 item 3).
  - e. **New:** a seller may delete a saved destination only when no open order's frozen instruction depends on it. A frozen instruction snapshot is never deleted or changed.
- *Implementation gap (item e):* P6 currently lets the seller remove a destination while an open order references it. The order's snapshot is a separate immutable copy, so the running order is unaffected, but the removal is not refused. A small change is listed under item 9.

**3. Reward-rate override (C-004; supersedes D-030).** *D-065 item 2 narrows the scope to one product or one listing; the order target mentioned below is withdrawn.*
- *PDF:* §10, "Administrators can lower the reward percentage", "Admin(developer) should be allowed to exceed or decrease the global maximum value", and the stored fields (default rate, override rate, fixed component, reason, admin ID, start, expiry, target product/listing, target order if applicable), all auditable. §11: a value report "DOES NOT automatically mean the product is illegal", creates a review case, and admin/moderator may "lower future reward rate".
- *Owner:*
  - SUPER_ADMIN has the authority to override the reward rate and may lower it directly.
  - SUPER_ADMIN may explicitly grant the override capability to selected ADMIN accounts. An ADMIN without that delegated permission cannot override. A permitted ADMIN may **lower** the reward percentage when a listing or product is reported for an unusually high price, or in another justified pricing case.
  - FINANCE and MODERATOR hold no override capability (the earlier proposed matrix gave it to FINANCE).
  - Every override records the actor, the target product, listing or order where applicable, the previous value, the new value, the reason or case, the start time, the expiry if any, and an audit record.
  - A report only creates a review case; an authorized admin decision performs the override. Nothing changes automatically because a report was submitted. An override applies to future orders only: existing orders keep their reward snapshot (§14), and no ledger row is rewritten.
- *Still open (C-004 remainder):* whether raising a rate **above** the global maximum needs a hard ceiling or a second approval. Until the owner answers, raising above the maximum stays SUPER_ADMIN-only with a reason and an expiry, as D-030 proposed. *(Answered by the owner, 2026-10-04, **D-085**: an override never exceeds the global maximum; SUPER_ADMIN may change the global rate as a versioned policy. D-080 item 2 removed every second approval.)*
- *Implementation:* P10 (the admin API). P6 only reads overrides. The P6 `core.reward_overrides` table lacks a case reference, an explicit previous-rate column and an order target; P10 adds them in a new migration, together with the delegated-permission record.

**4. Payment-verification escalation (Q-038; supersedes D-062 item 4).**
- *PDF:* §15, "UNDER_REVIEW → Admin/support verification", and the admin review "can request stronger evidence"; §36 roles (Support Agent "support only", Finance "transactions/settlements", Super Admin "very restricted critical operations").
- *Owner:*
  - Automatic evidence matching stays the normal path (D-060).
  - An order that reaches `UNDER_REVIEW` appears first in the **SUPER_ADMIN review queue**. SUPER_ADMIN may decide it directly, or assign it to FINANCE or to an authorized ADMIN.
  - The assigned FINANCE or ADMIN member may then make the final verification decision. SUPER_ADMIN always keeps final authority.
  - SUPPORT_AGENT has no final approval authority. (Requesting additional evidence is unchanged from D-062 item 4.)
  - Every assignment, review and decision is audited and needs staff authentication with step-up.
  - No consumer endpoint; the staff implementation belongs to the admin phase (P10).
- *Implementation gap:* P6's service-layer review use cases accept a decision from any FINANCE, ADMIN or SUPER_ADMIN principal without checking an assignment. No endpoint exposes them, so there is no exposure today; P10 must add the queue, the assignment check and the delegated-ADMIN check before exposing any decision endpoint (listed under item 9).

**5. Reward usage (Q-037): owner answer A.** *Corrected by D-065 item 1: the owner meant the resale-listing capacity, not checkout credit. The text below is kept as recorded.*
- *PDF:* §9, rewards are "non-cash by default, non-withdrawable, non-transferable, platform-controlled, recorded in a reward ledger"; §20 excludes "reward-credit usage where applicable" from commission; §22 and §24.
- *Owner:* purchase rewards **may be used as payment or credit toward another purchase inside STrading**.
  - The reward exists only as in-app platform credit. It cannot be withdrawn as money, transferred or sent to another user, or used commercially outside STrading. It is not a bank balance, an investment or cash appreciation.
  - The backend is authoritative. The client can never change the reward total, and the eligible-payment logic is server-side.
  - Reward **usage** is recorded separately from reward **accrual** (its own append-only ledger entries), so each can be audited on its own.
  - Referral commission: the reward-credit portion of a purchase is **not** eligible purchase value (§20).
  - UI wording keeps the existing rules: "reward", never "wallet", "asset balance" or "cash earned".
- *Not implemented; no phase assigned.* Nothing in P6 changes, and P7 is not started. Using reward credit changes the order amount the buyer pays externally, the evidence matching (D-060 compares the buyer's and seller's amounts with the order amount) and the seller's settlement. How the seller receives the credited portion under the manual external payment model is an open question (Q-050); the owner must answer it before any phase implements reward usage.

**6. Remaining policy values (Q-018).** Owner V1 policy values, **not supplied by the PDF**:

| # | Value | PDF requirement it fills | Where it lives | Phase |
|---|---|---|---|---|
| 1 | Cancellation limit: at most 4 running-order cancellations per user per hour; exceeding it only blocks further cancellations; **no** behaviour-point penalty for hitting the limit | §17/§56 "more than 4 times within one hour" (the 4 is the PDF's; the no-penalty consequence is the owner's) | `orders.cancellation` (seeded in P6: 4 per 3600 s) | built in P6; matches |
| 2 | Second-admin approval for adjustments of **₹10,000 or more**; requester and approver are different authorized staff | §37 "for high-value adjustments: require second-admin approval" | a versioned adjustments approval policy (threshold 1,000,000 paise) | P10 |
| 3 | Referral commission `PENDING` → `CONFIRMED` **7 days** after the transaction is `COMPLETED`, unless a later owner policy changes it; the policy version is stored on each commission | §21 "after the relevant transaction is sufficiently settled and not reversed" | a versioned commission policy (delay 604,800 s) | P7 |
| 4 | Step-up authentication for listings of **₹5,000 or more** | §48 "Large-value listing … require step-up authentication" | a versioned listing step-up policy (threshold 500,000 paise) | not built yet (item 9) |
| 5 | Payment screenshot: JPEG, PNG or WebP, at most **8 MiB** | §16 evidence pipeline; §44 size limits | `uploads.rules` → `payment_evidence` | P6 group exists; values below |
| 6 | Seller QR image: JPEG, PNG or WebP, at most **4 MiB** | §13 "optional QR code" | `uploads.rules` → `payment_qr` | P6 group exists |
| 7 | Additional payment evidence: JPEG/PNG/WebP at most **8 MiB**, PDF at most **15 MiB**, MP4 (H.264/AAC transaction video) at most **50 MiB** | §15 "detailed video of the relevant transaction/history", "screenshot" | `uploads.rules` → `additional_evidence` | P6 group exists |
| 8 | Consumer access and refresh token lifetimes unchanged (D-005, D-042); **admin session idle timeout 15 minutes** | §36 "session timeout" | admin session policy | P10 |

Still open in Q-018: the product-file types and size limits per product type, and the rights-evidence limits (both in `uploads.rules`, D-048).

**7. The payment-evidence policy entries.** The owner's values for the three P6 groups of the versioned `uploads.rules` policy (format ids are the registry's MIME types; sizes in bytes):

```json
{
  "payment_evidence": {"image/jpeg": 8388608, "image/png": 8388608, "image/webp": 8388608},
  "payment_qr": {"image/jpeg": 4194304, "image/png": 4194304, "image/webp": 4194304},
  "additional_evidence": {
    "image/jpeg": 8388608, "image/png": 8388608, "image/webp": 8388608,
    "application/pdf": 15728640, "video/mp4": 52428800
  }
}
```

- These are the values of the next `uploads.rules` version. Groups whose values are still open (`product_files`, `rights_evidence`) stay empty in it, so product and rights-evidence uploads keep failing closed.
- The pipeline is unchanged: authenticate → validate size and type → malware scan → private storage → SHA-256 → bind to order, user and role → version → OCR → image-integrity analysis → duplicate and reuse detection → audit. OCR and integrity analysis run on images; a PDF or a video is scanned, hashed, bound and kept for the reviewer.
- **Not yet published in any database.** This decision is documentation only, and `uploads.rules` is deliberately unseeded (D-048). The P4 and P6 tests rely on that, publishing a policy row needs either a seed migration or the P10 publish flow, and neither was allowed in this task. Payment uploads keep failing closed until the owner chooses how it is published (item 9).

**8. Production runtime dependencies (Phase 14).** Recorded in IMPLEMENTATION_PLAN Phase 14. The production-style Linux images must contain every runtime dependency the P4 and P6 pipelines need (Tesseract, FFmpeg, fpcalc/Chromaprint, ClamAV), with pinned and documented versions. The evidence policies must be published before payment evidence is accepted. Staging must run the production-style image and pass the full P4/P6 integration, evidence and media checks before production. The developer's Windows machine never has to install these Linux dependencies.

**9. Implementation follow-ups created by this decision (not done; each needs the owner's go-ahead).**
- a. Refuse removing a destination while an open order's instruction references it (item 2e; a small P6 change).
- b. The SUPER_ADMIN review queue, assignment to FINANCE or an authorized ADMIN, and the assignment check in the review use cases (item 4; P10, before any decision endpoint).
- c. The delegated reward-override permission, and the override record's case reference, previous rate and order target (item 3; P10 migration).
- d. Reward usage as purchase credit (item 5; blocked on Q-050, no phase assigned).
- e. Step-up for listings of ₹5,000 or more (item 6 row 4; P5 listing creation and publication, a small change with a new versioned policy).
- f. Publishing the `uploads.rules` evidence values (item 7): a seed migration with test updates, or the P10 publish flow.
- g. MP4 additional evidence: the pipeline checks the MP4 container but does not check that the codecs are H.264/AAC (item 6 row 7).
- h. The 7-day commission policy (P7), and the ₹10,000 second approval and the 15-minute admin idle timeout (P10).

## D-065 — P6 review: resale-capacity credits, product-scoped overrides, V1 upload and preview policies, and the remaining resolutions · *(item 3's upload table superseded by D-067; item 5's Q-040 evidence rule refined and Q-039 implemented by D-067)* · Owner decisions and engineering defaults (P6 review, 2026-09-28) — corrects D-064 items 3, 5 and 9; supersedes D-062 item 1's "no resale capacity"; resolves Q-050, Q-018 (rest), Q-049, Q-040, Q-024, Q-039, Q-042, Q-044 and D-004
Each item is labelled **PDF** (a requirement of `STrading.pdf`), **Owner** (an accepted owner decision) or **Engineering** (a safety default chosen because the PDF is silent; the owner asked for these explicitly). Engineering values are never presented as PDF requirements.

**1. Resale capacity from every eligible credit (Q-050 corrected; supersedes D-064 item 5's checkout credit and Q-037 answer A as recorded there).**
- *PDF:* §9 rewards are non-cash, non-withdrawable, non-transferable, recorded in a reward ledger; §12 capacity lots (purchase value + reward), FIFO consumption; §21 commission `PENDING` → `CONFIRMED` → `REVERSED`/`CANCELLED`, reversal entries, never mutation; §24 "The home screen may show total reward. Do not show pooled resale capacity as 'asset balance'"; §79 the listing-limit wording.
- *Owner:* Q-050 is **not** a checkout-payment credit. There is no reward-credit payment at checkout, no split payment, no platform reimbursement of sellers, no gateway and no wallet. The user's **resale-listing capacity** is built from eligible credits:
  1. the original purchase value;
  2. its purchase reward;
  3. **confirmed** referral commission the user earned;
  4. the fixed ₹5 successful-sale reward.
  - Example: ₹2,000 + ₹129 + ₹20 + ₹5 = **₹2,154** available as a maximum listing value.
  - It is not cash, withdrawable money, a payment balance, a seller settlement balance or an investment balance.
- *Visibility (Owner):*
  - Home shows the purchase reward, the ₹5 successful-sale reward notification or value, and commission under the Team/commission rules. It **never** shows the combined capacity as a wallet or "cash balance".
  - Only the **Sell/listing-price** screen shows the complete available capacity, as "You can currently list this product up to ₹X" (§12/§79) or "Maximum listing value available: ₹X", from the backend's figure (`POST /v1/listings/resale-preview`, `max_allowed`). The client never calculates or authorizes it.
- *Engineering (how it is recorded):*
  - Items 1 and 2 stay the immutable purchase lot (P5).
  - Items 3 and 4 are **capacity credits**: append-only, positive pool-credit adjustments in `ledger.resale_capacity_adjustments` (`actor_type = SYSTEM`, source `SELLER_SALE_REWARD` or `REFERRAL_COMMISSION`, one per source). A reversal is a separate negative entry (`…_REVERSAL`), once, that must negate its credit exactly; a database guard refuses anything else.
  - P6 finalization credits the seller's ₹5 of a `COMPLETED` order in the same transaction as its reward-ledger entry (D-062 item 1 said the ₹5 "creates no resale capacity"; that is superseded).
  - P7 calls the same interface when a commission becomes `CONFIRMED`, and reverses it when a confirmed commission is `REVERSED`. A commission cancelled before confirmation never becomes capacity.
  - The capacity-model gate is unchanged: credits count under `POOLED`, which stays behind `FEATURE_FLAG_POOLED_RESALE_CAPACITY` (legal gate). Under `ITEM_BOUND`, a credit is recorded but raises no licence's ceiling. Consumption stays FIFO lots first, then the pool credit, under the per-user capacity lock (D-052, D-054).
  - No checkout or payment code reads capacity.
- *Q-037:* the owner's answer means that rewards count toward the resale-listing capacity. They are never spent at checkout. The PDF's §20 exclusion of "reward-credit usage" from commission stays; no reward-credit usage exists in V1.

**2. Reward override is product-scoped (C-004; corrects D-064 item 3).**
- *PDF:* §10 fields, including "target product/listing" and "target order if applicable".
- *Owner:* an override applies to **one single product or one single listing**. It never changes every product of a user or seller, all products, or unrelated future products. The global default (`rewards.config`) stays separate.
  - A product override covers that product's listings, including resales of that product.
  - An override stores the target product or listing, the rate, the fixed component, the reason, the actor, the start, the expiry if any, and audit information.
  - There is **no order target and no user-wide override**; D-064's "order target added in P10" is withdrawn.
  - Authority is unchanged from D-064 item 3 (SUPER_ADMIN, or an ADMIN with delegated capability, who may only lower).
- *Implementation:* `core.reward_overrides` already allows exactly one of `target_product_id` and `target_listing_id` (a `CHECK`), with no user or order column. Order creation takes the listing's override, else the product's, else the default; a test proves that another product of the same seller keeps its own rate.
- *Still open:* whether raising a rate above the global maximum needs a hard ceiling or a second approval (P10; see ASSUMPTIONS). *(Answered 2026-10-04: D-085 and D-080 item 2.)*

**3. V1 upload policy (Q-018 rest).**
- *PDF:* product types (§5), provenance and evidence (§6), SHA-256 and fingerprints, malware scanning, file-type validation and size limits (§44, §45). **No numeric size table.**
- *Engineering (owner-requested defaults) and Owner (payment evidence, D-064 item 7):* seeded as `uploads.rules` version 1 by migration 0008 (one versioned, audited policy row; a later version replaces it; missing or invalid → fail closed; enforced server-side at the upload grant and again in the media pipeline).

| Group | Formats | Limit |
|---|---|---|
| PHOTO | JPEG, PNG, WebP | 25 MiB |
| VIDEO | MP4 (H.264 video, AAC audio) | 1 GiB |
| COURSE | ZIP bundle; inner assets in their native formats | 2 GiB (the archive's uncompressed total also ≤ 2 GiB) |
| EBOOK, PDF | PDF | 100 MiB |
| AUDIO, MUSIC | MP3, WAV, FLAC, M4A | 250 MiB |
| TEMPLATE, GRAPHIC | PNG, JPEG, WebP, PDF, ZIP | 250 MiB |
| 3D_ASSET | GLB, ZIP | 500 MiB |
| SOFTWARE | nothing (Q-024) | — |
| OTHER | nothing yet | — |
| Rights evidence | images 10 MiB; PDF 25 MiB; MP4 and audio 100 MiB; ZIP (source project) 250 MiB | per format |
| Payment screenshot / QR / additional evidence | owner values, D-064 item 7 | 8 MiB / 4 MiB / 8, 15, 50 MiB |

- Archives:
  - ZIP only, for COURSE, TEMPLATE, GRAPHIC and 3D_ASSET (and rights evidence), always with the P4 archive checks: path traversal, entry count (≤ 10,000), total size, compression ratio (≤ 100), **no nested archives** (depth 1), executables refused, inner files type-checked and malware-scanned.
- Formats the P4 detector does not recognize yet stay unsupported and fail closed: SVG (needs a sanitizer that removes active content), glTF JSON, OBJ, FBX, 7Z, TAR.GZ. Adding one needs a detector (and for SVG a sanitizer) first.
- The policy model has one limit per format per group, so where the requested evidence categories differ (a licence PDF 25 MiB, other documents 100 MiB), the stricter value applies.
- **Codecs are probed, not trusted.** Every allowed video format needs a codec rule, or the whole policy is invalid. The pipeline runs `ffprobe` (isolated, fixed arguments) and requires at least one video stream, all video streams H.264 and all audio streams AAC. Data tracks are ignored; subtitles and attachments are refused. A failure rejects the file as `TYPE_NOT_ALLOWED`. This applies to product videos and to MP4 additional evidence and rights evidence. Videos *inside* a course ZIP get format and malware checks but no codec probe (a known limit).

**4. Previews (Q-044).** *Engineering (owner-requested defaults):* seeded as `previews.rules` version 1.
- A preview is never the original file:
  - photos: a downscaled still, at most 1,024 px on the long side;
  - PDF/eBook: the first 3 pages or 10% of the pages, whichever is smaller;
  - video: 30 seconds or 5% of the duration, whichever is smaller;
  - audio/music: 30 seconds or 10%, whichever is smaller;
  - a course: a bounded teaser only;
  - template/graphic: a flattened render, never the editable source;
  - 3D: rendered images or video, never the asset.
- Watermarking stays deferred (Q-034, D-048).
- P4 today generates stills only (images; one video poster frame), which is inside every bound. Page, clip and teaser generators are later work and must read this policy.

**5. Resolutions (each recorded in ASSUMPTIONS).**
- **Q-049 (Owner rule A kept):** an ORIGINAL listing needs accepted `ORIGINAL_CREATION` provenance. `LICENSED_RESALE` is never turned into a new ORIGINAL listing; an acquired licensed product is resold through RESALE with the active-licence and resale-right checks. No change to P5.
- **Q-040 (Engineering mapping on the PDF's §0A gate):**
  - Account usage: an `ACTIVE` account with the current TERMS and PRIVACY accepted.
  - Buying: `can_buy`, which adds BEHAVIOUR_RULES.
  - Product creation: `can_create`, which adds SELLER_TERMS and LICENCE_TERMS.
  - Original listing: `can_sell` (with the rights gate).
  - Resale listing: `can_sell`, which adds SELLER_TERMS and LICENCE_TERMS.
  - Owned Things access: the licence holder with an active account (P7).
  - Evidence submission: a party to the order.
  - Sensitive actions: the capability plus step-up (§48).
  - The gate is backend-only, through the versioned `consent.requirements` policy. With no published policy every capability is off (fail closed).
  - The document texts and versions are legal content the owner publishes before launch (Phase 14); none are invented or seeded.
  - *Engineering:* evidence submission is deliberately **not** re-gated on a fresh capability check. A buyer who may already have paid, or a seller whose evidence timer is running (D-056, D-059), must not be locked out mid-order by a later terms version. The order itself was created under `can_buy` on a listing published under `can_sell`. P8 decides how restrictions interact with open orders.
- **Q-024 (Engineering, consistent with §44/§45 and SECURITY_MODEL):**
  - Archives are allowed only where a product type needs packaging, always scanned and safely validated.
  - Arbitrary executable or software delivery stays **disabled** (SOFTWARE allows no format) until a dedicated software-delivery policy exists.
  - Uploaded binaries are never executed. ClamAV, type detection and executable refusal are never bypassed.
  - SOFTWARE stays in the domain model.
- **D-004 (Engineering, resolved: not required in V1):** device proof-of-possession is **not** a prerequisite for sessions. V1 uses backend sessions, rotating refresh tokens with reuse detection (D-042), Play Integrity where applicable, suspicious-session controls, step-up for sensitive actions and server-side authorization. Device binding stays an optional future hardening.
- **Q-039 (Engineering policy; implementation is a P3 follow-up):**
  - Usernames that could impersonate the platform are reserved. The categories: admin, administrator, support, moderator, mod, staff, superadmin, super_admin, system, security, official, help, helpdesk, root, strading, trading, platform, team.
  - Before the check, a name is case-folded, separators are removed, and common look-alike characters are mapped (0→o, 1→i, 3→e, 4→a, 5→s, 7→t).
  - A name is refused when, after normalization, it equals a reserved term, starts or ends with one, or contains one as a whole token.
  - The list is versioned configuration (a `usernames.reserved` policy), is never exposed by the API, and the refusal says only "This username is not available".
  - D-043 is otherwise unchanged. Existing names are not renamed automatically; an admin reviews any conflict.
- **Q-042 (Engineering; P12 requirement):**
  - Production phone numbers use KMS-backed envelope encryption. The consumer API **never holds a key that can decrypt phone numbers**: it may encrypt only (a KMS encrypt-only permission, or a public key).
  - Decryption happens only in a narrowly scoped, audited server-side function.
  - IAM permissions are least privilege and separate for encrypt and decrypt.
  - Every value keeps its key version, so rotation needs no schema change.
  - Local and test keys stay separate from production custody (D-046). There are no secrets in Flutter or the APK.
- **Q-044:** item 4 above.

**6. P6/P5 fixes made in this review.**
- a. Destination removal is refused (`409 DESTINATION_IN_USE`) while an open order's frozen instruction uses it. Order creation takes a share lock on the destination it freezes, and removal takes an update lock, so the two cannot interleave. The database guard refuses the same update for every role; race tests cover it (D-064 item 9a).
- b. Listing step-up: a price at or above the versioned `listing.step_up` threshold (₹5,000, owner) needs a fresh step-up at create, at a price change and at publish (`403 STEP_UP_REQUIRED`). A missing policy answers `503` (D-064 item 9e).
- c. MP4 codec validation: item 3 (D-064 item 9g).
- d. The evidence upload values are published, as part of `uploads.rules` version 1 (D-064 item 9f).
- D-064 item 9b (the review assignment check) and 9c (override delegation) stay P10. Item 9d (reward usage) no longer exists.

## D-066 — Over- and underpayment are never added or deducted automatically · Owner decision (P6 review, 2026-09-28) — supersedes D-054 item 4 and the "deduct" part of D-058 item (e), D-060 and D-063
*Owner:* only an exact match completes a payment automatically: the UTR, the amount and every other D-060 control must agree. If the buyer paid **more or less** than the order amount, the system **never adds or deducts any money or capacity by itself**. An admin checks the case after the person asks for help, and any correction is a manual, audited admin adjustment (§35, §37; P10).

- **Underpayment:** never completes automatically, and staff can never approve it (D-058 item e, unchanged; the `CHECK amount_received ≥ amount` on `core.payments`).
- **Overpayment:** never completes automatically (D-060, unchanged).
  - A staff member who decides to approve records the amount actually received. The order completes; the excess is **recorded** (the payment row and the `order.finalized` audit entry, `overpayment_paise`) and **nothing is deducted**.
  - Returning or offsetting the excess is a manual matter: a refund (P9) or an admin adjustment (P10) after the person asks for help.
- **Engineering:**
  - finalization no longer calls `deduct_seller_overpayment`;
  - the P5 function stays, with no automatic caller, available only for a staff-initiated correction (P10);
  - the `SELLER_OVERPAYMENT` source stays in the schema for that manual use;
  - a test proves an approved overpayment writes no deduction and no deficit.
- **Unchanged:**
  - D-054 items 1–3: deficits carry forward; admin credits are consumable; an over-committed sale (capacity falling below a live listing) is still deducted automatically as a flagged deficit. That is a capacity rule, not a payment amount;
  - D-065 item 1: the ₹5 capacity credit.

## D-067 — The strict V1 upload allowlist; Q-040 in-flight terms; Q-039 implemented · Owner decisions (P6 review, 2026-09-28) — supersedes D-065 item 3's table; refines D-065 item 5 (Q-040, Q-039)
**1. Upload formats (Q-018; owner, strict allowlist).**
- *PDF:* product types (§5), evidence (§6), hashing and fingerprinting, malware scanning, type validation and size limits (§44, §45, §73); no format list.
- *Owner:* V1 accepts **only**:
  - JPG/JPEG, PNG, WebP;
  - **SVG** (with extra security);
  - PDF;
  - MP4 and MKV, each with actual H.264 video and AAC audio;
  - MP3.
- **Everything else is rejected by default**: ZIP and every other archive, EPUB, GIF, WAV, FLAC, Ogg, M4A, MOV, WebM, GLB/glTF, OBJ, FBX, 7Z, TAR.GZ, executables, APK/EXE and software packages.
- No sanitizers, archive extractors, 3D parsers or executable handling are built to widen this.
- SOFTWARE, 3D_ASSET and OTHER stay in the domain model (PDF §5) but are **DISABLED_BY_POLICY**: they allow no format.
- A COURSE is a product made only of approved asset types.
- *Enforcement (every step fails closed):*
  1. **extension:** the upload grant requires `file_name`, and its extension must belong to the declared type (`EXTENSION_MISMATCH`). Only the extension is stored (`core.uploads.declared_extension`), never the name. The pipeline checks it again against the detected type (`TYPE_MISMATCH`);
  2. **declared MIME type:** it must be allowed for the purpose and product type;
  3. **magic bytes:** the detected type must equal the declared type;
  4. **codec:** for MP4 and MKV, ffprobe must find H.264 video and AAC audio only (D-065);
  5. **size:** from the versioned policy;
  6. **malware:** ClamAV;
  7. **SHA-256**, plus fingerprints where applicable.
- *Engineering:*
  - The allowlist is also enforced **in code**: the `uploads.rules` validator refuses any policy version naming a format outside `V1_FORMATS`, or any archive rules. Widening V1 therefore needs a code change and the owner's approval, not just a new policy row.
  - The detector still recognizes other formats, but only so that they are refused with a precise reason. The P4 ZIP inspector stays in the code base, unit-tested, but no V1 upload can reach it.
  - MKV uses the same H.264/AAC codec rule as MP4, and no subtitle or attachment tracks: attachments could smuggle other files.
- *SVG, extra security (engineering):*
  - Validated with `defusedxml` (no DTD, entities or external references) against an allowlist of inert drawing elements, and never rewritten, so the stored bytes are exactly what passed.
  - Refused: script, event handlers, external links, `javascript:`/`data:` values, `@import` and external `url()`, `foreignObject`, `image`, `a`, iframes, embedded objects, animations, processing instructions, unknown namespaces and excessive depth or size.
  - SVG is never used for evidence and never rasterized: no server-side preview.
- *COURSE (engineering):* a product version holds one upload (P4 schema), so a V1 course version is **one approved asset** of any V1 type. Multi-asset course bundles need a multi-file version model: an owner decision for a later phase.
- *The seeded `uploads.rules` v1* (sizes are the D-065 engineering defaults; payment groups are the owner's D-064 values):
  - PHOTO: JPEG/PNG/WebP 25 MiB;
  - VIDEO: MP4/MKV 1 GiB;
  - COURSE: every V1 type (images 25 MiB, SVG 25 MiB, PDF 100 MiB, MP3 250 MiB, video 1 GiB);
  - EBOOK and PDF: 100 MiB;
  - AUDIO and MUSIC: MP3 250 MiB;
  - TEMPLATE and GRAPHIC: images 250 MiB, SVG 25 MiB, PDF 250 MiB;
  - 3D_ASSET, SOFTWARE and OTHER: nothing;
  - rights evidence: images 10 MiB, PDF 25 MiB, MP4/MKV/MP3 100 MiB;
  - payment screenshot 8 MiB, QR image 4 MiB, additional evidence (images 8, PDF 15, MP4 50 MiB);
  - no archives.

**2. Q-040: an order keeps the terms it started under (owner interpretation, engineering implementation).**
- *PDF:* §0A, mandatory terms before the relevant functionality; §89, transactions keep the policy version that governed them.
- *Owner:* an already-started transaction is never blocked retroactively because newer terms were published. The required terms and capabilities are checked when the transaction or action **begins**, and the applicable version is recorded with it. New transactions and new sensitive actions use the current version.
- *Implementation:*
  - Each order stores `consent_policy_version`: the `consent.requirements` version its `can_buy` check used (immutable, like the other snapshots).
  - The order's later steps (evidence, "payment not received", help requests) are judged by that snapshot. Being a party to the order, with an authenticated active session, is required; they are never re-gated against a later version.
  - A new order needs the current version (`TERMS_NOT_ACCEPTED` until accepted).
  - Nothing is loosened globally: every capability-gated action still checks the current policy.

**3. Q-039: reserved usernames, implemented.**
- The D-065 policy is now code (`strading.auth.usernames`) with the seeded versioned policy `usernames.reserved`.
- It is checked at sign-up inside the registration transaction, before the sign-up ticket is consumed, so a refused name can be changed.
- *Normalization:* case folding; look-alike digits mapped to letters (0→o, 1→i or l, 3→e, 4→a, 5→s, 7→t); underscores split the name into parts and are removed for the whole-name comparison.
- *Matching:*
  - `prefix_terms` (admin, administrator, superadmin, moderator, support, staff, system, security, official, strading, helpdesk) are refused when the name or any part equals, starts with or ends with one;
  - `token_terms` (mod, help, root, trading, platform, team) are refused only as the whole name or an exact part, so "model" or "helpful" stay available.
- The refusal is the same `USERNAME_UNAVAILABLE` as a taken name; the list never leaves the backend. A missing policy fails closed (`503`).
- `citext` uniqueness stays authoritative (D-043). Existing usernames are not renamed. The P10 admin rename must call the same check.

## D-068 — A payment mismatch is held; staff review opens only on an explicit help request · Owner decision (P6 review, 2026-09-28) — refines D-060 and D-064 item 4; confirms D-066
- *PDF:* §15 (without an authoritative source, admin/support verification) and §16 (evidence is not proof). D-060 is the owner's automatic-matching exception.
- *Owner:* the automatic exact-match path is unchanged: every D-060 check must agree. When they do not (for example the UTR differs, the amount differs, the route or provider differs, OCR or the screenshot conflicts, or any other automatic-match condition fails):
  - never complete automatically;
  - never grant an entitlement;
  - never add or deduct money or capacity automatically (D-066);
  - **never open a staff queue case merely because of the mismatch**;
  - record the mismatch as an audit signal;
  - keep the order in its non-completed verification state (`VERIFYING`).
- Staff review starts **only when the buyer or the seller explicitly asks for help**, or when staff open it on a customer's request (for example through customer care). Then the review case opens and the order moves to `UNDER_REVIEW`.
- From there staff investigate and decide under the existing authority model (D-064 item 4):
  - an underpayment can never be approved;
  - an overpayment may be approved, with the excess only recorded;
  - any money or capacity correction is an explicit, audited admin adjustment.
- *Implementation:*
  - **Verification.** Each `VERIFYING` order is verified once; its evidence cannot change while it waits. A non-match writes the verification record (result and reasons), an audit entry (`payment.verification_held`) and an outbox event without internals, and leaves the order `VERIFYING` with its settlement untouched. The parties see "The payment details did not match automatically. If you need help, ask for a review." with the next action `REQUEST_HELP`.
  - **Help request.** `POST /v1/orders/{id}/verification/request` (either party; idempotency key; IDOR-checked) records a `REVIEW_REQUESTED` event, audited, on the consumer API role. That role can neither move the order forward nor read the verification reasons. The order-jobs worker (admin role) then opens the review case, with the recorded reasons plus `HELP_REQUESTED_BY_BUYER` or `HELP_REQUESTED_BY_SELLER`, and moves the order to `UNDER_REVIEW`. The request is refused (`409`) unless the order is held; it is a no-op once review is open.
  - **Staff.** Staff acting on a customer's request use the service-layer use case `payments.review.open_review_on_request` (SUPPORT_AGENT or the deciding roles; the P10 endpoint), which opens the case immediately.
  - **Explicit seller statement.** A seller's "payment not received" statement (D-059 e) still records its case, because it is an explicit signal and not a mismatch.
  - **Blocked finalization.** A matched order whose finalization re-check is blocked (for example a suspended account) is held the same way.

## D-069 — Referral attribution by confirmed deep link; Level-B privacy; referral accountability data · Owner decision (P7 prerequisites, 2026-09-29; *the registration field is `referral_confirmation`, D-074*) — resolves Q-019; approves D-024; resolves C-007 in part · *item 5's "3 banned" rule and "never automatic" superseded by **D-076** item 1*
- *PDF:* §19 (one level; "B signs up using code"; attribution established once and immutable; one referrer; no self-referral), §20 (eligible transactions), §21 (commission ledger, reversals), §21A and §0A (referral accountability, "who is referred after whom"), §29 (TEAM tab).
- *Owner:*
  1. **No manual referral-code input field at sign-up.** Attribution may come only from an app/deep link shared by a referrer; the link carries the referral identifier automatically.
  2. **Explicit confirmation.** The app shows the referral attribution the link carries, and the user must explicitly confirm it before the backend records it. Without confirmation nothing is recorded.
  3. **Once recorded:** immutable; no self-referral; one referrer per user; one-level commission only; the referrer earns **0.5 %** only from eligible purchases of Level-A (direct) referred users; **no Level-B commission** (nor any deeper level).
  4. **Level-B visibility:** masked username and non-sensitive referral information only. Never phone numbers, never financial amounts, never Level-B commission amounts.
  5. **Referral accountability keeps every PDF rule:** every direct referral recorded individually, with its serial/order number under the referrer; the relationship preserved permanently; **any 10 distinct direct referrals blocked or frozen** (any order) → the required admin freeze case for the referrer, after which the referral link and the referrer account follow the admin block/freeze process defined by policy (never automatic); **3 referred users in the recorded referral sequence banned** → the PDF's red-flag / referrer-accountability event; every trigger event, block, freeze and admin decision is audited.
  6. **D-024 approved:** immutable relationship, no self-referral, append-only history, a per-referrer serial number, and enough history to evaluate the 10-blocked/frozen and 3-banned rules; all accountability events auditable.
- *Implementation (engineering defaults for P7; the P7 engineering D- entry records the specifics):*
  - **When:** attribution is recorded **only in the account-creation transaction** (PDF §19 "B signs up using code"; DATABASE_MODEL T1). An existing account can never gain a referrer later. The confirmed attribution travels with `POST /v1/auth/register` as `referral: {code, confirmed: true}`; `confirmed` must be literally `true`, otherwise the request is refused.
  - **Preview before confirmation:** `POST /v1/auth/referral-preview` `{signup_ticket, code}` returns only the referrer's masked username, and needs a valid, unused sign-up ticket (a phone that just passed OTP), so codes cannot be probed anonymously; rate-limited; an unknown or blocked code gets one generic `REFERRAL_UNAVAILABLE`.
  - **Race:** a code blocked between preview and registration → `409 REFERRAL_UNAVAILABLE` and the ticket stays usable, so the user can continue without a referral (as with `USERNAME_UNAVAILABLE`).
  - **Link:** a verified Android App Link on an HTTPS host the owner controls, plus the Play Install Referrer for fresh installs (P11). The link never carries auth state (SECURITY_MODEL). P7 builds the backend with the link base URL as configuration; the domain and its `assetlinks.json` are needed before the Android phase, not for P7.
  - **Code format:** `REF-` + 12 Crockford Base32 characters (D-041 style; the PDF's `REF-A7H3` is an example). There is no typing, so length costs nothing and blocks guessing.
  - **Serial number:** `sequence_no` per referrer, assigned under a row lock on the referrer's `referral_codes` row, `UNIQUE(referrer_user_id, sequence_no)`; `UNIQUE(referred_user_id)`; `CHECK(referrer_user_id <> referred_user_id)`; no UPDATE or DELETE grants. The attribution row also records `confirmed_at`, the source (`DEEP_LINK`) and the code used.
  - **Level A** follows PDF §29: the direct referral's username, their eligible-transaction count and the referrer's own commission; never a phone number. **Level B** returns the masked username (for example `su***p`) and counts only.
  - **Accountability evaluation stays in P8** (IMPLEMENTATION_PLAN): P7 persists the relationship, the serials and the history the rules need; P8 adds `core.user_status_events`, the evaluator and the cases. The remaining rule definitions are listed under C-007.

## D-070 — The first-1000-users promotional bonus · Owner decision (P7 prerequisites, 2026-09-29; *engineering defaults refined by D-074*) — an owner-defined promotion, not a PDF rule; the trigger and the freeze and ban rules are set by **D-073** (resolves Q-052)
- *Owner:*
  1. The first **1000** users each receive **exactly one** promotional bonus.
  2. The backend generates the amount **at random, from ₹300 to ₹500 inclusive** (for example ₹467 for one user and ₹301 for another).
  3. The remaining allocation is **server-side and concurrency-safe**: 1000 → 999 → … → 0. No user may receive it twice. At 0 the promotion is closed.
  4. The admin dashboard shows the number of allocations remaining.
  5. It is **not cash, not a withdrawable wallet and not a generic financial balance.** It is represented in the internal **resale-capacity** model, so it can add to the user's ability to list and sell without ever becoming withdrawable, and it stays **separately identifiable** in the ledger and history as a promotional bonus.
- *How it fits the existing rules:*
  - It is a **capacity credit** with its own source, `PROMOTIONAL_BONUS`, next to `SELLER_SALE_REWARD` and `REFERRAL_COMMISSION` (D-065): append-only, once per user, corrected only by an exact compensating entry.
  - Like every capacity credit, it counts only under `POOLED`. While `FEATURE_FLAG_POOLED_RESALE_CAPACITY` is FALSE (`ITEM_BOUND`, A-004, D-051), the grant is **recorded but raises no listing limit**. It takes effect when the owner and counsel approve POOLED; nothing is granted around the flag.
  - It never feeds checkout (D-065). It is not part of "Total Reward" (C-014 has exactly two components: purchase rewards and confirmed referral commission). It is not a purchase reward and not a commission.
  - It is shown only where capacity is already shown (the Sell/listing-price screen) and as its own line, "Promotional bonus", in the history. Never on Home as a balance, and never with the words cash, wallet or balance.
- *Implementation (engineering defaults for P7):*
  - **Amount:** whole rupees, uniform over the 201 values ₹300–₹500, drawn with a CSPRNG (`secrets`), stored in paise (30,000–50,000, a multiple of 100, enforced by a `CHECK`). The drawn amount is stored with the grant and never recomputed.
  - **Allocation:** a campaign row (`FIRST_1000`, 1000 slots, owner-set range) and a grant table with `UNIQUE(campaign_id, user_id)` and `UNIQUE(campaign_id, slot_no)`, `CHECK(slot_no BETWEEN 1 AND 1000)`. Allocation runs under a row lock on the campaign row, in the same transaction as the capacity credit, audit and outbox. Remaining = 1000 − grants. A slot is never returned to the pool, so the count only goes down. Race tests cover concurrent sign-ups at the last slots.
  - **Admin counter:** a service-layer read in P7; the dashboard endpoint and view come with the admin API in P10.
  - **Policy:** the slot count and range live in a versioned policy (`promotions.first_1000`) and fail closed when missing (like `uploads.rules`).
  - **When it is granted** and **what happens after fraud** are owner questions (Q-052). This entry does not choose them. *Answered by D-073: the slot is taken when a new account completes registration (OTP, mandatory terms, the registration transaction); a temporary freeze or block locks the bonus, and a permanent ban revokes it through an audited adjustment. The counter is an explicit atomic column (D-073), not a derived count.*

## D-071 — Owned Things: online authorization, and no offline viewing in V1 · Owner decision (P7 prerequisites, 2026-09-29; *engineering defaults refined by D-074*) — approves D-019; resolves Q-023
- *PDF:* §30 (in-app use only, online authorization, revocation), §45.
- *Owner, **online**:*
  - a short-lived server authorization each time content is opened;
  - an encrypted app-private cache, with keys backed by the Android Keystore;
  - normal screenshots and screen recording blocked (`FLAG_SECURE`);
  - no share, export, save, open-with or external file-manager path;
  - raw GCS/object-storage URLs are never exposed;
  - **no device binding** (D-065 resolved D-004); access is tied to the authenticated application session.
- *Owner, **offline**:*
  - the Owned Things page or option stays visible;
  - normal marketplace and discovery content does not load, and no new marketplace content is available;
  - purchased Owned Things content **cannot be opened or played**, because online authorization is required;
  - **no offline viewing in V1.** Offline access must never be introduced silently later; any future offline mode needs an explicitly approved policy.
- *Implementation (engineering defaults for P7):*
  - The content session (`POST /v1/owned-items/{id}/open-session`) is bound to the caller's user **and** backend session (D-005). It expires quickly and is refused for another user or another session. Log-out, session revocation or refresh-token reuse ends it. A revoked, suspended or transferred licence gets `LICENSE_INACTIVE`.
  - Offline, the app may show the cached list metadata (title and type, no content). `local_content_cache_metadata` holds metadata only, and `purge_required` is set on revocation and applied on sync.
  - Watermarking stays deferred (D-048, Q-034).

## D-072 — Reward display (C-014) and licence certificates · Owner decisions (P7 prerequisites, 2026-09-29; *engineering defaults refined by D-074: certificates rendered on request, no worker or bucket*) — resolves C-014; specifies the §30/§58 certificate
- *Owner, rewards (C-014 confirmed):* "Total Reward Earned Today" and "Total Reward" show their two components, **Purchase Rewards** and **Confirmed Referral Commission**. Both are labelled as rewards, never as cash or a withdrawable wallet balance. The ₹5 sale reward and the promotional bonus (D-070) are separate history lines, not components of these totals.
- *Owner, licence certificate (approved):* a **server-generated PDF** containing: licence ID; product ID and name; product version; licence type; masked owner identity; issue timestamp; licence status; licence version; product/content hash; platform terms version; licence hash. Access is **authenticated**, uses **short-lived authorization**, and there is **no permanent public certificate URL**.
- *Implementation (engineering defaults for P7):*
  - Every field comes from the immutable licence row and its references (`public_id`, `product_version_id`, `licence_type_code`, `licence_version`, `product_file_hash`, `platform_terms_version`, `licence_hash`, `issued_at`) plus the current status.
  - The owner identity is the masked username. No phone number or internal ID appears.
  - The `certificates` worker generates the PDF on `licence.issued` and again on every licence status change (for example `TRANSFERRED` after a resale), so the printed status is never stale. Earlier versions are kept for history.
  - `GET /v1/licenses/{id}/certificate` (grantee only; object-level check; admins through the admin API in P10) returns a short-lived, single-purpose access grant. The PDF is then streamed through the API, never as a bucket URL. It is viewed in the app; there is no share or export path.

## D-073 — The first-1000 promotion: what earns a slot, and freezes and bans · Owner decision (P7 prerequisites, 2026-09-29; *grant timing set by the owner in **D-075**: in the consent transaction itself, no worker*) — resolves Q-052; completes D-070 · *the permanent-ban removal superseded by **D-076** item 2: no permanent restriction exists*
- *Owner, what earns a slot:* a slot is consumed when a **new** account is successfully created after (a) successful phone OTP verification, (b) acceptance of the required mandatory terms and (c) successful completion of the registration transaction. No purchase and no referral is required. **No slot** for an existing or duplicate phone account, a failed registration, an abandoned or incomplete registration, or a rejected registration. The remaining counter is updated atomically and concurrency-safely.
- *Owner, freezes and bans:*
  - The historical grant is **never silently deleted**.
  - **Temporarily frozen or blocked account:** the bonus stays recorded; its usable resale-capacity contribution is **locked** while the account is blocked; after a legitimate unblock the preserved bonus may become usable again.
  - **Permanently banned or restricted account:** the bonus becomes **permanently unusable**; its usable contribution is removed from current resale capacity by an **explicit audited adjustment**; the original bonus ledger record is never rewritten or deleted.
  - Every grant, lock, unlock and permanent revocation is audited.
- *Owner, the promotion in full:* exactly one bonus per successfully created eligible account; a backend-generated random amount from ₹300 to ₹500 inclusive; at most 1000 grants; an atomic remaining counter; no duplicate grant for the same user; not cash and not withdrawable; it contributes only under the existing resale-capacity rules (D-065, D-070: counted only under `POOLED`).
- *Owner, confirmed again:* the referral visibility of D-069: Level A shows the full username, the eligible-purchase count and the referrer's own commission, never a phone number; Level B shows the masked username and counts only, with no amounts or commission.
- *Implementation (engineering defaults for P7):*
  - **Where the slot is taken.** Registration (`POST /v1/auth/register`, P3) creates the account and its session; the mandatory terms are accepted afterwards, one document at a time, through `POST /v1/consents` (the capability policy's required documents, Q-040). All three conditions first hold when a newly registered account accepts the **last** required document. The slot is allocated in **that** transaction, once. An account that never completes the terms gate is an incomplete registration and never takes a slot. A later acceptance of a newer terms version takes none either (`UNIQUE(campaign_id, user_id)`). While no consent policy is published, the terms gate cannot complete and no slot is taken (fail closed).
  - **Atomic counter.** `UPDATE … SET remaining_slots = remaining_slots - 1 WHERE code = 'FIRST_1000' AND remaining_slots > 0 RETURNING remaining_slots`, with `CHECK(remaining_slots >= 0)`. `slot_no = total_slots − remaining_after`. It runs in the same transaction as the grant, the capacity credit, the audit entry and the outbox event, so a failure rolls everything back and consumes nothing. At 0 the campaign is `CLOSED` and later accounts get nothing. Race tests cover concurrent completions at the last slots and the same user completing twice at once.
  - **Status mapping** (`core.users.status`): `FROZEN`, `BLOCKED` and `SUSPENDED` are temporary and **lock** the bonus; a return to `ACTIVE` **unlocks** it; `PERMANENTLY_RESTRICTED` **revokes** it permanently. Account deletion is not covered by this decision (Q-053).
  - **Append-only records.** `ledger.promotion_grant_events` records `GRANTED`, `LOCKED`, `UNLOCKED` and `REVOKED`, each with actor, reason and the status event that caused it. The grant row never changes. A database guard allows no event after `REVOKED`, and allows `UNLOCKED` only after `LOCKED`.
  - **Capacity effect** (append-only, in `ledger.resale_capacity_adjustments`):
    - the grant writes `PROMOTIONAL_BONUS` (+amount);
    - a lock writes `PROMOTIONAL_BONUS_LOCK` (−amount);
    - an unlock writes `PROMOTIONAL_BONUS_UNLOCK` (+amount);
    - each lock and unlock entry is keyed to its event, so a repeated delivery changes nothing;
    - a revocation of a usable bonus writes `PROMOTIONAL_BONUS_REVOCATION` (−amount). If the bonus is already locked, the lock's removal becomes permanent and no second deduction is written;
    - the net contribution is therefore always the full amount or zero.
    - A deficit this leaves carries forward and is flagged (D-054).
  - **Callers.** P7 builds the grant and the lock, unlock and revoke service interfaces, with tests. The account-status changes that call them come with `core.user_status_events` (P8) and the admin freeze and ban actions (P10). No status change may bypass them.
  - **User view.** The history line shows "Promotional bonus" with its state: usable, locked while the account is restricted, or no longer usable. It is never shown as cash or a balance.

## D-074 — Phase 7 engineering specifics · Implementation decision (P7, 2026-09-29) — implements D-069 to D-073; refines the engineering defaults of D-070, D-071, D-072 and D-073 where noted (the owner's decisions are unchanged)
- **Migration `0009_referrals_promotions_access`** (reversible; the P2 → P3 boundary holds, no applied migration edited):
  - `core.referral_codes`, `core.referral_attribution_offers`, the append-only `core.referrals`;
  - `ledger.referral_commissions` (immutable facts) and the append-only `ledger.referral_commission_events`, with the derived view `ledger.referral_commission_statuses`;
  - `core.promotion_campaigns` (seeded `FIRST_1000`: 1000 slots, ₹300–₹500 in ₹1 steps), the append-only `core.promotion_eligibility`, `ledger.promotion_grants` and `ledger.promotion_grant_events`, with the view `ledger.promotion_grant_states`;
  - the append-only `core.content_sessions`, `core.owned_item_access_events` and `core.certificate_access_grants`;
  - the seeded `referrals.commission` policy (`rate_bps` 50, PDF §21; `confirmation_delay_hours` 168, owner D-064; `max_levels` 1).
  - The capacity adjustment sources gain `PROMOTIONAL_BONUS`, `PROMOTIONAL_BONUS_LOCK`, `PROMOTIONAL_BONUS_UNLOCK` and `PROMOTIONAL_BONUS_REVOCATION`.
- **Database guards** (defence in depth, every role including the owner):
  - a referral needs the referrer's active code whose counter was just advanced to exactly its `sequence_no`, an active referrer, and a referred account created in the same transaction (so an existing account can never gain a referrer); `UNIQUE(referred)`, `CHECK(referrer ≠ referred)`;
  - a commission must be `floor(order amount × rate)` of a `COMPLETED` order bought by the referred user, following the recorded referral; `UNIQUE(source_order_id)`;
  - commission events: `PENDING` first; `CONFIRMED` only after `confirm_after`; `CONFIRMED` and `CANCELLED` mutually exclusive (a partial unique index); `REVERSED` only after `CONFIRMED`;
  - the campaign counter only goes down by exactly one and never below zero; the campaign's terms never change; a grant's `slot_no` must equal the counter just released and its amount the campaign range; grant events are strictly sequential (`LOCKED` only when usable, `UNLOCKED` only when locked, nothing after `REVOKED`);
  - every `REFERRAL_COMMISSION` capacity credit needs its confirmed commission (amount and referrer), every commission reversal its `REVERSED` event, every promotional entry its grant or grant event with the exact amount and user;
  - eligibility needs every mandatory consent of the recorded consent-policy version and an account created after the campaign started (*D-075: the account status is not an eligibility condition*);
  - content sessions and certificate grants are bound to the caller's live session, their own licence (and, for content, an active owned item and licence), and last at most 15 minutes.
- **Privilege split** (as in P6): the consumer API role writes only the relationship and request rows (codes, offers, referrals, eligibility, access grants and events). Every value write (commissions, grants, capacity entries) runs on the admin role, in finalization or the order-jobs worker.
- **Referral attribution** (D-069): `POST /v1/auth/referral-preview` returns the masked referrer and a single-use `referral_confirmation` token (`ro_…`) bound to the sign-up ticket. `POST /v1/auth/register` accepts only that token, as `referral_confirmation`, instead of D-069's sketched `referral: {code, confirmed: true}`: the client never names a referrer and never sends a trusted "confirmed" flag. Any failure answers `409 REFERRAL_UNAVAILABLE` and rolls the registration back, so the ticket stays usable.
- **Commissions**: created `PENDING` in the §56 transaction (a missing policy blocks finalization, fail closed). The worker confirms them after 7 days, waiting while the referrer is not `ACTIVE`, the order carries a blocking fraud signal, or the order is no longer `COMPLETED`. `cancel_or_reverse_for_order` is the hook for P9 refunds and P10 decisions. Commission status is the event history, so the commission row itself never changes (IMPLEMENTATION_PLAN: "the original row is unchanged").
- *(Superseded by **D-075**, owner correction: no worker; the bonus is claimed in the consent transaction itself.)* **First-1000 grant timing** (refines D-073's engineering default): the consent transaction that completes the terms gate records **eligibility**, and the order-jobs worker takes the slot in its own transaction, oldest eligibility first. The consumer role never writes capacity. The owner's rules are unchanged: only a completed registration is eligible, the decrement is atomic and never below zero, and a failed transaction consumes nothing. An account temporarily restricted at grant time is granted and locked at once; a permanently restricted one is skipped. D-070's `promotions.first_1000` policy is replaced by the seeded campaign row, whose terms a guard freezes.
- **Promotion hooks for P8/P10**: `promotions.first_1000.apply_account_status` (lock, unlock, revoke), `lock_bonus`, `unlock_bonus`, `revoke_bonus` and `campaign_status` (the admin dashboard count). Revoking a locked bonus writes no second deduction: the lock's removal becomes permanent.
- **Owned Things** (refines D-071's engineering default):
  - an Owned Thing is addressed by its licence ID;
  - `open-session` returns API paths `/v1/content-sessions/{id}/files/{n}`, and the API streams the bytes (byte ranges, `Cache-Control: no-store`). No signed or raw storage URL is ever returned. The client generates and wraps its own cache keys with the Keystore (D-019), so the server sends no key;
  - no `local_content_cache_metadata` table: with no device binding the server keeps no per-device state, and `sync-access` derives `purge_required` from the authoritative status;
  - locally the API reads the storage emulator (`STRADING_STORAGE_EMULATOR_HOST`); in the cloud content answers `503` until the service identity arrives in P12.
- **Certificates** (refines D-072's engineering default): rendered **on request** from the licence row and its current status (a small deterministic PDF writer, no new dependency), behind a 5-minute grant bound to the user and backend session. Nothing is stored in a bucket, so there is no certificates worker. Each view is audited with the document's SHA-256. Characters outside WinAnsi print as `?`; the product ID beside the title always identifies the product. New licences record `platform_terms_version` (the TERMS version of the order's consent policy) and `licence_version` 1, both inside the licence hash.
- **Reward display**: `GET /v1/rewards/summary` (today in India Standard Time, and total), `GET /v1/rewards/history` (the promotional bonus as its own line) and `GET /v1/balance-history` (BUY, SELL, REWARD, COMMISSION). The proposed `/v1/earnings/summary` is covered by `/v1/rewards/summary` and not built.
- **Referral reads**: `GET /v1/referral/code`, `/dashboard`, `/level-a`, `/level-b`, `/commission-history` and `/v1/team`. There is no referral write endpoint.
- **Test isolation**: P6 test environments close the campaign by default (test-only owner path), so the random bonus never changes their capacity figures. The promotion tests opt in.

## D-075 — The first-1000 bonus is granted in the transaction that accepts the final terms document · Owner correction (P7, 2026-09-29) — supersedes D-074's grant-timing and "Promotion hooks" worker details; confirms D-070 and D-073
- *Owner:* there is **no worker** for the first-1000 bonus. The bonus happens automatically, in the **same backend and database transaction** in which the newly created user accepts their final required terms document:
  1. the final required terms document is accepted;
  2. one remaining slot is claimed atomically;
  3. a random ₹300–₹500 bonus is generated;
  4. the immutable promotion grant is created;
  5. the audit event is created;
  6. the corresponding resale-capacity entry is added;
  7. the transaction commits.
- No background worker, no delayed grant, no polling, no queue. If any part fails, the entire transaction rolls back and the slot stays available.
- The consumer/client never writes the financial or capacity ledger directly; the grant uses the trusted backend and database transaction pattern.
- Every earlier rule stands: at most 1000 grants; exactly one per eligible user; none for duplicate or existing accounts, or for failed, abandoned or rejected registrations; atomic last-slot concurrency protection; ₹300–₹500 inclusive; the original grant immutable; complete audit history; a freeze locks the usable listing value; a legitimate unblock restores it; a permanent ban creates an audited removal; no cash, withdrawal or wallet.
- **Account status and the bonus** (*owner, 2026-09-29, before the P7 commit*): the account status affects only the bonus's **usable capacity state**, never the **eligibility to receive the grant**. Once the D-073 registration and terms conditions are met, the account receives the grant whatever its status: the slot is claimed and the immutable grant, its history and audit records and its capacity entry are created. If the account is already frozen, blocked or suspended at that moment, the same transaction immediately records the bonus as `LOCKED` (a `LOCKED` event and a `PROMOTIONAL_BONUS_LOCK` entry, so nothing is usable), and a legitimate unblock restores it. If it is already permanently restricted, the same transaction records the audited removal (`REVOKED` and a `PROMOTIONAL_BONUS_REVOCATION` entry). The result is exactly what a status change right after the grant would produce. A brand-new account is normally never restricted; this only keeps the rule consistent if it ever is.
- *Implementation:*
  - **The trusted function.** `ledger.claim_first_1000_bonus(user, consent_policy_version, actor)` is `SECURITY DEFINER`, owned by the migrator role, with a fixed `search_path` (the same pattern as the audit-log trigger, D-025). The consumer API role has EXECUTE on it and **no** INSERT or UPDATE on the eligibility, grant, grant-event, campaign or capacity tables (its former INSERT on `promotion_eligibility` is removed).
  - **What the function does.** It re-checks eligibility itself: a campaign `OPEN`; an account created after the campaign started (whatever its status); every mandatory document of that consent-policy version accepted; no earlier grant, under a per-user advisory lock. It reads the account row `FOR SHARE`, so a concurrent status change waits for the claim to commit (and then locks the new grant through `apply_account_status`), or the claim waits for the status change and sees it. It then:
    - writes the eligibility row;
    - claims the slot with `UPDATE … SET remaining_slots = remaining_slots - 1 … WHERE remaining_slots > 0` (the row lock serializes concurrent claims; `CLOSED` at zero);
    - draws the amount from `gen_random_uuid()` (PostgreSQL's strong random source), by rejection sampling over the 201 whole-rupee values, so there is no modulo bias;
    - writes the grant, the `GRANTED` event and the `PROMOTIONAL_BONUS` capacity credit, under the same per-user capacity lock as the application;
    - for an account already `FROZEN`, `BLOCKED` or `SUSPENDED`, writes the `LOCKED` event (cause `ACCOUNT_<status>`) and the `PROMOTIONAL_BONUS_LOCK` entry; for one already `PERMANENTLY_RESTRICTED`, the `REVOKED` event and the `PROMOTIONAL_BONUS_REVOCATION` entry.
  - When the account is not eligible, the user already has a grant, or the campaign is closed, it grants nothing and raises nothing, so the consent itself still succeeds. Every table guard of D-074 still checks each write.
  - **The caller.** `POST /v1/consents`: when the acceptance completes the terms gate, `promotions.first_1000.claim_on_terms_completed` calls the function and then adds the audit entry (`promotion.bonus_granted`, plus `promotion.bonus_locked` or `promotion.bonus_revoked` when the account was already restricted) and the outbox events, all in the consent's transaction. Any failure rolls back the consent, the slot, the grant and the credit together.
  - **Removed:** the worker job (`grant_pending`, `grant_one`) and the Python amount draw. The order-jobs worker no longer touches the promotion.
  - **Restricted accounts:** *(an earlier draft of this correction made a non-`ACTIVE` account ineligible; the owner rejected that before the commit.)* The status never blocks the grant; it sets the starting state as described above. The eligibility guard no longer checks the status either. Later locks, unlocks and revocations are unchanged (`apply_account_status`, admin role). Accounts in `DELETION_PENDING` are treated like `ACTIVE` here; the bonus on account deletion stays open (Q-053).
  - **Tests:** the test template database starts with the campaign closed, so tests about other things never receive the random credit; the promotion tests reopen it.

## D-076 — P8 owner decisions: referral accountability, behaviour points, false UTR and penalties, listing checks, sessions and blocked phones · Owner decisions (P8 go-ahead, 2026-09-29) — resolves C-007, Q-006 (b)–(d), Q-007 and Q-011; supersedes D-062 item 5's "no restriction", D-069 item 5's "3 banned" rule and "never automatic", and D-073's permanent-ban removal
**1. Referral accountability (C-007).**
- Two rules, both evaluated on every qualifying status event of a direct referral: **(A)** any **10 distinct** direct referrals reach a qualifying restricted/frozen state, in any order (PDF §0A, §21A); **(B)** referrals **#1, #2, #3 and #4** (the first four serials, consecutive, not "any four") all reach a qualifying restricted/frozen state. The PDF's "train-row wise 3" wording is superseded by rule B for implementation.
- Either rule creates a **referrer-accountability case** on the admin dashboard. It is a risk/accountability trigger, never an automatic permanent punishment.
- *Owner answer (2026-09-29):* when a rule triggers, the system **automatically freezes the referrer's account (reversible) and blocks their referral code**, then opens the case; an admin decides the outcome. This supersedes D-069 item 4's "never automatic".
- Every direct referral stays individually recorded with its serial; restoring a referred user never deletes referral or accountability history.

**2. No permanent ban (owner answer, 2026-09-29: "Retire the status").** There is no permanent ban status. `PERMANENTLY_RESTRICTED` is retired: no account may be moved to it, every restriction is reversible (`FROZEN`, `BLOCKED`, `SUSPENDED`), and D-073's irreversible bonus removal is superseded (a restricted account's bonus is only locked). For every behaviour, fraud or referral case the system may restrict or freeze automatically, the case goes to the admin dashboard, the admin decides, and full history is kept.

**3. Behaviour points (Q-006, Q-007).**
- Start 10.0; **hard maximum 10.0; hard floor 4.0**; never below 4.0. Seller timeouts unchanged: 12 h −2.0, 48 h −2.0, every further 24 h −2.0, idempotent.
- When a deduction reaches the floor: exactly 4.0; the system **automatically restricts the account** (its balance, capacity and financial mutations are frozen); an admin intervention case opens. The user can still sign in, view their history, reward history and confirmed commission history, and ask for help. No automatic permanent ban.
- **Admin recovery:** after the user asks for help, an admin may restore **exactly +0.5** (4.0 → 4.5), which reactivates the account and is audited. A later −2.0 deduction returns the score to the 4.0 floor (never 2.5), restricts again and opens a new case; after that second restriction the admin decides how many points to restore, or keeps the account restricted.
- One open intervention case per account; a new qualifying floor event after the previous case closed opens a new case; never a duplicate case for the same event.
- **Recovery:** +0.1 per completed marketplace purchase (buyer); +0.1 to the seller only when the seller's evidence was verified **and** the transaction completed. Never above 10.0. A daily anti-farming cap is a **versioned policy** value, initial engineering default **+1.0 point per UTC day**. Submitting an unverified UTR earns nothing.

**4. False / non-genuine UTR and the penalty (Q-011).**
- The buyer's order stays unresolved; the buyer asks an admin for help; the admin investigates. For the **first two** qualifying incidents the admin may mark the incident `FALSE/NON-GENUINE`; it is stored permanently, with no monetary penalty.
- On the **third** qualifying incident, the admin marking it creates the penalty. The amount comes from **versioned policy** and may be linked to the attempted product amount. It is an admin-applied adjustment, never an automatic consequence of mismatches.
- *Owner answers (2026-09-29):* the penalty is a **separate, account-level balance/obligation** controlled by the backend and the admin. The admin deducts the configured amount from that balance, which may become **negative** and carries forward. Rewards, confirmed commission and resale capacity stay separate and are **never** spent or offset against it. On a **future purchase** the backend includes the outstanding negative balance in the purchase calculation while keeping the product price and the seller's payment separate: **the seller receives only the listing price** through the normal direct payment, and the penalty is **never** added to the seller's payment or sent to the seller. The obligation stays outstanding until it is settled through the platform's approved administrative mechanism. No money is collected or held by STrading. The penalty never generates purchase reward, referral commission, seller earnings or resale capacity. Every deduction, balance, settlement and offset is an immutable, audited ledger entry with actor, reason and time.
- An incident never deducts behaviour points by itself; false-UTR history and penalties are separate from the seller-timeout points.
- *Owner correction (2026-09-29, resolves Q-054; supersedes "the amount comes from versioned policy" above):* there is **no automatic penalty formula**. When the threshold is reached (the third qualifying incident), a **penalty/review case** is created, and the **admin decides the penalty for that specific user and case** from the admin dashboard, entering the **exact amount**. No percentage, no fixed amount, no minimum, no maximum, and no penalty formula in policy configuration. The backend validates that the entered amount is valid for the operation, requires an authorized admin, and records the exact amount, the user, the case, the reason, the time and the actor in an immutable penalty entry; the balance may go negative; the full audit history is kept. The penalty is an account-level monetary obligation: never seller payment, never purchase reward, referral commission or resale capacity. Every later qualifying incident goes through the same admin-controlled decision; no formula is ever applied automatically.

**5. Listing checks.** Every new listing passes the P8 checks before it becomes discoverable ("Awaiting checks" is never discoverable). No fixed or category-specific price limits: price anomaly detection is statistical (category-relative price, rapid price jumps, suspicious transaction, account and product signals, circular or fraud signals), never a whitelist or blacklist, and never sales velocity itself (§75). Classes LOW, MEDIUM, HIGH with thresholds in versioned policy. LOW/MEDIUM are risk signals only; **HIGH** keeps the listing out of discovery and sends it to admin review; several independent signals may combine; insufficient history records `INSUFFICIENT_DATA` and the other checks continue. The three checks: **behaviour** passes unless the seller has a selling restriction; **fraud risk** passes unless HIGH or serious; **blocking case** holds the listing while an open blocking copyright, fraud or moderation case covers the product or listing.

**6. Sessions (B5).** Integrity-failure trigger, network-change signal and phone-change revocation of every session, now. No device binding. **One active application session per account.** *Owner answer (2026-09-29):* a successful OTP login on a new device **replaces** the previous session (it is revoked, audited, with a security event and in-app notice). Impossible-travel and ASN signals get provider-agnostic interfaces now; the external data source is deferred to P12, and without a source those signals are unavailable, never fabricated. No key or licence in code or docs.

**7. Blocked phones (B4).** Enumeration-resistant blocked-phone infrastructure for the later account-level blocked/deactivated path. A behaviour-restricted account is **not** phone-blocked: it keeps sign-in for history, rewards, commission and help. No account deletion (Q-022, Q-053) here.

**8. Fraud engine.** Signals for self-trade, related-account trading, circular trading, referral farming, shared payout destinations and multiple accounts, device/account/network clusters, abnormal prices, repeated instant resales, fake reviews, stolen content, chargeback/payment abuse, account-takeover signals and suspicious reward or commission accumulation. One heuristic never punishes by itself: signal → risk classification → low-risk protective handling → manual investigation for serious cases. Fraud logic is never exposed to clients.

**9. Product reports.** `POST /v1/products/{id}/report` creates a review case and a signal; a report proves nothing and never causes punishment by itself.

## D-077 — Phase 8 engineering specifics · Implementation decision (P8, 2026-09-29) — implements D-076; the owner's decisions are unchanged
- **Migration `0010_behaviour_fraud_controls`** (reversible). Tables: `core.user_status_events`, `core.account_restrictions`, `ledger.behaviour_accounts`, `core.case_help_requests`, `core.referral_accountability_cases` and `..._case_items`, `core.false_utr_incidents`, `ledger.account_penalty_entries` (linked to its incident and penalty case, with the `ledger.account_penalty_balances` view), `core.risk_review_cases`, `core.listing_risk_assessments`, `core.content_reports`, `core.session_security_events`, `core.blocked_phones`. New columns: `core.users.status_event_id`, `core.orders.outstanding_penalty_paise`, and `listing_id`, `product_id`, `dedupe_key` on `core.fraud_signals`.
- **Account status.** `core.users.status` changes only through the `SECURITY DEFINER` function `core.change_user_status`, which writes the `user_status_events` row and the status together; a trigger rejects any other status change for every role, and the admin role's direct `UPDATE (status)` grant is revoked. `PERMANENTLY_RESTRICTED` can never be entered (D-076 item 2); existing holders were moved to `FROZEN` with an event. `accounts.status.change_status` runs, in the same transaction, the P7 bonus hook (a restriction locks, `ACTIVE` unlocks; there is no revocation any more) and the referral-accountability evaluation.
- **Restrictions.** `account_restrictions` record *why* an account is restricted (`BEHAVIOUR_FLOOR`, `REFERRAL_ACCOUNTABILITY`, `ADMIN_DECISION`) and link the case; at most one active per source; a restriction is only ever lifted. Restricting freezes an `ACTIVE` account (status `FROZEN`, reason `RESTRICTED_<source>`); lifting the last restriction returns an account frozen by restrictions to `ACTIVE` (an admin's own `BLOCKED` or `SUSPENDED` decision is never undone this way). `restricted_capabilities` removes every capability while a restriction is active (defence in depth). Sign-in, history, rewards, commission and help need no capability, so they keep working.
- **Behaviour points.** `behaviour_accounts` holds the score (CHECK 4.0–10.0); only the behaviour-event guard (`SECURITY DEFINER`) moves it, after checking that the event starts from the current score, so the events form one chain. Rule codes: the P6 timer codes, `RECOVERY_PURCHASE`, `RECOVERY_SALE` (need the user's own `COMPLETED` order; +0.1 to +1.0) and `ADMIN_RESTORE` (an admin, the user's intervention case, once per case). A timer step that reaches the floor restricts the account (`BEHAVIOUR_FLOOR`) and opens an intervention case when none is open. Recovery is awarded inside the §56 finalization transaction, capped by `behaviour.recovery` (seeded: +0.1 per order, +1.0 per UTC day, maximum 10.0, first restoration +0.5); a missing policy blocks finalization (fail closed). Admin decisions (`behaviour.staff`, service layer, ADMIN/SUPER_ADMIN): `restore_points` needs the user's help request; the account's first restoration must be exactly +0.5; later ones are the admin's choice up to 10.0; it lifts the `BEHAVIOUR_FLOOR` restriction. `keep_restricted` decides the case without lifting.
- **Consumer behaviour API.** `GET /v1/behaviour/summary`, `GET /v1/behaviour/history`, `POST /v1/behaviour/help-request` (idempotent, records a `case_help_requests` row per open case); `/v1/me` gains `behaviour_points_display`. All work while restricted.
- **Referral accountability.** Evaluated in the transaction of every qualifying status change (`BLOCKED`, `FROZEN`, `SUSPENDED`; versioned `referrals.accountability`: 10 distinct, first 4), under a per-referrer advisory lock. A referral counts from its first qualifying status event, ever (history, not current status). **One case per referrer and rule** (`UNIQUE`): a rule becomes true once; later qualifying referrals are added to that case as items. On a new case the referrer's code is blocked and the account restricted (`REFERRAL_ACCOUNTABILITY`) at once (owner answer, D-076 item 1). `decide_case` (ADMIN/SUPER_ADMIN) lifts the restriction only when no other case of the referrer is open, and unblocks the link on request.
- **False UTR and penalties** (D-076 item 4 as corrected by the owner, Q-054). `penalties.false_utr` (service layer): `mark_false_utr` (FINANCE/ADMIN/SUPER_ADMIN) needs an unresolved order (`UNDER_REVIEW`, `REJECTED` or `FROZEN`) with its review case; incidents are numbered per buyer. From the **third** incident, marking opens the buyer's `FALSE_UTR_PENALTY` review case (`risk_review_cases`, subject `USER`), or adds the incident to the open one; **nothing is deducted automatically and there is no penalty policy**. An admin (ADMIN/SUPER_ADMIN) decides each qualifying incident: `apply_penalty` records the **exact amount entered** (validated only as a positive whole number of paise the ledger can store: no formula, fixed amount, minimum or maximum), linked to the incident and the case; or `decide_no_penalty` records that none is due. The case is resolved once every incident in it is decided. The database requires, for a penalty entry, the buyer's third or later incident and the buyer's penalty case. `record_settlement` and `reverse_penalty` never let the balance become a credit. Every new order records `outstanding_penalty_paise` (set by a database trigger, never changed) and shows it to the buyer only as `outstanding_penalty {penalty, total_obligation, payable_to_seller}`; the seller's instruction, settlement, reward, commission and capacity use the price alone.
- **Fraud engine.** `fraud.signals` adds account-level signals (referral burst, referral shared device or network, device and destination clusters, commission and reward accumulation, payment abuse, repeated payment disputes, session integrity and network signals, product reports), each once per `dedupe_key`; P6's order signals are unchanged. `fraud.risk.classify_signals`: HIGH for any HIGH or at least `mediums_for_high` distinct MEDIUM signals; otherwise MEDIUM or LOW. Thresholds are the versioned `fraud.risk` policy (engineering defaults). Fake-review signals need reviews (P9); chargebacks do not exist in the manual model (payment abuse covers it).
- **Listing checks.** The order-jobs worker runs `fraud.listing_checks.run_listing_checks`: for each listing in `PENDING_CONTROLS` it records `BEHAVIOUR_RESTRICTIONS`, `FRAUD_RISK` and `BLOCKING_CASES` together (`lifecycle.record_control_results`) and writes a `listing_risk_assessments` row. Price anomaly: a robust z-score of the log price among the same product type's published or sold listings of other sellers in the lookback; fewer than `price_min_sample` gives `INSUFFICIENT_DATA`. Price jump: against the product's latest completed sale in the window. Listing signals: cross-creator content matches (exact HIGH, near MEDIUM) and re-listing a just-acquired licence (MEDIUM). HIGH fails `FRAUD_RISK`, holds the listing (`FROZEN`) and opens a blocking `LISTING` review case; `decide_listing_review` (MODERATOR/ADMIN/SUPER_ADMIN) re-records the controls and publishes when all pass. `BLOCKING_CASES` fails for an open moderation case or an open blocking review case on the product or listing. A referrer classified HIGH has their commission held for review before confirmation (§43), with a blocking `USER` case.
- **Product reports.** `POST /v1/products/{id}/report` (`can_buy`): an approved product not created by the reporter; one open report per reporter and product (repeating returns it); at most 20 per user per hour. It opens or joins the product's non-blocking `PRODUCT_REPORT` case and records a LOW signal. The written reason is the evidence in P8; file evidence arrives with support attachments (P9). Staff (`reports.staff`, MODERATOR/ADMIN/SUPER_ADMIN) may escalate a case to blocking, which holds the product's pending and published listings, and close it.
- **Sessions.** A successful sign-in revokes the account's previous session (`REPLACED`), with a `SESSION_REPLACED` event, an audit entry and a `user.session_replaced` notice, under a per-account advisory lock; a partial unique index enforces one active session. The integrity check of refresh and step-up still refuses a bad verdict first (`403`, as in P3), but a failed verdict first revokes the session it was presented for (found from the refresh token or the bearer token: `SUSPICIOUS`, an `INTEGRITY_FAILED` event, a MEDIUM signal, an audit entry); a missing token is refused without revoking (a flaky client is not signed out). A refresh from another coarse network records `NETWORK_CHANGED` and a LOW signal, never a revocation. `NetworkIntelligence` is the provider interface for impossible travel and ASN changes; the default `UnavailableNetworkIntelligence` returns nothing (P12 supplies a real adapter, with credentials in Secret Manager). A database trigger revokes every session when a phone hash changes (`PHONE_CHANGED`, audited).
- **Blocked phones.** `core.blocked_phones` (ADMIN/SUPER_ADMIN via `accounts.phones`); verification refuses a blocked phone with the same generic failure as any other; `start` is identical for every phone. Nothing in P8 blocks a phone automatically.
- **Seeds** (with audit rows): `behaviour.recovery`, `referrals.accountability`, `fraud.risk`. There is **no** penalty policy (owner, Q-054).

## D-078 — P9 owner decisions: refunds, the automatic amount-mismatch review, the Message Box, reply revisions and attachments · Owner decisions (P9 prerequisite audit and go-ahead, 2026-09-29) — resolves Q-014, C-005 (approves D-010), C-010 (approves D-026), Q-056; supersedes D-068 for the amount-only mismatch case
**1. Refunds (Q-014).** Fully manual and admin-controlled; nothing is automatic.
- The buyer contacts Customer Care with proof (a support ticket). An admin investigates and first places the seller-side amount **on hold**.
- The admin instructs the seller to refund the buyer directly through the **original bank/UPI route**. The seller submits refund evidence; the admin verifies it; only then is the refund completed.
- *Owner answer:* if the seller does not refund, the admin may record the refund amount against the seller as an **account obligation (like the penalty)**, on an account-level obligation ledger that may become negative and that only an admin settles. Rewards, referral commission and resale capacity stay separate.
- STrading never moves refund money in V1. Every refund, hold, deduction and reversal is an audited adjustment; history is never rewritten.

**2. Reversals.** *Owner answer: "Admin decides per case."* The admin chooses which reversals apply (licence, purchase reward, referral commission, resale capacity, seller entitlement/settlement); partial amounts are allowed; each reversal is a separate immutable, audited adjustment, applied only after the case is resolved. The existing ₹10,000 second-approval threshold (D-064 item 6) applies to refund adjustments.

**3. Automatic amount-mismatch review (changes D-068 for this case).** When the buyer's and the seller's UTR/reference and evidence otherwise match but the paid amount differs from the order amount, the system **automatically opens an admin review case** without waiting for a help request. No automatic addition or deduction, no capacity change, no automatic completion. The seller's existing valid capacity for unrelated activity stays usable; only the disputed amount/settlement is held. The admin decides manually and audibly.

**4. Message Box.** The central notification area: each user's reward messages and behaviour-point increase/decrease messages appear there.
- **Targeted admin alerts:** sent from the admin dashboard to a specific user, case or order (refund instructions, an extra amount, a payment-review result, an evidence request, account or restriction information); a predefined, read-only alert the user cannot edit; tied to the user/case/order; records the admin, time, message/template version and case; kept for audit; not an ordinary chat message.
- **Broadcast announcements:** for all users or a selected audience (new version, maintenance, announcements); read-only; separate from support cases.
- Support replies go to the Message Box (C-010: §80 over §32). Everything is server-controlled and audited; clients can change no content, sender, scope, timestamp or history.

**5. Reply and alert edits (C-005).** *Owner answer: "Revisions (original kept)."* An admin edit creates a new revision; the original stays visible to staff and in the audit trail; the user sees the latest version marked "edited" (approves D-010).

**6. Attachments (Q-056 files).** Only the approved V1 allowlist: JPG/JPEG, PNG, WebP, SVG (strictly validated), PDF, MP4 and MKV (real H.264 + AAC), MP3. No archives, 3D, executables, GIF/WAV/FLAC/OGG/M4A/MOV/WebM or others. At most 5 per message or report. Images 8 MiB, PDF 15 MiB, MP4/MKV 50 MiB, MP3 under the existing approved limit (the rights-evidence 100 MiB; confirmed at the go-ahead). Every file: extension, declared type, magic bytes, codec, size, malware scan, SHA-256, private authenticated storage; bound to its user and case/report/message; audited; never a public URL, download or share path.

**7. Engineering defaults confirmed at the go-ahead.** A posted review cannot be edited by its author; moderation only hides it and keeps the original record. Ticket priority is set by the server and changed by staff only. Broadcast audience: all users or an explicit list.

## D-079 — Phase 9 engineering specifics · Implementation decision (P9, 2026-09-29) — implements D-078 · *(staff roles, the second approval, the commission delay and the amount-mismatch handling amended by the owner's **D-080** before the P9 commit; specifics in **D-081**)*
- **Migration `0011_support_refunds_notices`** (reversible). Tables: `core.support_tickets`, `core.support_messages`, `core.support_message_revisions`, `core.support_attachments`, `core.notifications`, `ops.notification_deliveries`, `ops.projection_watermarks`, `core.admin_alerts`, `core.admin_alert_revisions`, `core.broadcasts`, `core.broadcast_recipients`, `core.refund_cases`, `core.refund_case_events`, `ledger.seller_holds`, `core.refund_evidence`, `ledger.refund_obligation_entries` (with the `ledger.refund_obligation_balances` view), `ledger.adjustments`, `core.product_reviews`, `core.review_moderation_events`. `core.uploads` and `core.evidence_files` gain the `SUPPORT_ATTACHMENT` and `REFUND_EVIDENCE` purposes. Seeds (with audit rows): `uploads.rules` version 2 (version 1 plus `support_attachments`: images and SVG 8 MiB, PDF 15 MiB, MP4/MKV 50 MiB, MP3 100 MiB). Guards: messages, revisions, attachments, alerts, broadcasts, refund events and evidence, obligations, adjustments and moderation events are append-only; tickets, notifications, deliveries, refund cases, holds and reviews are never deleted and change only as their guards allow.
- **Support (§32).** The ten §32 categories; statuses `OPEN`, `IN_PROGRESS`, `AWAITING_USER`, `RESOLVED`, `CLOSED` (a closed ticket never reopens; a user message reopens one waiting on them or resolved); priority `LOW`/`NORMAL`/`HIGH`/`URGENT`, `NORMAL` at creation. Owner-only access (`404` otherwise). Tickets link an order of the caller, a product, and a case reference. The P6 payment help request (`POST /v1/orders/{id}/verification/request`) and the P8 case help request (`POST /v1/behaviour/help-request`) open or join a linked ticket (`PAYMENT_HELP_REQUEST` per order and party, `CASE_HELP_REQUEST` per case). Rate limits: 10 tickets and 60 messages per user per hour, 30 upload grants per hour. Staff (`support.staff`, service layer; SUPER_ADMIN only, D-080): `reply`, `edit_reply` (own replies only; a new numbered revision), `set_status`, `set_priority`, `staff_messages` (every revision). Users see "Customer Care", never a staff ID.
- **Attachments.** `POST /v1/support/attachment-uploads` issues a signed upload bound to the caller; a ticket message or a product report claims it once (at most 5 per message or report, a database guard repeats the rules). The media pipeline validates, scans and hashes it into `evidence_files`, and audits every outcome (`upload.attachment_processed`). Users see only metadata and status; files are never served to consumers. Refund evidence uses the approved `additional_evidence` limits.
- **Message Box.** `core.notifications` rows are created once per recipient and source (`UNIQUE(user_id, source_type, source_ref)`) by the notifier pass of the order-jobs worker from the outbox (orders and payments, reports, listing decisions, support replies, security, commissions, promotions, penalties, obligations, refunds) and from the behaviour and reward ledgers; only records after the `notifier` watermark are projected. Texts come only from the server template catalogue (`notifications.templates`), with no amount, UTR, bank/UPI detail or phone number. Push: only payment verified, payment evidence submitted, payment failed and product sold; one `ops.notification_deliveries` row each, claimed with `SKIP LOCKED`, sent once, retried with backoff and `DEAD` after 5 attempts, each outcome audited; the only sender until P11/P12 is `LoggingPushSender` (logs the ID and template code only). `GET /v1/notifications` and `POST /v1/notifications/{id}/read` (owner only, idempotent). Alerts (`notifications.staff.send_alert`, SUPER_ADMIN, D-080): a catalogue template (`REFUND_INSTRUCTION`, `AMOUNT_DUE`, `PAYMENT_REVIEW_RESULT`, `EVIDENCE_REQUEST`, `ACCOUNT_NOTICE`, `GENERAL_NOTICE`) with strictly validated values (order, case, amount, a short plain note); `revise_alert` by its author; the Message Box shows the latest revision marked edited. Broadcasts (`send_broadcast`, SUPER_ADMIN): `ANNOUNCEMENT`, `NEW_VERSION` or `MAINTENANCE`, to all accounts not being deleted or to a listed set, delivered in the same transaction. Device push tokens (`PUT /v1/devices/push-token`) wait for the FCM integration (P11/P12).
- **Refunds.** `refunds.staff` (SUPER_ADMIN, D-080): `open_case` (from the buyer's own open ticket; the order `COMPLETED`, `REJECTED` or `CANCELLED` with accepted buyer evidence; one open case per order; the cap is the highest of the order amount, the recorded amount received and the buyer's accepted evidence amount), `place_hold`/`release_hold` (one active hold, within the cap), `instruct_seller` (needs an active hold covering the amount; fixes the refund amount; sends the seller a `REFUND_INSTRUCTION` alert), `verify_evidence` (accept needs processed evidence), `record_seller_default` (a `REFUND_OBLIGATION` entry of the instructed amount), `complete` (the chosen reversals, the hold applied, `RESOLVED`), `reject` (hold released), `settle_obligation`, `reverse_obligation`. Consumer: `GET /v1/refunds`, `GET /v1/refunds/{id}` (parties only), and the instructed seller's `POST /v1/refunds/{id}/evidence-uploads` and `/evidence` (Play Integrity, idempotent). No consumer endpoint requests, approves or issues a refund.
- **Seller refund obligation.** `ledger.refund_obligation_entries` is a separate ledger of the same kind as the P8 penalty ledger (signed; obligations negative; settlements and reversals positive and never turning the balance into a credit). It is **not** included in the purchase-time `outstanding_penalty` snapshot, which stays penalty-only (P8 behaviour unchanged); whether a refund obligation should also be shown at purchase is open (Q-057).
- **Reversals** (`refunds.reversals`, only for a `COMPLETED` order; one per kind, party and case): `LICENCE` (revoked with its Owned Thing access; refused if transferred or locked in a resale order; a pending or published resale listing is held), `PURCHASE_REWARD` (full `REVERSAL` or partial `ADJUSTMENT`, once per order), `REFERRAL_COMMISSION` (whole, through the P7 interface), `BUYER_CAPACITY`/`SELLER_CAPACITY` (signed staff capacity adjustments), `SELLER_SALE_REWARD` (the ₹5 reward and its capacity credit), `SELLER_SETTLEMENT` (partial or full; full moves a completed settlement to `REVERSED`). Each writes a `ledger.adjustments` record with the old and new derived state, the case and the staff actor. Purchase-reward totals count reversals of purchase rewards.
- **Approvals (§37).** *Removed by the owner before the commit (D-080 item 2): there is no second-approval threshold; SUPER_ADMIN acts directly.* `adjustments.capacity.adjust_capacity` is the standalone staff capacity correction (§35; `DELTA` or `SET_TO_TARGET`, D-039).
- **Automatic amount-mismatch review.** `payments.matching.amount_only_mismatch`: `MISMATCHED`, both amount-versus-order controls failed, every other control (including UTR and amount agreement and OCR consistency) passed. The verification worker then opens the payment review case (reason `AMOUNT_MISMATCH_AUTO_REVIEW`), moves the order to `UNDER_REVIEW` and freezes its settlement (D-080 items 6 and 7, see D-081), and audits it; nothing is paid, rewarded, issued or deducted. Every other mismatch stays held until someone asks (D-068).
- **Reviews (§74).** `POST /v1/products/{id}/reviews` (`can_buy`, idempotent): the buyer of a `COMPLETED`, unrefunded order of the product, never its creator or the order's seller; one per order and one per product and reviewer; rating 1–5, optional text; final once posted; 10 per user per day; a review between accounts that traded in both directions records a LOW `REVIEW_RECIPROCAL_TRADE` signal. `GET /v1/products/{id}/reviews`: visible reviews, masked names, count and average (tenths, rounded down). `reviews.staff.hide_review`/`unhide_review` (SUPER_ADMIN, D-080) with a reason code (spam, abusive language, personal data, illegal content, off-topic, manipulation; never negativity).
- **Product reports.** `POST /v1/products/{id}/report` accepts up to 5 attachment uploads; closing a report case emits `report.case_closed`, so each reporter sees "Report resolved".

## D-080 — The owner's final P9 rules: two staff roles, no second approval, the secret override, payment evidence, immediate commission, over- and underpayment, referral milestones · Owner decisions (P9 commit, 2026-10-04) — supersedes D-031's staff role list, D-062 item 4, D-064 item 4 and item 6 rows 2 and 3, D-078 item 2's approval sentence and the P8/P9 role scopes; refines D-058 item e, D-066, D-068 and D-078 item 3; reverses D-058's "never compare the evidence date"
**1. Staff roles.** There are only two staff roles: **SUPER_ADMIN** and **ADMIN**. SUPER_ADMIN is the only active role and controls everything from the Super Admin panel. ADMIN exists for future delegation only: no ADMIN permission is active now; ADMIN permissions will be assigned later, after production readiness. FINANCE, MODERATOR and SUPPORT_AGENT are not operational roles. Users communicate with staff only through Customer Care (support); SUPER_ADMIN replies to support, sends targeted Message Box notices and sends broadcasts.

**2. No second approval.** The ₹10,000 second-admin approval threshold is removed completely: refunds, refund obligations, penalties, settlements, reversals, adjustments and every other financial or admin operation. SUPER_ADMIN performs the action directly. No other threshold replaces it.

**3. Secret SUPER_ADMIN balance override.** Ordinary system operations keep their normal ledger accounting. Additionally, a SUPER_ADMIN-only manual override for specially selected users: SUPER_ADMIN can directly set or change the selected user's internal balance/capacity value; it creates no normal user Balance History entry and no normal admin/account financial-history entry; no calculation is shown to the user; never available to ADMIN; never surfaced in the user UI; not an ordinary ledger transaction. *Owner's final decision (2026-10-04, resolves Q-058):* the override stays hidden from user Balance, Reward and Commission History, normal financial reports, ADMIN views and capacity-history views, creates no normal financial ledger transaction and is never available to ADMIN; **but every override creates one tamper-evident security record per override in its own hash chain (`audit.capacity_override_audit`: actor, user, previous and new value, exact time, reason, override ID, SHA-256 chain), readable only through the SUPER_ADMIN security area, so no override is ever completely untraceable.** No broader hidden-money mechanism. *Owner follow-up request (same day): a SUPER_ADMIN capability to delete these security records. Not implemented: deleting them would make the overrides untraceable again, contrary to the requirement above and to the append-only audit rule; the alternative offered is a hide-from-view action that keeps the record and its chain (Q-059).*

**4. Payment evidence from many apps.** The pipeline reads screenshots of different UPI/payment apps and bank apps, not one provider, and tries to extract and validate, where visible: the UTR/transaction reference, amount, date, time, payer name, payee name, UPI/bank identifiers and other useful fields. It compares buyer-entered information, OCR information, the seller's evidence, the frozen order payment instruction and the backend's transaction checks. OCR is never trusted blindly: unclear, contradictory, malformed or insufficient readings fail safely to verification/review, never a guess.

**5. Referral commission.** Exactly 0.5 % of the referred user's eligible, successfully completed purchase, credited to the referrer **immediately** when that purchase completes. The 7-day `PENDING` → `CONFIRMED` waiting period is removed. A later refund or reversal may reverse the commission and its resale-capacity credit.

**6. Overpayment.** When automatically verified evidence shows a paid amount greater than the order price: the payment does not complete automatically; the seller-side order settlement is frozen immediately; an automatic review case opens; the actual paid amount is recorded; nothing is added, deducted or transferred automatically; SUPER_ADMIN decides the final resolution.

**7. Underpayment.** When the paid amount is less than the order price: the payment fails; the buyer receives no licence, Owned Thing, reward or resale capacity; the full product-price amount of the seller-side settlement is frozen immediately; the appropriate review/underpayment state is created; the buyer is told to pay the remaining amount externally; the purchase cannot complete until the remaining amount is evidenced and verified; after full payment is verified, the order completes normally. Never a partial entitlement.

**8. Referral milestone rewards (My Tab).** Three independent claimable boxes: **A** 50 completed direct referrals → ₹3,500; **B** 80 → ₹6,000; **C** 150 → ₹10,000. A referral counts only after that referred user has successfully completed a purchase. Each box is claimable exactly once after its threshold. The amounts are resale-capacity credits only: not cash, not withdrawable, not a checkout balance, not a payment to a seller, not part of Total Reward; at most ₹19,500 in all. Server-authoritative counters and idempotent claiming.

**9. Unchanged.** No permanent bans; the behaviour-point system with automatic restriction at 4.0 and reversible SUPER_ADMIN restoration and review; referral accountability; the first-1000 bonus; Owned Things; the Message Box; Customer Care; the refund process; payment-evidence validation; audit and history for normal financial operations; the pooled-capacity legal gate; security, idempotency and object-level protections.

## D-081 — The final P9 rules: engineering specifics · Implementation decision (P9 commit, 2026-10-04) — implements D-080 items 1–8
- **Roles.** `StaffRole` is `SUPER_ADMIN | ADMIN`. Every staff use case authorizes `SUPER_ADMIN_ONLY` (`auth.staff`): payment review (approve, reject, request evidence, open on request, cancel, freeze, unfreeze), refunds and obligations, capacity adjustments, false-UTR incidents and penalties, behaviour restoration, referral-accountability decisions, blocked phones, product and listing moderation, listing risk reviews, reports, reviews, support, alerts and broadcasts. An `ADMIN` principal is a valid identity that every use case refuses (`FORBIDDEN`) until the owner delegates permissions (P10 or later). The P6 assignment check (D-064 item 4) is moot while SUPER_ADMIN alone decides.
- **No approvals.** `adjustments.approvals`, the `core.approval_requests` table, the `approval_id` columns of P9 tables and the `adjustments.approval` policy are removed from migration `0011` (never committed). The P5/P6 `approval_id` columns of earlier tables stay unused.
- **Migration `0012_final_p9_rules`** (reversible): the commission guards without the delay and `referrals.commission` version 2 (`rate_bps` 50, `max_levels` 1; seeded with an audit row); `core.referral_milestones` (seeded A/B/C, immutable) and the append-only `ledger.referral_milestone_claims` (`UNIQUE(user, milestone)`, a guard checks the threshold and the amount); the `REFERRAL_MILESTONE` capacity source (positive; the capacity-source guard requires its claim); the `SECURITY DEFINER` function `ledger.claim_referral_milestone(user, code, actor)` (consumer role: EXECUTE only); 16 OCR columns on `core.evidence_ocr_results`; `detected_paid_amount_paise` and `payment_shortfall_paise` on `core.payment_review_cases` (the consumer role may read the shortfall).
- **Payment evidence.** `media.ocr` reads Google Pay, PhonePe, Paytm, BHIM, Amazon Pay, CRED, MobiKwik, WhatsApp Pay, Freecharge and bank-app screenshots: the parsed transaction date (day-first numeric, `12 Mar 2026`, `Mar 12, 2026`, ISO) and time (12- or 24-hour), the payer and the payee (name, UPI ID, masked account digits, the payee's IFSC) from party labels (`Paid to`, `Banking name`, `Beneficiary`, `Credited to`; `Received from`, `Paid by`, `From`, `Debited from`) and the transaction status (successful, failed, pending). A field read two contradictory ways, or malformed, gets no value. The "UPI Ref No" label is now read as a label (it was read into the reference). The matcher adds four controls: `OCR_TRANSACTION_SUCCESSFUL` (failed → contradiction, pending → uncertain), `PAYEE_MATCHES_INSTRUCTION` (the payee's UPI ID against the masked instruction ID — first two characters and the handle; the account's last four digits; IFSC; the beneficiary name), `TRANSACTION_DATE_PLAUSIBLE` (not before the order's creation in IST, minute precision when the time is shown; not in the future; the same day on both screenshots) and `PAYER_CONSISTENT` (both screenshots' payer name, UPI ID and account digits). Names conflict only when they share no word of three or more letters after removing honorifics and bank words (a truncated or initialled name agrees). References are compared after folding O/0, I/L/1, S/5 and B/8 on both sides. Only confidently read values are compared; a missing field is not a failure (the UTR and the amount stay the required fields).
- **Commission.** `referrals.commissions.create_for_completed_order` writes the commission, its `PENDING` and `CONFIRMED` events and the `REFERRAL_COMMISSION` capacity credit in the finalization transaction; the order-jobs confirmation pass and the P8 "review before confirmation" hold for HIGH-risk referrers are removed (there is no confirmation step left to hold; a HIGH-risk referrer is still classified and reviewed through the fraud engine, and SUPER_ADMIN can reverse a commission). A restricted referrer is still credited and cannot list until restored.
- **Over- and underpayment.** When the amount alone differs (`amount_only_mismatch`), `TransactionVerificationService` opens the review case with the agreed paid amount, moves the order to `UNDER_REVIEW` without mirroring the settlement, and freezes the settlement (`FROZEN`, the full order amount). Overpayment: the case is `OPEN` for SUPER_ADMIN; approving records the amount received and deducts nothing (D-066). Underpayment: the case is `AWAITING_EVIDENCE` from the buyer with the shortfall; the buyer's order view shows `payment_shortfall`, the next action `PAY_REMAINING_AMOUNT`, the "Payment failed" message and the full frozen instruction again; the buyer gets the `PAYMENT_UNDERPAID` notice (a "payment failed" notification, so push is allowed); the remaining payment's evidence goes through `POST /v1/payment-review-cases/{id}/evidence-uploads` and `/additional-evidence`; approval below the order amount stays impossible, so the order completes only when SUPER_ADMIN verifies the full amount, through the normal finalization (`FROZEN` → `VERIFIED` → `COMPLETED`).
- **Referral milestones.** `GET /v1/referral/milestones` (the three boxes, the caller's completed direct referrals, each box `LOCKED`, `CLAIMABLE` or `CLAIMED`) and `POST /v1/referral/milestones/{code}/claim` (`Idempotency-Key`; `201`, or `409` below the threshold or already claimed, `403` while the account is not `ACTIVE`, `404` for an unknown box). Each referred user counts once, from their first `COMPLETED` purchase. The claim is audited (`referral.milestone_claimed`) and announced in the Message Box (`MILESTONE_CLAIMED`, never pushed). Like every capacity credit it counts only under `POOLED`.
- **The secret override (D-080 item 3).** `adjustments.override.override_capacity` (SUPER_ADMIN only; `SET_TO_TARGET` or signed `DELTA`; a reason; a caller `request_key`, so a replay returns the original and a different request under the key is refused) computes the previous total under the user's capacity lock and writes two rows in one transaction: `ledger.capacity_overrides` (the effect: delta, previous and new total, actor, reason) and `audit.capacity_override_audit` (the security record; the database checks that it repeats its override exactly and assigns its chain position, previous hash, row hash and time under its own advisory lock). A deferred constraint trigger refuses to commit an override without its record. Both tables are append-only for every role and granted to the admin role only (never the consumer or reporting roles); the capacity calculation adds only the per-user total through `ledger.capacity_override_total` (`SECURITY DEFINER`). No reward, commission, capacity-adjustment or §37 adjustment entry, no general audit-log row and no outbox event is written, so it reaches no history, report or Message Box. `override_audit_records` and `verify_override_chain` (SUPER_ADMIN only) read and verify the chain; a superuser edit is detected. No delete path exists. Like every capacity credit, it raises a listing ceiling only under `POOLED`.

## D-082 — Super Admin identity, authentication and recovery · Owner decision (P10 prerequisites, 2026-10-04) — resolves Q-020; approves D-011 with changes
1. **One Super Admin security profile:** a username/ID, a changeable password (Argon2id), **one verified phone number** and **two trusted Gmail accounts**, a **primary** and a **secondary** (the recovery and security channel). Both Gmail accounts belong to the same profile.
2. **Ordinary login:** username/ID and password → phone OTP through **Firebase Phone Auth** (the provider the consumer app already uses, D-005) → **Google OAuth/OIDC** with the **primary** trusted Gmail → the **authenticator-app (TOTP)** code. The secondary Gmail is **not** required for ordinary login unless the owner explicitly changes this decision.
3. **Highly sensitive recovery operations** (forgot password, forgot username, changing the primary Gmail, changing the phone, Super Admin account recovery) require **phone OTP, the primary Gmail and the secondary Gmail**, plus the current authenticated context where available, and take effect after a **24-hour waiting period**, with alerts to the phone and both Gmail accounts.
4. **Google through OAuth/OIDC only.** STrading never sends its own email codes and never stores Google passwords or Gmail credentials (only the verified Google account identifiers).
5. **Password change** by the Super Admin after successful step-up authentication. Password changes and recoveries revoke or invalidate older Super Admin sessions as appropriate and are fully audited.
6. The design is **never weakened** to a single Gmail account.
7. **Carried over from D-011, confirmed explicitly by the owner (2026-10-04):** the first-run setup needs a one-time bootstrap token created by a deliberate operator action, held only in Secret Manager, short-lived and single-use; after bootstrap the endpoint is permanently disabled and the database allows exactly one SUPER_ADMIN account.

*Engineering notes (P10):* a lost authenticator device or Gmail account is handled as Super Admin account recovery (item 3); changing the **secondary** Gmail follows the same rule as the primary (engineering default, never weaker than item 3). Local development and tests use the Firebase Auth emulator for phone and Google sign-in; the production OAuth client and Firebase configuration are set in P12, never in Git. No email-sending provider is needed.

## D-083 — P10 scope: ADMIN recruitment without permissions, hiding override records, admin sessions, the Android Super Admin app, reward and capacity overrides, configuration · Owner decisions (P10 prerequisites, 2026-10-04) — resolves Q-021 and Q-059; approves D-012; reconciles D-013 and D-032 with D-080 *(corrected 2026-10-04: C-004 is **not** resolved, see item 5)*
1. **ADMIN recruitment (approves D-012, resolves Q-021).** P10 builds the invitation; the invitee sets their own password and MFA (the Super Admin never sees it); the account is `PENDING_APPROVAL` until the Super Admin verifies the admin's UID and approves it; the Super Admin suspends and restores admins; the delegation record exists. **Every ADMIN account has zero permissions** until the owner delegates later (D-080 item 1): P10 grants no delegation. Every step is audited. *Owner confirmation (2026-10-04): build the invitation, approval and suspension infrastructure now; invite or assign no ADMIN now; SUPER_ADMIN stays the only active staff role.*
2. **Hiding override security records (resolves Q-059).** SUPER_ADMIN may **hide and unhide** an override security record in the Super Admin security area, with a reason and step-up. Hiding removes it only from the normal list: the record, its hash chain and the hide and unhide actions themselves are kept, append-only and tamper-evident, and hidden records stay viewable by SUPER_ADMIN. Deletion stays impossible (D-080 item 3).
3. **Admin sessions.** *Web:* the 15-minute idle timeout (D-064 item 6) and an **8-hour absolute maximum**, after which full re-authentication with every factor is required. *Android Super Admin app:* a persistent signed-in session on the secure rotating session/refresh-token architecture, usable across normal app restarts, **for at most 12 hours**, after which full re-login is required as on the web; it ends earlier on explicit logout (which revokes the session), revocation, a security event or a required re-authentication. On both, sensitive Super Admin operations require fresh step-up where defined, and password or security-factor changes and suspicious-security events can revoke existing sessions.
4. **Android Super Admin app.** A **separate Android app for the Super Admin only**, never part of the consumer APK (§61), on the same admin-api. It is built after the admin web as its own phase item (**Phase 11A**); P10 builds the admin-api with sessions ready for it (item 3). Its distribution and device-security specifics are Q-060.
5. **Capacity overrides; reward rates unchanged.** The owner's "selected users" requirement is **not a reward-rate override**: it is the private SUPER_ADMIN capacity override (Method 2; D-080 item 3, D-084), amount-based, for any selected user, increasing or decreasing that user's available resale capacity by any valid integer amount within the storage limits (no business minimum or maximum), and not tied to buyer or seller status, the user's purchases, buyers of the user's products, a product or a listing. **Effective resale capacity = the normal ledger-derived capacity + every applicable recorded capacity adjustment + every applicable SUPER_ADMIN private override delta**, computed in the capacity system, never with reward-rate precedence rules (the pooled legal gate is unchanged, D-080 item 9). Reward-rate overrides stay as D-064 item 3 and D-065 item 2 define them (one product or one listing). *Correction (2026-10-04, at the owner's request): an earlier version of this item marked the rest of C-004 resolved, reading "must not change the normal reward-rate ceiling" as a reward-rate rule. That sentence concerned Method 2. No owner decision then said whether a reward-rate override may exceed the 6.2 % + ₹5 maximum, and any hard ceiling; the owner answered it the same day in **D-085**.*
6. **Configuration (reconciles D-032 with D-080 and item 5).** Every configuration change is SUPER_ADMIN only, needs no second approval, uses step-up for economic and security configuration, and records actor, old value, new value, time and reason. Public UI configuration (§39: banners, home section order, feature visibility, maintenance mode, promotional text, category visibility, price filter ranges, support contact, announcements) is editable. Economic policy: the global reward rate and fixed reward are editable by SUPER_ADMIN as a new versioned policy (**D-085**); the 0.5 % referral commission (D-080 item 5) and the ₹0 platform fee (D-057) are fixed by owner decisions and not editable from the panel *(corrected 2026-10-04: an earlier "nothing economic is editable" reading was not an owner decision)*. Feature flags are SUPER_ADMIN only with step-up; enabling pooled capacity in production also needs a recorded legal-approval reference.

## D-084 — Two capacity mechanisms (Method 1: recorded adjustment; Method 2: private override) and the Balance Record · Owner decisions (2026-10-04, after the P9 merge) — supersedes PDF §31's "do not combine all values into one fake wallet balance" and D-065's "shown only on the Sell screen" for the Balance Record; refines D-080 item 3 and D-081 (the private override is delta only); builds D-083 item 2 (hide/unhide) now
*(The owner first answered that Method 1 is "not shown to the user", then corrected it the same day: Method 1 must appear in the user's Balance Record. The correction is recorded here.)*
1. **Two separate SUPER_ADMIN mechanisms for a user's resale capacity ("selling balance").** Neither is a reward-rate override; both use integer paise and both change the effective resale capacity. They may produce the same number but have different provenance and visibility, and are never merged into one generic history entry.
   - **Method 1 — recorded capacity adjustment** (`adjustments.capacity.adjust_capacity`; D-039): positive or negative, for genuine cases (payment disputes, refunds, verified mistakes, support cases). Each adjustment is stored individually with its old and new derived value, its §37 record and an audit entry, so the calculation stays reconstructable (example: ₹5,000 − ₹299 + ₹1,000 − ₹889 = ₹4,812, three rows). It appears in the SUPER_ADMIN/admin normal history (**Normal Balance/Capacity Adjustments**) and, one row per adjustment, in the user's Balance Record (Income or Expense → System).
   - **Method 2 — private SUPER_ADMIN override** (`adjustments.override`): any selected user, a **positive or negative delta** entered manually (never `SET_TO_TARGET`), additive (₹5,000 + ₹999 = ₹5,999; then − ₹777 = ₹5,222). It has a stored record and its tamper-evident security record, but appears **neither** in the user's Balance Record or any other user history **nor** in ordinary admin financial or capacity history; it is managed only in the Super Admin panel's separate **Private Balance Overrides** section. SUPER_ADMIN may **hide/unhide** a record (visibility only; the record, its chain and the action are kept; hidden records stay viewable) and **revoke/reinstate** an override (its operational effect, reversible). Every such action is recorded in its own append-only hash chain; nothing is ever physically deleted.
2. **The Balance Record** (My tab; replaces the §31 Balance History presentation): an **Income** tab with chips All · Buy · Reward · Commission · System and an **Expense** tab with chips All · Sell · System; each row shows the type or description, the signed amount (+/−), the exact date and time, and the **remaining selling capacity** after that event; newest first; an empty state when a chip has no records. The owner's reference screenshots are layout hints only (never committed or copied). Owner answers (same day):
   - the row label is **"Remaining selling capacity"**: a listing limit, never called a wallet, cash or withdrawable (§22, §79);
   - the remaining values are reconstructed from **recorded events only**: private overrides are excluded, so the last value can differ from the Sell screen's maximum;
   - while pooled capacity is not legally enabled (§12; `ITEM_BOUND`), the rows are shown **without** the remaining value;
   - **Sell** is recorded when a resale listing is published (capacity reserved); a cancelled or expired listing returns it (Income → System, "Listing returned"); the sale itself adds no second row.
   - Categories: Income — **Buy** (purchase value of a completed purchase), **Reward** (purchase reward, the ₹5 successful-sale reward, the first-1000 bonus), **Commission** (0.5 % referral commission), **System** (listing returned, a positive Method 1 adjustment, a referral milestone box, a bonus unlock). Expense — **Sell** (listing published), **System** (a negative Method 1 adjustment, refund corrections, reversals, a bonus lock or revocation, an overpayment correction).
3. **Engineering.** Migration `0013_private_override_actions` (reversible): `ledger.capacity_overrides` accepts only `DELTA` (a `NOT VALID` check on the append-only table); `audit.capacity_override_actions` (`HIDE`, `UNHIDE`, `REVOKE`, `REINSTATE`; request key unique; append-only; admin role only) in its own SHA-256 chain assigned by a trigger under its own advisory lock, which also allows only a valid change of state; `ledger.capacity_override_total` adds only overrides whose latest effect action is not `REVOKE`. Service: `override_capacity` (delta only), `hide_override`, `unhide_override`, `revoke_override` and `reinstate_override` (SUPER_ADMIN only, idempotent by request key, revoke/reinstate under the user's capacity lock), `override_audit_records(include_hidden=False)`, `override_action_records` and `verify_override_chain` (both chains). API: `GET /v1/balance-record?side=INCOME|EXPENSE&category=…&cursor&limit` (a chip outside its tab is `422`); one SQL statement reconstructs every recorded capacity event (lots, adjustments, reservations, releases and any sale difference) with a running window sum, matching the capacity calculation term by term (`pooled_total` minus the override total). `GET /v1/balance-history` (§31) stays unchanged for compatibility.

## D-085 — Reward-rate overrides never exceed the global maximum; SUPER_ADMIN may change the global reward rate · Owner decision (P10 prerequisites, 2026-10-04) — resolves C-004; supersedes D-030's "SUPER_ADMIN may set a rate above the maximum" and the interim rule of D-064/D-065
1. **A product- or listing-level reward-rate override never exceeds the global maximum** (the configured global reward rate and fixed reward in force, today 6.2 % + ₹5). Overrides only lower the rate or keep it at the maximum, for exactly one product or one listing (D-065 item 2); SUPER_ADMIN sets them and may later delegate lowering to selected ADMINs (D-064 item 3). There is **no separate hard ceiling**, because nothing above the maximum is possible.
2. **SUPER_ADMIN may change the global reward rate itself from the admin panel in P10** (PDF §10 "through ordinary configuration"): the percentage and the fixed component are published as a new **versioned** `rewards.default` policy, with step-up, a reason and an effective time; every change records actor, old value, new value, time and reason (§39); there is no second approval (D-080 item 2). Orders keep the reward snapshot taken at creation (§14), so a change never alters past orders. The new global value becomes the maximum for overrides (item 1).
3. Unchanged: the 0.5 % referral commission (D-080 item 5) and the ₹0 platform fee (D-057) are not editable from the panel; rate results still round down to the paisa (D-053).
4. *Supersedes* the owner's earlier sentence "Do NOT implement a global reward-rate override for all users in P10", which belonged to the answer the owner then identified as the private capacity override (D-084). The private capacity override (Method 2) is unrelated to reward rates.

## D-086 — The per-user read limit for authenticated consumer GETs · Owner decision (pre-P10 security hardening, 2026-10-04) — resolves Q-061; implements part of D-028 (per-user endpoint-class buckets)
1. **Policy (owner-approved values).** One bucket, `api.read.user`: **120 requests per 60-second fixed window per authenticated user**, on the existing shared limiter (`auth.rate_limit`; Redis in deployed environments, shared by every API instance; in-memory only for local and test runs). Settings `api_read_limit_per_user` = 120 and `api_read_window_seconds` = 60.
2. **Key.** The caller's public user ID (hashed before it becomes a Redis key, like every bucket). The requested resource ID never appears in the key, so changing the ID in a URL never resets the count. Each account has one active session (D-076), so per user is effectively per session.
3. **Where.** One dependency, `auth.dependencies.READ_LIMIT` (`enforce_read_limit`), on every authenticated consumer GET route (40 routes): orders, their verification status and transaction verification, listings, licences, Owned Things, support tickets, refunds, products and their rights, provenance, fingerprints and reviews, rewards, the Balance Record and balance history, behaviour, referrals, team, notifications, payment destinations, sessions, `/v1/me` and the certificate document. It runs after authentication and before any capability check, authorization or object lookup, so a `429` never depends on whether an object exists and a refused request does no object lookup. Two authenticated GETs keep their own control instead (no double counting): `/v1/licenses/{id}/certificate` (its certificate bucket, 60 per user per hour) and `/v1/content-sessions/{id}/files/{index}` (bound to a short-lived content session whose opening is limited, 240 per user per hour; one viewing can need many range requests). Public and write routes never count as reads. A unit test fails if an authenticated GET route is added without the limit.
4. **Contract and failure.** The existing `429 RATE_LIMITED` with `error.retry_after_seconds` and a `Retry-After` header; when Redis is unreachable the limiter fails closed (`503`), unchanged. The existing per-IP and authentication limits are untouched.
5. **Not added:** no negative cache (it only helps repeated identical misses), no Bloom filter (malformed IDs never reach the database and a well-formed miss is one indexed lookup), no order-detail cache. Rate limiting is the control for this resource-consumption case; per-IP edge rules follow in P12 (Cloud Armor, D-028).

## D-087 — Phase 10 engineering specifics: the admin API, staff identity and the admin web · Implementation decision (P10, 2026-10-05) — implements D-011 as approved by D-082, D-012 as approved by D-083 item 1, D-013, D-032 as reconciled by D-083 item 6, D-039, D-080 items 1 and 2, D-083 items 2, 3 and 5, D-084 and D-085; the owner's decisions are unchanged
1. **A separate service.** `admin-api` (`strading.admin_api.main:create_admin_api_app`) serves only `/v1/admin/*` (129 operations, plus health) and the built admin web; the consumer API serves no admin route and the admin API no consumer route (tested). It logs in with a new database role, **`strading_staff`** (migration `0014_staff_identity`): a member of `strading_admin` (the staff use cases need its writes) and the only role that can read the staff identity tables. The order-jobs worker stays on `strading_admin`; the consumer and reporting roles get nothing. Local login `strading_admin_api`; Compose service `admin-api` on `127.0.0.1:8001`.
2. **Staff identity** (`core.admin_users`, never deleted; the identity fields never change; status `PENDING_APPROVAL` → `ACTIVE` ⇄ `SUSPENDED`, guarded by a trigger). Exactly one `SUPER_ADMIN` ever (a partial unique index), always `ACTIVE` and always with two different Google accounts (CHECKs); an `ADMIN` exists only through an invitation. Passwords are Argon2id (`argon2-cffi`: 64 MiB, 3 passes; at least 12 characters, without the username, at least 6 distinct characters). The staff phone is protected like a consumer phone (AES-GCM, HMAC lookup hash, last four; D-027) and is unique among staff. Google accounts are stored as verified account IDs and Gmail addresses only. Every change writes a `core.admin_user_events` row (append-only) and an audit entry.
3. **Google through Firebase Auth (D-082 item 4).** The admin web signs in with Firebase Auth's Google provider (OAuth/OIDC); admin-api verifies the Firebase ID token like the phone token (`auth.firebase.verify_google`: provider `google.com`, exactly one Google account ID, `email_verified`, a `@gmail.com` or `@googlemail.com` address, because D-082 names Gmail accounts). Locally and in tests: the Firebase Auth emulator. The production web configuration (public identifiers) and the OAuth client are set in P12, never in Git.
4. **Verification flows** (`core.admin_auth_flows`): single-use, 10 minutes (at most 30), reached by an opaque token stored as a SHA-256 hash. Each phone OTP or Google sign-in must be earned after the flow began (its `auth_time`), so an older Firebase token is useless; a step out of order is refused (`409`); a wrong factor counts and the fifth ends the flow; failures are audited in their own transaction. Order: **sign-in** password → phone OTP → primary Gmail, then the authenticator code completes it (D-082 item 2); **bootstrap** phone → primary Gmail → secondary Gmail → authenticator enrolment, then username, password and the first code; **invitation** the invited phone → the invited Gmail → enrolment, then the invitee's own username and password; **recovery** phone → primary Gmail → secondary Gmail, then the new phone, new Gmail or new authenticator where the operation changes one.
5. **Authenticator** (RFC 6238: HMAC-SHA1, 6 digits, 30-second steps, one step of drift). The secret is AES-GCM encrypted (`STRADING_STAFF_SECRET_ENCRYPTION_KEY`; KMS in P12) and shown once at enrolment. A code is accepted only for a time step later than the last accepted one, so it is never replayed. One active factor per account; a reset retires the old one.
6. **Sessions** (`core.admin_sessions`). The token travels only in the `__Host-strading-admin` cookie (`HttpOnly`, `Secure`, `SameSite=Strict`, `Path=/`) and is stored hashed. **15 minutes idle and 8 hours absolute** (settings may only shorten them; the database caps web sessions at 8 hours and the later Android app's at 12 hours, D-083 item 3). Every request re-reads the session and the account; an expired session is revoked with its reason (`IDLE_TIMEOUT`, `ABSOLUTE_TIMEOUT`, `SUSPENDED`) in its own transaction. Logout revokes; a password change revokes every other session; "sign out everywhere" revokes all; suspension and recovery revoke all. The Android client type exists in the schema; P10 issues web sessions only (the app's rotating refresh is Phase 11A).
7. **CSRF and origin.** Each session's CSRF token is an HMAC of the session token under a key derived from the staff secret key (only its hash is stored), so the admin web can fetch it again after a reload; every state-changing request needs it in `X-CSRF-Token`. A middleware refuses, before any handler, a state-changing request whose `Origin` is neither the admin host's own nor a configured admin origin, or that the browser marks `Sec-Fetch-Site: cross-site`.
8. **Step-up** = the current password and a fresh authenticator code, valid 5 minutes, required for every 🔐 capability of the SECURITY_MODEL matrix (including reading payment evidence, the audit log and the private overrides).
9. **Consumer credentials never work.** The admin API reads only its own cookie and refuses any request that carries an `Authorization` header (`401`).
10. **Centralized capabilities** (`staff.permissions`): 40 named capabilities. Every gated route names exactly one, checked in one dependency (`admin_api.deps.require`) before the handler, together with the step-up check; a refusal is audited (`admin.access_denied`). `SUPER_ADMIN` holds all of them. An `ADMIN` holds only delegated capabilities that are also in `DELEGABLE`, which is **empty** (D-083 item 1), so every ADMIN is refused everything. `core.admin_capability_grants` (append-only; a trigger allows ADMIN targets only) is the delegation record; its endpoint refuses every capability today. The private override, staff management, configuration, feature flags and the global reward policy are never delegable. The service-layer use cases keep their own `SUPER_ADMIN_ONLY` check (two independent checks).
11. **Bootstrap token** (D-082 item 7): `python -m strading.tools.admin_bootstrap_token` (a deliberate operator action) stores only the hash (valid at most 24 hours) and prints the token once. It is spent the moment a bootstrap starts; the tool and the endpoint refuse once the Super Admin exists (`404`). Outside local, test and dev the tool refuses: delivery to Secret Manager comes with P12.
12. **Invitations** (`core.admin_invitations`: ADMIN only, at most 7 days, naming the Gmail address and the phone). The token is shown once to the Super Admin, to pass on outside STrading (no email is sent). A duplicate open invitation, or a phone or Gmail already used by staff, is refused. Approval (step-up) follows the Super Admin's check of the staff ID the invitee reports; the approved ADMIN has zero permissions. There is no `roles` endpoint: the only assignable role is ADMIN and the Super Admin is unique.
13. **Recovery** (`core.admin_recovery_requests`). The phone OTP identifies the profile, so a forgotten username is no obstacle; only the Super Admin profile has the two Gmail accounts recovery needs (an ADMIN who loses access is suspended and invited again). The request stores only hashes and encrypted values and takes effect **no earlier than 24 hours** later (a database CHECK). It completes with a one-time completion token within 72 hours after the wait and revokes every session. One pending request per account; any signed-in session of the account may cancel it, with step-up. Alerts go to the phone, both Gmail accounts and the admin panel at request, completion and cancellation, and on a password change.
14. **Security alerts** (`core.admin_security_alerts`, append-only, one row per channel) are recorded and logged locally (masked); the admin panel shows them and every pending recovery. Delivery to the phone and the Gmail accounts in production needs a provider that is not decided yet (**Q-062**, P12).
15. **IAP** (D-013): its header verifier needs the cloud project (P12). Until then staging and prod keep the admin API unavailable (fail closed), like Play Integrity.
16. **Abuse limits** (engineering defaults, as settings): 120 pre-session requests per IP per hour, 10 sign-in starts per account per hour, 20 step-ups per staff member per hour and 600 requests per staff member per minute, all on the shared Redis limiter (fail closed).
17. **Method 1 recorded values (a D-084 consistency fix).** A recorded adjustment's before and after values and its `SET_TO_TARGET` target now use the **recorded** capacity (`listings.capacity.recorded_total`: everything except the private overrides). Before this, they included the private override total, so a Method 2 override leaked into the ordinary history (contrary to D-084) and a `SET_TO_TARGET` did not land on its target in the user's Balance Record. The private overrides still add to the effective capacity on top.
18. **D-039 hide/unhide is built:** `audit.adjustment_visibility_events` (append-only; a trigger allows only hide, then unhide). A hidden adjustment leaves the normal admin list only (SUPER_ADMIN sees it with `include_hidden=true`) and stays in the user's Balance Record.
19. **Reward configuration (D-085).** `POST /v1/admin/reward-policy` publishes a new `rewards.config` version (purchase rate and fixed part; the seller's ₹5 and the rounding are carried over) with a reason and an effective time that is not in the past (at most a year ahead). `POST /v1/admin/reward-overrides` refuses a rate or fixed part above the policy in force (`409`); a database trigger refuses it for every writer; and the order snapshot is also capped by the policy in force at order creation, so an override set before the global rate was lowered never exceeds the new rate. `core.reward_overrides` gains a `RWO-` public ID; revocation is a new row. The commission and fee policies are not editable (`/config` accepts only typed remote-config keys).
20. **Configuration.** `/config` accepts only the known remote-config keys with their validators (today `resale_capacity.model`, whose legal gate `runtime_config` enforces); `/feature-flags` only the known flags (pooled capacity needs a legal reference in production). The §39 public UI keys (banners, section order, announcements) have no typed schema or consumer endpoint yet; they belong with the app's UI contract in P11.
21. **Contract action endpoints as built.** Pricing disputes are refund cases of kind `PRICING_DISPUTE` with the same actions (`/refunds/{id}/…`). The intervention-case decision is `/behaviour/{user_id}/restore` or `/keep-restricted` with the case. The staff re-run of verification is `/orders/{id}/verification/run`; it changes nothing the worker would not (a held order stays held, D-068). The private-override actions are `/private-overrides/{id}/{hide|unhide|revoke|reinstate}`, with the `Idempotency-Key` as the request key.
22. **The admin web** (`admin-web/`: React 19, TypeScript strict, Vite, React Router, the Firebase JS SDK) is served by admin-api from its own origin, so the session cookie never crosses origins and no CORS is needed. Strict CSP (`default-src 'none'`; scripts and styles from self only; no inline code, no `eval`, no framing; Google identity endpoints and reCAPTCHA only), `X-Frame-Options: DENY`, `nosniff`, no referrer, HSTS and `no-store` for the API. The client sends the CSRF token on every write and a fresh `Idempotency-Key` on money actions, retries once after step-up with the same key, and treats `401` as the end of the session. React renders all user content as text; lint rules and tests forbid raw HTML, inline styles, `eval` and browser token storage. `npm audit --omit=dev` is clean: a patched `@grpc/grpc-js`, pulled in by Firebase's Firestore package and never bundled, is pinned through `overrides`.

## D-088 — P11 UI design approved and frozen: "Cyprus Clay" · Owner decision (P11 design preparation, 2026-10-05) — resolves Q-015; replaces UI_SPEC's "visual design waits for the screenshots"
- **Approved direction:** Cyprus Clay, restrained claymorphism (about 80 % clean product design, 20 % tactile depth). It is recorded in `docs/design/` (P11_UI_DECISIONS §0, P11_UI_DESIGN_SYSTEM, P11_UI_SCREEN_SPEC, P11_UI_STATE_SPEC); "Verified Clarity" stays there as superseded history.
- **Approved decisions C-1 to C-21:**
  - **Look and platform:** Inter with tabular figures; light theme for V1 with dark-ready tokens and dark secure viewers; Material Symbols Rounded plus a few custom glyphs; a separate brand-mark stage; minimum API 24; English for V1, localization-ready.
  - **Navigation and screens:** 12 notification categories mapped to the 5 Message Box sections with backend filtering; an extended floating Customer Care action in MY; referral milestones in MY with a TEAM link card; the Sell hub as the SELL landing; an active-order strip on HOME and BUY.
  - **Copy and dates:** portrait and landscape; IST dates as `4 Oct 2026, 12:59:50 pm`; one consolidated copy review at the start of P11; sentence-case buttons.
  - **Colour semantics:** True Pink Deep and Turmeric Deep as accessible variants; Info and Frozen as supporting colours; Cyprus on Tiffany tint for verified states; restricted subdued in the True Pink family; Charcoal Violet for platform credit, with a glyph, chip or label on every credit amount.
- **Palette:**
  - Brand: Cyprus `#004741`, Sand `#F0EDE4`, Sand Light `#F8F6F0`, Sand Deep `#E5E1D5`, Dark Gray `#171717`.
  - Accent: Charcoal Violet `#3C1A47`, credit tint `#ECE3EF`, Tiffany `#21F1A8`, verified tint `#C8F7E5`.
  - Semantic: Turmeric `#FFBE0B` / Deep `#7A5200`; True Pink `#FD1843` / Deep `#B80D33` / tint `#FFE1E7`; Info `#2B5C8A`; Frozen `#3E5873`.
- **True Pink is semantic only, never a brand colour.** Tiffany and Turmeric are never body text on Sand.
- **Frozen system rules:** the money, platform-credit and capacity rules (design system §4, consistent with D-065, D-072, D-084), the depth limits, motion, navigation and accessibility rules.
- **Not resolved by this decision:**
  - consent-document delivery
  - Q-063
  - the contract additions: the C-8 section filter, seller-evidence deadline, settlement status, resale eligibility, last sync time, enum statuses, allowed product types
  - the payment-route conflict between UI_SPEC §6 and D-062
  - the referral domain
  - Q-001 and integrity under APK-only distribution (D-089)
- No code, contract or migration changes. P11 implementation still needs the owner's explicit go-ahead.

## D-089 — Consumer app distribution: APK only, no Google Play Store · Owner decision (2026-10-05) — answers Q-001's distribution question in part
- The consumer app is distributed as an APK only and is not published on the Google Play Store.
- Nothing is configured now: no Google Play App Signing, no signing key, no APK. Release signing and the distribution channel are a later, separate decision.
- The Play Integrity requirements (SECURITY_MODEL §3.1 and §9, D-045, D-065) are not redesigned here. The open implications are recorded as Q-064 (integrity attestation and release signing for an APK not installed from Google Play) and Q-065 (fresh-install referral attribution without the Play Install Referrer that D-069 planned).
- Q-001's remaining questions stay open for the owner and counsel.

## D-090 — P11 foundation engineering specifics: the Flutter consumer app · Implementation decision (P11 foundation, 2026-10-05) — implements D-002, D-019, D-071 and D-088 for the foundation; owner choices recorded: application ID `com.strading.app`, approved docs committed separately (2026-10-05); Q-064, Q-065 and Q-066 stay open
- **Toolchain:** Flutter 3.32.5 / Dart 3.8.1 (the SDK installed on the development machine, copied to a user-writable folder because its Program Files location is read-only; the copy is a local tool, not part of the repository).
- **Project:** `mobile/`, Dart package `strading`, Android only. Application ID and namespace **`com.strading.app`** (owner). `minSdk` 24 (C-6). Target SDK = the toolchain default until the release decision (Q-064). **Release builds carry no signing configuration** and are never signed with the debug key (D-089, Q-064). The launcher activity is the only exported component; no deep-link intent filters until D-6/Q-065.
- **Layers:** `lib/app` (bootstrap, error boundary, router, shell), `lib/core` (config, logging, network, security), `lib/design` (tokens, clay, components, value amounts); feature code later goes under `lib/features/<feature>` as UI → Riverpod notifier → repository → `ApiClient` → HTTPS (PDF §61).
- **Dependencies (kept small):** `flutter_riverpod` 3 (state and dependency wiring, no code generation), `go_router` 17 (routing), `http` 1 (networking), `flutter_secure_storage` 10 (Keystore-backed storage), `material_symbols_icons` (C-4); dev: `flutter_test`, `flutter_lints`. No analytics, crash-reporting, Firebase or Play SDK in the foundation.
- **Routing:** `StatefulShellRoute` with one back stack per tab (HOME · BUY · SELL · TEAM · MY); the Message Box above the shell; unknown locations go to Home. Bottom bar below 600 dp, navigation rail from 600 dp. Each tab root owns its `ClayScope`.
- **API client:** hand-written typed repositories on one thin `ApiClient` (no generated client: the generators add heavy dependencies for a contract the app uses piece by piece). `ApiPaths` lists only the paths in use, and a contract test checks each exists in `backend/openapi/api-v1.json`. The client refuses any path outside `/v1/` or under `/v1/admin`.
- **Envelope and errors:** `{success, data|error, request_id}` parsed into `ApiResponse` or a typed `ApiFailure` (kind, code, safe message, request ID, `retry_after`, validation details, documented extras such as `max_allowed`). Unknown 4xx codes keep their code as a business failure.
- **Retries, timeouts, idempotency:** reads retry automatically twice on network failure or timeout; mutations never retry automatically. One `IdempotentAction` (a UUID v4 from a secure random source) per user action; every retry of that action re-sends the same `Idempotency-Key`; a final answer closes it. Request timeout 20 s, connect timeout 15 s.
- **Configuration and environments:** no Gradle flavours yet; build-time values `STRADING_ENV` and `STRADING_API_BASE_URL` (`--dart-define-from-file=config/local.json`, no secrets). Environments local, test, dev, staging, prod. Validation fails closed: unknown environment, non-HTTPS (cleartext only to 10.0.2.2/127.0.0.1/localhost in local and test), credentials or queries in the URL, an admin host, or staging/production without certificate pins. An invalid build shows a configuration screen and makes no request.
- **Pinning:** Dart's HTTP stack does not read the Android network security config pin-set, so pinning is enforced in Dart: a pinned client trusts only bundled certificates (a primary and a backup). **No pins are shipped** (production domain in P12; Q-064). The release network security config forbids cleartext; the debug overlay allows cleartext only to the local emulator host.
- **Secure storage:** tokens only in `flutter_secure_storage` (AES-GCM, key wrapped in the Android Keystore; namespace `strading_session`; values wiped if the key becomes unusable). `SessionCleanup` clears tokens and purges every `ProtectedContentCache` (implemented with Owned Things). Backups and device transfer are disabled.
- **Integrity:** an `IntegrityProvider` abstraction. Local, test and dev use the backend's existing development stub (`stub-pass`), which the backend refuses elsewhere; staging and production have **no provider** and send no token, so the backend fails closed. No production attestation is implemented (Q-064, Q-066 open).
- **Screen protection:** one platform channel `com.strading.app/platform_security`: `setSecure` (FLAG_SECURE, reference-counted by `SecureScreen` so overlapping protected screens never switch it off early) and `copySensitive` (the clip marked sensitive on Android 13+).
- **Logging:** debug console only, every line redacted (tokens, phones, account numbers, UTRs, e-mails); headers and bodies never logged; release builds log nothing. No analytics.
- **Error boundary:** `runZonedGuarded`, `FlutterError.onError` and `PlatformDispatcher.onError` log redacted errors; a broken widget shows a calm generic message, never a stack trace.
- **Design system (D-088):** palette, type, spacing, radius, depth and motion tokens as frozen; `ClaySurface` is the only widget that draws depth and reports, in debug and test builds, clay inside clay, an inset well inside an inset well, and a fourth elevated surface in one `ClayScope`. Value components enforce the separation: `MoneyAmount` (extra-large only for an amount to pay), `CreditAmount` (Charcoal Violet, always the credit glyph and a label), `CapacityIndicator` (flat dashed boundary, ceiling glyph, exact wording "Remaining selling capacity"), `SignedAmount` (neutral). Inter is bundled, subset to Latin, punctuation, the rupee and minus signs, with every OpenType feature kept; its OFL licence is registered. The custom glyphs are functional placeholders until the brand stage (C-5).
- **Tests:** unit and widget tests for tokens, contrast (every text pair at least 4.5:1, outlines at least 3:1), typography, clay rules, component states, accessibility guidelines (tap targets, labels, contrast), 200 % text scaling, reduced motion, value separation, routing, the API client (envelope, error mapping, headers, idempotency, retries, timeouts, connectivity, log redaction), configuration, integrity, secure storage, screen protection, plus contract guards (paths in the OpenAPI contract, no admin code, no forbidden value wording, no keystore or debug-key release signing, the manifest baseline). No golden tests yet.
- **Not in the foundation:** feature screens, FCM, deep links, the certificate pins, production integrity, release signing, a CI job for the mobile app (recommended next), an APK of any kind.

## D-091 — B6: the per-IP limit on `/v1/auth/refresh` · Implementation decision (P11 authentication, 2026-10-06) — implements the approved B6 (D-046) on the owner's go-ahead (2026-10-06); no other auth behaviour changes
- **Bucket:** `auth.refresh.ip` on the shared application limiter (Redis in every deployed environment; the in-process limiter only in local/test runs without Redis). The identity is the client address (`request.client.host`, "unknown" when absent; trusted proxy headers are P12), hashed before it becomes a key.
- **Limit:** `STRADING_AUTH_REFRESH_LIMIT_PER_IP` (default **300**, range 1–100,000) per `STRADING_AUTH_REFRESH_WINDOW_SECONDS` (default **60**, range 1–3,600) fixed window. With 10-minute access tokens that is about 3,000 devices refreshing behind one carrier-grade NAT address; the short window means a shared address that does hit the limit waits at most a minute. Engineering defaults, not business values; Cloud Armor edge rules stay in P12 (D-028).
- **Order:** a route dependency that runs before the session integrity check (B5) and before any token lookup. Over the limit the answer is `429 RATE_LIMITED` in the standard envelope with `retry_after_seconds` and `Retry-After`, nothing else; the presented refresh token is not read, rotated or revoked, so the client keeps its session and retries after the given time. Under the limit, rotation, reuse detection, revocation, integrity handling and logout are unchanged.
- **Outage:** Redis unreachable gives `503 SERVICE_UNAVAILABLE` (fail closed, D-045), as for the other sign-in buckets.
- **Tests:** below, at and over the threshold; the 429 envelope and its headers; no bucket, address or token in the answer; the window reset; independent addresses; a limited request leaves the token and session untouched; rotation and reuse detection unchanged under the limit; one shared Redis bucket across two API instances with hashed keys; fail closed without Redis; the settings defaults and bounds.

## D-092 — P11 consumer authentication: client specifics and the local Firebase Auth emulator · Implementation decision (P11 authentication, 2026-10-06) — owner choices recorded (2026-10-06): B6 built first (D-091); the local Firebase Auth emulator for local/test/dev, no real Firebase project or credentials in this phase (P12). Supersedes D-090's "no Firebase SDK" for the auth flow only. D-1, D-3, D-4, D-5, D-6, C-8, Q-001, Q-063, Q-064, Q-065 and Q-066 stay open
- **Phone verification:** `firebase_core` + `firebase_auth` behind a `PhoneVerifier` interface. Only `FirebaseEmulatorSetup.connect` creates the Firebase provider, only when the build names an emulator (`STRADING_FIREBASE_AUTH_EMULATOR`, `config/local.json`: `10.0.2.2:9099`), and only in local/test/dev: `AppConfig` refuses an emulator address in staging/production or on a non-local host. The Firebase app uses the offline `demo-strading` project shared with the backend and the emulator container (placeholder options, not credentials; no `google-services.json`, no Google Services plugin). App verification is disabled only on this emulator path. Staging/production have no provider (`UnavailablePhoneVerifier`): sign-in fails closed until the real project (P12). The Firebase session is signed out right after the ID token is read; the backend owns the session (D-005).
- **Android:** `firebase_core` 3.13.1 and `firebase_auth` 5.5.4, pinned exactly because newer Firebase Android SDKs are built with Kotlin 2.3 and this Flutter 3.32 toolchain uses Kotlin 2.1. The Firebase Auth SDK's exported `GenericIdpActivity` and `RecaptchaActivity` (OAuth and reCAPTCHA browser redirects) and the Google Sign-In `RevocationBoundService` are removed from the merged manifest (`tools:node="remove"`), so the launcher stays the only exported app component; real phone verification in P12 revisits the reCAPTCHA fallback together with Q-064.
- **Flow (UI_SPEC §2, screen spec §1.2–§1.4):** phone (+91 fixed, 10 digits; a pasted "+91…" is accepted; only the last four digits are ever shown) → `POST /v1/auth/start` (integrity) → code sent → 6-digit code → Firebase ID token → `POST /v1/auth/verify` with `client {installation_id, platform, app_version}` → signed in, or the username step (D-043 format checked as typed; availability from the server) → `POST /v1/auth/register`. The installation ID is a random UUID in secure storage (not a device ID). The nonce, code session and sign-up ticket stay in memory only. Resend waits 30 seconds (an engineering default) and fetches a fresh nonce.
- **No referral confirmation is sent:** the app has no referral context until App Links exist (D-6, Q-065), so the referral card is not shown and `register` never carries `referral_confirmation`.
- **Terms gate (D-1 open):** after sign-in a non-empty `terms_required` opens "Before you continue" with the documents and versions from the server, each "Not accepted"; "Accept and continue" stays disabled because no document text can be shown; `POST /v1/consents` is never called; "Not now" continues with marketplace features blocked by the server's capabilities (§0A). No document text or behaviour-rules summary is written by the app.
- **Session:** tokens only in the Keystore-backed `TokenStore`. The app is signed in only after the backend issued tokens and returned the account; a stored token alone never counts. Splash: refresh → `GET /v1/me`. One refresh at a time (concurrent callers share it, so a refresh token is never presented twice). An authenticated request answered `401 UNAUTHENTICATED` triggers one refresh and one resend; a second 401 ends the session. A refresh is never retried automatically (rotation plus reuse detection make a blind retry unsafe). `UNAUTHENTICATED`/`SESSION_REVOKED` on refresh and `SESSION_REVOKED` on any request end the session: tokens and protected caches are cleared first (`SessionCleanup`, now running every step even if one fails), then sign-in shows "Please sign in again". Network failure, timeout, `RATE_LIMITED` (B6) or `SERVICE_UNAVAILABLE` on the startup check leave the app signed out with the tokens kept and a retry screen (offline, rate limited with the remaining minutes, or generic). `INTEGRITY_CHECK_FAILED` opens "This device can't be verified" and clears the device. Sign out calls `POST /v1/auth/logout` and always clears locally, even offline.
- **Session replaced:** the API returns the same `SESSION_REVOKED` for a replaced session as for any other ended session, so the app shows the generic session-ended state; the "You signed in on another device" screen waits for Q-067.
- **Restricted accounts (state spec §3):** FROZEN, BLOCKED and SUSPENDED see the account status interstitial once per session (status pill, what still works and what is paused, "Continue"); never "banned" or "permanent". "Ask for help" (`POST /v1/behaviour/help-request`) and the reason category (`/v1/behaviour/summary`) come with the MY phase.
- **Integrity:** the existing abstraction only: the `stub-pass` stub in local/test/dev on start, verify, register and refresh; staging/production send no token and the backend refuses (Q-064, Q-066 unchanged). Step-up is not used by any authentication screen; the StepUpSheet comes with the first action that needs it.
- **Routing:** the session state decides the screen (splash, sign-in, session unavailable, integrity, terms gate, restricted, then the tabs); a route guard redirects every other location. MY carries a "Sign out" button until the MY phase.
- **Design (D-088):** wordmark, inset fields, one elevated primary action in a sticky bar, flat headlines, soft-tile illustrations (offline, restricted, error, protected) and neutral snackbars; new shared components `StWordmark`, `StFullScreenState`, `StSpotIllustration`, `StStickyActionBar`, `showStSnackbar`; 48 dp targets, live-region errors, 200 % text, reduced motion (no transition).
- **Tests:** unit and widget tests with a scripted API (flow states, errors, rate limits, refresh, single-flight refresh, session end, sign out, storage, logging, routing, accessibility guidelines, text scaling); configuration and contract guards (emulator only in local/test/dev, no production Firebase configuration, `useAuthEmulator` only in the emulator setup); and `test_e2e/`: the app's controllers, repository, session manager and API client over real HTTP against the local API (PostgreSQL, Redis) and the Firebase Auth emulator's REST API, run with `docker compose up --build -d`. The Firebase plugin itself runs only on a device, which needs a debug APK; none was built in this phase.

## D-093 — P11 authentication: physical-device verification (debug only) · Implementation decision (P11, 2026-10-07) — owner-authorized debug APK on a USB phone; no release build, AAB, keystore, Play App Signing or production Firebase
- **Device and setup:** Motorola Edge 60 Stylus, Android 16 (API 36). A debug APK only (`flutter build apk --debug --dart-define-from-file=config/local-device.json`), signed with the SDK's standard debug key. The phone reaches the local API and the Firebase Auth emulator through `adb reverse tcp:8000` and `tcp:9099` over USB; nothing is exposed on the local network and the compose ports stay bound to 127.0.0.1. `config/local-device.json` is local-environment only (`127.0.0.1:8000`, emulator `127.0.0.1:9099`); staging and production still refuse any emulator address.
- **Verified on the device:** splash; phone entry with +91; invalid number; code step with masked number, resend timer, Change number; wrong code; expired code (login nonce older than 10 minutes → generic message, no session); new phone → username (format checked as typed) → registration; existing phone → direct sign-in; terms gate (server documents, nothing acceptable, "Not now"); restricted account (FROZEN interstitial once); session restore after a cold start; sign out (server logout, device cleared); session ended (a newer sign-in elsewhere → "Please sign in again"); offline start (offline state, tokens kept, "Try again" resumes); rate limited (server 429 → minutes countdown, action disabled); 200 % text and no animations; keyboard and sticky action bar; the TalkBack tree and 48 dp targets. The Firebase plugin initialized the demo app, used the emulator, completed phone sign-in, and the backend verified its ID token; the Firebase session was signed out immediately.
- **Defects found and fixed:** (1) the Android launch window was the template's white screen → Cyprus launch window, light only, empty splash icon until the brand stage (C-5); (2) the "+91" prefix was hidden until the field had focus → always visible; (3) a field error did not draw the True Pink outline → error outline focused or not; (4) the Firebase plugin rewrites `127.0.0.1` to `10.0.2.2` (only valid on the Android emulator) → `automaticHostMapping: false`, the configured host is used as is; (5) `StButton` stretched to its parent's height (the Sign out button filled the screen) → `heightFactor: 1`; (6) button-like components hid their tap action from TalkBack (`excludeSemantics` without `onTap`) → every one declares its semantic tap; (7) the invisible OTP input was dropped from the accessibility tree by `Opacity(0)` → `alwaysIncludeSemantics`, one labelled "Verification code" field; (8) after "Resend code" the old digits stayed in the code field with Verify enabled → each new code starts an empty field; (9) TalkBack read the splash as "STrading, checking your session, STrading" → one announcement. Each has a regression test.
- **Toolchain warnings (no change):** `flutter_secure_storage` 10.3.4 compiles against SDK 36 while the Flutter 3.32 app default is 35, and the plugins declare NDK 27.0.12077973 while Flutter's default is 26.3. None of the plugins builds native code; the debug APK builds, installs and runs on API 36, and AAR metadata checks pass, so both warnings are harmless for debug builds. The SDK/NDK levels are revisited with the release decision (Q-064). The first APK build let the Android tooling install CMake 3.22.1 automatically.
- **Plugin log noted, not a defect:** on each start `flutter_secure_storage` probes the deprecated EncryptedSharedPreferences store for legacy data, fails to decrypt (none exists) and logs a caught SecurityException before using its default ciphers; tokens are read correctly and nothing is reset.
- **Logs:** a scan of the whole device log after sign-in, registration, refresh and sign out found no access, refresh or Firebase ID token, no "Bearer", nonce, sign-up ticket, OTP code, integrity stub, phone number or admin reference. The authentication screens are not `FLAG_SECURE` screens (UI_SPEC: viewer, payment instruction and evidence only), so screenshots are possible there by design.
- **Environment notes:** this 8 GB development machine stalls Docker under heavy load (Gradle builds, scans); Redis timeouts then make the API answer 503 (fail closed), and the app correctly stays signed out. Device steps were re-run on an idle machine; none was skipped. The real-emulator backend test's readiness window was raised from 120 s to 300 s after a cold start of the emulator container measured 126 s here (32 s warm).

## D-094 — P11 HOME and BUY: client specifics and the D-4/D-5 boundaries · Implementation decision (P11, 2026-10-07) — owner go-ahead for HOME, BUY discovery, product detail, reviews, product report and the Buy confirmation entry (2026-10-07); checkout, payment evidence, orders, SELL, TEAM, MY, Owned Things, Message Box and Customer Care stay behind their own gates. D-1, D-3, D-4, C-8, D-5, D-6, Q-001, Q-063, Q-064, Q-065, Q-066 and Q-067 stay open
- **HOME (screen spec §3):** the identity block (username, UID with copy on long-press, `•••1234`, one 48 dp focus target) from the session's account and `GET /v1/me` on refresh; the **Total Purchase Rewards** card from `GET /v1/rewards/summary` (`total.purchase_rewards`; L1, never elevated, credit glyph, "Platform credit, not cash"); the sections **Bought** (`GET /v1/orders?role=BUYER`), **Sold** (`role=SELLER`) and **Listed** (`GET /v1/listings/my`), each with cursor paging, its own empty state ("No purchases yet — explore BUY", UI_SPEC §4), error with Retry and offline state. Rows show the server's title, amount (money), date (IST) and status pill (state spec §4.1, §5). No HOME request reads capacity, the Balance Record or `resale-preview`, and no capacity, wallet or balance wording appears (tested). A restricted account still sees its history and rewards (state spec §3); buying is blocked on BUY.
- **Waiting on contract fields (D-4, not invented):** the **licence pill and the resale-eligibility badge on Bought rows** (`OrderSummaryOut` has no licence or product reference, `OwnedItemOut` has no price, and no key joins them without guessing); the **settlement status on Sold rows**; and the **active-order strip**: its component (`StActiveOrderStrip`) and source seam (`ActiveOrderSource`) exist, but the only source reports no order until the order summary carries `next_action` and `lock_expires_at`. The app never derives them from the order status.
- **BUY discovery (screen spec §4.1):** the three bands the server serves in `price_bands` (single select, tapping the selected band clears it, no "All" chip, no search bar, no other filters, D-049/D-052); sort Newest, Price low to high, Price high to low; the server filters and sorts; pull-to-refresh, infinite scroll, skeleton after 300 ms, empty ("No products in this range"), error with Retry, offline, and a restricted or terms banner with every Buy disabled. Cards show the preview or the product-type tile, title, type, licence indicator, price (money) and the server's reward label as a credit chip; no seller identity. "Buy" on a card opens the detail with the confirmation sheet, so the sheet always reflects the server's current availability.
- **Product detail (screen spec §4.2):** `GET /v1/listings/{id}`: preview (1:1 photos, 16:10 otherwise, labelled "Preview"), title, type and version, price, the licence rights the listing returns (licence type, resale rights, transferability: the licence type's rights, not D-4's per-item `resale_eligible`), the Purchase Reward with the server's disclaimer verbatim, description, file type and size, the reviews summary and first reviews, "Report this product" and the sticky "Buy now". Pages or duration are not in `FileInfoOut` and are not shown. `NOT_FOUND` is "This item isn't available"; the seller's own listing (`ListingOut`) shows "You can't buy your own listing" and no report action; restricted and terms-not-accepted accounts see the reason (with "Review terms", which reopens the terms gate).
- **Reviews (screen spec §4.3):** `GET /v1/products/{id}/reviews` with the server's average, count, masked names and cursor paging. Posting a review belongs to a completed purchase in MY (screen spec §8.16) and waits for the MY gate.
- **Report (screen spec §4.4):** the thirteen contract categories, a required reason (at most 2,000 characters) and `listing_id`; success shows "Report received — we'll review it." and the server's note that a report does not mean the product is illegal. The server decides duplicates (a repeated report returns the same open report; a concurrent duplicate or one's own product answers 409 with its safe message, shown as is); `429` shows the wait in minutes; `TERMS_NOT_ACCEPTED`, `ACCOUNT_RESTRICTED`, `NOT_FOUND` and server failures have calm texts with no internals. No idempotency key (not a money, entitlement or evidence mutation). **Optional attachments are not built:** they need the app's upload pipeline, which arrives with the first upload gate.
- **Buy confirmation (screen spec §4.5) up to the checkout boundary:** product, price (money), the Purchase Reward as platform credit with a `schedule` icon and "Pending until verified", "Platform credit, not cash", the disclaimer and the licence. "Lock order" goes through `CheckoutGate`, whose only implementation stops there with "Checkout isn't available in this version of the app yet. No order was created and nothing was reserved." There is no `POST /v1/orders`, no idempotency key, no payment-route choice (D-5) and no payment instruction or evidence (tested; a contract guard refuses order creation in `lib/`). The licence terms version is not in the listing detail, and the terms checkbox depends on D-1.
- **Previews:** the short-lived signed URL is fetched with the app's own HTTP client (the same pinning policy as the API), only when the build allows the URL (HTTPS, or cleartext to a local host in local/test), only an image with a declared size up to 8 MiB, kept in memory for at most two minutes and never logged. Otherwise the product-type tile is shown. Pinning the production storage host belongs with the release pin set (Q-064, P12); until then a preview fails closed to the tile.
- **Session and offline:** every HOME/BUY provider is scoped to the signed-in account's public ID and rebuilt empty when the session ends or the account changes; an ended session during browsing returns to sign-in with "Please sign in again" through the existing session manager. Offline shows the banner and the offline state on HOME and BUY, and the screen refreshes once when the connection returns.
- **Defects found and fixed in the design system (each with a regression test):** (1) interactive `Semantics` without `container` merged into neighbouring nodes, so an error block read as one button holding the heading, message and Retry; every interactive component is now its own node; (2) segmented-tab targets were 40 dp, now 48 dp; (3) a non-expanded `StButton` in a stretched column drew at the top-left of its row while its semantics spanned the row, so a tap in the middle missed it ("Not now", the sheet's "Cancel"); it is now centred; (4) the UID long-press target was 20 dp, now part of the 48 dp identity block; (5) the preview loader read the response stream in a way that never completed under the test clock; it now reads the body like the API client.
- **Interpretations:** status pills keep their state-spec family on every screen (HOME shows "Awaiting checks" and "Awaiting seller evidence" in the warning family). New microcopy (empty states, block reasons, the checkout boundary text, report error texts) joins the C-15 copy-review list. Local HOME/BUY verification data was seeded with a scratchpad script that mirrors the backend's own integration fixtures (local database only, not committed).

## D-095 — P11 HOME and BUY: physical-device verification (debug only) and two owner instructions · Implementation decision (P11, 2026-10-11) — owner-authorized debug APK on the Android 16 phone (USB, then wireless debugging, both with `adb reverse`); no release build, AAB, keystore, Play App Signing or production Firebase. Supersedes the D-094 report confirmation wording; D-1, D-3, D-4, C-8, D-5, D-6, Q-001, Q-063, Q-064, Q-065, Q-066 and Q-067 stay open
- **Owner instruction 1 (2026-10-11):** after a successful product report the app shows only "Report received — we'll review it."; the line that a report does not mean the product is illegal is no longer shown (UI_SPEC §9 and screen spec §4.4 updated). The API's `ReportOut.message` is unchanged and simply not displayed.
- **Owner instruction 2 (2026-10-11):** a seller's own listing stays visible in BUY discovery, and the seller can never buy it. Already enforced, verified on the device: the detail opens the owner view with "Buy now" disabled and "You can't buy your own listing" (also when "Buy" is tapped on the card, which cannot know the owner because cards carry no seller identity, §42); the server answers `LISTING_UNAVAILABLE` to `POST /v1/orders` on one's own listing, and the database never lets a seller hold their own listing. A brief change hiding own listings from discovery was reverted at the owner's direction; the backend is unchanged in this gate.
- **Verified on the device:** HOME (identity block matching the database, Total Purchase Rewards as platform credit, Bought/Sold/Listed with real rows and empty states, UID copy, offline and recovery, restricted account), BUY (server bands and sort, photo/video/PDF/eBook/audio/course cards, previews, terms and restricted banners, offline), product detail (all server fields, no seller, no invented resale or settlement data, the own-listing view), reviews (summary, full list of five, back), report (categories, terms-not-accepted 403 message, success, a repeated report returning the same open report — one row in the database), Buy confirmation (price as money, reward as pending platform credit, "Platform credit, not cash"; "Lock order" stops at the boundary — no order row, listing still PUBLISHED, no `POST /v1/orders`), session ended elsewhere (back to sign-in), 200 % text, reduced motion, landscape, and the accessibility tree (labels, reading order, 48 dp targets) through uiautomator dumps. The active-order strip stayed hidden for an order awaiting the seller, as D-4 requires.
- **Device findings and fixes (each with a regression test):** F1 an empty-state line sat on the parent node and was read before its heading — now its own node; F3 the product overflow had no accessible label — now a labelled "More options" floating button; F4 bottom sheets opened under the tab bar — now on the root navigator; F5 at large text a banner action and the detail's reason row squeezed the message into one word per line — the action now moves below. F0 (test infrastructure): the two end-to-end files must run one at a time (`flutter test test_e2e --concurrency=1`), because the sign-in suite's B6 test exhausts the shared per-IP refresh limit. F2 (local infrastructure, not a defect): previews appeared late on the first run right after a Gradle build; retests showed them within 3 s.
- **Accepted as designed:** at 200 % text the UID in the header is ellipsized on one line; TalkBack reads it in full and long-press copies it.

## D-096 — P11 SELL CORE: client specifics, API-driven flow order and the D-3/D-4/D-5 boundaries · Implementation decision (P11, 2026-10-12) — owner go-ahead for the SELL landing, listing wizard, My listings with edit and cancel, and seller payment destinations (2026-10-11); checkout, buyer payment instructions and evidence, orders, the seller active-order view and its evidence, "payment not received", TEAM, MY, Owned Things, Message Box and Customer Care stay behind their own gates. No backend contract or migration changed. D-1, D-3, D-4, C-8, D-5, D-6, Q-001, Q-063, Q-064, Q-065, Q-066 and Q-067 stay open
- **Sell hub (screen spec §6.1):** "Start a new listing" (disabled with the reason when `can_create` is off, the account is restricted or terms are missing, with "Review terms"), My listings, My products, Payment destinations (the server's count and any unavailable) and "How selling works". The ActiveOrders group is **not built**: seller orders that need action need `next_action` and the seller deadline in the order summary (D-3, D-4) and belong to the Orders gate. No capacity, wallet or balance appears on the hub.
- **Wizard order follows the API (screen spec §6.2, "Step n of 11"):** 1 product type (all twelve contract types; which may upload is the server's policy, D-4) · 2 name · **3 description and tags** · **4 upload** · 5 rights declaration · 6 licence and rights evidence (licensed resale only) · 7 submit for moderation · 8 licence and price · 9 payment destination · 10 preview · 11 publish. Description and tags come before the upload because the product is created with them (`POST /v1/products`; the contract has **no product update endpoint**) and an upload needs an existing product. Steps 8–11 continue from **My products** once moderation approves the product, because `POST /v1/listings` and `resale-preview` answer `RIGHTS_NOT_VERIFIED` until the product is `APPROVED` with accepted rights (D-049 item 6). My products (`GET /v1/me/products`) is therefore a hub row: drafts continue, submitted products show their moderation state, approved ones open "Create listing".
- **Upload (state spec §6):** the system document picker (Storage Access Framework, no storage permission; a narrow `com.strading.app/files` channel copies the file into the app-private cache, deleted after the upload or before the next pick) → `POST /v1/uploads` (or `/payment-destinations/qr-uploads` with the integrity token) → the signed PUT with exactly the ticket's headers through the app's own HTTP client, with progress, cancel and a retry on the same ticket while valid → `POST …/versions` (or rights evidence) → the card shows "Checking file" until the server reports READY, REJECTED (reason in plain words, no scanner internals) or FAILED, polling the product every 3 s for 2 minutes, then "Check again". The signed URL is never logged or shown and is used only when the build allows it (like previews). The picker filter and the hint ("JPG, PNG, WebP, SVG, PDF, MP4 or MKV (H.264 + AAC) and MP3"; D-067) are conveniences; the server decides.
- **Rights (§6):** the two radio choices with the server's declaration texts verbatim and their version; licensed resale adds the original rights holder, source licence ID, licence name, resale permission, transferability, optional expiry and evidence uploads (the seven contract types), with the "not sufficient" warning (YouTube, Google Images, Telegram, personal-use licences, pirated content). A changed declaration text (409) reloads the text. The claims are evidence metadata only.
- **Licence and price:** the seller offers one of the two V1 platform licence types of the contract, `PERSONAL_NO_RESALE` ("Personal use") or `PERSONAL_RESALE` ("Personal use, resellable") (API_CONTRACT `POST /v1/listings`, D-051). There is **no licence-type catalogue endpoint**, so these two codes are client constants and the server checks that they are offered; the licence cannot change after the draft is created. The price field (whole rupees, sent as integer paise) asks `POST /v1/listings/resale-preview` on entry and 500 ms after typing and shows the flat capacity helper "Maximum price you can set: ₹X" with "Explain the rule" (the server's `explanation`); over or under the limit shows "Price exceeds your maximum of ₹X" / "The minimum price is ₹101" from the server values. "Continue" creates the DRAFT (or changes a draft's price), so the preview shows the server's own price text. Under the configured `ITEM_BOUND` model an ORIGINAL listing's limit is ₹0 until the legal gate opens (D-051), and the app shows exactly that.
- **Payment destination (step 9) and preview:** the saved destinations as selectable cards; several may be offered (the buyer picks the route per order, D-062). Multiple-choice cards show selection by outline and check and stay subtle, so they never exceed the elevated budget. `PUT /v1/listings/{id}/payment-destinations`. The listing response does not say which destinations a listing offers, so the listing detail's "Payment destinations" replaces the choice (missing field). The preview shows the server's title, type, licence and price with a "Preview" pill; the Purchase Reward is not part of the seller's listing response and is not shown.
- **Publish and My listings (screen spec §6.3, §6.4):** publish answers PUBLISHED or PENDING_CONTROLS ("Awaiting checks", not visible to buyers). My listings shows the title, price, listing type, date and the state-spec pill. The detail offers only what the server accepts in that state (publish a draft; edit the display title and description, and the price only while a draft; payment destinations; cancel with a destructive confirmation) and re-reads the listing after every change; a conflict refreshes and says "This changed while you were here." Settlement, payment verification, `next_action` and lock deadlines are never shown or derived.
- **Payment destinations (screen spec §6.5, state spec §8):** the list with the route icon, the server's masked identifier, Active / Unavailable ("Paused for new orders"), Reactivate (unavailable only) and Remove (confirmation); Add (Bank: beneficiary name, the account number twice, IFSC; UPI: UPI ID; QR: PNG/JPEG up to 4 MiB plus an optional UPI ID). Typing aids mirror the server's formats; the server validates. Saving, removing and reactivating need step-up and the integrity token. `DESTINATION_IN_USE` is shown from the server because the list does not say which destinations an open order uses (missing field). At the server's maximum "Add destination" is disabled ("You can save up to 5"). Sensitive fields switch off keyboard suggestions and learning; the form is held in memory only and is screenshot-protected (`FLAG_SECURE`, the D-019 rationale applied to payout details).
- **Step-up (state spec §2, screen spec §6.9):** a `STEP_UP_REQUIRED` answer opens "Confirm it's you". The app knows only the last four digits, so the user types the number (refused locally when it does not end in those digits); a fresh Firebase code is confirmed, `POST /v1/auth/step-up` records it, and the action is retried once with the **same idempotency key** (a failed request never consumes a key on the server). Every product, listing and destination mutation carries one key per user action, reused on network retries.
- **Resale listings** (`listing_type = RESALE` from an owned licence) are **not offered**: their entry point is Home › Bought / Owned Things with `resale_eligible` (D-4) in later gates. The repository and the limit call support a RESALE subject only for an existing listing.
- **Physical-device verification (Android 16 phone, wireless debugging with `adb reverse`, debug APK only):** Sell hub; payment destinations (bank with the account number twice — a mismatch is caught locally with no request; step-up refused locally for a number not ending in the account's digits, then a fresh code; the bank row masked `Account •••• 7890 · HDFC0001234`; UPI masked `as***@okaxis` reusing the valid step-up; a QR image through the system picker and the signed upload, "Checking file" then Active once the media pipeline accepted it; cancelling the step-up left a destination untouched, then removal after step-up; the add form is screenshot-protected); a seeded draft listing (local data, moderation has no consumer endpoint): destinations saved (the database shows the bank first, the QR second), publish refused by the server with "Price exceeds your maximum of ₹0" (`ITEM_BOUND`), the display title edited, cancellation confirmed (CANCELLED, no actions left); the listing part for an approved product (server maximum ₹0 shown, the create refused with the inline error); a new product through steps 1–7 with a real upload ("Ready" from the server), the original-creation declaration and submission (`PENDING_MODERATION` with one moderation case); 200 % text, landscape (navigation rail) and offline with recovery. The restricted-account state is covered by the automated tests (the shared interstitial was verified on the device in D-095).
- **Device findings and fixes (each with a regression test):** S1 paragraphs, section headings, the capacity line and field helpers merged into neighbouring accessibility nodes (one node read the heading, the price, its error and the maximum) — `StTextField` and `CapacityIndicator` are now their own containers and SELL paragraphs and headings are separate nodes; S2 a publish error stayed on the listing detail after a later successful edit — any successful change clears it; S3 the wizard's "Back" did not fill its half of the bottom bar — it now matches "Continue"; S4 the wizard's bottom bar sat behind the keyboard — it is lifted above it, and "Next" on the name field continues. Not a defect: the very first code request after a cold start waited on the Firebase emulator and succeeded on a relaunch (local infrastructure, like D-095 F2); a slow local stack (memory pressure from the media pipeline) once made a token refresh exceed the client timeout, so the next refresh was a reuse and the session ended as designed.
- **Local environment (not code):** the local database still carried a P4-era `uploads.rules` (version 39, with archives) that the current validator refuses, so every upload grant failed closed (503); the D-067 V1 allowlist from migration 0008 was published locally as version 40 through `publish_policy_version`. The local media-processor image predated D-067 and was rebuilt.

## D-097 — Automatic approval of new products when the automatic checks pass; resale stays without moderation · Owner decision (2026-10-12, during the P11 SELL CORE gate) — not built yet: a separate backend step after SELL CORE needs its own engineering specifics and tests. Amends the pre-publication review of new products (P4 `PRE_PUBLICATION_REVIEW` cases decided by SUPER_ADMIN, D-080); D-049 item 6 is confirmed unchanged
- **New products (`ORIGINAL_CREATION`):** after submit, the server approves the product automatically when the automatic checks pass: the current file version is `READY` (type, malware and codec checks), the rights declaration of the current policy version is recorded, and no duplicate or stolen-content signal is found. Anything flagged goes to SUPER_ADMIN review as today. The platform licence type the seller chooses on the listing applies to every buyer's licence.
- **Resale of an owned item:** stays without a second moderation when the server's licence allows resale and transfer (D-049 item 6); a licence that does not permit resale is refused (`RESALE_NOT_PERMITTED`). The app's "Sell this item" entry arrives with Owned Things once `resale_eligible` exists (D-4).
- **Open for the engineering step:** which match signals count as "flagged", how `LICENSED_RESALE` declarations with evidence are treated (they stay with SUPER_ADMIN unless the owner decides otherwise), and the audit record of an automatic decision.

## D-098 — P11 TEAM + MY CORE: client specifics and the boundaries of the gate · Implementation decision (P11, 2026-10-12) — owner go-ahead for TEAM, MY core, referrals, rewards and commission histories, behaviour, milestones, the Balance Record, purchase and sales histories, sessions, privacy, account settings, Terms and Privacy Policy access and the review composer (2026-10-12). Owned Things and the viewers, the licence certificate, Message Box, Customer Care, refunds, checkout, Orders and the D-097 backend step stay behind their own gates. No backend contract or migration changed. D-1, D-3, D-4, C-8, D-5, D-6, Q-001, Q-063, Q-064, Q-065, Q-066 and Q-067 stay open
- **TEAM (screen spec §7):** `GET /v1/team` (code, share link, dashboard) plus the paged `level-a`, `level-b` and `commission-history` and `GET /v1/referral/milestones`. The code copies; with a `share_link` the action copies the link ("Copy invite link"), because the app has no share-sheet mechanism and none is added in this gate; while it is null (no referral domain, D-6) the action reads "Share link not available yet". A `BLOCKED` code shows "Paused" and can be neither copied nor shared. Level A shows the username, joined date, eligible purchases and the caller's own commission; Level B shows only the masked username and the server's total under "Commission: ₹0 from Level B" (the contract's Level B item has no other field). "Commission pending" appears only when the server reports a non-zero pending amount (commission is credited at completion, D-080 item 5). The milestones link shows the first box the server has not marked claimed.
- **MY (screen spec §8.1–§8.3, §8.8–§8.13, §8.16, §8.17):** header (username, UID with copy, `•••1234`); the rewards panel with Total Reward Earned Today and Total Reward and both components from `GET /v1/rewards/summary`; the behaviour meter (the server's points and display; the restricted colour only when the server says restricted); the promotional bonus line from `GET /v1/rewards/history` with the server state (usable: the server text; locked; no longer usable); the three milestone boxes with a claim that carries an `Idempotency-Key` (one per tap, reused on a retry); Records (Balance Record, Purchases, Sales, Reward history, Commission history), Account (Security & sessions, Privacy, Account settings), Legal (Terms, Privacy Policy) and Log out with a confirmation through the existing session manager. A restricted account sees a banner; history, rewards and commission stay available.
- **Behaviour (§8.2):** history rows (the server's description, date, change with its sign in neutral ink, before → after, order ID), a Rules tab with the server's `rules_text` and version, and while restricted the reasons in plain words with "Ask for help" (`POST /v1/behaviour/help-request`) when an open case has not been asked about, else "Help requested. STrading support will look at your case." Nothing promises an outcome.
- **Balance Record (§8.8, D-084):** Income and Expense with exactly the documented chips; flat rows (no card, no total) with the server's description, signed amount in neutral ink, IST time with seconds, and "Remaining selling capacity: ₹…" only while `remaining_shown`; the server footer. An answer for another tab or chip, or an unknown category, is a protocol failure.
- **Purchases and Sales (§8.9):** the server's title, amount, date and status pill. The order screens are the Orders gate, so rows do not open; settlement status, deadlines and `next_action` are not in the list (D-3, D-4) and are never derived.
- **Review composer (§8.16):** offered on a purchase whose server status is `COMPLETED`; the product ID is read from `GET /v1/orders/{id}` (read only), then `POST /v1/products/{id}/reviews` with an `Idempotency-Key`. The order list has **no review-eligibility field**, so a refunded or already-reviewed purchase still offers the composer until the server answers ("You have already reviewed this product.", "A refunded purchase cannot be reviewed."); the entry hides after a successful post in that visit. Waiting on a contract field (for example `review_eligible` or `reviewed`).
- **Sessions (§8.11):** platform, app version, created and last seen, "This device" on the current one; other sessions sign out with `DELETE /v1/auth/sessions/{id}` after a confirmation (an already-ended one answers 404 and the list is re-read); this device logs out through the normal log-out. An ended session follows the existing session states; no replacement reason is inferred (Q-067).
- **Privacy, Account settings, Terms and Privacy Policy (§8.12, §8.13):** privacy facts from the app's own permissions (INTERNET only; system pickers; no SMS reading); the username read only ("Your username can't be changed", D-043), UID and the last four digits, with no deletion row (Q-022) and no control that saves nothing. The document texts have no endpoint (D-1), so the pages say "This document can't be opened in the app yet" and name a version only when the server lists it in `terms_required`.
- **Not in this gate:** the Library group (Owned Things, viewers, certificate), Customer Care with its floating button, refunds, Message Box. MY offline therefore shows the offline state (the Owned Things exception of D-071 arrives with that gate).
- **Shared code:** `ActionKey` moved from the SELL widgets to `core/network/idempotency.dart` (re-exported, no behaviour change); a clay surface now leaves the elevated budget when it leaves the tree (switching a selected chip and segment briefly counted four, found by the Balance Record test); `StStatCard` is its own accessibility node; new components `StAvatarTile`, `StBehaviourMeter`, `StMilestoneBox`, `StStarRatingInput` and the "team" and "ledger" empty-state motifs. The MY placeholder's foundation-era "Sign out" button was replaced by Log out.
- **Physical-device verification (Android 16 phone, wireless debugging with `adb reverse`, debug APK only):** TEAM (code and copy, share unavailable, stat cards, milestones link into MY, Level A and Level B with local test referrals, the dashboard, commission history empty state), MY (header, rewards panel, behaviour meter, bonus line, milestone boxes, every Records/Account/Legal page, Balance Record tabs and chips with the empty state, purchases and sales), the review composer (rating required, a real post accepted, a repeat refused with the server's message), sessions, log out with its confirmation, 200 % text, landscape with the navigation rail, offline and recovery. The restricted state was verified by the automated tests only. Settings were restored afterwards.
- **Device findings and fixes (each with a regression test):** T1 the referral code and the share caption merged into the card's accessibility node; T2 the referral dashboard rows were centred instead of spanning the card; T3 the three milestone labels merged into one node over all boxes; T4 inline errors (review, claim, sessions, help) merged into the sheet or card title; T5 the server's platform `ANDROID` was shown in capitals (now "Android"); T6 the rules version merged into the rules card.
- **Local environment (not code):** two stub orders from the HOME/BUY device seed pointed at no listing row, so `GET /v1/orders/{id}` answered 500 locally (shown safely as "Something went wrong"); a cancelled listing row was added locally for each. Two local test accounts were linked as referrals for the device check.

## D-099 — Owned Things delivery, offline viewing, the server copy's lifecycle and persistent sign-in · Owner decision with implementation specifics (P11 G1, 2026-10-13) — owner go-ahead for Owned Things, the secure viewers and the licence certificate (G1). **Supersedes D-071's "no offline viewing in V1"** and D-071's per-open online authorization for content already on the device; **supersedes D-042's 30-day refresh lifetime**. D-019, D-065 (no device binding), D-072 and D-074 stay in force otherwise. D-1, D-3, D-4, C-8, D-5, D-6, Q-001, Q-063, Q-064, Q-065, Q-066, Q-067 and D-097 stay open
- **Owner policy (2026-10-13):**
  - *Seller upload unchanged:* the seller's file goes to the existing private server storage with the existing P4 validation, ClamAV, SHA-256, fingerprints and moderation.
  - *Buyer delivery:* the buyer receives the file once through an authenticated content session (bound to user and backend session, D-071/D-074). The app checks every file's length and the **server-recorded SHA-256**, stores it encrypted in app-private, no-backup storage and **confirms receipt only after the encrypted copy is committed**. Confirmation is idempotent, audited and safe to retry.
  - *Offline:* items already on the device open offline, including video and audio playback with seeking, decrypted in memory only; no plaintext file is ever written. Owned Things titles and types stay visible offline. The licence certificate stays **online only and is never cached**.
  - *PDF:* text selection and copy are allowed; hyperlinks are intercepted (internal destinations only, nothing leaves the app). This replaces P11_UI_DECISIONS' "no text selection in the PDF viewer".
  - *Server copy lifecycle:* the original is **kept until all sales are done** (one file backs every sale of an ORIGINAL listing), and an undelivered purchase keeps it **until delivered, with no timeout**. It is never deleted before every owed delivery is confirmed.
  - *Resale unchanged:* the backend refuses resale except under a resellable licence (D-049, D-051); no buyer resale action is built here.
  - *Persistent sign-in:* no timed logout. Refresh tokens have no fixed lifetime; the app refreshes silently online and, when the server is unreachable at start, opens a restricted offline library for the last confirmed account. Logout, per-session revoke, reuse detection, Play Integrity and server-side checks stay effective.
- **Contract (consumer API):**
  - `ViewerPolicyOut`: `offline_viewing_allowed` is the constant `true` and `online_authorization_required` the constant `false`; screenshots, screen recording, download, share, export and open-with stay the constant `false`.
  - `ContentFileOut.sha256` (the server's recorded hash) and `OwnedItemOut.delivery_status` (`PENDING` | `DELIVERED`).
  - `POST /v1/owned-items/{license_id}/delivery-receipt` with `{session_id, files: [{index, sha256}]}`: needs the caller's own item and a content session issued for it to the same user and backend session; every file must be listed with the matching hash (`409 _NOT_MATCHING` otherwise, recorded as `DELIVERY_REJECTED`; `409 _NO_DELIVERY` without a session). A repeat answers the delivered item and changes nothing; `DELIVERY_CONFIRMED` is recorded once.
  - After confirmation `open-session` and the content route refuse the item (`409 CONFLICT_STATE`, "This item is already on your device."), recorded as `REDELIVERY_DENIED`. A second delivery (reinstall, new phone) is **Q-068**.
  - `TokensOut.refresh_token_expires_in` is `null` when no lifetime is configured.
- **Database (migration `0015_device_delivery_sessions`):** `core.refresh_tokens.expires_at` becomes nullable (the check allows NULL); `core.owned_item_deliveries` (append-only; one row per owned item and file; the APP role inserts); `core.product_file_retention_events` (append-only `DELETED` | `DELETE_FAILED` with the attempt number; the ADMIN role inserts; a trigger refuses events for previews and anything after `DELETED`); three new access events. `product_files` stays append-only and unchanged: whether the server copy exists is derived from the retention events.
- **Retention pass (order-jobs worker):** under an advisory lock, an ORIGINAL file is deleted only when its product is `REMOVED`, no listing of that version is open (draft, pending controls, published, locked, frozen), no order is open, every active owned item of that version has confirmed the file, and no active licence of that version allows resale. Each outcome writes a retention event and an audit record; a storage failure is retried on later passes. No product reaches `REMOVED` in code today (no seller-retire or staff-removal flow exists, **Q-069**), so in practice nothing is deleted yet. The pass runs only with a configured deletion store (the local GCS emulator); no bulk deletion of existing cloud objects was run, and cloud storage identity arrives in P12.
- **Sessions:** `STRADING_REFRESH_TOKEN_TTL_DAYS` defaults to unset (no expiry); a configured value is still enforced from each rotation. Rotation, reuse detection (family revoke), logout, per-session revoke and one active session (D-076) are unchanged. **Offline limitation:** a revocation or licence change made while the phone is offline takes effect when it reconnects (sync-access purges a copy whose licence is no longer active; the next server answer ends a revoked session).
- **Android:** an AndroidKeyStore AES-256-GCM key (`strading.media.kek.v1`, never exported) seals the per-item manifest and the offline library record; each item has its own random data key. Media are stored as authenticated chunks (256 KiB, 12-byte nonce, 16-byte tag; the associated data binds account, licence, file index, chunk index and count, length and chunk size), so a swapped, truncated or foreign chunk fails. Files live under `noBackupFilesDir` (no backup, no media scanner); a write goes to a `.part` file and becomes visible only at commit. Video and audio play through media3 ExoPlayer 1.8.0 with a custom data source that decrypts chunks in memory into a Flutter texture: no network source, casting, picture-in-picture, media session or background playback, and playback pauses when the app leaves the foreground. Every viewer keeps `FLAG_SECURE`. Logout and a session end purge the store and the account snapshot.
- **Flutter:** Owned Things under MY (`/my/owned`, `/my/owned/:licenceId`) and the offline library at start (`/offline-library`); the photo, SVG (flutter_svg 2.2.3) and PDF (pdfrx 2.1.5, in-memory data, text selection, link handler, no download or print) viewers and the player; the certificate is fetched through its short-lived grant and shown in memory.
- **Supply chain:** pdfrx downloads the prebuilt PDFium (`bblanchon/pdfium-binaries`, chromium/7202) at CMake time without a checksum. The four Android archives were checked against the publisher's `pdfium-sha256sum.txt` for that release, and the app's Gradle build fails unless every merged `libpdfium.so` matches the library inside those archives.

## D-100 — P11 G2 Customer Care and its floating button: client specifics · Implementation decision (P11, 2026-10-20) — owner go-ahead for G2, Customer Care and the popup/floating-button UI (2026-10-20). Uses the P9 contract unchanged (D-078, D-079); no backend file, contract or migration changed. Message Box (G3), refunds (§8.15), Orders and D-097 stay behind their own gates. D-1, D-3, D-4, C-8, D-5, D-6, Q-001, Q-063, Q-064, Q-065, Q-066, Q-067, Q-068 and Q-069 stay open
- **Entry (C-9, screen spec §8.1 item 7):** the L2 Cyprus extended floating button "Customer Care" (Tiffany `support_agent` icon) at the bottom right of MY. It collapses to a circle while MY scrolls down and extends again when it scrolls up or reaches the top (instant under reduced motion); the accessibility label "Customer Care" stays in both forms; the target is at least 48 dp and the button grows with large text. MY's list ends with room for it, so it never covers the last row (Log out). It is hidden offline (MY offline shows only Owned Things). It stays while the account is restricted.
- **Routes:** `/my/support` (the ticket list, in the My tab) and two full-screen flows above the shell, `/my/support/new` and `/my/support/ticket/:ticketId`; Android back follows the stack, and a created ticket replaces the form, so Back from the new thread returns to the list.
- **Ticket list (`GET /v1/support/tickets`):** subject, category, "Updated …" and the state spec §9 status pill (Open, In progress, Waiting for you, Resolved, Closed); primary "New ticket"; skeleton, empty ("No tickets yet"), error with Retry, offline, paging. Priority is parsed but never shown.
- **New ticket (`POST /v1/support/tickets`):** the ten categories as select cards, **Subject** and Message, up to five attachments and "Send". The contract's `TicketIn` requires `subject` (1–120 characters), which screen spec §8.14 does not list; the form therefore shows a Subject field rather than deriving one. `related_order_id` is not offered (a link from an order belongs to the Orders gate). Validation is local first (category, subject, message); nothing is sent until they are given.
- **Attachments (D-078):** the existing signed-upload workflow (`UploadFlow`, `POST /v1/support/attachment-uploads`, then the PUT), the V1 allowlist, at most five, and each type's own limit applied after the picker (images/SVG 8 MiB, PDF 15 MiB, MP4/MKV 50 MiB, MP3 100 MiB; the server re-checks everything). Before sending, a card says "Uploaded. It is checked after you send." because the server binds and scans a file only when the message is sent; Send waits until every file arrived and refuses while one failed or was refused ("Wait for the files to finish uploading, or remove the ones that didn't upload."). In the thread a sent file shows only its type, size and server status (Checking file, Ready, or the rejection in plain words), never a link or a download.
- **Thread (`GET /v1/support/tickets/{id}`, `POST …/messages`):** the user's messages on the right (flat Cyprus tint), Customer Care's on the left (flat Sand Light, `support_agent` tile, "Customer Care" signature), "Edited" with the time, each bubble one accessibility node; the composer (attach, message, send) is pinned at the bottom and lifted above the keyboard; pull to refresh and refresh on reconnect. A closed ticket shows "This ticket is closed. Open a new ticket if you need more help." with "New ticket" and no composer.
- **No false success:** the thread opens and "Ticket sent to Customer Care" appears only after the server answered `201` with the created ticket; a message appears only from the server's answer. A failure keeps the draft and shows the documented server message or the generic wording (offline, rate limit with minutes, service unavailable). Every send carries an `Idempotency-Key`, re-sent on a retry and replaced after a final answer.
- **Popups:** the only popup is the existing confirmation dialog: leaving a new ticket or a thread with an unsent draft (close, Back or Android back) asks "Discard this ticket?" / "Discard your message?" ("What you wrote isn't sent."; Discard / Keep editing), as the SELL wizard does; an empty draft just closes.
- **Not in this gate:** the Message Box and its notification that reopens a thread (G3, C-8), refund cases (§8.15), a ticket started from an order (Orders gate), push.
- **Verification:** automated (widget, contract and design tests). The physical-device check is deferred by the owner to the combined G1–G3 device check.

## D-101 — P11 G3 Message Box: client specifics, and the C-8 section filter still to be specified · Implementation decision (P11, 2026-10-20) — *(its open C-8 part is resolved by D-102: one list in V1, no section filter; direct ticket replies leave the Message Box)* — owner go-ahead for G3, the Message Box, inbox and notification navigation (2026-10-20). Uses the P9 contract unchanged (`GET /v1/notifications`, `POST /v1/notifications/{id}/read`); no backend file, contract or migration changed. **G3 is not complete: the section tabs wait for the C-8 section-filter contract (owner decision below).** Push/FCM (D-10), Orders, refunds and D-097 stay behind their own gates; D-1, D-3, D-4, D-5, D-6, Q-001, Q-063, Q-064, Q-065, Q-066, Q-067, Q-068 and Q-069 stay open
- **Button (screen spec §2.1, design system §10.1):** the existing L1 floating icon button (`inbox`) at the top right of all five tab roots, with the Dark Gray / Tiffany badge showing the server's `unread_count` (capped "99+"); the label reads "Message Box, N unread" (TalkBack) and stays "Message Box" with no badge at zero or when the count could not be read (no guess).
- **Unread count:** always the server's: read when the account starts, when the app returns to the foreground (a binding observer), when the connection returns, with every inbox page and after a message was confirmed read. No timer, no polling, no optimistic decrement.
- **Inbox (`/messages`, full screen):** the server's messages newest first with cursor paging (deduplicated by `notification_id`, so a repeated item never appears twice): category icon tile, title (weight 600 unread, 500 read), two-line body, time, an 8 dp unread dot plus the word "Unread" for assistive technology (not colour alone), "Edited" for a revised alert; ALERT and ANNOUNCEMENT kinds as read-only cards. Skeleton, empty ("No messages"), error with Retry, offline and pull to refresh; an unknown category, kind or target type is a protocol failure shown as the error state.
- **Opening a message:** `POST /v1/notifications/{id}/read` runs with the navigation; the dot and the badge change only after the server confirmed it, and a failure leaves the message unread (it stays in the list either way). Destinations come only from the app's own table and only with an ID in its exact public-ID form: `TICKET` (`TKT-…`) opens the G2 Customer Care thread, `PRODUCT` (`PRD-…`) the seller's product, `LISTING` (`LST-…`) the seller's listing. `ORDER`, `REFUND`, `REPORT`, `CASE` and `REVIEW` have no screen yet (Orders and refunds gates), so those messages do not navigate; a malformed or URL-like ID never navigates; an inaccessible record shows the destination's own "This item isn't available" state.
- **Customer Care replies:** the producer exists (P9: a staff reply enqueues `support.reply_posted`; the order-jobs notification pass writes `SUPPORT_REPLY` with target `TICKET` and the ticket's public ID; covered by the backend test `test_support_replies_and_report_outcomes_reach_the_message_box`). The app opens the existing thread route; no second ticket view. An end-to-end run against the live local stack is part of the combined G1–G3 device check.
- **C-8 (open part):** D-088 approved the mapping (Orders ← ORDER, PAYMENT, REFUND; Reports ← REPORT; Support ← SUPPORT, BEHAVIOUR; Security ← SECURITY, ACCOUNT; All ← every category) **with backend filtering**, and left the filter contract "still to be specified" (contract additions need the owner's approval). The consumer API filters by one `category` only, so a section of several categories cannot be paged correctly without a new server parameter, and the app does not filter pages on the device or merge several paged lists. The section tabs are therefore **not built**; the inbox shows the full list. Owner decision needed: approve a server `section` filter (proposal: `GET /v1/notifications?section=ORDERS|REPORTS|SUPPORT|SECURITY`, mapped server side, `unread_count` staying the total for the badge), or amend C-8.
- **Removed:** the foundation's Message Box placeholder page (replaced by the inbox).
- **Verification:** automated (widget, contract tests). The physical-device check is deferred to the combined G1–G3 check.

## D-102 — C-8 amended for V1: one Message Box list; direct Customer Care replies stay in the ticket, with their own unread dot · Owner decision with implementation specifics (P11 G3, 2026-10-20) — **amends C-8 (D-088) for V1** and completes D-101 (its open C-8 part is resolved by this entry). Push/FCM (D-10), Orders, refunds and D-097 stay behind their own gates; D-1, D-3, D-4, D-5, D-6, Q-001, Q-063, Q-064, Q-065, Q-066, Q-067, Q-068 and Q-069 stay open
- **Owner rule (2026-10-20):**
  - V1 has **one Message Box**: a single chronological list, newest first. No section tabs (All · Orders · Reports · Support · Security), no section-filter endpoint, no merging of category lists. It shows every server notification: order and payment updates (success, failure, verification, pending), purchase and sale events, reward and referral messages, behaviour-point changes, report received/resolved, listing updates, account and security notices, targeted Admin/Super Admin alerts and announcements, and every other system notification of the contract. Category icons stay as row metadata; the user never filters.
  - **Exception:** a direct reply that Admin/Super Admin staff post inside the user's existing Customer Care ticket is **not** a Message Box row. It belongs to that ticket's conversation (G2), where the user reads it and answers with an explanation or evidence through the existing composer and attachment upload. System-generated alerts and broadcasts are not direct replies and stay in the Message Box.
  - Customer Care's floating button on MY shows a **red dot** (not a count, not a reward badge) while at least one direct reply is unread, from the server only.
- **Backend (consumer API, no migration):**
  - `GET /v1/notifications` neither lists nor counts notifications with template `SUPPORT_REPLY` (the only template a staff ticket reply produces, target `TICKET`). `unread_count` is therefore the **Message Box** unread count (its meaning changed with this decision; documented and tested). Other SUPPORT-category notifications (for example additional evidence required) stay in the list.
  - `GET /v1/support/replies/unread` → `{has_unread_replies}`: whether any staff reply in the caller's own tickets is unread (one indexed `EXISTS`-style query on the partial unread index).
  - `POST /v1/support/tickets/{ticket_id}/replies/read` → `{ticket_id, has_unread_replies}`: marks the staff replies of the caller's own ticket read and returns whether unread replies remain in other tickets. Another user's or an unknown ticket is `404` and changes nothing; repeating it changes nothing (idempotent, like `POST /v1/notifications/{id}/read`, so no `Idempotency-Key`). The general mark-read endpoint is unchanged.
- **App:**
  - The Message Box keeps D-101 (badge from `unread_count`, `99+`, "Message Box, N unread", read on open confirmed by the server, one list with cursor paging and deduplication, alert and announcement cards, all states, refresh on resume and reconnect, safe navigation). No section tabs are built.
  - Customer Care's dot comes from `GET /v1/support/replies/unread`, read when the account starts, on resume and on reconnect (no timer). The button keeps its label "Customer Care" and announces "New reply" as its value; the dot is the semantic error colour with a light ring for contrast on Cyprus. It stays hidden offline, kept while restricted, and still collapses on scroll.
  - Opening the Customer Care list clears nothing. After a thread that contains a Customer Care reply was fetched and shown, the app calls `POST …/replies/read` and sets the dot from the server's `has_unread_replies`; a failed thread load sends nothing and a failed acknowledgement changes nothing (the reply stays unread and is acknowledged after the next successful load).
- **Delivery:** in-app only. The dot and the badge update when the app next refreshes (start, foreground, reconnect, an inbox page, a thread acknowledgement); nothing is promised while the app is closed or offline.
- **Verification:** automated (backend integration and contract tests, Flutter widget and contract tests). The physical-device check is deferred to the combined G1–G3 check.

## D-103 — Combined G1–G3 device check: three defects fixed, the corrected build rechecked on the phone · Implementation decision (P11, 2026-10-21) — owner authorization for the three fixes (2026-10-21). No backend file, contract or migration changed. Admin replies as Customer Care (request recorded against D-083) and a green pencil "New ticket" button stay separate tasks; D-1, D-3, D-4, D-5, D-6, Q-001, Q-063, Q-064, Q-065, Q-066, Q-067, Q-068 and Q-069 stay open
- **Device check result (2026-10-20/21, debug APK on the Android 16 phone):** G2 Customer Care, G3 Message Box and the Customer Care unread dot, and the offline/reconnect/resume behaviour passed. G1 failed: opening Owned Things crashed the app every time; a framework error and a washed-out announcement card were also found. Full record: the untracked working note.
- **G1 crash:** a store method without a result returned Kotlin `Unit` through `com.strading.app/media_store`, which Flutter's `StandardMessageCodec` cannot encode (an exception on the main thread). The store channel now replies `null` for such methods (`channelReply` in `MediaChannels.kt`); method names, arguments and error codes are unchanged. Flutter tests could not see it (fake store); a JVM test encodes the replies with the real codec.
- **Framework error ("setState() or markNeedsBuild() called during build"):** Riverpod pauses a provider whose listeners are all gone or paused. A paused provider derived from the session is only marked stale when the session changes, and is recomputed inside the next widget build that watches it; if its value changed, it invalidates its dependants and Riverpod schedules a ProviderScope refresh during that build. The app root now keeps the session-derived account providers listened (`signedInAccountProvider`, `accountScopeProvider`, `ownedAccountProvider`, `ownedLibraryScopeProvider`), so they change when the session changes, outside any build.
- **Owned Things after the offline library:** the library was keyed on the account ID only, so returning online from the offline library (same account) kept showing the device record. It is now keyed on the account and the offline flag (`ownedLibraryScopeProvider`).
- **Announcement contrast:** the clay highlight is painted over the content with bands proportional to the surface height, so on the tall grouped Message Box card the top band washed out the first row. Each band is now at most 12 dp (`ClayBands`; unchanged for cards up to 200 dp). The announcement keeps its colours (title 13.8:1, body 5.9:1 on the Cyprus container, measured on the phone).
- **Verification:**
  - Source and automated: native media tests 10/10 (ChannelReplyTest 3, ChunkFormatTest 7), full Flutter suite 510/510, `flutter analyze` clean, formatting clean, secret scan clean.
  - Corrected debug APK built (incremental) and installed over the existing app with its data kept.
  - Rechecked on the phone with that build: Owned Things opened repeatedly without a crash or framework error; all four items delivered with server-confirmed receipts; photo, PDF, video and audio viewers and offline viewing (owner's hand test); certificate online only and never stored; the announcement legible (title 13.8:1, body 5.9:1 rendered); the G3 badge and the Customer Care dot unchanged.
- **Device checks still open after the recheck (none run with the corrected build unless listed above):**
  - Not run: G1 sign-out purge and refusal of another account's content; G2 oversized file, availability while restricted, the Edited marker on an edited staff reply, the attachment scan result (media profile off) and 200 % text/landscape; G3 the "99+" badge and a failed reply acknowledgement keeping the dot.
  - Blocked by missing genuine data: Message Box rows for ORDER, BEHAVIOUR, REPORT, LISTING, ACCOUNT, REFUND and system support notifications, and product/listing message navigation.
  - Inconclusive: Customer Care button collapse under injected (non-finger) swipes; an exact duplicate count across Message Box pages.

## D-104 — G1, G2 and G3 device gates closed by owner decision · Owner decision (P11, 2026-11-01). Does not complete P11 and does not start Phase 11A
- **Decision:** the owner stopped the 2026-11-01 device session and marked G1, G2 and G3 as done, from their own memory of earlier testing.
- **What this means for D-103:** its remaining checks are accepted by the owner and were not rerun. They must not be read as passed. D-103 stays as written, as history.
- **Verified on the phone on 2026-11-01, with the D-103 APK on the main profile:** the G1 sign-out purge, refusal of another account's content, delivery from real local orders, encrypted storage and `FLAG_SECURE`; the G2 oversized file (app and server), clean and rejected scans on the server, the "Ready" status, the composer above the keyboard and the discard prompt.
- **Accepted, not rerun:** G2 restricted account, Edited marker, rejected attachment shown on the phone, 200% text, landscape and finger scrolling of the button; G3 `99+`, failed read acknowledgement, BEHAVIOUR, LISTING, ACCOUNT and REFUND rows, product and listing navigation, and the exact duplicate count across pages.
- **Open finding for Q-068:** a normal log out removes delivered content from the device and the one-delivery rule (D-099) stops it being fetched again; the log-out dialog does not warn the buyer.
- **Record:** [the device report](testing/P11_G1_G2_G3_DEVICE_VERIFICATION_2026-11-01.md).

## D-105 — Phase 11A owner decisions · Owner decision (P11A go-ahead, 2026-11-01) — resolves Q-060; settles the seven contradictions of the P11A analysis where listed
1. **Git policy.** All remaining commits and GitHub pushes happen only after Phase 14. Local branches and isolated worktrees are allowed. The Git hook is not repaired during this work.
2. **Q-060, distribution:** a privately distributed, signed APK with its own application ID, source tree and signing identity. The owner controls the key. No production signing key or release credential is created during local development ([the process](phase-11a/P11A_DISTRIBUTION_AND_SIGNING.md)).
3. **Scope:** the full Super Admin functionality, in stages: authentication and session, then dashboard and queues, then actions, then configuration. Android screens follow the requirements and the Admin API, not a copy of every web page.
4. **Bootstrap and invitation acceptance stay on the web.** The app only signs in an identity that already exists.
5. **Backend addition approved:** the migration and Admin API changes for the Android session, reusing the P10 staff authentication and authorization.
6. **Device key:** a separate, non-exportable Android Keystore key, StrongBox preferred, with a documented fallback. Refresh needs proof of possession, verified by the server. A client-supplied device ID is never proof.
7. **Password change:** revokes the Super Admin app's own session and requires a fresh sign-in. The same policy applies to authenticator changes and recovery. *(This settles the plan-versus-code contradiction for the app. The web keeps its session after a password change: API_CONTRACT §12 is unchanged there.)*
8. **Recovery completion token:** short-lived, single-use, bound to one recovery, sealed by the Keystore during the flow and deleted after completion, expiry or cancellation. The phone is never the only way to recover: a lost phone must not lock the owner out permanently.
9. **App lock:** biometric, with the device credential as fallback. It is local protection only and replaces no server control.
10. **The authenticator stays on a separate device** from the app, and the app never weakens 2FA when it is unavailable.
11. **Deferred outside P11A:** a normal log out removes bought content from the buyer's device and the one-delivery rule stops it coming back. This is reviewed at the final whole-app verification after deployment. D-099, D-104 and Q-068 are unchanged.

## D-106 — Phase 11A engineering specifics: the Android Super Admin session and app · Implementation decision (P11A, 2026-11-01) — implements D-083 items 3 and 4 and D-105; refines D-087 items 6 and 9
1. **Separate project.** `super-admin-mobile/` is a Flutter app with application ID `com.strading.superadmin`, its own dependency graph, Gradle project, tests and CI workflow. It has no path dependency on `mobile/`, and `mobile/` knows nothing about it. Flutter was chosen over native Kotlin for one toolchain with the consumer app (D-002); Kotlin is limited to the Keystore, sealed storage and the app lock.
2. **Migration `0016_android_admin_sessions`.** `core.admin_devices` (the Keystore public key, its SHA-256 thumbprint, the reported security level, revocation; a revoked row never changes) and `core.admin_session_tokens` (one row per rotation: hashed access and refresh tokens, first use, rotation). `core.admin_sessions.device_id` is required for `ANDROID` and forbidden for `WEB`. An Android session's `token_hash` and `csrf_hash` are hashes of values never issued, so the web cookie can never reach it. New revoke reasons `REFRESH_REUSE` and `DEVICE_REVOKED`. New recovery status `EXPIRED`. The 12-hour CHECK of migration 0014 is unchanged, and the session guard keeps `absolute_expires_at` fixed, so a refresh can never extend a session.
3. **Sign-in.** The same D-082 flow as the web, ending at `POST /v1/admin/auth/android/login/complete`, which also needs a P-256 public key and a signature over the flow and that key. Only `SUPER_ADMIN` may finish it (D-083 item 4). A key previously revoked answers `409 ADMIN_DEVICE_REVOKED`; the app makes a new key and retries inside the same flow, and every factor still counts.
4. **Tokens.** An opaque 10-minute access token in the `X-Staff-Session` header and a single-use refresh token, both stored as SHA-256 hashes. **`Authorization` stays refused**, so D-087 item 9 and its tests are unchanged. A request carrying both the cookie and this header is refused. CSRF applies only to cookie sessions, because a header is never sent automatically. The 15-minute idle timeout is a web rule (D-083 item 3); the Android session has none.
5. **Refresh.** `POST /v1/admin/auth/android/refresh` needs the refresh token and an ECDSA P-256 signature from the registered key over the session, generation, token hash and a fresh nonce. The session and token rows are locked, so simultaneous refreshes cannot fork a session. A proof failure is refused and audited and rotates nothing.
6. **Reuse and lost responses.** A rotated refresh token presented again revokes the session (`REFRESH_REUSE`), with an audit entry and an alert. One exception covers a response lost on the network: within 60 seconds, if the replacement tokens were never used, the app may rotate again with a **new** nonce and signature. An identical replay is reuse. The private key cannot be copied, so the exception does not help a thief.
7. **Revocation.** Logout and sign-out-everywhere as on the web. A password change from the app ends the app's own session (D-105 item 7); a change on the web ends it as "every other session". `POST /v1/admin/auth/devices/{id}/revoke` (step-up) ends a device and its sessions, for a lost phone. Recovery revokes every session and every device key.
8. **Lockout fix (D-105 item 8).** A pending recovery whose completion window has closed now becomes `EXPIRED` when a new recovery is requested. Before this, a completion token lost with a phone left the request `PENDING` for ever and blocked every later recovery, with no way out. While a request is still within its window (at most 96 hours) a new one stays refused, and a signed-in session may cancel it. This was a defect in P10, found during P11A.
9. **Audit.** Android requests add `staff_client` (type, session, device) to every audit row's after-snapshot. New actions: `admin.device_registered`, `admin.device_revoked`, `admin.device_proof_failed`, `admin.refresh_reuse_detected`. Tokens, keys, OTPs and passwords never enter audit rows or logs.
10. **App security.** `FLAG_SECURE` is set before the first frame on every screen and never cleared. Refresh token sealed by a Keystore AES-GCM key in no-backup storage, access token in memory only. No backup, one exported component, no WebView, no logging. The app refuses a phone without a screen lock and locks after 1 minute away. Unlocking never reaches the server, so an ended session still needs a full sign-in. The server alone decides step-up.
11. **Screens.** A data-driven catalogue (`lib/features/catalog.dart`) and generic screens. `test/catalog_test.dart` proves against the OpenAPI contract that every operation is in the app, or is a sign-in route it calls from code, or is one of the web-only routes.
12. **Google.** Firebase verifies Google; the backend checks issuer, audience, expiry, the single Google account ID and the trusted-account match (D-087 item 3), on the real signature path outside local and test. Debug builds of the local environment use the Firebase emulator's test credential, which `kDebugMode` removes from release builds and which the backend's emulator verifier refuses outside local and test.
13. **Known limitations.** The reported Keystore level is a client statement: hardware attestation is not verified, so a modified app on a compromised phone is not detected by the server. Play Integrity is not used (private APK). Client-side checks are barriers, not proof. A device key is usable by the app without a fresh biometric. A refresh that loses its response and then waits over 60 seconds ends the session, and the owner signs in again.
14. **Deferred to P12:** IAP for a mobile client (no document says how a phone passes IAP; staging and production refuse the admin API until it is designed), the real Firebase Android app and OAuth client, certificate pins, trusted proxy headers. **To P13:** attestation review, penetration test. **Q-062** stays a production dependency; alerts are recorded and shown in the app today.

## D-107 — Phase 11A workspace redesign: client specifics · Implementation decision (P11A, 2026-11-01) — owner brief "Complete premium admin workspace redesign". Presentation, plus one backend fix (item 10); no migration; sign-in, the device key and sessions are unchanged. Plan and gaps: `docs/phase-11a/P11A_UI_ARCHITECTURE.md`

1. **One workspace.** A persistent sidebar (1100 dp and wider, collapsible), rail (700 to 1099 dp) or drawer (phones), with a nested navigator per workspace so a record returns to its list with filters intact. Sign-in lands on Dashboard. The groups and titles are the owner's hierarchy; Licences and Owned Things sit on a user, and private overrides under the user's balance and Record an Adjustment.
2. **Moderation stays a destination.** It is the product approval queue; Product Reports are complaints about published products, a different workflow and route.
3. **Reads do not open a step-up dialog by themselves.** A read that needs step-up shows why and offers Verify. Writes still ask once and retry with their key. Simultaneous callers share one dialog. Step-up stays enforced by the server.
4. **Balance change.** The profile value opens the D-084 private override, which is a signed delta. The app shows the server's effective total, a labelled preview, a confirmation, and then the server's own result. It never edits a figure locally.
5. **Amounts are typed in rupees** and parsed to whole paise without floating point. Forms take no raw JSON: refund reversals, alert values and configuration are structured.
6. **Idempotency.** A key is kept while the request is unchanged and replaced when the administrator changes it, so a retry cannot act twice and a correction is a new request.
7. **Eligibility** in the catalogue mirrors the server's state rules as a convenience only.
8. **Unreachable server.** A cold start that cannot reach the server shows that, keeps the sealed session and offers a retry, instead of looking like a sign-out.
9. **Brand.** Cyprus and Sand from D-088 in a flatter console style. Inter is bundled with this app; no code is shared with `mobile/`.
10. **Backend fix found by practical testing.** `GET /v1/admin/licenses/{id}` declared `licence_version` as text and `licence_hash` as required; it now declares an integer and a nullable hash, with a regression test. No migration. This is the redesign's only backend change, so the opening line's "no backend file" holds for presentation only.
11. **Alerts** always offer an optional message, because the server accepts a note on every template.

## D-108 — Official app icon and the light opening screen · Owner decision (pre-Phase-12 acceptance brief, 2026-11-01) — resolves C-5; supersedes the launcher and splash lines of D-088 §2 and screen spec §1.1
1. **Icon.** The owner's `app_icon.png` (`docs/reference/little_ui_example/`, never committed) is the official mark for the customer app and the Super Admin app. No separate Super Admin brand was documented, so both use it. The artwork is not redrawn: generated assets only remove the black outside the rounded tile. The adaptive icon places the whole tile on a matching cream layer, at 80 dp of the 108 dp canvas, so the mark stays inside the safe zone. There is no monochrome layer, because none was supplied.
2. **Opening screen.** Sand background, the logo, in both the native launch window and the Flutter screen, at the same size and place so the hand-over does not jump. This replaces the flat Cyprus background and the empty icon, which the owner saw on the phone as a plain colour.
3. **Motion.** The customer app raises a soft shadow under the logo once, and fades into the first real screen. Both are skipped when the phone reduces motion. No artificial delay: the session check decides when the screen ends.
4. **Slow start.** A slim progress bar after 1 second and "Taking longer than usual" after 6 seconds. The existing timeouts end the wait, and the existing failure screens handle the result.
5. **Colours.** No palette change. The logo's own colours stay inside the logo, and True Pink stays semantic only.

## D-109 — Consent texts, the terms gate and what a locked listing says · Owner decisions (2026-11-01) — resolves D-1; amends screen spec §1.6 and §1.7
1. **Texts.** The owner supplied the Terms & Conditions and the Privacy Policy. They are stored word for word as the append-only policy `legal.documents` (migration `0017_legal_documents`) and served by `GET /v1/legal-documents/{document_type}`. Their bracketed contact details stay until the owner supplies them; a new text is a new version.
2. **Who is gated stays a policy.** The migration does not publish `consent.requirements`. Which documents gate which capability is still published at runtime, and the app fails closed until then (D-031). Production must publish it with version `2026-11-01`, or the Super Admin configuration must, before launch.
3. **The gate.** Each document is read to the end, then "Accept & Continue" records acceptance of the exact version shown. **"Not now" is removed:** no one passes the gate without accepting. Consequences the owner accepted by asking for this: an account that refuses cannot use the app; a required document whose text is missing locks everyone out, so `consent.requirements` must only name documents that `legal.documents` holds.
4. **A locked listing.** Buying locks it on the server, in one transaction, for one buyer (D-049, already built). It leaves BUY at once. A stale page or a lost race answers `ORDER_ALREADY_LOCKED`, "Order already locked." A cancelled, expired or rejected order releases it (D-055, D-056). A sale ends it for good.

## D-110 — The buyer chooses the payment method first · Owner decision (2026-11-02) — resolves D-5, in favour of D-062; supersedes UI_SPEC §6's route tabs
1. **Sequence.** Buy now shows only the methods the server currently offers for that listing (Bank Transfer, UPI ID, Scan QR Code), from `payment_routes`. The buyer chooses one and presses **Continue to payment**, and `POST /v1/orders` carries the listing and route only.
2. **The server chooses the destination.** It takes the first healthy destination of that route in the listing's order, locks the listing and freezes the instruction. A destination ID is never accepted from a client.
3. **No swapping.** If the route has gone, no order is created, and the app refreshes the choices so the buyer decides again.
4. **After creation** the screen shows the frozen instruction only. There are no route tabs, and a later edit of the seller's destinations never changes a running order.
5. **Additive contract (D-3, D-4).** `OrderOut` gains `review_case_id`, `seller_evidence_deadline` and `settlement_status`; `OrderSummaryOut` gains `next_action`, `lock_expires_at`, `seller_evidence_deadline` and `settlement_status`. The deadline is the server's clock plus the versioned freeze time. No migration.
6. **Amount typed, never pre-filled.** The evidence form asks for the amount actually paid or received, because that statement is what the server compares (D-060, D-080). The customer app holds no matching logic.

**Conflicts recorded, not silently resolved:**
- **Case assignment.** The owner's brief of 2026-11-02 mentions assigning cases to FINANCE or ADMIN, and SUPPORT_AGENT rights. D-080 item 1 made SUPER_ADMIN the only active role and removed those roles and the assign endpoint, and the same brief forbids inventing staff endpoints. SUPER_ADMIN keeps deciding every case. Assignment is not built, pending the owner.
- **Transaction date.** The same brief says the date must not block, citing D-058. D-080 reversed D-058 on this point, and D-081 and the matcher compare it, so a date before the order or in the future holds the order for help. It never rejects and never completes. The code is unchanged, pending the owner.

## D-111 — The seller types no amount · Owner decision (2026-11-02) — amends D-060's evidence list and control 2 and 4 inputs for the seller
1. The seller's evidence form asks for the UTR and the screenshot only. The buyer's "Amount paid" stays.
2. **The seller's amount is what OCR read with confidence** from the seller's screenshot. It is used in the same D-060 controls; submitted rows are not rewritten. `seller-payment-evidence` accepts `amount_paise` as optional, and the buyer's route still requires it. Migration `0018_seller_amount_from_ocr`.
3. **No confident reading means no completion:** the order is held in `VERIFYING` with `REQUEST_HELP` (D-068). It is never approved on a guess and never rejected.
4. **What the owner gives up:** the seller's separate typed statement. The buyer's typed amount is now checked against two screenshots rather than against a second person's statement, so OCR quality matters more. OCR is still not proof of payment.

## D-112 — A shortfall under one rupee is allowed · Owner decision (2026-11-02) — narrows D-066 and D-080 item 7 for this margin only
1. A payment app may take a small charge, so an amount may be **up to 99 paise below** the expected amount: ₹499.34 or ₹499.91 on a ₹500 order passes, and ₹499.00 does not. The value is `amount_tolerance_paise` in the versioned policy `verification.matching`, version added by migration `0018`.
2. It applies to the amount comparisons only (buyer and seller against the order, against each other, and typed against OCR). Overpayment has no allowance.
3. **Everything else must still pass exactly:** UTR, date, time, route, uniqueness, reuse, account standing and every fraud and integrity control.
4. The order completes for its full amount: the settlement, reward and capacity are unchanged, and the difference is not recorded as a debt or a refund.

## D-113 — The two screenshots' times must agree · Owner decision (2026-11-02) — extends D-080 item 4
The owner requires the date, the time and the UTR to match. The date was compared; the time was only checked against the order. The buyer's and seller's screenshot times must now agree within `time_tolerance_minutes` (5, in `verification.matching`, migration `0019_time_tolerance`), because a credit can show a minute or two after the payment. A difference above it holds the order. A screenshot that shows no time is not a failure (D-080 item 4). The transaction date stays a holding check, as D-080 reversed D-058.

## D-114 — Reading real screenshots: several OCR passes vote on the amount · Implementation decision (2026-11-02), from the owner's 10 real screenshots
1. **Why.** Tesseract's English model has no rupee sign. On real apps it returned `~ < % = ¥ £ $` or a leading digit (₹40 as 740, ₹1,720 as 21,720), and dropped very large text. Hindi data did not help. A clear UTR was also lost when a copy icon or "Copy" followed it, and `26 Oct '26` was not read as a date.
2. **Amount.** Three rescaled passes run beside the main one and vote. A symbol in front counts double. Plain digits count only when taller than the page's text. Adverts, banners, balances, dates, IDs and the bottom of the screen do not vote. Two passes must agree, and there is **no limit on the amount**.
3. **A leading digit that may be a misread rupee sign** keeps both readings (`amount_alternative_paise`, migration `0020_ocr_amount_alternative`), and the order's amount decides.
4. **Limits.** A misreading can hold an order. It cannot make a smaller payment pass for a bigger order, because an alternative only ever removes a digit. It can make a larger payment pass for a smaller order that matches the alternative, so a rare overpayment may complete unnoticed; the buyer can ask for help. OCR stays a signal, not proof of payment.

## D-115 — An overpayment is never a success · Owner decision (2026-11-02) — supersedes D-114 items 3 and 4
The owner rules that an overpayment is not a success. D-114 let the order's amount choose between two readings of one number, so a real ₹2,129 could pass for a ₹129 order. That is removed.
1. **The order amount never chooses a reading.** `settle_amount` and `amount_alternative_paise` are gone (migration `0021_drop_ocr_alternative`).
2. **The screen decides.** When a leading digit may be a misread rupee sign, the backend looks at that character's pixels: two bars across the top and a thin leg below is a rupee sign. If the sign takes the place of a digit, the shorter amount was on screen. If the sign stands before every digit that was read, or the first character is a digit, the full number was on screen.
3. **A comma rules the question out.** A sign read as a digit joins the first group, so "2,129" is never read as ₹129.
4. **No answer from the pixels leaves the amount unread,** and the order holds. Staff see it only under the usual rules.
5. **Automatic completion needs a paid amount of the order amount or up to 99 paise below it (D-112), never above.** One paisa above fails. An overpayment seen by both parties still opens review with the seller-side settlement frozen (D-080 item 6). No money, capacity or completion follows automatically.
6. **What was measured.** 0 of 3,120 digits in 26 fonts were taken for a rupee sign. The sign was missed only in one font, which means a hold. Of 400 generated screenshots, 387 read right, 13 held, none wrong, and no wrong order amount passed. The owner's 10 real screenshots read 10 of 10 for amount, UTR, date and time, each checked by eye. Ten screenshots is a small sample, none was a real buyer and seller pair, and OCR stays a signal, not proof of payment.

## D-116 — "Sell this item" and the HOME licence and settlement lines · Implementation decision (2026-11-02), owner instruction "complete the P11 properly" — closes the D-4 fields for resale
The pre-Phase-12 audit found that a buyer had no way to resell: the backend supported a RESALE listing, and UI_SPEC §7 required "Sell this item", but nothing in the app opened it.
1. **`GET /v1/licenses` and `GET /v1/licenses/{id}`** add `resale_eligible` and `active_listing_id`. Eligibility uses one rule, `licences/rules.py`, which the listing gate also uses, so the button and the listing cannot disagree. An open moderation case or an open listing on the licence makes it false. The account state and capacity stay enforced when the listing is priced and created.
2. **`GET /v1/orders`** adds `license_id`, `licence_type_code` and `resale_eligible` on a buyer's completed row. Sellers receive none of these.
3. **Owned Things item:** "Sell this item" appears only when the server says `resale_eligible`. A licence already listed shows "Listed for sale" and "View listing". A licence that allows resale but is closed now shows "This item can't be resold right now".
4. **The listing wizard** takes a licence. The licence type is shown, not chosen, because the buyer receives the seller's type. A resale has no moderation step (D-049 item 6). The preview shows the product-type picture, since a buyer may not read the seller's product record.
5. **HOME:** Bought rows show the licence and "Resale eligible". Sold rows show the settlement status. The button itself stays in Owned Things.
6. **Not built:** the other D-4 items, which are the Owned Things last sync time, the allowed product types, a listing's current destinations, a "destination in use" flag, a licence-type catalogue and a review-eligibility field. None blocks a purchase, a sale or a resale.

## D-117 — The P1 to P11A connection sweep · Implementation decision (2026-11-02), owner instruction "check everything from P1 to P11A if anything unresolved remains"
A scripted sweep compared every layer: API contract against OpenAPI, each API operation against its clients, policy keys, feature flags, outbox events, error codes, tables, workers, unfinished markers, open questions, plan carry-overs, decisions recorded as unbuilt, and the UI_SPEC wording against the app and the server.
1. **Fixed, Message Box.** Messages about an order or a refund opened nothing, because the links were never added once those screens existed (D-101). They now open the order or the refund, for an ID in its exact public form only.
2. **Fixed, reports.** A product report could not carry evidence, although the API accepts up to five files (D-094). It now uses the Customer Care upload and limits.
3. **Fixed, "Ask for help".** The after-evidence Note told a buyer to ask for help, but only a held order had a way to do it. A waiting order now opens a Customer Care ticket linked to that order (`related_order_id`).
4. **Fixed, admin web.** The web panel could not open payment evidence files, so a reviewer on the web decided without seeing a screenshot. It also had no false-UTR incidents, penalties, refund obligations, phone block or rerun of verification; the Android Super Admin app had them. All are now on the web, with the same operations and the same capability checks.
5. **Still Android only:** the delegation (`admins/{id}/capabilities`, nothing is delegable, D-083), the alert revision, the licence and product detail reads, the private-override action history, the Payments list, the reward-override and invitation revoke. None blocks an operation, because the Android app reaches all of them.
6. **Confirmed, not a gap:** the mandatory payment wording of PDF §62 and §63 comes from the server's `message`. Of 94 customer operations, 83 are used; the others are health checks, reads superseded by `/v1/team`, `/v1/balance-record` and the order detail, seller-only reads, and `POST /v1/auth/referral-preview`, which waits for the referral link (D-6).
7. **Unused table.** `core.promotion_eligibility` is written by nothing since D-075 moved the bonus into a database function. It stays: applied migrations are never edited.

## D-118 — Screenshots, speed rules, product approval and report blocks · Owner decisions (2026-11-02) — supersedes D-097, and the pre-publication review for ORIGINAL products; amends D-062, D-077 and D-078
1. **Payment screenshots.** A screenshot stays on the server for as long as its order is open, however long the seller takes. Once the order is `COMPLETED` or `CANCELLED`, the order-jobs worker deletes the file after 12 hours (`evidence.retention`, migration `0022_evidence_retention`) and records it in the append-only `core.evidence_retention_events`. Only the file goes: the UTR, amounts, OCR reading and hashes stay, so a reused UTR or screenshot is still caught. *Engineering defaults, not owner words:* a `REJECTED` order keeps its files, and an open refund case holds deletion until it closes. A dispute raised after the 12 hours has no screenshot to look at. Production needs delete permission on the evidence path for the worker (P12).
2. **The 5-minute rule is unchanged (D-113).** It compares the times printed on the two screenshots, never when they were submitted. The seller's deadline stays 12 h, then 48 h, then every 24 h (D-056).
3. **No speed rules.** Any user may buy or sell at any time. `RAPID_RESALE`, `ROLE_SWITCHING` and `RAPID_RELIST` are removed. The one limit stays: value that is stuck or blocked cannot be listed, because capacity exists only after a completed order, and a locked bonus does not count. The anti-collusion signals (same device, shared destination, A↔B, circular trades, repeated pairs) are not speed rules and stay.
4. **No approval for an ORIGINAL product (supersedes D-097).** Submit approves it when the file checks passed and the declaration is recorded. The consumer role still cannot approve anything: it calls `core.approve_original_product` (migration `0023_approve_original_product`), which re-checks the conditions. Nobody reviews it first. The P8 listing checks still run. The cost, accepted by the owner: stolen or banned content stays visible until someone reports it (PDF §34 pre-publication review no longer applies to ORIGINAL). **A LICENSED_RESALE product still waits for SUPER_ADMIN**, because a licence document is only evidence until the backend accepts it (PDF §6, the rights gate). A resale of a bought item never needed review (D-049 item 6).
5. **The warning.** The listing wizard states what is banned before the price.
6. **A report can block a product.** Closing a report as upheld with "block" sets the product `FROZEN`, cancels its open listings, returns their reserved capacity, and sends each seller the reason (`LISTING_BLOCKED`). A listing locked for a buyer finishes; if it sells, the refund flow applies.
7. **Failed payments.** D-068 stays: a failed match is held, and a case opens when a party asks for help or staff open one. The amount-only exception stays. The case shows the order, product ID, amount, buyer and seller IDs, UTRs and screenshots.
8. **One device at a time** is the existing rule (D-076). No change. Q-067 (the wording shown on the older phone) stays open.
9. **No LLM layer now.** The owner asked whether one is needed. It is not, on current evidence: the amount, UTR, date and time read 10 of 10 on real screenshots, 0 of 400 generated ones gave a wrong amount, and an LLM cannot tell an edited screenshot from a real one. Revisit after a test on real buyer and seller pairs.


## D-119 — Late seller evidence, re-saved screenshots, screenshot holds, maintenance mode, Play Integrity · Owner command (2026-11-02, the pre-Phase-12 recovery task) — amends D-056, D-059, D-060, D-068 and D-118; partly resolves Q-063; records a recommendation for Q-064 and Q-066
Items 1 to 5 are the owner's words in the task. The details marked *engineering default* are where the owner asked for the safest default to be proposed; each can be changed.
1. **Late seller evidence (amends D-056 and D-059).** T0 is when the buyer's evidence is accepted. Before T+12 h the seller sends evidence as before. From T+12 h to T+16 h the backend refuses it and says when the late window opens. From T+16 h to T+64 h (48 hours) the seller can send late evidence. At T+64 h the window closes and staff resolve the order. The penalty steps are unchanged (12 h freeze and −2, 48 h −2, every further 24 h −2, floor 4); a step is skipped once late evidence is accepted, as before. Version 2 of `orders.seller_evidence_timeouts` (migration `0024_seller_late_window`) carries the window; the order view returns `seller_late_window` and the new next action `WAIT_FOR_LATE_WINDOW`.
2. **Late evidence always goes to SUPER_ADMIN (amends D-068).** Evidence sent after the deadline never completes by itself and nobody has to ask for help first: verification opens a payment-review case (`LATE_SELLER_EVIDENCE`) and moves the order to `UNDER_REVIEW`. The settlement stays frozen from the 12-hour step. When the window closes without evidence, one case opens (`SELLER_EVIDENCE_WINDOW_CLOSED`), the order stays where it is, and both parties get a notice. SUPER_ADMIN resolves with the existing decisions: verify with the amount received (finalization, step-up, idempotent, audited; D-059 still forbids completing without the seller's evidence), reject, request evidence or cancel. STrading never claims to hold money in a bank account: only its own settlement record is frozen.
3. **Re-saved screenshots are warnings (amends D-060).** Re-saving, recompression (`LOW_QUALITY_RECOMPRESSION`, `RE_ENCODED_FROM_JPEG`) and editor metadata (`EDITING_SOFTWARE_METADATA`) weigh 0 and are recorded with `kind: WARNING`; they never hold an order by themselves. Pasted or copied regions (`ELA_REGION_INCONSISTENT`, `CLONE_REGION`, `kind: EVIDENCE`) still hold it, and so do file, UTR and cross-order reuse. *Engineering reading:* "metadata changes alone" covers editor metadata. Accepted cost: below JPEG quality 50 error-level analysis cannot run, so an edit there is found only by the clone check, the reuse checks and the other party's evidence. Integrity analysis version 2.
4. **Screenshot holds (amends D-118).** A screenshot is also kept while a payment-review case or a Customer Care ticket about its order is open. The Super Admin order view shows `file_deleted` for each screenshot, the seller's clock and the late window.
5. **Maintenance mode (partly resolves Q-063).** The remote-config key `platform.maintenance` `{active, message}` (`PUBLIC_UI`; each change a version with who, when and why, and an audit entry). SUPER_ADMIN switches it with step-up, a reason and the message users will see (`GET`/`POST /v1/admin/maintenance`; Configuration in the admin web and the Super Admin app). The app reads `GET /v1/config/public` (no sign-in). *Engineering defaults:* while it is on, the consumer API refuses new business with `503 MAINTENANCE_MODE` (new orders, listings, products, uploads, payment destinations, reviews, milestone claims, sign-up and consents) and keeps open reads, sign-in and sign-out, an open order's evidence, cancellation and help request, review-case and refund evidence, Customer Care, reports, Message Box read marks and opening owned items; workers keep running, so nobody's 29 minutes or seller deadline passes while they are locked out. The app shows the full-screen notice with the server's text and "Try again", plus "Open my orders" to finish a running order. The admin API is never affected, so SUPER_ADMIN cannot lock themselves out. If the state cannot be read, the API stays open (maintenance is a choice, not a safety control).
6. **The buyer who paid after the 29 minutes (§6.9).** The order stays `EXPIRED` or `CANCELLED`; nothing reopens or grants anything. The order page offers "I paid. Ask for help", which opens a Customer Care ticket linked to the order, and says that STrading cannot reverse a bank transfer.
7. **Play Integrity under APK-only distribution (recommendation for Q-064 and Q-066; owner decision still needed, Phase 12).** Google's documentation: the API needs only a Google Cloud project, with a default of 10,000 requests a day; quota increases and the optional verdicts need the app on Google Play. For an APK not on Google Play, `appRecognitionVerdict` is `UNRECOGNIZED_VERSION` (the certificate does not match Play records) and `appLicensingVerdict` is `UNLICENSED` or `UNEVALUATED`; `deviceRecognitionVerdict` (`MEETS_DEVICE_INTEGRITY`) still works on certified devices with Google Play services. **Recommendation: defer to Phase 12, and then use the device verdict only as a risk signal, never as a hard block, and never the app or licensing verdicts.** Reasons: those two verdicts would reject every genuine user of an APK-only app; devices without Google Play services get no verdict; 10,000 requests a day cannot be raised off Play. The security of STrading does not depend on it (server-side authorization, sessions, rate limits, matching and fraud signals). Nothing was integrated or configured.

## D-120 — Two ways to recover a forgotten password or username · Owner decision (2026-11-02) — amends D-082 items 3 and 6
1. **Two ways** for forgot password and forgot username: the registered **phone number (OTP) + the current authenticator code**, or **one trusted Gmail (Google sign-in, primary or secondary) + the current authenticator code**. The Super Admin chooses the way when starting the recovery (`POST /v1/admin/recovery` `{operation, method: PHONE | GMAIL}`; the code step is `POST /v1/admin/auth/flow/authenticator-code`). Migration `0025_recovery_methods` records the way on the flow; it cannot change afterwards.
2. **The 24-hour wait stays** for every way (owner's answer), with the alerts on every channel and cancellation from a signed-in session, as before.
3. **"Gmail" means Google sign-in** (owner's answer): STrading still sends no email codes (D-082).
4. **Unchanged:** lost authenticator, a new phone and a new Gmail still need the phone and both Gmail accounts, because the authenticator itself may be lost there. Without a `method`, recovery works exactly as in D-082.
5. **Local test build only:** the Google step asks only for the Gmail address (the account ID is made from it), as Google's own account picker would; the live app opens Google sign-in. The local demo Super Admin was updated to match. The Super Admin app's sign-in and recovery texts were rewritten (readable dates, labelled fields with spacing).

## D-121 — Evidence for every Super Admin case, the action password, verified orders and the buyer's view · Owner decisions (2026-11-02/03, the device run; feedback OF-9, OF-10, OF-15, OF-17, OF-19) — amends D-082 item 5, D-083, D-099 wording, D-119 item 5
1. **Every case shows its reason and its evidence (OF-17, OF-19).** `GET /v1/admin/reports/{report_id}`: the report and its case, the reporter, the reporter's files (opened through `GET /v1/admin/attachments/{attachment_id}/file`, a 5-minute audited URL to a scanned file only), the product and its creator, every listing of the product with its price, seller and masked payment destinations, the product's orders (buyer, seller, amount, route and the destination given to the buyer) and the other reports. `GET /v1/admin/risk-reviews/{case_id}`: the reason, the seller, the held listing with price and destinations, the product, every signal with the order it came from (that order opens with both screenshots and UTRs), and for a report case its reports, listings and orders. The admin order detail adds the masked payment instruction the buyer was given and the product and listing IDs (it returned an internal key before). The Super Admin app opens each from its list (report, risk review, a signal opens its order or user) and acts only from the record page. Files stay in storage until the case is resolved (support and report files are never deleted by the retention pass; payment screenshots are held while a review case or a ticket for the order is open, D-119).
2. **Once SUPER_ADMIN verified an order, its fraud signals no longer count (OF-15):** a signal whose order has a payment verified by staff never freezes a later listing nor raises the seller's risk.
3. **In-app verification = a separate action password + the authenticator code (OF-10; owner's answer 2026-11-03).** The step-up asks for the action password, never the sign-in password, and a fresh 6-digit authenticator code. Migration `0026_action_password` stores it as a slow hash (`admin_users.action_password_hash`; the staff role may update only those columns; event `ACTION_PASSWORD_SET`). `POST /v1/admin/auth/action-password` sets or changes it with the sign-in password and a code; the two passwords can never be equal (both directions are refused). Without one, the step-up answers `ACTION_PASSWORD_REQUIRED` and both admin apps open "Set your action password". `GET /v1/admin/auth/session` reports `action_password_set`.
4. **Super Admin sign-in = username + password + authenticator only (OF-9).** Decided; **not built yet** (D-082 sign-in still asks for the phone OTP and the primary Gmail).
5. **Maintenance (D-119 item 5) corrections from the phone:** switching on asks for the message users see (the form hid it), and "Open my orders" opens only the order pages and Customer Care; every other tab shows the notice again.
6. **The buyer never sees the seller's evidence (owner):** the buyer's chain is Order locked → Your payment details → Verification → Completed; the seller's step reads "Payment being checked" for the buyer ("Add your evidence" for the seller); the evidence form says only "Enter what you actually paid."; the payment warning says only "Pay exactly this amount."; the screenshot hint says "JPEG or PNG" (the server still accepts WebP).
7. **Wording (owner):** Owned Things "In your phone" / "Not in your phone" / "Get on your phone"; the listing warning ends "…the listing is cancelled."; the destination note says "Your details are encrypted."

## D-122 — Help cases carry both parties' evidence, listings end after 48 hours, and every order is visible to the Super Admin · Owner decision (2026-11-03) — built 2026-11-03 (items 1–4); device check pending
1. **A buyer's Customer Care ticket about a payment** shows the Super Admin the buyer's evidence **and the seller's evidence** (the seller's bank or UPI "received" screenshot and UTR) for that order, side by side, without asking anyone for more. Built: the ticket detail returns `related_order_id`; the Super Admin ticket page shows that order (listing, payment details, both parties' evidence with their screenshots).
2. **A listing stays for sale for 48 hours.** If it is not sold by then it ends by itself, and whatever selling capacity it held returns to the seller's account as before (no loss). Built: policy `listing.lifetime` v1 `{for_sale_hours: 48}` (migration `0027_listing_lifetime`); the jobs worker ends a `PUBLISHED` listing whose `published_at` is older, through the same append-only release as a seller's cancel (closure `RELEASED`, reason `UNSOLD_48H`, listing event and audit `listing.ended_unsold`). A listing locked for a buyer or held for review is never ended under them.
3. **The Super Admin sees every order** in the Orders section. An order that was locked but did not succeed (expired, rejected, cancelled after a lock, or held) is **marked red and listed first**.
4. **Searching an order ID in Orders opens its full details**: the seller's listing item, the payment destination and amount the buyer saw, both parties' evidence, its history and its cases. That page is enough for every case or problem: no extra evidence is needed elsewhere. Built (items 3 and 4): `GET /v1/admin/orders` marks `needs_attention` and takes `attention` and `order_id`; the Super Admin Orders screen lists "Not successful" first in red, then all orders, each with an Order ID search; the order detail adds the listing item.

## D-123 — The Super Admin sees the full payment details and the product · Owner decision (2026-11-03, the device run) — amends SECURITY_MODEL §88 for SUPER_ADMIN only
1. **Full payment details for SUPER_ADMIN (owner: "it should be shown to me").** The admin order detail (and so the payment-review case and the ticket's order) returns the frozen instruction's full `upi_vpa` and `account_number` next to the masked values; the report and risk-case pages return each listed destination in full. They are decrypted in the admin API with the payment-data keys and never stored anywhere else; every view that reveals them writes the audit entry `payment_details.viewed` (order, content report or risk case). A value that cannot be decrypted is left out (the masked value stays). Customers' masking is unchanged: a buyer still sees the full instruction only for their own active order, and a seller sees their own destinations masked.
2. **The product itself on the order (owner: "why I am unable to see the product").** The order detail's `item` adds `preview_url`, a short-lived signed link to the product's preview image; the Super Admin order page shows the image above the listing the buyer saw.
3. The Super Admin verification panel now asks for the action password (D-121 item 3).
4. Scenario results on the phone (2026-11-03, local test data): an unpaid order expired by itself after 29 minutes and its listing returned to sale; "I paid. Ask for help" on the expired order opened a Payment ticket linked to it, and the Super Admin ticket page showed the order; a re-saved screenshot was a warning only and was accepted; a seller 13 hours late was refused with the late-window time; 17 hours late, the evidence opened a LATE_SELLER_EVIDENCE case, the SUPER_ADMIN verified it, and the frozen ₹1,200 settlement completed; a seller who missed 12 h, 48 h and 72 h went 8.1 → 6.1 → 4.1 → 4.0 (floor), was restricted automatically, and the closed late window opened a SELLER_EVIDENCE_WINDOW_CLOSED case.

## D-124 — The welcome bonus is claimed by the user, MY and TEAM wording, new milestones and the Buy title search · Owner decision (2026-11-03) — amends D-070 items 1–3, D-073, D-075 (credit timing), D-080 item 8, D-049 item 3 (search), D-072/C-014 wording, D-088 (meter colours)
1. **The bonus is claimed.** The grant (slot and amount) is still made in the transaction that accepts the final terms document (D-073, D-075), but its `PROMOTIONAL_BONUS` capacity credit is written only when the user taps **Claim**. After sign-in a claim screen covers Home (Home visible but blurred and unusable): "Congratulations!" with a trophy cup on each upper side, "Your bonus", the server's amount and a glossy gold "Claim" button. It never says that the app is blocked. `GET /v1/promotions/bonus` → `{claimable, bonus}`; `POST /v1/promotions/bonus/claim` (`Idempotency-Key`; a second claim returns the first). The trusted function `ledger.claim_promotional_bonus` writes the append-only `ledger.promotion_grant_claims` row and the credit (plus the lock entry when the grant is locked at that moment). A lock or unlock before the claim is an event only. Existing grants were backfilled as claimed (migration `0028_bonus_claim_rules`).
2. **10,000 slots, ₹800–₹999.** The campaign has 10,000 slots (the 9,000 new slots were added to the remaining count) and new grants draw a random whole-rupee amount from ₹800 to ₹999; existing grants keep their amounts. Users never see the size: the marketing name stays "first 1000"; the 10,000 is visible only in the backend and on the Super Admin dashboard ("Welcome bonus slots left of 10000").
3. **Message Box.** After the claim the Message Box gets "Bonus claimed — You have claimed ₹X. You can use it during your product listing. You can read the rule book from here." (template `PROMOTION_BONUS_CLAIMED`, Message Box only, never pushed; the amount is the user's own claimed value). Its target type `BONUS_RULES` shows a "Rule book" link with a dot; tapping opens the rule book in the middle of the screen with an X at the top right. The rules are placeholders written by the developer in `mobile/lib/features/promotions/presentation/bonus_rules.dart` (`BonusRules.rules`); the owner will write the final text there. The old "Promotional bonus added" message is no longer sent for a grant.
4. **MY.** The rewards panel says "Today's Referral Commission" (left, under Total Reward Earned Today) and "Total Referral Commission" (right, under Total Reward); the word "Confirmed" is gone. The Promotional Bonus section is removed from MY (the reward history still lists the bonus once claimed). The milestone boxes no longer show "Listing capacity credit: not cash, not withdrawable, not usable at checkout."; the milestone note is "Resale-capacity credit only: not cash, not withdrawable."
5. **Behaviour bar.** "Floor 4.0" is replaced by "4.0" under the floor tick. The bar is glossy and its colour follows the server's points: green from 7.0, blending to light orange at 6.0, deep orange at 5.0 and glossy red at the 4.0 floor (always red while restricted). A change animates; a recovery of +0.1 or more lights the newly filled part with a short green glow, and the colour turns back towards green step by step (green again from about 6.5–7.0). Display only; the server decides points and restriction.
6. **Referral milestones**: 4 referrals → ₹400, 12 → ₹1,200, 30 → ₹3,000 (were 50/80/150 → ₹3,500/₹6,000/₹10,000). Changed in place by migration 0028, which refuses if any box was already claimed.
7. **TEAM and Commission history.** The commission label is "Referral commission" (no "(platform reward). Not cash and not withdrawable."); Level B's empty text no longer says "by masked name only" (the list still shows masked usernames only, D-069); the "Reversed commission" row is removed from the dashboard.
8. **Buy title search.** A search bar on the Buy tab searches available listings by product title on the server: `GET /v1/listings?q=` (2–60 characters, spaces collapsed, case-insensitive, `%` and `_` literal), combined with the price band and sort (supersedes D-049 item 3's "no free-text search" for titles only).
9. Verification (2026-11-03, local): backend focused suites passed (promotion, milestones, rewards, listings, capacity, units); app `flutter analyze` clean and `flutter test` 541/541. Device check: see the testing record.

## D-125 — Phases 1 to 11A are complete · Owner decision (2026-11-03)
1. The owner instructed: "mark everything done from P1 to P11A after the last implementation file checking". P1–P10 were already complete and merged. **P11 (the consumer Android app) and P11A (the Android Super Admin app) are closed as complete** by this decision.
2. Final checks the same day, after D-124: backend full suite 1530 passed, 0 failed, 22 skipped (Windows media-tool skips; CI's Linux job runs them); ruff, ruff format and mypy clean; OpenAPI contracts up to date; app `flutter analyze` clean and `flutter test` 541/541; Super Admin `flutter analyze` clean and 117/117; gitleaks over the whole worktree: no leaks; the D-124 changes verified on the phone with the owner watching (MY, TEAM, Commission history, the Buy search, a new account's claim screen, the Message Box rule book, the Super Admin "slots left of 10000").
3. Not re-verified, accepted by the owner: the earlier remaining device checks (refund flow, a new original product with the banned warning, report block, lost-authenticator recheck, Super Admin logout/password change/device revoke/recovery on the device).
4. Carried into Phases 12–14 because they need cloud, release signing or production services: the release build with R8 and signing (Q-064, D-089), the release-APK scan, the pinning MITM test, App Links and fresh-install referral (D-6, Q-065), push (D-10), the Play Integrity scope (Q-066), session replaced (Q-067), Q-063, D-097, the D-4 display fields, Q-060 for the Super Admin app, and the open questions listed in CLAUDE.md.
5. Nothing is committed yet (D-105 item 1). Phase 12 needs the owner's explicit go-ahead.

## D-126 — Commit, merge and push the completed P1–P11A work now · Owner decision (2026-11-03) — supersedes D-105 item 1 ("no commits or pushes until after Phase 14")
1. The owner authorised committing, merging and pushing the completed P1–P11A work where those operations are missing (the post-P11A Git integration audit brief), after D-125 closed P11 and P11A. Phase 12 is not started by this decision.
2. Rules kept: no force-push, no history rewriting, no deletion of branches or worktrees, no discarding of uncommitted work, no secrets, no bypassing of hooks or branch protection. `main` stays the release branch (Phase 0 checkpoint); the integration target is `develop`, as for P1–P10.
3. The pre-commit hook still pointed to the old PC's interpreter (`F:\STrading\backend\.venv`), so it was reinstalled from this PC's backend environment (`pre-commit install`) instead of skipping it.
4. The audit and its evidence: `docs/reports/POST_P11A_GIT_INTEGRATION_AUDIT.md`.

## D-127 — Phase 12 cloud architecture approved; DEV implementation authorised · Owner decision (2026-11-09) — supersedes the earlier "$124" proposal and the draft "admin API without IAP"
1. **Architecture:** the security-first plan in `docs/reports/PHASE_12_FINAL_CLOUD_PLAN_AND_SECURITY_REVIEW.md`. DEV and STAGING are separate Google Cloud projects in `asia-south1`; nothing essential depends on the owner's laptop or Docker Desktop. Priorities in order: security and customer data, cloud independence, automation and recovery, cost. Planning baseline ≈ $162/month before GST for both environments (an estimate, not a cap). The actual Terraform resource-by-resource cost is shown before any resource is created.
2. **Database:** STAGING Cloud SQL PostgreSQL 16 with a dedicated CPU (`db-custom-1-3840`), 14 daily backups and 7 days of point-in-time recovery; DEV `db-f1-micro` (test only) with 3 days of backups. No silent substitution. A real STAGING restore test is required.
3. **Redis:** Google-managed Memorystore for Valkey in both environments, private connectivity only.
4. **Super Admin: IAP is kept.** The native Android IAP flow (a Google ID token for the IAP audience) is built and tested first in DEV with the owner's Google account. The four factors, the device key, the 12-hour session, the action password, server-side roles and audit stay unchanged. **DEV enforces the same IAP check as STAGING.** If the Android integration fails, work stops and the exact failure and a hardened alternative go to the owner; IAP is never removed silently.
5. **Code and infrastructure fixes F1–F8** of the review are approved: trusted-proxy client IP (never blindly trusting forwarding headers; verified through the real load balancer), multi-dimensional rate limits, the cloud upload signer, cloud storage for Owned Things and retention, signature freshness, single-copy large-file scanning, quarantine before publication, automated malware scanning, container vulnerability scanning, authenticated Pub/Sub and Cloud Tasks processing with retries and dead-letter alerts, with tests. A failed or stale scanner fails closed.
6. **CI/CD:** automatic DEV deploys after all tests and scans pass; STAGING only with the owner's approval in GitHub; rollback to a known-good revision; Workload Identity Federation, no service-account keys in GitHub.
7. **Budgets:** DEV $60/month, STAGING $180/month, alerts at 50, 80 and 100 %; **no automatic billing shutdown**. Alerts are warnings, not caps.
8. **Release signing:** the owner generates both keystores locally (`D:\STrading-keys\customer-release.p12`, `superadmin-release.p12`); Claude never generates, stores or uploads keys or passwords; Gradle reads signing properties from outside the repository; no keystore is overwritten.
9. **Order:** DEV only — fixes and tests, DEV Terraform, the complete plan shown to the owner, **apply only after explicit confirmation**, deploy, verify (IAP on the owner's phone, uploads, scanning, rate limits, background processing, backups, monitoring), DEV report. STAGING only after a separate approval. No production, no P13/P14, no DNS change without approval of each exact Hostinger change, no public Super Admin APK.

## D-129 — Phase 12 DEV engineering specifics · Engineering (2026-11-09), under D-127
1. **Client IP (F1):** `STRADING_TRUSTED_PROXY_HOPS` (required outside local/test): the client is the N-th `X-Forwarded-For` entry from the right (1 = Cloud Run directly, 2 = the external load balancer, to be verified through the real load balancer in STAGING). An unresolved address skips only the per-IP dimension; the per-phone, per-user and per-staff limits always apply.
2. **IAP (F2/F3):** `staff/iap.py` verifies `X-Goog-IAP-JWT-Assertion` (ES256, issuer `https://cloud.google.com/iap`, exact audience `STRADING_ADMIN_IAP_AUDIENCE`) on every admin request except `/health/*`, in DEV, STAGING and prod; a signed-in session and the trusted-Gmail sign-in step must belong to the IAP-admitted Google account.
3. **Database:** services connect through the Cloud SQL Python Connector on the private IP with **IAM database authentication** (no service passwords); only the migration job uses the built-in `postgres` login, whose password Terraform generates ephemerally and writes only to the user and to Secret Manager (write-only arguments, never in state). `tools/cloud_db_users` grants each IAM user its group role after migrations.
4. **Valkey:** TLS verified against the instance CA and IAM-token AUTH (`core/redis_client.py`); required in every cloud environment.
5. **Wake-ups (F6):** a commit that wrote outbox events publishes the event *types* to Pub/Sub (`outbox-events`, `upload-received`); the jobs worker and media processor are internal Cloud Run services whose `/internal/wake` requires a Google OIDC token from the invoker identity; timers are Cloud Tasks at the next deadline (`jobs/schedule.py`); a 10-minute sweep runs the jobs pass and re-wakes the media processor only for an upload unclaimed for 2 minutes. Dead letters after 5 attempts alert.
6. **Scanner (F7):** clamd inside the media container, signatures from the private mirror bucket (refreshed every 6 h by the `clamav-mirror` job), scan by path (one copy in memory), signatures older than 48 h make every scan a retry (checked on the first scan after a cold start too), daily EICAR self-test with alert.
7. **Keys:** the application-key secrets are encrypted with a CMEK key (`strading-<env>/secrets`, 90-day rotation) and seeded once by `infra/scripts/seed-secrets.sh`, never overwritten.
8. **Tooling on the owner's PC:** Windows Application Control blocks newly downloaded native binaries (Python wheels' DLLs, Terraform providers), so backend tests and Terraform run in Linux containers; the deployed system does not depend on this.

## D-130 — SMS OTP only where it protects sign-in; payment destinations without an SMS step-up · Owner decision (2026-11-11) — amends D-062/D-064 (destination step-up) and D-129; keeps D-082 and D-121
1. Phone SMS OTP stays for sign-in (customer sign-up/sign-in on a new device; the Super Admin login factor, bootstrap, invitation and recovery). No SMS for opening the app with a valid session, browsing, estimates, balances or viewing.
2. **Payment destinations** (add, remove, reactivate) no longer need the SMS step-up. They still need the signed-in seller's own session, the `can_sell` capability on an active account, Play Integrity, server-side ownership checks and an `Idempotency-Key`; every change is audited with masked values only and announced to the owner as a Message Box **security alert** (`PAYMENT_DESTINATION_CHANGED`). A change never alters a running order (frozen instruction, §13).
3. **Super Admin privileged actions** keep the D-121 step-up: the separate action password and a fresh authenticator (TOTP) code, verified server-side; they never send SMS. Login keeps all four D-082 factors, IAP, the device key and the 12-hour session.
4. Still SMS and **open for the owner**: the listing step-up at ₹5,000 and above (`listing.step_up`, D-064). Not changed by this decision.
5. Prices: Identity Platform SMS to India is **$0.07** each (Cloud Billing Catalog: **₹6.6661**, before GST), and **the first ten SMS a project sends each day are not billed** ([Identity Platform pricing](https://cloud.google.com/identity-platform/pricing), checked 2026-11-11). The DEV project is on Identity Platform (irreversible). *Corrected 2026-11-11:* a catalog SKU showing Firebase Authentication phone verification in India as 10,000 free a month, then ₹0.9523, is not current. Firebase bills phone authentication per SMS at the Identity Platform rates, and plain Firebase Authentication also caps SMS at 3,000 a day (Blaze only). **Owner decision (2026-11-11): keep Firebase Authentication with Identity Platform for every environment; no migration to plain Firebase Authentication.** The India-only SMS region allowlist stays. Any other OTP channel (a DLT SMS gateway or WhatsApp OTP) needs a security review, verified pricing, a migration plan and owner approval. Still open for the owner: the listing step-up at ₹5,000 and above, a cooldown for new destinations, the bootstrap and the Firebase API key restrictions.

## D-131 — Customer passwords, the customer website and MSG91 SMS delivery for customers · Owner decisions (2026-11-12) · **amended by D-133 (2026-11-12): no MSG91; the website keeps passwords and uses Google/Firebase; the app stays on phone codes** — supersedes D-044 ("OTP-only, no consumer passwords") for customers; amends D-043 (sign-up moves to the website), D-069 (the website shows the referral) and D-130 item 1; keeps D-082, D-121 and D-127 unchanged for the Super Admin
1. **MSG91 delivers customer SMS codes only** (the customer app and the customer website). The Super Admin keeps all of these exactly as they are:
   - Firebase/Identity Platform phone OTP and Google sign-in;
   - IAP;
   - the action password and TOTP;
   - recovery, bootstrap and sessions.

   No Super Admin code, configuration or Firebase record changes.
2. **Codes are generated, stored, expired, counted and verified by our FastAPI backend.** MSG91 is only the delivery channel, through its SMS **Flow** API:
   - `POST https://control.msg91.com/api/v5/flow`;
   - headers `accept`, `authkey` and `content-type`;
   - body `template_id` and `recipients[].mobiles`, plus the template variable that carries the code (`VAR1` by default);
   - no optional fields.

   MSG91 SendOTP, Verify OTP, Resend OTP and the OTP Widget are **not** used. MSG91 is never called from Flutter or browser code.
3. **The Authkey** lives only in Google Cloud Secret Manager (DEV secret `msg91-authkey`).
   - The backend reads it at run time with its own service identity (`strading-api@…`, holding `roles/secretmanager.secretAccessor` on that secret only).
   - It is never in code, logs, Git, the app, the website, chat or public files.
   - The owner adds it in the console.
4. **The provider is off by default** (`STRADING_CUSTOMER_SMS_PROVIDER=disabled`).
   - It is enabled only after the owner supplies the configuration through a secure channel and approves a controlled test.
   - There is **no automatic fallback** to Google SMS.
   - The owner has not bought the 5,000-message plan, and the ₹50 trial credit is not used without approval.
5. **Customer passwords:**
   - Argon2id, with its own hasher, separate from the staff one;
   - a strong-password policy with a common-password blocklist;
   - never unique across customers;
   - never stored or logged in plain text, and never returned to a client;
   - confirmation checked on the server.
6. **The customer website** (`firsttracker.in`) has two modes:
   - **Register:** phone; SMS code with send and resend; username (D-043); password and confirmation with show/hide; the referral code from the referrer's link, shown but not editable.
   - **Existing-customer sign-in:** phone, SMS code and password.

   After success it shows the customer app download (no URL until a signed APK exists, D-089). The Telegram section reads "Telegram link coming soon" until the owner gives the link. There is no admin page, the Super Admin APK is never served, and the website never receives a session.
7. **Recovery:** an SMS code alone never resets a password or claims an existing account, because phone numbers are recycled (DoT: reallocation after 90 days).
   - No password-reset endpoint is built.
   - A legacy account (no password) sets its first password only from a signed-in session at least 7 days old.
   - Forgot Password on web and Android explains the safe options.
   - The recovery design (recovery codes, a verified email as a later second factor, support-assisted recovery with a notice period) waits for the owner (Q-072).
8. **The customer app:**
   - signs in with phone and password only (no SMS, no account creation);
   - existing sessions keep working without SMS (D-099);
   - an account with a password never signs in by a code alone;
   - the listing step-up at ₹5,000+ is unchanged (still a Firebase code; owner decision pending).
9. **Email OTP** is a later phase: the MSG91 Email API, as an additional factor, never a replacement for phone verification. Nothing is enabled, bought or changed in DNS now.

## D-132 — Engineering specifics of D-131 · Engineering (2026-11-12) · **mostly superseded by D-133 (MSG91, codes, caps and the app password flows removed; the website and passwords kept)**
1. **Code layout.** Package `strading.customer_auth` (passwords, codes, SMS providers, spend caps, service), with routes `/v1/web/auth/*` (website) and `/v1/auth/password*` (app).
   - The staff and admin-API packages never import it, and it imports nothing from them (tests).
   - The admin API's routes, OpenAPI document and sign-in configuration are identical whatever the customer provider settings (test).
2. **Migration `0029_customer_credentials`:**
   - `core.user_passwords`: consumer API only; the staff, admin and reporting roles cannot read hashes.
   - `core.phone_otp_challenges`: codes as HMAC bound to the challenge ID; the API may update only attempts, consumed, superseded, delivery and provider reference.
   - `core.sms_spend_counters`: per IST day and month.
   - The identity provider `PHONE_OTP` beside `FIREBASE_PHONE`.

   Existing rows, Firebase UIDs and accounts are unchanged. The downgrade refuses (never deletes) when `PHONE_OTP` accounts exist.
3. **Codes:** 6 digits from `secrets`; HMAC-SHA256 under `STRADING_CUSTOMER_OTP_PEPPER`; 5-minute expiry; 5 attempts; single use (atomic); superseded by a new code; bound to the number and purpose.
4. **Sends:**
   - a per-number advisory lock;
   - limits counted on stored requests, so they hold across instances: per number 3 an hour and 6 a day, per browser device 5 an hour, per IP 20 an hour;
   - a 60-second resend cooldown;
   - an idempotent `request_id`: a repeated request never sends a second SMS;
   - daily and monthly SMS caps (DEV defaults 50 and 500), checked for every request so the answer never depends on whether the number has an account;
   - the emergency switch `STRADING_CUSTOMER_SMS_SENDING_ENABLED=false`.
5. **Enumeration:** a `REGISTER` code is sent only to a number without an account, and a `LOGIN` code only to an account with a password. Otherwise the request is stored as `SUPPRESSED` (no SMS, nothing billed) and answered identically.
6. **Provider results:**
   - `ACCEPTED`: the provider took the request (not proof of handset delivery).
   - `REJECTED`: certainly not sent (configuration, authentication, template, input, or no connection).
   - `UNCERTAIN`: a timeout or provider error after sending. Never retried automatically; the code stays valid.

   The security events `customer_sms.sent`, `customer_sms.provider_error`, `customer_sms.uncertain` and `customer_sms.cap_reached` carry no number or code, for log-based alerts.
7. **Tickets never cross:** website tickets (`otp:<challenge>`) and app tickets (Firebase UID); each register endpoint refuses the other's ticket. The website registration opens no session; the app then signs in with the password.
8. **Legacy sign-in switch:** `STRADING_LEGACY_PHONE_SIGNIN_ENABLED` (default true, for old app versions and local tests) switches off `/v1/auth/start`, `/verify` and `/register` at the cutover.
9. **Wrong current password:** on the signed-in change endpoint it is a field error (422), never 401, so the app never treats it as an ended session.
10. **Public site:** served by the consumer API at `/`, `/r/<code>` and `/site/<file>` (allowlisted files only).
    - A strict CSP: no inline script or style, nothing from another origin, no framing.
    - `Referrer-Policy: no-referrer`.
    - Off unless `STRADING_PUBLIC_SITE_ENABLED=true`.
11. **Found, not changed** (shared with staff code): the local/test in-memory rate limiter drops counters when buckets with different windows mix. Production uses Redis and is unaffected. The customer send limits therefore count stored requests instead.

## D-133 — MSG91 dropped; the Android app is back on Google/Firebase phone codes; the website keeps passwords and uses Firebase web phone sign-in · Owner decision (2026-11-12, corrected the same day) — amends D-131, supersedes most of D-132
1. **No MSG91 and no DLT registration** (registration cost). MSG91 code, settings, the code-request and spend-cap tables were removed. The MSG91 account and Authkey are untouched; the owner may disable the key manually. No MSG91 setting or secret ever existed in DEV.
2. **The Android customer app is restored to the known-good `84d53c8`:**
   - Firebase phone-code sign-in and in-app registration, as before (D-044, D-043);
   - the backend session creation and logout, unchanged;
   - no password sign-in in the app.
   - Accounts are never refused a phone-code sign-in because of a website password: the D-131 rule that did so is not restored.
3. **The firsttracker.in website stays, rewired to Google/Firebase Phone Authentication:**
   - **In the browser:** the official web SDK (`RecaptchaVerifier`, `signInWithPhoneNumber`, `ConfirmationResult.confirm()`), Firebase SDK 12.19.0 from Google's CDN, the existing DEV Firebase project (`firebase_project_id`), in-memory persistence and an immediate sign-out.
   - **In the backend:** `/v1/web/auth/*` verify the Firebase ID token with the app's own verifier (signature, project, provider `phone`), plus a 5-minute `auth_time` window. The phone comes only from the token.
   - **Registration:** a phone with no account gets the existing single-use sign-up ticket (with the Firebase UID). Then come the referral preview (D-069), and the username (D-043), password and confirmation, all checked on the server. The account has the usual `FIREBASE_PHONE` identity and UID. A phone that already has an account is told to log in; it never gets a second account.
   - **Login:** a Firebase-verified phone plus the website password; then the app download. No browser session is issued: the website only offers the app.
   - **App-only accounts:** they are told they have no website password, and one is never set by a code alone.
4. **Passwords:**
   - Argon2id, with its own hasher;
   - a strong policy with a blocklist; confirmation checked on the server;
   - never logged or returned;
   - `core.user_passwords` readable only by the consumer API.
   - **Forgot Password explains; there is no reset endpoint.** Recovery needs independent proof (Q-072).
5. **Migration `0029_customer_credentials` is kept and reduced to `core.user_passwords`.** It was never applied or committed. Nothing references the removed tables, and the identity provider `PHONE_OTP` was dropped. The downgrade refuses while passwords exist.
6. **The earnings heading stays, with a disclaimer:** "₹10,000/day is an upper limit, not a promise; earnings are never guaranteed". The footer says it's "not an investment or earning scheme". The Telegram section reads "Join Our Community" with a placeholder.
7. **The Super Admin is unchanged** (code, Firebase configuration, IAP, TOTP, action password, device key, recovery, invitations).
8. **The complete D-131/D-132 work stays preserved, verified readable, in the local backup** `D:/STrading-dev-local/backups/d131-customer-auth-msg91-2026-11-12/` (outside Git).
9. **Pre-commit review (2026-11-12, owner's go-ahead for a feature-branch commit and CI run only):**
   - The work is committed on `feature/p12-customer-website-firebase-auth` and pushed only for GitHub CI. It is not merged into `develop` and not deployed. The DEV deployment job runs only on a push to `develop`, and Cloud Build is not enabled in the DEV project.
   - Review fix: when the server refuses the website's phone check after Firebase accepted the code, the page now asks for a new code instead of leaving the code field locked.
   - **Follow-up:** no flow purges a deleted account's data yet. When one is built, it must also remove the account's `core.user_passwords` row. Until then, website login already refuses deleted accounts.
10. **F3 and the DEV Terraform preparation (2026-11-12, owner's go-ahead; prepared on the feature branch, not committed, applied or deployed):**
    - **One switch for the whole website.** The five `/v1/web/auth/*` routes are registered, like the pages, only when `STRADING_PUBLIC_SITE_ENABLED` is true. Off or unset, they answer `404` like any unknown path, so a valid Firebase phone token earns nothing there. Before this, the routes were always registered. The committed OpenAPI document is generated with the switch on and still lists them.
    - **Terraform owns the website's configuration.** The `api` service's four `STRADING_PUBLIC_SITE_*` variables and the Firebase authorised domains are set only through Terraform, off by default. Enabling needs all three Firebase Web App values and at least one host, or the plan fails. A console-only or `gcloud`-only change is removed by the next apply.
    - The Firebase Web App values are public identifiers but live only in a local, git-ignored variables file and are never committed or written into reports.
    - DEV authorises only the customer API's Cloud Run host. `firsttracker.in` is not served from DEV and is not authorised there.
11. **DEV rollout fixes and the browser key (2026-11-12, owner's go-ahead):**
    - **Cloud Run revision names:** `infra/terraform/modules/environment/run.tf` no longer ignores `template.revision`. The deploy step stamps a name such as `api-00011-dop` into each service. With the name ignored, every Terraform update re-sent it with new settings, and Cloud Run refused (`409`). The provider's `revision` field is optional, so Terraform now clears it and Cloud Run generates a new name. After each pipeline deployment, a full plan therefore shows a revision-name reset on the four services; it changes nothing else and creates a revision with no traffic.
    - **Website referrer policy is `strict-origin`** (header and HTML meta), superseding D-132 item 10's `no-referrer`. The browser API key is restricted to the site's origin, so the page must send its origin; it still never sends the path (a referral code) or a query. The Firebase SDK 12.19.0 also sets `strict-origin-when-cross-origin` on its own requests. The admin web keeps `no-referrer`.
    - **The DEV browser key** (`21a82343-…`, the "STrading website" Web App's key) is restricted to the referrers `https://api-14537563512.asia-south1.run.app/*` and `https://strading-dev-uniqueid.firebaseapp.com/*`, and to the Identity Toolkit and Token Service APIs, the only Google hosts the SDK's phone sign-in calls. Verified live: the DEV origin is accepted; a foreign origin, `firsttracker.in` and no referrer are refused. The Android key is unchanged.
    - **Firebase web values in Terraform are not marked `sensitive`** (owner F9): they are public Web SDK configuration. They still live only in a git-ignored variables file, and plan output is masked by a local wrapper.
    - **Deferred, owner decision:** the bootstrap-token secret and its IAM member stay unapplied; targeted applies keep them out.

## D-134 — STAGING Model B and its operating rules · Owner decision (2026-11-13)

Approved after `docs/reports/PHASE_12_STAGING_COST_OPTIMISATION_REVIEW.md` and `PHASE_12_STAGING_PREPARATION_REPORT.md`. Recorded only: nothing below is provisioned, configured or applied by this entry; each step still needs the owner's explicit go-ahead.

1. **Model B:**
   - STAGING is its own project (`strading-staging-uniqueid`) with its own state, network, database (`db-f1-micro`, 14 backups, PITR 7 days), Valkey, buckets, secrets, keys, identities and Identity Platform.
   - Nothing is shared with DEV at runtime. Only the billing account, the organisation and the tested images (by digest) are shared.
   - No load balancer, Cloud Armor or NAT until website routing or launch needs them (`edge` switch). The customer website stays off.
2. **Budget:** ₹6,000 a month with alerts at 50/80/100 % and the forecast. **Not a spending cap.**
3. **Deploy gate:** STAGING's Workload Identity condition admits only `.github/workflows/deploy-staging.yml` on `main`, run by `workflow_dispatch` by GitHub account `230702542`. GitHub's required reviewers aren't available for this private repository's plan.
4. **Promotion:** STAGING's deployer may get **read-only access on DEV's image repository only** (repository-level `artifactregistry.reader`, never project-wide), to copy the exact accepted digest.
5. **Bootstrap:** the one-hour, single-use token method.
   - The secret exists only while `admin_bootstrap_secret_enabled`, and `migrate` may only add a version.
   - The owner reads the version once and destroys it.
6. **Firebase for STAGING:** a separate configuration, Android apps first. The public website stays disabled.
7. **Billing export:** to BigQuery as prepared (expected ≈ ₹0).
8. **Real SMS in STAGING:** at most **10 a day** (inside Identity Platform's free allowance). Paid SMS, or more than 10 a day, needs further approval.
9. **The branch `feature/p12-staging-preparation` is committed and pushed for GitHub CI only:** no merge, no deploy.

## D-135 — STAGING provisioned (Model B); deployment waits for owner actions · Engineering record (2026-11-13)

Under the owner's master authorisation (D-134 decisions). Details: `docs/reports/PHASE_12_STAGING_DEPLOYMENT_AND_ACCEPTANCE_REPORT.md`.

1. **State and infrastructure:**
   - The state lives in `gs://strading-staging-uniqueid-tfstate` (prefixes `bootstrap`, `env`).
   - The reviewed 188-resource plan is applied (188 of 188), plus the read-only `containeranalysis.occurrences.viewer` grant for STAGING's deployer, needed for the workflow's Artifact Analysis gate.
   - No apply in DEV; DEV's plan is unchanged.
2. **First-apply ordering:**
   - IAM API and custom-role propagation was retried.
   - `api` and `admin-api` were created before their secrets had versions. They were **un-tainted rather than replaced**, because their deletion protection stays on, and they were brought to Ready with a new revision of the same placeholder image after seeding.
3. **Secrets:** fresh STAGING keys from `seed-secrets.sh`, verified different from DEV's; readers verified. No bootstrap-token secret yet.
4. **Keys:**
   - STAGING's unused auto-created Browser key is restricted to its own Firebase handler domain and the two sign-in APIs.
   - The Android key waits for signing fingerprints.
5. **Firebase:** both Android apps are registered in STAGING; no Web App.
6. **Billing export:** the private dataset `billing_export` was created in DEV's project; the export link is the owner's console step.
7. **`deploy-staging.yml` added:** promotes DEV-accepted digests unchanged (crane, checksum-pinned), with an Artifact Analysis gate, migrate, no-traffic candidates, smoke tests, traffic and rollback.
8. **Blocked on the owner:**
   - B1: the release path to `main` (`main` is 93 commits behind `develop`);
   - B2: Google Auth Platform, IAP and Google sign-in (console);
   - B3: signing fingerprints (no release or STAGING key exists);
   - B4: Play Integrity in STAGING (Q-064);
   - B5: the billing export link.
   - **Phase 12 STAGING is not complete.**

## D-136 — Website owner decisions: phone-code password recovery with a hold, cautious earnings wording, a disabled Telegram button, one account across website and app · Owner decisions (2026-11-15) — amends D-131/D-133 (Q-072 "no reset"), C-017, Q-075, Q-076
1. **Q-072, password recovery:**
   - The website recovers a password with a fresh Firebase phone code. Email OTP is a future second factor and is not built; no other recovery factor is invented.
   - `POST /v1/web/auth/password/recover` replaces an **existing** website password only. App-only accounts still get none from a code.
   - Safeguards:
     - the Firebase token must be ≤ 5 minutes old;
     - per-IP limits, and `STRADING_WEB_RECOVERY_LIMIT_PER_PHONE_PER_DAY` (3);
     - an audit record `auth.website_password_recovered` (method and hold end only; no secret, no phone);
     - the Message Box notice `PASSWORD_RECOVERED_ALERT` (SECURITY);
     - a **recovery hold** (`STRADING_WEB_RECOVERY_HOLD_HOURS`, 72) recorded append-only in `core.account_recovery_holds`, during which adding, removing, re-activating or re-assigning payment destinations is refused (`409`).
   - Website sessions: none exist. App sessions are unchanged, because the website password is not an app credential (D-044).
   - **Residual risk:** a reassigned number can reset the website password. This is weaker than multi-factor recovery and is accepted by the owner. The legal and security review stays visible in Q-072.
   - Migration `0030_web_password_recovery` is additive: it allows the `PHONE_RECOVERY` source and adds the hold table, where the API role may only SELECT and INSERT.
2. **C-017, earnings wording:**
   - The heading "Earn up to ₹10,000/day" is removed; the heading is now "Sell licensed digital products".
   - The owner's line is shown: "Some sellers may earn up to ₹10,000 in a day through successful sales. Actual earnings depend on demand, completed sales and other factors, and are not guaranteed."
   - Not legally approved; the website stays off.
3. **Q-075, Telegram:** a premium, softly glowing Telegram button, visibly disabled (`disabled`, no `href`, no handler, `pointer-events: none`), with no "available soon" wording. It is enabled only with the owner's real link. The APK hint no longer says "available soon".
4. **Q-076, one account:**
   - Website registration and app sign-in share one canonical account: the `FIREBASE_PHONE` identity, Firebase UID and phone-hash uniqueness.
   - A referral is attached only inside the registration transaction, from a server-issued, ticket-bound confirmation, and can't be attached or replaced later (no ticket exists for a registered phone).
   - Tests prove the same public ID and referral after app sign-in, and exactly one account under concurrent website and app registration.
5. **Fix found while testing:** the local and test in-memory rate limiter pruned keys by the current call's window, so an hourly bucket reset a daily one. Each key now expires with its own window. Redis, used in STAGING and production, was never affected.
6. **Not done here:** no DNS, no public website, no deployment. The site stays behind `STRADING_PUBLIC_SITE_ENABLED` (off in STAGING).
7. **F1 of the 2026-11-16 review (race):** a recovery that starts a hold and a destination change that checks for one are serialised with a transaction-scoped advisory lock on the account (`customer_auth/holds.py::lock_account_for_hold`, keyed on the user ID; the consumer role has no `UPDATE` right on `core.users`, so a row lock is not available). Whichever commits first, the other sees its result; proven by a forced-interleaving test.

## D-137 — STAGING deploys on a free, single-use self-hosted runner; the first gated deployment stops at readiness (Q-064) · Engineering record under the owner's 2026-11-15 brief
1. **Runner:**
   - GitHub-hosted minutes are unavailable to the account, and the owner won't pay.
   - `deploy-staging` now runs on `[self-hosted, linux, x64, strading-ephemeral]`: a repository-scoped **JIT, single-use** runner in a disposable container (`ghcr.io/actions/actions-runner:2.338.2` plus python3, git, gh and jq). It has no mounts, no Docker socket and no cloud credentials, and the JIT configuration is never printed or stored.
   - Smoke run 43722323182: `billable: {}`, and the runner was auto-removed.
   - The gate is unchanged: `main`, `workflow_dispatch`, actor 230702542, and the Workload Identity condition.
   - Promotion: PR #27 and #28 with `[skip ci]` (workflow-only, validated by actionlint locally).
2. **Gate fix:** the Artifact Analysis status is read from gcloud's v1 field `discovery`; the older `discovered` is still accepted, and anything else fails closed (PR #29 and #30, `main` `396287b`). Tested on the real scans and on a synthetic fixable HIGH.
3. **First gated deployment** (run 43724297286, source `a5065ba`):
   - Passed: source verification, WIF, copy by digest (the same linux/amd64 digests DEV runs), the scan gate (0 fixable CRITICAL or HIGH), migrations 0001–0029 and the ClamAV mirror, and no-traffic candidates (Ready).
   - Failed: `check_candidates`, with api `/health/ready` 503 (`auth`), because `STRADING_INTEGRITY_MODE=play` has no verifier.
   - **Traffic not moved.** Not switched to `stub` (that would bypass integrity).
   - Deploy #2, the rollback drill and the bootstrap wait for Q-064.
4. **Restore drill PASS:** an on-demand backup was restored into a temporary instance (0029, 129 tables, IAM users present), then the instance was deleted. The real instance was untouched.
5. **Found read-only:** admin-api's IAP custom Web OAuth client and secret are no longer set after the owner's 2026-11-15 IAP update; the programmatic Android client is present. The owner re-enters the Web OAuth client in the console. Claude doesn't change IAP settings.

## D-138 — Trusted proxy hops follow the topology, and readiness proves it (F2 of the 2026-11-16 review) · Engineering record
1. **Finding:** `run.tf` set `STRADING_TRUSTED_PROXY_HOPS = 2` for every non-DEV environment on D-129's assumption of an external load balancer. STAGING Model B has `edge = null` (no load balancer), so its `api` and `admin-api` are reached exactly like DEV: one Google-appended `X-Forwarded-For` entry. With `2`, `core/client_ip.py` finds fewer entries than hops, returns `None`, and **every per-IP limit was silently off** in STAGING (the per-phone, per-user and per-staff limits still applied). Verified read-only on 2026-11-16: both services carried `2`; DEV, whose F1 acceptance passed, carries `1`.
2. **Fix:** the value is now derived from the topology, `var.edge == null ? "1" : "2"`, so DEV is unchanged and STAGING becomes `1`; an environment that later gets the load balancer gets `2` automatically.
3. **Readiness check:** `GET /health/ready` resolves the client address of the request it receives (which always arrives through the real proxies: Cloud Run's probes and the uptime check use `/health/live`). If the configured hop count can't resolve it, readiness answers `503` and logs `readiness_check_failed` with `check=client_ip`; the deployment's candidate check therefore refuses a revision whose per-IP limits would be off. Nothing about the request is echoed. Skipped when hops is `0` (local and test). Unit tests cover 1 and 2 hops, a missing header and a malformed entry.
4. **Apply:** a Terraform change to two running services (new revisions of `api` and `admin-api`), so it needs the owner's authorisation; applied with a targeted plan, never unrestricted.

## D-139 — App integrity for the APK: hardware Key Attestation, proof of possession and Play Integrity (Q-064 option C) · Owner decision (2026-11-16) — supersedes D-119 item 7 and SECURITY_MODEL §3.1's "no device binding in V1" (D-065); resolves Q-064

The owner chose option C of `docs/reports/PHASE_12_Q064_KEY_ATTESTATION_STUDY.md` §10. Distribution is unchanged: customers install the ordinary signed STrading APK. There is no Play Console, no Play Store listing, no Play App Signing, no Google review and no separate security app.

1. **Hardware Key Attestation (every install).**
   - After installation the app generates an EC P-256 signing key in the Android Keystore. It tries StrongBox first, then the TEE. The key is never exportable.
   - The key is generated with a server challenge from `POST /v1/device/challenge`: 32 random bytes, stored only as a hash, valid 5 minutes, single use, bound to the installation.
   - The app sends the certificate chain to `POST /v1/device/register`. The server verifies it as Google documents:
     - the chain ends at a pinned Google root (the RSA root and "Key Attestation CA1");
     - every signature verifies;
     - every certificate is within its validity period, except under the legacy RSA factory root;
     - nothing in the chain is on Google's status list, refreshed as its `Cache-Control` says;
     - only the attestation extension nearest the root is trusted (RKP ordering rule);
     - attestation and KeyMint security levels are both TEE or StrongBox;
     - the challenge matches;
     - the bootloader is locked and boot is Verified;
     - the package is exactly `com.strading.app`, signed with an accepted release certificate;
     - the OS patch level is at least the policy minimum (202501).
   - **A software-only chain is never accepted.** No fallback exists.
2. **Proof of possession (every request).**
   - Every sign-in, refresh, step-up and session request carries `X-Device-Key` and `X-Device-Proof`.
   - The proof is an ECDSA signature over the method, path, body digest, time, a single-use `jti` and the key ID.
   - The server checks it against the key the session was opened with, or for sign-in against the installation's key. Clock window ±60 s. `jti` replay is refused through Redis, fail closed.
   - A copied refresh token or access token is useless without the hardware key.
3. **Play Integrity (sign-in, refresh, step-up and the gated money endpoints; Q-066 scope unchanged).**
   - Standard requests through the Google Cloud project (Cloud-Console path: default verdicts, 10,000 a day).
   - The token is bound to the request hash and decoded at Google with the service's own identity.
   - The server requires the STrading package and the request hash, a token at most 300 s old, first use, and `MEETS_DEVICE_INTEGRITY`.
   - `UNRECOGNIZED_VERSION` is accepted, because it is normal for a sideloaded APK. `UNEVALUATED` is refused.
   - When Google returns a package name and certificate digest, they must match.
   - Licensing (`UNLICENSED`) is ignored. It is never treated as tampering.
4. **Failure policy.**
   - A cryptographically invalid proof or attestation answers `403 INTEGRITY_CHECK_FAILED` with `reason`:
     - `DEVICE_KEY_REQUIRED`: no key, expired or revoked. The app re-enrols once.
     - `DEVICE_PROOF_INVALID`: never answered by re-enrolling.
     - `ATTESTATION_REJECTED` or `CHALLENGE_INVALID`: the app shows "This device can't be verified" and never loops.
   - A Google or Redis outage answers `503`. The request is not served, but the session is not revoked and no fraud signal is recorded: an outage is not evidence against the customer.
   - On refresh and step-up, a failed Play Integrity verdict still revokes the session (B5, unchanged).
5. **Key lifecycle.**
   - One active key per installation. Re-enrolment revokes the previous key (`ROTATED`), and sessions bound to it must sign in again.
   - Keys expire after 30 days and the app re-enrols on demand.
   - The jobs worker revokes keys whose chain serials appear on Google's status list (`STATUS_LIST`).
   - Keys are recorded, never deleted.
   - The consumer API role cannot delete or rewrite keys (migration `0031_device_keys`).
6. **Excluded devices (residual risk accepted).**
   - Excluded: unlocked or custom-ROM devices; devices without Google hardware attestation (most Android 7 launches, non-GMS phones); emulators; devices without Google Play services.
   - Not covered: run-time hooking on a genuine device between Play Integrity checks; Play Protect and device-reputation verdicts, which need Play Console.
7. **Enforcement order.**
   - DEV keeps the stub (`stub` mode; a proof is checked once a session has a key).
   - STAGING and PROD run `play` mode, where the proof is mandatory.
   - Production enforcement waits for the supervised physical-device test. The compatibility matrix is in the study report §11.

## D-140 — Certificate pinning for staging and production app builds · Engineering record (2026-11-16)

1. Staging and production builds of both apps pin the two Google Trust Services root certificates and trust nothing else:
   - **GTS Root R1** (RSA), SHA-256 `D9:47:43:2A:BD:E7:B7:FA:90:FC:2E:6B:59:10:1B:12:80:E0:E1:C7:E4:E4:0F:A3:C6:88:7F:FF:57:A7:F4:CF`;
   - **GTS Root R4** (ECDSA), SHA-256 `34:9D:FA:40:58:C5:E2:63:12:3B:39:8A:E7:95:57:3C:4E:13:13:C8:3F:E6:8F:93:55:6C:D5:E8:03:1B:3C:7D`.

   Both come from pki.goog and are valid to 2036. Local, test and dev builds use the system store.
2. The anchors cover Cloud Run's `run.app` hosts, a Google-managed certificate on a future load balancer (Phase 14) and Cloud Storage's signed URLs. Pinning a root rather than a leaf survives Google's routine leaf and intermediate rotation.
3. Before these pins, `AppConfig.fromBuild` never supplied pins, so every staging or production build refused to start (fail closed). The pins close that gap without weakening the rule.
4. A move away from Google-issued certificates, for example to another CA on a custom domain, requires a new app release with new pins. Phase 14 must check this before any DNS or certificate change.

## D-141 — STAGING acceptance: placeholder terms (D1) and the customer APK download (D2) · Owner decisions (2026-11-17)

1. **D1(a), STAGING terms and policies.** One audited one-off job, run in STAGING only and refusing any other project, published:
   - `legal.documents` version 2: TERMS and PRIVACY at version `staging-acceptance-1`, titled and opening with "STAGING ACCEPTANCE – not legal text";
   - `consent.requirements` version 1: buying, selling and creating each require those two documents.

   Both are `policy.publish` audit entries by `system:p12-staging-acceptance`, with the owner's decision as the reason. The owner's own drafts (D-109, `legal.documents` version 1) are untouched. Nothing was copied from DEV. These are not legal text, and production publishes the reviewed texts (Phase 13/14).
2. **D2(a), customer APK download.** `strading-staging-uniqueid-customer-apk` is the single exception to "no public buckets":
   - It is dedicated and holds only `strading-customer-staging-0.1.0.apk` (SHA-256 `CEAB9EC1…5306737FA`).
   - The organisation enforces uniform bucket-level access, so `allUsers` get `roles/storage.legacyObjectReader`: download by exact name, no listing.
   - The Super Admin APK is never stored there or linked from any customer page; a Terraform validation refuses an "admin" address.
   - Every other bucket keeps enforced public-access prevention.
   - The api gets `STRADING_CUSTOMER_APK_DOWNLOAD_URL` (revision api-00007-cpl, same image digest), and the website's button links to it.
3. Observation for Phase 13: the first readiness probe of a cold api revision can exceed the 2-second limit while the Cloud SQL connector opens its first connection; repeated probes pass.

## D-142 — Phone sign-in uses the invisible in-app reCAPTCHA check · Owner decision and defect fix (2026-11-18, STAGING acceptance)
1. **Defect.** On the owner's phone (motorola edge 60 stylus, Android 16) the STAGING customer APK closed on "Send code" twice (04:09 and 09:13 IST). The crash record: `ActivityNotFoundException` for Firebase's `ACTION_SHOW_RECAPTCHA`. Firebase Auth falls back to a browser reCAPTCHA page whenever its Play Integrity app check cannot pass, and Google documents that this always happens for apps not distributed through the Play Store. The customer app removes that page's `RecaptchaActivity` (D-090/D-092), so the fallback crashed. D-090 had asked Phase 12 to revisit this.
2. **Owner decision.** No browser "I'm not a robot" page, ever. The check must run inside the app. If it cannot run on some phone, no browser page either. No Play Console or Play Store verification is used.
3. **Fix (STAGING, no app change).** Identity Platform's reCAPTCHA Enterprise bot protection for phone sign-in. The Android SDK in the app (firebase-auth 23.2.0, which bundles reCAPTCHA 18.6.1) fetches the configuration and adds an invisible reCAPTCHA token to the code request; with enforcement on, Firebase needs no fallback check.
   - Terraform (targeted apply, 2 added): the `recaptchaenterprise` API and `roles/identitytoolkit.serviceAgent` for the Identity Platform agent (created once through Service Usage `generateServiceIdentity`).
   - Identity Platform `recaptchaConfig` (API call; the Terraform resource does not manage it): `phoneEnforcementState: ENFORCE`, `useSmsBotScore: true`, `managedRules: [{endScore: 0.3, action: BLOCK}]`. Only that block changed (verified against a saved copy). SMS toll-fraud defense is not enabled. Rollback: `phoneEnforcementState: OFF`.
   - Identity Platform created its own reCAPTCHA keys (web, iOS, Android); they are left unedited, as Google advises. The Android key reports `supportNonGoogleAppStoreDistribution: false`, which Google does not allow to be changed; the real-phone test passed with it.
4. **Verified on the phone (2026-11-18 09:39 IST, existing APK, read-only log capture with the owner's OK):** Firebase fetched the reCAPTCHA site key, the SMS arrived with no browser page, the code was accepted, `/v1/auth/verify` 200 (`auth.login` for the website-registered account), the STAGING terms were accepted and the home screen loaded. No crash.
5. **Kept as is.** `RecaptchaActivity` stays removed (the owner's "no browser page"). Phone sign-in therefore depends on the enforcement setting: if it were switched off, Firebase would fall back and the app would close. Phase 14 must apply the same setting in PROD before any phone sign-in (IMPLEMENTATION_PLAN Phase 14).
6. The website and the Super Admin web use Firebase JS 12.19 (reCAPTCHA Enterprise needs 11 or later); their CSPs already allow `www.google.com/recaptcha/` and `www.gstatic.com/recaptcha/`. They are covered by the owner's acceptance test.
7. Separate from the crash: the earlier "Too many attempts" message was Firebase's SMS throttle (`too-many-requests`) on the owner's number after many STAGING codes that day, not the STrading server.

## D-143 — The customer app only signs in; new members register on the website · Owner decision (2026-11-18, STAGING acceptance, change requests #2, #3, #5)
1. **Owner decision.** The app has no registration. New members register only on the STrading website, where the referral link is used. A number with no account is told so **before** any code is sent, in the app (sign-in) and on the website (sign-in and "Forgot password").
2. **Server.** A setting, `app_registration_enabled` (default off), controls it. Off:
   - `POST /v1/auth/start` refuses a number with no account (or a deleted one) with `404 PHONE_NOT_REGISTERED` after the per-phone and per-IP limits and before any nonce, so the app asks Firebase for no SMS;
   - `POST /v1/auth/verify` never returns `REGISTRATION_REQUIRED` (same refusal) and `POST /v1/auth/register` is refused, so a website sign-up ticket cannot create an account through the app;
   - new `POST /v1/web/auth/phone-check` answers `registered: true` or `404 PHONE_NOT_REGISTERED`, limited per IP and per phone (5 per hour); the website calls it before Firebase sends a sign-in or recovery code.
   Settings validation refuses the switch on outside local and test. The local stack turns it on only to create fixture accounts (seed script, the app's end-to-end tests).
3. **App.** The username step is removed. On `PHONE_NOT_REGISTERED` (or an older server's `REGISTRATION_REQUIRED`) the app shows: "No STrading account is registered with this phone number. To join STrading, please register on the STrading website first, using the referral link you received." No code is sent.
4. **Trade-off, accepted by the owner.** Answering "no account" lets someone learn whether a number uses STrading; before D-143 the start step answered the same either way. The exposure is limited by the existing per-phone and per-IP limits, Play Integrity and the hardware key on the app path, and reCAPTCHA on the website. It also stops SMS being sent to numbers with no account.

## D-144 — Pooled resale capacity: STAGING now, production at launch · Owner decision (2026-11-18, change request #13)
1. **Finding.** STAGING used `resale_capacity.model = ITEM_BOUND` with `FEATURE_FLAG_POOLED_RESALE_CAPACITY` off. Under ITEM_BOUND only a resale purchase's lot bounds a listing, so the owner's claimed welcome bonus (₹877, later ₹1,877) gave a maximum listing price of ₹0.
2. **Owner decision.** The bonus must count toward the maximum listing price. So must every manual adjustment, private override and bonus. This applies in STAGING now and in production at launch.
3. **STAGING (done, owner's explicit approval).** An audited one-off job, through the official runtime-config service, set the pooled flag on (version 2), then `resale_capacity.model = POOLED` (version 2). Each change has its audit entry, with the owner's approval as the reason.
4. **What counts under POOLED** (`listings/capacity.py`): purchase lots + manual adjustments not tied to a lot (bonus credits included) + private overrides − consumption − open reservations, floored at zero for the ceiling.
5. **Production (Phase 14).** The same two settings are applied before launch. The code still requires a legal-approval reference to switch the flag on in `prod` (D-032); the owner supplies it. The flag cannot be switched off while the model is POOLED.

## D-145 — Phase 12 is complete · Owner instruction (2026-11-18)
1. **Done.** DEV and STAGING environments, the delivery pipeline and the isolated CI runner; Q-064 Option C (D-139) and certificate pinning (D-140); the Super Admin behind IAP with bootstrap completed; the customer website and APK download (D-141); the owner's STAGING acceptance and change requests #1–#17 (D-142, D-143, D-144), deployed to STAGING from develop `ba66221` (release `d8fb553`); the owner-approved Terms & Conditions and Privacy Policy v1.0 published in STAGING.
2. **Verified.** CI green on the final code; STAGING deploy successful; restore drill (2026-11-15) and rollback drill (2026-11-18) passed; physical-device matrix filled (study §11); customer APK build 2 (SHA-256 `E19D7932…54B967CA`) served by the website and identical to the verified file.
3. **Carried forward.** Phase 13 and Phase 14 items are listed in `docs/reports/PHASE_12_COMPLETION_REPORT.md` §4–§5. Change requests #4 (SMS app hash, owner answer pending) and #18 (in-app update prompt, needed before production) stay open.


## D-146 — One cloud environment is production; Phases 13–14 scope and no added fixed cost · Owner decisions (2026-11-19)
1. **No separate production project (owner).** `strading-staging-uniqueid` is the live environment. Its Terraform name stays `staging` (renaming would rebuild every resource); no user-visible text shows it. The production steps of Phase 14 are applied there: the D-142 reCAPTCHA setting, the IAP programmatic clients, pooled capacity (D-144), the legal texts v1.0, `STRADING_INTEGRITY_MODE=play` with the release certificate, and certificate pinning were already in place from Phase 12. The `run.app` addresses stay; a custom domain is optional later.
2. **No added fixed cost (owner).** The database stays `db-f1-micro` and no instance is kept warm. A measured, costed proposal (a dedicated-core database and one warm file checker, about ₹9,000 a month) was declined. Instead, at no idle cost: the file checker (media-processor) runs up to **3** instances while files wait (was 1); its Pub/Sub wake-ups get **20** delivery attempts (was 5), because during a burst a busy instance answers 429, which counts as an attempt, while the work itself waits safely in the database and is claimed by a running loop. Measured on STAGING: a warm checker handles a file in 0.5–4.6 s; a new instance needs ~25 s to load ClamAV. A Play Integrity quota alert exists in the module but stays off (`play_integrity_quota_alert`) until the owner asks.
3. **Account deletion (Q-022, Q-053 resolved).** No member can delete their own account in the app. Only the owner removes an account, with the owner's tool (`retire-staging-account.ps1`): sign-in identity, phone link and username are released and the account becomes `DELETED`; orders, payments, ledgers and audit records are append-only by design and stay, linked to the retired account. A deleted account's promotional bonus is not usable (the account can never sign in again).
4. **Invite links (owner).** `STRADING_REFERRAL_LINK_BASE_URL` is the website, so the Team tab's "Copy invite link" gives `<website>/r/<code>`, which opens registration with the code filled in. The first member (the owner) registers at the website's main address without a referral.
5. **Change request #18, in-app update prompt.** The remote-config key `app.update` (`PUBLIC_UI`, versioned and audited) holds `latest_version_code` and `minimum_version_code`; `GET /v1/config/public` returns them with the website's download link as `app_update` (or `null`). An app older than the minimum shows only "Update required"; older than the latest, a "new version" banner with Update and Later. "Download update" opens the `.apk` link in the browser (https and `.apk` only); Android asks the member to confirm. The prompt is guidance; the server judges every request on its own merits.
6. **Change request #19.** The customer download is `STrading.apk` (each build replaces it; the bucket keeps earlier builds as non-current versions; served with `Cache-Control: no-cache`).
7. **Phase 13 engineering items:** every refused request's access-log line names its error code (never the message); `X-Forwarded-Proto` is not trusted: the admin web keeps its explicit HTTPS origin list (safer than trusting a header); the Super Admin's Google steps keep requiring the browser's IAP account (recovery switches the IAP account in a new tab, as at bootstrap); Q-066 keeps the current set of endpoints that need a fresh Play Integrity verdict; both apps compile against Android SDK 36 and NDK 27 (target stays 35); an API fuzz test calls every consumer endpoint with malformed input and requires no server error.
8. **Held by the owner or outside parties (not engineering):** a lawyer's review of the Terms and Privacy and of C-017 and the APK-only terms (Q-001, Q-002, Q-009); a professional penetration test (§81); change request #4 (the SMS without the Android app code needs STrading's own SMS provider and the owner's DLT registration in India).
9. **Release (2026-11-19).** develop `50d159b` = main `e3d06b1` is live (deploy run 44425103932). The first live deploy (source `84189e1`) was stopped by the candidate check before serving anyone: a latent Phase 12 bug let the readiness time limit cancel the Cloud SQL connector's one-time key setup on a cold start. Fixed by running readiness probes shielded (PR #56). DAST, fuzzing, load test and the threat and privacy reviews: Phase 13 report. Live checklist: Phase 14 report.

## D-147 — A purchase reward always raises the buyer's selling capacity; reward messages name their amount · Owner decision (2026-11-22)
1. **Finding (STAGING, read-only).** Order `ORD-HC13D1HDW88T` (₹101, licence `PERSONAL_NO_RESALE`) completed correctly: the buyer's `PURCHASE_REWARD` ₹11.26 (6.2 % of ₹101 rounded down + ₹5) is in the reward ledger once; the seller's ₹5 sale reward is in the reward ledger and in the seller's capacity once. But a purchase without a resale right creates no capacity lot (D-049 item 7), so the buyer's maximum listing capacity did not grow and the Balance Record (a capacity history, D-084) showed nothing for the purchase.
2. **Owner decision.** After every successful purchase the buyer's maximum listing capacity grows by the **purchase reward** (₹11.26), never by the price (₹101), also for "Personal use" purchases; the Balance Record shows it in its own row. The seller side is unchanged (it was correct). No other rule changes: a resellable purchase still adds its lot (price + reward, D-049 item 7).
3. **Implementation.** A completed purchase without a lot records a `PURCHASE_REWARD` pool credit equal to its recorded reward, once per order (`credit_capacity`, unique per source). A database guard accepts it only for the order's confirmed, unreversed `PURCHASE_REWARD` entry of the same buyer and amount, a `COMPLETED` order and no lot, so it can never be counted twice. Migration `0032_purchase_reward_capacity` adds the source and credits earlier purchases the same way (audited). The Balance Record names the order and product ("Purchase reward · …"). A refund reverses it, when staff choose, through a buyer capacity correction, exactly as for a lot (D-078 item 2).
4. **Message Box.** "Purchase reward added: ₹11.26" (buyer) and "Sale reward added: ₹5.00" (seller), title and body, from the recipient's own reward-ledger amount, always with paise; once per ledger entry (the existing unique key); never pushed; no capacity figure and nothing about the other party. Earlier messages are kept as they were.

## D-148 — Payment-screenshot OCR is PaddleOCR PP-OCRv6 Medium · Owner decision (2026-11-22)
1. **Engine.** `PP-OCRv6_medium_det` + `PP-OCRv6_medium_rec` (paddleocr 3.7.0, paddlepaddle 3.3.1) replace Tesseract, named explicitly and loaded from the media image, where they are baked in at build time and checked against pinned SHA-256 values; a directory with any other model is refused, and the worker never downloads a model. Pillow decodes the upload; the engine gets pixels. PaddlePaddle 3.3's oneDNN path is off (a CPU bug); the model is the same.
2. **Extraction** (`media/upi_receipt.py`): deterministic, over the engine's lines, boxes and scores — direction (sent or received, from the receipt's own words; phrases naming the other side's app are ignored), payer and payee (a masked UPI ID is never reported as a full one), amount (a dropped or misread rupee sign on the large amount; balances, cashback and offers never count; "Rupees … Only" must agree), the 12-digit UTR (never an app's order or transaction ID), date and time (never the status-bar clock; a date without a year keeps no date), provider signatures for nine apps, status. A value read two ways gets none. No digit is ever "corrected" (the old I→1, O→0 rule is gone, owner rule).
3. **Unchanged:** the stored OCR fields, the matcher and every check (UTR uniqueness, amounts, routes, evidence reuse, integrity, manual review). Any engine failure means `FAILED`, i.e. staff review, never approval.
4. **Reference gate:** the owner's 9 buyer/seller pairs (18 screenshots, 9 UPI apps): 252/252 fields and 9/9 pairs, also inside the built media image with networking off. The dataset stays outside the repository (`strading.tools.ocr_reference_eval`). This proves 100 % on this set only.
5. **Cost:** about 7–10 s per screenshot on CPU (Tesseract: 1–5 s).

## D-149 — The customer website on the branded domain staging.firsttracker.in · Owner decision (2026-11-22)
1. **Owner choice:** Firebase Hosting serves the website (the same page and assets) on `staging.firsttracker.in`; the page calls the API directly. Reason: Cloud Run domain mapping is not available in asia-south1, a Hosting rewrite to Cloud Run would make every visitor appear as Hosting's address (breaking the per-IP limits), and a load balancer costs about ₹1,500–1,800 a month. `firsttracker.in` itself is reserved and untouched.
2. **API:** CORS only for `/v1/web/*`, only for the configured origins (the branded domain and the Hosting site's own address), no credentials; a preflight is answered before maintenance and limits. Referral links come only from `referral_link_base_url`, never from a request's Host header; they move to the branded domain once it is verified and has its certificate.
3. **Firebase:** the Hosting site `strading-staging-web` and the custom domain are Terraform resources; both hosts are Firebase authorised domains (Terraform owns that list). The web OTP SMS names the hosting domain where Firebase fills in `%APP_NAME%`; the sender and the rest of the SMS are Firebase's and are not customisable.
4. **DNS:** the owner adds the records Terraform outputs (`website_dns_records`) at Hostinger; Claude never changes DNS.
5. **Name (owner, 2026-11-22, the same day):** `strading.firsttracker.in` replaces `staging.firsttracker.in` (this environment is also production, D-146). The owner added the CNAME `strading` → `strading-staging-web.web.app` at Hostinger; Terraform replaced the custom domain and updated the API's allowed origins and the Firebase authorised domains. `staging.firsttracker.in` is no longer used.

## D-150 — A purchase's price also raises the buyer's selling capacity (amends D-147) · Owner decision (2026-11-22)
1. **Owner correction.** D-147 added only the purchase reward (₹11.26) for a purchase without a resale right. The owner's rule: after every completed purchase the buyer's maximum selling capacity grows by **price + reward** (₹101 + ₹11.26 = ₹112.26), also for "Personal use" purchases, exactly as a resellable purchase's lot already does (D-049 item 7, D-065). This supersedes D-147 item 2's "never by the price" and amends D-049 item 7 for purchases without a resale right: they still create no lot and give no right to resell the bought item; only the pooled capacity grows. Every user, every future purchase, and every earlier one.
2. **Balance Record.** Two Income rows for the order, like a lot's: "Purchased {product}" (Buy) +₹101.00 and "Purchase reward · {product}" (Reward) +₹11.26. The Sell screen's maximum uses the same capacity. The seller side is unchanged.
3. **Message Box.** Unchanged (D-147 item 4): only "Purchase reward added: ₹11.26"; the price is never a message.
4. **Implementation.** A separate `PURCHASE_PRICE` pool credit equal to the order's amount, once per order; a database guard accepts it only for a `COMPLETED` order of the same buyer, at its exact amount, without a lot. Migration `0033_purchase_price_capacity` adds it and credits earlier purchases the same way (audited). A refund reverses it, when staff choose, through a buyer capacity correction, as for a lot (D-078 item 2). No app change (the app shows the server's row text and category).

## D-151 — Payment verification: UTR, amount, date and time first; the same two accounts at most 2 orders a day · Owner decisions (2026-11-23)
1. **Finding (STAGING, ORD-BHQE382SD265, ₹111, Google Pay on both sides).** OCR read everything correctly (UTR, ₹111.00, date, time, status). Verification stopped on (a) `OCR_PAYEE_UPI_MISMATCH`: Google Pay masks UPI IDs from the left (`••••busi@okaxis`) and OCR dropped the mask, while the instruction's masked form keeps the first two characters (`su***@okaxis`), so the same UPI ID could never agree; and (b) `RECIPROCAL_TRADE`: the owner's two test accounts had traded in the other direction before. The Super Admin app showed the screenshot amount as raw paise (`11100`).
2. **Owner rule (supersedes D-060/D-080 item 4 where they differ).** The decisive facts are the UTR typed by both parties (and shown on at least one screenshot, none contradicting it), the amount the buyer typed against the order, and the transaction date and time, together with the security controls (UTR and evidence reuse, integrity, self-trade, related accounts, circular trading, a failed transaction, account standing, deadlines, a seller's non-receipt statement). Every other screenshot difference is recorded as a `NOTE` for staff and never blocks: payee and payer names and UPI IDs, the amount on the buyer's screenshot, an unreadable seller amount, the route an app names. **Seller protection (owner's choice):** when the seller's own screenshot shows an amount, it must equal the order amount; otherwise the payment is held.
3. **Same two accounts (owner).** An occasional trade between the same two accounts is never blocked: `RECIPROCAL_TRADE` and `REPEATED_PAIR` become non-blocking signals (recorded for staff). Instead the same two accounts may place **at most 2 orders a day** between them, in either direction (Indian calendar day; cancelled, expired and rejected orders do not count); a third Buy is refused with `PAIR_DAILY_LIMIT_REACHED` (409, "You can trade with this member at most 2 times a day. Please try again tomorrow."), serialized per pair. Circular trading (A → B → C → A) still blocks.
4. **Fixes.** A UPI ID read from a screenshot is compared by its handle only (apps show only its end). The admin API returns the screenshot amount in the money shape (`₹111`). Orders already held (ORD-BHQE382SD265) are decided by SUPER_ADMIN in the review case as before.

## D-152 — The website's Telegram button opens the owner's community link · Owner decision (2026-11-23) — amends D-136 item 3, resolves the Telegram part of Q-075
1. **Link (owner):** `https://t.me/+nNQZxunrKCE0Y2Zl`, the owner's public Telegram community invite (not a secret).
2. **Website:** the "Join Our Community" button is now an enabled link to it, opening in a new tab (`target="_blank"`, `rel="noopener noreferrer"`, so neither the page nor an invite code in `/r/<code>` is passed to Telegram). No script handler; the CSP is unchanged (it does not restrict link navigation). White text on a darker Telegram-blue gradient for ≥ 4.5:1 contrast; no motion under reduced-motion.
3. **Still open in Q-075:** the customer APK download (`STRADING_CUSTOMER_APK_DOWNLOAD_URL` stays unset until a signed customer APK exists, D-089).

## D-153 — Super Admin: deciding an order after the seller's window closed, copyable IDs, balance adjustments without a case · Owner decisions (2026-11-24) — amends D-059 item a and D-119 item 2 for this one case; amends D-039/D-084 Method 1's required case and reason
1. **Seller window closed without evidence (owner: "let me complete it").** When the D-119 late window has closed (`SELLER_EVIDENCE_WINDOW_CLOSED`) and the seller has no accepted evidence, SUPER_ADMIN may decide the open case from Payment review: **Verify** with the amount received (never below the order amount) completes the order through the usual §56 finalization (step-up, idempotent, audited with `seller_evidence_waived: true`); **Reject** ends it. The order first moves `AWAITING_SELLER_EVIDENCE → VERIFYING → UNDER_REVIEW` (the D-055 table); the frozen settlement stays frozen until the decision. The buyer gets the licence, purchase reward and capacity as usual; the seller gets **no ₹5 sale reward and no +0.1 recovery**, and the late penalties already applied stay. Before the window closes nothing changes: such an order still cannot be approved. Migration `0034` lets `core.guard_order` accept this one move, only outside the consumer API and only with the window-closed event; every other rule is unchanged.
2. **Copyable IDs (Super Admin app).** Every public ID (`USR-…`, `ORD-…`, `CASE-…`, …) in lists, cards and record details has a copy button.
3. **Record an Adjustment (Method 1).** The case or ticket ID and the message are **optional**. A message is shown to the user with that row in their Balance Record ("Update from STrading: …"); without one the row shows only the standard description and the amount. Stored as `ledger.resale_capacity_adjustments.user_note` (≤ 500 characters); `ledger.adjustments.case_ref` may be empty (migration `0034`). Everything else about adjustments is unchanged (SUPER_ADMIN only, step-up, recorded and shown in the admin history).
4. **"Settle a refund obligation"** is unchanged; its refusal now says how much the user owes and points to Record an Adjustment for changing a balance.

## D-154 — The website's Telegram link replaced, and the username rule explained on the website · Owner decisions (2026-11-25) — amends D-152 item 1
1. **Telegram (owner):** the button now opens `https://t.me/+ECFGOe8BAiBiY2M1`; the previous link (D-152) is removed. Nothing else about the button changes.
2. **Username on the website (owner's report: "Request is invalid"):** the page states the D-043 rule under the Username field, checks it before sending with a specific message (spaces, too short, must start with an English letter, allowed characters), and shows the rule when the server refuses `body.username`. The rule itself is unchanged; the server still decides.

## D-155 — Tutorial, Telegram in Customer Care, payment page copying, destination names, a one-hour listing time and the third buyer cancellation · Owner decisions (2026-11-26, change requests #20–#24, #26–#28) — amends D-122 item 2 (48 hours → 1 hour), D-109 item 4 (a third cancellation ends the listing), §88 for the seller's own destinations, and the order page's FLAG_SECURE for the QR route
1. **Telegram in Customer Care (#20).** Above "New ticket" a Telegram button in the website's style opens the community link. The link comes from `GET /v1/support/help-resources` (`community_url`): the remote config `support.community_link` (SUPER_ADMIN, `https://t.me/...` only) or the D-154 link. The app opens only `https://t.me` links.
2. **Tutorial (#21, owner's later change the same day).** Not in Customer Care: a floating "Tutorial" button at the bottom right of Home, with a red dot while the tutorial's `content_version` is unread. Its menu: "Mark as read", "Hide for now" (back when the app is opened again) and "Remove permanently" (asks "Do you want to remove the tutorial permanently?"). New content brings a removed button back once, with the dot (owner's choice); there is no other way to open the tutorial (owner). The read and removed versions are kept per account on the phone only. Tapping opens a full-screen overlay like the welcome bonus: the page behind stays faintly visible, blurred and dimmed, around the card, and a tap there closes it. Up to three parts (slots 1–3), each a heading with an optional text (≤ 4,000 characters) and an optional MP4 video (≤ 300 MiB); a part exists only once SUPER_ADMIN gave it text or a video, in the Super Admin app (Control → Tutorial). Members swipe between parts; no grid. Videos go from the Super Admin's phone straight to the private bucket `<project>-tutorials` through a 30-minute signed PUT; admin-api checks the stored object (exists, size, `ftyp` signature) before showing it; members stream it on the native player from a one-hour signed GET; nothing is downloaded or saved. Every change needs a fresh step-up and is audited (`tutorial.*`). Table `core.tutorial_items` (migration `0035`). A video is not virus-scanned: only SUPER_ADMIN uploads, and it is only ever played.
3. **"Listing approved" (#22).** An automatic approval (D-118 item 4) sends the message with no link (no arrow); a SUPER_ADMIN decision keeps the link to the product.
4. **Buying while another buyer holds the listing (#23).** Unchanged server rule (one row-locked transaction; the second buyer gets `ORDER_ALREADY_LOCKED`). Added: an open product page re-checks every 5 seconds and greys out "Buy now" ("Another member is buying this item right now."), and BUY refreshes itself every 30 seconds while on screen near the top.
5. **Third buyer cancellation (#24).** A buyer's cancellation returns the listing to BUY as before; at the listing's third buyer cancellation (policy `listing.buyer_cancellations` v1 `{ends_after: 3}`; a 29-minute expiry is not a cancellation; any buyers) the listing ends (`BUYER_CANCELLATIONS`), its reserved capacity returns, and the seller gets "Listing ended" with the reason most buyers chose, or every reason when none leads.
6. **One hour for sale (#24, amends D-122 item 2).** `listing.lifetime` v2 `{for_sale_hours: 1}`. The hour counts from `core.listings.for_sale_since`: publication, then every released hold (a cancelled or expired order) restarts it. Listings for sale at migration `0035` got a fresh hour from the release. The end reason is now `UNSOLD_TIMEOUT` (older rows keep `UNSOLD_48H`).
7. **Payment page (#26).** "Amount to pay" has its own copy button (rupees, paise only when present, as UPI apps accept). A QR has "Save QR to phone" (Pictures/STrading; Android 9 and older ask for storage once). When the buyer chose the QR route the page is not under FLAG_SECURE, so it can be screenshotted (owner); the other routes stay protected. Beneficiary name, account number, IFSC and UPI ID already had copy buttons. No "Open UPI app" button (owner).
8. **Destination names and full details (#27, amends §88 for the owner only).** `GET /v1/payment-destinations` returns the seller's own full account number and UPI ID (`account_number`, `upi_vpa`; the masked fields stay for older apps) and the seller's own name `label` (≤ 40 characters), set at creation or with `PATCH /v1/payment-destinations/{id}` (audited `payment_destination.renamed`). Listing pickers show the name. Buyers still see only their order's frozen instruction.
9. **No cancel while a buyer pays (#28).** The server already refused it; the app no longer shows "Cancel listing" on a LOCKED listing and says "A buyer is paying for this listing. It can't be cancelled now."
10. **Not built (#25).** Undisclosed demo listings shown as real were declined by Claude (they mislead buyers); a clearly labelled version was offered to the owner.
## D-156 — Less server storage: products end with an unsold listing, Delete in My products and Owned Things, automatic download, and seller conduct review cases · Owner decisions (2026-11-26, change request #29) — amends D-099 (retention now has a product-ending flow; resolves Q-069 for seller-ended products), D-155 item 5 (the third buyer cancellation also ends the product) and the D-122 one-hour end
1. **A listing that ends unsold ends its product (owner: "all rules the same").** When an ORIGINAL listing ends with nobody having bought it — the seller's own cancel, the one-hour end, or the third buyer cancellation — its product is retired (`core.products.status = 'RETIRED'`, `retired_at`, `retired_reason`). The seller sees a warning before cancelling; to sell it again he uploads it again. Message Box: `LISTING_ENDED_UNSOLD_DELETED` / `LISTING_ENDED_CANCELLATIONS_DELETED` (a RESALE listing keeps the plain texts). A report-upheld cancel (staff) does not retire. A RESALE listing never retires the product: it belongs to its creator.
2. **Retired is not removed.** `RETIRED` ends the product for its creator only (gone from My products, never listed by him again). Everyone who bought it keeps their Owned Things, certificate, reviews and resale right (`LIVE_PRODUCT_STATUSES = APPROVED, RETIRED` in BUY availability, resale gate, capacity lots, finalization, reviews and reports). `REMOVED` stays the platform take-down, which also stops access.
3. **Delete in My products.** `POST /v1/products/{id}/delete` retires a product with no open ORIGINAL listing (`can_delete` in the product list and detail); with an open listing the answer is 409 "Cancel the listing; that deletes it too". The database function `core.retire_product(product, seller, reason)` re-checks creator, state and open listings.
4. **Drafts.** An unfinished draft (`DRAFT`, never submitted) is retired 24 hours after its last change (`product.drafts` v1 `{expire_hours: 24}`, order-jobs worker).
5. **Files leave the server (amends D-099 retention).** The retention pass treats `RETIRED` as ended: the original is deleted once no open listing or order, owed delivery or resale right still needs it (a buyer with a resale right keeps it on the server for his next buyer, as before). The previews of a retired product nobody ever bought are deleted too. Records, hashes and history are never deleted.
6. **Automatic download (#29 "why doesn't it come to the phone").** While the app is open and online it fetches every owed item by itself, one after the other, through the same verified encrypted delivery (D-099): at start, on return to the app, after a purchase completes and on every library refresh. A failed item waits for the next start; nothing a buyer paid for is ever deleted before it reached the phone. "Get on your phone" stays as the manual fallback.
7. **Delete from this phone (Owned Things).** Removes the phone's copy only, after "Delete from this phone? You can't get it back. Your licence, certificate and purchase history stay." The app remembers the deletion per account and never fetches that item again (re-delivery stays Q-068); the licence, certificate and resale right stay.
8. **Seller conduct review cases.** Listing and cancelling are free, but (a) the **10th cancellation by the seller himself in a row** with no sale in between (`listing.seller_cancellations` v1 `{review_after: 10}`; the one-hour end and the third-buyer-cancellation end never count; a sale or a decided case starts the count again) and (b) a listing **refused by the 30-per-hour limit** (the 31st is refused as before; `core.listing_rate_overflows`) open a non-blocking `RiskReviewCase` (subject USER, `LISTING_CANCEL_PATTERN` / `LISTING_CREATE_RATE`) for SUPER_ADMIN. Decision `POST /v1/admin/risk-reviews/{case_id}/conduct-decision` (step-up): **WARN** (Message Box alert `LISTING_CONDUCT_WARNING`), **BLOCK** (the reversible `BLOCKED` status) or **GIVE_FREE** — after one "give free" that account is never flagged for that pattern again. Seller-cancel history rows now record the real previous status (they recorded `CANCELLED → CANCELLED` before; older rows are not counted).

## D-157 — Malware scanning stays and does not stop when ClamAV publishes nothing; faster processing · Owner decision (2026-11-27) — amends D-127 item 5 (signature age) and D-034

On 2026-11-27 every STAGING upload stopped for about an hour. ClamAV had published no daily signatures since 2026-11-25 06:26 UTC (a US holiday). The media processor refused signatures older than 48 hours and so would not start, although the mirror held ClamAV's newest release. The owner chose to **keep the scanner** ("Keep the scanner and finish the lasting fix"), and **the scanning must be fast**.

1. **Newest release counts.** Signatures past the age limit are accepted when the private mirror confirmed in the last 24 hours that they are ClamAV's newest daily release. After every successful `freshclam`, the `clamav-mirror` job (every 6 hours) writes `mirror-status.json` (`checked_at`, `daily_version`). An absent, unreadable, old or future confirmation, or a mirror holding a newer version than the one loaded, gives no such acceptance (fail closed). The log line `clamav_signatures_newest_release` (WARNING) records each use; it does not page.
2. **Age limit 7 days.** `STRADING_CLAMAV_MAX_SIGNATURE_AGE_HOURS` = 168 (the settings default too; ClamAV's own "outdated" threshold) applies only without a fresh confirmation, i.e. when the mirror job itself is failing. That failure still alerts (`clamav_mirror_update_failed`, `clamav_signatures_stale`).
3. **Mirror hygiene.** The mirror job removes signature files that `freshclam` replaced (an old `daily.cvd` beside a newer `daily.cld` stayed in the bucket).
4. **Speed.** The ClamAV scan now runs **at the same time** as the fingerprints and the preview (the image work in a thread). A scan rejection or error always wins, and nothing derived from a file is stored unless its scan is clean. The original and its preview upload together.
5. **Measured, not guessed.** Each processed file logs `media_timings` (milliseconds for download, validate, scan, derive, evidence, store and finalize, plus the total; no content). Before this change: instance start-up 10–15 s (signature loading), about 5–7 s per photo. Keeping an instance warm (no start-up wait) was offered to the owner as a cost decision and is not part of D-157.


## D-158 — The fraud-risk check never holds a listing · Owner decision (2026-11-27), owner change request #30 — amends D-076 item 5, D-077 (the `FRAUD_RISK` listing control) and D-121

The owner's new listings on STAGING were all frozen as "fraud risk". The cause was one `RECIPROCAL_TRADE` signal (HIGH; two test accounts bought from each other): one HIGH signal makes a seller HIGH for the 30-day signal window, and the earlier rule held every listing of a HIGH seller (`FROZEN`, plus a blocking `FRAUD_RISK_HIGH` case for SUPER_ADMIN). The owner asked to remove it ("why my users will stay") and chose **"never freeze listings"** over removing the signals entirely.

1. **No hold.** The listing check still classifies every listing (price anomaly, price jump, stolen-content matches and the seller's signals) and records the result and its evidence in `listing_risk_assessments` for SUPER_ADMIN. The `FRAUD_RISK` control **always passes**, and no `FRAUD_RISK_HIGH` case opens. Fraud signals are still recorded, and other rules that use them are unchanged. Nothing in the consumer app shows a risk label.
2. **Earlier holds released.** At the start of every `listing-checks` run, each open `FRAUD_RISK_HIGH` listing case is closed (`RESOLVED`, decision `RELEASED_NO_RISK_HOLD`, decided by `D-158`, audited as `risk.listing_hold_released`). When the fraud check is what holds the listing (last status event `CONTROL_FAILED` and `FRAUD_RISK` failed), `FRAUD_RISK` is recorded as passed and the behaviour and blocking-case controls are checked again. The listing is published only if they pass too; a staff freeze is never undone.
3. **The behaviour-restriction and blocking-case controls are unchanged.** A restricted seller, or an open blocking moderation, copyright or report case, still holds a listing.
4. **Less noise for SUPER_ADMIN.** `GET /v1/admin/fraud` leaves out LOW signals (for example `SESSION_NETWORK_CHANGED`, which a phone moving between Wi-Fi and mobile data raises) unless the `severity` filter asks for LOW.
