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
    - **Deficits (D-054):** capacity deductions are append-only and never clamped; an over-committed sale is deducted automatically, recorded once per source, and flagged for staff (audit and outbox). An over- or underpayment is never adjusted automatically (D-066). Only staff and system paths write adjustments; the consumer API role cannot.

---

## 3. Authentication

### 3.1 Consumers (§3, §48, D-005, D-042, D-044)
- **Phone OTP** comes from Firebase Auth / Identity Platform. The backend verifies the Firebase ID token and takes the phone number *only* from the verified token.
- **OTP only in V1** (D-044): consumers have no password.
- The backend is the authority for logged-in state, sessions, logout, revocation and suspicious-session invalidation. It issues its **own** short-lived access token (about 10 minutes, KMS-signed JWT, minimal claims) and a **rotating refresh token** (D-042):
  - the refresh token is stored hashed server-side
  - it has no fixed lifetime (D-099, superseding D-042's 30 days); a configured lifetime is still enforced from each rotation
  - reuse detection revokes the entire session family
  - **every session is bound to a hardware-attested device key (D-139, superseding D-065's "no device binding in V1")**: sign-in, refresh, step-up and every session request carry a Keystore proof-of-possession signature (`X-Device-Key`, `X-Device-Proof`), so a copied refresh or access token is useless without the device's TEE/StrongBox key.
- **New accounts** are created only through `/v1/auth/register` with a username that follows D-043, after the OTP is verified.
- **Play Integrity** is required on sign-in, refresh, and money, evidence and listing endpoints. A failed verdict means refusal or step-up, per policy.
  - **Decided (D-139, Q-064 option C):** Play Integrity default verdicts through the Cloud project. `MEETS_DEVICE_INTEGRITY` is required; `UNRECOGNIZED_VERSION` (normal for a sideloaded APK) is accepted; licensing is ignored; the token is bound to the request hash, at most 300 s old and single use. Hardware Key Attestation (pinned Google roots, status list, TEE/StrongBox only, locked bootloader, Verified boot, `com.strading.app` with the release certificate, patch level ≥ 2025-01) is required to enrol the device key. A Google outage answers 503 and never revokes or flags the customer. No software fallback exists.
  - *Superseded by D-139:* the earlier recommendation (D-119 item 7): for an APK not on Google Play, Google returns `UNRECOGNIZED_VERSION` for the app and `UNLICENSED`/`UNEVALUATED` for licensing, so those verdicts must never be required; `MEETS_DEVICE_INTEGRITY` still works on certified devices with Google Play services. Use the device verdict as a risk signal only, never as a hard block; the default quota is 10,000 requests a day and cannot be raised off Play. Nothing is integrated yet.
  - **Open (Q-066):** the code requires a verdict on the sign-in and session endpoints and on order, payment-destination and refund mutations, but not on listing or product endpoints or on opening Owned Things content. Which endpoint classes must require a verdict is an unresolved owner/security decision; nothing is relaxed until it is made.
- **Step-up re-authentication** (fresh OTP) is required for: changing payout/destination details, changing phone, large-value listings (owner, D-064 item 6: **₹5,000 or more**, the versioned `listing.step_up` policy; enforced at create, price change and publish, D-065), large payouts and account recovery (§48). §48 also lists changing a password, which does not apply to consumers in V1 (D-044).
- **Passwords:** none for consumers in V1 (D-044). If they are added later through a new owner decision, §3's rules apply: Argon2id, reset only after OTP, change requires recent authentication, rate-limited, sessions invalidated after the change.
- **Enumeration resistance.** `/auth/start` responds identically whether or not the phone exists.
- **OTP abuse.** Rate limits per phone hash, device and IP, plus Firebase's own abuse protection and App Check / Play Integrity.

### 3.2 Staff (§36, D-011, D-012, D-013)
- Staff accounts are separate identities in `admin_users`, never consumer accounts, and **never shared** (§36).
- **Layers:** IAP (admin Google identity allow-list, web) → username + Argon2id password → **MFA** → RBAC → step-up for sensitive actions → idle and absolute session timeouts.
- **Super Admin login (owner, D-082):** password → phone OTP (Firebase Phone Auth) → Google OAuth/OIDC with the **primary** trusted Gmail → authenticator-app (TOTP) code. A second trusted Gmail is the recovery and security channel. No STrading email codes; no Google credentials stored.
- **Super Admin recovery (D-082):** forgot password or username, changing the primary Gmail or the phone, and account recovery need phone OTP **and both** trusted Gmail accounts (plus the current session where available), then a **24-hour wait** with alerts to every channel; fully audited, older sessions revoked. Never weakened to one Gmail.
- **Super admin bootstrap** uses a one-time, single-use token from Secret Manager; afterwards the endpoint is disabled and only one SUPER_ADMIN can exist (D-011, D-082 item 7).
- **Sessions (owner, D-064 item 6, D-083 item 3):** web 15 minutes idle and **8 hours** absolute; the separate Android Super Admin app keeps a rotating-refresh session across restarts for at most **12 hours**; then full re-login. Logout revokes; password or factor changes and security events can revoke every session; sensitive actions need fresh step-up.
- **Built in P11A (D-105, D-106):** the Android app's session needs a Keystore device key registered at sign-in; refresh needs a fresh signature from that key; access and refresh tokens are stored hashed, the refresh token rotates and its reuse revokes the session; the 12-hour limit is enforced by the server and a database CHECK and cannot be extended; a password change from the app ends that session; recovery revokes every session and device key; a closed recovery window can no longer block recovery; only `SUPER_ADMIN` can open this session. Client-side checks (screen lock, app lock, `FLAG_SECURE`) are barriers, not proof, and the reported key level is recorded, not trusted.
- **Admin onboarding** is by invitation and super-admin approval. The super admin never learns admin passwords (D-012, approved by D-083 item 1). Every ADMIN has zero permissions until the owner delegates.
- Every admin login, successful or failed, is audited (§67).
- **Built in P10 (D-087):** a separate `admin-api` on its own database role (`strading_staff`, the only role that reads staff identity tables); Argon2id passwords; the D-082 factors proven in order through single-use verification flows (each Firebase phone or Google token must be earned after the flow began; five failures end a flow); RFC 6238 authenticator codes never accepted twice; the session in the `__Host-strading-admin` cookie (`HttpOnly`, `Secure`, `SameSite=Strict`), stored hashed, 15 minutes idle and 8 hours absolute (database-capped); step-up = password + fresh authenticator code for 5 minutes; recovery effective no earlier than 24 hours later (database CHECK) with alerts recorded per channel (delivery provider Q-062); any `Authorization` header refused, so consumer tokens never reach the admin API.

---

### 3.3 The customer website (D-133)

**Phone proof:** Google/Firebase Phone Authentication in the browser.
- The official web SDK, pinned to 12.19.0 from Google's CDN.
- reCAPTCHA app verification; the SMS region allowlist `IN`; Google's per-IP limits.
- In-memory persistence and an immediate sign-out, so no Firebase session stays in the browser.

**Backend checks:**
- The backend verifies the Firebase ID token with the app's verifier: signature, project, provider `phone`.
- The sign-in must be no more than 5 minutes old.
- The phone comes only from the token.

**No browser session or cookie** is ever issued.

**One switch (D-133 item 10):** the pages and the six `/v1/web/auth/*` routes exist only when `STRADING_PUBLIC_SITE_ENABLED` is true; off or unset, nothing of the website is registered. The switch and the Firebase Web App values are set only through Terraform, off by default.

**Registration:**
- Only a phone without an account gets a single-use sign-up ticket.
- `UNIQUE(phone_lookup_hash)` makes a second account impossible.
- The referral is confirmed through the server-issued token (D-069).

**Passwords:**
- Argon2id with the customer's own hasher.
- Policy: 10–128 characters, letters and digits, a blocklist, no phone digits, username or app name.
- Confirmation is checked on the server.
- `core.user_passwords` is readable only by the consumer API.
- **Recovery (D-136, owner decision Q-072):** a fresh phone code may replace an existing website password through `POST /v1/web/auth/password/recover` only. It is limited per IP and to 3 per phone per day, audited, announced in the Message Box, and followed by a 72-hour hold on payment-destination changes (`core.account_recovery_holds`, append-only). A code never creates a password for an app-only account.
- **Residual risk:** a reassigned phone number can reset the website password. This is weaker than multi-factor recovery; email OTP as a second factor is future work.

**Page security:**
- A strict CSP: no inline script or style, no eval, no framing. Only these other origins are allowed: Firebase's SDK, reCAPTCHA, the project's auth domain and Google's identity endpoints.
- `Referrer-Policy: strict-origin` (D-133 item 11): only the origin, never the path, so a referral code never leaks, while the browser API key's website restriction can check the origin.

**The Super Admin** (§3.2) is untouched: no import between the packages, and an identical admin API.

## 4. Authorization

- **Every endpoint authorizes** (§4). Roles and permissions come only from the server DB, never from token claims set by the client or from request bodies.
- **Object-level checks (IDOR, §50)** apply to licences, orders, owned items/downloads, tickets, seller payout/destination data, commission records, reward records, evidence files and behaviour history. The requester must be the owner or an authorized staff role. Queries are always scoped (`WHERE owner_id = :current_user`). Never fetch by ID alone and filter afterwards.
- **Mass assignment.** Pydantic input models list the allowed fields explicitly. Fields such as `status`, `price_max`, `reward`, `owner_id` and `verified` are never bindable from the client.
- **Consumer capabilities** (D-031, approved): `can_buy`, `can_sell` and `can_create` are derived from terms acceptance, account status (ACTIVE/FROZEN/BLOCKED/SUSPENDED), behaviour restrictions and open blocking cases. Consumers never choose a role. Consumer tokens never carry staff permissions, because staff are separate identities.
- **Staff roles (owner, D-080 item 1; supersedes the five-role proposal of D-031 and the earlier matrix).** There are two staff roles. **SUPER_ADMIN** is the only active role and controls every staff action from the Super Admin panel. **ADMIN** exists for future delegation only: no ADMIN permission is active now, and the owner assigns ADMIN permissions later, after production readiness (each delegation will be its own decision, recorded here). FINANCE, MODERATOR and SUPPORT_AGENT are not operational roles. Users reach staff only through Customer Care. **There is no second-approval threshold** for any action (owner, D-080 item 2). ✅ allowed · 🔐 allowed with step-up (P10) · — denied

| Capability | ADMIN (deferred) | SUPER_ADMIN |
|---|---|---|
| Read/respond to support tickets; status and priority; edit own replies (revisioned, original kept; D-010 via D-078) | — | ✅ |
| Send a targeted Message Box alert; revise one's own alert; send a broadcast (D-078) | — | ✅ |
| Hide / unhide a product review (reason code; never for negativity, §74) | — | ✅ |
| Product/listing moderation, content & copyright reports, listing risk reviews; hide/freeze a listing | — | ✅ |
| Remove product permanently | — | 🔐 |
| View payment evidence; decide `UNDER_REVIEW` payments (approve, reject, request evidence, open on request, cancel, freeze/unfreeze) | — | 🔐 |
| Freeze/unfreeze settlement | — | 🔐 |
| Refunds, holds, seller refund obligations (record, settle, reverse), reversals (D-078, D-079) | — | 🔐 |
| Method 1: recorded resale-capacity adjustments (`DELTA`, `SET_TO_TARGET`, D-039), each shown in the admin history and in the user's Balance Record (D-084); hide/unhide an adjustment and see hidden ones | — | 🔐 |
| Method 2: private balance override for a selected user (D-080 item 3, D-084): a signed delta only; hidden from users, ADMIN, histories and reports; one tamper-evident security record each | — | 🔐 |
| Revoke / reinstate a private override's effect (D-084; recorded in its own append-only chain, nothing deleted) | — | 🔐 |
| Read and verify the override security records (Super Admin security area; append-only, no delete); hide/unhide one, kept in the chain (D-083 item 2) | — | 🔐 |
| Reward-rate override (one product or listing, D-065 item 2), never above the global maximum (D-085) | — | 🔐 |
| Change the global reward rate and fixed reward (a new versioned policy with an effective time; D-085) | — | 🔐 |
| Behaviour restoration (first +0.5, later the admin's amount; D-076) and keep-restricted decisions | — | 🔐 |
| Freeze/block/unblock users, referrer-accountability decisions, blocked phones | — | 🔐 |
| Rename a consumer username (D-043; audited, reason required) | — | ✅ |
| Mark a false-UTR incident; set the exact false-UTR penalty; settle or reverse a penalty (Q-054, D-076) | — | 🔐 |
| Remote UI config; feature flags / security config (D-083 item 6); the referral commission and platform fee are not editable (D-080 item 5, D-057) | — | 🔐 |
| Invite, approve and suspend admins (P10, D-012, D-083 item 1); delegate ADMIN permissions (later, by owner decision) | — | 🔐 |
| View audit logs; decrypt full phone / bank numbers (audited reveal) | — | 🔐 |

Enforced twice (P10, D-087): the admin API checks one named capability per route centrally (`staff.permissions`; SUPER_ADMIN holds all, an ADMIN only delegated ones and `DELEGABLE` is empty, so every ADMIN is refused everywhere) with the 🔐 step-up, and every service-layer use case still checks `auth.staff.SUPER_ADMIN_ONLY` (D-081). The private override, staff management, configuration, feature flags and the global reward policy are never delegable.

---

## 5. Session security (§48)
- Short-lived access tokens. Refresh tokens rotate and are stored hashed; they have no fixed lifetime (D-099), and logout, per-session revoke, reuse detection and suspicious-session controls end them. Device binding is not required in V1 (D-004 resolved by D-065; optional future hardening). On Android, tokens and keys are held via **Keystore**; there is no plaintext token storage.
- `user_sessions` keeps device info, created/last-seen timestamps, IP/ASN (coarse) and integrity verdict. Users can list sessions and revoke any of them.
- **Suspicious-session invalidation:** built in P3 for refresh-token reuse (the whole session is revoked, audited and logged). **Built in P8 (D-076 item 6, D-077):** one active session per account (a new OTP sign-in replaces the previous session, `REPLACED`, with an audit entry and an in-app notice; no device binding); a failed integrity verdict on a refresh or step-up revokes the session (`SUSPICIOUS`) while a missing token is only refused; a refresh from another coarse network is a LOW signal only; impossible-travel and ASN signals use a provider interface that is unavailable until P12 (never fabricated); a phone change revokes every session in the database (`PHONE_CHANGED`). Every event is in `session_security_events`.
- **Blocked phones (B4, P8):** an audited block list keyed by the phone lookup hash; verification refuses a blocked phone with the generic failure and `start` answers identically for every phone. A behaviour-restricted account is never phone-blocked (D-076 item 7).
- **Restrictions (P8):** automatic restrictions (the 4.0 behaviour floor, referral accountability) freeze the account's financial actions but keep sign-in, history, rewards, commission and help; every restriction is reversible and decided by an admin; there is no permanent restriction (D-076 item 2).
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
- **Rate limiting** at the edge and per user/device/endpoint class (D-028). Every authenticated consumer GET also counts against one per-user read bucket, `api.read.user`, 120 per 60 seconds, keyed by the user and never by the requested resource ID, checked after authentication and before any object lookup (owner, Q-061, D-086). Rate limiting is the control for read flooding; there is no negative cache, Bloom filter or object cache.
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

- **Payment destinations (P6, D-063).** The bank account number and the UPI ID are encrypted field by field with AES-GCM (`PaymentDataVault`), each with a stored masked form; IFSC and the beneficiary name are stored in plain text because the buyer must see them and they identify no account (this departs from the "VPA and IFSC encrypted (proposed)" line above for IFSC only). Each field type uses its own associated data, so a ciphertext copied into an order's frozen instruction snapshot cannot be replayed as another field. A keyed HMAC of the normalized destination stops a seller saving the same destination twice, without decrypting. Responses carry masked values only, except the buyer's own instruction while the order awaits payment. The two 32-byte keys (`STRADING_PAYMENT_DATA_ENCRYPTION_KEY`, `STRADING_PAYMENT_DATA_HMAC_KEY`, which must differ) come from Secret Manager in production and the generated `local-keys` volume locally (D-046); the API reports not ready without them. Envelope encryption through KMS replaces the static key in P12.
- **Evidence upload limits (owner, D-064 item 7; published in `uploads.rules` v1, D-065):** payment screenshots JPEG/PNG/WebP ≤ 8 MiB; seller QR images JPEG/PNG/WebP ≤ 4 MiB; additional evidence JPEG/PNG/WebP ≤ 8 MiB, PDF ≤ 15 MiB, MP4 (H.264/AAC) ≤ 50 MiB.
- **Payment evidence (P6, D-060).** Screenshots stay in the private evidence path, are virus-scanned, then read by OCR and analysed for editing signals. OCR readings, integrity scores and fraud signals are staff-only; consumers see statuses and messages only. None of them proves that money moved (D-060).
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
  - The detector's format registry contains no executable or installer formats (D-047). Executables are rejected, including inside archives, and SOFTWARE allows no format in V1 (Q-024 resolved, D-065: never executed, never a bypass of scanning or type checks).
  - Video uploads (MP4 and MKV) have their stream codecs probed with `ffprobe` (H.264 video, AAC audio; no subtitle or attachment tracks); the container or extension is never trusted (D-065, D-067).
  - **The V1 allowlist (owner, D-067):** JPG/JPEG, PNG, WebP, SVG, PDF, MP4, MKV and MP3 only, enforced in code by the policy validator. The file-name extension (grant and pipeline), declared type, magic bytes, codec, size, ClamAV and SHA-256 must all agree, and any mismatch fails closed. No archives, 3D formats or software; SOFTWARE, 3D_ASSET and OTHER are disabled by policy.
  - **SVG:** parsed with `defusedxml` (no DTD, entities or external references). Only inert drawing elements are accepted, and the file is never rewritten. Scripts, event handlers, external links, `javascript:`/`data:` values, `@import` and external `url()`, `foreignObject`, `image`, animations, processing instructions and unknown namespaces are refused. Never evidence, never rasterized.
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
  - short TTL, bound to the user and the backend session; no device binding (D-065, D-071)
  - watermarking deferred (D-048, Q-034): no watermark until the owner decides
  - the app checks each file's length and the server-recorded SHA-256, stores it in authenticated AES-256-GCM chunks under `noBackupFilesDir` (a per-item key sealed by an AndroidKeyStore key) and confirms receipt only after commit (D-099)
  - items on the device open offline, decrypted in memory only (video and audio through a custom ExoPlayer data source); no plaintext file is written
  - `FLAG_SECURE`, no share/export intents, no exported providers; the PDF viewer allows text selection and copy but follows only internal links (D-099)
  - revocation on sync (D-019); a change made while the phone is offline applies when it reconnects (D-099)
  - the server original is kept until every sale and owed delivery is done and is deleted only by the audited retention pass (D-099, Q-069)

---

## 9. Mobile app hardening (§46, §81)
- No secrets embedded. A release-pipeline check scans the APK/AAB for keys and credential patterns and fails the build if any are found.
- R8 obfuscation, resource shrinking, stripped debug info, `debuggable=false`, `allowBackup=false` (or strict backup rules excluding tokens and cache).
- Network security config: cleartext disabled, certificate pinning with backup pins.
- Play Integrity verdicts checked **server-side**. The app never decides its own integrity. Under APK-only distribution (D-089) how integrity is attested is open (Q-064).
- Root/emulator/tamper heuristics are *signals* sent to the server, never trusted gates on their own.
- Deep links (referral links) are validated verified App Links and never carry auth state. The code they carry is only displayed for the user to confirm; it is recorded only on explicit confirmation at account creation, and its preview needs a sign-up ticket (D-069).
- Owned Things content opens offline only from the encrypted app-private store after a verified, confirmed delivery (D-099); content sessions are bound to the user and backend session, and certificates are online only, served through short-lived grants and never cached, bucket or permanent URLs (D-071, D-072, D-099). The prebuilt PDFium that pdfrx downloads is checked against pinned SHA-256 values in the Gradle build (D-099).
- WebViews are avoided. If one is ever needed, JavaScript bridges are disabled and navigation is limited to an allow-list.

---

## 10. Admin security (§35–§39)
- The admin web app and admin API are separate from the consumer app (§35, §61).
- IAP + MFA + RBAC + step-up + session timeout. No shared accounts.
- **No second-admin approval** for any action (owner D-080 item 2, superseding §37's high-value rule): SUPER_ADMIN acts directly, every action is audited with its reason.
- Remote config cannot change security-critical behaviour without SUPER_ADMIN step-up (D-032). Arbitrary code or UI injection is impossible: config is typed and validated, never executable (§39).
- The admin web sets a strict CSP, `X-Frame-Options: DENY`, SameSite cookies, CSRF tokens, output encoding and sanitized rendering of user-generated content (XSS, §49). **Built in P10 (D-087):** served by admin-api from its own origin; CSP `default-src 'none'` with scripts and styles from self only (no inline code, no `eval`, no framing); every state-changing request needs the session's CSRF token, and cross-site requests (`Origin`, `Sec-Fetch-Site`) are refused before any handler; React renders user content as text and lint plus tests forbid raw HTML, inline styles and browser token storage; `no-store` on API responses; HSTS.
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
| 6 | Account takeover | OTP + rotating refresh with reuse detection (no device binding in V1, D-065) + Play Integrity; step-up for sensitive changes; session revocation | New-device alerts, refresh reuse, ASN change | Revoke sessions, freeze sensitive actions, notify | security log, sessions |
| 7 | Phone-number abuse | E.164 + HMAC uniqueness; OTP rate limits; blocked-hash list | OTP velocity, VOIP/virtual ranges (if available) | Block/rate-limit, review | security log |
| 8 | Multi-account fraud | One phone per account; device/destination linkage | Related-account graph | Case → admin action | fraud_cases |
| 9 | Referral farming | Immutable single referrer; no commission on registration; one level | Farming signals (§43) | Delay/review/reverse commission; freeze | commission events, fraud_cases |
| 10 | Self-trading | Block `buyer == seller`; related-account signals (§41) | Graph/device/destination links | Reject order or flag for review | fraud_signals |
| 11 | Circular trading | No seller identity on cards, no name search (§42); commission exclusions. (The random feed was dropped by the owner, D-049 item 3.) | Cycle detection A↔B, A→B→C→A | Hold rewards/commission; case | fraud_cases |
| 12 | Stolen content | Rights declaration, provenance, evidence review | Fingerprint matches, reports | Hide/freeze/remove, revoke licences, refund, suspend | reports, audit |
| 13 | Malware uploads | Quarantine, type allow-list, ClamAV, no execution, archive limits | Scanner verdicts | Reject, flag uploader | media processing log |
| 14 | API abuse | Auth, rate limits, Cloud Armor, size limits, Play Integrity | Rate-limit metrics, anomaly alerts | Throttle/block | security log |
| 15 | Database compromise | Private IP, IAM auth, least-privilege roles, app-level encryption of Restricted fields, no creds in client | DB audit logs, unusual query alerts | Rotate keys, incident response | Cloud audit logs |
| 16 | Admin compromise | IAP + MFA + RBAC + step-up + a single SUPER_ADMIN identity (no second approval, D-080) + no shared accounts | Admin action anomaly alerts, login alerts | Suspend admin, revert via adjustments | audit_logs (hash-chained) |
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
| 27 | Unauthorized local-content extraction | Encrypted cache, Keystore, FLAG_SECURE, no export, short sessions; watermark when enabled (deferred, D-048) | Watermark tracing of leaks (once enabled), abnormal open-session rates | Revoke licence/access, account action | owned_item_access_events |
| 28 | Licence provenance forgery | Platform rights records only after backend acceptance; external PDFs are evidence only; hashes | Evidence review, fingerprint conflicts | Reject, revoke chain, suspend | rights_evidence, licence_transfer_events |

---

## 14. Secrets and key management (§71, D-022)
- All secrets live in **Secret Manager**. Keys live in **Cloud KMS**. There are no service-account JSON keys anywhere (Workload Identity for CI; attached identities on Cloud Run).
- Local development uses emulators, locally generated throwaway keys and a git-ignored `.env.local` with non-production values only.
- Key rotation: HMAC key (versioned, with a re-hash migration plan), KMS automatic rotation for KEKs, and JWT signing-key rotation with a `kid`. The P6 payment-data rows store the data-key and HMAC-key versions, so rotation re-encrypts rows without a schema change (P12).
- The repository gets pre-commit and CI secret scanning. `.gitignore` covers `.env*`, `*.jks`, `*.keystore`, `*service-account*.json`, `google-services.json` (per-env managed) and DB dumps (§85).
- **Claude/automation rule:** never request or accept secrets in conversation. The owner places them directly into Secret Manager.

---

## 15. Security testing requirements (§81)
- **Backend:** unit, integration (real PostgreSQL), authorization matrix (every role × every endpoint), IDOR suite, payment/verification state tests, concurrency/race tests (order lock, capacity reservation, finalization, idempotency), fraud-rule tests, migration tests, and webhook tests only when a provider is enabled.
- **Mobile:** release-build tests, pinning/MITM tests, tamper tests, Play Integrity tests, secure-storage tests, deep-link tests, the FLAG_SECURE/no-export test, and a secret-scan of the APK.
- **Security:** dependency and container scanning, SAST, DAST, API fuzzing, file-upload attack corpus, authentication attacks, privilege escalation, rate-limit tests.
- **A professional penetration test before real money at meaningful scale** (§81).
