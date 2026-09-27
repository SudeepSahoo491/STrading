# STrading — Security Model

Derived from `STrading.pdf` §0 (security directive), §1, §3, §4, §16, §30, §36, §40–§50, §66–§73, §81–§86 and §91. Mechanisms marked D-xxx are proposals in [DECISIONS.md](DECISIONS.md).

**Design target (§46).** "Reverse engineering the APK does not expose secrets or allow the attacker to control protected business operations." Absolute prevention of reverse engineering, or of content extraction from a device the user controls, is impossible (§45, §46). The design therefore places every authority on the server.

---

## 1. Trust boundaries

| Zone | Trust | Contents | Rule |
|---|---|---|---|
| **Z0 — Internet / user devices** | **Untrusted** | Android app, admin browsers, any HTTP client, bots | Every input is hostile. Nothing is authoritative. |
| **Z1 — Edge** | Filtering only | HTTPS Load Balancer, Cloud Armor, IAP (admin host) | Blocks volumetric and known-bad traffic. Makes no business decisions. |
| **Z2 — Application services** | Trusted code, least privilege | `api`, `admin-api`, workers | They authenticate and authorize every request and job. Each has its own service account. |
| **Z3 — Data** | Most sensitive | Cloud SQL (private IP), private GCS buckets, Redis | Reachable only from Z2 service accounts. No public endpoints. |
| **Z4 — Key material** | Highest | Cloud KMS, Secret Manager | Accessed only through IAM-bound identities, and audited. |
| **Z5 — External providers** | Semi-trusted | Firebase Auth, FCM, Play Integrity, (future) reconciliation/payment providers | Their responses are verified cryptographically or through authenticated channels. |

**Boundary crossings that must be enforced:**
- **Z0→Z2.** TLS with pinning, a valid access token (or the auth endpoints), Play Integrity on sensitive routes, schema validation, rate limits and size limits.
- **Admin Z0→Z2.** IAP identity **and** admin login + MFA **and** RBAC **and** step-up for sensitive actions. Consumer tokens are rejected.
- **Z2→Z3.** IAM DB auth and per-service DB roles. Workers get only the tables and buckets they need (§70).
- **Z2→Z4.** Only specific service accounts may use specific keys (for example, only `api` may decrypt `phone-kek` and only through the audited function).
- **Z5→Z2.** Firebase ID tokens are verified with the Admin SDK. Integrity verdicts are verified server-side. Future webhooks must be signature-verified and replay-protected.

---

## 2. Security-critical invariants (the backend enforces these; tests must prove them)

1. **The client is never authoritative** for payment success, ownership, licences, reward, commission, resale limits, seller earnings, refunds, adjustments, fraud decisions, identity uniqueness, log-out or balances (§1). Client-supplied values of these kinds are ignored or rejected.
2. **Evidence is not proof.** UTRs and screenshots from either party never finalize an order. Only `TransactionVerificationService` plus an authorized source, or an authorized human reviewer, can (§1, §15).
3. **Nothing is finalized while verification is pending.** No licence, owned item, reward, capacity, commission or completed seller proceeds (§56, §91).
4. **One account per phone number** under `UNIQUE(phone_lookup_hash)` (§3).
5. **Rights gate.** Nothing is published without ORIGINAL or LICENSED_RESALE provenance. `UNKNOWN` can never be published: the service refuses it, and a database trigger and CHECK back that up (D-047). Seller claims about an external licence are evidence, never the platform's accepted rights. Resale requires the 7-condition check (§6, §28).
6. **Ledgers are append-only and audit logs are append-only.** Corrections are reversals or adjustments (§52, §67).
7. **Every mutating money or entitlement operation is idempotent and transactional** (§56, §57).
8. **Frozen payment instruction.** A running order's beneficiary never changes (§13).
9. **One level of referral payout only** (§19).
10. **No secrets in the client, repository, docs or logs** (§46, §68, §71, §85).
11. **Listings (P5, D-049):**
    - **Price limits:** the server alone computes the effective maximum (the lower of the ₹10,000 policy maximum and the available capacity) and enforces the ₹101 minimum. Client-sent limits are ignored.
    - **One copy, one buyer:** exactly one concurrent buyer can hold a listing (the listing row is locked and availability re-checked), and a race test proves it. A hold carries a server-generated token, so a stale caller can never undo a newer hold.
    - **Controls:** a control whose engine does not exist yet is recorded as `PENDING_CONTROL`, never as passed; such a listing is neither published nor discoverable (D-051 item 3), a trigger enforces this for every role, and the consumer API role cannot record a P8 result.
    - **Metadata edits** can never swap the product version, file, licence or source licence.
    - **Staff approval** in P5 is a service-layer use case with internal staff authorization and no endpoint. No temporary or fake admin route is ever exposed.
    - **Licences and lots:** P5 code never creates a licence or a capacity lot.
    - **Deficits (D-054):** capacity deductions are append-only and never clamped; an over-committed sale or a seller overpayment is deducted automatically, recorded once per source, and flagged for staff (audit and outbox). Only staff and system paths write adjustments; the consumer API role cannot.

---

## 3. Authentication

### 3.1 Consumers (§3, §48, D-005, D-042, D-044)
- **Phone OTP** comes from Firebase Auth / Identity Platform. The backend verifies the Firebase ID token and takes the phone number *only* from the verified token.
- **OTP only in V1** (D-044): consumers have no password.
- The backend is the authority for logged-in state, sessions, logout, revocation and suspicious-session invalidation. It issues its **own** short-lived access token (about 10 minutes, KMS-signed JWT, minimal claims) and a **rotating refresh token** (D-042):
  - the refresh token is stored hashed server-side
  - its lifetime is 30 days
  - reuse detection revokes the entire session family
  - binding it to a device key, with a Keystore proof-of-possession signature on refresh, is part of **D-004 (still Proposed)**. It is not built until D-004 is approved.
- **New accounts** are created only through `/v1/auth/register` with a username that follows D-043, after the OTP is verified.
- **Play Integrity** is required on sign-in, refresh, and money, evidence and listing endpoints. A failed verdict means refusal or step-up, per policy.
- **Step-up re-authentication** (fresh OTP) is required for: changing payout/destination details, changing phone, large-value listings, large payouts and account recovery (§48). §48 also lists changing a password, which does not apply to consumers in V1 (D-044).
- **Passwords:** none for consumers in V1 (D-044). If they are added later through a new owner decision, §3's rules apply: Argon2id, reset only after OTP, change requires recent authentication, rate-limited, sessions invalidated after the change.
- **Enumeration resistance.** `/auth/start` responds identically whether or not the phone exists.
- **OTP abuse.** Rate limits per phone hash, device and IP, plus Firebase's own abuse protection and App Check / Play Integrity.

### 3.2 Staff (§36, D-011, D-012, D-013)
- Staff accounts are separate identities in `admin_users`, never consumer accounts, and **never shared** (§36).
- **Layers:** IAP (admin Google identity allow-list) → username + Argon2id password → **MFA** (TOTP/passkey; the super admin also has Gmail + phone verification) → RBAC → step-up for sensitive actions → short idle and absolute session timeouts.
- **Super admin bootstrap** uses a one-time token and **recovery** needs dual-channel verification with a cooling-off period (D-011).
- **Admin onboarding** is by invitation and super-admin approval. The super admin never learns admin passwords (D-012).
- Every admin login, successful or failed, is audited (§67).

---

## 4. Authorization

- **Every endpoint authorizes** (§4). Roles and permissions come only from the server DB, never from token claims set by the client or from request bodies.
- **Object-level checks (IDOR, §50)** apply to licences, orders, owned items/downloads, tickets, seller payout/destination data, commission records, reward records, evidence files and behaviour history. The requester must be the owner or an authorized staff role. Queries are always scoped (`WHERE owner_id = :current_user`). Never fetch by ID alone and filter afterwards.
- **Mass assignment.** Pydantic input models list the allowed fields explicitly. Fields such as `status`, `price_max`, `reward`, `owner_id` and `verified` are never bindable from the client.
- **Consumer capabilities** (D-031, approved): `can_buy`, `can_sell` and `can_create` are derived from terms acceptance, account status (ACTIVE/FROZEN/BLOCKED/SUSPENDED), behaviour restrictions and open blocking cases. Consumers never choose a role. Consumer tokens never carry staff permissions, because staff are separate identities.
- **Staff permission matrix (proposed; the staff role model is approved in D-031, and the detailed matrix, including FINANCE, is finalized in P10).** ✅ allowed · 🔐 allowed with step-up · 👥 needs a second-admin approval above the threshold · — denied

| Capability | SUPPORT_AGENT | MODERATOR | FINANCE | ADMIN | SUPER_ADMIN |
|---|---|---|---|---|---|
| Read/respond to support tickets | ✅ | — | ✅ (payment tickets) | ✅ | ✅ |
| Edit own support replies (revisioned, D-010) | ✅ | — | ✅ | ✅ | ✅ |
| Product/listing moderation, content & copyright reports | — | ✅ | — | ✅ | ✅ |
| Hide/freeze listing | — | ✅ | — | ✅ | ✅ |
| Remove product permanently | — | 🔐 | — | 🔐 | 🔐 |
| View payment evidence / verification queue | — | — | ✅ | ✅ | ✅ |
| Approve/reject payment verification | — (Q-038: §15 says "admin/support verification"; §36 says Support = "support only") | — | 🔐 | 🔐 | 🔐 |
| Request additional evidence | ✅ | — | ✅ | ✅ | ✅ |
| Freeze/unfreeze settlement | — | — | 🔐 | 🔐 | 🔐 |
| Refunds, reversals | — | — | 🔐👥 | 🔐👥 | 🔐 |
| Resale-capacity / reward adjustments | — | — | 🔐👥 | 🔐👥 | 🔐 |
| Set-to-target overwrite (D-009 → D-039) | — | — | — | — | 🔐 |
| Hide an adjustment from admin views (D-039) | — | — | — | — | 🔐 |
| See hidden adjustments / unhide (D-039) | — | — | — | — | 🔐 |
| Lower reward rate override | — | — | 🔐 | 🔐 | 🔐 |
| Exceed global reward maximum (D-030) | — | — | — | — | 🔐 |
| Behaviour adjustments / restore to 4 | — | — | — | 🔐 | 🔐 |
| Freeze/block/unblock users, referrer freeze | — | — | — | 🔐 | 🔐 |
| Rename a consumer username (D-043; audited, reason required; whether step-up is needed is decided in P10) | — | — | — | ✅ | ✅ |
| Buyer false-UTR penalty | — | — | 🔐 | 🔐 | 🔐 |
| Approve seller payment destinations (Q-012) | — | — | 🔐 | 🔐 | 🔐 |
| Remote UI config | — | — | — | ✅ | ✅ |
| Economic policy change (D-032) | — | — | propose | propose | 🔐 approve |
| Feature flags / security config | — | — | — | — | 🔐 |
| Invite/approve/suspend admins | — | — | — | — | 🔐 |
| View audit logs | — | — | own scope | ✅ | ✅ |
| Decrypt full phone / bank numbers | — | — | 🔐 (bank, on case) | 🔐 | 🔐 |

The second-admin approver must be a different person with an equal or higher role. Thresholds come from policy config (Q-018).

---

## 5. Session security (§48)
- Short-lived access tokens. Refresh tokens rotate, are stored hashed and last 30 days (D-042). Device binding is still pending D-004. On Android, tokens and keys are held via **Keystore**; there is no plaintext token storage.
- `user_sessions` keeps device info, created/last-seen timestamps, IP/ASN (coarse) and integrity verdict. Users can list sessions and revoke any of them.
- **Suspicious-session invalidation:** built in P3 for refresh-token reuse (the whole session is revoked, audited and logged). The other planned triggers are tracked follow-ups (D-046): integrity failure and impossible-travel or ASN changes on sensitive actions (P8, fraud signals), and a phone change (revoke every session; assigned to P8 by the owner). All of them use the same revoke path, reason `SUSPICIOUS`.
- Log-out is server-side: the session is revoked. There is no access-token deny-list: every request re-reads the session and user from the database, so a revoked session's access token stops working on its next request (D-045).
- A security alert for a new device sign-in goes to the in-app message box (§80).

---

## 6. API security (§49, §57, §60)
- HTTPS only (HSTS on the admin web). A request-size limit on every API request (64 KiB by default, D-046; `413 PAYLOAD_TOO_LARGE`). Uploads go straight to GCS by signed URL, never through the API.
- Pydantic validation on input **and output**. Response models whitelist fields, so internal fields such as fraud scores, admin notes and full phone numbers are never serialized to consumers.
- Parameterized SQL/ORM only. No string-built queries.
- **SSRF:** the API never fetches user-supplied URLs. Evidence and product files are uploaded, never fetched.
- **Path traversal:** object keys are generated server-side (UUID-based); user file names are metadata only.
- **Replay attacks:**
  - idempotency keys on mutations
  - nonces on auth
  - proof-of-possession signatures that include a timestamp and nonce on sensitive routes
  - future webhooks: signature + timestamp window + event-ID dedupe
- **Race conditions:**
  - DB constraints (unique and partial indexes)
  - `SELECT … FOR UPDATE` on orders, capacity scopes and listings
  - serializable or explicit locking in the finalization transaction
  - race tests are mandatory
- **Errors:** the uniform envelope and stable error codes (e.g. `PAYMENT_PENDING`, `PRICE_LIMIT_EXCEEDED`, `FORBIDDEN`, `NOT_FOUND`). Clients never see SQL errors, stack traces, secrets, provider credentials, fraud details or admin notes (§60). Authorization failures on other users' objects return `NOT_FOUND`, so existence is not leaked.
- **Rate limiting** at the edge and per user/device/endpoint class (D-028).
- **CORS:** consumer API has none (mobile only); the admin API allows only the admin origin.

---

## 7. Data protection

| Class | Examples | Protection |
|---|---|---|
| **Restricted-secret** | OTPs, passwords, tokens, keys | Never stored in plaintext. Never logged. Argon2id for passwords; hashed refresh tokens. |
| **Restricted-PII / financial** | full phone number, bank account number, UPI VPA, IFSC | Application-level **envelope encryption** (KMS) for phone and account number. VPA and IFSC are encrypted as well (proposed). Decrypted only in audited functions. Masked in UIs, e.g. `XXXXXX1234`, except where the buyer must see the order's instruction (§14). |
| **Confidential** | payment evidence, rights evidence, fraud signals, admin notes, behaviour history | Private buckets and tables, role-restricted, signed URLs of a few minutes for staff viewing. |
| **Internal** | orders, ledgers, listings | DB access controls, IDOR checks. |
| **Public** | published listing metadata, previews (watermarking deferred by the owner; P4 previews carry none, Q-034) | Served through the API with short-lived signed preview URLs. |

- In transit: TLS everywhere, including private connections to Cloud SQL through the connector.
- At rest: Google-managed encryption plus app-level encryption for Restricted fields (§2).
- Privacy (§66): the app requests no contacts, location, microphone, camera, SMS or call-log permissions. Screenshot upload uses the system photo picker, which needs no storage permission. OTP needs no SMS-read permission.
- Data minimization: coarse IP/ASN for fraud signals, with retention periods set in the data-retention policy (Q-022).

---

## 8. File protection (§44, §45, §72, §73)
- **Uploads.** Short-lived signed PUT URLs bound to object key, content type and maximum size. They land in `uploads-quarantine` only.
  - Each upload is bound to one user, product and purpose, and can be claimed only once (D-047).
  - The API never reads the bytes and never returns bucket names, object keys or unsigned object URLs.
  - No client file name is collected.
- **Allowed types and limits** come from the versioned `uploads.rules` policy (D-048). **With no active policy, uploads fail closed.**
  - The detector's format registry contains no executable or installer formats (D-047). Executables are rejected, including inside archives, until the owner decides otherwise (Q-024).
- **Processing** by an isolated `media-processor` (D-034, approved):
  - it has its own database role and cloud identity, with no phone or token keys and no access to identity tables;
  - locally it claims `upload.received` outbox events idempotently (D-048);
  - magic-byte type detection with a per-type allow-list, plus mismatch and polyglot checks
  - size limits and SHA-256
  - ClamAV scan
  - archive limits (zip-bomb ratio, entry count, depth, no absolute or `..` paths, no symlinks)
  - **nothing is ever executed**
  - media parsers (`ffmpeg`, `fpcalc`) run as subprocesses with timeouts and resource limits, and never through a shell
  - nothing becomes `CLEAN` without a completed malware scan (fail closed)
  - fingerprints, then previews (metadata stripped, no watermark in P4)
  - a fingerprint match is a risk signal for moderation and fraud, never a verdict, and is never shown to consumers
- Moderation must approve before files move to production buckets.
- **All buckets are private** with public-access prevention enforced. Only short-lived signed URLs are used. Raw object URLs are never given to consumers.
  - **Verification split (owner, D-048 item 7):** P4 tests that the API never returns raw URLs.
  - The local emulator enforces no access control and is not treated as proof.
  - Bucket privacy and signed access are verified on real Cloud Storage in P12/staging.
- **Signing keys:** locally, a generated local-only key (D-046 volume). In the cloud, IAM `signBlob` through workload identity, with no key file (P12).
- **Evidence files** (payment and rights) are hashed and version-chained: a replacement creates a new version and the old one is kept (§16). They are bound to order/product and user, and readable only by the submitter and authorized staff.
- **Owned Things delivery:**
  - the server authorizes each content session (user, licence, order, account, content and freeze status)
  - short TTL, device-bound
  - watermark per user/licence/order
  - app-private encrypted cache with Keystore-wrapped keys
  - `FLAG_SECURE`, no share/export intents, no exported providers
  - revocation on sync (D-019)

---

## 9. Mobile app hardening (§46, §81)
- No secrets embedded. A release-pipeline check scans the APK/AAB for keys and credential patterns and fails the build if any are found.
- R8 obfuscation, resource shrinking, stripped debug info, `debuggable=false`, `allowBackup=false` (or strict backup rules excluding tokens and cache).
- Network security config: cleartext disabled, certificate pinning with backup pins.
- Play Integrity verdicts checked **server-side**. The app never decides its own integrity.
- Root/emulator/tamper heuristics are *signals* sent to the server, never trusted gates on their own.
- Deep links (referral links) are validated verified App Links and never carry auth state.
- WebViews are avoided. If one is ever needed, JavaScript bridges are disabled and navigation is limited to an allow-list.

---

## 10. Admin security (§35–§39)
- The admin web app and admin API are separate from the consumer app (§35, §61).
- IAP + MFA + RBAC + step-up + session timeout. No shared accounts.
- Second-admin approval for high-value adjustments (§37). Separation of duties: the requester can never be the approver.
- Remote config cannot change security-critical behaviour without SUPER_ADMIN step-up (D-032). Arbitrary code or UI injection is impossible: config is typed and validated, never executable (§39).
- The admin web sets a strict CSP, `X-Frame-Options: DENY`, SameSite cookies, CSRF tokens, output encoding and sanitized rendering of user-generated content (XSS, §49).
- Every admin action produces an audit log with before/after snapshots and a reason (§67).

---

## 11. Auditability (§21A, §67, §68, §86)
- `audit.audit_logs` fields: audit_id, actor_id (user, admin or system), action, resource_type, resource_id, before_snapshot, after_snapshot, reason, request_id, ip/network info, timestamp. The table is **append-only**, **hash-chained** and verified daily (D-025).
- **Mandatory audited events:**
  - admin login
  - product removal
  - reward override, commission override
  - manual adjustment, refund
  - licence revocation
  - user suspension and restoration
  - feature flag and remote config changes
  - payout/destination change
  - fraud action
  - payment evidence submitted; verification requested, failed or overridden
  - seller 12h/48h/24h deductions
  - buyer false-UTR incident, buyer penalty
  - user freeze/block
  - referral threshold reached, referrer freeze
  - payment instruction changed
  - owned-item access revoked
  - rights evidence accepted/rejected
- **Separate log streams** (§68): application, security, payment, audit and fraud events. The masking filter removes OTPs, passwords, keys, tokens, card data and credentials. Phone and bank numbers appear masked only.
- **Correlation IDs** (§86): request_id, transaction_id, order_id, payment_id, licence_id, adjustment_id and ticket_id are searchable without sensitive data.

---

## 12. Fraud and abuse controls (§40–§43, §75)
- **Pipeline:** signals → risk score/classification → automatic *low-risk protective* actions only (delaying commission confirmation, holding a listing for review) → **manual investigation** for serious cases. No automatic punishment from a single heuristic.
- **Signals:**
  - buyer–seller relationship: same phone hash lineage, shared payout destination, device fingerprint, session history, IP/ASN, account-creation patterns, transaction graph
  - repeated pair trading and cycles (A↔B, A→B→C→A)
  - referral farming clusters
  - abnormal price vs category distribution; rapid price jumps
  - repeated instant resales
  - fake reviews
  - UTR or evidence reuse (D-018)
  - suspicious reward or commission accumulation
  - chargeback/payment-reversal patterns
  - account-takeover signals
- **Structural mitigations:** no seller identity on listing cards and no typing of product names or usernames (§42) to make targeted collusive trading harder; the commission exclusions (§20); behaviour points; referral accountability.
  - **Changed by the owner (D-049 item 3):** the randomized discovery feed that §42 asked for (D-016) is replaced by price bands with deterministic price sorting. **Effect:** two colluding users can find each other's listing more easily, for example by agreeing on an unusual exact price, so the circular-trading and self-trade detection (§41, §42; P8) carries more of this protection. Recorded for the owner; not a blocker.
- Fraud logic and thresholds are never exposed to users (§41, §60).

---

## 13. Threat model (§82) — prevention → detection → response → audit trail

| # | Threat | Prevention | Detection | Response | Audit trail |
|---|---|---|---|---|---|
| 1 | Fake payment | No finalization without verification (TVS/manual review); evidence ≠ proof | Amount/UTR/time mismatch signals; review queue | Reject; false-UTR incident; freeze as needed | verification records, audit |
| 2 | Fake screenshot | Screenshot is evidence only; admin can demand stronger evidence (video, statement) | Image hash/pHash reuse, metadata anomalies | Reject / request evidence / penalty case | evidence versions, audit |
| 3 | Fake UTR | UTR never proof; format validation; UTR bound to one completed order (D-018) | Duplicate-UTR index, cross-order checks | Reject; incident count → 3-incident penalty case | incidents table, audit |
| 4 | Replay webhook | No webhooks in current version; future: signature + timestamp + event-id dedupe | Dedupe table hits | Drop, alert | provider event log |
| 5 | Duplicate payment callback | Idempotency keys; unique constraints; finalization guard "not already finalized" | Idempotency conflicts logged | Return original response | idempotency_keys, audit |
| 6 | Account takeover | OTP + rotating refresh with reuse detection (device binding pending D-004) + Play Integrity; step-up for sensitive changes; session revocation | New-device alerts, refresh reuse, ASN change | Revoke sessions, freeze sensitive actions, notify | security log, sessions |
| 7 | Phone-number abuse | E.164 + HMAC uniqueness; OTP rate limits; blocked-hash list | OTP velocity, VOIP/virtual ranges (if available) | Block/rate-limit, review | security log |
| 8 | Multi-account fraud | One phone per account; device/destination linkage | Related-account graph | Case → admin action | fraud_cases |
| 9 | Referral farming | Immutable single referrer; no commission on registration; one level | Farming signals (§43) | Delay/review/reverse commission; freeze | commission events, fraud_cases |
| 10 | Self-trading | Block `buyer == seller`; related-account signals (§41) | Graph/device/destination links | Reject order or flag for review | fraud_signals |
| 11 | Circular trading | No seller identity on cards, no name search (§42); commission exclusions. (The random feed was dropped by the owner, D-049 item 3.) | Cycle detection A↔B, A→B→C→A | Hold rewards/commission; case | fraud_cases |
| 12 | Stolen content | Rights declaration, provenance, evidence review | Fingerprint matches, reports | Hide/freeze/remove, revoke licences, refund, suspend | reports, audit |
| 13 | Malware uploads | Quarantine, type allow-list, ClamAV, no execution, archive limits | Scanner verdicts | Reject, flag uploader | media processing log |
| 14 | API abuse | Auth, rate limits, Cloud Armor, size limits, Play Integrity | Rate-limit metrics, anomaly alerts | Throttle/block | security log |
| 15 | Database compromise | Private IP, IAM auth, least-privilege roles, app-level encryption of Restricted fields, no creds in client | DB audit logs, unusual query alerts | Rotate keys, incident response | Cloud audit logs |
| 16 | Admin compromise | IAP + MFA + RBAC + step-up + second approval + no shared accounts | Admin action anomaly alerts, login alerts | Suspend admin, revert via adjustments | audit_logs (hash-chained) |
| 17 | Price manipulation | Server-side price rules & capacity; configured min/max | Price anomaly bands (§75) | Review, request correction, freeze | fraud/price cases |
| 18 | Refund abuse | Admin-controlled refunds; evidence required | Refund velocity, repeated refunds after rewards | Deny, case, reverse rewards | refunds, adjustments |
| 19 | Chargeback abuse | (Manual model: n/a for card) track payment reversals as disputes | Reversal patterns | Case, reverse entitlements | disputes |
| 20 | Reverse engineering | No secrets in APK; server authority; R8; integrity; pinning | Integrity verdict failures | Deny sensitive ops | security log |
| 21 | Fake seller payment evidence | Seller evidence is evidence only | Mismatch with buyer evidence | Review, behaviour/fraud case | evidence, audit |
| 22 | Fake buyer payment evidence | Same as 1–3 | Same | Same | Same |
| 23 | Collusive buyer/seller evidence | Matching evidence never auto-verifies (D-017); relationship signals | Graph + evidence similarity | Manual review, stronger evidence | review cases |
| 24 | Seller payment-instruction substitution | Instruction snapshot frozen per order; destination changes need step-up; approved destinations only | Change events on active orders (blocked) | Reject change; alert | instruction history, audit |
| 25 | Behaviour-score manipulation | Points server-only; recovery triggers only on verified events; rate-limited | Recovery via self-trade signals | Reverse events via compensating entries | behaviour_events |
| 26 | Referral-freeze farming (getting referrals blocked to harm referrer, or cycling accounts) | Cases only, admin decides; history immutable | Pattern analysis on blocked referrals | Admin judgement, protect innocent referrers | referral_accountability_cases |
| 27 | Unauthorized local-content extraction | Encrypted cache, Keystore, FLAG_SECURE, no export, short sessions, watermark | Watermark tracing of leaks, abnormal open-session rates | Revoke licence/access, account action | owned_item_access_events |
| 28 | Licence provenance forgery | Platform rights records only after backend acceptance; external PDFs are evidence only; hashes | Evidence review, fingerprint conflicts | Reject, revoke chain, suspend | rights_evidence, licence_transfer_events |

---

## 14. Secrets and key management (§71, D-022)
- All secrets live in **Secret Manager**. Keys live in **Cloud KMS**. There are no service-account JSON keys anywhere (Workload Identity for CI; attached identities on Cloud Run).
- Local development uses emulators, locally generated throwaway keys and a git-ignored `.env.local` with non-production values only.
- Key rotation: HMAC key (versioned, with a re-hash migration plan), KMS automatic rotation for KEKs, and JWT signing-key rotation with a `kid`.
- The repository gets pre-commit and CI secret scanning. `.gitignore` covers `.env*`, `*.jks`, `*.keystore`, `*service-account*.json`, `google-services.json` (per-env managed) and DB dumps (§85).
- **Claude/automation rule:** never request or accept secrets in conversation. The owner places them directly into Secret Manager.

---

## 15. Security testing requirements (§81)
- **Backend:** unit, integration (real PostgreSQL), authorization matrix (every role × every endpoint), IDOR suite, payment/verification state tests, concurrency/race tests (order lock, capacity reservation, finalization, idempotency), fraud-rule tests, migration tests, and webhook tests only when a provider is enabled.
- **Mobile:** release-build tests, pinning/MITM tests, tamper tests, Play Integrity tests, secure-storage tests, deep-link tests, the FLAG_SECURE/no-export test, and a secret-scan of the APK.
- **Security:** dependency and container scanning, SAST, DAST, API fuzzing, file-upload attack corpus, authentication attacks, privilege escalation, rate-limit tests.
- **A professional penetration test before real money at meaningful scale** (§81).
