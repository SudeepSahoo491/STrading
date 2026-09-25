# CLAUDE.md — STrading

A secure **Android digital marketplace** for legitimately licensable digital products (photos, videos, courses, eBooks/PDFs, templates, graphics, audio, 3D assets, software, other). It is a **marketplace, not an investment platform.**

## Project status
- **Phases 0 and 1 are complete** (P1 merged to `develop`). The owner approved P2 on 2026-09-26 together with D-039 (adjustments: "delete" hides from normal admin-panel views only; only SUPER_ADMIN sees and can unhide hidden entries; hide/unhide audited; nothing erased) and D-040 (1 reward point = ₹1; the reward formula wins over the PDF's examples). **Phase 2 is complete and committed on `feature/p2-database-foundation` (D-041 approved).** Before P3, read the "P2 → P3 boundary" in IMPLEMENTATION_PLAN.md: P3 reuses P2 components and never edits migrations 0001–0004.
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
- **Money** is BIGINT paise, rates are basis points, behaviour points are integer tenths. No floats. Round half up (D-007). Default reward is 6.2% + ₹5 (the formula wins over the PDF's examples). **1 reward point = ₹1**, stored exactly, shown with two decimals (D-040). Referral commission is 0.5%, **one level only**.
- **Rights gate:** sell only with ORIGINAL or LICENSED_RESALE provenance accepted by the backend. `UNKNOWN` is never publishable. Buying never grants resale rights by itself. Licence transfers create new rows and are never rewritten.
- **Resale capacity** is an internal ledger, never shown as a wallet/asset/balance. `ITEM_BOUND` is the default. `POOLED` sits behind `FEATURE_FLAG_POOLED_RESALE_CAPACITY` (FALSE until legal approval). Never silently choose between the models.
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
- **Git:** a local repository exists on `main` (no remote). `STrading.pdf` and `docs/reference/little_ui_example/` are **never committed** (owner decision); `.gitignore` excludes them. `develop` and `feature/p1-foundation` were created when P1 started. Do not create or modify GitHub repos automatically, never ask for GitHub passwords or tokens, never force-push, never delete history. Branches: `main` (protected), `develop`, `feature/*`, `hotfix/*`. Commit only when the owner asks.
- **Stack:** Python 3.12+/FastAPI/SQLAlchemy 2/Alembic/PostgreSQL 16 on Cloud Run + Cloud SQL; Flutter (Android first); separate admin web (React+TS). See DECISIONS.
- **Tests:** real PostgreSQL for integration tests, not SQLite. Every financial or authorization rule needs tests. A phase is done only when lint, types and tests pass and the phase report is delivered.
- When a decision changes, update the relevant `docs/` file and add a superseding D- entry. Never delete old D- entries.
