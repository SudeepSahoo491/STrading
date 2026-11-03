# Pre-Phase-12 complete product acceptance report

Date: 2026-11-02. Integrated tree `D:\STrading-p11a-worktree`, branch `feature/p11a-super-admin-app`, HEAD `b2887ac`. Nothing was committed, pushed or merged. Phase 12 has not started.

This report adds to `docs/testing/PRE_PHASE_12_END_TO_END_ACCEPTANCE_REPORT.md` and `docs/reports/P11_PAYMENT_FLOW_RECOVERY_REPORT.md`, which stay as they are. It covers the owner's pre-Phase-12 recovery command. Every result below names how it was checked: **automated test**, **live local stack**, **source review** or **pending phone check**. No physical-device result is claimed in this report: no phone was connected during this work.

## A. Executive summary

| Area | Status |
|---|---|
| Phases 1–10 | PASS (merged earlier; re-run test suites pass, below) |
| Phase 11 (customer app) | PASS WITH LIMITATIONS: automated tests pass; phone checks pending; release items open |
| Phase 11A (Super Admin app) | PASS WITH LIMITATIONS: automated tests pass; phone checks pending |
| Payment system | Built and tested on the local stack and in tests. Matching is evidence consistency, never bank confirmation |
| Seller late evidence | Built (D-119): 12 h deadline, 16–64 h late window, always reviewed |
| Maintenance mode | Built (D-119): backend, customer app, admin web, Super Admin app |
| Re-saved screenshots | Fixed: 0 of 10 real screenshots held (was 3) |
| Play Integrity | Researched; recommendation recorded; owner decision in Phase 12 |
| Referral link | Phase 12 (needs the owner's domain); existing referral codes unchanged |

**Final decision: READY FOR OWNER PHONE VERIFICATION.** It is not ready for Phase 12. Remaining before Phase 12:
- the owner's phone checks (section P);
- the owner decisions in section S;
- the separate Git task.

## B. Documentation recovery

The documents read for this task were:
- `CLAUDE.md`, `DECISIONS.md` (D-001 to D-119) and `ASSUMPTIONS_AND_OPEN_QUESTIONS.md`;
- `API_CONTRACT.md` and `UI_SPEC.md`;
- the security model sections on integrity;
- the P11 design specifications (state, screen and design system) for the maintenance screen;
- the earlier acceptance and payment recovery reports.

The full inventory of `docs/` and the P4 handoff comparison are in the earlier end-to-end acceptance report (section B there). Not done again here: a line-by-line re-read of every older document. That report lists them.

**Superseded or amended by D-119:**
- **D-056 and D-059:** the seller can now send late evidence only inside the window.
- **D-060:** re-saving is a warning only.
- **D-068:** late evidence opens review without a help request.
- **D-118:** screenshots are also held while a case or a ticket about the order is open.
- **Q-063:** partly resolved by maintenance mode.

The old entries are kept, and D-119 records the effective rules.

## C. Phase-by-phase results

| Phase | Evidence | Status |
|---|---|---|
| P1 foundation | Full backend suite 1,511 passed, 0 failed, 22 skipped (2026-11-02); ruff, mypy (371 files), OpenAPI check; gitleaks no leaks | PASS |
| P2 database | Migration reversibility test, ORM ↔ schema test, 39/39 database semantic checks (earlier run) | PASS |
| P3 identity and sessions | `test_auth_sessions` including the anonymous and forged-caller sweep over every route | PASS |
| P4 products and uploads | Products and media tests; Linux media image 90/90 | PASS |
| P5 listings and capacity | Listing tests | PASS |
| P6 orders and payments | Orders, timers, matching, finalization and property tests | PASS |
| P7 referrals and Owned Things | Referral and Owned Things tests | PASS |
| P8 behaviour and fraud | Behaviour and fraud tests | PASS |
| P9 support, refunds and notifications | Support, refund and projector tests | PASS |
| P10 admin API and web | Admin tests; admin web 18/18, type-check, lint, build | PASS |
| P11 customer app | Flutter tests 532/532 and analyzer; phone checks pending | PASS WITH LIMITATIONS |
| P11A Super Admin app | Flutter tests 114/114 and analyzer; phone checks pending | PASS WITH LIMITATIONS |

## D–F. Apps and backend

* **Control register:** `docs/testing/CONTROL_REGISTER.md` lists 230 controls with IDs: 147 in the customer app and 83 in the Super Admin app. Widget tests name 135 of them. Device column: pending for all.
* **Super Admin access:**
  - Every Super Admin operation goes through the admin API with step-up.
  - The catalog test checks two things. Every admin operation has a place in the app, and the app calls no operation the contract lacks.
  - Consumer tokens never reach the admin API (P10).
* **Backend validation:**
  - The consumer route sweep: every protected route refuses anonymous and forged callers; the public routes are listed in the test.
  - Idempotency keys apply on money, evidence and staff decisions.
  - The state machine is enforced in code and by a database trigger.

## G. Payment system

| Step | What exists | Checked by |
|---|---|---|
| Route choice and order creation | Buyer picks Bank, UPI or QR; the backend picks a healthy destination and freezes the instruction | Order tests; live stack (earlier) |
| 29-minute window | Server clock; expiry job; the buyer cannot extend it | Timer tests |
| Buyer evidence | Signed upload bound to order, user and role; scan, hash, OCR, integrity; versions kept | Evidence tests |
| Matching | 20 controls; only a full pass completes; the amount-only case opens review | Matching unit tests, Linux image |
| Mismatch | Held in `VERIFYING`, no money or capacity change; "Ask for help" opens review | Timer and property tests |
| Seller evidence on time (< 12 h) | As before | Timer tests |
| 12 h | Settlement frozen, −2 points, notice; once only | `test_the_pdf_schedule_with_the_floor_and_the_red_flag` |
| 12–16 h | Seller evidence refused with the time it opens; app shows it | `test_the_seller_window_boundaries`, app test |
| 16–64 h | Late evidence accepted, then a Super Admin case opens at once | `test_late_evidence_goes_to_super_admin_and_the_settlement_stays_frozen` |
| 64 h | Window closed; one case opens; both parties notified; penalty steps continue | `test_a_closed_window_opens_one_case_and_the_steps_continue` |
| Manual settlement resolution | The existing VERIFY decision: amount received, reason, step-up, idempotent, audited, one finalization transaction. D-059: never without seller evidence. STrading only freezes its own settlement record, never money in a bank | Review tests |
| Behaviour floor | 4.0 floor; one intervention case; no deduction below the floor | Timer test |
| Paid after expiry | Order stays ended; "I paid. Ask for help" opens a linked ticket; the app says STrading cannot reverse a bank transfer | App test |

Boundary minutes tested: 11:59, 12:00, 12:01, 15:59, 16:00, 16:01, 63:59, 64:00 and 64:01. The submission itself is checked again, so an upload granted in time cannot be used after the window.

## H. Scenario coverage

The scenario tests are the order-state property walk (random walks over every allowed action, checking that nothing is finalized without completion), the timer and boundary tests, and the matching unit tests (each mismatch kind separately). A complete written scenario register for every control and state in §5.2 was **not** produced in this task. The order and payment scenarios are covered as listed above. The rest rely on the existing tests and the phone checks.

## I. Moderation and Customer Care

Unchanged from D-118. A product report reaches the Super Admin queue. An upheld report can block the product: its listings are cancelled, the seller gets the reason and the capacity returns. Covered by `test_product_reports`. Tickets linked to an order now also keep that order's screenshots (D-119 item 4).

## J. Database

Alembic head: `0024_seller_late_window`, which adds version 2 of the seller-timeout policy only (append-only table, no schema change). The reversibility test covers it. The local database was upgraded by the stack's migration job, and version 2 shows 16 h and 48 h.

## K. Security

The new public route `/v1/config/public` returns only `{active, message, since}`. It is served from a cache that is refreshed at most every 5 seconds, so traffic there cannot load the database.

Only SUPER_ADMIN, with step-up, can change maintenance; it uses the existing capability `config.manage`.

The maintenance middleware cannot lock out staff: the admin API never has it.

Findings: none new.

Accepted risk: a heavily recompressed screenshot (JPEG quality below 50) gets no error-level analysis, as recorded in D-119 item 3.

## L. Maintenance mode

* **Admin control:**
  - Built in Configuration in the admin web, and in the Super Admin app with a history tab.
  - Each change needs on/off, the message users will see and a reason.
  - Every change is a new version with who and when, plus an audit entry.
* **Backend (engineering default, D-119 item 5):**
  - Refuses new business with `503 MAINTENANCE_MODE` and the message.
  - Reads and running orders continue, and workers keep running.
  - If the state cannot be read, the API stays open.
* **Customer app:**
  - The full-screen notice uses the design system's maintenance tile, with the server's text, "Try again" and "Open my orders".
  - It re-reads when the app returns to the foreground.
  - A refused action shows the server's text.
* **Tests:**
  - `test_owner_rules_d119.py`: refuse, allow running orders, versioned history, a message needed to switch on, and the allow-list.
  - The app's maintenance tests: notice, finishing an order, no notice when off or unreadable, and the error text.

## M. OCR, image integrity and the LLM question

| Measure | Result | Source |
|---|---|---|
| Owner's 10 real screenshots, held by the image check alone | **0 of 10** (was 3; the 3 now show `RE_ENCODED_FROM_JPEG (WARNING)`) | Linux media image, 2026-11-02 |
| Real screenshots read (amount, UTR, date, time) | 10 of 10, unchanged by this task (OCR was not changed) | Earlier run, D-115 |
| Generated screenshots, wrong amount | 0 of 400 (earlier run) | D-115 battery |
| Edited region in a re-saved screenshot | Still `SUSPICIOUS` | `test_a_warning_does_not_hide_an_edit` |

Real buyer-and-seller **pairs** were not available: only single screenshots exist. The pair test needs pairs from real orders, so it remains to do. Synthetic and real results are kept apart.

**LLM recommendation: not justified now.** On the measured results, the current OCR misread nothing on the real set. An LLM cannot prove a screenshot is genuine, and it would need paid GPU hosting. Decide again after real pairs are tested.

## N. Play Integrity

Sources reviewed:
- [Integrity verdicts](https://developer.android.com/google/play/integrity/verdicts)
- [Setup](https://developer.android.com/google/play/integrity/setup)

For an APK that is not on Google Play:
- **App and licence verdicts:** the app check answers `UNRECOGNIZED_VERSION` and the licence check `UNLICENSED` or `UNEVALUATED`. Both would reject genuine users.
- **Device verdict:** `MEETS_DEVICE_INTEGRITY` still works on certified phones with Google Play services.
- **Quota:** 10,000 requests a day by default, and no increase is possible off Play.

**Recommendation (D-119 item 7):** defer to Phase 12, and then use only the device verdict, as a risk signal, never as a block. Nothing was integrated or configured.

## O. Branding and startup

Unchanged in this task. The light launch screen, the official icon and the opening look were done earlier; they are phone check 10 in the earlier report.

## P. Android builds and the phone test

Debug builds for the local stack (no release build, no signing key):

| App | APK | SHA-256 (first 16) |
|---|---|---|
| Customer | `D:\STrading-p11a-worktree\mobile\build\app\outputs\flutter-apk\app-debug.apk` | `6cd9764304856249` |
| Super Admin | `D:\STrading-p11a-worktree\super-admin-mobile\build\app\outputs\flutter-apk\app-debug.apk` | `b0daec54c9d6d176` |

**Physical device:** none verified in this task, because no phone was connected. **Emulator:** none used. **Automated:** as listed above.

Owner phone checks: the 13 in the earlier report, plus these:

| # | Check | How |
|---|---|---|
| 14 | Maintenance on | Super Admin, Configuration: turn on with a message. The customer app shows the notice; "Open my orders" opens Purchases; a new Buy is refused with the message. Turn it off and the app works again |
| 15 | Seller late window | Staff move a test order's clock (local only). Seller sees "You can send late evidence from…", then can send it; Super Admin sees a case with `LATE_SELLER_EVIDENCE` |
| 16 | Paid after expiry | Let a test order expire; buyer taps "I paid. Ask for help"; a ticket linked to the order appears in Customer Care and in Super Admin |
| 17 | Re-saved screenshot | Pay a test order with a re-saved screenshot; it is not held for that alone; Super Admin sees the warning |

## Q. Documentation updated

- `DECISIONS.md`: D-119.
- `API_CONTRACT.md`: the maintenance endpoints and error, and `/v1/config/public`.
- `UI_SPEC.md`: the maintenance notice and the late window.
- `SECURITY_MODEL.md`: the Play Integrity recommendation.
- `ASSUMPTIONS_AND_OPEN_QUESTIONS.md`: Q-063 and Q-064.
- `docs/testing/CONTROL_REGISTER.md`.
- This report.
- The OpenAPI contracts were regenerated.

## R. Git preservation

- **Branch and changes:** `feature/p11a-super-admin-app` at `b2887ac`. All changes are uncommitted and nothing is staged.
- **Worktrees:** `D:/STrading` (backup) and `D:/STrading-p11a-worktree`, plus the security-fix worktrees, untouched.
- **Git operations:** no commit, push, merge, rebase, reset, stash, clean or branch deletion.
- **Never stage:** `P4_HANDOFF.md`, `STrading.pdf`, `docs/reference/little_ui_example/`.

**Note for the owner:** running the formatter in `super-admin-mobile/` re-wrapped the lines of 26 files. Only line breaks changed. Behaviour is unchanged: analyzer clean, 114/114 tests. The folder is not in Git yet and had no formatter setting, so the exact old layout cannot be restored. It is now formatted at width 120, like the customer app.

## S. Owner decisions still open

1. Maintenance: which writes stay open (the default list in D-119 item 5), and "Open my orders" on the notice.
2. Editor metadata as a warning only (D-119 item 3 reading of "metadata changes alone").
3. Play Integrity under APK-only (D-119 item 7), and release signing: Phase 12.
4. Referral domain (D-6): Phase 12.
5. The items still open from the earlier report: Q-070, Q-067, Q-066, Q-068, Q-069, Q-022, Q-053, Q-057 and C-002.
