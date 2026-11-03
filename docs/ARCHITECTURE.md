# STrading — Architecture

This document is derived from `STrading.pdf` §1, §2, §16, §44, §45, §56–§58, §61, §69–§73 and §83–§88. Engineering choices that fill gaps reference [DECISIONS.md](DECISIONS.md). **Nothing in this document has been built or provisioned.**

---

## 1. Guiding principles

1. **The backend is the only authority** (§1, §91). The Android app and the admin web app are presentation layers. Every price, reward, commission, capacity, entitlement, ownership, verification and fraud decision is computed and stored server-side.
2. **Assume every client is compromised** (§46). The client holds no secrets and no privileged logic, and nothing it claims is trusted.
3. **Ledgers are the source of truth** (§52). Financial and quasi-financial values are append-only entries. Balances are derived.
4. **One transaction per authoritative change** (§56), with idempotency (§57), and an outbox for side effects (§58).
5. **Least privilege everywhere** (§69, §70): service accounts, DB roles, buckets and admin roles.
6. **Manual payment now, abstractions for later** (§87, §88, §90). Business logic depends on `TransactionVerificationService`, `PaymentProvider`, `PayoutProvider` and `BillingRouter` interfaces, never on provider SDKs.

---

## 2. System context

```
                        ┌──────────────────────────────┐
  Buyer / Seller ─────▶ │  Android app (Flutter)        │  untrusted client
                        └──────────────┬───────────────┘
                                       │ HTTPS (TLS, pinned) + Play Integrity + rotating tokens (no device binding in V1, D-065)
  Staff (admins) ─────▶ ┌──────────────▼───────────────┐
  (PC / phone browser)  │ External HTTPS Load Balancer  │  Cloud Armor (WAF, rate rules)
                        │  + Identity-Aware Proxy (admin│
                        │    host only)                 │
                        └──────┬──────────────┬────────┘
                               │              │
                  ┌────────────▼───┐    ┌─────▼──────────┐
                  │ api (Cloud Run)│    │ admin-api      │   separate services & service accounts
                  │ FastAPI        │    │ (Cloud Run)    │
                  └───┬───────┬────┘    └──┬─────┬───────┘
                      │       │            │     │
         ┌────────────▼┐   ┌──▼────────────▼┐  ┌─▼──────────────┐
         │ Cloud SQL   │   │ Cloud Storage   │  │ Memorystore    │
         │ PostgreSQL  │   │ (private        │  │ Redis (rate    │
         │ (private IP)│   │  buckets only)  │  │ limits, cache) │
         └──────┬──────┘   └────────▲────────┘  └────────────────┘
                │ outbox           │
         ┌──────▼──────┐    ┌──────┴──────────┐   ┌──────────────────┐
         │ dispatcher  │──▶ │ Pub/Sub topics   │──▶│ workers (Cloud Run)│
         └─────────────┘    └─────────────────┘   │ • media-processor │
                ▲                                  │ • notifier (FCM)  │
         ┌──────┴──────┐                           │ • fraud-scorer    │
         │ Cloud Tasks │  per-order timers ───────▶│ • timers/behaviour│
         │ Cloud       │  sweeper jobs             │ • certificates    │
         │ Scheduler   │                           └──────────────────┘
         └─────────────┘
  External: Firebase Auth / Identity Platform (phone OTP) · FCM · Play Integrity API ·
            Secret Manager · Cloud KMS · Cloud Logging/Monitoring/Error Reporting
```

**Never** do any of the following:
- connect the app directly to Cloud SQL (§2)
- connect the UI to Firestore or Cloud SQL for protected data (§61)
- give the client public bucket URLs (§30, §72)

---

## 3. Components

### 3.1 Android app (`/mobile`, Flutter) — §2, §61, D-002
- **Structure (§61):** `lib/core/{config,networking,security,errors,storage,routing,theme}` and `lib/features/{auth,home,marketplace,product,checkout,sell,licences,rewards,team,support,profile,notifications}`. `owned_things` and `behaviour` are proposed as extra feature modules for §30 and §21A.
- **Flow:** UI → Controller/ViewModel → Repository → API client → HTTPS → backend.
- **Security modules** (Kotlin platform channels where needed, D-019):
  - Keystore-backed token and key storage
  - Play Integrity token acquisition
  - certificate pinning
  - `FLAG_SECURE` viewer screens
  - encrypted content cache and data source
  - no exported components except the launcher and verified App Links for referral links (D-069)
- **Release build (§46):** R8 obfuscation, resource shrinking, no debug symbols shipped, no secrets. The only embedded config is public Firebase client configuration and API base URLs, neither of which is secret.
- **State handling (§62):** every async screen models INITIAL/LOADING/SUCCESS/EMPTY/ERROR/RETRY. Payment screens always re-fetch the authoritative order state.
- **Offline (§30, D-071):** the Owned Things entry stays visible and everything else shows an offline state. Opening content requires online authorization; V1 has no offline viewing.

### 3.2 Consumer API (`api` service) — §2, §49, §59
- FastAPI app, stateless, horizontally scaled on Cloud Run with ingress limited to the load balancer.
- **Layers (§2):**
  1. **Router** (Pydantic request/response models, no business logic)
  2. **AuthN dependency** (validates the app access token, loads the session and user)
  3. **AuthZ** (a policy check per endpoint plus object-level ownership checks, §50)
  4. **Service layer** (domain rules, transactions)
  5. **Repository layer** (SQLAlchemy, parameterized)
  6. PostgreSQL
- **Cross-cutting middleware:**
  - `request_id` generation and propagation (§86)
  - structured logging with masking (§68)
  - request-size limits
  - rate limiting (D-028)
  - idempotency-key handling (§57)
  - a uniform response envelope (§60)
  - an exception mapper that never leaks stack traces or SQL (§49, §60)

### 3.3 Admin API (`admin-api` service) and Admin Web (`/admin-web`) — §35–§39, D-013
- A separate Cloud Run service, service account, hostname and frontend. Consumer tokens are never accepted.
- Identity-Aware Proxy + admin login (password + MFA) + RBAC + step-up for sensitive actions + short session timeout (§36).
- Includes the super admin bootstrap, login and recovery (D-011, D-082), admin invitations (D-012, D-083 item 1), sessions for the web and the separate Android Super Admin app (D-083 items 3 and 4), SUPER_ADMIN-only staff actions with no second approval (D-080; ADMIN permissions are delegated later), remote config and feature flags (§39, D-032) and audit log viewing (§67).
- It shares the domain/service package with `api`, so business rules are not duplicated. It only exposes admin use cases.
- **Built in P10 (D-087):** `strading.admin_api` (129 operations under `/v1/admin`, plus health) on the `strading_staff` database role (a member of `strading_admin`; the only role that reads the staff identity tables of migration 0014); staff identity, sessions, flows, invitations, recovery and the central capability checks in `strading.staff`; the admin web (`admin-web/`, React + TypeScript + Vite) served by admin-api from the same origin with a strict CSP, so the session cookie never crosses origins and no CORS is configured. Locally: Compose service `admin-api` on `127.0.0.1:8001` and `npm run dev` in `admin-web/` (proxied). IAP verification and the Secret Manager delivery of the bootstrap token arrive in P12; until then staging and prod keep admin-api unavailable.

### 3.4 Workers — §2, §16, §17, §44, §58, §73, §80
| Worker | Trigger | Responsibility | Access (least privilege §70) |
|---|---|---|---|
| `dispatcher` | outbox polling / DB notify | publish `outbox_events` to Pub/Sub | read/update `ops.outbox_events`; publish |
| `media-processor` | until P12: polls the outbox and claims `upload.received` idempotently (D-048); from P12: Pub/Sub `upload.received` | magic-byte type checks against the `uploads.rules` policy, size checks, SHA-256, ClamAV scan, fingerprints, previews, copy to the approved bucket (D-034, D-047). From P6, for payment evidence: perceptual hash, Tesseract OCR and the screenshot integrity analysis (D-060, D-063). From P9: support/report attachments and refund evidence under the `support_attachments` and `additional_evidence` limits, with an audit entry for every outcome (D-078, D-079) | its own DB role and identity; read quarantine; write processed buckets; write processing results only |
| `order-jobs` (P6) | until P12: a local polling loop (`python -m strading.jobs.worker`, compose service `order-jobs`); from P12: Cloud Tasks + Scheduler (D-014) | order expiry after 29 minutes, evidence acceptance, seller-evidence timer steps, automatic verification (once per order) and finalization, opening review for help requests (D-055, D-056, D-060, D-068) and the automatic amount-only mismatch review (D-078 item 3) | the admin DB role; each unit of work is its own transaction with the order row locked (`SKIP LOCKED` batches); P7: no commission job (a commission is credited in the finalization transaction, D-080 item 5) and no first-1000 job (it is claimed in the consent transaction, D-075); P9: the notification passes (`strading.notifications.jobs`, see `notifier`) |
| `notifier` | until P12: a pass of the order-jobs worker (P9, D-079) that projects the outbox and the behaviour and reward ledgers into `core.notifications` after a watermark, then delivers push through `ops.notification_deliveries` (logged by `LoggingPushSender`, no Firebase); from P11/P12: Pub/Sub `notification.*` and FCM | write the Message Box row once per source (idempotent) and send push only for the channel-policy events: payment verified, payment evidence submitted, payment failed, product sold (D-026, D-078) | notifications tables; FCM from P11/P12 |
| `timers` | Cloud Tasks (per order) + Scheduler sweeper | seller evidence 12 h / 48 h / +24 h rules, lock expiry, commission confirmation delay | orders, behaviour, settlement tables |
| `fraud-scorer` | Pub/Sub order/listing/referral events | compute risk signals and cases (§40–§43, §75) | fraud tables, read-only views of orders/referrals |
| `certificates` | — | **Not built (D-074):** the API renders the licence certificate on request behind a short-lived grant; nothing is stored in a bucket | — |
| `referral-accountability` | Pub/Sub `user.status_changed` | evaluate the thresholds of D-024 and create cases | referrals read, cases write |

### 3.5 Data stores
- **Cloud SQL PostgreSQL** (§2, §69): private IP only; IAM DB auth (D-022); separate DB roles for app, admin, migration and read-only reporting; automated backups + PITR; encrypted backups; connection pooling; Alembic migrations. Schemas are `core`, `ledger`, `audit`, `ops` (D-025). The model is in [DATABASE_MODEL.md](DATABASE_MODEL.md).
- **Cloud Storage** (§44, §72): private buckets only, uniform bucket-level access, public access prevention enforced, versioning on critical buckets (§83).

  | Bucket (per env) | Contents | Writers | Readers |
  |---|---|---|---|
  | `uploads-quarantine` | raw uploads via signed PUT URLs (product files, rights evidence, payment evidence) | client (signed URL only) | media-processor |
  | `uploads-approved` | scanned and approved originals | media-processor | api (to create delivery sessions) |
  | `product-previews` | reduced previews (no watermark while Q-034 is deferred) | media-processor | api (short-lived signed GET) |
  | `product-files` | production product files | media-processor | api content-session issuer |
  | `payment-evidence` (proposed: evidence is kept separate from product files) | buyer/seller screenshots, additional evidence | media-processor (after scan) | admin-api (SUPER_ADMIN; 5-minute signed URLs, audited views) |
  | `generated-certificates` | not used (D-074: certificates are rendered on request) | — | — |
  | backups/archives | DB exports, audit digests | backup jobs | restricted operators only |

- **Memorystore Redis** (§2, "only where useful"): rate-limit buckets, short-lived nonces and caches of public config. **Never** the source of truth for locks, balances or sessions.

### 3.6 Identity and security services
- **Firebase Authentication / Identity Platform:** phone OTP on the client (D-005).
- **Play Integrity API:** device/app attestation verified server-side. Under APK-only distribution (D-089) its behaviour for an APK not installed from Google Play is unresolved (Q-064).
- **Cloud KMS:** envelope-encryption keys (phone numbers, bank account numbers) and asymmetric JWT signing keys.
- **Secret Manager:** HMAC keys, any unavoidable passwords, the bootstrap token and third-party keys (§71).
- **Cloud Armor:** WAF and rate rules. **IAP:** admin host.
- **Cloud Logging / Monitoring / Error Reporting** with separate log sinks: application, security, payment, audit and fraud (§68).

---

## 4. Key interaction flows

### 4.1 Sign-in / registration (§3, D-005)
```
App → POST /v1/auth/start {phone}                      → rate-limit, normalize E.164, nonce
App ↔ Firebase Auth (OTP SMS)                          → Firebase ID token
App → POST /v1/auth/verify {firebase_id_token, nonce, client}
      API: verify ID token (Google keys; emulator locally) → phone from token → HMAC lookup hash
           → existing user? create user_session, issue access JWT (KMS-signed) + rotating refresh token
           → new phone?     no account yet; return {registration_required, signup_ticket}
App → POST /v1/auth/register {signup_ticket, username, client}     (new phones only, D-043; the confirmed deep-link `referral` in P7, D-069)
      API: one transaction: INSERT user (UNIQUE phone_lookup_hash, UNIQUE citext username)
           + auth identity + user_session → issue tokens
App ← {access_token, refresh_token, user summary}
```
Every call above also sends the Play Integrity token in the `X-Integrity-Token` header, not in the body. `client` is `{installation_id, platform, app_version}`, used for the session list and device signals only. Refresh tokens last 30 days from each rotation, rotate on every use, and reuse revokes the session family (D-042). The device-key binding (`device_pubkey`) is part of D-004 and is added only if D-004 is approved.

### 4.2 Listing creation (§13, §28, §44, §76)
```
POST /v1/products (draft) → POST /v1/uploads (signed PUT URL to quarantine)
→ client uploads bytes directly to GCS quarantine
→ POST /v1/products/{id}/versions {upload_id} (claims the upload; outbox upload.received)
→ media-processor: validate type/size → SHA-256 → ClamAV → fingerprints → preview → approved bucket
→ POST /v1/products/{id}/rights-declaration (+ /rights-evidence for LICENSED_RESALE)
→ POST /v1/products/{id}/submit → moderation queue → staff approval
    (P5: a service-layer use case with internal staff authorization, no endpoint; P10: admin API; D-049 item 5)
→ POST /v1/listings/resale-preview while the price is typed returns the effective maximum
    ("You can currently list this product up to ₹X"); POST /v1/listings creates the DRAFT; the maximum is
    = min(policy maximum ₹10,000, available capacity); minimum ₹101 (D-049 item 12)
→ rights gate: ORIGINAL needs moderation eligibility; RESALE needs the 7-condition check on the seller's
    licence and no second content moderation (D-049 item 6); implemented controls record real results,
    P8 controls record PENDING_CONTROL (never "passed", D-049 item 9)
→ POST /v1/listings/{id}/publish: one transaction re-checks the gates and reserves capacity (D-015)
    → PENDING_CONTROLS while any P8 control is pending (not discoverable, D-051 item 3), or PUBLISHED
      once the P8 listing checks (order-jobs, fraud.listing_checks) record every control
      as passed (record_control_results); HIGH risk or a blocking case holds it FROZEN for review
→ GET /v1/listings (discovery): available listings only; price band filter; newest / price_asc /
    price_desc; server-side (D-052)
```
State machine and reservation rules: DATABASE_MODEL §5. There is no payment-destination step in P5 (D-049 item 8).

### 4.3 Purchase with manual payment (§14–§18, §56, §63)
```
POST /v1/orders {listing_id, payment_route} (Idempotency-Key)            — as built in P6 (D-063)
  txn: BillingRouter → MANUAL_EXTERNAL (fails closed if the provider flag is on),
       P5 hold_listing (PUBLISHED → LOCKED for 29 minutes, exactly one buyer wins),
       first healthy destination of the chosen route among the listing's offered ones
       → manual_payment_instructions (ciphertext snapshot, amount, order_id),
       reward snapshot, provisional settlement PENDING_BUYER_EVIDENCE (D-061),
       status AWAITING_BUYER_EVIDENCE, outbox(order.created)
GET /v1/orders/{id}  → exact instruction for the buyer while it awaits payment (masked otherwise)
Buyer pays externally
POST /v1/orders/{id}/evidence-uploads → signed PUT → media-processor: scan, SHA-256, pHash, OCR, integrity
POST /v1/orders/{id}/buyer-payment-evidence {utr, amount_paise, payment_route, upload_id}
  → order-jobs accepts it when the file is clean and still inside the 29 minutes
  → AWAITING_SELLER_EVIDENCE, seller clock starts, P5 pin_hold (no expiry from here, D-055)
POST /v1/orders/{id}/seller-payment-evidence (same shape; refused before the buyer's is accepted)
  → accepted → VERIFYING → TransactionVerificationService.verify_order (order-jobs):
      facts (typed fields, OCR, integrity, reuse, fraud signals, account states)
      → PaymentMatchService (pure): MATCHED | MISMATCHED | INCONCLUSIVE (D-060)
      MATCHED → FINALIZATION; anything else → recorded and HELD in VERIFYING: no case, no money or
      capacity change (D-068). A party's help request (POST …/verification/request) is recorded;
      the order-jobs worker then opens the case → UNDER_REVIEW. Staff may also open it on request.
      Exception (D-078 item 3, D-080 items 6 and 7): when the UTRs match and the evidence
      identifies the same transaction but only the paid amount differs from the order amount,
      the case opens automatically (UNDER_REVIEW, AMOUNT_MISMATCH_AUTO_REVIEW, paid amount
      recorded) and the seller-side settlement (the full price) is FROZEN at once; nothing is
      added, deducted or completed. Overpayment: SUPER_ADMIN resolves it. Underpayment: the payment
      fails, the buyer pays the remainder and sends its evidence through the case, and the order
      completes only when SUPER_ADMIN verifies the full amount (never a partial entitlement).
Staff (D-080 item 1): SUPER_ADMIN approves with the amount received (never below the order
  amount), rejects or requests evidence. Service-layer now; endpoints in P10.
FINALIZATION TXN (§56, savepoint): lock order, re-check everything, VERIFIED history → COMPLETED,
  verification record, payment (UTR unique), settlement VERIFIED → COMPLETED,
  licence (or transfer), owned_item, P5 complete_sale (capacity consumed, listing SOLD),
  purchase reward + seller SELLER_EVIDENCE_REWARD and the same ₹5 as the seller's capacity
  credit (D-065), capacity lot (only under the eligibility
  contract, D-049 item 13), audit, outbox events. An overpayment approved by staff is
  recorded, never deducted automatically (D-066).
  A re-check failure rolls back the savepoint and sends the order to UNDER_REVIEW.
  Referral commission joins this transaction in P7; behaviour recovery points (+0.1 to the
  buyer and the seller, capped daily and at 10.0) in P8.
```
If staff reject: status REJECTED, the listing is released and the settlement ends `REJECTED`. No entitlements are created. False-UTR incidents and penalties (P8, D-076 item 4) are staff decisions on the review case: `penalties.false_utr.mark_false_utr`, the account penalty ledger and the order's outstanding-penalty snapshot.

### 4.4 Seller evidence timers (§17, §21A, D-014)
```
Clock starts when the buyer's evidence is accepted (AWAITING_SELLER_EVIDENCE, D-056)
  → P6: the order-jobs sweep finds due steps; P12: Cloud Tasks at +12h, +48h, +72h … plus a sweeper
Step: lock the order; if the seller's evidence is still not accepted and the order is unresolved:
  +12h: freeze settlement, behaviour −2 (rule SELLER_EVIDENCE_12H), outbox message
  +48h: −2 (SELLER_EVIDENCE_48H); then each +24h: −2 (SELLER_EVIDENCE_24H_STEP, step n)
  UNIQUE(order_id, rule_code, step_no) ⇒ idempotent; floor 4 (D-062 item 5);
  reaching 4 ⇒ one ADMIN_INTERVENTION case (red flag)
  Evidence submitted before a step was due and later accepted cancels that step.
```

### 4.5 Owned Things access (§30, §45, D-019)
```
GET /v1/owned-items → list (server state)
POST /v1/owned-items/{id}/open-session (bound to the user and the backend session; no device binding, D-065/D-071;
    integrity coverage here is the open finding of SECURITY_MODEL §3.1)
  → checks: user, licence ACTIVE, order COMPLETED, account status, product/content status,
    revocation/freeze → short-lived content session (≤ minutes) + wrapped content key
    + short-lived signed GET or streaming endpoint; no watermark (deferred, D-048)
App: download into encrypted app-private cache → render in in-app viewer/player (FLAG_SECURE)
POST /v1/owned-items/{id}/sync-access → revocation propagates; app purges/locks cache
```

### 4.6 Resale (§6, §76, §77)
The rights and resale check (§6, 7 conditions) → capacity reservation → listing. When the resale is sold, the finalization transaction **transfers** the licence: the old licence is marked TRANSFERRED, a new licence row is created and a `licence_transfer_events` row is written. It also consumes the seller's capacity, records seller proceeds, gives the buyer a reward, creates the buyer's capacity lot **only if** the purchase meets the eligibility contract (COMPLETED + active licence + resale permission + no disqualifying restriction, D-049 item 13), and records the referrer's commission if the buyer was referred. If the buyer's order is cancelled instead, only the buyer's hold is released: the listing returns to `PUBLISHED`, the seller's reservation stays, and buyers see it again only while it is still eligible (D-049 item 2, D-052). The licence tables are built in P5 as the RESALE gate's read model; P6 writes the rows (D-049 item 7).

---

## 5. Abstraction points for future integrations (§16, §87, §88, §90)

| Interface | Current implementation | Future adapters | Guard |
|---|---|---|---|
| `TransactionVerificationService` | `EvidenceMatchAdapter` (automatic buyer ↔ seller matching, D-060) and `ManualReviewAdapter` (staff decisions, D-058) | authorized bank/PSP reconciliation API, merchant statement interface, internal settlement source | config per environment; never scraping (§16); matching is never described as bank confirmation |
| `PaymentProvider` | **none**: a protocol only (`payments.providers`, P6) | regulated gateway | `FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER = FALSE`; one order uses exactly one payment mode, never mixed |
| `PayoutProvider` | **none**: a protocol only | payout/settlement API | disabled |
| `BillingRouter` | P6: returns `MANUAL_EXTERNAL`, the recorded `orders.payment_mode` (an internal label, not a PDF billing mode), and refuses order creation if the provider flag is switched on, since no provider exists (D-063). None of the PDF's modes is active. | `PLAY_BILLING`, `INDIA_ALTERNATIVE_BILLING`, `WEB/CUSTOM_FLOW` | store policy review required (Q-001) |
| `OtpProvider` | Firebase phone auth | other SMS provider | config |
| `MalwareScanner` | ClamAV | commercial scanner | config |
| `Notifier` | FCM + inbox | email/SMS | config |

`orders.payment_mode` is recorded on each order. The state machine for manual orders never runs gateway logic, and vice versa (§87).

---

## 6. Environments and deployment (§83–§85, D-021)

- **Environments:** `dev`, `staging`, `prod`, each in its own GCP project and Firebase project, with separate DBs, buckets, secrets, FCM configs and admin accounts. Production credentials are never used outside prod.
- **Delivery (proposed):** CI builds container images to Artifact Registry, runs the tests and scans (SAST, dependencies, containers) and deploys to Cloud Run with revisions. Rollback means shifting traffic to the previous revision (§83). Deploys to prod need a reviewed merge to protected `main` (§85).
- **Mobile:** the consumer app is distributed as an APK only, with no Google Play Store publication and no Play App Signing (owner, D-089). How release builds are signed, how the signing key is held and how the APK is distributed and updated is a later decision (Q-064).
- **Runtime dependencies (owner, D-064 item 8; Phase 14 checklist):** the production-style Linux images must contain what the P4/P6 pipelines need: Tesseract (OCR) in the media-processor image, FFmpeg and fpcalc/Chromaprint (video and audio), and ClamAV (malware scanning), with pinned, documented versions. Staging runs the production-style images and passes the full P4/P6 integration, evidence and media checks before any production release. Developer machines never need these Linux dependencies installed.
- **Backups:** automated backups + PITR, GCS versioning, periodic restore drills into staging. Backup buckets are inaccessible to runtime service accounts (§83).

---

## 7. Configuration and credentials needed later (inventory only — nothing has been requested)

| Item | Where it will live | Needed from phase |
|---|---|---|
| GCP organization/billing account; project IDs for dev/staging/prod | Terraform variables (not secret) | P12 (infra) |
| Firebase projects (dev/staging/prod); Android `google-services.json` per env (public client config, not a secret, but kept out of VCS per env) | build flavour config | P11 (mobile) / P12 |
| Firebase Admin access | Cloud Run service identity (no JSON key, D-022) | P3 (emulator locally) |
| Cloud SQL instances; IAM DB users; migration-role password if needed | Secret Manager | P12 |
| KMS key rings: `phone-kek`, `bank-kek`, `jwt-signing` (asymmetric) | Cloud KMS | P3 (local dev uses local test keys) |
| HMAC key for `phone_lookup_hash` (versioned) | Secret Manager | P3 |
| Super-admin bootstrap token (one-time) | Secret Manager | P10 |
| App integrity attestation for the APK-only consumer app (Play Integrity behaviour for an APK not installed from Google Play is unresolved) | to be decided (Q-064, D-089) | before the integrity integration and any release |
| Android release signing key (no Play App Signing, D-089) | owner-held; custody decided under Q-064; never in the repo | before any release |
| TLS certificates / domains for api + admin hosts | Google-managed certificates, DNS | P12 |
| IAP OAuth consent/client for the admin host | GCP | P10/P12 |
| ~~Email-sending provider (only if email OTP is chosen for the super admin, D-011)~~ not needed: Google OIDC only (D-082) | — | — |
| Google OAuth client for the Super Admin's Gmail verification (D-082; client configuration, any secret in Secret Manager) | Secret Manager | P12 |
| Third-party SMS OTP provider (only if Firebase is replaced) | Secret Manager | optional |
| Git hosting (GitHub) and CI identity via Workload Identity Federation | CI config, no stored keys | P1 (owner creates the remote) |
| Future: payment provider / payout provider / bank reconciliation credentials | Secret Manager, per env, sandbox in non-prod | not in current scope |
