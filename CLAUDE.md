# CLAUDE.md — STrading

A secure **Android digital marketplace** for legitimately licensable digital products (photos, videos, courses, eBooks/PDFs, templates, graphics, audio, 3D assets, software, other). It is a **marketplace, not an investment platform.**

## Project status
- **Phases 0, 1, 2, 3, 4 and 5 are complete and merged into `develop`** (P2 with D-039, D-040 and D-041 approved; P3 with D-045 (except item 14) and D-046 approved, PR #1; P4 with D-047 and D-048, PR #2; P5 with D-049 and D-051 to D-054, PR #3, merge commit `a56a3b0`; CI green). `develop` is pushed. The P2 → P3 boundary in IMPLEMENTATION_PLAN.md still applies: later phases reuse P2 components and never edit applied migrations.
- **P3 prerequisites approved by the owner (2026-09-26):**
  - D-005: backend-owned sessions; Firebase proves the phone
  - D-042: 30-day rotating refresh tokens with reuse detection, 30 days measured from each successful rotation
  - D-043: username required at sign-up; unique, case-insensitive; `^[A-Za-z][A-Za-z0-9_]{2,29}$`; users cannot change it; admins rename only through an audited action
  - D-031: consumer capabilities; separate staff roles
  - D-044: OTP-only, with no consumer passwords in V1
- **D-004's device proof-of-possession is still Proposed and must not be treated as approved.**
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
  - Capacity may go negative after a deduction: the deficit carries forward and later purchases offset it; over-commitment and seller overpayment are deducted automatically and flagged (D-054).
- **Still open after P5:** Q-049 (accepted `LICENSED_RESALE` provenance as an ORIGINAL listing? P5 implements the stricter rule A), the rest of Q-018 (large-value-listing step-up threshold), Q-040 (runtime), the rest of Q-024, D-004, Q-039, Q-042, Q-044.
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
- **Manual external payment only.** No gateway, and no Cashfree/Razorpay/PhonePe/Paytm or any other provider. Buyers pay the seller's frozen per-order bank/UPI/QR instruction outside the app, then submit UTR + screenshot; sellers submit their own evidence. **Evidence is never proof.** `TransactionVerificationService` decides. With no authorized reconciliation source, orders go to **manual admin review**. `PaymentProvider`/`PayoutProvider`/`BillingRouter` are future abstractions behind `FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER = FALSE`.
- **Nothing is finalized before verification:** no licence, owned item, reward, capacity lot, commission or completed seller proceeds. Finalization is **one idempotent DB transaction** (PDF §56) with outbox side effects.
- **Keep the five value concepts separate:** product/licence, purchase reward, referral commission, seller earnings, resale capacity. **Never** use a mutable `users.balance`; use **append-only ledgers**, with corrections as reversals or adjustments. Audit logs are append-only.
- **Money** is BIGINT paise, rates are basis points, behaviour points are integer tenths. No floats. Rate results round **down** to the paisa, any fraction dropped (D-053, superseding D-007's half up): ₹2,129 × 6.2% + ₹5 = ₹136.99. Default reward is 6.2% + ₹5 (the formula wins over the PDF's examples). **1 reward point = ₹1**, stored exactly, shown with two decimals (D-040). Referral commission is 0.5%, **one level only**.
- **Rights gate:** sell only with ORIGINAL or LICENSED_RESALE provenance accepted by the backend. `UNKNOWN` is never publishable. Buying never grants resale rights by itself. Licence transfers create new rows and are never rewritten.
- **Resale capacity** is an internal append-only ledger, never shown as a wallet/asset/balance. `POOLED` is the intended V1 model (D-051) but sits behind `FEATURE_FLAG_POOLED_RESALE_CAPACITY` (FALSE until legal approval); `ITEM_BOUND` is the configured default meanwhile. Never silently choose between the models: POOLED without the flag grants no capacity.
- **Owned Things:** in-app viewing only, from an encrypted app-private cache, with short-lived server authorization. No download, share or export, and never raw bucket URLs.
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
- **Local run:** `docker compose up --build -d` starts the API, database, Redis and the emulators, with generated local-only keys (D-046). `docker compose --profile media up --build -d` adds ClamAV and the media-processor (the complete P4 pipeline, D-047). Push only when the owner asks.
- **Tests:** real PostgreSQL for integration tests, not SQLite. Every financial or authorization rule needs tests. A phase is done only when lint, types and tests pass and the phase report is delivered.
- When a decision changes, update the relevant `docs/` file and add a superseding D- entry. Never delete old D- entries.
