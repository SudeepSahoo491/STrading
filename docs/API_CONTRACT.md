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
  - Sensitive routes also carry `X-Integrity-Token` (Play Integrity). `X-Device-Proof` (a Keystore-key signature over method + path + body hash + timestamp + nonce) is not required in V1 (D-004 resolved by D-065; optional future hardening); it is not part of the V1 contract.
  - Admin (built in P10, §12): IAP header (P12) + the admin session cookie (`HttpOnly`, `Secure`, `SameSite=Strict`) + MFA + the CSRF token; any `Authorization` header is refused.
- **Authorization:** every endpoint checks permissions server-side and applies object-level ownership checks (§50). Another user's object returns `404 NOT_FOUND`.
- **Idempotency (§57):** mandatory `Idempotency-Key` (UUID) on every mutating money, entitlement or evidence endpoint, marked **🔁**. The server stores key + request fingerprint + response, scoped to the caller and endpoint. A same key with a different body returns `422 IDEMPOTENCY_KEY_REUSED`. A repeated request returns the stored response byte-for-byte with header `Idempotent-Replayed: true`. A missing or non-UUID key returns `422 VALIDATION_ERROR` (`loc: header.Idempotency-Key`). A duplicate arriving while the original is still running waits, and after 10 s returns `409 CONFLICT_STATE` (retry). A failed request does not consume its key. Keys are kept for 7 days (D-041).
- **Server-authoritative (🛡):** the server computes these fields and rejects or ignores them if the client sends them: price limits, reward, commission, capacity, status, verified flags, ownership, owner IDs, roles.
- **Validation:** Pydantic models with `extra="forbid"` (mass-assignment protection), strict types, string length limits and enum checks.
- **Money in responses:** `{ "amount_paise": 212900, "display": "₹2,129" }`. The client never computes money.
- **Pagination:** cursor-based, `?cursor=…&limit≤50`.
- **Rate limits:** per D-028. `429 RATE_LIMITED` includes `error.retry_after_seconds` and a `Retry-After` header (D-045). Every authenticated consumer `GET` may answer `429` from the per-user read bucket (120 per 60 seconds, owner Q-061, D-086), except the licence certificate (its own bucket) and Owned Things content streaming (bound to a rate-limited content session).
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
- **Selling:** `RIGHTS_NOT_VERIFIED`, `RESALE_NOT_PERMITTED`, `PRICE_LIMIT_EXCEEDED` (§76, carries `max_allowed`), `PRICE_BELOW_MINIMUM` (carries `min_allowed`; ₹101, D-049 item 12)
- **Buying:** `LISTING_UNAVAILABLE`, `ORDER_LOCKED`, `CANCEL_LIMIT_REACHED` (§17), `PAIR_DAILY_LIMIT_REACHED` (409, D-151: the same two accounts place at most 2 orders a day between them), `SELF_TRADE_BLOCKED`
- **Payment:** `PAYMENT_PENDING`, `VERIFICATION_PENDING`, `VERIFICATION_REJECTED`, `EVIDENCE_INVALID`
- **Owned Things and certificates (P7):** `LICENSE_INACTIVE` (403), `CONTENT_ACCESS_DENIED` (403), `ACCESS_GRANT_EXPIRED` (403)
- **Referrals (P7):** `REFERRAL_UNAVAILABLE` (409; one generic answer for an unknown, blocked or foreign attribution)
- **Uploads:** `UPLOAD_REJECTED` (422), carrying `error.reason`: `TYPE_NOT_ALLOWED`, `TYPE_MISMATCH`, `SIZE_EXCEEDED`, `EXECUTABLE_CONTENT`, `POLYGLOT`, `ARCHIVE_UNSAFE`, `CORRUPT`, `MALWARE_DETECTED`, `MISSING_OBJECT` (D-047 item 19). Scanner and fingerprint internals are never returned.
- **System:** `MAINTENANCE_MODE` (503, built D-119: the SUPER_ADMIN's message; only new business is refused, see `/v1/config/public`)
- **Generic (added in P1, D-038):** `METHOD_NOT_ALLOWED` (405), `PAYLOAD_TOO_LARGE` (413), `INTERNAL_ERROR` (500), `SERVICE_UNAVAILABLE` (503). `VALIDATION_ERROR` may include `error.details: [{loc, type}]`, and input values are never echoed.

### Request correlation and health (P1, D-038)
- Every response carries `X-Request-ID` (server-generated `REQ-<ULID>`), equal to the envelope's `request_id`. Client-sent `X-Request-ID` values are ignored.
- `GET /health/live`: `{status: "alive"}`. `GET /health/ready`: `{status: "ready"}` or `503 SERVICE_UNAVAILABLE`. These infrastructure endpoints sit outside `/v1` and are not exposed publicly in the cloud (P12).
- The generated contract lives in `backend/openapi/api-v1.json`.

---

## 2. Authentication and account

| Method & path | Src | Auth | Notes |
|---|---|---|---|
| POST `/v1/auth/start` | [PDF] | none + integrity | **Built in P3.** Body `{phone}`; header `X-Integrity-Token`. Normalizes to E.164 (A-001), rate-limits (5 per phone and 300 per IP address per hour), returns `{nonce, expires_in_seconds}`. The nonce is single use, bound to the phone and lives 10 minutes. **D-143 (owner, 2026-11-18): the app only signs in.** A number with no account (or a deleted one) is refused with `404 PHONE_NOT_REGISTERED` before any nonce is issued, so the app asks Firebase for no SMS. The rate limits apply first. (Local and test may switch app registration on for fixtures; every real environment refuses that setting.) |
| POST `/v1/auth/verify` | [PDF] | none + integrity | **Built in P3.** Body `{firebase_id_token, nonce, client:{installation_id, platform:"ANDROID", app_version}}`. The backend verifies the Firebase token, takes the phone from the token only, and consumes the nonce for the same phone (§3). **Existing phone:** `{outcome:"SIGNED_IN", tokens:{token_type, access_token, access_token_expires_in, refresh_token, refresh_token_expires_in}, user:{public_id, username, phone_last4, status, capabilities, terms_required[]}}`. **New phone:** creates no account and returns `{outcome:"REGISTRATION_REQUIRED", signup_ticket, signup_ticket_expires_in}` (single use, 10 minutes, bound to the verified phone; D-043). `device_public_key` is added only if D-004 is approved (D-042). **P8 (B4):** a phone on the audited block list gets the same generic `401` as any failed verification. |
| POST `/v1/auth/register` | [proposed] D-043 | signup ticket + integrity | **D-143: refused with `404 PHONE_NOT_REGISTERED` in every real environment; new members register on the website. `verify` likewise never returns `REGISTRATION_REQUIRED` there.** **Built in P3.** Body `{signup_ticket, username, client}`, answering `201`. Creates exactly one account, its auth identity, device and first session in one transaction (`UNIQUE(phone_lookup_hash)`). The username must match `^[A-Za-z][A-Za-z0-9_]{2,29}$` and be unique case-insensitively; a taken name returns `409 USERNAME_UNAVAILABLE` and the ticket stays usable. A phone that already has an account returns `409 CONFLICT_STATE`. Returns the same body as a successful sign-in. **Built in P7 (D-069, D-074):** an optional `referral_confirmation` (`ro_…`) is the single-use token that `referral-preview` issued for **this** ticket; the app sends it only when the user tapped *Confirm referral*. There is no referral-code field and no referrer field: the client never names a referrer. The referral is recorded only in this account-creation transaction and is immutable. A consumed, foreign, expired or blocked attribution returns `409 REFERRAL_UNAVAILABLE` and the whole registration rolls back, so the ticket stays usable. |
| POST `/v1/auth/referral-preview` | [proposed] D-069 | signup ticket + integrity | | **Built in P7.** Body `{signup_ticket, referral_code}` (the code the App Link carried). Returns `{referrer_display: "su***p", referral_confirmation, expires_at}` for the confirmation screen. Needs a valid, unused ticket (else `401 SIGNUP_TICKET_INVALID`); rate-limited per IP. An unknown or blocked code, or an inactive referrer, gets the generic `409 REFERRAL_UNAVAILABLE`. Records no referral. |
| POST `/v1/auth/refresh` | [proposed] §48 | refresh token + integrity | **Built in P3.** Body `{refresh_token}`. Rotates the token; a refresh token has no fixed lifetime unless `STRADING_REFRESH_TOKEN_TTL_DAYS` is set (then measured from each rotation), and `refresh_token_expires_in` is `null` without one (D-099, superseding D-042's 30 days). Reusing a rotated token revokes the whole session (`401 SESSION_REVOKED`). A device proof is required only if D-004 is approved. **P8 (B5, D-076):** a failed integrity verdict revokes the session (`SUSPICIOUS`) before `INTEGRITY_CHECK_FAILED`; a missing token is only refused. A refresh from another coarse network records a `NETWORK_CHANGED` signal and never revokes. **P11 (B6, D-091):** rate limited per client IP address (`auth.refresh.ip`, default 300 per 60-second window, configurable; generous because of carrier-grade NAT). The limit runs before the integrity check and before any token is read, so over the limit the answer is `429 RATE_LIMITED` with `retry_after_seconds` and `Retry-After`, and the presented refresh token stays valid. Redis unavailable: `503 SERVICE_UNAVAILABLE` (fail closed, D-045). |
| POST `/v1/auth/logout` | [PDF] | bearer | **Built in P3.** Server-side revoke of the current session: its access and refresh tokens stop working immediately. |
| GET `/v1/auth/sessions` | [proposed] §48 | bearer | **Built in P3.** `{sessions:[{session_id, platform, app_version, created_at, last_seen_at, current}]}`: the caller's live sessions only. |
| DELETE `/v1/auth/sessions/{session_id}` | [proposed] §48 | bearer | **Built in P3.** Revoke one of the caller's sessions. Another user's session answers `404`, like a missing one. |
| POST `/v1/auth/step-up` | [proposed] §48 | bearer + integrity | **Built in P3.** Body `{firebase_id_token}` from a fresh OTP for the same phone (`auth_time` within 5 minutes). Returns `{step_up_valid_until}`; step-up-protected actions accept the session for 5 minutes. **P8 (B5):** a failed integrity verdict revokes the session. |
| ~~POST `/v1/auth/password/change`~~ | [PDF] | — | **Not in V1** (D-044: consumer authentication is OTP-only). The route is not registered. It may return as an additive feature through a new owner decision. |
| GET `/v1/me` | [PDF] | bearer | **Built in P3.** `{public_id, username, phone_last4, status, capabilities:{can_buy, can_sell, can_create}, terms_required:[{document_type, version}]}`. Never the full phone. `behaviour_points_display` is added in P8. **Built in P8:** `behaviour_points_display` ("8.0 / 10"). |
| POST `/v1/consents` | [proposed] §0A | bearer | **Built in P3.** Accept `{document_type, version}`; only the current version of a published document (policy `consent.requirements`, Q-040) is accepted. Repeating it is harmless. Returns the same body as `/v1/me`. **Built in P7 (D-073, D-075):** when this acceptance completes a newly registered account's mandatory terms for the first time, the same transaction claims a first-1000 promotional slot while any remain, through the trusted database function: slot, random ₹300–₹500 amount, grant, audit event and capacity credit, or nothing at all if any part fails. The account status never stops the grant; an already restricted account's bonus starts locked; every restriction is reversible (D-076), so there is no permanent-restriction case. The response does not change; the grant appears in the reward history. |
| GET `/v1/config/public` | [built D-119] §39 | none | `{maintenance: {active, message, since}}`, served from a few-second cache. The other §39 keys (banners, section order, announcements, reward template) stay open (Q-063). |
| POST `/v1/account/deletion-request` | [proposed] Q-022 | bearer + step-up | Flow pending Q-022. |

---

## 3. Products, uploads and rights

| Method & path | Src | Auth | Idem | Notes |
|---|---|---|---|---|
| POST `/v1/uploads` | [proposed] §44 | bearer (`can_create`) | 🔁 | `{purpose, product_id, content_type, file_name, size_bytes}` → `{upload_id, signed_put_url, required_headers, expires_at}`. P4 purposes: `PRODUCT_FILE`, `RIGHTS_EVIDENCE` (payment evidence in P6). Checked against the active `uploads.rules` policy (D-048); no policy → `503`. The URL is a short-lived V4 signed PUT into quarantine, bound to the exact content type and a maximum size. **D-067:** only the V1 allowlist (JPG/JPEG, PNG, WebP, SVG, PDF, MP4, MKV, MP3); `file_name`'s extension must belong to `content_type` (`UPLOAD_REJECTED` reason `EXTENSION_MISMATCH`); only the extension is stored, never the name. SOFTWARE, 3D_ASSET and OTHER accept nothing (`TYPE_NOT_ALLOWED`). **The product must already exist** (`POST /v1/products` creates the draft first) **and belong to the caller**: another user's product answers `404`, and an upload never creates a product (D-047 item 3, owner clarification). |
| GET `/v1/products` | [PDF] | bearer | | **Not built in P5.** Discovery is the listing endpoint `GET /v1/listings` (§4, D-049 item 3); D-052. |
| GET `/v1/products/{id}` | [PDF] | bearer | | The public detail of a product on sale is the listing detail `GET /v1/listings/{id}` (§5; §26 fields, the reward disclaimer, no seller identity, D-052). This endpoint stays the owner's product view. **In P4 (D-047 item 1): the owner's view only** (status, versions and their processing status, previews as 5-minute signed GET URLs); other callers get `404` until discovery exists. |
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
| POST `/v1/products/{id}/report` | [PDF] | bearer (`can_buy`) | | **Built in P8 (D-048, D-076, D-077).** `{category, reason, listing_id?, attachment_upload_ids[0..5]}` (attachments added in P9, D-078: support-attachment uploads, at most five per report; repeating an open report adds them to it); categories combine §11 and §33. An approved product not created by the caller, else `404`/`409`. Opens or joins the product's non-blocking review case and records a signal; never hides a listing or punishes anyone. One open report per reporter and product (repeating returns it); 20 per hour. Returns `{report_id, status, message}`. |
| GET/POST `/v1/products/{id}/reviews` | [proposed] §74 | bearer (POST `can_buy`) | 🔁 (POST) | **Built in P9 (D-078, D-079).** POST `{order_id, rating 1–5, text?}` requires the caller's own `COMPLETED`, unrefunded order of this product; never the product's creator or the order's seller; one per order and one per product (`409`); final once posted; 10 per day. GET: visible reviews of an approved product with masked reviewer names and `{count, average_rating}`. Moderation (P10 endpoint) only hides and unhides, never for being negative. |

---

## 4. Discovery (P5; D-049 item 3, D-052)

`GET /v1/listings`, the listing discovery endpoint (PDF §59 names `GET /v1/products`; that list endpoint is not built, D-052). Bearer. Query parameters, validated server-side (unknown parameters are ignored; there is no search parameter):
- `price_band` (optional): a band ID from `price_bands` in the response: `100_500`, `500_1999` or `2000_10000`, exactly the PDF §8 bands (D-049 item 11), from the versioned `discovery.price_bands` policy. They are discovery filters, never listing-price limits. Bands apply as written, inclusive at both ends (a ₹500 listing is in both of the first two); prices are in paise, so ₹1,999.01–₹1,999.99 is in no band but listed without a filter. An unknown band answers `422`.
- `sort` (optional): `newest` (default: newest published first, §27 freshness), `price_asc` (lower → higher) or `price_desc` (higher → lower). Price sorting works with or without a band. Anything else answers `422`.
- `cursor` (opaque, server-issued, bound to the sort) and `limit` (1–50, default 20).
- **No** free-text search, no random order, and no category, licence-type or rating filters in P5 (D-049 item 3; D-052).

Rules:
- Only available listings are returned: `PUBLISHED` (or `LOCKED` by a hold that has expired), on an `APPROVED` product, from an `ACTIVE` seller, and for RESALE on a licence that is still `ACTIVE`. `DRAFT`, `PENDING_CONTROLS` (D-051 item 3), `LOCKED`, `SOLD`, `CANCELLED`, `FROZEN` and `REMOVED` listings never appear.
- Filtering and sorting happen in the database query, never on the client. A refresh reflects the current availability: a listing held by a buyer disappears at once.

Response: `{items[], next_cursor, price_bands[{band_id, min, max}], price_band, sort}`. Card fields: `listing_id, product_id, product_type, title, price{amount_paise, display}, purchase_reward{amount_paise, display, label: "₹129 (6.2% + ₹5)"}, licence{code, name, resale_allowed, transferable}, preview_url` (a short-lived signed URL of the P4 preview). The purchase reward uses the approved formula (D-040); per-listing overrides arrive with P6 (C-004). There is no seller username, display name or other seller identity (§42 owner note).

---

## 5. Listings and resale (P5; D-049, D-051, D-052)

| Method & path | Src | Auth | Idem | Notes |
|---|---|---|---|---|
| POST `/v1/listings/resale-preview` | [PDF] §13 step 7 | bearer (`can_sell`) | | `{listing_type, product_id? (ORIGINAL), source_license_id? (RESALE), price_paise?}` → `{max_allowed, min_allowed, within_limit, explanation}`. Called while the user types, before the listing exists (D-052). Runs the rights gate. 🛡 The effective maximum = the lower of the policy maximum (₹10,000) and the seller's available capacity, computed server-side (capacity = purchase lots + confirmed commission + ₹5 sale rewards − reservations, D-065 item 1; the only endpoint that exposes it); the minimum is ₹101. A client-sent `max_allowed` or capacity field is refused with `422`. Worded as "You can currently list this product up to ₹X", never as a balance (§79). |
| POST `/v1/listings` | [PDF] | bearer (`can_sell`) | 🔁 | `{listing_type: ORIGINAL \| RESALE, product_id (ORIGINAL only), source_license_id (RESALE only), licence_type_code (ORIGINAL only: PERSONAL_NO_RESALE or PERSONAL_RESALE, D-051), price_paise, display_title?, display_description?}` → `201` a `DRAFT`. ORIGINAL: the seller's own `APPROVED` product with accepted `ORIGINAL_CREATION` provenance, a `READY` version and no open moderation case (owner rule A, D-049 item 6). RESALE: the seller's own `ACTIVE` licence that allows resale and transfer, on an authorized product that is not frozen or suspended (§6), with no second moderation; one open listing per licence. Then the price limits. Errors: `PRICE_BELOW_MINIMUM{min_allowed}`, `PRICE_LIMIT_EXCEEDED{max_allowed}`, `RIGHTS_NOT_VERIFIED`, `RESALE_NOT_PERMITTED`, `CONFLICT_STATE`, `404` for someone else's product or licence. **No payment destinations in P5** (P6). 🛡 Unknown fields (a maximum price, capacity, `verified`, `approved`, `resale_allowed`, `moderation_passed`, `role`, `status`…) are refused with `422`; prices are strict integers. |
| PATCH `/v1/listings/{id}` | [proposed] D-049 item 6, D-052 | owner (`can_sell`) | 🔁 | `display_title`, `display_description` (ORIGINAL and RESALE, in `DRAFT`, `PENDING_CONTROLS` or `PUBLISHED`, no re-moderation), and `price_paise` only in `DRAFT` (limits re-checked). It can never change the product, version, file, licence code or source licence. |
| GET `/v1/listings/my` | [PDF] | bearer | | Own listings in every status, newest first, cursor paging. The listing limit is shown only while a listing is being created (§12), through `resale-preview`. |
| GET `/v1/listings/{id}` | [PDF] | bearer | | The seller gets the owner view (status, control results, reservation snapshot, availability). Everyone else gets the public detail (§26: preview, title, type, description, file information, price, licence, resale rights, purchase reward with the verbatim disclaimer, version; no seller identity) only while the listing is available, otherwise `404`. |
| POST `/v1/listings/{id}/publish` | [PDF] | owner (`can_sell`) | 🔁 | `DRAFT` → `PENDING_CONTROLS` while any P8 control is pending (until the P8 listing checks record their results, D-077), or `PUBLISHED` when every control has passed. Re-checks the gate and the limits and **reserves the capacity** in one transaction under the seller's capacity lock (D-015, D-052). **Owner (D-064 item 6):** listings of ₹5,000 or more require a fresh step-up (§48), from the versioned `listing.step_up` policy, checked at create, at a price change and at publish: `403 STEP_UP_REQUIRED` (D-065). |
| POST `/v1/listings/{id}/cancel` | [PDF] | owner (`can_sell`) | 🔁 | → `CANCELLED`; releases the reservation. Refused (`CONFLICT_STATE`) while a buyer's hold is live. |
| *(no endpoint)* buyer hold, release, expiry, sale | D-052 | — | — | Service interfaces for P6 (`hold_listing`, `release_hold`, `expire_holds`, `complete_sale`). A lost Buy race answers `LISTING_UNAVAILABLE` (P6). |
| *(no endpoint)* control results | D-049 item 9 | — | — | The P8 interface (`record_control_result`); the consumer API role cannot record a P8 control as anything but `PENDING_CONTROL`. |
| *(no endpoint)* staff decisions | D-049 item 5 | — | — | Product moderation and listing freeze are **service-layer use cases** for staff with the moderation role. No P5 endpoint exposes them; P10 adds the admin API. |
| GET `/v1/listings/{id}/payment-instruction` | [PDF] | **seller of the listing** | | **Not built in P6 (D-063).** The seller sees the active order, its frozen route and the evidence statuses through `GET /v1/orders/{id}` (masked destination only); buyers get the full instruction there. |
| PUT `/v1/listings/{id}/payment-destinations` | [proposed] §13 step 8, D-062 item 2 | owner (`can_sell`) | 🔁 | **P6.** `{destination_ids[1..5]}`: which of the seller's saved destinations this listing offers, in order of preference. Only the seller's own non-removed destinations; a listing with none offers no payment route and cannot be bought. The public listing detail shows only the offered routes (`payment_routes: ["BANK","UPI","QR"]`), never the details. |
| POST `/v1/resale` | [PDF §57 idempotency list] | bearer | 🔁 | Alias of `POST /v1/listings` with `listing_type=RESALE`. Not built; kept only if the owner wants a separate endpoint. |
| GET/POST/DELETE `/v1/payment-destinations` | [proposed] §13 step 8, §21, §88 | bearer (`can_sell`) + **step-up** for POST/DELETE | 🔁 | **P6** (D-049 item 8, D-062 item 2). Up to 5 non-removed destinations (`DESTINATION_LIMIT_REACHED`, also enforced by a database trigger). POST `{type: BANK\|UPI\|QR, beneficiary_name?, account_number?, ifsc?, upi_vpa?, qr_upload_id?}`. Bank and UPI data are encrypted at rest (AES-GCM) and returned masked only. **No approval step** (D-062 supersedes the earlier `PENDING_APPROVAL` proposal): a saved destination is `ACTIVE` at once. Removing one never affects running orders, which keep their frozen snapshot. **Owner (D-064 item 2e):** DELETE is refused with `409 DESTINATION_IN_USE` while an open order's frozen instruction uses the destination (service check under a row lock, plus a database guard; D-065). |
| POST `/v1/payment-destinations/qr-uploads` | D-062 item 2 | bearer (`can_sell`) | 🔁 | `{content_type, size_bytes}` → a signed upload grant for a UPI QR image (`PAYMENT_QR` purpose), processed by the media pipeline before POST `/v1/payment-destinations` can use it. Owner limits (D-064 item 7): JPEG/PNG/WebP ≤ 4 MiB. |
| POST `/v1/payment-destinations/{id}/reactivate` | D-062 item 3 | bearer (`can_sell`) + **step-up** | 🔁 | Re-activates a destination paused by the health rule (3 distinct buyers citing "not working" within 1 hour, versioned policy); its count restarts. |

Error statuses: `PRICE_LIMIT_EXCEEDED` 422 (`max_allowed`), `PRICE_BELOW_MINIMUM` 422 (`min_allowed`), `RIGHTS_NOT_VERIFIED` 409, `RESALE_NOT_PERMITTED` 403, `LISTING_UNAVAILABLE` 409. A missing or malformed P5 policy answers `503`.

### Listing states (P5; full rules in DATABASE_MODEL §5)

| Status | Available to buyers | Seller capacity reservation | Reached by |
|---|---|---|---|
| `DRAFT` | no | none | `POST /v1/listings` |
| `PENDING_CONTROLS` | **no** (D-051 item 3) | `ACTIVE` | publish while a required control is `PENDING_CONTROL` |
| `PUBLISHED` | **yes**, while seller, product and licence stay eligible | `ACTIVE` | every control passed (P8); a released or expired buyer hold |
| `LOCKED` | no (yes again once the hold expires) | `ACTIVE` | a buyer's hold (P6 order creation calls the P5 hold; exactly one buyer wins) |
| `SOLD` | never again | `CONSUMED` | the verified sale (P6 finalization) |
| `CANCELLED` | never again | `RELEASED` | the seller cancels (not while a hold is live) |
| `FROZEN` | no | kept until the case is decided | a staff freeze or a failed control (P8/P10) |
| `REMOVED` | never again | `RELEASED` | staff removal (P10) |

A cancelled order releases only the buyer's hold; the seller's reservation stays (D-052).

---

## 6. Orders and manual payment

| Method & path | Src | Auth | Idem | Notes |
|---|---|---|---|---|
| POST `/v1/orders` | [PDF] | bearer (`can_buy`) | 🔁 | **P6.** `{listing_id, payment_route: BANK\|UPI\|QR}` (the buyer chooses the route at BUY, §0A, D-062 item 2). 🛡 Amount, reward snapshot, destination and instruction are all server-chosen; client prices are never read. In one transaction: holds the listing for **29 minutes** (D-056), freezes exactly one healthy destination of the route into the order's instruction snapshot, snapshots the purchase reward, and opens the provisional settlement record (D-061). Returns the `OrderOut` below with the full instruction. Errors: `ORDER_ALREADY_LOCKED` (409, "Order already locked.": another buyer holds it, D-109), `LISTING_UNAVAILABLE` (409; the seller buying their own listing), `PAYMENT_ROUTE_UNAVAILABLE` (409; no healthy destination of that route, so no order is created), `503` (a P6 policy missing). |
| GET `/v1/orders` | [PDF] | bearer | | Own orders as buyer or seller, newest first, opaque cursor. **D-110:** each row also carries `next_action`, `lock_expires_at`, `seller_evidence_deadline` (seller, while evidence is outstanding) and `settlement_status` (seller only). |
| GET `/v1/orders/{id}` | [PDF] | buyer or seller of the order (others `404`) | | **D-080 item 7:** after an underpayment the buyer sees `payment_shortfall` (what is still to pay), the next action `PAY_REMAINING_AMOUNT`, a "Payment failed" message and the full frozen instruction again; the seller sees neither. `OrderOut`: `{order_id, role, status, message, next_action, listing_id, product_id, title, amount, payment_route, purchase_reward? (buyer, pending until COMPLETED), seller_bonus? (seller, D-062 item 1), pending{product_access, licence, reward, resale_capacity}, buyer_evidence_status, seller_evidence_status, lock_expires_at, instruction?, review_request?, review_case_id? (the party asked for evidence), seller_evidence_deadline? (D-3), settlement_status? (seller), timestamps}`. The buyer gets the full account number, UPI ID and a short-lived QR URL only while the order awaits payment; otherwise, and always for the seller, masked values only. Clients re-fetch this; they never assume success (§62). **P8 (D-076 item 4):** for the buyer only, `outstanding_penalty: {penalty, total_obligation, payable_to_seller, note}` when an account penalty was outstanding at order creation; the seller is paid only `amount`, never the penalty. |
| POST `/v1/orders/{id}/evidence-uploads` | D-060 | buyer or seller of the order | 🔁 | `{content_type, size_bytes}` → a signed upload grant for one payment screenshot (`PAYMENT_EVIDENCE`; owner limits, D-064 item 7: JPEG/PNG/WebP ≤ 8 MiB). The media pipeline scans it, then runs OCR and the integrity analysis (D-060). The buyer's grant is refused with `EVIDENCE_WINDOW_CLOSED` once the 29-minute window has passed. |
| POST `/v1/orders/{id}/buyer-payment-evidence` | [PDF] | buyer | 🔁 | `{utr, amount_paise, payment_route, upload_id}`. Within the 29-minute window (upload, scan and acceptance included, D-056). Evidence pipeline (§16). Returns "Payment evidence submitted. Verification pending." A rejected upload answers `UPLOAD_REJECTED`. |
| POST `/v1/orders/{id}/seller-payment-evidence` | [PDF] | seller | 🔁 | `{utr, amount_paise?, payment_route, upload_id}`: the seller's own record of the money received. **D-111:** the app sends no amount; it is read from the screenshot. Refused with `CONFLICT_STATE` until the buyer's evidence is accepted (D-055). Once both packages are accepted, matching runs automatically (D-060). |
| POST `/v1/orders/{id}/payment-not-received` | D-059 | seller | 🔁 | `{note?}`. A review signal only: it opens or updates the payment review case, never satisfies the seller-evidence requirement, never stops the timer and never changes the order state. |
| GET `/v1/legal-documents/{document_type}` | D-109 | bearer | | `{document_type, version, title, body}`: the owner's text from the policy `legal.documents`; `404` when there is none. |
| GET `/v1/orders/{id}/verification-status` | [PDF] | buyer/seller | | `{order_id, status, message, buyer_evidence_status, seller_evidence_status, next_action}`. No checks, scores, OCR readings or fraud internals. |
| POST `/v1/orders/{id}/verification/request` | [PDF] | buyer/seller (others `404`) | 🔁 | **The explicit help request (D-068).** **P9 (D-078):** the request also opens (or joins) the party's linked support ticket; and a paid amount that differs from the order amount while the UTRs and evidence otherwise match now opens review automatically, without this request. Verification itself runs automatically (D-060). A mismatch is held (`VERIFYING`, `next_action: REQUEST_HELP`) and never reaches staff by itself. This request records `REVIEW_REQUESTED` (audited). The order-jobs worker then opens the review case and moves the order to `UNDER_REVIEW`; the response says "Help requested. Staff will review the payment details." `409` unless the order is held; a no-op once review is open. Nothing is added or deducted (D-066). |
| POST `/v1/orders/{id}/cancel` | [PDF] | buyer | 🔁 | `{reason_code: DESTINATION_NOT_WORKING\|CHANGED_MIND\|OTHER, reason_text?}`. Only while the order is `AWAITING_BUYER_EVIDENCE` (D-055); afterwards cancellation is staff handling only. `DESTINATION_NOT_WORKING` counts toward the destination health rule (D-062 item 3). Rejected with `CANCEL_LIMIT_REACHED` (429) after 4 cancellations in 1 hour (§17, versioned policy). Releases the buyer's hold. |

## 7. Transaction verification

| Method & path | Src | Auth | Idem | Notes |
|---|---|---|---|---|
| POST `/v1/transaction-verification/{order_id}/run` | [PDF] | **system/admin only** | 🔁 | **Not built in P6 (D-063).** The order-jobs worker runs `TransactionVerificationService.verify_order` once both evidence packages are accepted: it completes only when every D-060 control passes, and holds anything failed, conflicting or uncertain in `VERIFYING`, with no staff case until a party asks for help (D-068; never an automatic rejection). The staff re-run is built in P10 (`POST /v1/admin/orders/{id}/verification/run`, §12). Consumers can never trigger verification. |
| GET `/v1/transaction-verification/{order_id}` | [PDF] | buyer/seller of the order | | The same summary as `verification-status`. The admin detail view is built in P10 (§12). |
| POST `/v1/payment-review-cases/{id}/evidence-uploads` | §15 | the requested party | 🔁 | `{content_type, size_bytes}` → an upload grant for requested additional evidence (`ADDITIONAL_EVIDENCE`; owner limits, D-064 item 7: JPEG/PNG/WebP ≤ 8 MiB, PDF ≤ 15 MiB, MP4 H.264/AAC ≤ 50 MiB; no archives). Only while the case is `AWAITING_EVIDENCE` from that party. |
| POST `/v1/payment-review-cases/{id}/additional-evidence` | [PDF] | the requested party | 🔁 | `{upload_ids[1..5], utr?, note?}`. Staff-requested stronger evidence (§15), or the evidence of the remaining amount after an underpayment (D-080 item 7); SUPER_ADMIN decides, and approval is never below the order amount. |

Error statuses (P6): `LISTING_UNAVAILABLE` 409, `PAIR_DAILY_LIMIT_REACHED` 409 (D-151), `PAYMENT_ROUTE_UNAVAILABLE` 409, `EVIDENCE_WINDOW_CLOSED` 409, `DESTINATION_LIMIT_REACHED` 409, `DESTINATION_IN_USE` 409, `CANCEL_LIMIT_REACHED` 429, `UPLOAD_REJECTED` 422 (reasons `TYPE_NOT_ALLOWED`, `EXTENSION_MISMATCH`, `SIZE_EXCEEDED`), `CONFLICT_STATE` 409. Every upload grant (`/v1/uploads`, `evidence-uploads`, `qr-uploads`, review-case `evidence-uploads`) takes `{content_type, file_name, size_bytes}` (D-067). A missing or malformed P6 policy, or a missing payment-data key, answers `503`.

**Staff use cases without endpoints (P6).** Approve, reject, request additional evidence, cancel (`SELLER_EVIDENCE_MISSING` and others), freeze and unfreeze are service-layer use cases (`payments.review`) with a staff principal; SUPER_ADMIN alone decides (owner D-080 item 1, superseding D-064 item 4); ADMIN has no permission until the owner delegates it. The admin endpoints are built in P10 (§12). The evidence upload limits (D-064 item 7) are published in `uploads.rules` version 1 (D-065); an upload grant answers `UPLOAD_REJECTED` for a type or size outside them, and `503` if the policy were missing or invalid (fail closed).

---

## 8. Licences and Owned Things

| Method & path | Src | Auth | Idem | Notes |
|---|---|---|---|---|
| GET `/v1/licenses` | [PDF] | bearer | | **Built in P7.** Own licences (grantee only), cursor-paginated. |
| GET `/v1/licenses/{id}` | [PDF] | grantee (staff: admin API, P10) | | **Built in P7.** IDOR-protected (§50). Includes `licence_version`, `platform_terms_version`, `product_file_hash` and `licence_hash`. |
| GET `/v1/licenses/{id}/certificate` | [PDF] D-072 | grantee (staff: admin API, P10) | | **Built in P7.** Returns `{certificate_url: "/v1/certificate-grants/CRT-…/document", expires_at}`: a 5-minute grant bound to the caller's user and backend session. |
| GET `/v1/certificate-grants/{id}/document` | D-072, D-074 | the grant's user and session | | **Built in P7.** The server-generated PDF (licence ID, product ID and name, product version, licence type, masked owner, issue time, current status, licence version, content hash, platform terms version, licence hash), rendered on request, `Cache-Control: no-store`. Never a bucket URL or a permanent URL; viewed in the app only. Expired: `403 ACCESS_GRANT_EXPIRED`. Each view is audited with the document hash. |
| POST `/v1/licenses/{id}/transfer/resale` | [PDF] | **internal only** | 🔁 | **Not an endpoint:** transfers happen only inside order finalization (§77, built in P6). The consumer-facing resale entry point is `POST /v1/listings`. |
| GET `/v1/owned-items` | [PDF] | bearer | | **Built in P7.** Library, addressed by licence ID (D-074), with `can_open`, `delivery_status` (`PENDING` | `DELIVERED`, D-099) and the fixed `viewer` policy (`offline_viewing_allowed` constant `true`, `online_authorization_required` constant `false`, every exit route constant `false`; D-099). Offline the app shows its sealed copy of the list, and items already on the device open from the encrypted store. |
| GET `/v1/owned-items/{license_id}` | [PDF] | owner | | **Built in P7.** |
| POST `/v1/owned-items/{license_id}/open-session` | [PDF] D-071 | owner (no device binding; bound to the backend session) | | **Built in P7.** Checks licence, owned item, account, product and version status (§45); a denial is recorded (`LICENSE_INACTIVE`, `ACCOUNT_RESTRICTED`, `CONTENT_ACCESS_DENIED`). Returns `{session_id, license_id, expires_at (5 min), files: [{index, mime_type, size_bytes, sha256, content_url}], viewer}`; `sha256` is the server's recorded hash, which the app checks before it stores the file (D-099). **D-099:** once the delivery is confirmed the item is refused (`409 CONFLICT_STATE`, "This item is already on your device.", recorded as `REDELIVERY_DENIED`; re-delivery is Q-068). No key is sent: the app wraps its own cache keys with the Keystore (D-019). Watermarking deferred (D-048). Rate-limited per user. |
| GET `/v1/content-sessions/{id}/files/{index}` | D-071, D-074 | the session's user **and** backend session | | **Built in P7.** The bytes, served by the API (one byte range → `206`; unsatisfiable → `416`), `Cache-Control: no-store`, `Content-Disposition: inline`. Re-checks every condition on each request; another user or session → `404`; expired → `403 ACCESS_GRANT_EXPIRED`; log-out ends it. Never a storage URL. |
| POST `/v1/owned-items/{license_id}/sync-access` | [PDF] | owner | | **Built in P7.** Returns `{license_id, access_status, licence_status, purge_required, checked_at}`. |
| POST `/v1/owned-items/{license_id}/delivery-receipt` | D-099 | owner, with a content session issued to the same user and backend session | | **Built in P11 G1.** Body `{session_id, files: [{index, sha256}]}`, sent only after every file was verified and committed to the encrypted store. Every delivered file must be listed with the matching hash: otherwise `409` with `…_NOT_MATCHING` (recorded as `DELIVERY_REJECTED`; the app may retry with a fresh delivery); no session for the item → `409 …_NO_DELIVERY`. Idempotent: a repeat answers the delivered item and records nothing new. Returns the owned item with `delivery_status: DELIVERED`. Another user's item → `404`. |

## 9. Rewards, behaviour, balance history

| Method & path | Src | Notes |
|---|---|---|
| GET `/v1/rewards/summary` | [PDF] D-072 | **Built in P7.** `{today, total}`, each `{purchase_rewards, confirmed_referral_commission, total_reward}` (C-014), plus the non-cash label. "Today" is the India Standard Time day. The ₹5 sale reward and the promotional bonus are not components. |
| GET `/v1/rewards/history` | [PDF] | **Built in P7.** Reward-ledger entries (purchase reward, the ₹5 "Bonus for successful selling"), cursor-paginated, plus `promotional_bonus: {bonus_id, amount, state (USABLE, LOCKED, REVOKED), description, granted_at}` as its own line (D-070). |
| GET `/v1/balance-history?filter=ALL\|BUY\|REWARD\|SELL\|COMMISSION` | [proposed] §31 | **Built in P7.** Separate categories; the promotional bonus is its own REWARD entry (D-070). Each event has `{transaction_id, date, description, amount{paise,display}, status}`. No combined wallet. |
| GET `/v1/balance-record?side=INCOME\|EXPENSE&category=ALL\|BUY\|REWARD\|COMMISSION\|SYSTEM\|SELL` | [owner] D-084 | **Built 2026-10-04.** The Balance Record: Income chips ALL, BUY, REWARD, COMMISSION, SYSTEM; Expense chips ALL, SELL, SYSTEM (another chip is `422`). Newest first, cursor-paginated; an empty `items` list is the empty state. Each row `{event_id, type, category, description, reference, amount{paise,display}, signed_amount, occurred_at, remaining_selling_capacity}`; `remaining_selling_capacity` and `remaining_shown` are null/false while pooled capacity is not legally enabled. Recorded events only: Method 1 adjustments appear one row each; the private override never appears and is excluded from the values. `remaining_label` = "Remaining selling capacity"; never a wallet or cash. |
| GET `/v1/behaviour/summary` | [PDF] | **Built in P8.** `{points_display:"8.0 / 10", points, restricted, restrictions[] (BEHAVIOUR_FLOOR, REFERRAL_ACCOUNTABILITY, ADMIN_DECISION), open_cases[{case_id, case_type, help_requested}], rules_version, rules_text}`. Works while restricted. |
| GET `/v1/behaviour/history` | [PDF] | **Built in P8.** Events newest first: `{rule_code, description, change, points_before, points_after, order_id, created_at}`, cursor-paginated. |
| POST `/v1/behaviour/help-request` | [proposed] D-076 | **Built in P8.** Records a help request on each of the caller's open intervention or referral-accountability cases (an admin restores points only after the user asks). Idempotent; `409` when no case is open. |
| GET `/v1/earnings/summary` | [proposed] §30 | **Not built:** covered by `GET /v1/rewards/summary` (D-074). |

## 10. Referral and team

| Method & path | Src | Notes |
|---|---|---|
| GET `/v1/referral/code` | [PDF] | **Built in P7.** `{code, share_link, status}`, created on first use. The share link is a verified App Link that carries the code (D-069); it is `null` until the owner's domain is configured (`STRADING_REFERRAL_LINK_BASE_URL`) and while the code is blocked. |
| GET `/v1/referral/dashboard` | [PDF] | **Built in P7.** Totals, active direct referrals, Level-A transactions, eligible volume, commission earned (today + total), pending (always zero for new commissions, which are credited at once, D-080 item 5), reversed, and the non-cash label. |
| GET `/v1/referral/level-a` | [PDF] | **Built in P7.** Direct referrals in serial order: `{username, sequence_no, joined_at, eligible_purchase_count, commission_earned}` (PDF §29, D-069). No phone numbers. |
| GET `/v1/referral/level-b` | [PDF] D-069 | **Built in P7.** Display only: `{items: [{masked_username}], total_count}`. Never phone numbers, amounts or commission; there is no Level-B commission. |
| GET `/v1/referral/commission-history` | [PDF] | **Built in P7.** The caller's commissions: `{commission_id, referred_username, amount, rate_bps, status, created_at, confirm_after, status_at}`. A commission is `CONFIRMED` when the purchase completes (D-080 item 5). |
| GET `/v1/team` | [PDF] | **Built in P7.** `{referral, dashboard}` for the TEAM tab. No endpoint records, edits or reassigns a referral. |
| GET `/v1/referral/milestones` | owner D-080 item 8 | **Built in P9.** My Tab's three boxes: `{completed_referrals, milestones: [{code, required_referrals, reward, completed_referrals, status: LOCKED\|CLAIMABLE\|CLAIMED}], note}`; A 50 → ₹3,500, B 80 → ₹6,000, C 150 → ₹10,000; a referral counts once its referred user completed a purchase. |
| POST `/v1/referral/milestones/{code}/claim` | owner D-080 item 8 | **Built in P9.** 🔁 Claims one box once: `201 {code, claim_id, reward, status: CLAIMED, note}`; `409` below the threshold or already claimed; `403` while the account is not `ACTIVE`; `404` for an unknown box. A resale-capacity credit only: never cash, never withdrawable, never at checkout, never part of Total Reward. |

## 11. Support and notifications

| Method & path | Src | Idem | Notes |
|---|---|---|---|
| POST `/v1/support/tickets` | [PDF] | 🔁 | **Built in P9 (D-078, D-079).** `{category, subject, message, related_order_id?, attachment_upload_ids[0..5]}` → `201` ticket with messages. The ten §32 categories. Priority, status and owner are server values (extra fields `422`). A related order must be the caller's own (else `404`). 10 per user per hour. Works while the account is restricted. |
| GET `/v1/support/tickets` | [PDF] | | **Built in P9.** Own tickets, newest first, cursor paging. |
| GET `/v1/support/tickets/{id}` | [PDF] | | **Built in P9.** Owner only (others `404`; staff read through the P10 admin API). Each message shows its latest revision with `edited` and `edited_at` (D-010); staff replies are authored by `CUSTOMER_CARE` (no staff identity); attachments show metadata and `PROCESSING`/`ACCEPTED`/`REJECTED` only, never a file URL. |
| POST `/v1/support/tickets/{id}/messages` | [PDF] | 🔁 | **Built in P9.** `{message, attachment_upload_ids[0..5]}`. A message reopens a ticket waiting on the user or resolved; a closed ticket answers `409`. 60 per user per hour. |
| GET `/v1/support/replies/unread` | D-102 | | **Built in P11 G3.** `{has_unread_replies}`: whether a staff reply in the caller's own tickets is unread (Customer Care's dot). |
| POST `/v1/support/tickets/{id}/replies/read` | D-102 | owner (others `404`) | **Built in P11 G3.** Marks the staff replies of the caller's own ticket read (idempotent, no `Idempotency-Key`, like marking a notification read) and returns `{ticket_id, has_unread_replies}` for the caller's remaining tickets. The app calls it only after the thread was shown. |
| POST `/v1/support/attachment-uploads` | [proposed] D-078 | 🔁 | **Built in P9.** `{content_type, file_name, size_bytes}` → a signed upload bound to the caller, for a ticket message or a product report. The V1 allowlist only (JPEG/PNG/WebP and strict SVG 8 MiB, PDF 15 MiB, MP4/MKV H.264+AAC 50 MiB, MP3 100 MiB); anything else `422 UPLOAD_REJECTED`. The media pipeline re-checks the type, magic bytes, codec and size, scans and hashes the file. 30 grants per user per hour. |
| GET `/v1/notifications?category=&unread_only=` | [proposed] §24, §80 | | **Built in P9.** The Message Box: system notifications, targeted admin alerts (latest revision, `edited`) and broadcasts, newest first, cursor paging, with `unread_count`; `category` filters one category. Every item is `read_only`. **D-102 (C-8 amended for V1):** direct staff replies inside the caller's tickets (`SUPPORT_REPLY`) are neither listed nor counted here; `unread_count` is the Message Box count. The app shows one list without a category filter. |
| POST `/v1/notifications/{id}/read` | [proposed] | | **Built in P9.** Marks one of the caller's own items read (idempotent; others `404`). |
| PUT `/v1/devices/push-token` | [proposed] §80 | | Register the FCM token. **Not built in P9:** it arrives with the FCM integration (P11/P12); P9 push deliveries are logged locally. |
| GET `/v1/refunds`, GET `/v1/refunds/{id}` | [proposed] §64, D-078 | | **Built in P9.** The caller's refund cases as buyer or seller (others `404`): `{refund_id, role, kind, status, order_id, refund_amount?, amount_on_hold? (seller only), message, evidence[] (seller only), timestamps}`. |
| POST `/v1/refunds/{id}/evidence-uploads` | [proposed] §64, D-078 | 🔁 | **Built in P9.** The instructed seller only, while the case awaits the refund (else `409`); Play Integrity. Upload grant with the approved evidence limits (JPEG/PNG/WebP 8 MiB, PDF 15 MiB, MP4 50 MiB). |
| POST `/v1/refunds/{id}/evidence` | [proposed] §64, D-078 | 🔁 | **Built in P9.** `{upload_ids[1..5], utr?, note?}`; Play Integrity. Evidence only: staff verify it. There is no consumer endpoint that requests, approves or issues a refund (§64). |

**Staff use cases (P9; their admin endpoints are built in P10, §12).** `support.staff` (reply, revisioned edit of one's own reply, status, priority, staff history), `notifications.staff` (targeted alerts and their revisions, broadcasts), `refunds.staff` (open a case from the buyer's ticket, hold, instruct, verify evidence, seller default, complete with chosen reversals, reject, obligation settlement and reversal), `adjustments.capacity` (staff capacity correction), `adjustments.override` (the secret SUPER_ADMIN override and its security records, D-080 item 3; never exposed to consumers or ADMIN), `reviews.staff` (hide, unhide), `reports.staff.close` (now announces "Report resolved").

---

## 12. Admin API (`admin-api`) — §35–§39, §59 · **Built in P10** (D-087)

A separate service (`strading.admin_api.main:create_admin_api_app`, its own database role `strading_staff`) serving only `/v1/admin/*` and the built admin web; the consumer API serves none of these routes. The generated contract is `backend/openapi/admin-api-v1.json`.

**Authentication** (owner D-082, D-083 item 3): IAP in the cloud (P12; until then staging and prod keep the admin API unavailable) + the admin session cookie `__Host-strading-admin` (`HttpOnly`, `Secure`, `SameSite=Strict`) + MFA + the CSRF token in `X-CSRF-Token` on every state-changing request. Any request carrying an `Authorization` header is refused (`401`): consumer tokens never authorize the admin API. A cross-site state-changing request (`Origin` not the admin host's, or `Sec-Fetch-Site: cross-site`) is refused with `403 CSRF_FAILED` before any handler. Web sessions end after 15 idle minutes and at 8 hours at the latest.

**Authorization:** one capability per route, checked centrally (`staff.permissions`); SUPER_ADMIN holds every capability; an ADMIN holds none until the owner delegates (D-080 item 1, D-083 item 1). 🔐 = a fresh step-up (current password + authenticator code, 5 minutes) per the SECURITY_MODEL matrix. There is no second approval anywhere (D-080 item 2). 🔁 = `Idempotency-Key` required.

**Errors (P10):** `ADMIN_SIGN_IN_FAILED` (401: a wrong password or factor; one generic answer), `ADMIN_FLOW_INVALID` (401: an unknown, expired, spent or failed verification flow), `STAFF_STEP_UP_REQUIRED` (403), `CSRF_FAILED` (403), plus the generic codes. A malformed or unknown ID is `404`.

**The Android Super Admin app (P11A, D-105, D-106):** the same flows, then `POST /v1/admin/auth/android/login/complete` `{flow_token, totp_code, public_key, key_proof, key_security_level}` → `{tokens, session}` (SUPER_ADMIN only; `409 ADMIN_DEVICE_REVOKED` for a revoked key). Tokens travel in the body, never a cookie. Every later request carries `X-Staff-Session: <access token>` (no CSRF token; a request with both this header and the cookie is refused; `Authorization` is still refused). `POST /v1/admin/auth/android/refresh` `{session_id, refresh_token, nonce, proof}` → new tokens; `proof` is a device-key signature; it never extends `absolute_expires_at`. A rotated token presented again revokes the session. `GET /v1/admin/auth/devices` and `POST /v1/admin/auth/devices/{id}/revoke` 🔐 end a lost phone. `GET /v1/admin/auth/session` returns an empty `csrf_token` and `idle_timeout_seconds: 0` on Android. A password change from the app revokes that session too.

**Pre-session flows** (rate limited per IP; no session):

| Method & path | Purpose |
|---|---|
| GET `/v1/admin/auth/config` | The public Firebase web configuration and the session limits (no secrets). |
| POST `/v1/admin/bootstrap` · POST `/v1/admin/bootstrap/complete` | One-time Super Admin setup with the operator's bootstrap token (D-082 item 7): phone → primary Gmail → secondary Gmail → authenticator, then username and password. `404` once the Super Admin exists; the token is spent at the start. |
| POST `/v1/admin/auth/login` · POST `/v1/admin/auth/login/complete` | Sign-in (D-082 item 2): password, then phone OTP and primary Gmail, then the authenticator code; sets the session cookie and returns the session with its CSRF token. |
| POST `/v1/admin/auth/flow/phone` · `/flow/google` · `/flow/authenticator` | The shared verification steps (Firebase phone ID token; Firebase Google ID token; authenticator enrolment, the secret shown once). |
| POST `/v1/admin/recovery` · POST `/v1/admin/recovery/request` · POST `/v1/admin/recovery/{id}/complete` | Super Admin recovery (D-082 item 3): `RESET_PASSWORD`, `RECOVER_USERNAME`, `CHANGE_PHONE`, `CHANGE_PRIMARY_GMAIL`, `CHANGE_SECONDARY_GMAIL`, `RESET_AUTHENTICATOR`; phone OTP and both Gmail accounts; effective no earlier than 24 hours later, with alerts; completion with the one-time completion token; every session revoked. |
| POST `/v1/admin/invitations/accept` · POST `/v1/admin/invitations/accept/complete` | The invitee's side (D-012): the invited phone and Gmail, own authenticator, own username and password; the account is `PENDING_APPROVAL`. |

**The signed-in session:**

| Method & path | Notes |
|---|---|
| GET `/v1/admin/auth/session` | Staff, capabilities, CSRF token, limits, pending recoveries. |
| POST `/v1/admin/auth/step-up` | Password + authenticator code. |
| POST `/v1/admin/auth/logout` | Revokes the session. |
| POST `/v1/admin/auth/password` 🔐 | Revokes every other session; alerts every channel (D-082 item 5). |
| GET `/v1/admin/auth/sessions` · POST `/v1/admin/auth/sessions/revoke-all` 🔐 | The account's sessions; sign out everywhere. |
| GET `/v1/admin/auth/alerts` · GET `/v1/admin/recovery` · POST `/v1/admin/recovery/{id}/cancel` 🔐 | Security alerts; recoveries; cancel a pending recovery. |

**Read endpoints [PDF §59]** (filterable by `user_id` where it applies, keyset-paged with `cursor`, at most 100 a page): `/v1/admin/users` (+ `/{id}` summary and `/{id}/balance-record`, the user's own Balance Record view, D-084), `products` (+ `/{id}`), `listings`, `orders` (+ `/{id}` with history, settlement, payment, evidence, review cases and verification records), `payments` 🔐, `payment-evidence` 🔐 (OCR readings and integrity signals; `/{id}/file` gives a 5-minute signed URL, audited), `verification` 🔐 (the payment-review queue; `/payment-review-cases/{id}` 🔐), `rewards`, `commissions`, `licenses` (+ `/{id}`), `reports`, `reviews`, `fraud`, `risk-reviews`, `behaviour`, `intervention-cases`, `referral-accountability`, `referrals?referrer_id=`, `false-utr-incidents` 🔐, `penalties` 🔐, `refunds` (+ `/{id}`), `refund-obligations`, `owned-items`, `support` (+ `/support/tickets/{id}` with every revision), `alerts`, `broadcasts`, `notification-templates`, `adjustments`, `reward-policy`, `reward-overrides`, `admins` (+ `/{id}`), `invitations`, `config`, `audit` 🔐 (+ `/audit/verify` 🔐), `dashboard`, `system-health`. Full phone numbers only through POST `/v1/admin/users/{id}/reveal-phone` 🔐 (audited).

**Mutating endpoints [PDF §59]:**

| Method & path | Idem | Notes |
|---|---|---|
| POST `/v1/admin/adjustments` | 🔁 | 🔐 **Method 1** (D-039, D-084): `{user_id, kind: DELTA\|SET_TO_TARGET, amount_paise, case_id (TKT/CASE/RFD), reason}`. Before/after values are the recorded capacity (private overrides excluded, D-087 item 17). Shown in the admin history and the user's Balance Record. |
| POST `/v1/admin/adjustments/{id}/hide` · `/unhide` | | 🔐 D-039: hides from the normal admin views only; the adjustment stays effective and in the user's Balance Record; hidden ones listed only with `include_hidden=true` (SUPER_ADMIN). |
| POST `/v1/admin/freezes` | 🔁 | 🔐 `{subject_type: USER\|LISTING\|SETTLEMENT\|ORDER\|REFERRAL_CODE, subject_id, action: FREEZE\|UNFREEZE\|BLOCK\|UNBLOCK, reason}`: users freeze/unfreeze (an `ADMIN_DECISION` restriction) and block/unblock (always reversible, D-076 item 2); orders and their settlements freeze/unfreeze; listings freeze; referral links block/unblock. Anything else `422`. |
| POST `/v1/admin/penalties` | 🔁 | 🔐 `{incident_id, amount_paise, reason}`: the exact amount the admin enters (Q-054). Also POST `/penalties/incidents/{id}/no-penalty`, `/penalties/settlements` 🔁, `/penalties/{entry_id}/reverse` 🔁, and POST `/orders/{id}/false-utr` to mark an incident. |
| POST `/v1/admin/recovery` (D-120) | | `{operation, method?}`: for `RESET_PASSWORD` and `RECOVER_USERNAME`, `method` `PHONE` or `GMAIL` makes the steps phone OTP (or one trusted Gmail) then `AUTHENTICATOR`; without it, the phone and both Gmail accounts (D-082). |
| POST `/v1/admin/auth/flow/authenticator-code` (D-120) | | `{flow_token, totp_code}`: the current authenticator code, as a recovery step. A wrong code counts as a failure. |
| GET `/v1/admin/maintenance` | | The maintenance state and its last 50 changes (who, when, reason, message), D-119. |
| POST `/v1/admin/maintenance` | 🔁 | 🔐 `{active, message, reason}`; switching on needs the message. Affects the consumer API only. D-119. |
| POST `/v1/admin/auth/action-password` (D-121) | | `{password, totp_code, action_password}`: sets or changes the separate action password with the sign-in password and a fresh code; it can never equal the sign-in password. `/v1/admin/auth/step-up` now takes `{action_password, totp_code}` and answers `ACTION_PASSWORD_REQUIRED` (409) until one is set; `/v1/admin/auth/session` reports `action_password_set`. |
| GET `/v1/admin/reports/{report_id}` (D-121) | | The report, its case, the reporter, the reporter's files, the product and creator, every listing (price, seller, masked destinations), the product's orders and the other reports. |
| GET `/v1/admin/attachments/{attachment_id}/file` (D-121) | | A 5-minute signed URL to a scanned ticket or report attachment (audited `attachment.viewed`). |
| GET `/v1/admin/risk-reviews/{case_id}` (D-121) | | The risk case with its seller, held listing (price, destinations), product, the signals with their orders, and for a report case its reports, listings and orders. |
| GET `/v1/admin/orders?attention=true\|false&order_id=` (D-122) | | Every order; `needs_attention` marks a locked order that did not succeed (expired, rejected, cancelled, on hold, under review); `attention` filters on it and `order_id` finds one order. The order detail adds `item` (the listing the buyer saw), `listing_id`, `product_id` and `payment_instruction` (masked). The ticket detail adds `related_order_id`. |
| POST `/v1/admin/config` | 🔁 | 🔐 `{key, value, reason, effective_from?}` for the known typed remote-config keys only (today `resale_capacity.model`, legal gate enforced, and `platform.maintenance`). The referral commission and platform fee are not editable; the global reward rate has its own endpoint. |

**Action endpoints:**

| Method & path | Purpose |
|---|---|
| POST `/v1/admin/invitations` 🔐 · POST `/v1/admin/invitations/{id}/revoke` 🔐 | Invite an ADMIN (Gmail, phone, ≤ 7 days, reason); the token is returned once. |
| POST `/v1/admin/admins/{id}/approve \| suspend \| restore` 🔐 | Approve (zero permissions), suspend (sessions revoked), restore. The Super Admin cannot be suspended. *(No `roles` endpoint: ADMIN is the only assignable role, D-087 item 12.)* |
| POST `/v1/admin/admins/{id}/capabilities` 🔐 | The delegation record (D-083 item 1): refused for every capability until the owner delegates one. |
| POST `/v1/admin/payment-review-cases/{id}/decision` 🔐 🔁 | `{decision: VERIFY\|REJECT, amount_received_paise?, reason}`; VERIFY finalizes (§56); never without the seller's evidence (D-059) or below the order amount (D-058 item e, D-080 item 7). |
| POST `/v1/admin/payment-review-cases/{id}/request-evidence` 🔐 | `{party, note}` (§15). |
| POST `/v1/admin/orders/{id}/open-review` 🔐 · `/cancel` 🔐 🔁 · `/verification/run` 🔐 🔁 | Open review on a party's request (D-068); staff cancel (`SELLER_EVIDENCE_MISSING`, `STAFF_DECISION`); the staff re-run of transaction verification (a held order stays held). |
| POST `/v1/admin/moderation/{product_id}/decision` | Approve or reject a product (§13, §34). |
| POST `/v1/admin/reports/{case_id}/action` | Escalate (optionally blocking) or close a report case (§11, §33). |
| POST `/v1/admin/reviews/{id}/hide \| unhide` | Never for negativity (§74). |
| POST `/v1/admin/risk-reviews/{case_id}/decision` | A held listing's risk review (P8). |
| POST `/v1/admin/reward-policy` 🔐 🔁 | `{purchase_rate_bps, purchase_fixed_paise, effective_from, reason}`: a new versioned `rewards.config` (D-085 item 2); orders keep their snapshot. |
| POST `/v1/admin/reward-overrides` 🔐 🔁 · `/reward-overrides/{id}/revoke` 🔐 🔁 | One product or listing (D-065 item 2), never above the global maximum in force (D-085 item 1; `409`); future orders only. |
| POST `/v1/admin/refunds` 🔐 🔁 | Open a refund or pricing-dispute case (`kind: REFUND\|PRICING_DISPUTE`) from the buyer's ticket; then `/refunds/{id}/hold` 🔁, `/release-hold`, `/instruct` 🔁, `/verify-evidence`, `/seller-default` 🔁, `/complete` 🔁 (the chosen reversals), `/reject`; `/refund-obligations/settle` 🔁 and `/refund-obligations/{entry_id}/reverse` 🔁 (§38, §64). *(The pricing-dispute "resolve" is these case actions, D-087 item 21.)* |
| POST `/v1/admin/behaviour/{user_id}/restore` 🔐 · `/keep-restricted` 🔐 | With the intervention case: the first restoration exactly +0.5, later the admin's amount (D-076 item 3). *(This is the intervention-case decision.)* |
| POST `/v1/admin/referral-accountability/{id}/decision` 🔐 | `{lift_restriction, unblock_link, reason}` (D-076 item 1). |
| POST `/v1/admin/support/tickets/{id}/messages`, PATCH `…/messages/{mid}` (a revision), POST `…/status`, `…/priority` | Customer Care (§32, D-010). |
| POST `/v1/admin/alerts`, PATCH `/v1/admin/alerts/{id}` (a revision), POST `/v1/admin/broadcasts` | The Message Box (D-078); templates only, never free-form markup. |
| POST `/v1/admin/users/{id}/username` | The audited rename (D-043): format, uniqueness and impersonation checks. |
| POST `/v1/admin/users/{id}/phone-block` 🔐 · `/phone-block/lift` 🔐 | The blocked-phone list (B4, D-076 item 7). |
| POST `/v1/admin/feature-flags` 🔐 🔁 | Known flags only; pooled capacity in production needs a legal-approval reference (D-032, D-083 item 6). |
| GET/POST `/v1/admin/private-overrides`, POST `…/{id}/hide \| unhide \| revoke \| reinstate`, GET `…/{id}/actions`, GET `…/verify`, GET `…/users/{user_id}/capacity` | The **Private Balance Overrides** section (Method 2; D-080 item 3, D-083 item 2, D-084), SUPER_ADMIN 🔐 only, reads included: a signed delta (never `SET_TO_TARGET`), the `Idempotency-Key` is the request key; hide/unhide (visibility), revoke/reinstate (effect); both hash chains verified; the effective capacity with overrides appears only here. |
| ~~POST `/v1/admin/payment-review-cases/{id}/assign`~~ · ~~`/payment-destinations/{id}/approve \| suspend`~~ · ~~`/approvals/{id}/approve \| reject`~~ | Withdrawn (D-080 items 1 and 2, D-062 item 2). |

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

## Additions (D-116)
- `GET /v1/licenses`, `GET /v1/licenses/{id}`: `resale_eligible` (bool) and `active_listing_id` (string or null).
- `GET /v1/orders`: `license_id`, `licence_type_code` and `resale_eligible` (null unless the caller is the buyer of a completed order).

## Additions (D-133): the customer website

**How it works:**
- `/v1/web/auth/*` never creates a session, sets no cookie and needs no Play Integrity.
- The phone is proved in the browser by Google/Firebase Phone Authentication: the official web SDK with reCAPTCHA, against the existing project.
- Each route takes only the Firebase ID token. It is verified like the app's (signature, project, provider `phone`), and the sign-in must be at most 5 minutes old.
- Limits: per IP, and per phone for login.

| Method and path | Body | Answer |
|---|---|---|
| `GET /v1/web/auth/config` | — | `firebase` (`api_key`, `auth_domain`, `project_id`, `app_id`: public identifiers) or null; `app_download_url` |
| `POST /v1/web/auth/register/verify-phone` | `firebase_id_token` | `signup_ticket`, `signup_ticket_expires_in`; `409` when the phone already has an account |
| `POST /v1/web/auth/referral-preview` | `signup_ticket`, `referral_code` | `referrer_display`, `referral_confirmation`, `expires_at` (D-069) |
| `POST /v1/web/auth/register` | `signup_ticket`, `username`, `password`, `password_confirmation`, `referral_confirmation` | `201` `registered`, `app_download_url` (no session; the `FIREBASE_PHONE` identity with the UID) |
| `POST /v1/web/auth/phone-check` | `phone` | `registered: true`, or `404 PHONE_NOT_REGISTERED` (D-143). The website asks this before sending a sign-in or recovery code, so no code goes to a number without an account. Limited per IP and per phone (5 per hour), `Cache-Control: no-store`. |
| `POST /v1/web/auth/sign-in` | `firebase_id_token`, `password` | `verified`, `app_download_url`. One generic `401` for a wrong password or unknown number; `409` for an app-only account (no website password). |
| `POST /v1/web/auth/password/recover` | `firebase_id_token`, `password`, `password_confirmation` | `recovered`, `hold_hours` (D-136). A fresh phone code replaces an **existing** website password: `401` stale, forged or foreign token, or no account; `409` app-only account; `422` weak or mismatched password; `429` per IP or over 3 per phone per day. Audited, announced in the Message Box (`PASSWORD_RECOVERED_ALERT`), and followed by a 72-hour hold during which payment destinations can't change (`409`). |

**Password recovery (D-136, owner decision Q-072):** only `POST /v1/web/auth/password/recover` above. A phone code alone is weaker than multi-factor recovery (numbers are reassigned); the per-phone limit, the audit, the Message Box notice and the payment-destination hold limit the damage. There is no other reset route.

**Public pages** (consumer API, when `STRADING_PUBLIC_SITE_ENABLED`): `/`, `/r/{code}` and `/site/{file}`. They are not in the OpenAPI document. The six `/v1/web/auth/*` routes are registered only under the same switch: off or unset, they answer `404` like any unknown path (D-133 item 10). The committed OpenAPI document is generated with the switch on, so it still lists them.

**Unchanged:** the app's `/v1/auth/*` endpoints.

## Additions (D-139): device keys and request integrity

**Headers** on `start`, `verify`, `register`, `referral-preview`, `refresh`, `step-up` and every bearer request:
- `X-Device-Key`: base64url (no padding) of SHA-256 over the device key's DER SubjectPublicKeyInfo.
- `X-Device-Proof`: `<unix seconds>.<jti>.<signature>`.
  - `jti`: at least 16 random bytes, base64url. Single use.
  - `signature`: ECDSA P-256 / SHA-256, DER, base64url.
  - It signs `"STrading-PoP-v1\n" + METHOD + "\n" + path + "\n" + sha256hex(body) + "\n" + ts + "\n" + jti + "\n" + keyId`.
  - It is accepted within ±60 s of server time, once.

In `play` mode (STAGING, PROD) the headers are mandatory. `X-Integrity-Token` is a Play Integrity standard token whose `requestHash` is base64url (no padding) of SHA-256 over `METHOD + "\n" + path + "\n" + sha256hex(body)`.

**Endpoints** (public, no bearer, no integrity token, rate limited per IP and installation; `Cache-Control: no-store`):
- `POST /v1/device/challenge` `{installation_id}` → `{challenge (base64, 32 bytes), expires_in_seconds}`.
- `POST /v1/device/register` `{installation_id, challenge, chain: [base64 DER, leaf first, 2–10]}` → `201 {key_id, expires_at, security_level (1 TEE, 2 StrongBox)}`. The installation's previous key is revoked.

**Errors:** `403 INTEGRITY_CHECK_FAILED` carries `error.reason`:
- `DEVICE_KEY_REQUIRED`: enrol, then retry once.
- `DEVICE_PROOF_INVALID`: bad, replayed or another key's proof.
- `ATTESTATION_REJECTED`.
- `CHALLENGE_INVALID`.

`503 SERVICE_UNAVAILABLE` covers a Google, Redis or status-list outage. It is temporary and never revokes anything.

## Additions (D-155)
- `GET /v1/support/help-resources` (signed-in member, read limit): `{community_url, tutorials: [{slot, heading, body|null, video_url|null, updated_at}], content_version|null, expires_at|null}`. `video_url` is a one-hour signed GET; a part without text whose video cannot be signed is left out.
- `PATCH /v1/payment-destinations/{destination_id}` (`can_sell`, Play Integrity, `Idempotency-Key`): `{label: string|null}`; returns `DestinationOut`. `DestinationOut` gains `label`, `account_number` and `upi_vpa` (the seller's own, in full); creation accepts an optional `label`.
- Admin (SUPER_ADMIN; `config.read` to list, `config.manage` with step-up to change; `Idempotency-Key` on every change): `GET /v1/admin/tutorials`; `POST /v1/admin/tutorials/{slot}/uploads` `{content_type: "video/mp4", size_bytes ≤ 300 MiB}` → signed PUT; `POST /v1/admin/tutorials/{slot}` `{heading, body?, upload_id?}`; `POST /v1/admin/tutorials/{slot}/remove-video`; `POST /v1/admin/tutorials/{slot}/remove`.
- Notifications: `LISTING_APPROVED` without a target for an automatic approval; new `LISTING_ENDED_CANCELLATIONS` (target the listing, the reason as its note).

## Additions (D-156)
- `POST /v1/products/{product_id}/delete` (`can_create`, `Idempotency-Key`): retires the caller's product with no open ORIGINAL listing; returns `{product_id, status: "RETIRED"}`; 409 with an open listing; 404 for someone else's or an already deleted product. `ProductOut` and `ProductSummaryOut` gain `can_delete`; `GET /v1/me/products` no longer lists retired products, and `GET /v1/products/{id}` answers 404 for them.
- `POST /v1/listings/{listing_id}/cancel` on an ORIGINAL listing also retires its product (D-156 item 1); the one-hour end and the third buyer cancellation do the same.
- Admin: `POST /v1/admin/risk-reviews/{case_id}/conduct-decision` (`fraud.manage`, step-up) `{decision: "WARN"|"BLOCK"|"GIVE_FREE", reason}` → `{id, status}` (the account status afterwards); only for open `LISTING_CANCEL_PATTERN` / `LISTING_CREATE_RATE` cases.
- Notifications: `LISTING_ENDED_UNSOLD`, `LISTING_ENDED_UNSOLD_DELETED`, `LISTING_ENDED_CANCELLATIONS_DELETED` (target the listing); alert template `LISTING_CONDUCT_WARNING`.
