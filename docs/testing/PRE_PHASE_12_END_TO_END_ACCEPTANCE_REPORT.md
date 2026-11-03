# Pre-Phase-12 end-to-end acceptance report

*Written for the owner and anyone reviewing STrading before cloud work starts.* Status at 2026-11-02. This replaces the report of 2026-11-01, whose verdict was BLOCKED. Everything ran on the local isolated stack `strading-p11a`, with local test accounts. No cloud, production system or real payment was touched. Phase 12 was not started.

## M. Readiness decision

**READY FOR OWNER PHONE VERIFICATION.**

Phase 11 now covers buying, payment, evidence, automatic matching, selling, resale and refunds. Every automated gate passes on one combined tree. Nothing has been committed, pushed or merged, because the remaining phone checks in section L are part of the acceptance gate. Eight owner decisions are listed below; none stops a phone check.

## A. Executive summary

**What changed since the BLOCKED verdict**

| Area | Result |
|---|---|
| Buy, payment, evidence, seller workflow, refunds, terms | Built (D-109 to D-111), proven on the phone for the UPI route and on the live stack |
| Order lock | Enforced by a row lock and a unique index; a live race of 6 buyers had 1 winner in each of 3 rounds |
| Reading real screenshots | Amount read right on 1 of 10 at first, now 10 of 10 (D-114) |
| Overpayment | Never a success, from 1 paisa upwards (D-115) |
| Resale | The "Sell this item" path did not exist in the app. Built and proven live (D-116) |
| Connection sweep, P1 to P11A | Four real gaps found and fixed (D-117) |

**Current results**

| Check | Result |
|---|---|
| Backend, real PostgreSQL | **1,477 passed, 0 failed**, 22 skipped |
| Media tests in the Linux image (real Tesseract, FFmpeg) | 180 passed. 10 of the 22 Windows skips are in these files |
| Customer app | Format and analyzer clean, **525 of 525** |
| Super Admin app | **114 of 114** |
| Admin Web | Types, lint, build, **18 of 18** |
| ruff, mypy (366 files), Bandit, OpenAPI check | Clean |
| `pip-audit --strict`; `npm audit` production | 0 known; 0 known |
| gitleaks, working tree and history | No leaks |
| Authorisation sweep, no credentials | 94 customer and 135 admin operations: only the public health and config routes answered |
| Dataset integrity | 39 of 39 valid checks clean, after the live resale |

**Not done, stated plainly**

- **The documentation audit is still incomplete.** Section B says exactly what was read.
- **The 10 media live-pipeline tests in `tests/e2e` were not rerun** after the OCR change, because they overwrite local policies. The live resale below used the same pipeline. The 2 ffmpeg tests in `test_media_worker.py` were also not run.
- **Super Admin decisions, the overpayment and the resale were proven through the APIs, not pressed on the phone.**
- **Release-mode checks did not run:** R8, certificate pinning, tamper tests, Play Integrity and release signing (Q-064).
- **Not tested:** SAST through Semgrep, container scanning, DAST, fuzzing, MITM and rate-limit attacks.
- **The screenshot sample is small.** Ten real screenshots, and none is a real matching buyer and seller pair.

## B. Documentation audit

| Document | Reading in this audit |
|---|---|
| `MASTER_SPEC.md`, `P11_UI_SCREEN_SPEC.md`, `P11_UI_STATE_SPEC.md` | Read in full |
| `UI_SPEC.md`, `P4_HANDOFF.md` | Read in full in the earlier audit; quotes checked by script |
| `ASSUMPTIONS_AND_OPEN_QUESTIONS.md` | Every open entry listed by script; later entries read |
| `IMPLEMENTATION_PLAN.md` | Phase 11 read; other phases by scripted search for unbuilt work |
| `DECISIONS.md` | Scripted search for unbuilt work, plus targeted entries. **Not line by line** |
| `API_CONTRACT.md` | Every path compared with OpenAPI by script. Not read line by line |
| `SECURITY_MODEL.md`, `ARCHITECTURE.md`, `DATABASE_MODEL.md`, Phase 11A documents | **Not read in full in this audit** |
| `STrading.pdf` | Not reopened |

Paths in `API_CONTRACT.md` that are not built are all recorded: `/v1/auth/password/change` (D-044), `/v1/earnings/summary` (D-074), `/v1/listings/{id}/payment-instruction`, `/v1/transaction-verification/{id}/run` and `/v1/resale` (D-063, D-049), `/v1/account/deletion-request` (Q-022), `/v1/config/public` (Q-063), `/v1/devices/push-token` (D-10), `/v1/webhooks/{}` (no provider, §16), and case assignment (D-080).

## C. Phase audit

Statuses mean what the evidence shows today. A requirement-by-requirement review against the PDF was not performed.

| Phase | Status | Evidence | Limitation |
|---|---|---|---|
| P1 Foundation | PASS WITH NON-BLOCKING LIMITATIONS | Stack starts; lint and types | Old failed CI runs on two branch names |
| P2 Database | PASS WITH NON-BLOCKING LIMITATIONS | Migration tests; integrity checks | 105 foreign keys without an index, a performance item. `promotion_eligibility` is unused (D-117) |
| P3 Identity | PASS WITH NON-BLOCKING LIMITATIONS | Suite; sweep | Play Integrity stub only (Q-064); session replaced (Q-067) |
| P4 Uploads | PASS WITH NON-BLOCKING LIMITATIONS | Suite; 180 Linux media tests | D-097 unbuilt |
| P5 Listings | PASS WITH NON-BLOCKING LIMITATIONS | Suite; live resale | Pooled flag off by legal gate, on locally |
| P6 Orders and verification | PASS | Suite; phone; live resale; real screenshots | See section F on the sample |
| P7 Referrals, Owned Things | PASS WITH LIMITATIONS | Suite; earlier device checks | **No real user can be referred yet:** the link and confirmation screen wait for D-6 |
| P8 Behaviour, fraud | PASS WITH NON-BLOCKING LIMITATIONS | Suite; API-level tests | Restore at the 4.0 floor not run live |
| P9 Support, refunds | PASS WITH NON-BLOCKING LIMITATIONS | Suite; API-level tests | Refund screens not pressed on the phone |
| P10 Admin API and web | PASS WITH NON-BLOCKING LIMITATIONS | Suite; 18 web tests; sweep | IAP (P12). Some reads are Android only (D-117 item 5) |
| P11 Customer app | PASS WITH LIMITATIONS, phone checks open | 525 tests; phone proofs | Section L; maintenance, session replaced, referral link, push, release items |
| P11A Super Admin app | PASS WITH NON-BLOCKING LIMITATIONS | 114 tests; `P11A_VERIFICATION.md` | C-4; password change and recovery not run on the phone |

## D. Application audit

Of 94 customer operations, 83 are used by the app. The other 11 are 2 health checks, `/v1/referral/code` and `/v1/referral/dashboard` (replaced by `/v1/team`), `/v1/balance-history` (replaced by `/v1/balance-record`), `/v1/licenses` as a list (the app reads one licence), two verification reads (replaced by the order detail), two seller-only product reads, and `POST /v1/auth/referral-preview`, which waits for D-6. Super Admin uses 127 of 135 admin operations; the other 8 are web bootstrap, invitation and health routes.

**The screen and state specifications were checked against the app.** The missing pieces are the referral confirmation (§1.5), maintenance (§1.8) and session replaced (§1.9), all open decisions, and the Owned Things last sync time. A check of the payment countdown and the destination limit found both already built.

## E. Backend audit

| Sweep | Operations | Result |
|---|---|---|
| Customer API, no credentials | 94 | 2 public health routes answered; 87 answered 401 and 5 answered 403 |
| Admin API, no credentials | 135 | 3 public routes answered; 118 answered 401 and 14 answered 422 on sign-in bodies |

No operation returned a 5xx error. The customer-token and cross-customer probes of the earlier audit were not rerun; no route was added since.

## F. End-to-end verification

| Direction | Workflow | Status |
|---|---|---|
| Buyer → seller → automatic | UPI purchase, both screenshots, matched, completed | **Proven on the phone** (`ORD-Z75MDASHHQ8F`, `ORD-398GV1GD7S69`) |
| Buyer → many buyers | Lock race | Proven live: 6 buyers, 1 winner, 3 rounds |
| Resale | Bought item relisted, sold, licence transferred | **Proven on the live stack** (`ORD-2PRE42GZZTEK`): the seller's licence `TRANSFERRED`, the buyer's new licence `ACTIVE`, Owned Things record created |
| Held → help → Super Admin | The same order: asked for help, case opened, verified | Proven through the APIs |
| Overpayment | ₹2,500 paid on a ₹500 order | Proven on the live stack: read at 85 %, `MISMATCHED`, `OVERPAYMENT`, no licence |
| Customer → admin → customer | Ticket, reply, reply dot | Proven earlier on the phone |
| Admin → customer | Freeze, unfreeze, alert | Proven earlier on the phone |
| Refund | Ticket to reversals | Proven at API level; **screens not pressed on the phone** |

**Reading screenshots.**

| Test | Result |
|---|---|
| Owner's 10 real screenshots, 5 apps, against a key checked by eye | Amount, UTR, date, time: 10 of 10 each |
| 400 generated screenshots, ₹20 to ₹10,00,000 | 387 read right, 13 held, **0 wrong** |
| Wrong-amount attack on those 400 | **0 passed**, smaller or larger |
| Rupee sign pixel check | 0 of 3,120 digits in 26 fonts taken for the sign |
| 35 fraud and mismatch scenarios | 33 right; every fraud case held; 2 genuine payments held by the image check |

**Two limits remain.** 3 of the 10 genuine screenshots score as re-saved images, which holds the order. One of the 10 is a wallet payment with no UTR, which also holds. The 13 held images are small-amount layouts.

## G. Database and dataset integrity

| Check | Result |
|---|---|
| Alembic head | `0023_approve_original_product`; migration tests pass on real PostgreSQL |
| Cascading deletes, disabled triggers, float or mutable-balance columns | None |
| Application roles | None is a superuser; `strading` is the container owner |

**Consistency checks:** 39 of 39 valid checks are clean after the live resale, including the audit chain, ownership, rewards, commission, duplicate UTRs, reversals and restrictions. The 40th reads `dispatched_at`, which stays empty until Pub/Sub in Phase 12. A per-workflow before-and-after record was not kept.

## H. Security findings

| ID | Severity | Finding | Status |
|---|---|---|---|
| S-1 | High | Pillow 12.3.0 in the production lock | Fixed: 13.0.0 |
| S-2 | Medium | certifi, opentelemetry-api, pyasn1 | Fixed |
| S-3 | Low | filelock, msgpack, virtualenv | Fixed |
| S-4 | High | `re2js` denial of service in Admin Web | Fixed: 2.9.1 |
| S-5 | Medium | 14 development-only npm issues, not shipped | Open |
| S-6 | Low | No backend test proves a stranger is refused on evidence routes; live probes returned 404 | Open |
| S-7 | High, before production | IAP, Play Integrity, pinning, KMS, release hardening | Open by plan |
| S-8 | Medium | A web reviewer could not open evidence files (D-117) | Fixed |
| S-9 | Medium | Integrity checks do not cover every documented endpoint class (Q-066) | Open, owner decision |
| S-10 | Medium | An ambiguous screenshot could pass an overpayment | Fixed (D-115) |

## I. UI and branding

Done, recorded as D-108. The launcher icon and opening screen are installed on the phone for the customer app; the owner's visual check is still listed in section L.

## J. Test results

| Command | Result |
|---|---|
| `ruff format --check .`, `ruff check .` | Clean, 388 files |
| `mypy` | Clean, 366 files |
| `bandit -c pyproject.toml -r src migrations` | Exit 0, after two constant-text lines in migration 0018 were annotated like older migrations |
| `export_openapi --check` | Up to date |
| `pytest` with `STRADING_REQUIRE_INTEGRATION=1` | 1,477 passed, 0 failed, 22 skipped |
| `pytest` of 6 media and OCR files in the Linux image | 180 passed |
| `pip-audit --strict` on the locked set | 0 known |
| `dart format`, `flutter analyze`, `flutter test` (customer) | 525 passed |
| Super Admin tests | 114 passed |
| Admin Web `npm ci`, typecheck, lint, test, build | 18 passed |
| `npm audit --omit=dev --audit-level=high` | 0 |
| gitleaks, working tree and history | No leaks |

**The 22 skips:** 10 live-pipeline tests, not rerun after the OCR change; 2 need ffmpeg with the test database, not run; 10 ran in the Linux image above.

**An earlier full run** hung at about 24 % for roughly five hours and was stopped. Later runs took 19 minutes on the same design. The cause is unknown.

## K. Git integration

**Nothing was committed, pushed or merged.** The phone checks in section L are part of the gate. All work sits in `D:\STrading-p11a-worktree` on `feature/p11a-super-admin-app`, at `b2887ac`, with 157 changed entries and nothing staged. It exists only on this PC. `D:\STrading` is a backup of the earlier customer state.

## L. Phone verification

| App | SHA-256 starts | State |
|---|---|---|
| Customer, debug, arm64 | `8b118bb4562a0d13` | Built, **not installed yet** |
| Super Admin, debug | `733b16309c9ff17d` | Built, **not installed yet** (the installed one lacks the block option) |

**Checks still needed on the phone**

| # | Check | Why |
|---|---|---|
| 1 | Owned Things → Sell this item → publish | New (D-116) |
| 2 | HOME Bought and Sold lines | New (D-116) |
| 3 | Bank Transfer and Scan QR order pages | Only UPI was pressed |
| 4 | Mismatch → Ask for help → Super Admin decision | API proof only |
| 5 | A waiting order → Ask for help → ticket | New (D-117) |
| 6 | A Message Box order message opens the order | New (D-117) |
| 7 | Report a product with a file | New (D-117) |
| 8 | Refund: buyer ticket, seller instruction and evidence | Not pressed |
| 9 | Open a bought item | Not pressed since the merge |
| 10 | Launcher icon and opening look | Owner's eye |
| 11 | New original product goes straight to price; the banned-content warning shows | New (D-118) |
| 12 | Resale right after buying completes without a hold | New (D-118) |
| 13 | Super Admin blocks a reported product; the seller gets the reason | New (D-118) |

**Feedback register**

| ID | Feedback | Component | Implementation | Verification | Status |
|---|---|---|---|---|---|
| FB-1 | Plain colour on opening | Both apps | D-108 | Automated | Waiting for the owner's look |
| FB-2 | Lock must stop every other buyer | Backend, app | D-110 | Live race, phone | Done |
| FB-3 | Pressing Buy must lead to payment | App | D-110 | Phone | Done |
| FB-4 | Remove "Not now" | App | D-109 | Phone | Done |
| FB-5 | Note under evidence | App | D-110 | Phone | Done; Ask for help added (D-117) |
| FB-6 | Remove the seller's amount field | App, backend | D-111 | Phone | Done |
| FB-7 | Allow up to 99 paise short | Backend | D-112 | Tests, phone | Done |
| FB-8 | Big amounts must work | Backend | D-114 | 400-image test | Done |
| FB-9 | Overpayment is not a success | Backend | D-115 | Tests, live | Done |
| FB-10 | Delete screenshots 12 hours after the order ends | Backend | D-118 | Tests | Done |
| FB-11 | No rule on how soon anyone sells | Backend | D-118 | Tests | Done; phone check 12 |
| FB-12 | No product approval; blocked listing tells the seller | Backend, apps | D-118 | Tests | Done; phone checks 11 and 13 |

## Owner decisions needed

Settled on 2026-11-02 (D-118): screenshot deletion, no speed rules, no product approval for ORIGINAL products, report blocks, Ask for help stays, one device at a time, no LLM layer now.

| # | Decision | Recommendation |
|---|---|---|
| 1 | The image check held 3 of 10 genuine screenshots as re-saved | Keep the signal, but do not hold on it alone |
| 2 | D-6, the referral link domain. Without it nobody can be referred, so commission and milestones cannot start | Buy a domain before release |
| 3 | Q-070, may a LICENSED_RESALE product skip review too | Keep review |
| 4 | Q-067, the wording on the older phone after a new sign-in | Add the reason to the error; small change |
| 5 | Q-063, maintenance mode and banners. Not built on either side | Build with Phase 12 |
| 6 | Q-066 and Q-064, integrity scope and APK-only attestation | Decide before release |
| 7 | Q-068 re-delivery, Q-069 ending a product, Q-022 and Q-053 account deletion, Q-057 | Q-068 is deferred to your final review |
| 8 | C-002, the other BUY filters (licence, rating, popular) | Keep the three bands for V1 |

## Phase 12 prerequisites

Unchanged from the plan: the owner's go-ahead, billing, project and domains; Q-064; C-4 IAP for the Android app; Q-062 alert delivery; the production-style images; and a published `consent.requirements` policy. A required document with no text would lock everyone out, because "Not now" is gone. Phase 12 was not started.

## Appendix 1. Documentation inventory

Reading status covers the 2026-11-01 audit; section B is current. `P4_HANDOFF.md` (root) and `STrading.pdf` are outside `docs/`: the first was read in full, the PDF was not reopened.

| Document | Size (KB) | Tree | Read in this audit |
|---|---:|---|---|
| `docs/API_CONTRACT.md` | 60 | main | Not read |
| `docs/ARCHITECTURE.md` | 27 | main | Not read |
| `docs/ASSUMPTIONS_AND_OPEN_QUESTIONS.md` | 69 | main | Open items only |
| `docs/DATABASE_MODEL.md` | 80 | main | Not read |
| `docs/DECISIONS.md` | 382 | main | Headings, plus targeted entries |
| `docs/design/P11_UI_DECISIONS.md` | 43 | main | Part: section 3 D, C-5 |
| `docs/design/P11_UI_DESIGN_SYSTEM.md` | 49 | main | Part: brand |
| `docs/design/P11_UI_DESIGN_SYSTEM_R1_SUPERSEDED.md` | 42 | main | Not read |
| `docs/design/P11_UI_PREVIEW.html` | 89 | main | Not read |
| `docs/design/P11_UI_PREVIEW_R1_SUPERSEDED.html` | 57 | main | Not read |
| `docs/design/P11_UI_SCREEN_SPEC.md` | 31 | main | Part: splash |
| `docs/design/P11_UI_STATE_SPEC.md` | 19 | main | Not read |
| `docs/IMPLEMENTATION_PLAN.md` | 82 | main | Part: Phases 11 to 14 |
| `docs/MASTER_SPEC.md` | 64 | main | Not read |
| `docs/phase-11a/P11A_REQUIREMENTS_AND_ARCHITECTURE_ANALYSIS.md` | 44 | main | Not read |
| `docs/SECURITY_MODEL.md` | 40 | main | Part: sections 9, 10, 14, 15 |
| `docs/testing/P11_G1_G2_G3_DEVICE_VERIFICATION_2026-11-01.md` | 5 | main | Not read |
| `docs/UI_SPEC.md` | 25 | main | Full |
| `docs/phase-11a/P11A_DISTRIBUTION_AND_SIGNING.md` | 2 | P11A | Not read |
| `docs/phase-11a/P11A_UI_ARCHITECTURE.md` | 8 | P11A | Not read |
| `docs/testing/P11A_VERIFICATION.md` | 5 | P11A | Not read |

## Appendix 2. Control inventory

Handlers found in source, by file. This is an inventory, not proof that each one works.

| App | File | Handlers |
|---|---|---:|
| customer | `features/sell/presentation/product_wizard_page.dart` | 18 |
| customer | `features/support/presentation/customer_care_pages.dart` | 17 |
| customer | `features/sell/presentation/my_listings_page.dart` | 14 |
| customer | `features/my/presentation/my_page.dart` | 11 |
| customer | `features/auth/presentation/sign_in_page.dart` | 10 |
| customer | `features/sell/presentation/sell_widgets.dart` | 9 |
| customer | `features/buy/presentation/product_detail_page.dart` | 8 |
| customer | `features/owned/presentation/owned_pages.dart` | 8 |
| customer | `features/owned/presentation/viewers.dart` | 8 |
| customer | `design/components/data_display.dart` | 7 |
| customer | `design/components/navigation.dart` | 7 |
| customer | `features/auth/presentation/session_pages.dart` | 7 |
| customer | `features/sell/presentation/sell_hub_page.dart` | 7 |
| customer | `design/components/buttons.dart` | 6 |
| customer | `design/components/selection.dart` | 6 |
| customer | `features/my/presentation/account_pages.dart` | 6 |
| customer | `features/sell/presentation/listing_wizard_page.dart` | 6 |
| customer | `features/team/presentation/team_page.dart` | 6 |
| customer | `design/components/payment.dart` | 5 |
| customer | `features/buy/presentation/buy_page.dart` | 5 |
| customer | `features/buy/presentation/report_sheet.dart` | 5 |
| customer | `features/sell/presentation/destinations_page.dart` | 5 |
| customer | `features/auth/presentation/step_up_sheet.dart` | 4 |
| customer | `features/home/presentation/home_page.dart` | 4 |
| customer | `design/components/account.dart` | 3 |
| customer | `design/components/inputs.dart` | 3 |
| customer | `design/components/overlays.dart` | 3 |
| customer | `features/messages/presentation/message_box_page.dart` | 3 |
| customer | `features/my/presentation/balance_record_page.dart` | 3 |
| customer | `features/my/presentation/behaviour_page.dart` | 3 |
| customer | `features/my/presentation/history_pages.dart` | 3 |
| customer | `features/my/presentation/review_sheet.dart` | 3 |
| customer | `features/sell/presentation/my_products_page.dart` | 3 |
| customer | `features/shared/screen_parts.dart` | 3 |
| customer | `app/shell.dart` | 2 |
| customer | `design/components/feedback.dart` | 2 |
| customer | `design/components/surfaces.dart` | 2 |
| customer | `features/buy/presentation/buy_confirmation_sheet.dart` | 2 |
| customer | `features/sell/presentation/add_destination_page.dart` | 2 |
| customer | `features/buy/presentation/reviews_page.dart` | 1 |
| customer | `features/my/presentation/milestones.dart` | 1 |
| customer | `features/shared/record_list.dart` | 1 |
| customer | `features/team/presentation/commission_history_page.dart` | 1 |
| admin | `features/generic_pages.dart` | 19 |
| admin | `features/control_pages.dart` | 18 |
| admin | `features/record_pages.dart` | 10 |
| admin | `features/user_pages.dart` | 9 |
| admin | `features/dashboard_page.dart` | 7 |
| admin | `design/widgets.dart` | 6 |
| admin | `features/shell.dart` | 6 |
| admin | `features/app.dart` | 4 |
| admin | `features/recovery_page.dart` | 4 |
| admin | `features/flow_steps.dart` | 3 |
| admin | `features/sign_in_page.dart` | 3 |

## Appendix 3. Decision citation register

Counts of each decision's ID in source. A citation is a lead for review, not proof. A zero is not a defect: many decisions are structural, superseded or device records. **D-097 is the only substantive owner decision confirmed unbuilt.** D-108 was added during this audit.

| ID | Decision | Backend | Migrations | Backend tests | Customer | Customer tests | Admin app | Admin web |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| D-001 | Monorepo layout | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-002 | Mobile framework: Flutter (Dart), Android first | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-003 | Backend stack details | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-004 | Security posture vs the "E2EE / custom API gateway" directive | 1 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-005 | Authentication and sessions | 12 | 1 | 2 | 5 | 0 | 1 | 0 |
| D-006 | Canonical order state machine | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-007 | Money, rates, reward units, rounding, behaviour points | 6 | 0 | 1 | 0 | 0 | 0 | 0 |
| D-008 | Ledger-first data model with enforced immutability | 4 | 2 | 3 | 0 | 0 | 0 | 0 |
| D-009 | Super-admin "overwrite" implemented as a set-to-target adjustment | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-010 | Support message edits create revisions | 9 | 2 | 1 | 1 | 0 | 0 | 0 |
| D-011 | Super Admin bootstrap and recovery | 2 | 1 | 1 | 0 | 0 | 0 | 0 |
| D-012 | Admin recruitment by invitation and approval | 8 | 1 | 3 | 0 | 0 | 0 | 2 |
| D-013 | Admin web application | 4 | 0 | 1 | 1 | 0 | 0 | 1 |
| D-014 | Asynchronous jobs and timers | 4 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-015 | Resale capacity model configuration and lifecycle | 3 | 0 | 1 | 0 | 0 | 0 | 0 |
| D-016 | Discovery and search | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-017 | V1 transaction verification = manual review adapter | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-018 | UTR uniqueness and evidence reuse detection | 1 | 1 | 0 | 0 | 0 | 0 | 0 |
| D-019 | On-device protection of Owned Things | 0 | 0 | 0 | 5 | 0 | 0 | 0 |
| D-020 | Search technology | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-021 | Infrastructure as code and environments | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-022 | No long-lived credentials | 3 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-023 | Identifier formats | 2 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-024 | Referral sequencing and accountability evaluation | 3 | 0 | 1 | 0 | 0 | 0 | 0 |
| D-025 | Database organization and tamper-evident audit | 4 | 2 | 0 | 0 | 0 | 0 | 0 |
| D-026 | Notification channel policy | 1 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-027 | Phone-number protection | 8 | 1 | 1 | 0 | 0 | 0 | 0 |
| D-028 | Rate limiting and abuse control | 1 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-029 | Order locking via database constraints | 0 | 1 | 0 | 0 | 0 | 0 | 0 |
| D-030 | Reward override permissions | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-031 | Consumer capabilities vs staff RBAC | 9 | 0 | 2 | 0 | 0 | 0 | 0 |
| D-032 | Configuration classes | 10 | 1 | 0 | 0 | 0 | 0 | 0 |
| D-033 | Transactional outbox | 4 | 1 | 0 | 0 | 0 | 0 | 0 |
| D-034 | Upload scanning and media isolation | 12 | 3 | 2 | 0 | 0 | 0 | 0 |
| D-036 | Provisional seller settlement record from order creation | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-037 | Reward ledger rows are written only at finalization | 4 | 1 | 1 | 0 | 0 | 0 | 0 |
| D-035 | Naming: `license` in code, "licence" in UI | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-038 | Phase 1 engineering specifics | 5 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-039 | Super-admin adjustments: set-to-target or delta, and "delete" hides fr | 12 | 2 | 0 | 0 | 0 | 0 | 0 |
| D-040 | 1 reward point = ₹1, stored exactly, shown with two decimals | 8 | 0 | 5 | 0 | 0 | 0 | 0 |
| D-041 | Phase 2 engineering specifics | 4 | 3 | 1 | 1 | 0 | 0 | 0 |
| D-042 | Session token lifetimes, and device binding kept under D-004 | 10 | 3 | 3 | 4 | 0 | 0 | 0 |
| D-043 | Username rules | 17 | 3 | 4 | 6 | 1 | 0 | 0 |
| D-044 | Consumer authentication is OTP-only in V1 | 5 | 0 | 1 | 0 | 0 | 0 | 0 |
| D-045 | Phase 3 engineering specifics | 3 | 0 | 1 | 2 | 0 | 0 | 0 |
| D-046 | P0→P3 audit fixes and tracked follow-ups | 3 | 0 | 3 | 0 | 0 | 0 | 0 |
| D-047 | Phase 4 engineering specifics | 35 | 7 | 10 | 3 | 0 | 0 | 0 |
| D-048 | P4 prerequisites: upload pipeline, policies, licence types, categories | 22 | 4 | 8 | 1 | 0 | 0 | 0 |
| D-049 | P5 prerequisites: listings, capacity, discovery, price limits, licence | 37 | 16 | 20 | 7 | 2 | 0 | 0 |
| D-050 | Licence-type code registry and proposed V1 codes | 2 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-051 | P5 go-ahead: pooled capacity, licence types and fail-closed controls | 10 | 4 | 5 | 1 | 1 | 0 | 0 |
| D-052 | Phase 5 engineering specifics | 6 | 0 | 2 | 2 | 0 | 0 | 0 |
| D-053 | Rate results round down to the paisa | 12 | 3 | 9 | 0 | 0 | 0 | 0 |
| D-054 | Capacity deficits carry forward; over-commitment and seller overpaymen | 17 | 3 | 4 | 0 | 0 | 0 | 0 |
| D-055 | Canonical order state machine | 32 | 5 | 14 | 0 | 0 | 0 | 0 |
| D-056 | Order timers and deadlines | 21 | 5 | 9 | 0 | 0 | 0 | 0 |
| D-057 | No platform fee in V1 | 8 | 3 | 2 | 0 | 0 | 0 | 0 |
| D-058 | V1 payment verification is manual staff verification only | 14 | 2 | 2 | 0 | 0 | 0 | 0 |
| D-059 | When the seller never submits the required evidence | 16 | 1 | 3 | 0 | 0 | 0 | 0 |
| D-060 | Automatic buyer ↔ seller evidence matching, staff only on problems | 34 | 9 | 8 | 0 | 0 | 0 | 0 |
| D-061 | The provisional seller settlement record | 16 | 2 | 5 | 0 | 0 | 0 | 0 |
| D-062 | P6 prerequisite answers | 41 | 15 | 6 | 3 | 0 | 0 | 0 |
| D-063 | Phase 6 engineering specifics | 0 | 0 | 3 | 0 | 0 | 0 | 0 |
| D-064 | Remaining P6 owner decisions and V1 policy values | 13 | 9 | 4 | 1 | 0 | 0 | 0 |
| D-065 | P6 review: resale-capacity credits, product-scoped overrides, V1 uploa | 25 | 12 | 10 | 4 | 1 | 0 | 0 |
| D-066 | Over- and underpayment are never added or deducted automatically | 5 | 0 | 4 | 0 | 0 | 0 | 0 |
| D-067 | The strict V1 upload allowlist; Q-040 in-flight terms; Q-039 implement | 17 | 7 | 19 | 9 | 0 | 0 | 0 |
| D-068 | A payment mismatch is held; staff review opens only on an explicit hel | 19 | 0 | 12 | 0 | 0 | 0 | 0 |
| D-069 | Referral attribution by confirmed deep link; Level-B privacy; referral | 28 | 1 | 9 | 6 | 1 | 0 | 0 |
| D-070 | The first-1000-users promotional bonus | 13 | 3 | 2 | 3 | 0 | 0 | 0 |
| D-071 | Owned Things: online authorization, and no offline viewing in V1 | 14 | 2 | 3 | 12 | 0 | 0 | 0 |
| D-072 | Reward display (C-014) and licence certificates | 23 | 1 | 3 | 5 | 0 | 0 | 0 |
| D-073 | The first-1000 promotion: what earns a slot, and freezes and bans | 13 | 7 | 3 | 2 | 0 | 0 | 0 |
| D-074 | Phase 7 engineering specifics | 15 | 2 | 5 | 0 | 0 | 0 | 0 |
| D-075 | The first-1000 bonus is granted in the transaction that accepts the fi | 4 | 4 | 3 | 0 | 0 | 0 | 0 |
| D-076 | P8 owner decisions: referral accountability, behaviour points, false U | 95 | 22 | 30 | 8 | 1 | 0 | 1 |
| D-077 | Phase 8 engineering specifics | 13 | 4 | 8 | 0 | 0 | 0 | 0 |
| D-078 | P9 owner decisions: refunds, the automatic amount-mismatch review, the | 68 | 11 | 13 | 15 | 8 | 0 | 0 |
| D-079 | Phase 9 engineering specifics | 26 | 1 | 7 | 2 | 0 | 0 | 0 |
| D-080 | The owner's final P9 rules: two staff roles, no second approval, the s | 72 | 13 | 43 | 7 | 0 | 0 | 0 |
| D-081 | The final P9 rules: engineering specifics | 5 | 1 | 4 | 0 | 0 | 0 | 0 |
| D-082 | Super Admin identity, authentication and recovery | 39 | 8 | 11 | 0 | 0 | 3 | 4 |
| D-083 | P10 scope: ADMIN recruitment without permissions, hiding override reco | 34 | 6 | 10 | 0 | 0 | 3 | 6 |
| D-084 | Two capacity mechanisms (Method 1: recorded adjustment; Method 2: priv | 25 | 2 | 6 | 5 | 0 | 1 | 2 |
| D-085 | Reward-rate overrides never exceed the global maximum; SUPER_ADMIN may | 12 | 2 | 2 | 0 | 0 | 0 | 2 |
| D-086 | The per-user read limit for authenticated consumer GETs | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-087 | Phase 10 engineering specifics: the admin API, staff identity and the  | 22 | 1 | 3 | 0 | 0 | 0 | 0 |
| D-088 | P11 UI design approved and frozen: "Cyprus Clay" | 0 | 0 | 0 | 5 | 1 | 1 | 0 |
| D-089 | Consumer app distribution: APK only, no Google Play Store | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-090 | P11 foundation engineering specifics: the Flutter consumer app | 0 | 0 | 0 | 15 | 0 | 0 | 0 |
| D-091 | B6: the per-IP limit on `/v1/auth/refresh` | 0 | 0 | 2 | 0 | 0 | 0 | 0 |
| D-092 | P11 consumer authentication: client specifics and the local Firebase A | 0 | 0 | 0 | 7 | 3 | 0 | 0 |
| D-093 | P11 authentication: physical-device verification (debug only) | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-094 | P11 HOME and BUY: client specifics and the D-4/D-5 boundaries | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-095 | P11 HOME and BUY: physical-device verification (debug only) and two ow | 0 | 0 | 0 | 2 | 1 | 0 | 0 |
| D-096 | P11 SELL CORE: client specifics, API-driven flow order and the D-3/D-4 | 0 | 0 | 0 | 4 | 0 | 0 | 0 |
| D-097 | Automatic approval of new products when the automatic checks pass; res | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-098 | P11 TEAM + MY CORE: client specifics and the boundaries of the gate | 0 | 0 | 0 | 3 | 6 | 0 | 0 |
| D-099 | Owned Things delivery, offline viewing, the server copy's lifecycle an | 23 | 1 | 7 | 33 | 5 | 0 | 0 |
| D-100 | P11 G2 Customer Care and its floating button: client specifics | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-101 | P11 G3 Message Box: client specifics, and the C-8 section filter still | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-102 | C-8 amended for V1: one Message Box list; direct Customer Care replies | 8 | 0 | 2 | 9 | 5 | 0 | 0 |
| D-103 | Combined G1–G3 device check: three defects fixed, the corrected build  | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-104 | G1, G2 and G3 device gates closed by owner decision | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-105 | Phase 11A owner decisions | 4 | 1 | 2 | 0 | 0 | 9 | 0 |
| D-106 | Phase 11A engineering specifics: the Android Super Admin session and a | 9 | 1 | 1 | 0 | 0 | 3 | 0 |
| D-107 | Phase 11A workspace redesign: client specifics | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
