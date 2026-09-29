# CLAUDE.md — STrading

A secure **Android digital marketplace** for legitimately licensable digital products (photos, videos, courses, eBooks/PDFs, templates, graphics, audio, 3D assets, software, other). It is a **marketplace, not an investment platform.**

## Project status
- **Phases 0, 1, 2, 3, 4, 5 and 6 are complete and merged into `develop`** (P2 with D-039, D-040 and D-041 approved; P3 with D-045 (except item 14) and D-046 approved, PR #1; P4 with D-047 and D-048, PR #2; P5 with D-049 and D-051 to D-054, PR #3, merge commit `a56a3b0`; P6 with D-055 to D-068, commits `3a8cd56` and `05a80b1`, merge commit `db1db73`; CI green). `develop` is pushed. The P2 → P3 boundary in IMPLEMENTATION_PLAN.md still applies: later phases reuse P2 components and never edit applied migrations.
- **P3 prerequisites approved by the owner (2026-09-26):**
  - D-005: backend-owned sessions; Firebase proves the phone
  - D-042: 30-day rotating refresh tokens with reuse detection, 30 days measured from each successful rotation
  - D-043: username required at sign-up; unique, case-insensitive; `^[A-Za-z][A-Za-z0-9_]{2,29}$`; users cannot change it; admins rename only through an audited action
  - D-031: consumer capabilities; separate staff roles
  - D-044: OTP-only, with no consumer passwords in V1
- **D-004 is resolved (D-065): device proof-of-possession is not required in V1** (optional future hardening); V1 uses backend sessions, rotating refresh tokens with reuse detection, Play Integrity, suspicious-session controls, step-up and server-side authorization.
- **P4 prerequisites decided by the owner (2026-09-26, D-048):**
  - D-034 (the media-processor) is approved as written;
  - the worker polls the existing outbox, with Pub/Sub in P12;
  - the `uploads.rules` policy fails closed, with no invented defaults;
  - licence types are platform-controlled codes, with no legal categories in P4;
  - category equals product type in V1;
  - the rights-declaration policy V1 uses the PDF wording;
  - Q-041 is resolved;
  - `/fingerprints` is in P4, `/report` moves to P8, and watermarking is deferred.
- **D-047 (the P4 engineering specifics) is approved by the owner with clarifications (2026-09-26):**
  - uploads need an existing product owned by the caller;
  - SOFTWARE drafts cannot become submit-ready without a representation the policy allows;
  - the declaration text is read from the policy record;
  - the media pipeline runs under `docker compose --profile media`, and P4 verification runs with it;
  - P4 processing never makes content sellable.
- **Phase 4 is merged into `develop`** (PR #2 from `feature/p4-products-uploads-provenance`, commit `14dae2b`, merge commit `bbfa94f`; CI green). See "P4 status" in IMPLEMENTATION_PLAN.md and the D-047 implementation notes. Still open: D-004, Q-039, Q-040 (a runtime policy dependency only), Q-042, the rest of Q-024, Q-043 and Q-044.
- **P5 decisions by the owner (2026-09-27, D-049 and D-051); P5 is complete and merged into `develop` (PR #3 from `feature/p5-listings-capacity`, commits `f9df0e7` and `f0aa3b0`, merge commit `a56a3b0`; CI green). See "P5 status" in IMPLEMENTATION_PLAN.md and D-052:**
  - POOLED is the intended V1 capacity model, for ORIGINAL and RESALE listings; zero eligible capacity means no sellable listing; the §12 legal gate stays (the flag is FALSE and ITEM_BOUND is the configured default until legal approval, so ORIGINAL listings fail closed meanwhile);
  - only `PERSONAL_NO_RESALE` and `PERSONAL_RESALE` licence types in V1 (platform licences, no copyright or commercial rights);
  - one copy per listing: Buy locks it atomically for exactly one buyer; a sale ends it; a cancelled order releases it;
  - discovery is `GET /v1/listings` with exactly the PDF bands (₹100–₹500, ₹500–₹1,999, ₹2,000–₹10,000) and server-side price sorting; no random feed and no free-text search in P5 (supersedes D-016);
  - listing price ₹101 minimum and ₹10,000 maximum; the effective maximum is the lower of that and the available capacity;
  - staff approval is a service-layer use case in P5, with no admin or temporary endpoint;
  - a RESALE of an authorized product needs no second moderation, and a metadata edit never swaps content;
  - the licence tables move into P5 as a read model; P6 alone creates licences and capacity lots, under the D-049 item 13 eligibility contract;
  - payment destinations stay in P6;
  - P8 controls are `PENDING_CONTROL`, never "passed"; a listing with a pending control is neither published nor discoverable.
  - Rate results round down to the paisa (D-053).
  - Capacity may go negative after a deduction: the deficit carries forward and later purchases offset it; over-commitment is deducted automatically and flagged (D-054); **an over- or underpayment is never added or deducted automatically** (D-066): only an exact match completes by itself, and an admin handles any other case after the person asks for help.
- **P6 prerequisite decisions (owner, 2026-09-27):** D-055 approves the order state machine (C-009 resolved, supersedes D-006): buyer evidence first, then seller; the buyer cancels only before submitting evidence; `REJECTED` releases the listing; only `AWAITING_BUYER_EVIDENCE` expires automatically; no `REVERSED` order state in P6. D-056 resolves Q-005: the order lock and buyer evidence deadline is **29 minutes** (owner's value, versioned policy); the seller's 12 h / 48 h / +24 h clock starts when the buyer's evidence is accepted; no automatic unfreeze. D-057 resolves Q-017: **no platform fee in V1** (versioned policy value ₹0, the settlement's fee field recorded as zero, net = gross, no fee collection of any kind); a future fee needs a new owner decision and legal review. D-058 resolves Q-029: V1 has **no** authoritative reconciliation source (its items a–c, manual review only, are superseded by D-060's automatic matching); the reviewer records the amount received (overpayment → staff may approve, the excess is recorded and never deducted automatically, D-066; underpayment → never verified); the staff use case is service-layer in P6, the endpoint in P10. D-059 resolves Q-036: **never complete an order without the seller's required evidence** (no buyer-evidence-only exception); the escalation continues; staff may cancel (`SELLER_EVIDENCE_MISSING`, not counted against the buyer); refunds are P9; a seller's "payment not received" is a review signal only and never satisfies the requirement or stops the timeout.
- **P6 owner decisions D-060 to D-062 (2026-09-27):** automatic buyer ↔ seller evidence matching with OCR and integrity signals, staff only on problems (D-060, an owner exception to PDF §1/§15/§91); the provisional settlement record (D-061); the seller's ₹5 is a `SELLER_EVIDENCE_REWARD` of 5 points at `COMPLETED`; no destination approval system (saved bank/UPI/QR destinations, up to 5, step-up to change, the buyer picks the route, one healthy destination frozen per order); a destination pauses after 3 distinct buyers cite it within 1 hour; FINANCE/ADMIN/SUPER_ADMIN approve or reject reviews, SUPPORT_AGENT only requests evidence; behaviour points floor at 4, where the account is red-flagged (D-062).
- **Phase 6 is complete and merged into `develop`** (`feature/p6-orders-payment-verification`, commits `3a8cd56` and `05a80b1`, merge commit `db1db73`; CI green) (D-063 records the engineering specifics; see "P6 status" in IMPLEMENTATION_PLAN.md). It adds the `order-jobs` worker, Tesseract OCR and the screenshot integrity analysis in the media-processor, and the two payment-data keys (generated locally, Secret Manager in production). P7 must not start without the owner's go-ahead.
- **Owner decisions after P6 verification (2026-09-28, D-064; recorded in docs only, no code changed):**
  - the seller's fixed ₹5 reward per completed sale is confirmed (Q-003);
  - destinations: no approval workflow but full validation; up to 5; one frozen per order; **no deletion while an open order depends on it** (Q-012);
  - SUPER_ADMIN overrides the reward rate and may delegate lowering to selected ADMINs; FINANCE has no override (C-004, in part; supersedes D-030);
  - `UNDER_REVIEW` cases start in the SUPER_ADMIN queue; SUPER_ADMIN decides or assigns to FINANCE or an authorized ADMIN; SUPPORT_AGENT never decides (Q-038; supersedes D-062 item 4);
  - *(corrected by D-065, below: rewards are never spent at checkout.)*
  - owner V1 policy values (not PDF numbers): cancellation limit blocks only, with no behaviour penalty; second approval at ₹10,000+; commission confirmation after 7 days; listing step-up at ₹5,000+; payment screenshots JPEG/PNG/WebP ≤ 8 MiB; QR images ≤ 4 MiB; additional evidence images ≤ 8 MiB, PDF ≤ 15 MiB, MP4 ≤ 50 MiB; admin idle timeout 15 minutes.
  - The review assignment check and the override delegation are P10 work.
  - The Phase 14 checklist requires the production-style Linux images to contain Tesseract, FFmpeg, fpcalc and ClamAV, verified in staging.
- **P6 review decisions (2026-09-28, D-065):**
  - **Resale-listing capacity** = purchase value + purchase reward + **confirmed** referral commission + the ₹5 successful-sale reward (e.g. ₹2,000 + ₹129 + ₹20 + ₹5 = ₹2,154). It is recorded as purchase lots plus append-only capacity credits and exact reversals.
    - It is shown **only** on the Sell/listing-price screen (`resale-preview`), never on Home and never as a wallet.
    - It is never used at checkout; there is no reward-credit payment (Q-050, Q-008, Q-037).
    - The ₹5 credit is written at finalization; P7 calls the commission credit interface on `CONFIRMED`.
  - Reward overrides target **one product or one listing** only.
  - `uploads.rules` v1 is seeded as the owner's **strict V1 allowlist (D-067)**: JPG/JPEG, PNG, WebP, SVG (strictly validated), PDF, MP4 and MKV (H.264 + AAC, probed) and MP3 only, with no archives, 3D or software. SOFTWARE, 3D_ASSET and OTHER are disabled by policy. The file-name extension, declared type, magic bytes, codec, size, ClamAV and SHA-256 are all checked, and the validator refuses any wider policy.
  - `listing.step_up` (₹5,000, enforced at create, price change and publish) and `previews.rules` are seeded.
  - Destination removal is refused while an open order uses the destination.
  - Q-049 (rule A kept), Q-040 (capability mapping; documents are the owner's legal content), Q-024 (no software delivery), Q-039 (reserved usernames, implemented at sign-up, D-067), Q-042 (KMS custody, P12) and Q-044 (preview bounds) are resolved.
  - Q-040 in-flight rule (D-067): an order records `consent_policy_version`, and its later steps are never re-gated against newer terms; new orders need the current terms.
  - Payment mismatch (D-068, Q-051): held in `VERIFYING` with the mismatch recorded, no staff case, no money or capacity change. Review opens only when a party asks (`POST /v1/orders/{id}/verification/request`, then the order-jobs worker) or staff open it on a customer's request.
- **Phase 7 is implemented on `feature/p7-referrals-owned-things` and verified, NOT committed** (owner go-ahead 2026-09-29; D-074 records the engineering specifics; see "P7 status" in IMPLEMENTATION_PLAN.md). Migration `0009_referrals_promotions_access`; the order-jobs worker also confirms commissions. The first-1000 bonus has **no worker** (owner correction, D-075): it is claimed in the transaction that accepts the final terms document, through the `SECURITY DEFINER` function `ledger.claim_first_1000_bonus`, and the consumer role never writes the grant or capacity tables. The account status never decides who receives the grant, only whether the bonus is usable: an account already restricted at that moment gets it locked, or removed if permanently restricted (D-075). Commit, push and merge only when the owner authorizes it. Do not start P8 without the owner's go-ahead.
- **P7 owner decisions (2026-09-29; D-069 to D-073):**
  - **Referrals (D-069, resolves Q-019, approves D-024):** no manual referral-code field; attribution only from a referrer's app/deep link, shown to the user and recorded **only after explicit confirmation**, in the account-creation transaction; immutable, one referrer, no self-referral, 0.5 % from Level-A purchases only, no Level-B commission. Level B shows masked usernames and non-sensitive data only (no phone numbers, amounts or commission). Every direct referral keeps its serial number and permanent history for the PDF accountability rules (10 distinct blocked/frozen → admin freeze case; 3 banned in the sequence → red-flag event; evaluated in P8; blocks and freezes are admin decisions).
  - **First-1000 promotional bonus (D-070, owner rule, not PDF):** one per user for the first 1000 users, a random ₹300–₹500 drawn by the backend, a concurrency-safe count 1000 → 0 shown on the admin dashboard, closed at 0. It is a `PROMOTIONAL_BONUS` **capacity credit**, separately identifiable, never cash or a wallet, counted only under `POOLED`. **D-073 (resolves Q-052):** the slot is taken when a new account completes registration (OTP + mandatory terms + the registration transaction; no purchase or referral; nothing for duplicate, failed, abandoned or rejected registrations), with an atomic counter. A temporary freeze or block locks the bonus, and an unblock restores it. A permanent ban revokes it through an audited adjustment. The grant record is never deleted or rewritten, and every grant, lock, unlock and revocation is audited.
  - **Owned Things (D-071, approves D-019, resolves Q-023):** short-lived server authorization, encrypted app-private cache, Keystore keys, `FLAG_SECURE`, no share/export/save/open-with, no raw bucket URLs, no device binding (tied to the backend session). **No offline viewing in V1**: offline the Owned Things page stays visible but content cannot open or play; never add offline access without an explicitly approved policy.
  - **Rewards and certificates (D-072, resolves C-014):** "Total Reward Earned Today" and "Total Reward" show Purchase Rewards and Confirmed Referral Commission, labelled as rewards. The licence certificate is a server-generated PDF (licence ID, product ID/name and version, licence type, masked owner, issue time, status, licence version, content hash, terms version, licence hash), authenticated, short-lived, with no permanent URL.
- **Still open:** the rest of C-007 and Q-006 (b)–(d) (P8), the rest of C-004 (a ceiling or second approval for raising a rate above the maximum; P10), the consent document texts (legal, before launch; the first-1000 slot cannot be taken until they are published), and the 🟢 items in ASSUMPTIONS (including Q-053, the bonus on account deletion).
- **Do not start any later phase until the owner explicitly approves it.** Each phase needs its own go-ahead; no other wording counts as permission.
- After that command, follow [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md) **one phase at a time**. Stop at every phase boundary with a verification report. Never build the whole app in one go.

## Sources of truth
1. `STrading.pdf` is the authoritative master specification. **Never delete, move or overwrite it.** In the PDF, §0A overrides older sections.
2. `docs/` distils the PDF. Start with these, and go back to the PDF when a detail is missing or disputed:
   - [MASTER_SPEC](docs/MASTER_SPEC.md): structured requirements with PDF § references
   - [ARCHITECTURE](docs/ARCHITECTURE.md)
   - [SECURITY_MODEL](docs/SECURITY_MODEL.md)
   - [DATABASE_MODEL](docs/DATABASE_MODEL.md)
   - [API_CONTRACT](docs/API_CONTRACT.md)
   - [UI_SPEC](docs/UI_SPEC.md)
   - [IMPLEMENTATION_PLAN](docs/IMPLEMENTATION_PLAN.md)
   - [DECISIONS](docs/DECISIONS.md) (D-xxx)
   - [ASSUMPTIONS_AND_OPEN_QUESTIONS](docs/ASSUMPTIONS_AND_OPEN_QUESTIONS.md) (C-xxx conflicts, Q-xxx questions)
3. Never silently invent requirements or pick a side in a PDF conflict. Record it as C-/Q-, propose a D-, and ask the owner. Before a phase starts, check which 🔴 items block it.

## Non-negotiable product and architecture rules
- **The client is untrusted.** The backend alone decides: authentication and session state, log-out, identity uniqueness, roles, payment verification, ownership, licences, rewards, referral commissions, resale eligibility, capacity and maximum price, seller earnings, settlements, refunds, adjustments, penalties, behaviour points, freezes, fraud decisions and configuration. The UI only displays backend values. Client-sent prices, rewards, statuses, `verified` flags, UIDs and ownership claims are ignored.
- **Manual external payment only.** No gateway, and no Cashfree/Razorpay/PhonePe/Paytm or any other provider. Buyers pay the seller's frozen per-order bank/UPI/QR instruction outside the app, then submit UTR + screenshot; sellers submit their own evidence. **Evidence is never proof** of a bank transfer. `TransactionVerificationService` decides. V1 has no authorized reconciliation source (D-058); by the owner's explicit V1 exception (**D-060**) the backend **automatically matches** the buyer's and the seller's typed details, OCR readings and screenshot-integrity signals, completes only when every control passes, and **holds** anything failed, conflicting or uncertain in `VERIFYING`: no completion, no money or capacity change, and **no staff case until the buyer or seller explicitly asks for help** (D-068; never an automatic rejection). Matching is not bank confirmation; never describe it as such. `PaymentProvider`/`PayoutProvider`/`BillingRouter` are future abstractions behind `FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER = FALSE`.
- **Nothing is finalized before verification:** no licence, owned item, reward, capacity lot, commission or completed seller proceeds. Finalization is **one idempotent DB transaction** (PDF §56) with outbox side effects.
- **Keep the five value concepts separate:** product/licence, purchase reward, referral commission, seller earnings, resale capacity. **Never** use a mutable `users.balance`; use **append-only ledgers**, with corrections as reversals or adjustments. Audit logs are append-only.
- **Money** is BIGINT paise, rates are basis points, behaviour points are integer tenths. No floats. Rate results round **down** to the paisa, any fraction dropped (D-053, superseding D-007's half up): ₹2,129 × 6.2% + ₹5 = ₹136.99. Default reward is 6.2% + ₹5 (the formula wins over the PDF's examples). **1 reward point = ₹1**, stored exactly, shown with two decimals (D-040). Referral commission is 0.5%, **one level only**. Rewards are non-cash, non-withdrawable and non-transferable and are never spent at checkout; the purchase reward, confirmed commission, the ₹5 sale reward and the first-1000 promotional bonus only raise the resale-listing capacity (D-065, D-070).
- **Rights gate:** sell only with ORIGINAL or LICENSED_RESALE provenance accepted by the backend. `UNKNOWN` is never publishable. Buying never grants resale rights by itself. Licence transfers create new rows and are never rewritten.
- **Resale capacity** is an internal append-only ledger, never shown as a wallet/asset/balance. `POOLED` is the intended V1 model (D-051) but sits behind `FEATURE_FLAG_POOLED_RESALE_CAPACITY` (FALSE until legal approval); `ITEM_BOUND` is the configured default meanwhile. Never silently choose between the models: POOLED without the flag grants no capacity.
- **Owned Things:** in-app viewing only, from an encrypted app-private cache, with short-lived server authorization. No download, share or export, and never raw bucket URLs. No offline viewing in V1 (D-071).
- **UI wording:** never "investment", "guaranteed profit", "interest", "wallet", "asset balance" or "cash earned". Never show "Payment Successful" before the backend reports COMPLETED.
- **Behaviour:** everyone starts at 10. Seller evidence overdue at 12h freezes the entitlement and deducts −2, then −2 at 48h and −2 every further 24h. At ≤4 an admin case opens. Buyer false-UTR ×3 opens a penalty case. Referral accountability runs through admin cases. Everything is audited.
- **UI examples** in `docs/reference/little_ui_example/` (about 3 tabs) are small hints only. They stay **local only and are never committed to Git** (they contain personal account data). **Never copy them wholesale**; STrading's design is intentionally different. UI_SPEC and the PDF take precedence.
- The **admin** is a separate web app and separate API. Never hidden routes in the consumer app.

## Security rules
- **Never put secrets** in code, docs, CLAUDE.md, commits, the APK or public config. **Never ask the owner to paste secrets** (API keys, passwords, tokens, service-account JSON, DB passwords, payment credentials) into the conversation. Production secrets go to Google Secret Manager or KMS. Use no service-account JSON keys (workload identity).
- Every endpoint authenticates and authorizes, including object-level IDOR checks. Use Pydantic with `extra="forbid"`, parameterized SQL, rate limits and size limits. Never return stack traces, SQL errors or fraud internals. Use the response envelope `{success, data|error, request_id}`.
- Money, entitlement and evidence mutations require an `Idempotency-Key`. Use DB constraints and row locks for races. Concurrency-sensitive code needs race tests.
- Never log OTPs, passwords, tokens, keys or full phone or bank numbers. Mask them.
- Assume the APK will be reverse engineered: R8, Play Integrity, Keystore, certificate pinning, no embedded secrets.

## Workflow rules
- **Cloud and deployment:** do not create GCP or Firebase resources, deploy, or build or sign an APK unless the owner explicitly asks. Local development uses containers and emulators.
- **Git:** the repository has a private GitHub remote (`origin`, created and connected by the owner). `main`, `develop`, `feature/p1-foundation`, `feature/p2-database-foundation`, `hotfix/ci-first-run`, `feature/p3-identity-sessions`, `feature/p4-products-uploads-provenance` and `feature/p5-listings-capacity` are pushed. `STrading.pdf` and `docs/reference/little_ui_example/` are **never committed** (owner decision); `.gitignore` excludes them. Local development keys live in the git-ignored `backend/.env.local` or the compose `local-keys` volume, never in Git. Do not create or modify GitHub repos automatically, never ask for GitHub passwords or tokens, never force-push, never delete history. Branches: `main` (protected), `develop`, `feature/*`, `hotfix/*`. Commit only when the owner asks.
- **Stack:** Python 3.12+/FastAPI/SQLAlchemy 2/Alembic/PostgreSQL 16 on Cloud Run + Cloud SQL; Flutter (Android first); separate admin web (React+TS). See DECISIONS.
- **Local run:** `docker compose up --build -d` starts the API, database, Redis and the emulators, with generated local-only keys (D-046). `docker compose --profile media up --build -d` adds ClamAV and the media-processor (the complete P4 pipeline, D-047; with OCR and integrity analysis from P6). The `order-jobs` service runs the P6 order timers and automatic verification. Codec and OCR checks need the Linux media image (ffprobe, Tesseract); on Windows those tests skip, so run them in the container. Push only when the owner asks.
- **Tests:** real PostgreSQL for integration tests, not SQLite. Every financial or authorization rule needs tests. A phase is done only when lint, types and tests pass and the phase report is delivered.
- When a decision changes, update the relevant `docs/` file and add a superseding D- entry. Never delete old D- entries.
