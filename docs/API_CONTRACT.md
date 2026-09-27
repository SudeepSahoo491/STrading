# STrading — Planned API Contract (v1)

Derived from `STrading.pdf` §3, §13–§17, §19–§22, §29–§33, §48–§50, §57, §59 and §60.

- Endpoints listed in PDF §59 are marked **[PDF]**.
- Endpoints added to support other PDF requirements are marked **[proposed]**, with the requirement they serve.

This is a *contract plan*. The OpenAPI schema generated in Phase 1 onward becomes the precise contract.

---

## 1. Global rules

- **Transport:** HTTPS only. Consumer API host `api.<domain>`; admin API host `admin-api.<domain>` behind IAP (D-013). No CORS on the consumer API.
- **Authentication:**
  - Consumer: `Authorization: Bearer <access JWT>` (D-005).
  - Sensitive routes also carry `X-Integrity-Token` (Play Integrity). `X-Device-Proof` (a Keystore-key signature over method + path + body hash + timestamp + nonce) is part of D-004, which is still Proposed. It is not built until D-004 is approved (D-042).
  - Admin: IAP header + admin session cookie (`HttpOnly`, `Secure`, `SameSite=Strict`) + CSRF token.
- **Authorization:** every endpoint checks permissions server-side and applies object-level ownership checks (§50). Another user's object returns `404 NOT_FOUND`.
- **Idempotency (§57):** mandatory `Idempotency-Key` (UUID) on every mutating money, entitlement or evidence endpoint, marked **🔁**. The server stores key + request fingerprint + response, scoped to the caller and endpoint. A same key with a different body returns `422 IDEMPOTENCY_KEY_REUSED`. A repeated request returns the stored response byte-for-byte with header `Idempotent-Replayed: true`. A missing or non-UUID key returns `422 VALIDATION_ERROR` (`loc: header.Idempotency-Key`). A duplicate arriving while the original is still running waits, and after 10 s returns `409 CONFLICT_STATE` (retry). A failed request does not consume its key. Keys are kept for 7 days (D-041).
- **Server-authoritative (🛡):** the server computes these fields and rejects or ignores them if the client sends them: price limits, reward, commission, capacity, status, verified flags, ownership, owner IDs, roles.
- **Validation:** Pydantic models with `extra="forbid"` (mass-assignment protection), strict types, string length limits and enum checks.
- **Money in responses:** `{ "amount_paise": 212900, "display": "₹2,129" }`. The client never computes money.
- **Pagination:** cursor-based, `?cursor=…&limit≤50`.
- **Rate limits:** per D-028. `429 RATE_LIMITED` includes `error.retry_after_seconds` and a `Retry-After` header (D-045).
- **Request size (§49, D-046):** every request body is limited to `STRADING_MAX_REQUEST_BODY_BYTES` (64 KiB by default). A larger declared or streamed body returns `413 PAYLOAD_TOO_LARGE`; a malformed or repeated `Content-Length` returns HTTP 400 `VALIDATION_ERROR`. Files never pass through the API: they go to storage through signed URLs (P4).

### Response envelope (§60)
```json
{ "success": true,  "data": { }, "request_id": "REQ-01J…" }
{ "success": false, "error": { "code": "PAYMENT_PENDING", "message": "Payment confirmation is still pending." }, "request_id": "REQ-01J…" }
```
Clients never see SQL errors, stack traces, secrets, provider credentials, fraud-engine details or admin notes.

### Error codes (initial set)
- **Authentication and authorization:** `UNAUTHENTICATED`, `SESSION_REVOKED`, `STEP_UP_REQUIRED`, `INTEGRITY_CHECK_FAILED`, `FORBIDDEN`, `NOT_FOUND`
- **Request handling:** `VALIDATION_ERROR`, `RATE_LIMITED`, `IDEMPOTENCY_KEY_REUSED`, `CONFLICT_STATE`
- **Sign-up (built in P3, D-043):** `USERNAME_UNAVAILABLE` (409), `SIGNUP_TICKET_INVALID` (401: expired, already used or unknown)
- **Statuses (P3, D-045):** `SESSION_REVOKED` 401, `STEP_UP_REQUIRED` 403, `INTEGRITY_CHECK_FAILED` 403, `TERMS_NOT_ACCEPTED` 403, `ACCOUNT_RESTRICTED` 403. `RATE_LIMITED` (429) carries `error.retry_after_seconds` and a `Retry-After` header.
- **Account:** `TERMS_NOT_ACCEPTED`, `ACCOUNT_RESTRICTED`, `BEHAVIOUR_RESTRICTED`
- **Selling:** `RIGHTS_NOT_VERIFIED`, `RESALE_NOT_PERMITTED`, `PRICE_LIMIT_EXCEEDED` (§76, carries `max_allowed`), `PRICE_BELOW_MINIMUM`
- **Buying:** `LISTING_UNAVAILABLE`, `ORDER_LOCKED`, `CANCEL_LIMIT_REACHED` (§17), `SELF_TRADE_BLOCKED`
- **Payment:** `PAYMENT_PENDING`, `VERIFICATION_PENDING`, `VERIFICATION_REJECTED`, `EVIDENCE_INVALID`
- **Owned Things:** `LICENSE_INACTIVE`, `CONTENT_ACCESS_DENIED`
- **Uploads:** `UPLOAD_REJECTED` (422), carrying `error.reason`: `TYPE_NOT_ALLOWED`, `TYPE_MISMATCH`, `SIZE_EXCEEDED`, `EXECUTABLE_CONTENT`, `POLYGLOT`, `ARCHIVE_UNSAFE`, `CORRUPT`, `MALWARE_DETECTED`, `MISSING_OBJECT` (D-047 item 19). Scanner and fingerprint internals are never returned.
- **System:** `MAINTENANCE_MODE`
- **Generic (added in P1, D-038):** `METHOD_NOT_ALLOWED` (405), `PAYLOAD_TOO_LARGE` (413), `INTERNAL_ERROR` (500), `SERVICE_UNAVAILABLE` (503). `VALIDATION_ERROR` may include `error.details: [{loc, type}]`, and input values are never echoed.

### Request correlation and health (P1, D-038)
- Every response carries `X-Request-ID` (server-generated `REQ-<ULID>`), equal to the envelope's `request_id`. Client-sent `X-Request-ID` values are ignored.
- `GET /health/live`: `{status: "alive"}`. `GET /health/ready`: `{status: "ready"}` or `503 SERVICE_UNAVAILABLE`. These infrastructure endpoints sit outside `/v1` and are not exposed publicly in the cloud (P12).
- The generated contract lives in `backend/openapi/api-v1.json`.

---

## 2. Authentication and account

| Method & path | Src | Auth | Notes |
|---|---|---|---|
| POST `/v1/auth/start` | [PDF] | none + integrity | **Built in P3.** Body `{phone}`; header `X-Integrity-Token`. Normalizes to E.164 (A-001), rate-limits (5 per phone and 300 per IP address per hour), returns `{nonce, expires_in_seconds}`. The nonce is single use, bound to the phone and lives 10 minutes. The response is identical whether or not the phone has an account. |
| POST `/v1/auth/verify` | [PDF] | none + integrity | **Built in P3.** Body `{firebase_id_token, nonce, client:{installation_id, platform:"ANDROID", app_version}}`. The backend verifies the Firebase token, takes the phone from the token only, and consumes the nonce for the same phone (§3). **Existing phone:** `{outcome:"SIGNED_IN", tokens:{token_type, access_token, access_token_expires_in, refresh_token, refresh_token_expires_in}, user:{public_id, username, phone_last4, status, capabilities, terms_required[]}}`. **New phone:** creates no account and returns `{outcome:"REGISTRATION_REQUIRED", signup_ticket, signup_ticket_expires_in}` (single use, 10 minutes, bound to the verified phone; D-043). `device_public_key` is added only if D-004 is approved (D-042). |
| POST `/v1/auth/register` | [proposed] D-043 | signup ticket + integrity | **Built in P3.** Body `{signup_ticket, username, client}`, answering `201`. Creates exactly one account, its auth identity, device and first session in one transaction (`UNIQUE(phone_lookup_hash)`). The username must match `^[A-Za-z][A-Za-z0-9_]{2,29}$` and be unique case-insensitively; a taken name returns `409 USERNAME_UNAVAILABLE` and the ticket stays usable. A phone that already has an account returns `409 CONFLICT_STATE`. Returns the same body as a successful sign-in. `referral_code` is added in P7 (Q-019); the referral is recorded only on account creation, is immutable, and self-referral is rejected. |
| POST `/v1/auth/refresh` | [proposed] §48 | refresh token + integrity | **Built in P3.** Body `{refresh_token}`. Rotates the token; each new refresh token lives 30 days from that rotation (D-042). Reusing a rotated token revokes the whole session (`401 SESSION_REVOKED`). A device proof is required only if D-004 is approved. |
| POST `/v1/auth/logout` | [PDF] | bearer | **Built in P3.** Server-side revoke of the current session: its access and refresh tokens stop working immediately. |
| GET `/v1/auth/sessions` | [proposed] §48 | bearer | **Built in P3.** `{sessions:[{session_id, platform, app_version, created_at, last_seen_at, current}]}`: the caller's live sessions only. |
| DELETE `/v1/auth/sessions/{session_id}` | [proposed] §48 | bearer | **Built in P3.** Revoke one of the caller's sessions. Another user's session answers `404`, like a missing one. |
| POST `/v1/auth/step-up` | [proposed] §48 | bearer + integrity | **Built in P3.** Body `{firebase_id_token}` from a fresh OTP for the same phone (`auth_time` within 5 minutes). Returns `{step_up_valid_until}`; step-up-protected actions accept the session for 5 minutes. |
| ~~POST `/v1/auth/password/change`~~ | [PDF] | — | **Not in V1** (D-044: consumer authentication is OTP-only). The route is not registered. It may return as an additive feature through a new owner decision. |
| GET `/v1/me` | [PDF] | bearer | **Built in P3.** `{public_id, username, phone_last4, status, capabilities:{can_buy, can_sell, can_create}, terms_required:[{document_type, version}]}`. Never the full phone. `behaviour_points_display` is added in P8. |
| POST `/v1/consents` | [proposed] §0A | bearer | **Built in P3.** Accept `{document_type, version}`; only the current version of a published document (policy `consent.requirements`, Q-040) is accepted. Repeating it is harmless. Returns the same body as `/v1/me`. |
| GET `/v1/config/public` | [proposed] §39 | bearer (or none) | Public UI config: banners, section order, price bands, announcements, maintenance flag, reward display template. |
| POST `/v1/account/deletion-request` | [proposed] Q-022 | bearer + step-up | Flow pending Q-022. |

---

## 3. Products, uploads and rights

| Method & path | Src | Auth | Idem | Notes |
|---|---|---|---|---|
| POST `/v1/uploads` | [proposed] §44 | bearer (`can_create`) | 🔁 | `{purpose, product_id, content_type, size_bytes}` → `{upload_id, signed_put_url, required_headers, expires_at}`. P4 purposes: `PRODUCT_FILE`, `RIGHTS_EVIDENCE` (payment evidence in P6). Checked against the active `uploads.rules` policy (D-048); no policy → `503`. The URL is a short-lived V4 signed PUT into quarantine, bound to the exact content type and a maximum size. No file name is collected. **The product must already exist** (`POST /v1/products` creates the draft first) **and belong to the caller**: another user's product answers `404`, and an upload never creates a product (D-047 item 3, owner clarification). |
| GET `/v1/products` | [PDF] | bearer | | Discovery (see §4 of this doc). Published only. |
| GET `/v1/products/{id}` | [PDF] | bearer | | Public detail (P5). Includes the §26 fields and the mandatory reward disclaimer text. No seller username (D-016 pending C-006). **In P4 (D-047 item 1): the owner's view only** (status, versions and their processing status, previews as 5-minute signed GET URLs); other callers get `404` until discovery exists. |
| GET `/v1/me/products` | [proposed] §13 | bearer | | The caller's own products for the Sell flow, cursor-paginated (D-047 item 1). |
| GET `/v1/rights-declarations/current` | [proposed] §6 | bearer | | The active `rights.declarations` policy: `{version, texts: {ORIGINAL_CREATION, LICENSED_RESALE}}`. No policy → `503` (D-048 item 6). |
| POST `/v1/products` | [PDF] | bearer (`can_create`) | 🔁 | Draft `{title, description, category, product_type, tags}`. In V1 `category` must equal `product_type` (D-048 item 5). |
| POST `/v1/products/{id}/versions` | [PDF] | owner (`can_create`) | 🔁 | `{upload_id}` → the upload is claimed once and processing starts (the media-processor, D-034). Only while the product is `DRAFT`. |
| POST `/v1/products/{id}/rights-declaration` | [PDF] | owner (`can_create`) | 🔁 | `{origin_type: ORIGINAL_CREATION \| LICENSED_RESALE, declaration_version, licensed_resale:{external_rights_holder, external_licence_id, external_licence_name, claimed_resale_allowed, claimed_transfer_allowed, external_licence_expires_at}}`. Recorded server-side with the policy version and the text hash (D-048 item 6). A stale `declaration_version` → `409`; no policy → `503`. The external licence fields are **evidence metadata only**, never the platform licence type (D-048 item 4). Only before submit. |
| POST `/v1/products/{id}/rights-evidence` | [PDF] | owner (`can_create`) | 🔁 | `{upload_id, evidence_type, supersedes_evidence_id?}`. Evidence only; never authoritative (§6). Types: `LICENCE_DOCUMENT`, `PURCHASE_RECEIPT`, `SOURCE_FILE`, `PROJECT_FILE`, `CREATION_METADATA`, `EARLIER_VERSION`, `OTHER`. A replacement creates a new version. |
| GET `/v1/products/{id}/rights` | [PDF] | owner/admin | | Rights summary: the seller's claims and the platform's accepted values, kept separate. |
| GET `/v1/products/{id}/provenance` | [PDF] | owner/admin | | Provenance chain up the parent links, with declarations and evidence summaries. Other users' products in the chain show only public ID, origin type and verification status. |
| GET `/v1/products/{id}/fingerprints` | [PDF] | **owner/internal only** (P4, D-048) | | Consumers other than the owner get `404`. The owner sees per file: role, SHA-256, the fingerprint kinds computed and when. Perceptual values and match signals are never returned (§41, fraud-sensitive). |
| POST `/v1/products/{id}/submit` | [PDF] | owner (`can_create`) | 🔁 | Submit for moderation: needs a `READY` version and a declaration (origin not `UNKNOWN`). Opens a moderation case; `UNKNOWN` can never be published (D-047 item 14). |
| POST `/v1/products/{id}/report` | [PDF] | bearer | 🔁 | **P8 (D-048).** `{category, reason, upload_ids[]}`. Categories combine §11 and §33. Creates a review case only. |
| GET/POST `/v1/products/{id}/reviews` | [proposed] §74 | bearer | 🔁 (POST) | POST requires a COMPLETED purchase by the caller, who is not the seller, with one review per order. |

---

## 4. Discovery

`GET /v1/products` [PDF], query parameters:
- `price_band` (an ID from public config; C-002)
- `category`, `licence_type`, `resale_permitted`
- `seed` (a server-issued random seed for the randomized feed, D-016)
- `cursor`
- `q` exists **only** if the owner enables free-text search (C-006)

Card fields: `listing_id, product_id, preview_url (short-lived), title, product_type, price{paise,display}, purchase_reward{paise,display,label:"₹___ (6.2% + ₹5)"}, licence_indicator`. There is no seller username or display name.

---

## 5. Listings and resale

| Method & path | Src | Auth | Idem | Notes |
|---|---|---|---|---|
| POST `/v1/listings/{id}/resale-preview` | [PDF] | owner | | `{price_paise}` → `{max_allowed{paise,display}, within_limit, explanation}`. Called while the user types (§13 step 7). 🛡 The maximum is always computed server-side. |
| POST `/v1/listings` | [PDF] | bearer (`can_sell`) | 🔁 | `{product_id, listing_type, source_license_id?, price_paise, destination_ids[]}`. Runs the full rights gate (§28), the 7-condition resale check (§6) and the capacity check. On failure returns `PRICE_LIMIT_EXCEEDED{max_allowed}` or `RESALE_NOT_PERMITTED`. |
| GET `/v1/listings/my` | [PDF] | bearer | | Own listings with status and remaining listing limit (§24). |
| GET `/v1/listings/{id}` | [PDF] | bearer | | Public or owner view. Owner extras only for the owner. |
| POST `/v1/listings/{id}/publish` | [PDF] | owner | 🔁 | Needs moderation approval; reserves capacity (D-015). |
| POST `/v1/listings/{id}/cancel` | [PDF] | owner | 🔁 | Releases the reservation. Not allowed while an order is active. |
| GET `/v1/listings/{id}/payment-instruction` | [PDF] | **seller of the listing** | | The seller's view of the active order's frozen instruction and evidence statuses (§18). Buyers get the instruction via `GET /v1/orders/{id}`. |
| POST `/v1/resale` | [PDF §57 idempotency list] | bearer | 🔁 | Alias of `POST /v1/listings` with `listing_type=RESALE`. Kept only if the owner wants a separate endpoint. |
| GET/POST/DELETE `/v1/payment-destinations` | [proposed] §13 step 8, §21, §88 | bearer + **step-up** for POST/DELETE | 🔁 | Up to 5 destinations. Bank data is encrypted and masked in responses. New destinations start as `PENDING_APPROVAL` (Q-012). Changes never affect running orders. |

---

## 6. Orders and manual payment

| Method & path | Src | Auth | Idem | Notes |
|---|---|---|---|---|
| POST `/v1/orders` | [PDF] | bearer (`can_buy`) + integrity | 🔁 | `{listing_id}` only. 🛡 Amount, reward snapshot and instruction are all server-chosen. Locks the listing (§17). Returns `{order_id, status, lock_expires_at, instruction:{route, amount, order_id, beneficiary_name?, account_number?, ifsc?, upi_vpa?, qr_url?}, pending:{access,licence,reward,capacity}}`. Errors: `ORDER_LOCKED`, `SELF_TRADE_BLOCKED`, `LISTING_UNAVAILABLE`. |
| GET `/v1/orders` | [PDF] | bearer | | Own orders as buyer or seller. |
| GET `/v1/orders/{id}` | [PDF] | buyer or seller of the order | | Authoritative status plus the instruction (buyer) or evidence statuses (seller). Clients re-fetch this; they never assume success (§62). |
| POST `/v1/orders/{id}/buyer-payment-evidence` | [PDF] | buyer + integrity | 🔁 | `{utr, upload_id, payment_route, amount_claimed_paise}`. Evidence pipeline (§16). Returns "Payment evidence submitted. Verification pending." |
| POST `/v1/orders/{id}/seller-payment-evidence` | [PDF] | seller + integrity | 🔁 | `{utr, upload_id}`. Starts or satisfies the seller evidence requirement. |
| GET `/v1/orders/{id}/verification-status` | [PDF] | buyer/seller | | `{status, buyer_evidence_status, seller_evidence_status, next_action}`. No fraud internals. |
| POST `/v1/orders/{id}/verification/request` | [PDF] | buyer/seller | 🔁 | Asks for verification or re-verification. Does nothing if verification is already queued. |
| POST `/v1/orders/{id}/cancel` | [PDF] | buyer (or seller per policy) | 🔁 | `{reason_code, reason_text?}` (includes `DESTINATION_UNAVAILABLE`, §21). Rejected with `CANCEL_LIMIT_REACHED` after 4 cancellations in 1 hour (§17). Not allowed after VERIFYING without admin involvement (proposed). |

## 7. Transaction verification

| Method & path | Src | Auth | Idem | Notes |
|---|---|---|---|---|
| POST `/v1/transaction-verification/{order_id}/run` | [PDF] | **system/admin only** (FINANCE/ADMIN) | 🔁 | Runs `TransactionVerificationService.verify_transaction`. In V1 it routes to manual review (D-017). Consumers can never call it. |
| GET `/v1/transaction-verification/{order_id}` | [PDF] | buyer/seller (summary), admin (detail) | | |
| POST `/v1/payment-review-cases/{id}/additional-evidence` | [PDF] | the requested party | 🔁 | `{upload_ids[], utr?, note}`. Admin-requested stronger evidence (§15). |

---

## 8. Licences and Owned Things

| Method & path | Src | Auth | Idem | Notes |
|---|---|---|---|---|
| GET `/v1/licenses` | [PDF] | bearer | | Own licences. |
| GET `/v1/licenses/{id}` | [PDF] | grantee/admin | | IDOR-protected (§50). |
| GET `/v1/licenses/{id}/certificate` | [PDF] | grantee/admin | | Short-lived signed URL to the generated certificate. |
| POST `/v1/licenses/{id}/transfer/resale` | [PDF] | **internal/admin** | 🔁 | Transfers happen only inside order finalization (§77). The consumer-facing resale entry point is `POST /v1/listings`. |
| GET `/v1/owned-items` | [PDF] | bearer | | Library. Available offline as cached metadata only. |
| GET `/v1/owned-items/{id}` | [PDF] | owner | | |
| POST `/v1/owned-items/{id}/open-session` | [PDF] | owner + integrity + device proof | | Checks licence, order, account, content and freeze status (§45). Returns `{session_id, expires_at (short), content_url (short-lived), wrapped_content_key, watermark}`. |
| POST `/v1/owned-items/{id}/sync-access` | [PDF] | owner | | Returns `{access_status, purge_required}`. |

## 9. Rewards, behaviour, balance history

| Method & path | Src | Notes |
|---|---|---|
| GET `/v1/rewards/summary` | [PDF] | Total purchase rewards; today's rewards. Labelled as non-cash. |
| GET `/v1/rewards/history` | [PDF] | Reward ledger entries. |
| GET `/v1/balance-history?filter=ALL\|BUY\|REWARD\|SELL\|COMMISSION` | [proposed] §31 | Separate categories. Each event has `{transaction_id, date, description, amount{paise,display}, status}`. No combined wallet. |
| GET `/v1/behaviour/summary` | [PDF] | `{points_display:"8.0 / 10", restriction_state, rules_version}` |
| GET `/v1/behaviour/history` | [PDF] | Events with rule text. |
| GET `/v1/earnings/summary` | [proposed] §30 | "Total Reward Earned Today" = purchase rewards + confirmed commission (components shown separately, C-014). "Total Earned" follows the same conceptual separation. |

## 10. Referral and team

| Method & path | Src | Notes |
|---|---|---|
| GET `/v1/referral/code` | [PDF] | `{code, share_link}` |
| GET `/v1/referral/dashboard` | [PDF] | Totals, active direct referrals, eligible volume, commission earned (daily + total), pending, reversed. |
| GET `/v1/referral/level-a` | [PDF] | Direct referrals (masked usernames per Q-019), eligible transactions, commission. |
| GET `/v1/referral/level-b` | [PDF] | Display only; commission is always ₹0. |
| GET `/v1/referral/commission-history` | [PDF] | Commission entries and reversals. |
| GET `/v1/team` | [PDF] | Aggregate for the TEAM tab. |

## 11. Support and notifications

| Method & path | Src | Idem | Notes |
|---|---|---|---|
| POST `/v1/support/tickets` | [PDF] | 🔁 | `{category, subject, message, related_order_id?}` |
| GET `/v1/support/tickets` | [PDF] | | Own tickets. |
| GET `/v1/support/tickets/{id}` | [PDF] | | Owner/staff. Shows the latest revision of each message ("edited" marker, D-010). |
| POST `/v1/support/tickets/{id}/messages` | [PDF] | 🔁 | |
| GET `/v1/notifications?category=` | [proposed] §24, §80 | | Message box (inbox), including the report section. |
| POST `/v1/notifications/{id}/read` | [proposed] | | |
| PUT `/v1/devices/push-token` | [proposed] §80 | | Register the FCM token. |

---

## 12. Admin API (`admin-api`) — §35–§39, §59

**Authentication:** IAP + admin session + MFA. **Authorization** per the SECURITY_MODEL matrix. 🔐 = step-up. 👥 = second approval above the threshold.

**Read endpoints [PDF]:**
- `/v1/admin/users`, `products`, `orders`, `payments`, `payment-evidence`, `verification`, `rewards`, `commissions`, `licenses`, `reports`, `fraud`, `behaviour`, `referral-accountability`, `owned-items`, `support`, `audit`
- Filterable and paginated.
- Per-user views of every ledger (A-002).
- Full phone and bank numbers are only decrypted through an explicit 🔐 "reveal" action that is audited.

**Mutating endpoints [PDF]:**

| Method & path | Idem | Notes |
|---|---|---|
| POST `/v1/admin/adjustments` | 🔁 | `{user_id, type, kind: DELTA\|SET_TO_TARGET, amount, case_id, reason}`. 🔐 and 👥 for high value. SET_TO_TARGET is super admin only (D-009 → D-039). Lists and per-user views exclude hidden adjustments unless the caller is SUPER_ADMIN (`include_hidden=true`). |
| POST `/v1/admin/adjustments/{id}/hide` | 🔁 | [proposed] D-039. SUPER_ADMIN + 🔐. `{reason}`. Hides from normal admin views only; the adjustment stays effective. Audited. |
| POST `/v1/admin/adjustments/{id}/unhide` | 🔁 | [proposed] D-039. SUPER_ADMIN + 🔐. `{reason}`. Audited. |
| POST `/v1/admin/freezes` | 🔁 | `{subject_type: USER\|LISTING\|SETTLEMENT\|ORDER\|REFERRAL_CODE, subject_id, action: FREEZE\|UNFREEZE\|BLOCK\|UNBLOCK, reason, case_id}` 🔐 |
| POST `/v1/admin/penalties` | 🔁 | `{user_id, case_id, penalty per policy_version}` 🔐 |
| POST `/v1/admin/config` | 🔁 | `{key, value, class, reason, effective_from}`. Rules per D-032. |

**Action endpoints [proposed]:** needed so that PDF admin capabilities are explicit, typed and audited rather than generic.

| Method & path | Purpose (PDF §) |
|---|---|
| POST `/v1/admin/bootstrap` | one-time super admin setup (§36, D-011) |
| POST `/v1/admin/auth/login`, `/mfa/verify`, `/step-up`, `/logout`, `/recovery/*` | admin authentication (§36) |
| POST `/v1/admin/invitations`, POST `/v1/admin/admins/{id}/approve \| suspend \| roles` | recruitment (§36, D-012) |
| POST `/v1/admin/payment-review-cases/{id}/decision` | VERIFY/REJECT → triggers finalization T5 (§15) 🔐 🔁. Roles FINANCE/ADMIN/SUPER_ADMIN; SUPPORT_AGENT pending Q-038. Whether VERIFY is allowed without seller evidence is pending Q-036. |
| POST `/v1/admin/payment-review-cases/{id}/request-evidence` | §15 |
| POST `/v1/admin/moderation/{id}/decision` | approve/reject listing (§13, §34) |
| POST `/v1/admin/reports/{id}/action` | §11 and §33 actions |
| POST `/v1/admin/reward-overrides` | §10 (D-030) 🔐 |
| POST `/v1/admin/refunds` | §64 🔐 👥 🔁 (the "POST /refunds" in the §57 list) |
| POST `/v1/admin/pricing-disputes/{id}/resolve` | §38 |
| POST `/v1/admin/behaviour/{user_id}/restore` | restore up to 4 (§18) 🔐 |
| POST `/v1/admin/intervention-cases/{id}/decision` | §21A |
| POST `/v1/admin/referral-accountability/{id}/decision` | §21A |
| POST `/v1/admin/payment-destinations/{id}/approve \| suspend` | Q-012 |
| POST `/v1/admin/support/tickets/{id}/messages`, PATCH `…/messages/{mid}` (creates a revision) | §32, D-010 |
| POST `/v1/admin/approvals/{id}/approve \| reject` | second-admin approval (§37) |
| POST `/v1/admin/feature-flags` | §35, D-032 (super admin 🔐) |
| GET `/v1/admin/system-health` | §35 |

---

## 13. Server-authoritative operations (summary)

The backend alone decides the following. Any client value for them is ignored:
- identity uniqueness, sessions and log-out (§1, §3)
- roles and capabilities (§4)
- rights and provenance acceptance (§6)
- resale eligibility, maximum price and capacity (§12, §76)
- order amount, instruction choice and snapshot (§14)
- verification outcome (§15)
- licence issue and transfer (§6)
- owned-item access and content sessions (§30, §45)
- reward and commission amounts and states (§9, §20)
- seller entitlement (§18)
- behaviour points (§21A)
- penalties, freezes and blocks
- refunds and adjustments (§37, §64)
- fraud decisions (§40)
- configuration (§39)

## 14. Future-only interfaces (not exposed)

`PaymentProvider`, `PayoutProvider` and `BillingRouter` provider modes, plus provider webhooks (`/v1/webhooks/{provider}`). They stay disabled while `FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER = FALSE` (§87, §88, §90). No routes are registered for them.
