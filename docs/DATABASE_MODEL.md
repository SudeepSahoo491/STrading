# STrading — Database Model (logical design)

> **P11A (D-106, migration `0016_android_admin_sessions`):** `core.admin_devices`, `core.admin_session_tokens`, `core.admin_sessions.device_id`, revoke reasons `REFRESH_REUSE` and `DEVICE_REVOKED`, recovery status `EXPIRED`.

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
| username | `citext NOT NULL UNIQUE`, `CHECK (username ~ '^[A-Za-z][A-Za-z0-9_]{2,29}$')`. Stored as entered, compared case-insensitively (D-043). The consumer API role has no `UPDATE` on this column; only the admin role can rename, through an audited action (built in P10: `POST /v1/admin/users/{id}/username`). |
| phone_encrypted BYTEA | envelope-encrypted E.164 (D-027) |
| phone_key_version | KEK/DEK metadata |
| phone_lookup_hash BYTEA | HMAC-SHA256; **UNIQUE** (§3) |
| phone_hmac_key_version | supports key rotation |
| phone_last4 CHAR(4) | UI display only |
| status | `ACTIVE`, `FROZEN`, `BLOCKED`, `SUSPENDED`, `DELETION_PENDING`, `DELETED` (`PERMANENTLY_RESTRICTED` is retired by D-076: no account may enter it) |
| created_at, updated_at | |

**Built in P8 (D-076, D-077):** status changes are recorded in `core.user_status_events` (append-only: user_id, from_status, to_status, reason_code, reason, case_ref, actor_type, actor_id, created_at). `users.status` changes **only** through the `SECURITY DEFINER` function `core.change_user_status`, which writes the event and sets `users.status_event_id` in the same statement; a trigger rejects any other status change for every role, and the admin role has no direct `UPDATE (status)`. `PERMANENTLY_RESTRICTED` can never be entered (no permanent restriction, D-076 item 2). A change of `phone_lookup_hash` revokes every session in the database (B5).

### `core.user_auth_identities` (PDF)
id, user_id, provider (`FIREBASE_PHONE`), provider_subject (Firebase UID), created_at. `UNIQUE(provider, provider_subject)`. A UID linked to another account is refused.

### `core.devices` (built in P3; fraud device signals §41, sessions §48)
id, user_id, device_fingerprint_hash (SHA-256 of the app installation ID), platform (`ANDROID`), app_version, first_seen_at, last_seen_at. `UNIQUE(user_id, device_fingerprint_hash)`.

### `core.user_sessions` (PDF; built in P3, D-042, D-045)
id, public_id (`SES-…`), user_id, device_id, created_at, last_seen_at, step_up_at, revoked_at, revoke_reason (`LOGOUT`, `USER_REVOKED`, `REFRESH_REUSE`, `ACCOUNT_DELETED`, `SUSPICIOUS`, and from P8 `REPLACED`, `PHONE_CHANGED`), ip_coarse (/24 or /48), integrity_verdict.
- One row per signed-in device session (the refresh-token family). Index `(user_id, revoked_at)`. **P8 (D-076 item 6):** at most one active session per account (partial unique index on `user_id` where `revoked_at IS NULL`); a new sign-in revokes the previous one (`REPLACED`).
- `core.session_security_events` (append-only, P8): user_id, session_id, event_type (`INTEGRITY_FAILED`, `NETWORK_CHANGED`, `SESSION_REPLACED`, `PHONE_CHANGED`, `IMPOSSIBLE_TRAVEL`, `ASN_CHANGED`), from_network, to_network, detail. `core.blocked_phones` (P8, B4): phone_lookup_hash (one active block per hash), reason, blocked_by, lifted_at, lifted_by, lift_reason; lifted, never deleted.
- `revoked_at` and `revoke_reason` are set together (CHECK).
- No `device_public_key`: device binding is not required in V1 (D-004 resolved by D-065; optional future hardening). Adding it later would be an additive migration.

### `core.refresh_tokens` (built in P3, D-042)
id, session_id, token_hash (SHA-256, UNIQUE), issued_at, expires_at, rotated_at.
- `expires_at` is NULL when no refresh lifetime is configured (the default since D-099, superseding D-042's 30 days); a configured lifetime is measured from each rotation. There is no absolute session maximum.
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

Built in P7 (migration `0009_referrals_promotions_access`; D-069, D-074).

### `core.referral_codes`
id, user_id UNIQUE, code UNIQUE (`REF-` + 12 Crockford Base32, D-069; the PDF's `REF-A7H3` is an example), status (`ACTIVE`, `BLOCKED`), referrals_recorded (the per-referrer serial counter), created_at, updated_at.
- Created on first use. The consumer role inserts it and advances the counter; only the admin role changes `status` (§0A: the "referral link" is blocked through admin, P10).
- A guard allows the counter to advance by exactly one, only while the code is `ACTIVE`, and never lets a code change owner or value. Rows are never deleted.

### `core.referral_attribution_offers`
id, signup_challenge_id (the sign-up ticket), referral_code_id, offer_hash (SHA-256 of the `ro_…` confirmation token), expires_at, consumed_at, created_at.
- Issued by `referral-preview`; consumed once by the registration it was issued for. Reporting never sees the hash.

### `core.referrals` (PDF)
| Column | Notes |
|---|---|
| id | |
| referrer_user_id | FK users |
| referred_user_id | FK users, **UNIQUE** (one referrer, §19) |
| referral_code_id | the code used |
| sequence_no INTEGER | order of referral under this referrer (§0A, §19 "who is referred after whom"); `UNIQUE(referrer_user_id, sequence_no)`; equals the code's counter just advanced |
| attribution_source | `DEEP_LINK` (no manual code entry, D-069) |
| confirmed_at | when the user confirmed the attribution |
| created_at | |

- Constraints: `CHECK(referrer_user_id <> referred_user_id)` (no self-referral). Append-only for every role (grants and forbid-mutation triggers): no update, no delete.
- A guard requires the referrer's active code with the matching serial, an active referrer, and a referred account created **in the same transaction** (so an existing account never gains a referrer).
- One level only: the table has no level column because every row is level 1. Level B is **derived** by a query (referrals of my referrals, for display only).
- The permanent serial history is what P8's accountability rules evaluate (10 distinct restricted or frozen; #1–#4 all restricted or frozen; owner D-076 item 1).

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
  - declared_content_type, declared_extension (D-067: the extension of the client's file name, checked against the declared and the detected type; NULL only before 0008), declared_size_bytes, object_key (server-generated);
  - uploads_policy_version, status (`ISSUED`, `CLEAN`, `REJECTED`, `FAILED`; written only by the worker), rejection_reason, expires_at, claimed_at (the claim), processed_at, created_at.
- An upload is bound to one user, product and purpose, and claimed at most once. No client file name is stored, only its extension.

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
| `PENDING_CONTROLS` | `PUBLISHED` | the P8 listing checks record every control as `PASSED` (the order-jobs worker, D-077) | Never before the checks decide. |
| `PENDING_CONTROLS` | `FROZEN` | a control fails | P8/P10 then decide. |
| `PUBLISHED` (or `LOCKED` with an expired hold) | `LOCKED` | buyer hold (P6 order creation calls `hold_listing`) | The listing row is locked and availability re-checked (seller, product and licence still eligible, buyer is not the seller): exactly one concurrent buyer succeeds; the others get `LISTING_UNAVAILABLE`. A new hold token is issued. Leaves discovery at once. |
| `LOCKED` | `PUBLISHED` | the order is cancelled or expires (P6; the 29-minute lock, D-056), with the current hold token; or `expire_holds` | The seller's reservation stays `ACTIVE` (D-052). Buyers see the listing again only while it is still eligible (checked live). A stale token changes nothing. |
| `LOCKED` | `SOLD` | verified sale, in the P6 finalization transaction (§56) | Reservation → `CONSUMED`, with consumption rows. Terminal: never available again. |
| `DRAFT`, `PENDING_CONTROLS`, `PUBLISHED` (or `LOCKED` with an expired hold) | `CANCELLED` | seller cancel | Reservation → `RELEASED`. Refused while a hold is live. Terminal. |
| any non-terminal | `FROZEN` | staff freeze or control result (P8/P10) | The reservation is kept until the case is decided. |
| `FROZEN` | previous state or `REMOVED` | staff decision (P10) | `REMOVED` releases the reservation. Terminal. |

- Every transition writes an append-only **`core.listing_status_events`** row: listing_id, from_status, to_status, reason, actor, order_id, created_at. Nothing is deleted (D-049 item 4).
- **`core.listing_control_results`** (append-only; D-049 item 9): listing_id, control_code, result (`PASSED`, `FAILED`, `PENDING_CONTROL`), source (the implemented check, or `P8_PENDING`), policy_version, evaluated_at. Controls implemented in P5 record real results (account status, capabilities, product and licence status, rights, open moderation cases, price, capacity). Behaviour restrictions, fraud and risk rules, and blocking fraud or copyright cases are recorded as `PENDING_CONTROL` until P8. `PENDING_CONTROL` never counts as passed.
- **Staff approval (D-049 item 5):** moderation eligibility for ORIGINAL products is granted by a service-layer use case running as the admin database role for staff with the moderation role, never as the consumer API role, and with no P5 endpoint.

---

## 6. Rewards and resale capacity (ledgers)

### `core.reward_configs` (PDF) → the versioned `rewards.config` policy (P6, D-063)
Built as a versioned runtime policy (D-032) rather than a table: `default_rate_bps` 620, `fixed_reward_paise` 500, `seller_evidence_reward_paise` 500 (D-062 item 1), rounding `DOWN_PAISE` (D-053); 1 point = ₹1 (D-040). Each order stores the snapshot it was created under (`reward_config_snapshot`, `reward_policy_version`, `purchase_reward_paise`, `seller_bonus_paise`).

### `core.reward_overrides` (proposed; §10 storage list; built in P6, read-only until P10)
id, default_rate_bps, override_rate_bps, fixed_component_paise, reason, admin_id, starts_at, expires_at, target_product_id **xor** target_listing_id, approval_id, revokes_id, created_at. Append-only; a revocation is a new row pointing at the one it revokes. Order creation snapshots the latest active override, capped by the global policy in force (D-085). Since P10 (migration 0014) overrides are created through the admin API with a `RWO-` public ID, never above the global maximum (trigger).
- **Owner (D-064 item 3):** SUPER_ADMIN, or an ADMIN holding the capability SUPER_ADMIN delegated, creates overrides; a report never creates one by itself; an override affects future orders only. **Scope (D-065 item 2): exactly one product or one listing** (the existing `CHECK`); never a user, a seller, all products or an order. **P10 adds** (new migration): a case reference, an explicit previous-rate column, and the delegated-permission record (grantor, grantee, granted_at, revoked_at; append-only).

### `ledger.reward_ledger` (PDF §53; built in P6)
id, public_id (`RWD-…`), user_id, source_type (`ORDER_PURCHASE`, `SELLER_EVIDENCE`, `ADJUSTMENT`, `REVERSAL`), source_order_id, entry_type (`PURCHASE_REWARD`, `SELLER_EVIDENCE_REWARD`, `ADJUSTMENT`, `REVERSAL`), amount_paise BIGINT (non-zero; 1 point = 100 paise, D-040; the sign is credit or debit), status (`CONFIRMED`, `PENDING`), reward_policy_version, rate_bps, fixed_paise, base_amount_paise, rounding, reason, reversal_of (FK self, unique), created_at. Append-only.
- **Constraint:** a partial unique index on (source_order_id, entry_type) for non-reversal order entries, so the same order can never produce a duplicate reward.
- **`ledger.reward_balances`** (view): the derived per-user total. There is no stored balance.
- **No checkout use (D-065 item 1, correcting D-064 item 5):** rewards are never spent at checkout and there is no usage entry type. A purchase reward feeds the buyer's resale capacity through the purchase lot; the seller's ₹5 feeds the seller's capacity through a capacity credit. Rewards stay non-cash, non-withdrawable and non-transferable.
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
id, user_id, lot_id (nullable), case_id, amount_paise (±), reason, admin_id, approval_id, old_derived_paise, new_derived_paise, adjustment_kind (`DELTA`, `SET_TO_TARGET`; D-039, which superseded D-009 with the same two kinds), actor_type (`ADMIN`, or `SYSTEM` for automatic deductions; `admin_id` only for ADMIN), source_type + source_ref, created_at. Unique on (source_type, source_ref): a SYSTEM entry happens once per source. Append-only.
- SYSTEM sources: `SELLER_OVERPAYMENT` (a deduction, D-054; no automatic caller since D-066, kept for a staff-initiated correction); **capacity credits** `SELLER_SALE_REWARD` (the seller's ₹5 of a `COMPLETED` order; source_ref = the order; P6) `REFERRAL_COMMISSION` (a `CONFIRMED` commission; P7) and `REFERRAL_MILESTONE` (a claimed referral milestone box; migration 0012, D-080 item 8), each positive, without a lot; and their reversals `SELLER_SALE_REWARD_REVERSAL` / `REFERRAL_COMMISSION_REVERSAL`, negative (D-065). Migration 0008 extends the source `CHECK`, adds a sign `CHECK`, and a trigger (`ledger.guard_capacity_credit`) that lets a reversal exist only after its credit, for the same user, negating it exactly.

**Resale-listing capacity (owner, D-065 item 1).** Capacity = the purchase value + its purchase reward (the lot) + confirmed referral commission + the ₹5 successful-sale reward (capacity credits), plus the first-1000 bonus (D-070) and claimed referral milestone boxes (D-080 item 8); e.g. ₹2,000 + ₹129 + ₹20 + ₹5 = ₹2,154. It is an internal listing limit, never cash, a payment balance or a settlement balance, and no checkout reads it.

**Derived available capacity** (the total may be negative after a deduction and is never clamped in the ledger; only the listing ceiling is floored at zero, D-054; the pool credit = adjustments without a lot − consumptions without a lot):
- ITEM_BOUND: per licence = the lot for that licence, minus reservations and consumptions, plus adjustments.
- POOLED: the sum over lots, plus the pool credit (capacity credits, positive admin credits, minus deductions and reversals), minus active reservations. Capacity credits count only under POOLED (the legal gate is unchanged); under ITEM_BOUND they are recorded but raise no licence's ceiling.

The derivation is implemented as views and validated by the reconciliation job.

**Capacity-lot eligibility contract (owner, D-049 items 7 and 13).** A lot is created only inside the P6 finalization transaction, and only when **all** hold:
1. the purchase is `COMPLETED`;
2. an active platform licence was issued for it;
3. that licence carries an applicable resale permission (its licence-type permissions allow resale);
4. no disqualifying product, licence or account restriction applies.

`total_capacity_paise` = the authoritative purchase amount + the authoritative reward result of that purchase (D-007, D-040). A purchase without an applicable resale right creates no lot. P5 implements and tests this rule; P6 applies it. P5 creates no lots.

**Effective listing maximum (D-049 item 12):** the lower of the `listing.price_rules` maximum (global or category) and the user's available capacity, as derived above. Computed server-side at `resale-preview`, create and publish.

---

## 7. Payment destinations, orders and evidence (built in P6, migration 0008, D-063)

### `core.payout_destinations` (PDF; "payment destinations" in the manual model)
id, public_id (`DST-…`), seller_user_id, type (`BANK`, `UPI`, `QR`), beneficiary_name, account_number_encrypted, account_last4, ifsc, upi_vpa_encrypted, upi_vpa_masked, qr_upload_id, data_key_version, destination_hash (HMAC) + hmac_key_version, status (`ACTIVE`, `UNAVAILABLE`, `REMOVED`), status_changed_at, health_count_since, created_at, updated_at.
- **No approval step** (D-062 item 2): a saved destination is `ACTIVE` at once. The health rule makes it `UNAVAILABLE` (3 distinct buyers within 1 hour, D-062 item 3); a step-up reactivation returns it to `ACTIVE` and restarts the count (`health_count_since`).
- **At most 5 non-removed destinations per seller** (§21, §88): `core.guard_payout_destination` enforces it under a per-seller advisory lock, and keeps the details immutable (a change is a new destination).
- A partial unique index on (seller_user_id, destination_hash) stops the same destination being saved twice.
- A change requires step-up (§48) and is audited (§67). Changes never affect existing instruction snapshots.
- **Deletion (owner, D-064 item 2e):** a destination may be removed only when no open order's frozen instruction depends on it; an instruction snapshot is never deleted or changed. Enforced (D-065): the service refuses it (`DESTINATION_IN_USE`) under a row lock that order creation shares, and `core.guard_payout_destination` refuses the update for every role.

### `core.listing_payment_destinations` (proposed, D-062 item 2)
listing_id, destination_id, position (1–5), created_at. The destinations a listing offers, in order of preference; `UNIQUE(listing_id, position)`. Written by `PUT /v1/listings/{id}/payment-destinations`.

### `core.destination_health_events` (proposed, D-062 item 3)
id, destination_id, event (`NOT_WORKING_REPORTED`, `PAUSED`, `REACTIVATED`), order_id, reporter_user_id, actor, created_at. Append-only.

### `core.orders` (PDF)
| Column | Notes |
|---|---|
| id, public_id (`ORD-…`) | |
| buyer_user_id, seller_user_id, listing_id, product_id, product_version_id, listing_type, source_license_id | source licence for a RESALE |
| amount_paise, currency (`INR`) | server-computed from the listing |
| payment_mode, payment_route | `MANUAL_EXTERNAL`; the route (`BANK`, `UPI`, `QR`) the buyer chose at BUY (D-062 item 2) |
| status, frozen_from_status | the D-055 states: `AWAITING_BUYER_EVIDENCE`, `AWAITING_SELLER_EVIDENCE`, `VERIFYING`, `UNDER_REVIEW`, `COMPLETED`, `REJECTED`, `EXPIRED`, `CANCELLED`, `FROZEN` (`VERIFIED` appears only in the status history, inside the finalization transaction). `frozen_from_status` is set exactly while `FROZEN` |
| buyer_evidence_status, seller_evidence_status | informational, for display; the order state carries the buyer-then-seller sequence (D-055) |
| hold_token | the P5 listing-hold token (D-052) |
| licence_type_code, licence_type_policy_version | frozen at BUY |
| reward_config_snapshot JSONB, reward_policy_version, purchase_reward_paise, seller_bonus_paise | §14, D-062 item 1 |
| order_policy_version, fee_policy_version, consent_policy_version | §89; `consent_policy_version` (D-067, Q-040) is the terms version the buyer's `can_buy` used. The order's later steps are judged by it, never by a later version |
| locked_at, lock_expires_at | §56; creation + the policy lock duration (29 minutes, D-056) |
| buyer_evidence_accepted_at, seller_evidence_clock_started_at, seller_evidence_accepted_at | the seller's clock starts when the buyer's evidence is accepted (D-056) |
| verified_at, completed_at, cancelled_at, expired_at, rejected_at, created_at, updated_at | |

- The instruction is the separate one-per-order `core.manual_payment_instructions` row; there is no `instruction_id` column.
- **Single active order per single-unit listing:** a partial unique index on `listing_id` over the open states (D-029, D-055).
- `CHECK(buyer_user_id <> seller_user_id)` (§41 baseline), `amount_paise > 0`, `lock_expires_at > locked_at`.
- `core.guard_order` allows only the D-055 transitions, keeps terminal states closed, and fixes the money, snapshot and party columns; `COMPLETED` needs the verified payment row.
- Indexes: `(buyer_user_id, created_at)`, `(seller_user_id, created_at)`, `(status, lock_expires_at)`, `(status, seller_evidence_clock_started_at)`.

### `core.order_items` (PDF)
Not built: V1 has one item per order (each listing is one product), so it is folded into `orders`.

### `core.order_status_history` (proposed; auditable transitions §56)
id, order_id, from_status, to_status, actor_type (`SYSTEM`, `USER`, `ADMIN`), actor_id, reason, request_id, created_at. Append-only.

### `core.order_cancellations` (proposed; §17 "max 4 cancellations per hour")
id, order_id (unique), buyer_user_id, actor_type (`BUYER`, `STAFF`), staff_id (exactly for `STAFF`), reason_code (`DESTINATION_NOT_WORKING`, `CHANGED_MIND`, `OTHER`, `SELLER_EVIDENCE_MISSING`, `STAFF_DECISION`), reason_text, destination_id, created_at. Index `(buyer_user_id, created_at)`. Only `BUYER` rows count toward the §17 limit; a staff cancellation never counts against or penalizes the buyer (D-059).

### `core.manual_payment_instructions` (PDF §88)
id, order_id **UNIQUE**, destination_id, seller_user_id, route, beneficiary_name, account_number_encrypted, account_last4, ifsc, upi_vpa_encrypted, upi_vpa_masked, qr_upload_id, data_key_version, amount_paise, order_public_id, expires_at, created_at.
- **Immutable snapshot**, append-only. The ciphertext is copied from the destination; the vault's per-field associated data keeps it decryptable only as the same field (D-063).

### `core.evidence_files` (proposed; private evidence file registry)
id, upload_id (unique), purpose (`PAYMENT_EVIDENCE`, `ADDITIONAL_EVIDENCE`, `PAYMENT_QR`), order_id, uploader_user_id, bucket, object_key, mime_type_detected, size_bytes, sha256, phash, status (`CLEAN`, `REJECTED`, `FAILED`), scan_status, rejection_reason, scan_detail, created_at. Written by the media-processor role only. `CLEAN` requires a clean scan and a SHA-256. Indexes on sha256, phash and order_id.

### `core.evidence_ocr_results` (proposed, D-060)
id, evidence_file_id (unique), engine, engine_version, status (`READ`, `PARTIAL`, `UNREADABLE`, `FAILED`), utr_value + utr_confidence, amount_paise + amount_confidence, route_value + route_confidence, provider, txn_datetime_text, payee_text + payee_confidence, mean_confidence, fields_detected, created_at; from migration 0012 (owner D-080 item 4): txn_date, txn_time and datetime_confidence; payer_name + confidence, payer_vpa, payer_account_last4, payer_identifier_confidence; payee_name + confidence, payee_vpa, payee_account_last4, payee_ifsc, payee_identifier_confidence; transaction_status (`SUCCESS`, `FAILED`, `PENDING`) + confidence. Staff-only. The matcher compares the confidently read values with the other screenshot and the frozen instruction (D-081).

### `core.evidence_integrity_results` (proposed, D-060)
id, evidence_file_id (unique), analysis_version, status (`CLEAN`, `SUSPICIOUS`, `INCONCLUSIVE`, `FAILED`), risk_score (0–100), signals JSONB, created_at. Staff-only; a signal, never proof.

### `core.payment_evidence_submissions` (PDF §17; also known as `payment_attempts`)
id, public_id (`EVS-…`), order_id, submitted_by_user_id, role (`BUYER`, `SELLER`), version_no, supersedes_id, payment_route, amount_claimed_paise, utr_reference (raw), utr_normalized, upload_id (unique), status (`SUBMITTED`, `ACCEPTED`, `REJECTED`, `SUPERSEDED`), rejection_reason, decided_at, created_at.
- A replacement is a new version (§16.9); `core.guard_evidence_submission` keeps the typed fields immutable.
- `UNIQUE(order_id, role, version_no)`.
- Index `(utr_normalized)` and a trigram index for reuse and near-duplicate detection (D-018).

### `core.seller_payment_statements` (proposed, D-059 item e)
id, order_id, seller_user_id, statement (`PAYMENT_NOT_RECEIVED`), note, created_at. A review signal only; it never satisfies the seller-evidence requirement.

### `core.payments` (PDF; the authoritative verified-payment record)
id, public_id (`PAY-…`), order_id **UNIQUE**, amount_paise, amount_received_paise, utr_normalized **UNIQUE**, verification_record_id, verified_by (`SYSTEM_MATCH`, `STAFF`), verified_by_staff_id, verified_at.
- `CHECK(amount_received_paise >= amount_paise)`: an underpayment is never verified. `SYSTEM_MATCH` requires the exact amount; an overpayment needs staff, and the excess is recorded, never deducted automatically (D-066).
- A UTR backs at most one payment (D-018). Created **only** inside the finalization transaction.

### `core.transaction_verification_records` (PDF)
id, order_id, adapter (`EVIDENCE_MATCH`, `MANUAL_REVIEW`), result (`MATCHED`, `MISMATCHED`, `INCONCLUSIVE`, `UNDER_REVIEW`, `REJECTED`, `VERIFIED`), matcher_version, checks JSONB (each control and its outcome), review_reasons, amount_received_paise, decided_by_staff_id, created_at. Append-only; internal only.

### `core.payment_verification_events` (PDF)
id, order_id, event_type, actor, detail, created_at. Append-only.

### `core.payment_review_cases` (PDF)
id, public_id (`CASE-…`, 20 characters), order_id, status (`OPEN`, `AWAITING_EVIDENCE`, `RESOLVED_VERIFIED`, `RESOLVED_REJECTED`, `CLOSED_CANCELLED`), priority, reasons, requested_party, request_note, assigned_staff_id, opened_at, closed_at, decision_reason, detected_paid_amount_paise and payment_shortfall_paise (migration 0012, D-080 items 6 and 7: the amount the agreeing evidence shows; for an underpayment what the buyer still has to pay, readable by the consumer API). At most one open case per order (partial unique index).
- **Who decides (owner, D-080 item 1, superseding D-064 item 4):** SUPER_ADMIN alone; ADMIN gets no permission until the owner delegates it. An amount-only mismatch opens the case automatically with the settlement frozen: `OPEN` for an overpayment, `AWAITING_EVIDENCE` from the buyer with the shortfall for an underpayment (D-081).

### `core.review_case_evidence` (proposed, §15)
id, case_id, order_id, submitted_by_user_id, upload_id (unique), utr_reference, note, created_at. Additional evidence a staff request asked for.

### `ops.payment_webhook_events` (PDF; **future only**, unused while `FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER=false`)
Not built. id, provider, event_id UNIQUE, signature_valid, received_at, payload_hash, processed_at.

### Behaviour and signals used by P6 (D-062 items 5 and 6)
- **`ledger.behaviour_events`**: id, user_id, order_id, rule_code, step_no, points_before_tenths, points_change_tenths, points_after_tenths, floor_applied, actor_type, actor_id, case_ref, created_at. `UNIQUE(order_id, rule_code, step_no)`; append-only. The score is derived (10 plus the events); the floor is 4.
- **`core.admin_intervention_cases`**: id, public_id (`CASE-…`), user_id, trigger_event_id, points_at_trigger_tenths, status (`OPEN`, `DECIDED`), decision, reason, decided_by, decided_at, created_at. At most one open case per user.
- **`core.fraud_signals`**: id, order_id, user_id, related_user_id, signal_code, severity (`LOW`, `MEDIUM`, `HIGH`), blocking, score (0–100), detail, created_at. `UNIQUE(order_id, signal_code)`. Staff-only; never shown to users (§41).

### Policies added by P6
`orders.manual_payment`, `orders.seller_evidence_timeouts`, `orders.cancellation`, `payments.destination_health`, `behaviour.rules`, `rewards.config`, `marketplace.fee`, `verification.matching`, `fraud.signals` (values in D-063). The `uploads.rules` policy gains the `payment_evidence`, `payment_qr` and `additional_evidence` groups (not seeded; fail closed).

### Owner V1 policy values recorded in D-064 (not PDF numbers)
| Policy | Value | Status |
|---|---|---|
| `orders.cancellation` | 4 per hour; exceeding only blocks; no behaviour penalty | seeded in P6 |
| `uploads.rules` → `payment_evidence` | JPEG/PNG/WebP ≤ 8 MiB | seeded in `uploads.rules` v1 (D-065) |
| `uploads.rules` → `payment_qr` | JPEG/PNG/WebP ≤ 4 MiB | seeded |
| `uploads.rules` → `additional_evidence` | JPEG/PNG/WebP ≤ 8 MiB; PDF ≤ 15 MiB; MP4 (H.264/AAC, probed) ≤ 50 MiB | seeded |
| `listing.step_up` | ₹5,000 (500,000 paise) | seeded and enforced (D-065) |
| `uploads.rules` (whole policy) | the strict V1 allowlist (D-067): JPG/JPEG, PNG, WebP, SVG, PDF, MP4, MKV, MP3; no archives; SOFTWARE, 3D_ASSET and OTHER allow nothing | seeded; the validator refuses anything wider |
| `usernames.reserved` | prefix terms and token terms (D-067 item 3) | seeded and enforced at sign-up |
| adjustment second approval | none: removed by the owner (D-080 item 2) | no policy, no table |
| commission confirmation delay | none: credited when the purchase completes (D-080 item 5) | `referrals.commission` version 2 (migration 0012) |
| admin session idle timeout | 15 minutes | P10 |

---

## 8. Seller settlements

### `ledger.settlements` (PDF; seller entitlement §18, §88; built in P6)
id, public_id (`STL-…`), order_id UNIQUE, seller_user_id, currency, gross_entitlement_paise (the order amount), platform_fee_paise (0 in V1, D-057), system_payment_charge_paise (0 in V1, D-057), net_entitlement_paise (`CHECK` = gross − fee − charge), status (`PENDING_BUYER_EVIDENCE`, `PENDING_SELLER_EVIDENCE`, `VERIFYING`, `VERIFIED`, `REJECTED`, `UNDER_REVIEW`, `FROZEN`, `COMPLETED`, `REVERSED`), fee_policy_version, created_at, updated_at.
- **Lifecycle (D-061, which approves D-036 as tightened; C-015 resolved):**
  - A provisional record is created with the order in `PENDING_BUYER_EVIDENCE`, because §0A and §17 freeze the seller's settlement at 12 h, before any verification.
  - It carries no finalized proceeds until the finalization transaction moves it `VERIFIED` → `COMPLETED` (§56).
  - A frozen settlement stays frozen: late evidence and an order unfreeze do not unfreeze it (D-056, D-061).
- `ledger.guard_settlement` allows only these transitions and keeps the amounts fixed.
- `status` is a projection. Every transition goes into **`ledger.settlement_events`**: id, settlement_id, from_status, to_status, reason, actor, case_id, created_at (append-only).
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

### Licence certificates (D-072, D-074)
There is no certificate table and no certificates bucket. The PDF is rendered on request from the licence row and its current status. Each view is audited with its SHA-256 and served only through `core.certificate_access_grants` (below). New licences record `platform_terms_version` (the TERMS version of the order's consent policy) and `licence_version` 1, both inside `licence_hash`.

### `core.promotion_campaigns`, `core.promotion_eligibility`, `ledger.promotion_grants` and `ledger.promotion_grant_events` (D-070, D-073, D-074; built in P7)
- `promotion_campaigns`: id, code (`FIRST_1000`, seeded), total_slots (1000), **remaining_slots** (never below zero, `CLOSED` exactly at zero), min_amount_paise (30,000), max_amount_paise (50,000), amount_step_paise (100), status (`OPEN`, `CLOSED`), starts_at, created_at, updated_at. A guard allows only a decrement by exactly one; the terms never change; the row is never deleted.
- `promotion_eligibility` (append-only): id, campaign_id, user_id, consent_policy_version, eligible_at; `UNIQUE(campaign_id, user_id)`. Written by the trusted claim function (D-075) in the consent transaction that completes the terms gate; the consumer role cannot write it directly. A guard re-checks every mandatory consent of that policy version and an account created after the campaign started. The account status is not an eligibility condition (D-075): a restricted account's grant starts `LOCKED` (temporary restriction) or `REVOKED` (permanent), in the same transaction.
- `promotion_grants` (append-only; never updated or deleted): id, public_id (`PRM-`), campaign_id, user_id, slot_no, amount_paise, eligible_at, created_at. `UNIQUE(campaign_id, user_id)` (never twice) and `UNIQUE(campaign_id, slot_no)`. A guard requires `slot_no` = total - remaining (the counter just released), the amount within the campaign range and grid, and the eligibility row. Written only by `ledger.claim_first_1000_bonus` (`SECURITY DEFINER`, D-075), in the same transaction as the final terms acceptance.
- `promotion_grant_events` (append-only): id, grant_id, seq_no, event_type (`GRANTED`, `LOCKED`, `UNLOCKED`, `REVOKED`), cause, cause_ref (the P8 status event, when there is one), actor, reason, created_at. `UNIQUE(grant_id, seq_no)`, at most one `REVOKED`. A guard enforces the order: `GRANTED` first, `LOCKED` only when usable, `UNLOCKED` only when locked, nothing after `REVOKED`.
- `ledger.promotion_grant_states` (view): `USABLE`, `LOCKED` or `REVOKED` from the latest event.
- The value itself lives in `ledger.resale_capacity_adjustments` (D-065 model):
  - sources `PROMOTIONAL_BONUS` (+), `PROMOTIONAL_BONUS_LOCK` (-), `PROMOTIONAL_BONUS_UNLOCK` (+) and `PROMOTIONAL_BONUS_REVOCATION` (-), keyed to the grant or event, each checked by a guard;
  - the net is always the full amount or zero;
  - not cash, not a wallet, counted only under `POOLED`.

### `core.owned_items` (PDF §30)
owned_item_id (id), user_id, product_id, product_version_id, order_id UNIQUE, license_id, access_status (`ACTIVE`, `REVOKED`, `SUSPENDED`, `TRANSFERRED`), content_version_hash, last_authorization_check_at, created_at, revoked_at.
- Index `(user_id, access_status)`.
- On resale, the seller's owned item becomes `TRANSFERRED`.

### `core.content_sessions` (D-071, D-074; built in P7)
id, public_id (`CSN-`), owned_item_id, user_id, user_session_id, license_id, product_version_id, expires_at, created_at. Append-only.
- A guard binds each row to the caller's live backend session, their own active owned item and licence, and at most 15 minutes. No device binding.
- The content endpoint re-checks the same state on every request.

### `core.owned_item_access_events` (PDF; built in P7)
id, owned_item_id, user_id, user_session_id, content_session_id, event_type (`OPEN_SESSION_ISSUED`, `OPEN_DENIED`, `CONTENT_SERVED`, `SYNC`), reason, created_at. Append-only.

### `core.certificate_access_grants` (D-072, D-074; built in P7)
id, public_id (`CRT-`), license_id, user_id, user_session_id, expires_at, created_at. Append-only; the same guard as content sessions (the caller's licence and live session, at most 15 minutes).

### `core.local_content_cache_metadata` (PDF) — not built
With no device binding (D-071) the server keeps no per-device cache state; `sync-access` derives `purge_required` from the authoritative status (D-074). The encrypted cache and its Keystore-wrapped keys live only on the device (D-019).

---

## 10. Referral commissions

### `ledger.referral_commissions` (PDF §21; built in P7)
id, public_id (`COM-`), referral_id, referrer_user_id, referred_user_id, source_order_id **UNIQUE**, gross_transaction_value_paise, commission_rate_bps, commission_amount_paise, commission_policy_version, confirm_after, created_at. **Immutable** (append-only for every role).
- One commission per completed order, created only in the §56 finalization transaction, for the buyer's one referrer, never Level B.
- **Eligible value (§20; D-065):** the completed order amount, the whole external payment: there is no reward-credit payment and no fee.
- A guard requires `commission_amount_paise = floor(gross × rate / 10000)` (D-053), a `COMPLETED` order bought by the referred user, and the recorded referral.
- **Credited at once (owner, D-080 item 5; supersedes the 7-day delay of D-064 item 6):** created with `PENDING` and `CONFIRMED` events and the capacity credit in the finalization transaction; `confirm_after` = the creation time (migration 0012 removed the delay checks).

### `ledger.referral_commission_events` (built in P7)
id, commission_id, to_status (`PENDING`, `CONFIRMED`, `CANCELLED`, `REVERSED`), reason, actor, created_at. Append-only.
- `UNIQUE(commission_id, to_status)`; `CONFIRMED` and `CANCELLED` are mutually exclusive (a partial unique index).
- A guard enforces the order: `PENDING` first; `CONFIRMED` (or `CANCELLED`) only after `PENDING`; `REVERSED` only after `CONFIRMED`.
- `ledger.referral_commission_statuses` (view) derives the current status.
- A confirmed commission is the referrer's `REFERRAL_COMMISSION` capacity credit; a reversal adds `REFERRAL_COMMISSION_REVERSAL` (§21: "never mutate old commission records").

### `core.referral_milestones` and `ledger.referral_milestone_claims` (owner D-080 item 8; migration 0012)
- `core.referral_milestones`: code (PK), required_referrals, amount_paise. Seeded and never changed: `A` 50 → ₹3,500, `B` 80 → ₹6,000, `C` 150 → ₹10,000.
- `ledger.referral_milestone_claims`: id, public_id (`RMC-…`), user_id, milestone_code, completed_referrals (the count when claimed), amount_paise, actor, created_at. Append-only; `UNIQUE(user_id, milestone_code)`; a guard requires the threshold and exactly the box's amount.
- Written only by the `SECURITY DEFINER` function `ledger.claim_referral_milestone(user, code, actor)`, which counts the caller's direct referrals with a `COMPLETED` purchase (each referred user once), refuses a non-`ACTIVE` account and a second claim, and writes the claim and its `REFERRAL_MILESTONE` capacity credit (the capacity-source guard requires the claim). The consumer role has EXECUTE only.

---

## 11. Behaviour and accountability (built in P8, migration 0010, D-076, D-077)

### `ledger.behaviour_accounts`
user_id PK, points_tenths (starts at 100 = 10.0; CHECK 40–100), created_at, updated_at. Moved **only** by the behaviour-event guard (`SECURITY DEFINER`), which checks that each event starts from the current score. Created at sign-up (existing users were backfilled at their current score).

### `ledger.behaviour_events` (PDF §21A; built in P6, extended in P8)
id, user_id, order_id, rule_code (`SELLER_EVIDENCE_12H`, `SELLER_EVIDENCE_48H`, `SELLER_EVIDENCE_24H_STEP`, `RECOVERY_PURCHASE`, `RECOVERY_SALE`, `ADMIN_RESTORE`), step_no, points_before_tenths, points_change_tenths, points_after_tenths (both CHECK 40–100), floor_applied, actor_type, actor_id, case_ref, created_at. Append-only.
- **Idempotency:** `UNIQUE(order_id, rule_code, step_no)` for timer and recovery rules; `ADMIN_RESTORE` once per case (partial unique index on `case_ref`).
- Recovery rules need the user's own `COMPLETED` order; `ADMIN_RESTORE` needs an admin and the user's intervention case; a timer step never adds points.

### `core.account_restrictions`
id, user_id, source (`BEHAVIOUR_FLOOR`, `REFERRAL_ACCOUNTABILITY`, `ADMIN_DECISION`), case_type, case_id, reason, actor_type, actor_id, created_at, lifted_at, lifted_by, lift_reason. One active restriction per source; lifted once, never edited or deleted.

### `core.admin_intervention_cases` (built in P6; decisions changed in P8)
id, public_id, user_id, trigger_event_id, points_at_trigger_tenths, status (`OPEN`, `DECIDED`), decision (`WARN`, `FREEZE_TRANSACTIONS`, `FREEZE_ACCOUNT`, `BLOCK`, `NO_ACTION`, `RESTORE_POINTS`, `KEEP_RESTRICTED`; `PERMANENT_RESTRICTION` removed, D-076), reason, decided_by, decided_at. One open case per user.
- `core.case_help_requests` (append-only): user_id, case_type (`INTERVENTION`, `REFERRAL_ACCOUNTABILITY`), case_id; `UNIQUE(case_type, case_id)`; the user's own open case only.

### `core.false_utr_incidents` (§21A "maintain a distinct history … do not erase")
id, public_id (`FUI-…`), user_id (the buyer), order_id UNIQUE, review_case_id, incident_no (sequential per buyer, `UNIQUE(user_id, incident_no)`), attempted_amount_paise (the order amount), marked_by, reason, created_at. Append-only.

### `ledger.account_penalty_entries` and `ledger.account_penalty_balances` (owner D-076 item 4)
id, public_id (`PEN-…`), user_id, entry_type (`FALSE_UTR_PENALTY` negative; `SETTLEMENT`, `REVERSAL` positive), amount_paise (for a penalty, the exact amount the admin entered: no formula, Q-054), incident_id UNIQUE, reverses_entry_id UNIQUE, case_id (the buyer's `FALSE_UTR_PENALTY` review case), basis_amount_paise (the attempted order amount, for context), actor_type (`ADMIN` only), actor_id, reason, created_at. Append-only. A penalty needs the buyer's third or later incident and the buyer's penalty case; a settlement or reversal never makes the balance positive. The balance view sums the entries; it may be negative (an outstanding obligation). It is separate from rewards, commission and capacity. `core.orders.outstanding_penalty_paise` snapshots the buyer's outstanding obligation at order creation (set by a trigger, never changed).

### `core.referral_accountability_cases` and `core.referral_accountability_case_items` (PDF §21A)
Cases: id, public_id (`CASE-…`), referrer_user_id, rule_code (`TEN_DISTINCT_RESTRICTED`, `FIRST_FOUR_RESTRICTED`), qualifying_count, status (`OPEN`, `DECIDED`), decision (`LIFT_RESTRICTION`, `KEEP_RESTRICTED`), unblock_link, decision_reason, decided_by, decided_at, created_at; `UNIQUE(referrer_user_id, rule_code)`; decided once. Items (append-only): case_id, referral_id, referred_user_id, sequence_no, status_event_id (the first qualifying status event), qualifying_count_at_time; `UNIQUE(case_id, referral_id)`.

---

## 12. Refunds, adjustments, disputes

**Built in P9** (migration `0011_support_refunds_notices`; owner D-078, specifics D-079). Q-014 is resolved: a refund is money the seller returns outside the app; STrading moves none. The planned single `ledger.refunds` table became the refund case, hold, evidence and obligation tables below.

### `core.refund_cases` (PDF §38, §64; built in P9)
id, public_id (`RFD-…`), kind (`REFUND`, `PRICING_DISPUTE`), order_id, buyer_user_id, seller_user_id, ticket_id (the buyer's own support ticket), status (`INVESTIGATING`, `AWAITING_SELLER_REFUND`, `REFUND_VERIFIED`, `SELLER_DEFAULTED`, `RESOLVED`, `REJECTED`), cap_paise (the highest of the order amount, the amount received and the buyer's accepted evidence amount), refund_amount_paise (fixed once instructed; 1..cap), opened_by, opened_reason, decision_reason, decided_by, decided_at, created_at, updated_at. One open case per order. A guard allows only the flow's transitions and keeps the order, parties and cap fixed; never deleted. **`core.refund_case_events`** (append-only): event_code (`OPENED`, `HOLD_PLACED`, `HOLD_RELEASED`, `HOLD_APPLIED`, `INSTRUCTED`, `EVIDENCE_SUBMITTED`, `EVIDENCE_ACCEPTED`, `EVIDENCE_REJECTED`, `SELLER_DEFAULTED`, `APPROVAL_REQUESTED`, `REVERSAL_APPLIED`, `RESOLVED`, `REJECTED`), from/to status, actor, detail.

### `ledger.seller_holds` (built in P9)
id, public_id (`HLD-…`), refund_case_id, order_id, seller_user_id, settlement_id, amount_paise (within the case's cap), status (`ACTIVE`, `RELEASED`, `APPLIED`), placed_by, reason, ended_by, end_reason, ended_at, created_at. One active hold per case; ended once; never deleted. It marks the seller-side amount of one order as disputed; the seller's other capacity stays usable.

### `core.refund_evidence` (built in P9)
id, public_id (`RFE-…`), refund_case_id, order_id, submitted_by_user_id (the instructed seller), upload_id UNIQUE (`REFUND_EVIDENCE`, the approved evidence limits), utr_reference, note, created_at. Append-only; accepted only while the case awaits the seller's refund.

### `ledger.refund_obligation_entries` (built in P9, owner D-078 item 1)
id, public_id (`OBL-…`), user_id (the seller), entry_type (`REFUND_OBLIGATION` negative, once per case and equal to the instructed amount; `SETTLEMENT`, `REVERSAL` positive), amount_paise, refund_case_id, reverses_entry_id UNIQUE, approval_id, actor (`ADMIN`), reason, created_at. Append-only. The `ledger.refund_obligation_balances` view may be negative; a settlement or reversal never makes it a credit. Separate from rewards, commission, capacity and the P8 penalty ledger, and not part of the purchase-time `outstanding_penalty` snapshot (Q-057).

### `ledger.adjustments` (PDF §37; built in P9)
id, public_id (`ADJ-…`), user_id, adjustment_type (`RESALE_CAPACITY_ADJUSTMENT`, `REWARD_ADJUSTMENT`, `COMMISSION_ADJUSTMENT`, `SETTLEMENT_ADJUSTMENT`, `LICENCE_REVOCATION`, `REFUND_OBLIGATION`), amount_paise (signed; NULL only for a licence revocation), kind (`DELTA`, `SET_TO_TARGET`), refund_case_id, case_ref (the case or ticket public ID), order_id, target_table and target_ref (the entry it made in its own ledger), old_derived JSONB, new_derived JSONB, reason, staff_id, created_at. Append-only. One per type, party and refund case (a replay adds nothing). **"Delete" hides an adjustment from normal admin-panel views only (D-039; built in P10):** recorded as an append-only `audit.adjustment_visibility_events` row (id, adjustment_id, action `HIDE`/`UNHIDE`, actor (SUPER_ADMIN), reason, created_at) plus an audit entry. The current visibility is the latest event. The adjustment and its balance effect always remain. Only SUPER_ADMIN can see hidden entries and unhide them.

### The secret SUPER_ADMIN capacity override (owner D-080 item 3; migration 0012)
- `ledger.capacity_overrides`: id, public_id (`OVR-…`), request_key UNIQUE (idempotency), user_id, kind (`DELTA` only since migration 0013, D-084; the 0012 check also named `SET_TO_TARGET`), amount_paise (the signed change, never 0), previous_total_paise, new_total_paise (= previous + amount), staff_id, reason, created_at. Append-only; admin role only. Not a ledger adjustment: it appears in no history, report or user view; the capacity calculation adds only `ledger.capacity_override_total(user)`.
- `audit.capacity_override_audit`: id, chain_position UNIQUE, override_id UNIQUE, override_public_id, actor_staff_id, target_user_id, target_user_public_id, previous_total_paise, new_total_paise, amount_paise, kind, reason, created_at, prev_hash, row_hash. Its own SHA-256 chain (`audit.compute_override_hash`), assigned by a trigger that also requires the row to repeat its override exactly. Append-only for every role, no delete path; admin role only (the SUPER_ADMIN security area), never the reporting role. A deferred constraint trigger refuses an override without its record.

- `audit.capacity_override_actions` (migration 0013, D-084): id, chain_position UNIQUE, request_key UNIQUE, override_id, override_public_id, action (`HIDE`, `UNHIDE`, `REVOKE`, `REINSTATE`), actor_staff_id, reason, created_at, prev_hash, row_hash. Its own SHA-256 chain (`audit.compute_override_action_hash`), assigned by a trigger that also allows only a valid change of state. Append-only for every role; admin role only. `ledger.capacity_override_total` leaves out overrides whose latest effect action is `REVOKE`; hiding never changes the effect.
- **The Balance Record (D-084)** has no table: `GET /v1/balance-record` derives it from the lots, capacity adjustments, reservations and their closures and consumptions, with a running window sum that equals the capacity calculation without the private overrides.

### Second-admin approval (§37) — not built
The owner removed the ₹10,000 second-approval threshold before the P9 commit (D-080 item 2): there is no approval table or policy, and SUPER_ADMIN performs refunds, obligations, penalties, settlements, reversals and adjustments directly.

### Pricing disputes (PDF §38)
The planned `core.pricing_disputes` table is a refund case of kind `PRICING_DISPUTE` (P9). A paid amount that differs from the order amount, with otherwise matching evidence, opens a payment review case automatically (D-078 item 3).

---

## 13. Reports, reviews, support, notifications

- **`core.content_reports` (PDF §11/§33; built in P8):** id, public_id (`RPT-…`), product_id, listing_id, reporter_user_id, category (the §11 and §33 categories, merged), reason (the written evidence; files arrive in P9), status (`OPEN`, `UNDER_REVIEW`, `ACTION_REQUIRED`, `RESOLVED`, `REJECTED`), review_case_id, created_at, updated_at. One open report per reporter and product; a creator cannot report their own product.
- **`core.product_reviews` (PDF §74; built in P9):** id, public_id (`REV-…`), product_id, order_id UNIQUE (one review per purchase), listing_id, reviewer_user_id, seller_user_id (CHECK reviewer ≠ seller), rating SMALLINT CHECK 1–5, body (≤ 2000), status (`VISIBLE`, `HIDDEN`), moderation_reason_code (`SPAM`, `ABUSIVE_LANGUAGE`, `PERSONAL_DATA`, `ILLEGAL_CONTENT`, `OFF_TOPIC`, `MANIPULATION`; never negativity), moderated_by, moderated_at, created_at, updated_at. `UNIQUE(product_id, reviewer_user_id)` (no repeated reviews). A guard requires the reviewer's `COMPLETED` order of the product and refuses the product's creator; the content never changes; never deleted. **`core.review_moderation_events`** (append-only): action (`HIDE`, `UNHIDE`), reason_code, reason, staff_id.
- **`core.support_tickets` (PDF §32; built in P9):** id, public_id (`TKT-…`), user_id, category (`PAYMENT`, `PURCHASE`, `SALE`, `REWARD`, `COMMISSION`, `LICENCE`, `COPYRIGHT`, `FRAUD`, `ACCOUNT`, `OTHER`), subject, priority (`LOW`, `NORMAL`, `HIGH`, `URGENT`; server-set), status (`OPEN`, `IN_PROGRESS`, `AWAITING_USER`, `RESOLVED`, `CLOSED`), source (`USER`, `PAYMENT_HELP_REQUEST`, `CASE_HELP_REQUEST`, `STAFF`) and source_ref (one open ticket per help-request source), related_order_id, related_product_id, related_case_ref, assigned_staff_id, last_message_at, created_at, updated_at, closed_at. Owner, category and origin never change; a closed ticket never changes; never deleted.
- **`core.support_messages` (PDF §32; built in P9):** id, public_id (`MSG-…`), ticket_id, author_type (`USER`, `STAFF`), author_user_id (the ticket's owner) or author_staff_id, body, created_at. Append-only; none on a closed ticket.
- **`core.support_message_revisions` (D-010, approved by D-078; built in P9):** id, message_id (a staff reply only), revision_no (≥ 2, the next number), body, edited_by_staff_id, reason, created_at. Append-only; the original message stays.
- **`core.support_attachments` (owner D-078; built in P9):** id, public_id (`ATT-…`), upload_id UNIQUE (`SUPPORT_ATTACHMENT`, the uploader's own), owner_user_id, and exactly one binding: ticket_id + message_id (the author's message) or report_id (the reporter's report); at most five per message or report. Append-only.
- **`core.notifications` (PDF §80; built in P9):** id, public_id (`NTF-…`), user_id, category (`ORDER`, `PAYMENT`, `REWARD`, `BEHAVIOUR`, `REPORT`, `SUPPORT`, `SECURITY`, `LISTING`, `ACCOUNT`, `REFUND`, `ALERT`, `ANNOUNCEMENT`), kind (`SYSTEM`, `ALERT`, `ANNOUNCEMENT`), template_code, template_version, title, body (catalogue text, no sensitive details), target_type + target_public_id, source_type (`OUTBOX_EVENT`, `BEHAVIOUR_EVENT`, `REWARD_ENTRY`, `ADMIN_ALERT`, `BROADCAST`), source_ref, push_eligible (only `SYSTEM`), read_at, created_at. `UNIQUE(user_id, source_type, source_ref)`; only `read_at` is ever set, once; never deleted.
- **`ops.notification_deliveries` (built in P9):** id, notification_id + channel (`PUSH`) UNIQUE, status (`PENDING`, `SENT`, `FAILED`, `DEAD`), provider, attempts, last_error_type, next_attempt_at, sent_at, created_at, updated_at. Only for a pushable notification; sent once. **`ops.projection_watermarks`**: where the notification projector starts.
- **`core.admin_alerts` and `core.admin_alert_revisions` (owner D-078; built in P9):** the alert's user, template code and version, validated params (order, case, amount, note), rendered title and body, target, created_by_staff_id, reason; revisions numbered from 2. Append-only.
- **`core.broadcasts` and `core.broadcast_recipients` (owner D-078; built in P9):** template code (`ANNOUNCEMENT`, `NEW_VERSION`, `MAINTENANCE`) and version, title, body, audience (`ALL`, `USERS`), recipient_count, created_by_staff_id, reason; the listed recipients. Append-only.
- **`core.device_push_tokens` (proposed; P11/P12 with FCM):** user_id, device_id, fcm_token_encrypted, updated_at. Not built in P9.

---

## 14. Fraud (built in P6 and P8)

- **`core.fraud_signals`:** id, order_id, user_id, related_user_id, listing_id, product_id, signal_code, severity (`LOW`, `MEDIUM`, `HIGH`), blocking, score (0–100), detail, dedupe_key, created_at. `UNIQUE(order_id, signal_code)` for order signals (P6) and `UNIQUE(dedupe_key)` for account and listing signals (P8).
- **`core.risk_review_cases` (P8, the fraud and review cases):** id, public_id (`CASE-…`), subject_type (`LISTING`, `PRODUCT`, `USER`), subject_id, reason_code (`FRAUD_RISK_HIGH`, `PRODUCT_REPORT`, `COMMISSION_REVIEW`, …), risk_class, blocking, status (`OPEN`, `UNDER_REVIEW`, `ACTION_REQUIRED`, `RESOLVED`, `REJECTED`), decision, decision_reason, decided_by, decided_at, detail, created_at, updated_at. One open case per subject and reason; the consumer API may only open non-blocking product-report cases.
- **`core.listing_risk_assessments` (P8, append-only):** listing_id, product_type, price_paise, price_anomaly (`LOW`, `MEDIUM`, `HIGH`, `INSUFFICIENT_DATA`), sample_size, robust_z_x100, price_jump (`LOW`, `MEDIUM`, `HIGH`, `NOT_APPLICABLE`), jump_ratio_bps, signal_class, classification, components, policy_version, review_case_id.

Never exposed through consumer APIs (§41).

---

## 15. Staff, configuration, audit, ops

### Staff identity (built in P10, migration `0014_staff_identity`, D-087)
Only the `strading_staff` role (the admin API; a member of `strading_admin`) can read or write these tables; the consumer, reporting and order-jobs roles cannot. Nothing is deleted (a trigger refuses `DELETE` and `TRUNCATE`); ended rows never change again (per-table guard triggers).
- **`core.admin_users`:** id, public_id (`STF-…`), username citext UNIQUE (`^[A-Za-z][A-Za-z0-9_]{3,31}$`), role (`SUPER_ADMIN`, `ADMIN`), status (`PENDING_APPROVAL`, `ACTIVE`, `SUSPENDED`), password_hash (Argon2id), password_changed_at, phone_encrypted, phone_key_version, phone_lookup_hash UNIQUE, phone_hmac_key_version, phone_last4, primary_google_subject UNIQUE, primary_email, secondary_google_subject UNIQUE, secondary_email, invitation_id UNIQUE, approved_at, approved_by, created_at, updated_at. A partial unique index allows exactly **one** `SUPER_ADMIN`, ever (D-082 item 7); CHECKs: the Super Admin is always `ACTIVE` with two different Google accounts, an ADMIN exists only through an invitation and is approved before it is active. The identity fields never change; the status moves only `PENDING_APPROVAL` → `ACTIVE` ⇄ `SUSPENDED`.
- **`core.admin_user_events`** (append-only): admin_user_id, event_type (`CREATED`, `APPROVED`, `SUSPENDED`, `RESTORED`, `PASSWORD_CHANGED`, `PHONE_CHANGED`, `PRIMARY_GMAIL_CHANGED`, `SECONDARY_GMAIL_CHANGED`, `AUTHENTICATOR_RESET`, `USERNAME_RECOVERED`, `SESSIONS_REVOKED`), actor, reason, created_at.
- **`core.admin_totp_factors`:** admin_user_id, secret_encrypted (AES-GCM), key_version, status (`ACTIVE`, `RETIRED`; one active per account), last_used_step (only increases: a code is never accepted twice), created_at, retired_at.
- **`core.admin_sessions`:** public_id (`ASN-…`), admin_user_id, client_type (`WEB`, `ANDROID`), token_hash UNIQUE, csrf_hash, created_at, last_seen_at, absolute_expires_at (CHECK: at most 8 hours for `WEB`, 12 hours for `ANDROID`, D-083 item 3), step_up_at, revoked_at, revoke_reason (`LOGOUT`, `IDLE_TIMEOUT`, `ABSOLUTE_TIMEOUT`, `PASSWORD_CHANGED`, `FACTOR_CHANGED`, `RECOVERY`, `SUSPENDED`, `REVOKE_ALL`), user_agent. A revoked session never changes again.
- **`core.admin_auth_flows`:** token_hash UNIQUE, purpose (`BOOTSTRAP`, `LOGIN`, `INVITATION`, `RECOVERY`), admin_user_id (set once), invitation_id, bootstrap_token_id, recovery_operation, completed_steps, the verified phone (protected) and Google accounts, a pending authenticator secret (encrypted), failed_attempts, created_at, expires_at (at most 30 minutes), consumed_at.
- **`core.admin_bootstrap_tokens`:** token_hash UNIQUE, created_at, expires_at (at most 24 hours), used_at (set once).
- **`core.admin_invitations`:** public_id (`INV-…`), role (`ADMIN` only), email (Gmail), phone_lookup_hash, phone_last4, token_hash UNIQUE, created_by, reason, created_at, expires_at (at most 7 days), accepted_at with admin_user_id, revoked_at, revoked_by, revoke_reason.
- **`core.admin_recovery_requests`:** public_id (`ARC-…`), admin_user_id (one `PENDING` per account), operation, status (`PENDING`, `CANCELLED`, `COMPLETED`), requested_at, effective_at (CHECK: at least 24 hours after the request, D-082 item 3), complete_before, completion_token_hash UNIQUE, the new password hash, phone, Google account or authenticator secret (protected), cancellation and completion fields.
- **`core.admin_security_alerts`** (append-only): admin_user_id, alert_type, channel (`PHONE`, `PRIMARY_GMAIL`, `SECONDARY_GMAIL`, `ADMIN_PANEL`), recovery_request_id, created_at. Delivery to the phone and Gmail is Q-062.
- **`core.admin_capability_grants`** (append-only; the delegation record, D-083 item 1): admin_user_id (a trigger allows ADMIN targets only), capability, action (`GRANT`, `REVOKE`), actor_staff_id, reason, seq, created_at. Empty in P10: nothing is delegable.
- **`audit.adjustment_visibility_events`** (append-only, D-039): adjustment_id, action (`HIDE`, `UNHIDE`; a trigger allows only a valid change of state), actor_staff_id, reason, seq, created_at.
- **`core.reward_overrides`** gains `public_id` (`RWO-…`, unique) and a trigger that refuses an override above the `rewards.config` policy in force (rate or fixed part; D-085 item 1).
- The PDF's `core.admin_roles` and `core.admin_actions` are not separate tables: the role is a column of `core.admin_users` (two roles, D-080 item 1) and the authoritative trail is `audit.audit_logs`.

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
owned_items 1─* owned_item_access_events / content_sessions
resale_capacity_lots 1─* reservations / consumptions / adjustments
```

---

## 17. Transaction boundaries

Each item below is **one** database transaction. Side effects go through the outbox.

| # | Use case | Locks / guards | Writes |
|---|---|---|---|
| T1 | Sign-up / login (§3) | `UNIQUE(phone_lookup_hash)` and case-insensitive `UNIQUE(username)`; a plain INSERT (no upsert): a race loses with a unique violation and gets `409` | **Built in P3:** the ticket is consumed, and users, auth identity, device, session, refresh token and audit rows are written in one transaction (`/v1/auth/register`, D-043). Consent is recorded separately (`/v1/consents`). **Added later in the same transaction:** behaviour_account (100 tenths = 10 points) in P8; referral + sequence_no (the referrer's code counter advanced under its row lock) **built in P7** (D-074) |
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
