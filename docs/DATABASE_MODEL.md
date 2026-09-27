# STrading — Database Model (logical design)

Derived from `STrading.pdf` §3, §5, §6, §12, §17, §18, §19–§21A, §30, §32, §33, §37, §51–§58, §67, §88 and §89. **This is a design document, not a migration.** Physical DDL is written in Phase 2 onward.

- Tables named in the PDF are marked **(PDF)**.
- Tables proposed to support PDF requirements are marked **(proposed)**, with the reason given.
- Engine: PostgreSQL 16, schemas `core`, `ledger`, `audit`, `ops` (D-025).

---

## 1. Conventions

- **Primary keys:** `id UUID` (UUIDv7). **Public IDs:** `public_id TEXT UNIQUE` with a prefix (`USR`, `ORD`, `LIC`, `LOT`, `TKT`, `ADJ`, `CASE`, `REF`, …) and non-sequential values (D-023).
- **Money:** `*_paise BIGINT` (INR minor units). Rates are `*_bps INTEGER` (basis points). Behaviour points are `*_tenths INTEGER`. **No floats** (§55, D-007). `currency CHAR(3) DEFAULT 'INR'`.
- **Timestamps:** `TIMESTAMPTZ`, UTC, `created_at` defaulting to `now()`. Mutable rows also have `updated_at`.
- **Ledger and audit tables:** INSERT-only for the app role; UPDATE/DELETE are revoked and a trigger blocks them (D-008). Corrections use `reversal_of` or adjustment rows.
- **Policy snapshots:** every transaction-like row carries the relevant `*_policy_version` (§89).
- **Naming:** identifiers use the American spelling `license`, matching the PDF's API paths (`/v1/licenses`). User-facing text uses "licence" (D-035).
- **Admin panel per-user views (A-002):** every user-scoped table has `user_id` indexed, so the admin panel can show each user's rows separately (§51, §53, §54 headings).
- **Derived projections:** columns such as `remaining_capacity_paise` or `current_points_tenths` are caches. They are updated only in the same transaction as the ledger row that justifies them. A reconciliation job verifies each cache equals the value recomputed from the ledger (§52: "carefully controlled materialized views/cache backed by the ledger").

---

## 2. Identity and access

### `core.users` (PDF)
| Column | Notes |
|---|---|
| id, public_id (`USR…`) | §3 internal UUID + public UID |
| username | `citext NOT NULL UNIQUE`, `CHECK (username ~ '^[A-Za-z][A-Za-z0-9_]{2,29}$')`. Stored as entered, compared case-insensitively (D-043). The consumer API role has no `UPDATE` on this column; only the admin role can rename, through an audited action (P10). |
| phone_encrypted BYTEA | envelope-encrypted E.164 (D-027) |
| phone_key_version | KEK/DEK metadata |
| phone_lookup_hash BYTEA | HMAC-SHA256; **UNIQUE** (§3) |
| phone_hmac_key_version | supports key rotation |
| phone_last4 CHAR(4) | UI display only |
| status | `ACTIVE`, `FROZEN`, `BLOCKED`, `SUSPENDED`, `PERMANENTLY_RESTRICTED`, `DELETION_PENDING`, `DELETED` |
| created_at, updated_at | |

Status changes are recorded in `core.user_status_events` (proposed, **not built in P3**, because P3 changes no status). §21A needs "qualifying BLOCKED or FROZEN status events" and the history must survive restoration. Columns: user_id, from_status, to_status, reason, case_id, actor, created_at. Append-only. **Owner of the follow-up: P8** (behaviour freezes are the first status changes), built before any code changes `users.status`; P10 admin actions use it too. The admin role's P3 grant `UPDATE (status)` must not be used until this table exists and every status change writes an event in the same transaction (D-046).

### `core.user_auth_identities` (PDF)
id, user_id, provider (`FIREBASE_PHONE`), provider_subject (Firebase UID), created_at. `UNIQUE(provider, provider_subject)`. A UID linked to another account is refused.

### `core.devices` (built in P3; fraud device signals §41, sessions §48)
id, user_id, device_fingerprint_hash (SHA-256 of the app installation ID), platform (`ANDROID`), app_version, first_seen_at, last_seen_at. `UNIQUE(user_id, device_fingerprint_hash)`.

### `core.user_sessions` (PDF; built in P3, D-042, D-045)
id, public_id (`SES-…`), user_id, device_id, created_at, last_seen_at, step_up_at, revoked_at, revoke_reason (`LOGOUT`, `USER_REVOKED`, `REFRESH_REUSE`, `ACCOUNT_DELETED`, `SUSPICIOUS`), ip_coarse (/24 or /48), integrity_verdict.
- One row per signed-in device session (the refresh-token family). Index `(user_id, revoked_at)`.
- `revoked_at` and `revoke_reason` are set together (CHECK).
- `device_public_key` is added only if D-004 is approved (D-042). It would be an additive migration.

### `core.refresh_tokens` (built in P3, D-042)
id, session_id, token_hash (SHA-256, UNIQUE), issued_at, expires_at, rotated_at.
- A refresh token expires 30 days after it is issued, so each successful rotation starts a new 30 days (D-042). There is no absolute session maximum.
- Rotation sets `rotated_at` on the presented row and inserts its successor. A rotated token presented again revokes the session.

### `core.auth_challenges` (built in P3, D-043, D-045)
id, kind (`LOGIN_NONCE`, `SIGNUP_TICKET`), secret_hash (UNIQUE), phone_lookup_hash, phone_hmac_key_version, phone_encrypted, phone_key_version, phone_last4, provider_subject, created_at, expires_at, consumed_at.
- Short-lived, single-use secrets; only their hashes are stored. A sign-up ticket must carry the encrypted phone and the Firebase UID (CHECK).

### `core.consent_records` (PDF; built in P3)
id, user_id, document_type (`TERMS`, `PRIVACY`, `BEHAVIOUR_RULES`, `SELLER_TERMS`, `LICENCE_TERMS`), document_version, accepted_at, ip_coarse. `UNIQUE(user_id, document_type, document_version)`. Append-only. It is the gate for §0A's "mandatory terms"; the required documents and current versions come from the policy `consent.requirements` (Q-040).

**P3 grants (D-045):** no role can DELETE identity rows. The consumer API cannot update `core.users` at all; only the admin role can update `username`, `status` and `updated_at`. Other updates are column-level bookkeeping. Reporting cannot read phone ciphertext, lookup hashes, token or challenge hashes, or device fingerprints.

### `core.account_deletion_requests` (PDF)
id, user_id, requested_at, status, processed_at, retention_notes. The flow is pending Q-022.

---

## 3. Referrals and team

### `core.referral_codes` (proposed)
id, user_id UNIQUE, code UNIQUE (e.g. `REF-A7H3`), status (`ACTIVE`, `BLOCKED`). §0A: the "referral link" can be blocked by an admin.

### `core.referrals` (PDF)
| Column | Notes |
|---|---|
| id | |
| referrer_user_id | FK users |
| referred_user_id | FK users, **UNIQUE** (one referrer, §19) |
| level SMALLINT | always 1 (§19); `CHECK(level = 1)` |
| sequence_no INTEGER | order of referral under this referrer (§0A, §19 "who is referred after whom"); `UNIQUE(referrer_user_id, sequence_no)` |
| referral_code_id | code used |
| created_at | |

- Constraints: `CHECK(referrer_user_id <> referred_user_id)` (no self-referral). Immutable (no UPDATE/DELETE grants).
- Level B is **derived** by a query (referrals of my referrals, for display only). No stored multi-level rows.

---

## 4. Products, rights and provenance
Built in P4 (migration `0006_products_and_rights`). Owner decisions are in D-048; the column-level specifics are in D-047 (item 2), approved by the owner with clarifications (2026-09-26). P4 never makes a product sellable: nothing reaches `APPROVED` and nothing is promoted to `product-files` before moderation (P10).

### `core.products` (PDF §5)
- Columns:
  - id, public_id (`PRD-…`), creator_user_id;
  - title, description, category, product_type (`PHOTO`, `VIDEO`, `COURSE`, `EBOOK`, `PDF`, `TEMPLATE`, `GRAPHIC`, `AUDIO`, `MUSIC`, `3D_ASSET`, `SOFTWARE`, `OTHER`), tags TEXT[];
  - current_version_id, licence_type_code, original_price_paise;
  - status (`DRAFT`, `PENDING_MODERATION`, `APPROVED`, `REJECTED`, `SUSPENDED`, `FROZEN`, `REMOVED`), moderation_status (`NOT_SUBMITTED`, `PENDING`, `APPROVED`, `REJECTED`);
  - search_vector TSVECTOR, created_at, updated_at.
- **Category (D-048 item 5):** in V1 the category vocabulary equals the product-type vocabulary, enforced by `CHECK (category = product_type)`. A richer taxonomy can replace the check later.
- **Licence type (D-048 item 4):** `licence_type_code` is a versioned, platform-controlled code, never free text. P4 sets none; the codes and their meaning come with listings and licences (Q-043).
- `original_price_paise` is set by the listing (P5).
- `PROCESSING` is not a product status: processing belongs to a version (D-047).
- Indexes: GIN(search_vector), GIN(title gin_trgm_ops), (category), (status), (licence_type_code), (created_at) (§27), (creator_user_id, created_at).

### `core.product_versions` (PDF)
id, public_id (`VER-…`), product_id, version_no, upload_id (unique), status (`PROCESSING`, `READY`, `REJECTED`, `FAILED`), rejection_reason, file_hash_sha256 (set when `READY`, and only then), created_at, processed_at. `UNIQUE(product_id, version_no)`. The consumer API inserts the row; only the worker changes its status.

### `core.product_files` (PDF)
- Columns: id, product_version_id, role (`ORIGINAL`, `PREVIEW`), upload_id, bucket, object_key, mime_type_detected, size_bytes, sha256, status (`PENDING`, `CLEAN`, `REJECTED`, `FAILED`), scan_status (`PENDING`, `CLEAN`, `INFECTED`, `ERROR`, `NOT_SCANNED`), rejection_reason (public code), scan_detail (internal), created_at.
- Written only by the media-processor, once (write-once). `CLEAN` requires a clean scan and a hash (`CHECK`).
- `scan_detail` holds scanner and signature names. The consumer API cannot read it.
- Rights evidence keeps its own file columns, so there is no `SOURCE_EVIDENCE` role.

### `core.uploads` (proposed; signed-URL issuance tracking §44)
- Columns:
  - id, public_id (`UPL-…`), user_id;
  - purpose (`PRODUCT_FILE`, `RIGHTS_EVIDENCE`; `PAYMENT_EVIDENCE`, `ADDITIONAL_EVIDENCE` from P6), product_id;
  - declared_content_type, declared_size_bytes, object_key (server-generated);
  - uploads_policy_version, status (`ISSUED`, `CLEAN`, `REJECTED`, `FAILED`; written only by the worker), rejection_reason, expires_at, claimed_at (the claim), processed_at, created_at.
- An upload is bound to one user, product and purpose, and claimed at most once. No client file name is stored.

### `core.product_fingerprints` (PDF)
- Columns: id, product_file_id, kind (`SHA256`, `PHASH`, `AUDIO_CHROMAPRINT`, `VIDEO_FRAME_PHASH`), value, frame_index, created_at.
- Index `(kind, value)` for exact matches.
- Near-duplicate pHash search uses `core.fingerprint_bands` (proposed, D-047): 8 bands of 8 bits, index `(band_no, band_value)`, then an exact Hamming distance.

### `core.content_match_signals` (proposed, D-047; §5, §6, §41)
- Columns: id, product_file_id, matched_product_file_id, kind (`EXACT_SHA256`, `NEAR_PHASH`, `EXACT_AUDIO`, `NEAR_VIDEO_FRAME`), distance, same_creator, created_at.
- Append-only. **A risk signal, never a verdict.** Read by moderation and fraud, never returned to consumers.

### `core.rights_provenance` (PDF §6)
- Core columns: id, product_id (one row per product, created as `UNKNOWN` with the product), creator_user_id, current_rights_holder_user_id, origin_type (`ORIGINAL_CREATION`, `LICENSED_RESALE`, `PLATFORM_CREATED`, `UNKNOWN`), current_declaration_id, verification_status (`PENDING`, `ACCEPTED`, `REJECTED`, `NEEDS_EVIDENCE`), evidence_status, original_file_hash (set at submit), created_at.
- The seller's claims are kept apart from the platform's accepted values (§6):
  - **claimed (evidence only):** claimed_resale_allowed, claimed_transfer_allowed, external_rights_holder, external_licence_id, external_licence_name, external_licence_expires_at;
  - **authoritative, NULL until staff accept the rights (P10):** resale_allowed, transfer_allowed, derivative_creation_allowed, derivative_resale_allowed (§6 derivatives), licence_type_code.
- Links: source_license_id (a platform licence; the foreign key is added in P6) and parent_product_id (FK products).
- **Rule:** a product may be published only if `origin_type <> 'UNKNOWN' AND verification_status = 'ACCEPTED'`. It is enforced three ways:
  - in the service layer;
  - by a trigger that refuses `products.status = 'APPROVED'` otherwise;
  - by `CHECK (NOT (origin_type = 'UNKNOWN' AND verification_status = 'ACCEPTED'))`.

### `core.rights_declarations` (proposed, D-047; §6 "server-recorded declaration")
- Columns: id, provenance_id, product_id, user_id, origin_type (`ORIGINAL_CREATION`, `LICENSED_RESALE`), policy_version (of `rights.declarations`, D-048 item 6), text_sha256, claims JSONB (the validated licensed-resale fields), created_at.
- Append-only. Declaring again before submit adds a row.

### `core.rights_evidence` (PDF)
- Columns: id, public_id (`EVD-…`), provenance_id, product_id, submitted_by_user_id, upload_id, evidence_type, version_no, supersedes_id, bucket, object_key, mime_type_detected, size_bytes, sha256, status, scan_status, rejection_reason, scan_detail (internal), review_status, reviewed_by_admin_id, reviewed_at, created_at, processed_at.
- The consumer API inserts the metadata; the worker fills the file columns.
- Append-only versions (§16 pattern).
- Evidence types: `LICENCE_DOCUMENT`, `PURCHASE_RECEIPT`, `SOURCE_FILE`, `PROJECT_FILE`, `CREATION_METADATA`, `EARLIER_VERSION`, `OTHER` (§6).

### `core.moderation_cases` (proposed; §13 step 10, §34)
- Columns: id, public_id (`CASE-…`, up to 20 characters), subject_type (`PRODUCT`; `LISTING` from P5), product_id / listing_id, reason, status, risk_summary (internal), assigned_admin_id, decision, decided_at, created_at.
- At most one open case per product.

### `ops.event_consumptions` (proposed, D-047; D-048 item 2)
- Columns: consumer, event_id, status, attempts, lease_token, lease_expires_at, last_error_type, completed_at. `PRIMARY KEY (consumer, event_id)`.
- Idempotent, leased claims of outbox events by workers. The media-processor claims `upload.received` from it until Pub/Sub arrives (P12).

### Policies used by P4 (runtime configuration, D-032)
- **`uploads.rules`** (D-048 item 3): the allowed formats and size limits per product type, the rights-evidence formats, and archive allowance, depth, entry count, total size and compression ratio. **Not seeded:** uploads fail closed until the owner publishes it.
- **`rights.declarations`** (D-048 item 6): version 1, with the §6 wording, is published by migration `0006`.
- **`licence.types`** (D-048 item 4): the platform licence-type registry. Version 1 is seeded by migration **0007** with the two owner-approved codes `PERSONAL_NO_RESALE` and `PERSONAL_RESALE` (D-050 in part, D-051). A code is an identifier; its permissions are policy data, copied into each licence at issuance.

### Policies added by P5 (D-049)
- **`listing.price_rules`** (D-049 item 12): minimum **₹101** (10,100 paise) and maximum **₹10,000** (1,000,000 paise), inclusive, backend-enforced. It has room for category maximums; none are set. Owner-approved values, so the P5 migration may publish version 1.
- **Discovery price bands** (D-049 items 3 and 11): exactly ₹100–₹500, ₹500–₹1,999 and ₹2,000–₹10,000, stored as versioned configuration (§39). Discovery filters only, never listing limits.

---

## 5. Listings and pricing (P5, owner decision D-049)

### `core.listings` (PDF)
| Column | Notes |
|---|---|
| id, public_id | |
| seller_user_id, product_id, product_version_id | The product version is fixed when the listing is created and can never change through a listing update (D-049 item 6). |
| listing_type | `ORIGINAL`, `RESALE` (§7) |
| source_license_id | RESALE: the seller's licence being resold (FK `core.licenses`, P5). NULL for ORIGINAL. |
| licence_type_code, licence_type_policy_version | ORIGINAL: the code offered to the buyer, one of the two `licence.types` codes (D-051). RESALE: copied from the licence being resold, never upgradable. |
| display_title, display_description | Display metadata for ORIGINAL and RESALE listings, editable in `DRAFT`, `PENDING_CONTROLS` and `PUBLISHED` without re-moderation (owner rule J, D-052). NULL means the product's own title and description. |
| price_paise | The seller's price, `CHECK (price_paise > 0)`; the policy limits are checked by the service against `listing.price_rules`. Changes only while `DRAFT` (D-052; also enforced by the trigger). |
| max_allowed_price_paise_at_publish | backend-computed snapshot: the lower of the policy maximum and the available capacity |
| capacity_model_snapshot | `ITEM_BOUND` / `POOLED` (D-015) |
| price_policy_version | §89 |
| status | `DRAFT`, `PENDING_CONTROLS`, `PUBLISHED`, `LOCKED`, `SOLD`, `CANCELLED`, `FROZEN`, `REMOVED` (state machine below) |
| hold_buyer_user_id, hold_token, hold_reference, hold_expires_at, held_at | The buyer's hold while `LOCKED` (D-052): set exactly while `LOCKED` (`CHECK`), never to the seller. The token is server-generated; release and sale completion need it. The reference is the caller's (P6: the order). |
| sale_order_id | The P6 sale order; required for `SOLD`. The foreign key to `core.orders` is added in P6. |
| created_at, published_at, sold_at, updated_at | |

- **One copy per listing** (Q-016 resolved, D-049 item 2): there is no quantity column. A seller who wants to sell again creates another listing.
- **No payment-destination columns in P5** (D-049 item 8). P6 adds the destination link.
- Indexes: `(status, price_paise, id)` for discovery with price sorting, `(seller_user_id, status)`. At most one non-terminal listing per RESALE licence: `UNIQUE (source_license_id) WHERE status IN ('DRAFT','PENDING_CONTROLS','PUBLISHED','LOCKED','FROZEN')`.
- Discovery reads available listings only: `PUBLISHED` (or `LOCKED` by an expired hold), on an `APPROVED` product, from an `ACTIVE` seller and, for RESALE, on an `ACTIVE` licence. `PENDING_CONTROLS` is never discoverable (D-051 item 3).
- The consumer API role writes listings only through the listing use cases. A database guard, as in P4 (D-047 item 14), allows only the transitions below, so the API role can never set `SOLD`, `FROZEN` or `REMOVED`.

### Listing state machine (P5)
| From | To | Trigger | Conditions and effects |
|---|---|---|---|
| (new) | `DRAFT` | seller `POST /v1/listings` | `can_sell`; the rights gate (§28); ORIGINAL: moderation eligibility (the product is `APPROVED` and its rights are `ACCEPTED`); RESALE: the 7-condition check (§6) on the seller's licence, with no second content moderation (D-049 item 6); price limits. No reservation yet. |
| `DRAFT` | `PUBLISHED` | seller publish | Every gate re-checked in one transaction; price ≤ the effective maximum; **capacity reserved**; every required control `PASSED`. |
| `DRAFT` | `PENDING_CONTROLS` | seller publish | As above, but at least one required control is `PENDING_CONTROL` (D-049 item 9). Capacity reserved. **Never final approval, never discoverable** (D-051 item 3). |
| `PENDING_CONTROLS` | `PUBLISHED` | P8 records every pending control as `PASSED` | Never before P8 decides. |
| `PENDING_CONTROLS` | `FROZEN` | a control fails | P8/P10 then decide. |
| `PUBLISHED` (or `LOCKED` with an expired hold) | `LOCKED` | buyer hold (P6 order creation calls `hold_listing`) | The listing row is locked and availability re-checked (seller, product and licence still eligible, buyer is not the seller): exactly one concurrent buyer succeeds; the others get `LISTING_UNAVAILABLE`. A new hold token is issued. Leaves discovery at once. |
| `LOCKED` | `PUBLISHED` | the order is cancelled or expires (P6; timers Q-005), with the current hold token; or `expire_holds` | The seller's reservation stays `ACTIVE` (D-052). Buyers see the listing again only while it is still eligible (checked live). A stale token changes nothing. |
| `LOCKED` | `SOLD` | verified sale, in the P6 finalization transaction (§56) | Reservation → `CONSUMED`, with consumption rows. Terminal: never available again. |
| `DRAFT`, `PENDING_CONTROLS`, `PUBLISHED` (or `LOCKED` with an expired hold) | `CANCELLED` | seller cancel | Reservation → `RELEASED`. Refused while a hold is live. Terminal. |
| any non-terminal | `FROZEN` | staff freeze or control result (P8/P10) | The reservation is kept until the case is decided. |
| `FROZEN` | previous state or `REMOVED` | staff decision (P10) | `REMOVED` releases the reservation. Terminal. |

- Every transition writes an append-only **`core.listing_status_events`** row: listing_id, from_status, to_status, reason, actor, order_id, created_at. Nothing is deleted (D-049 item 4).
- **`core.listing_control_results`** (append-only; D-049 item 9): listing_id, control_code, result (`PASSED`, `FAILED`, `PENDING_CONTROL`), source (the implemented check, or `P8_PENDING`), policy_version, evaluated_at. Controls implemented in P5 record real results (account status, capabilities, product and licence status, rights, open moderation cases, price, capacity). Behaviour restrictions, fraud and risk rules, and blocking fraud or copyright cases are recorded as `PENDING_CONTROL` until P8. `PENDING_CONTROL` never counts as passed.
- **Staff approval (D-049 item 5):** moderation eligibility for ORIGINAL products is granted by a service-layer use case running as the admin database role for staff with the moderation role, never as the consumer API role, and with no P5 endpoint.

---

## 6. Rewards and resale capacity (ledgers)

### `core.reward_configs` (PDF)
id, version, default_rate_bps (620), fixed_reward_paise (500), seller_evidence_reward_paise (500, pending Q-003), reward_unit_value_paise (100: 1 point = ₹1, D-040), rounding_rule (`DOWN_PAISE`: any fraction of a paisa dropped, D-053), effective_from, created_by_admin_id, reason. Versioned; never mutated.

### `core.reward_overrides` (proposed; §10 storage list)
id, default_rate_bps, override_rate_bps, fixed_component_paise, reason, admin_id, starts_at, expires_at, target_product_id, target_listing_id, target_order_id, approval_id, created_at. Append-only; a revocation is a new row.

### `ledger.reward_ledger` (PDF §53)
id, public_id, user_id, source_type (`ORDER_PURCHASE`, `SELLER_EVIDENCE`, `ADJUSTMENT`, `REVERSAL`), source_id, entry_type (`PURCHASE_REWARD`, `SELLER_EVIDENCE_REWARD`, `ADJUSTMENT`, `REVERSAL`), amount_paise BIGINT (exact reward value in paise; 1 point = 100 paise, D-040; sign indicates credit/debit), currency ('INR-REWARD' unit label), description, status (`PENDING`, `CONFIRMED`, `REVERSED`), reward_policy_version, reward_config_snapshot JSONB, created_at, reversal_of (FK self).
- **Constraint:** `UNIQUE(source_type, source_id, entry_type)` for non-adjustment entries, so the same order can never produce a duplicate reward.
- **Write rule (D-037):** purchase-reward and seller-evidence-reward entries are inserted **only** inside the finalization transaction T5, never at order creation or evidence submission. `PENDING` exists only for post-verification holds, such as §43 "delay reward confirmation" during a fraud review. It never means "awaiting payment verification". The "reward pending" text the UI shows before verification is computed from the order's reward snapshot, not from a ledger row.
- Index `(user_id, created_at)`.

### `ledger.resale_capacity_lots` (PDF §54)
lot_id (id + public `LOT-…`), user_id, source_order_id, source_license_id, principal_value_paise, reward_value_paise, total_capacity_paise, reward_policy_version, created_at. **Immutable** (append-only, D-052); created only by the P6 finalization under the eligibility contract below.
- `UNIQUE(source_order_id)` and `UNIQUE(source_license_id)`: one lot per eligible purchase.
- `CHECK(total_capacity_paise = principal_value_paise + reward_value_paise)`.
- The PDF's `remaining_capacity` and `status` are derived, never stored (§54: "never silently rewrite remaining capacity"): **`ledger.resale_capacity_lot_balances`** gives consumed, adjusted and remaining per lot.
- Index `(user_id, created_at, id)` for deterministic FIFO.

### `ledger.resale_capacity_reservations` (proposed; D-015, lifecycle approved by the owner in D-049 item 4)
id, user_id, listing_id (unique), lot_id (ITEM_BOUND only), capacity_model, reserved_paise, created_at. Append-only: a reservation ends with one row in **`ledger.resale_capacity_reservation_closures`** (reservation_id unique, kind `CONSUMED` or `RELEASED`, reason, sale_order_id for `CONSUMED`). A reservation without a closure is active (D-052).
- Created when the seller publishes (`DRAFT` → `PUBLISHED` or `PENDING_CONTROLS`), for the listing price. At most one `ACTIVE` reservation per listing.
- `CONSUMED` only by the verified sale (P6 finalization, `complete_sale`); `RELEASED` by a seller cancellation or a staff removal. A buyer's order being cancelled does not release it (D-052).
- ITEM_BOUND reserves against the lot of the licence being resold; an ORIGINAL listing has no capacity under ITEM_BOUND (D-051 item 2). POOLED (the intended model, behind the legal flag) reserves against the user's pooled scope and allocates FIFO lots on consumption.

### `ledger.resale_capacity_consumptions` (PDF)
id, user_id, sale_order_id, listing_id, lot_id, reservation_id, consumed_amount_paise, created_at. `UNIQUE(sale_order_id, lot_id)`. `lot_id` NULL means the amount came from the user's pool credit, or was not covered at all and became a deficit (D-054).

### `ledger.resale_capacity_adjustments` (PDF)
id, user_id, lot_id (nullable), case_id, amount_paise (±), reason, admin_id, approval_id, old_derived_paise, new_derived_paise, adjustment_kind (`DELTA`, `SET_TO_TARGET`; D-039, which superseded D-009 with the same two kinds), actor_type (`ADMIN`, or `SYSTEM` for automatic deductions; `admin_id` only for ADMIN), source_type (`SELLER_OVERPAYMENT`) + source_ref (the order), created_at. Unique on (source_type, source_ref): an automatic deduction happens once per source (D-054). Append-only.

**Derived available capacity** (the total may be negative after a deduction and is never clamped in the ledger; only the listing ceiling is floored at zero, D-054; the pool credit = adjustments without a lot − consumptions without a lot):
- ITEM_BOUND: per licence = the lot for that licence, minus reservations and consumptions, plus adjustments.
- POOLED: the sum over ACTIVE lots.

The derivation is implemented as views and validated by the reconciliation job.

**Capacity-lot eligibility contract (owner, D-049 items 7 and 13).** A lot is created only inside the P6 finalization transaction, and only when **all** hold:
1. the purchase is `COMPLETED`;
2. an active platform licence was issued for it;
3. that licence carries an applicable resale permission (its licence-type permissions allow resale);
4. no disqualifying product, licence or account restriction applies.

`total_capacity_paise` = the authoritative purchase amount + the authoritative reward result of that purchase (D-007, D-040). A purchase without an applicable resale right creates no lot. P5 implements and tests this rule; P6 applies it. P5 creates no lots.

**Effective listing maximum (D-049 item 12):** the lower of the `listing.price_rules` maximum (global or category) and the user's available capacity, as derived above. Computed server-side at `resale-preview`, create and publish.

---

## 7. Payment destinations, orders and evidence

### `core.payout_destinations` (PDF; "payment destinations" in the manual model)
id, seller_user_id, type (`BANK`, `UPI`, `QR`), beneficiary_name, account_number_encrypted, account_last4, ifsc, upi_vpa_encrypted, upi_vpa_masked, qr_file_id, status (`PENDING_APPROVAL`, `APPROVED`, `SUSPENDED`, `UNAVAILABLE`, `REMOVED`), approved_by_admin_id, approved_at, unavailable_reports_count, created_at, updated_at.
- **Constraint:** at most 5 non-removed destinations per seller (§21), enforced with a trigger or a service check under lock.
- A change requires step-up (§48) and is audited (§67). Changes never affect existing instruction snapshots.

### `core.orders` (PDF)
| Column | Notes |
|---|---|
| id, public_id (`ORD-…`) | |
| buyer_user_id, seller_user_id, listing_id, product_id, product_version_id | |
| amount_paise, currency | server-computed from the listing |
| payment_mode | `MANUAL_EXTERNAL` (current); future provider modes never mixed (§87) |
| status | canonical states (D-006) |
| buyer_evidence_status, seller_evidence_status | sub-statuses |
| reward_config_snapshot JSONB, reward_policy_version | §14 |
| policy_version, licence_terms_version | §89 |
| instruction_id | FK `manual_payment_instructions` (exactly one active) |
| locked_at, lock_expires_at | §56 |
| seller_evidence_clock_started_at | Q-005 |
| verified_at, completed_at, cancelled_at, expired_at | |
| created_at, updated_at | |

- **Single active order per single-unit listing:** a partial `UNIQUE(listing_id) WHERE status IN ('ORDER_LOCKED','AWAITING_EVIDENCE','VERIFYING','UNDER_REVIEW','FROZEN')` (D-029).
- `CHECK(buyer_user_id <> seller_user_id)` (§41 baseline).
- Indexes: `(buyer_user_id, created_at)`, `(seller_user_id, created_at)`, `(status, lock_expires_at)`.

### `core.order_items` (PDF)
V1 has one item per order (each listing is one product), so this table may be folded into `orders`. It is kept for forward compatibility: id, order_id, product_id, listing_id, amount_paise.

### `core.order_status_history` (proposed; auditable transitions §56)
id, order_id, from_status, to_status, actor_type (`SYSTEM`, `USER`, `ADMIN`), actor_id, reason, request_id, created_at. Append-only.

### `core.order_cancellations` (proposed; §17 "max 4 cancellations per hour")
id, order_id, user_id, reason_code, reason_text, destination_unavailable BOOL (§21), created_at. Index `(user_id, created_at)`.

### `core.manual_payment_instructions` (PDF §88)
id, order_id **UNIQUE**, destination_id, seller_id, type (`BANK`, `UPI`, `QR`), beneficiary_name, account_number_encrypted, account_last4, ifsc, upi_vpa_encrypted, qr_file_id, amount_paise, order_public_id, status (`ACTIVE`, `EXPIRED`, `SUPERSEDED_BY_ADMIN`), created_at, expires_at, audit_ref.
- **Immutable snapshot.** No UPDATE of payment fields. An admin-approved replacement (exceptional) creates a new row and supersedes the old one with an audit entry.

### `core.evidence_files` (proposed; generic private evidence file registry)
id, uploader_user_id, bucket, object_key, sha256, phash, mime_detected, size_bytes, scan_status, created_at.

### `core.payment_evidence_submissions` (PDF §17; also known as `payment_attempts`)
attempt_id, order_id, submitted_by_user_id, role_at_submission (`BUYER`, `SELLER`), payment_route (`BANK`, `UPI`, `QR`), amount_claimed_paise, utr_reference (raw), utr_normalized, evidence_file_id, version_no, supersedes_id, status (`SUBMITTED`, `ACCEPTED_AS_EVIDENCE`, `REJECTED`, `SUPERSEDED`), failure_code, failure_reason, created_at, verified_at.
- Append-only. A replacement is a new version (§16.9).
- `UNIQUE(order_id, role_at_submission, version_no)`.
- Index `(utr_normalized)` for reuse detection (D-018).

### `core.payments` (PDF; the authoritative verified-payment record)
id, public_id (`PAY-…`), order_id **UNIQUE**, amount_paise, utr_normalized, verification_record_id, verified_by (`ADAPTER`, `ADMIN`), verified_by_admin_id, verified_at.
- Partial `UNIQUE(utr_normalized)` over all rows, since a payment row exists only for completed orders (D-018).
- Created **only** inside the finalization transaction.

### `core.transaction_verification_records` (PDF)
id, order_id, adapter (`MANUAL_REVIEW`, future adapters), result (`PENDING`, `VERIFIED`, `REJECTED`, `NEEDS_EVIDENCE`, `ERROR`), details_ref (internal only), risk_score, created_at.

### `core.payment_verification_events` (PDF)
id, order_id, event_type (`EVIDENCE_SUBMITTED`, `VERIFICATION_REQUESTED`, `VERIFICATION_FAILED`, `MANUAL_OVERRIDE`, `ADDITIONAL_EVIDENCE_REQUESTED`, …), actor, payload_ref, created_at. Append-only.

### `core.payment_review_cases` (PDF)
id, public_id (`CASE-…`), order_id, status (`OPEN`, `AWAITING_EVIDENCE`, `IN_REVIEW`, `RESOLVED_VERIFIED`, `RESOLVED_REJECTED`), assigned_admin_id, priority (from risk), opened_at, closed_at, decision_reason, support_ticket_id (the evidence-request conversation).

### `ops.payment_webhook_events` (PDF; **future only**, unused while `FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER=false`)
id, provider, event_id UNIQUE, signature_valid, received_at, payload_hash, processed_at.

---

## 8. Seller settlements

### `ledger.settlements` (PDF; seller entitlement §18, §88)
id, public_id, order_id UNIQUE, seller_user_id, gross_entitlement_paise, platform_fee_paise (Q-017), system_payment_charge_paise, net_entitlement_paise, status (`PENDING_BUYER_EVIDENCE`, `PENDING_SELLER_EVIDENCE`, `VERIFYING`, `VERIFIED`, `REJECTED`, `UNDER_REVIEW`, `FROZEN`, `COMPLETED`, `REVERSED`), proof_refs, fee_policy_version, created_at.
- **Lifecycle (D-036, pending owner confirmation of C-015):**
  - A provisional record is created with the order (T3) in `PENDING_BUYER_EVIDENCE`. This is needed because §0A and §17 freeze the "seller entitlement/settlement" at 12 h, before any verification, and §18 lists pre-verification states.
  - The record carries no finalized proceeds until T5 moves it to `VERIFIED`/`COMPLETED`, so §56 is still satisfied ("do not mark seller proceeds as completed" for unverified orders).
- `status` is a projection. Every transition goes into `ledger.settlement_events` (proposed): id, settlement_id, from_status, to_status, reason, actor, case_id, created_at.
- "Chargeback" wording is reserved for real disputes (§88).

---

## 9. Licences and Owned Things

**Phase ownership (D-049 item 7):** these licence tables are built in **P5** as the authoritative read model for the RESALE gate. **P6** creates the purchase-derived licence instances and transfers in finalization. P5 application code writes no licence rows (tests seed them through the test harness).

### `core.licenses` (PDF §6)
id, public_id (`LIC-…`), product_id, product_version_id, grantor_user_id, grantee_user_id, original_order_id, licence_type_code + licence_type_policy_version (the registry code, D-048 item 4, D-050 pending; never free text), permitted_actions JSONB, resale_allowed, transfer_allowed, derivative_creation_allowed, derivative_resale_allowed, status (`ACTIVE`, `TRANSFERRED`, `REVOKED`, `SUSPENDED`, `EXPIRED`), product_file_hash, licence_version, platform_terms_version, licence_hash (hash of canonical licence content), parent_license_id (chain), issued_at.
- **Never rewritten.** Status changes are recorded in `core.license_status_events` (proposed). A resale creates a new row (§6).
- Index `(grantee_user_id, status)`. `UNIQUE(original_order_id)`.

### `core.licence_transfer_events` (PDF; also `license_transfers` in the main table list, consolidated here)
id, from_license_id, to_license_id, previous_holder_user_id, new_holder_user_id, order_id, payment_id (transaction ID), product_version_id, licence_hash, status, created_at. Append-only.

This enables the provenance query "why may this user resell?": walk `parent_license_id` / transfer events back to `rights_provenance`.

### `core.owned_items` (PDF §30)
owned_item_id (id), user_id, product_id, product_version_id, order_id UNIQUE, license_id, access_status (`ACTIVE`, `REVOKED`, `SUSPENDED`, `TRANSFERRED`), content_version_hash, last_authorization_check_at, created_at, revoked_at.
- Index `(user_id, access_status)`.
- On resale, the seller's owned item becomes `TRANSFERRED`.

### `core.owned_item_access_events` (PDF)
id, owned_item_id, user_id, device_id, event_type (`OPEN_SESSION_ISSUED`, `DENIED`, `SYNC`, `REVOKED`), session_expires_at, reason, created_at.

### `core.local_content_cache_metadata` (PDF; **metadata only, never bytes**)
id, owned_item_id, device_id, content_version_hash, key_id (wrapped-key reference), cached_at, purge_required BOOL.

---

## 10. Referral commissions

### `ledger.referral_commissions` (PDF §21)
commission_id (id), referrer_user_id, referred_user_id, source_order_id, gross_transaction_value_paise, commission_rate_bps, commission_amount_paise, status (`PENDING`, `CONFIRMED`, `REVERSED`, `CANCELLED`), commission_policy_version, created_at, reversal_id.
- `UNIQUE(source_order_id)`: one commission per eligible order, and never Level B.
- Status progression goes into `ledger.commission_status_events` (proposed). A reversal creates a new negative entry referencing the original (§21: "never mutate old commission records").

---

## 11. Behaviour and accountability

### `ledger.behaviour_accounts` (PDF)
user_id PK, current_points_tenths (projection; initial 100 = 10.0), restriction_state, updated_at. Locked `FOR UPDATE` when events are appended.

### `ledger.behaviour_events` (PDF §21A)
behaviour_event_id (id), user_id, order_id, rule_code (`SELLER_EVIDENCE_12H`, `SELLER_EVIDENCE_48H`, `SELLER_EVIDENCE_24H_STEP`, `ADMIN_RESTORE`, `RECOVERY_BUY`, `RECOVERY_SELLER_UTR`, `ADMIN_ADJUSTMENT`, …), step_no, points_before_tenths, points_change_tenths, points_after_tenths, evidence_case_ref, actor_type, actor_id, created_at.
- **Idempotency:** `UNIQUE(order_id, rule_code, step_no)` for timer-generated rules.

### `ledger.buyer_false_utr_incidents` (proposed; §21A "maintain a distinct history … do not erase")
id, buyer_user_id, order_id UNIQUE, determination_case_id, determined_by_admin_id, created_at.

### `core.behaviour_penalty_cases` (PDF)
id, public_id, user_id, trigger (`FALSE_UTR_3_INCIDENTS`, …), incident_ids, proposed_penalty_paise, policy_version, status, admin_decision, decided_by, decided_at.

### `core.admin_intervention_cases` (proposed; §21A `ADMIN_INTERVENTION`)
id, public_id, user_id, trigger_event_id, points_at_trigger_tenths, status, decision (`WARN`, `FREEZE_TRANSACTIONS`, `FREEZE_ACCOUNT`, `BLOCK`, `PERMANENT_RESTRICTION`, `NO_ACTION`), reason, decided_by, decided_at.

### `core.referral_accountability_cases` (PDF §21A)
id, public_id (`case_id`), referrer_user_id, rule_code (`TEN_DISTINCT`, `FIRST_N`, `CONSECUTIVE_N`, per C-007), threshold_count_at_time, status, admin_decision, decided_by, decided_at, created_at.
- `core.referral_accountability_case_items` (proposed): case_id, affected_referral_user_id, referral_id, qualifying_status_event_id.

---

## 12. Refunds, adjustments, disputes

### `ledger.refunds` (PDF §64)
id, public_id, order_id, amount_paise, method (`EXTERNAL_MANUAL`, `CAPACITY_CREDIT`, per Q-014), evidence_file_id, status, case_id, approved_by, approval_id, created_at.

### `ledger.adjustments` (PDF §37)
adjustment_id (id, `ADJ-…`), user_id, type (`RESALE_CAPACITY_ADJUSTMENT`, `REWARD_ADJUSTMENT`, `COMMISSION_ADJUSTMENT`, `SETTLEMENT_ADJUSTMENT`, `PENALTY`, `BEHAVIOUR_ADJUSTMENT`), amount (units per type), kind (`DELTA`, `SET_TO_TARGET`), case_or_ticket_id, reason, old_derived_state JSONB, new_derived_state JSONB, admin_actor_id, approval_id (for high-value), created_at. Append-only. **"Delete" hides an adjustment from normal admin-panel views only (D-039):** recorded as an append-only `ledger.adjustment_visibility_events` row (id, adjustment_id, action `HIDE`/`UNHIDE`, actor (SUPER_ADMIN), reason, created_at) plus an audit entry. The current visibility is the latest event. The adjustment and its balance effect always remain. Only SUPER_ADMIN can see hidden entries and unhide them.

### `core.approval_requests` (proposed; §37 second-admin approval)
id, action_type, payload_hash, requested_by, approved_by (≠ requested_by), status, created_at, decided_at.

### `core.pricing_disputes` (PDF §38)
id, public_id (`CASE-…`), order_id, opened_by, status, findings, resolution, closed_at.

---

## 13. Reports, reviews, support, notifications

- **`core.content_reports` (PDF §11/§33):** report_id, product_id, listing_id, reporter_id, category (value categories + copyright categories), reason, evidence_file_ids, status (`OPEN`, `UNDER_REVIEW`, `ACTION_REQUIRED`, `RESOLVED`, `REJECTED`), action_taken, created_at.
- **`core.reviews` (PDF §74):** id, product_id, order_id UNIQUE (one review per purchase), reviewer_user_id, rating SMALLINT CHECK 1–5, text, status (`VISIBLE`, `HIDDEN_BY_MODERATION`), created_at. Eligibility means a COMPLETED order held by the reviewer who is not the seller.
- **`core.support_tickets` (PDF §32):** ticket_id (`TKT-…`), user_id, category (Payment, Purchase, Sale, Reward, Commission, Licence, Copyright, Fraud, Account, Other), priority, status, related_order_id, related_case_id, created_at, updated_at.
- **`core.support_messages` (PDF):** id, ticket_id, author_type (`USER`, `ADMIN`), author_id, body, attachment_file_ids, created_at. Immutable.
- **`core.support_message_revisions` (proposed, D-010):** id, message_id, revision_no, body, edited_by, created_at.
- **`core.notifications` (PDF §80):** id, user_id, category (`GENERAL`, `ORDER`, `REPORT`, `SUPPORT`, `SECURITY`, `BEHAVIOUR`), event_type, title, body (no sensitive details), deep_link, read_at, created_at.
- **`ops.notification_deliveries` (proposed):** notification_id, channel (`INBOX`, `FCM`), status, attempts, sent_at.
- **`core.device_push_tokens` (proposed):** user_id, device_id, fcm_token_encrypted, updated_at.

---

## 14. Fraud

- **`core.fraud_signals` (PDF):** id, subject_type (`USER`, `ORDER`, `LISTING`, `REFERRAL_CLUSTER`), subject_id, signal_code, severity (`LOW`, `MEDIUM`, `HIGH`), score, details_ref (internal), created_at.
- **`core.fraud_cases` (PDF):** id, public_id, subject refs, status, assigned_admin_id, decision, decided_at.

Never exposed through consumer APIs (§41).

---

## 15. Staff, configuration, audit, ops

- **`core.admin_users` (PDF):** id, public_id, username UNIQUE, email_verified (Google subject), phone_encrypted/lookup_hash, password_hash (Argon2id), status (`INVITED`, `PENDING_APPROVAL`, `ACTIVE`, `SUSPENDED`), is_super_admin BOOL, created_at. A partial `UNIQUE(is_super_admin) WHERE is_super_admin` ensures exactly one super admin (D-011).
- **`core.admin_roles` (PDF):** admin_user_id, role (`SUPPORT_AGENT`, `MODERATOR`, `FINANCE`, `ADMIN`, `SUPER_ADMIN`), granted_by, granted_at.
- **(proposed)** `core.admin_invitations`, `core.admin_mfa_factors` (TOTP secret encrypted / passkey credential), `core.admin_sessions`, `core.system_bootstrap` (single row: bootstrapped_at).
- **`core.admin_actions` (PDF):** id, admin_user_id, action, target refs, request_id, created_at. It is a fast operational index; the authoritative trail is `audit_logs`.
- **`core.feature_flags` (PDF):** key, version, value, changed_by, reason, legal_approval_ref (for pooled capacity), created_at. PK (key, version); append-only history with a `feature_flags_current` view. Changes are audited (built in P2, D-041).
- **`core.remote_configs` (PDF):** key, version, value JSONB (validated per known key), config_class (`PUBLIC_UI`, `ECONOMIC`, `SECURITY`) (D-032), changed_by, reason, effective_from, created_at. PK (key, version); append-only; `remote_configs_current` view (built in P2).
- **`core.policy_versions` (proposed; §89):** policy_key, version, params JSONB, effective_from, approved_by, reason, created_at. PK (policy_key, version); append-only; `policy_versions_current` view. Referenced by every transaction's `*_policy_version` (built in P2).
- **`audit.audit_logs` (PDF §67):** audit_id, actor_type, actor_id, action, resource_type, resource_id, before_snapshot JSONB, after_snapshot JSONB (sensitive fields masked), reason, request_id, ip_coarse, user_agent_hash, created_at, prev_hash, row_hash, plus `chain_position` (UNIQUE). Append-only and hash-chained (D-025); chain fields and created_at are assigned by a trigger (D-041, built in P2). Indexes: `(resource_type, resource_id)`, `(actor_id, created_at)`, `(action, created_at)`.
- **`ops.idempotency_keys` (PDF §57):** id, principal_id, endpoint, idempotency_key (UUID), request_fingerprint (SHA-256 of method + endpoint + canonical body), response_status, response_body (encryption for sensitive endpoints: P3/P6), created_at, completed_at, expires_at. `UNIQUE(principal_id, endpoint, idempotency_key)` (built in P2, D-041).
- **`ops.outbox_events` (PDF §58):** id (UUIDv7), aggregate_type, aggregate_id, event_type, payload JSONB, correlation_id, created_at, dispatched_at, attempts, last_error (error type only). Partial index on pending rows (built in P2).
- **`ops.scheduled_jobs` (proposed):** id, job_type, subject_id, run_at, status, idempotency_key. Mirrors Cloud Tasks for the sweeper.

---

## 16. Key relationships (summary)

```
users 1─1 behaviour_accounts        users 1─* user_sessions / devices / consent_records
users 1─1 referral_codes            users 1─* referrals (as referrer) ; 0..1 (as referred)
users 1─* products ─1─* product_versions ─1─* product_files ─1─* product_fingerprints
products 1─1 rights_provenance ─1─* rights_evidence
products 1─* listings ── source_license (RESALE) ──▶ licenses
listings 1─* orders ─1─1 manual_payment_instructions ◀── payout_destinations
orders 1─* payment_evidence_submissions ─▶ evidence_files
orders 1─* transaction_verification_records / payment_verification_events / payment_review_cases
orders 1─0..1 payments / settlements / licenses / owned_items / reward_ledger(purchase) /
         resale_capacity_lots / referral_commissions
licenses 1─* licence_transfer_events ; licenses ─parent─▶ licenses
owned_items 1─* owned_item_access_events / local_content_cache_metadata
resale_capacity_lots 1─* reservations / consumptions / adjustments
```

---

## 17. Transaction boundaries

Each item below is **one** database transaction. Side effects go through the outbox.

| # | Use case | Locks / guards | Writes |
|---|---|---|---|
| T1 | Sign-up / login (§3) | `UNIQUE(phone_lookup_hash)` and case-insensitive `UNIQUE(username)`; a plain INSERT (no upsert): a race loses with a unique violation and gets `409` | **Built in P3:** the ticket is consumed, and users, auth identity, device, session, refresh token and audit rows are written in one transaction (`/v1/auth/register`, D-043). Consent is recorded separately (`/v1/consents`). **Added later in the same transaction:** behaviour_account (100 tenths = 10 points) in P8; referral + sequence_no (lock the referrer's referral_code row) in P7 |
| T2 | Publish listing (§28, §76) | lock provenance + licence + user capacity scope `FOR UPDATE` | listing status, capacity reservations, audit, outbox |
| T3 | Create order (§14, §56) | partial unique index on listing; lock listing; buyer eligibility | order, instruction snapshot, status history, listing→LOCKED, **provisional settlement record in `PENDING_BUYER_EVIDENCE` (not final, no proceeds; D-036)**, audit, outbox (lock-expiry task). **No reward, capacity, licence, owned item or commission rows are written here.** |
| T4 | Submit evidence (§16) | lock order; state guard; idempotency key | evidence submission (new version), verification event, sub-status, maybe → VERIFYING, audit |
| T5 | **Finalize verified order (§56)** | lock order `FOR UPDATE`; assert not finalized; assert verification result; assert account statuses; lock capacity scopes (buyer + seller) | payment, order→COMPLETED, licence (or transfer + new licence + transfer event), owned item(s), reward entry, capacity lot, seller capacity consumption + reservation→CONSUMED, commission (PENDING), settlement → VERIFIED/COMPLETED (status events; amounts finalized, D-036), behaviour recovery events, audit, outbox |
| T6 | Cancel / expire (§17, §56) | lock order; cancellation-count check (> 4 per hour rejected) | status, cancellation row, listing→PUBLISHED (if eligible), instruction→EXPIRED, audit |
| T7 | Timer step (§17) | lock order + behaviour account; `UNIQUE(order_id, rule_code, step_no)` | behaviour event, projection, settlement→FROZEN (12 h), intervention case (≤ 4 points), notification outbox |
| T8 | Refund / reversal (§64) | lock order, related ledgers | refund, reward reversal, commission reversal, licence status event, capacity adjustment, settlement events, audit |
| T9 | Admin adjustment (§37) | approval check (second admin for high value); lock the user's scope | adjustment + target-ledger entry, audit |
| T10 | Commission confirmation | lock commission; source order still COMPLETED and not reversed | commission status event |
| T11 | Status change → accountability (§21A) | user status event committed first; worker evaluates in its own transaction | accountability case (+ items), audit |

**Isolation:** `READ COMMITTED` plus explicit row locks and constraints is the default. T5 and T9 use explicit `FOR UPDATE` on every row they read to decide. Serialization failures and deadlocks retry with idempotency.
