# STrading — Master Specification (structured)

> **Source of truth:** `STrading.pdf` (89 pages, "Current Master Spec Revision — Manual Payment + Owned Things + Rights Provenance"). This file restructures that PDF. It does not add requirements. If this file and the PDF disagree, the PDF wins. Update this file as well if the PDF changes.
>
> `§n` refers to the PDF's section numbers. The PDF has no §47 or §65, and §21A is placed inside §21.
> Items marked **⚠ CONFLICT** or **❓ OPEN** are listed in [ASSUMPTIONS_AND_OPEN_QUESTIONS.md](ASSUMPTIONS_AND_OPEN_QUESTIONS.md). Proposed resolutions are in [DECISIONS.md](DECISIONS.md).

---

## 1. Precedence rule (§0A)

§0A "Current Product-Version Overrides" is authoritative for the current product version. It overrides older sections where they conflict. All other requirements stay in force unless §0A explicitly replaces them.

§0A covers four topics:
1. **Manual external payment.** There is no integrated gateway.
2. **Digital-content ownership.** Products are ORIGINAL or LICENSED_RESALE only.
3. **Owned Things.** The user gets an in-app library with no ordinary export.
4. **Behaviour / conduct system.** Every user starts with 10 points.

---

## 2. Product purpose and positioning (§0)

- This is a **secure Android digital marketplace** for buying and selling **legitimately licensable** digital products.
- **Categories:** Photos, Videos, Courses, eBooks/PDFs, Templates, Graphics, Music/Audio, 3D Assets, Software/digital assets, Other legally licensable digital products.
- **It is a marketplace, not an investment platform.** A purchase must never be presented as a guaranteed investment or a guaranteed profit.
- **Five value concepts must stay distinct.** Never merge them into one generic "money balance":
  1. Digital product / licence
  2. Purchase reward
  3. Referral commission/reward
  4. Seller earnings
  5. Internal resale-capacity calculation
- **Security directive (owner's emphasis):** security is the primary focus. No attacker should be able to read even a little data or change anything. Use a middle-tier backend, custom API gateway or E2EE "if needed". §45 and §46 state the realistic goal: the client can always be inspected, so the design must make reverse engineering useless rather than impossible (see DECISIONS D-004).

---

## 3. Non-negotiable architectural principles (§1, §91 final rules)

### 3.1 Evidence is not proof
The following are **never** authoritative proof:
- a UTR submitted by the buyer or the seller
- a screenshot submitted by the buyer or the seller
- a client-side `verified=true` value
- a client-side payment status

They are evidence inputs only. The backend decides whether a transaction is verified. The system must **not assume that a universal public UTR-verification API exists**.

A `TransactionVerificationService` abstraction (authorization-controlled) may use an approved bank, PSP or reconciliation source *when one is available*. Otherwise the order is routed to **manual/admin verification**. It is never falsely marked as paid.

### 3.2 The client is untrusted
The Flutter/Android client is **never the authority for**:
- payment success
- product ownership and licence ownership
- reward, referral commission and resale-price limits
- seller earnings, refunds and admin adjustments
- fraud decisions
- user identity uniqueness
- account log-out
- balance updates

The backend never trusts any of these values when they come from the client:
- price, reward or commission calculated by the client
- a "payment successful" flag
- a UTR or screenshot offered as proof
- a resale limit
- a UID
- a product-ownership claim

The UI only displays values returned by the backend.

### 3.3 Final non-negotiable rules (§91)
1. The Android client is not trusted.
2. The backend is authoritative for ownership, licences, rewards, capacity, behaviour, payment-verification state and admin actions.
3. A UTR or screenshot alone is never treated as unquestionable proof.
4. No product, licence, reward or capacity is finalized while payment verification is pending.
5. A user may sell only when the backend can establish a valid ORIGINAL or LICENSED_RESALE right.
6. Buying a file does not automatically grant resale rights.
7. Every licence transfer is historically preserved.
8. Every behaviour penalty, freeze, block and referral-accountability action is audited.
9. Owned Things gives protected in-app access, not ordinary file export.
10. The app stays secure even if the APK is reverse engineered. No secret or privileged authority belongs in the client.
11. No gateway or payment-provider integration is part of the current payment version.
12. Any future provider integration goes through the preserved provider abstractions and must not mix state machines.

---

## 4. Technology stack (§2)

| Concern | Specified |
|---|---|
| Primary cloud | Google Cloud |
| Frontend | Flutter ("or use the language which will be good"), Android first, responsive architecture |
| Authentication | Firebase Authentication / Google Identity Platform; **phone OTP** is the primary identity verification |
| Backend | Python, FastAPI, REST, stateless services where possible |
| Runtime | Google Cloud Run |
| Main DB | Cloud SQL for PostgreSQL |
| Files | Google Cloud Storage |
| Cache | Memorystore/Redis, only where useful |
| Async jobs | Cloud Tasks and/or Pub/Sub |
| Secrets | Google Secret Manager (KMS-backed key management for encryption keys, §3) |
| Encryption | TLS in transit; cloud-managed encryption at rest; application-level encryption for especially sensitive fields |
| Monitoring | Cloud Logging, Cloud Monitoring, Error Reporting, audit logs |
| Protection | Cloud Armor/WAF where applicable |
| Notifications | Firebase Cloud Messaging |
| Search | PostgreSQL full-text search + `pg_trgm` for V1; a dedicated search engine later if scale requires it |
| Device integrity | Play Integrity (§46) |

**Request path (§2):**
Flutter app → API client → HTTPS → Cloud Run/FastAPI → authentication verification → authorization → service layer → repository layer → Cloud SQL → outbox/event system → Cloud Tasks/Pub/Sub → workers (manual-payment verification, behaviour timers, notifications, media processing).

**Never allow the app to connect directly to Cloud SQL.** §61 also forbids UI → Firestore and UI → Cloud SQL for protected business data. A future payment-provider adapter is not part of the current implementation.

---

## 5. User identity (§3)

- Each registered user has **exactly one account tied to one verified phone number**.
- **Account fields:** internal UUID, public UID (e.g. `USR7F42K91Q`), username (e.g. `SudeepDev`), verified phone number, account status, created and updated timestamps.
- **Normal UI shows only the last 4 digits of the phone number.**
- **Phone uniqueness is enforced by the backend.** Do not rely on the UI or on Firebase Auth alone.
  - Normalize to **E.164** before processing.
  - Store:
    - the encrypted phone number, for authorized backend use
    - an **HMAC-SHA256 lookup hash**
    - a separate last-four field for the UI
  - Constraint: `UNIQUE(phone_lookup_hash)`.
  - Encryption and HMAC keys are never stored in the application. Use Secret Manager/KMS.
- **Registration and login flow:**
  1. Phone input → `POST /v1/auth/start` → OTP provider.
  2. The user enters the OTP → `POST /v1/auth/verify` → the backend verifies the OTP and checks `phone_lookup_hash`.
  3. An existing phone logs in to its account. A new phone creates **exactly one** account.
  4. The backend issues an application session/token and the app opens Home.
  5. A second account is never created for a registered phone.
- **Passwords (optional in V1).** Phone OTP is the preferred primary login and recovery method. If passwords are included:
  - store Argon2id hashes only, never plaintext
  - reset requires phone OTP
  - a password change requires recent authentication
  - rate-limit attempts
  - invalidate older sessions after sensitive changes where appropriate

  ✅ RESOLVED Q-010 (owner, 2026-09-26): consumer authentication is **OTP-only in V1**; no consumer passwords, and `/v1/auth/password/change` is not built in V1. Passwords may be added later as an additive feature (D-044).
- **Username (owner decision D-043, resolves Q-035):**
  - required at sign-up
  - unique, case-insensitive
  - 3–30 characters: ASCII letters, digits and underscore, starting with a letter
  - users cannot change it; an authorized admin or the Super Admin may rename it only through an audited administrative action
- **Sessions (D-005, D-042):** the backend owns sessions; access tokens are short-lived; refresh tokens rotate, have reuse detection and last 30 days. Device binding is not required in V1 (D-004 resolved by D-065; optional future hardening).

---

## 6. Authorization (§4, §36)

- Authentication answers "who is the user?" Authorization answers "what may the user do?" **Every endpoint performs authorization.**
- **Consumer/platform roles (§4):** CUSTOMER, SELLER, CREATOR, SUPPORT_AGENT, MODERATOR, ADMIN, SUPER_ADMIN. *(Owner, D-080 item 1: the staff roles are only SUPER_ADMIN and ADMIN.)*
- **Admin roles (§36):** Support Agent (support only), Moderator (content/report moderation), **Finance** (transactions/settlements), Admin (operational management), Super Admin (very restricted critical operations). ✅ RESOLVED C-008 (owner, 2026-09-26, D-031): consumers have capabilities (`can_buy`, `can_sell`, `can_create`) controlled by account state, terms acceptance and restrictions, with no role selection. Staff are separate identities. *Owner, D-080 item 1 (supersedes the five staff roles): two staff roles, SUPER_ADMIN (the only active role, controls everything) and ADMIN (for later delegation; no permission active now).*
- Never rely on a role sent by the client. Roles and permissions come from trusted server-side data. Use RBAC.
- Sensitive admin actions require additional authorization (step-up authentication). *Owner, D-080 item 2: no second-admin approval threshold.*

---

## 7. Digital product model (§5)

- **Product fields:** product_id, owner/creator_id, title, description, category, product type, original file, preview, file hash, content fingerprint, version, licence type, original price, status, moderation status, created_at, updated_at.
- **Product types:** PHOTO, VIDEO, COURSE, EBOOK, PDF, TEMPLATE, GRAPHIC, AUDIO, MUSIC, 3D_ASSET, SOFTWARE, OTHER.
- **Fingerprinting (§5, §6):**
  - Every uploaded file gets a **SHA-256** hash.
  - Where suitable, also compute a perceptual image hash, an audio fingerprint (where practical) and a video/frame fingerprint (where practical).
  - Uses: exact-duplicate detection, likely copied-content detection, version identification, provenance and forensic analysis, piracy/copyright investigation, repeated re-upload detection ("no problem with it").
  - **A fingerprint match is a risk signal, not a legal finding.**

---

## 8. Content ownership, licensing and provenance (§0A, §6)

- **Buying a file does not transfer its copyright.** The platform uses an explicit licence and rights-provenance system.
- **Authoritative origin types:** `ORIGINAL_CREATION`, `LICENSED_RESALE`, `PLATFORM_CREATED`. §0A names the seller-facing pair as ORIGINAL and LICENSED_RESALE. **`UNKNOWN` can never become a publishable or sellable state.**
- **ORIGINAL_CREATION.** The seller declares: *"I confirm that I created this content myself and own or control the rights necessary to sell and distribute it through this marketplace."* For higher-risk products the platform may request RAW/source files, project files, creation metadata, earlier unpublished versions or other authorship evidence.
- **LICENSED_RESALE.** The seller must hold a valid licence that explicitly permits resale, redistribution or transfer. These are **not sufficient by themselves**:
  - content downloaded from YouTube, Google Images or random websites
  - files from Telegram or another user's drive
  - software from an unofficial source
  - ebooks/PDFs from random websites
  - products bought under a personal-use-only licence
  - products copied from another marketplace without transferable rights
  - pirated content

  Such submissions are rejected, blocked or sent to rights review according to the moderation policy.
- **Provenance record (minimum fields):** product_id, creator_user_id, current_rights_holder, origin_type, creation_claim, source_license_id, parent_product_id (for licensed resale), original_file_hash, licence_type, resale_allowed, transfer_allowed, evidence_status, verification_status, created_at.
- **Rights declaration.** Every upload carries a **server-recorded** declaration, either (1) "I created this product and control the necessary rights" or (2) "I acquired a licence that explicitly permits resale/redistribution/transfer". For licensed resale, capture where available: original rights holder, source licence ID, licence type, resale permission, transferability, licence expiration and evidence.
- **External licence documents.** A user-uploaded licence PDF is **not** authoritative just because it says "resale allowed". It is evidence and goes through verification or manual review. The marketplace's authoritative resale entitlement exists only after the backend accepts the evidence and creates a platform rights record.
- **Platform licence (issued on an eligible purchase):** licence_id, product_id, product_version_id, grantor_user_id, grantee_user_id, original_order_id, licence type, permitted actions, resale permission, issue timestamp, status, product file hash, licence version, platform terms version. The licence is associated with the buyer's UID and username. It records rights granted under the marketplace terms and **does not imply copyright ownership**.
- **Licence-transfer chain (resale).** The old holder's licence becomes transferred/revoked as the licence defines, and a **new licence record** is issued to the new buyer. **Never rewrite a licence row.** Keep: previous holder, new holder, order ID, transaction ID, timestamp, product version, licence hash, status. The backend must be able to answer **"Why is this user allowed to resell this product?"** by walking the chain back to the original rights source.
- **Resale permission check.** All seven must pass:
  1. the user holds a valid licence/right
  2. the licence is active
  3. the licence explicitly allows resale/transfer
  4. the product is not suspended or frozen
  5. the account is not suspended
  6. resale-capacity rules are satisfied
  7. no blocking fraud or copyright case is active

  Only then may Sell create a resale listing.
- **Derivatives.** Materially altering a licensed product does not reuse its resale entitlement. Record explicit rights for (a) resale of the original asset, (b) derivative creation and (c) derivative resale, as the applicable licence permits.

---

## 9. Listings (§7, §8, §13, §28, §76)

- Every listing has `listing_type` = **ORIGINAL** or **RESALE**.
- **ORIGINAL.** The creator/rights-holder sets price, licence and product info. The PDF note says *"the price value can be set according to his previous product buys"*. ⚠ CONFLICT C-011: does capacity cap ORIGINAL listings? → **Resolved by the owner (D-049 item 1, D-051): yes, both listing types use the pooled capacity ceiling; zero eligible capacity means no sellable listing.**
- **RESALE.** The backend verifies a valid owned licence, that resale is allowed, that the licence is not revoked, that the product is not frozen, that the account is not suspended, and that capacity rules are satisfied.
- **Price rules (§8).** The seller chooses the price within platform rules. **Do not hard-code category caps** such as "photos < ₹500". Use:
  - a configured minimum price
  - a configured maximum listing price where applicable
  - category-specific rules if needed
  - fraud/anomaly detection, customer reports and admin review
- **Buy-screen price filters are discovery filters, not listing limits.** §8 lists ₹100–₹500, ₹500–₹1,999 and ₹2,000–₹10,000. §25 lists ₹2,000–₹30,000 (⚠ CONFLICT C-002 → **the owner kept the §8 bands exactly, top band ₹10,000; D-049 item 11**). The ranges must be remotely configurable (§39). **Hard listing limits (owner, D-049 item 12): ₹101 minimum, ₹10,000 maximum.**
- **Sell flow (§13, §28):**
  1. choose product type/category
  2. product name
  3. upload file
  4. description/metadata
  5. ownership/rights declaration
  6. licence/resale rights
  7. price — the backend returns "Maximum price you can set: ₹X" while the user types
  8. manual payment destination setup
  9. preview
  10. submit for moderation
  11. publish
- **Rights gate (§28).** Before a listing is created the backend confirms:
  - a valid ORIGINAL or LICENSED_RESALE right
  - the licence allows resale/transfer where required
  - the product is not frozen
  - the seller account is eligible
  - behaviour/account restrictions do not block listing
  - fraud/risk rules permit it
  - moderation requirements are met

  The client never decides seller eligibility.
- **Resale workflow (§76).** The checks run in this order: account → product/licence → resale permitted → product active → available capacity → price ≤ allowed maximum → fraud checks → moderation → create listing. If the price exceeds the maximum, return `PRICE_LIMIT_EXCEEDED` with the maximum allowed price.

---

## 10. Purchase reward (§9, §10, §78)

- **Default rule (the app's default):** `reward = purchase_price × reward_rate + fixed_reward`. The **maximum reward rate is 6.2%** and the **default fixed reward is ₹5**. §78 calls "6.2% + ₹5" "the actual commission in the app".
  - Worked example: ₹2,000 → ₹124 + ₹5 = **₹129**.
  - ⚠ CONFLICT C-001: other examples in the PDF use ₹125, ₹47 and ₹305, which do not match the formula.
- **Seller evidence reward:** the seller receives a **fixed ₹5 reward** each time they submit their UTR + screenshot after a buyer's payment (§9). The Home message box shows "+5 reward" *after the seller's UTR verification succeeds* (§24). See ❓ Q-003 on timing (submission vs verification).
- **Reward properties:** non-cash by default, non-withdrawable, non-transferable, platform-controlled, recorded in a **reward ledger**. *Owner (D-065 item 1, correcting D-064 item 5): rewards are never spent at checkout; the purchase reward, confirmed referral commission and the ₹5 successful-sale reward count toward the user's resale-listing capacity, shown only on the Sell/listing-price screen.*
- **Language.** The reward is never called an investment, guaranteed profit, interest or cash appreciation. UI wording is "Purchase Reward". Never write "Investment Return" or "₹2,129 cash balance".
- **Reward calculation is always server-side.** The client only displays what the API returns.
- **The product card shows the reward as `₹___ (6.2% + 5)`** (§25). The developer can change this from the backend.
- **Admin override (§10).**
  - The default maximum is 6.2% + ₹5. Admins can lower the rate (e.g. 3.2%).
  - "Admin (developer) should be allowed to exceed or decrease the global maximum value set through ordinary configuration." ⚠ CONFLICT C-004 vs "can lower".
  - Store: default rate, override rate, fixed component, reason, admin ID, start time, expiry time, target product/listing, target order if applicable. *Owner (D-065 item 2): one product or one listing only; no order or user-wide target in V1.*
  - Every override is auditable.

---

## 11. Value reports (§11)

- **Report categories:** unusually high price, misleading product, poor quality, stolen product, copyright issue, prohibited content, duplicate product, fraud, other.
- **A report does not imply illegality.** It creates a review case.
- **Admin/moderator actions:**
  1. dismiss
  2. warn seller
  3. request price correction
  4. lower future reward rate
  5. freeze listing
  6. suspend sale
  7. refund the affected transaction when justified
  8. issue an adjustment
  9. permanently remove the listing
- **Balances are never changed automatically because of a complaint.**

---

## 12. Resale capacity (§12, §54, §78, §79)

- The owner explicitly does **not** want a visible "asset balance". The backend keeps an internal **resale-capacity ledger**. The user sees capacity only while creating a sale listing, e.g. *"You can currently list this product up to ₹2,125."* or *"Maximum listing price available for this account: ₹2,129"*, with the rule explained.
- **Never display** "Wallet ₹…", "Asset ₹…", "Asset balance ₹…" or "Investment ₹…". Capacity is a marketplace pricing entitlement, not a bank balance.
- *Owner (D-065 item 1):* capacity = purchase value + purchase reward + **confirmed** referral commission + the ₹5 successful-sale reward, e.g. ₹2,000 + ₹129 + ₹20 + ₹5 = ₹2,154; shown only on the Sell/listing-price screen; never used at checkout.
- **Pooled capacity (owner-requested).**
  - Each eligible completed purchase creates a **capacity lot** (principal + reward).
  - Lots pool across products.
  - A resale consumes capacity from lots by **deterministic FIFO**.
  - The remainder can be used for another legitimate resale, provided the user holds a valid right to sell that product.
  - Example: LOT-001 = 700 + 47 = 747; LOT-002 = 2,000 + 129 = 2,129. An ₹800 sale consumes 747 from LOT-001 and 53 from LOT-002.
  - **Never delete lots. Never silently rewrite remaining capacity. Record consumption ledger entries.** Adjustments go in `resale_capacity_adjustments`.
- **Legal review gate.**
  - Pooled capacity is **the highest-risk business feature**. It sits behind `FEATURE_FLAG_POOLED_RESALE_CAPACITY`, which defaults to **FALSE in production** until legal counsel approves the exact model.
  - A safer alternative, **`ITEM_BOUND_RESALE_CAPACITY`**, must also be implemented: each resale-eligible product has its own purchase value + applicable reward ceiling.
  - **Do not silently choose between the models.** The rule must be explicit in configuration.
- **Tables (§54):**
  - `resale_capacity_lots` (lot_id, user_id, source_order_id, principal_value, reward_value, total_capacity, remaining_capacity, status, created_at)
  - `resale_capacity_consumptions` (id, user_id, sale_order_id, listing_id, lot_id, consumed_amount, created_at)
  - `resale_capacity_adjustments` (id, user_id, case_id, amount, reason, admin_id, created_at)
- **The admin panel shows each user's data separately** (§51, §53, §54 headings).
- **Admin capacity changes (§35).** An admin can raise or lower a user's "total value (balance) for selling items", e.g. after a wrong transaction or payment failure proven via customer care. This is done as an adjustment (§37).

---

## 13. Manual payment model (§0A, §13 step 8, §14–§18, §21, §28, §88)

### 13.1 Payment destinations
- The seller configures manual payment destinations. §0A says they "can be approved" (❓ Q-012: approval by whom, and how is a destination verified?). Types:
  - **Bank:** beneficiary name, bank account number, IFSC (plus the per-order payment amount and order ID)
  - **UPI:** UPI ID/VPA, optional UPI QR code (plus the per-order amount and order ID)
- Up to **5 destinations** per seller. **Only one approved destination/instruction is active for a given order.**
- If a destination is reported unavailable (the backend learns this when **2–3 buyers** give it as their cancellation reason; owner: 3 distinct buyers within 1 hour, D-062 item 3), the backend may stop new orders using it and route future orders to another verified destination according to policy.
- Sensitive bank data is encrypted and access-controlled. Unrelated seller payout destinations or unrelated orders are never exposed.
- **Instruction record fields (§88):** destination_id, seller_id, type (BANK/UPI/QR), beneficiary_name, account_number_encrypted, IFSC, UPI VPA, QR object reference, amount, order_id, status, created_at, expires_at, audit references.

### 13.2 Buying
- **The BUY tab shows:** product, price, purchase reward, licence, reviews and a report option. **Seller/payment information appears only once an active order exists.**
- **`POST /v1/orders` creates:** order_id, buyer_id, seller_id, listing_id, product_id, amount, currency, a **reward configuration snapshot**, a **selected seller payment-instruction snapshot**, and status `PAYMENT_PENDING / AWAITING_EVIDENCE`.
- **The backend chooses and freezes the exact payment instruction per order**, including the correct order ID and amount. **A pending order never silently changes its beneficiary.** A seller who later edits their details does not change running orders.
- **Order lock (§17, §56).**
  - Pressing BUY creates an order lock and removes the listing from the ordinary available-to-buy state for the lock period.
  - Other users see "Order locked" and cannot take the lock. Refreshing loads the correct current state.
  - **The lock expires safely if the order is abandoned.** After cancellation or expiry the product may become available again, according to the state machine.
- **Cancellation limit.** A user cannot cancel a running order **more than 4 times within one hour**, whatever the stated reason.
- **The app shows the payment instruction:**
  - bank route: amount, beneficiary name, account number, IFSC, order ID
  - UPI route: amount, VPA, QR where configured, order ID

  Copy actions are provided. The buyer pays externally with their own banking/UPI app.
- **Buyer evidence:** UTR/transaction reference + payment screenshot.
- **Seller evidence:** UTR + screenshot/confirmation.
- **Seller-facing active order view:** order ID, amount, selected destination, current evidence status, buyer evidence status, seller evidence status. One order never has multiple ambiguous active instructions.

### 13.3 Verification (§15, §16)
- **Flow:**
  1. Buyer creates the order; the backend freezes the instruction.
  2. Buyer pays externally.
  3. Buyer evidence is submitted, then seller evidence.
  4. `TransactionVerificationService` runs, using an authoritative reconciliation source if one is available.
  5. If verified: `PAYMENT_VERIFIED` and the purchase is finalized. If not: `PENDING / UNDER_REVIEW`.
- **The product is never released because:**
  - the buyer says "I paid"
  - the buyer or seller typed a UTR
  - either party uploaded a screenshot
  - the client returned a success flag
- **Without an authoritative automated source:** PENDING → UNDER_REVIEW → admin/support verification → VERIFIED or REJECTED. *Owner: automatic evidence matching first (D-060). A mismatch is held, with no automatic review, until a party asks for help or staff open it on request (D-068). The one exception is an amount-only mismatch (matching UTRs and evidence, but the paid amount differs from the order amount): an admin review case opens automatically, with no money, capacity or completion change (D-078 item 3), and the seller-side settlement is frozen at once; an overpayment is resolved by SUPER_ADMIN, and an underpayment fails until the buyer's remaining payment is evidenced and verified (D-080 items 6 and 7). SUPER_ADMIN decides review cases (D-080 item 1).* The admin may request stronger evidence through in-app messages/support: a detailed video of the transaction history, a screenshot, the UTR, the amount, the order ID or other lawful evidence.
- **`TransactionVerificationService` interface:**
  - `submit_buyer_evidence(order_id, utr, screenshot)`
  - `submit_seller_evidence(order_id, utr, screenshot)`
  - `verify_transaction(order_id)`
  - `get_verification_status(order_id)`
  - `request_additional_evidence(order_id)`

  Adapters are used only when they are legally and technically available: an authorized bank/PSP/reconciliation API, an authorized merchant/account-statement interface, or an internal verified settlement source. **Never scrape consumer banking apps or bypass authentication.**
- **Evidence security, for every package:**
  1. authenticate the submitter
  2. validate file type and size
  3. scan the file
  4. store it privately
  5. hash it
  6. bind it to the order ID and user ID
  7. record the timestamp
  8. record the verification state
  9. forbid replacement without version history
  10. audit every admin decision

  Fraud and verification internals are never exposed to ordinary users.
- **Evidence submission records (§17)** (`payment_attempts` / `payment_evidence_submissions`): attempt_id, order_id, submitted_by_user_id, role_at_submission (BUYER/SELLER), payment_route (BANK/UPI/QR), amount_claimed, utr_reference, evidence_file_id, status, failure_code, failure_reason, created_at, verified_at.

### 13.4 Successful verification → one atomic transaction (§15, §56)
```
BEGIN
  lock order; verify not already finalized; verify evidence status; verify verification result;
  verify buyer/seller/account status
  mark order VERIFIED / COMPLETED
  create authoritative payment-evidence record
  create licence            (resale: transfer licence + new licence record)
  create owned_item
  create reward ledger entry
  create resale capacity lot (if applicable)
  consume seller resale capacity (resale sale, §77)
  create referral commission (if eligible)
  create seller entitlement/settlement record
  create behaviour/audit events
  create outbox events (notifications, certificate generation, push)
COMMIT
```
All authoritative changes are **transactional and idempotent**.

**For an unverified order, never create:** the final licence, the final reward, final resale capacity, or completed seller proceeds.

### 13.5 Wrong buyer UTR / failed transaction (§18)
- Do not release the product, issue the licence, or finalize reward or capacity.
- Keep the order pending or rejected according to the verification result.
- Freeze the seller entitlement where the case requires it.
- Create a fraud/behaviour review event.
- Allow admin/support to request stronger evidence.

### 13.6 Seller settlement (§18, §88)
- There is no automatic gateway settlement. The system keeps a **seller entitlement/settlement ledger**.
- ⚠ CONFLICT C-015: §15 and §56 create the settlement record after verification, but §0A, §17 and §18 freeze it or give it states *before* verification. See D-036.
- **States:** PENDING_BUYER_EVIDENCE, PENDING_SELLER_EVIDENCE, VERIFYING, VERIFIED, REJECTED, UNDER_REVIEW, FROZEN, COMPLETED, REVERSED.
- **Fields:** settlement/entitlement ID, order ID, seller ID, gross entitlement, platform fee, system/payment deductions, net entitlement, status, proof/evidence references, refund/reversal references, timestamps.
- **Terminology.** Ordinary deductions are called **"System/Payment Charge"**. The word **"Chargeback" is reserved for an actual payment dispute.**
- Any seller-side "balance for selling items" is a server-derived ledger value, never an unaudited mutable wallet.

### 13.7 Payment provider / payout / billing abstractions (§87, §88, §90)
- **Future `PaymentProvider` methods:** `create_payment_session`, `create_upi_intent`, `create_dynamic_qr`, `verify_payment`, `get_payment_status`, `verify_webhook`, `refund_payment`, `create_settlement`.
  - The whole integration sits behind **`FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER = FALSE`**.
  - Gateway and manual flows must never be mixed for the same order.
  - Business logic depends on the interface, never on a provider SDK.
- **Future `PayoutProvider` methods:** `onboard_seller`, `get_seller_status`, `verify_destination`, `create_or_update_payout_account`, `initiate_settlement`, `execute_settlement_split`, `get_settlement_status`. The current version calls no payout API.
- **`BillingRouter`** modes: `PLAY_BILLING`, `INDIA_ALTERNATIVE_BILLING`, `WEB/CUSTOM_FLOW` (only where explicitly permitted). The active mode must follow current Google Play rules for digital goods. **Do not embed a UPI page and assume it is acceptable.** Review store rules before enabling the manual model on any store (❓ Q-001).
- **Webhooks (§16).** The current version has no provider webhook. The transaction-evidence verification pipeline replaces it.

---

## 14. Behaviour / conduct system (§0A, §17, §18, §21A)

- **Every user starts with 10 behaviour points.** Points are a server-controlled conduct score, not money. Every event is auditable.
- **Seller evidence timeouts** (server-generated, idempotent):

  | Overdue | Action |
  |---|---|
  | 12 h | freeze the associated seller entitlement/settlement; **−2**; audit/behaviour event; notify via in-app message box |
  | 48 h | **−2** more |
  | every further 24 h unresolved | **−2** more |

  ✅ Q-005 resolved (owner, D-056): the 12 h clock starts when the buyer's evidence is accepted; the order lock (and buyer evidence deadline) is 29 minutes, the owner's value.
- **Each deduction stores:** behaviour_event_id, user_id, order_id, rule_code, points_before, points_change, points_after, timestamp, evidence/case reference, system/admin actor.
- **Intervention threshold.** At **4 points or below**, create an `ADMIN_INTERVENTION` case. The admin may warn, freeze specific transactions, freeze account activity, block the account, or permanently restrict/freeze it where policy permits. The decision and reason are audited. *Owner, D-076: no permanent restriction exists; at the 4.0 floor the account is restricted automatically and reversibly, and SUPER_ADMIN reviews and restores (D-080 item 1).*
- **Buyer false-UTR rule.**
  - After **3 incidents** of a wrong or fake UTR submitted without a genuine transaction, where the buyer cannot provide verified proof, create a penalty case.
  - The penalty amount/range comes from **versioned policy config** and may be linked to the attempted product amount. Alternatively the admin may **block the account, and can unblock later**. ✅ *Owner (Q-054, D-076 item 4): no formula or policy; the third qualifying incident opens a penalty case and the admin enters the exact amount.*
  - Historical financial records are never silently debited; create an auditable penalty/adjustment entry.
  - Keep a distinct incident history and **never erase it**, even if the account is later reactivated.
- **Recovery.** Getting points back needs **admin intervention to bring the user up to 4** (to unfreeze). After that, points rise toward 10 by **+0.1 per successful buy** and **+0.1 per successful seller UTR submission**. ❓ Q-006 / Q-007.
- **Referral accountability (§0A, §21A):**
  - If **≥10 distinct direct referrals** of a user receive a qualifying BLOCKED or FROZEN status event, **in any order** (not the first ten chronologically), create a referrer-accountability / admin freeze case. Both the **referral link and the referrer** are blocked through the admin.
  - **Also a red flag:** "train-row wise **3** referred users got banned" (§0A). **Also:** "the first **4** referred people #1–#4 blocked → the same condition as 10 applies; admin controls from there" (§21A). ✅ C-007 resolved by the owner (D-076 item 1): 10 distinct, or #1–#4 all restricted or frozen (the "3" wording is superseded); either opens a case and freezes the referrer and the link automatically, reversibly; the admin decides.
  - Every referral is recorded with its **sequence** (who was referred after whom from a single referrer).
  - **Store:** referrer_user_id, affected_referral_user_id, referral relationship, qualifying status event, threshold count at the time, case_id, admin decision, timestamp.
  - Restoring a referred account never deletes historical behaviour events.
- **Mandatory terms.** All these rules are presented as **terms the user must read and accept** before using the relevant functionality (consent records, §51).

---

## 15. Referral system and commission (§19–§22)

- **One level only.** A refers B, so B is A's "Level A".
  - A earns **0.5%** of B's eligible transactions.
  - A may *see* Level B (people referred by B) but earns **nothing from Level B or Level C**. There are no multi-level payouts and **no recursive payout logic**.
- **Attribution.** Established once and then **immutable** (e.g. code `REF-A7H3`; the backend records referrer_user_id = A, referred_user_id = B, level = 1). There is exactly one referrer per user and **no self-referral**. All referrals and their order are recorded.
- *Owner (D-069):* there is no manual referral-code field. Attribution comes only from a referrer's app/deep link and is recorded after the user explicitly confirms it, at account creation. Level B shows masked usernames and non-sensitive information only: never phone numbers, amounts or Level-B commission.
- **Eligible transaction (V1)** = a successful purchase completed by the referred user.
  - **Excluded:** refunds, chargebacks, cancelled orders, reward-credit usage (where applicable), internal transfers, admin adjustments, seller payouts, referral commissions, fraudulent transactions.
  - Example: B buys ₹2,000, so A gets ₹10.
  - No commission for registration alone. No commission for fake or circular transactions.
- **Commission record:** commission_id, referrer_user_id, referred_user_id, source_order_id, gross_transaction_value, commission_rate, commission_amount, status, created_at, reversal_id. It points to the originating transaction and is kept separate from purchase rewards.
- **Statuses:** PENDING → CONFIRMED (once the transaction is sufficiently settled and not reversed) → REVERSED (on refund or chargeback); also CANCELLED. *Owner, D-080 item 5: exactly 0.5 %, credited immediately when the purchase completes (no waiting period); a refund may reverse it with its capacity credit.* **Old commission records are never mutated. Reversal entries are created instead.**
- **Redemption (§22).**
  - V1 keeps commission separate from cash settlement unless counsel approves withdrawal. It is non-transferable, platform-controlled and never presented as an investment or guaranteed profit.
  - It is "separate from purchase reward but will be added with the selling value". ❓ Q-008.
  - "**No cash withdrawal will be added later.**" ❓ Q-009 (wording).

---

## 16. App navigation and screens (§23–§31, §62, §63, §80)

The detailed screen spec is in [UI_SPEC.md](UI_SPEC.md). Requirements:

- **Bottom navigation (5 tabs):** HOME, BUY, SELL, TEAM, MY.
- **HOME:**
  - Header: username, UID, small phone suffix.
  - Main card: "Total Purchase Rewards" (informational, not cash).
  - Sections:
    - **Bought:** product, price, date, licence, resale eligibility
    - **Sold:** product, sale price, date, settlement status
    - **Listed for Sale:** product, asking price, status. *(PDF §24 also lists the remaining listing limit "if applicable"; by owner decisions D-065 item 1 and D-084, remaining selling capacity is never shown on Home, only on the Sell price step and in the Balance Record.)*
  - Never shows pooled capacity as an "asset balance".
  - **Top-right message box**: receives every app update, buy/sell completion messages, and the seller's "+5 reward" after successful UTR verification.
- **BUY:**
  - Search bar: "Search photos, videos, courses..."
  - Filters: category, price range, licence type, rating, newest, popular, resale permitted.
  - **The three price-range filters are separated at the top.** "Anyone can search only with these 3 price ranges."
  - Card: preview, title, creator, price, purchase reward `₹___ (6.2%+5)`, licence indicator, Buy button (e.g. "Premium Course ₹5,000, Purchase Reward ₹305 / configured reward, Licence: Transferable, [BUY]").
  - §42 adds: **no seller username or display name on the listing page; products appear randomly after each refresh; people can't type product names or usernames.** ⚠ CONFLICT C-006 with search/creator display → **resolved by the owner (D-049 item 3): a listing discovery endpoint with the price bands and price sorting instead of the random order; no free-text search in P5; no seller name on cards; no creator information on the detail page in P5** (D-052).
- **Search/discovery (§27):**
  - V1 uses PostgreSQL `tsvector` + `pg_trgm`, with indexes on category, price, status, licence and created_at.
  - Search fields: title, description, category, tags. **Never search unpublished, rejected or frozen content.**
  - Ranking order: (1) relevance, (2) product status, (3) quality/review signals, (4) freshness, (5) configurable marketplace ranking.
  - **Never manipulate ranking to promise users profit.**
  - How this interacts with §42's random feed was C-006; the owner kept the technology but left free-text search out of P5 (D-049 item 3, D-020).
- **PRODUCT DETAIL:**
  - Shows preview, title, creator, type, description, file info, price, licence type, resale rights, purchase reward, creator info, reviews, licence details and version info.
  - Buttons: BUY NOW, REPORT.
  - **Mandatory disclaimer:** *"Purchase reward is a promotional platform credit. It is not an investment and does not guarantee financial return."*
- **SELL:** the flow in §9. The seller can review and copy the payment details shown for an active order.
- **TEAM:**
  - Referral code with copy and share-link actions.
  - Cards: total direct referrals, Level A transactions, **commission earned (daily + total)**.
  - Level A list: user, eligible transactions, commission. Level B list: display only, "₹0 from Level B".
  - Referral dashboard: total referrals, active direct referrals, eligible volume, commission earned, pending, reversed.
- **MY:**
  - Header: username, UID, phone suffix.
  - **Total Reward Earned Today** = Purchase Rewards + Confirmed Referral Commission.
  - **Behaviour Points** `current / 10`; tapping shows the history and rules.
  - Total Earned, with the same conceptual separation. Never labelled "cash earned" unless it is actually withdrawable.
  - Sections: **Owned Things**, **Customer Care** (icon at the bottom; the super admin resolves issues from the admin panel), Balance History, Purchases, Sales, Reward History, Commission History, Security, Privacy, Account Settings, Log Out, Terms, Privacy Policy.
- **BALANCE HISTORY (§31):**
  - Filters: ALL, BUY, REWARD, SELL, COMMISSION.
  - Each event: transaction ID, date, description, amount, status.
  - Never one combined fake wallet balance.
  - *Owner decision D-084 (2026-10-04), overriding the last point for this view:* the **Balance Record** has Income (All, Buy, Reward, Commission, System) and Expense (All, Sell, System) tabs and shows the **remaining selling capacity** after each recorded event (never a wallet or cash; private overrides excluded; hidden while pooled capacity is not legally enabled).
- **UI states (§62):**
  - Every async screen has INITIAL, LOADING, SUCCESS, EMPTY, ERROR and RETRY.
  - Manual-payment states: ORDER_LOCKED, PAYMENT_INSTRUCTION_SHOWN, AWAITING_BUYER_EVIDENCE, AWAITING_SELLER_EVIDENCE, VERIFYING, UNDER_REVIEW, VERIFIED, REJECTED, FROZEN, EXPIRED, CANCELLED, COMPLETED.
  - **Never show "Payment Successful" because of a claim, a typed UTR, an uploaded screenshot or client state.** Always refresh from the backend.
  - After submission show: "Payment evidence submitted. Verification pending." Mark access, licence, reward and capacity as pending.
- **Payment return messages (§63):**
  - "Verifying payment..."
  - "Payment verification pending."
  - "Payment could not be verified."
  - If additional evidence is needed, open an in-app message/support case.

---

## 17. Owned Things (§0A, §30, §45)

- **Owned Things** is a section in the MY tab: an authenticated in-app library of products that were successfully purchased and whose platform licence is **active**.
- **Server-side authoritative metadata:** owned_item_id, user_id, product_id, product_version_id, order_id, licence_id, access status, content version/hash, last authorization check, created_at, revoked_at.
- **No permanent per-user server-side content copy.** Source files remain in private object storage. The Android app may keep an **encrypted app-private cache** for in-app viewing or playing.
- **Supported in-app viewing:** photos, PDFs, eBooks, videos, audio and other supported formats, all in an in-app viewer/player.
- **No ordinary** Download-to-Downloads, Save As, Share file, Send to another app, or Open with external file manager. **Raw GCS URLs are never exposed.**
- **Protections:**
  - app-private storage
  - on-device encryption at rest
  - Android Keystore-backed keys
  - short-lived authorization
  - watermarking where practical (user/licence/order identifiers)
  - in-app rendering
  - for video/audio: authenticated streaming or protected local playback
  - for PDFs/eBooks: a protected in-app viewer
- **Honest limit.** Absolute extraction prevention is impossible. The goal is to block ordinary export and make extraction substantially harder.
- **Delivery authorization (§45).** The backend checks the authenticated user, product ownership/licence, order status, licence status, account status, content status and revocation/freeze status. It then issues a **short-lived authorized content session** for the protected renderer.
- **Offline:**
  - Owned Things stays visible.
  - Marketplace/discovery sections do not load and new content is unavailable.
  - By default, **opening content requires an online authorization check**.
  - Any offline-viewing mode must be a separately configured policy and must never appear silently.
- **Revocation.** On licence revocation, order reversal or an access-affecting suspension, the backend marks the owned item and the next sync updates local state. The app stops viewing according to policy. **Local cache is never proof of ownership.**

---

## 18. Customer support, reports, moderation and reviews (§32–§34, §74, §75)

- **Support tickets:**
  - Fields: ticket_id, user_id, category, priority, status, created_at, updated_at.
  - Categories: Payment, Purchase, Sale, Reward, Commission, Licence, Copyright, Fraud, Account, Other.
  - Each ticket has a message thread. Admin/support replies notify the user in-app and via push (⚠ CONFLICT C-010 with §80).
  - "Every admin response is recorded. And that record can also be changed by the admin." ⚠ CONFLICT C-005 with append-only audit.
- **Copyright reports (§33):**
  - Every public product has REPORT PRODUCT.
  - Categories: copyright infringement, stolen content, unauthorized resale, fake ownership, piracy, illegal content, other.
  - Fields: report_id, product_id, reporter_id, reason, evidence, status, created_at.
  - Statuses: OPEN, UNDER_REVIEW, ACTION_REQUIRED, RESOLVED, REJECTED.
  - Actions: hide or freeze the listing, remove the product, request ownership proof, revoke the affected licence where contractually/legally appropriate, refund the affected customer, suspend the seller.
- **Prohibited content (§34):** CSAM, non-consensual sexual content, illegal sexual material, exploitative material, fraud content, malware, stolen credentials, illegal goods/services, content violating applicable law, and obvious copyright theft. The Google Play build must not be built around pornography or sexually gratifying content. Moderation includes pre-publication checks, user reporting, admin moderation and rapid takedown.
- **Reviews (§74):**
  - Only users with a successfully completed purchase may review.
  - Prevent seller self-reviews, repeated reviews, manipulation and farming.
  - Admins can moderate but **must not delete legitimate negative reviews**.
- **Price anomaly system (§75):**
  - Never claim to know a "true value". Detect statistical anomalies: a price far outside the category distribution, rapid price jumps, repeated circular purchases, suspicious creator accounts.
  - **Unusual sales velocity is acceptable per the owner.**
  - Flags LOW, MEDIUM and HIGH go to admin review; severe cases get human review.

---

## 19. Anti-fraud (§40–§43)

- **Detect:**
  - self-purchase
  - two accounts repeatedly trading, and circular trading (A↔B repeats, A→B→C→A)
  - referral farming
  - multiple accounts sharing a payout destination
  - suspicious device/account clusters
  - abnormal prices and repeated instant resales
  - fake reviews and stolen content
  - chargeback abuse and payment reversal
  - account-takeover signals
  - unusual transaction velocity
  - suspicious reward or commission accumulation
- **Pipeline:** risk signal → risk score/classification → automatic low-risk protection → manual investigation for serious cases. **Never punish a user automatically because a single heuristic fired.**
- **Self-trade.** Do not rely only on `seller_id == buyer_id`. Use phone relationships, payout destination, device signals, session history, IP/network signals, account-creation patterns and the transaction graph.
- **Referral farming.** Signals: rapid referral sign-ups, shared phone/device, shared payout destination, identical behaviour, circular purchasing, repeated refunds after rewards, graph clusters. Actions: delay reward confirmation, review/reverse/freeze commission, request identity verification, suspend accounts if fraud is confirmed.
- **Reward and commission mechanisms must not incentivize artificial trading.**
- **Fraud logic is never exposed to users.**

---

## 20. Admin (§35–§39)

- **The admin portal is a separate protected web application,** usable on PC and phone. It is **never hidden routes in the consumer app** (§61).
- **Modules:** Dashboard, Users, Sellers, Products, Orders, Payments, Settlements, Rewards, Referral commissions, Licences, Resales, Reports, Copyright, Fraud, Support, Reviews, Notifications, Remote Configuration, Feature Flags, Audit Logs, System Health. Also Behaviour, Referral-accountability, Owned-items and Payment-evidence/verification (from the §59 admin API list).
- **Capacity changes.** An admin can raise or lower any user's "total value (balance) for selling items" when valid proof is presented through customer care.
- **Admin accounts:**
  - separate admin accounts, **MFA**, RBAC, session timeout, audit logs, strong authentication
  - **never one shared admin account**
- **Admin recruitment (owner requirement):**
  - Admins are **recruited by the Super Admin**. An admin can open the backend only after the Super Admin verifies the admin's UID and password.
  - On **first opening the panel**, the Super Admin sets their own ID and password with **Gmail + phone-number two-step verification**. The Super Admin must be able to recover a forgotten username or password.
  - The Super Admin controls all Admins.

  (Secure bootstrap design: DECISIONS D-011. Owner decision D-082: two trusted Gmail accounts through Google OIDC, Firebase phone OTP, an authenticator app; recovery with phone and both Gmail accounts after 24 hours. D-083: invitations with zero ADMIN permissions; a separate Android Super Admin app.)
- **Adjustments (§37).**
  - "Only the **super admin** can directly execute `UPDATE users SET balance = …`" and "can manually overwrite financial/reward values". ⚠ CONFLICT C-003 with §52/§67.
  - Ordinary admins create **immutable adjustment transactions**. Example: `RESALE_CAPACITY_ADJUSTMENT +₹500, reason "Verified pricing dispute CASE-8832", ADMIN7, timestamp`.
  - Every adjustment has: case/ticket ID, reason, old derived state, adjustment value, new derived state, admin actor, timestamp, approval where required.
  - **High-value adjustments require second-admin approval.** *Owner, D-080 item 2: removed; SUPER_ADMIN acts directly.*
- **Pricing dispute (§38).** Example: listed at ₹500, charged ₹2,500, case opened. The backend can:
  1. freeze a pending settlement
  2. investigate
  3. determine the problem
  4. refund the buyer "in terms of total balance" (❓ Q-014)
  5. reverse the reward
  6. reverse the commission
  7. adjust the seller settlement
  8. revoke the licence if necessary
  9. make a justified capacity adjustment
  10. close the case

  **Every correction is an adjustment or reversal. History is never altered.**
- **Remote UI control (§39).**
  - Controlled configuration only, never arbitrary code edits.
  - Configurable: banners, home section order, feature visibility, maintenance mode, promotional text, category visibility, **reward rate, fixed reward, referral rate, price filter ranges**, support contact info, announcements.
  - Security-critical behaviour cannot be changed by unrestricted UI text config.
  - Each change records actor, old value, new value, timestamp and reason.

---

## 21. File security, media processing and storage (§44, §72, §73)

- **Upload pipeline:**
  1. client upload via a **signed upload URL** into a **private quarantine bucket**
  2. metadata validation, MIME/type validation, size validation
  3. hashing, then malware scan
  4. content processing in an **isolated worker**
  5. moderation → approved
  6. move/copy to private production storage

  Raw uploads are never public.
- **Buckets/prefixes:** `uploads-quarantine`, `uploads-approved`, `product-previews`, `product-files`, `generated-certificates`, backup/archives. **Every product file is private. No public-read product bucket. Use signed URLs.**
- **Never execute uploaded code.** For software/archives: deep scan, controlled extraction, **zip-bomb and path-traversal prevention**, prohibited executable types where policy requires, and a carefully defined allow-list.

---

## 22. Security requirements (§46, §48–§50, §66, §68–§71, §81, §82)

The full model is in [SECURITY_MODEL.md](SECURITY_MODEL.md).

- **APK (§46).** Assume the APK will be inspected.
  - **Never embed:** DB passwords, payment secrets, private signing keys, Firebase Admin credentials, GCP service-account JSON, encryption master keys, webhook secrets or privileged admin tokens.
  - **Use:** R8 obfuscation, resource shrinking, release builds without debug symbols, secure API authentication, **Play Integrity**, Android Keystore, short-lived tokens, backend authorization and server-side calculation.
- **Sessions (§48).**
  - Short-lived access tokens and securely stored refresh tokens (Keystore, never plaintext).
  - Logout, session revocation, a session list, and suspicious-session invalidation.
  - **Step-up authentication** for: changing payout details, changing phone, changing password, large-value listings, large payouts and account recovery.
- **APIs (§49).**
  - HTTPS only, authentication, authorization, input and output validation, rate limiting, request-size limits, logging, error handling, no stack traces to the client.
  - Pydantic models; parameterized SQL/ORM.
  - Prevent SQLi, XSS (admin web), SSRF, path traversal, file-upload attacks, IDOR, mass assignment, replay and race conditions.
- **IDOR (§50).** Every object access checks ownership or admin authority: licences, orders, downloads, tickets, seller payout data, commission records, reward records.
- **Privacy (§66).**
  - Minimize data. Do not collect contacts, location, microphone, camera, SMS or call logs unless a feature genuinely needs them.
  - OTP must not need sensitive permissions.
  - Privacy by design; encrypt and access-control sensitive data.
- **Logs (§68).**
  - Keep application, security, payment and audit logs and fraud events separate.
  - **Never log** OTPs, passwords, secret keys, access tokens, card data or private credentials. Mask sensitive fields.
- **Database (§69):**
  - private networking, no public DB access
  - least-privilege users with separate app/admin/migration credentials
  - encrypted backups, PITR, connection pooling, a migration system
  - production/staging separation
  - never put DB credentials in the client
- **IAM (§70).** Separate least-privilege service accounts:
  - API: DB + specific buckets
  - Media processor: read quarantine, write processed files only
  - Notification worker: notifications only
  - Admin backend: only its own functions
- **Secrets (§71).**
  - All secrets live in Secret Manager, e.g. PAYMENT_PROVIDER_SECRET, WEBHOOK_SECRET, DATABASE_CREDENTIAL, OTP_PROVIDER_SECRET, ENCRYPTION_CONFIGURATION, THIRD_PARTY_KEYS.
  - Never in Git, the client, public config or a committed `.env`.
  - Local development may use environment configuration.
- **Testing (§81):**
  - Backend: unit, integration, authorization, payment, transaction-verification, webhook (future), concurrency, race-condition, idempotency, fraud-rule and migration tests.
  - Mobile: release-build, certificate/network, tamper, Play Integrity, secure-storage and deep-link tests.
  - Security: dependency scanning, SAST, DAST, API fuzzing, file-upload, authentication, IDOR, privilege-escalation and rate-limit testing.
  - **A professional penetration test is required before handling real money at meaningful scale.**
- **Threat model (§82).** 28 threats; see SECURITY_MODEL.md. For each threat define prevention → detection → response → audit trail.

---

## 23. Data, money and consistency rules (§51–§58)

- **Never keep a single mutable `users.balance`,** and never write `balance = balance + 125`. **Immutable ledgers are the source of truth.** Balances are derived, or kept as ledger-backed materialized views/caches.
- **Reward ledger (§53):** id, user_id, source_type, source_id, entry_type, amount_minor, currency, description, status, created_at, reversal_of. **Reward unit semantics must be explicit.** Owner decision: **1 reward point = ₹1**, stored exactly in paise and shown with two decimals (DECISIONS D-040), with the conversion kept in configuration.
- **Money (§55).** Integer minor units (paise; BIGINT, or NUMERIC where business rules need decimals). **No floating point.** Paise are never shown in the UI. Reward rounding must be explicit, e.g. round-half-up to the nearest paise/credit unit, and documented (D-007). → **The owner chose round down to the paisa for every rate calculation (D-053): ₹2,129 × 6.2% + ₹5 = ₹136.99.**
- **Transactions (§56).** Payment finalization happens in one DB transaction (see §13.4 of this file).
- **Idempotency (§57).** Required on at least:
  - `POST /orders`, `/orders/{id}/buyer-payment-evidence`, `/orders/{id}/seller-payment-evidence`
  - `/transaction-verification/{order_id}/run`
  - `/refunds`, `/resale`
  - `/admin/adjustments`, `/admin/penalties`

  Use the `Idempotency-Key` header and store key + request fingerprint + response. Repeated requests must never duplicate orders, payments, rewards, licences, commissions or settlements.
- **Outbox (§58).** The DB transaction writes `outbox_events`, and a worker calls the external service (notification, push, certificate generation). A transaction never depends on a network call to finish.
- **Tables:** §51 gives two lists, "additional tables for the current payment/content model" and "suggested main tables". Both are mapped in DATABASE_MODEL.md.
- **Policy versioning (§89).**
  - Legal assumptions are configuration, never hard-coded truth.
  - Policies: reward, refund, System Chargeback, price, prohibited products, seller requirements, licence terms version, commission terms, data retention, account deletion, marketplace fee, supported jurisdictions, manual payment/evidence, UTR verification, behaviour points, buyer evidence/penalty, seller evidence timeout, referral accountability, content provenance, owned-content/device access.
  - **Store the policy version with each transaction** (e.g. purchase `policy_version=v1.4`, licence `licence_terms_version=2.1`, reward `reward_policy_version=1.3`).

---

## 24. API (§57, §59, §60)

The full contract is in [API_CONTRACT.md](API_CONTRACT.md).

**Response envelope:**
- success: `{ "success": true, "data": {...}, "request_id": "REQ-123" }`
- error: `{ "success": false, "error": { "code": "PAYMENT_PENDING", "message": "..." }, "request_id": "REQ-123" }`

**Never expose** SQL errors, stack traces, secrets, provider credentials, fraud-engine details or internal admin notes.

---

## 25. Client architecture (§61)

Suggested Flutter structure:
- `lib/core/{config,networking,security,errors,storage,routing,theme}`
- `lib/features/{auth,home,marketplace,product,checkout,sell,licences,rewards,team,support,profile,notifications}`

The app flow is UI → Controller/ViewModel → Repository → API client → HTTPS → Backend. The admin is a separate web frontend. The PDF allows "the preferred language architecture you think good, seeing the sample examples in screenshot". The screenshots are **not included in the PDF**; Q-015 is resolved by D-088: the approved "Cyprus Clay" design is in `docs/design/`, and the owner's reference screenshots remain inspiration only.

---

## 26. Refunds (§64)

- Refunds are **admin-controlled**.
- **Flow:**
  1. verified order
  2. refund request or verified dispute
  3. admin investigation
  4. refund instruction per policy
  5. refund evidence recorded
  6. reverse the reward
  7. reverse the referral commission
  8. revoke or adjust the licence
  9. adjust capacity
  10. adjust the seller entitlement/ledger
  11. notify users
- **The client never issues or authorizes a refund.** Future provider refunds go through the adapter.

---

## 27. Notifications (§24, §32, §80)

- **Use FCM.** Sensitive transaction details are never put in notification text unless necessary.

| Event | Channel per PDF |
|---|---|
| Payment verified | push (+ inbox) |
| Payment evidence submitted | push (+ inbox) |
| Payment pending / verification pending | **in-app message box only** |
| Additional payment evidence required | message/support box |
| Seller payment evidence overdue | message/support box |
| Behaviour points changed | message/support box |
| Payment failed | push (+ inbox) |
| Product listed | in-app message box only |
| Product sold | push (+ inbox) |
| Report received / resolved | in-app message box only (report section) |
| Support reply | in-app message box only; opens the prior chat thread (⚠ C-010: §32 says in-app + push) |
| Listing approved / rejected | in-app message box only |
| Account security alert | in-app message box only |
| Seller +₹5 reward after UTR verification | Home message box |

---

## 28. Audit (§67)

- **Append-only.** Audit records are never silently edited or deleted. Corrections create new events.
- **Audited behaviour/payment events:**
  - evidence submitted; verification requested, failed or manually overridden
  - seller 12h/48h/24h deductions
  - buyer false-UTR incident and buyer penalty
  - user freeze and user block
  - referral-accountability threshold reached and referrer freeze
  - payment instruction changed
  - owned-item access revoked
  - rights evidence accepted or rejected
- **Audited security/admin events:**
  - admin login
  - product removal
  - reward override and commission override
  - manual adjustment and refund
  - licence revocation
  - user suspension and restoration
  - feature flag change and remote config change
  - payout change
  - fraud action
- **Fields:** audit_id, actor_id, action, resource_type, resource_id, before_snapshot, after_snapshot, reason, request_id, ip/network info, timestamp.

---

## 29. Operations (§83–§86)

- **Backup/DR:**
  - automated DB backups, PITR, storage versioning
  - a DR plan and tested restoration (tested periodically)
  - a separate staging environment
  - production deployment rollback
  - backups must be inaccessible with normal app credentials
- **Environments:** development, staging, production. Each has different DBs, buckets, payment credentials, secrets, FCM configs and admin accounts. Never use production credentials in development; use sandbox/test environments.
- **Source control:**
  - Git branches: `main`, `develop`, `feature/*`, `hotfix/*`.
  - Protected `main`; code review for production merges.
  - **Never commit** `.env`, secret files, Firebase service-account JSON, private keys, payment secrets or production DB dumps.
- **Observability.** Every request has a request_id, and every transaction, order, payment, licence, adjustment and ticket has its own ID. All are searchable in logs without exposing sensitive data.

---

## 30. End-to-end product path (§91)

1. Registration → verified phone → 5 tabs.
2. A seller creates or resells a rights-cleared product: rights declaration → ownership/licence verification → SHA-256 + fingerprinting → moderation → published listing.
3. The buyer presses BUY → **ORDER LOCKED** → the backend generates the exact instruction (bank + IFSC + account + amount + order ID, or UPI/QR + amount + order ID).
4. The buyer pays externally and submits UTR + screenshot. The seller submits UTR + screenshot/confirmation.
5. **TRANSACTION VERIFICATION:** authoritative reconciliation → verify; no source or a discrepancy → under review.
6. **If verified:** order completed, licence issued, Owned Thing created, reward recorded, capacity recorded, commission recorded if eligible, seller entitlement recorded.
7. Owned Things gives protected local in-app viewing with no ordinary export.
8. The holder may resell **only if the active licence allows resale** → new listing → new buyer → licence transfer → complete provenance chain preserved.

**Parallel control systems:** behaviour points (start at 10), buyer false-UTR tracking, seller evidence timeouts, the referral-accountability threshold, copyright/rights reports, fraud detection, admin review, append-only audit history.
