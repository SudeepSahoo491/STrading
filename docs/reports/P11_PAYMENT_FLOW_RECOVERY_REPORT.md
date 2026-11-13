# P11 payment flow recovery report

*Written for the owner and anyone reviewing the buy and payment workflow before phone acceptance.* Status at 2 November 2026. Everything ran on the local isolated stack `strading-p11a` with test accounts and invented bank details. No real payment was made and no cloud system was touched. Nothing is committed.

**Status: one full purchase has been completed from the owner's phone, through the real backend, OCR and workers.** Order `ORD-Z75MDASHHQ8F`: UPI chosen on the phone, screenshot uploaded through the system picker, independent seller evidence sent by script, result `MATCHED` with no reasons, order completed, item in Owned Things, with no staff involved.

**Seller side on the phone, order `ORD-398GV1GD7S69`:** the bar appeared on HOME and SELL with the product, ₹1,000 and "Buyer has paid. Submit your UTR and screenshot". The seller entered the UTR and screenshot only. OCR read ₹999.66 at 96% confidence, which proved D-111 and D-112 together: result `MATCHED`, order and settlement completed.

**Still not checked on the phone:** the Bank and QR payment pages, refunds, a held order and asking for help, and Super Admin review. Delivery of the bought item was not pressed. The seller-completed message fix is server-side and covered by tests, not re-read on the phone.

**A defect only the phone found:** Continue to payment failed with "Something went wrong" because the new order calls did not send the integrity token, and the server answered 403. Fixed, with the header now asserted in a test.

**Simultaneous buyers, live:** three rounds of six customers pressing at the same instant, with responses 81–184 ms. Each round had exactly 1 winner and 5 "Order already locked." answers. The database also holds a unique index, `uq_orders_listing_id_open`, allowing one open order per listing.

## 1. Existing P6 code recovered

No payment code was missing from the backend. Migration `0008_orders_payments`, the order state machine, the encrypted destination vault, signed evidence upload, OCR, integrity analysis, matching, review, settlement and finalization were all present and passing. Migration 0008 was not touched.

## 2. Reused without rewriting

`POST /v1/orders`, `GET /v1/orders/{id}`, evidence uploads, buyer and seller evidence, cancel, payment not received, verification request, additional evidence, refunds, `order-jobs`, `media.ocr`, `payments.matching`, `payments.verification`, finalization, and every Admin API review route.

## 3. Missing backend features, now added

| Change | Why |
|---|---|
| `GET /v1/legal-documents/{document_type}` | The Terms and Privacy text had no route (D-1) |
| Policy `legal.documents` | Stores the owner's text, append-only |
| `ORDER_ALREADY_LOCKED`, "Order already locked." | Owner's requirement, on the listing page and on a lost race |
| `next_action`, `lock_expires_at` on order rows | The active-order strip needs them (D-4) |
| `seller_evidence_deadline` | The seller countdown (D-3) |
| `settlement_status` for the seller | D-4 |
| `review_case_id` | The app could not reach the additional-evidence route without it |

## 4. Missing customer-app features, now added

The app never called `POST /v1/orders`: Buy stopped at a placeholder from the first BUY commit, `a4da055`. A search of every branch found no earlier payment screen. Added:

- Terms gate, reader and acceptance, with "Not now" removed.
- The payment-method selector and **Continue to payment**.
- The order screen, driven only by `next_action`: countdown, Bank, UPI and QR instructions with copy, timeline, pending panel, penalty panel, cancel, ask for help, remaining payment.
- Buyer and seller evidence, additional evidence, payment not received.
- Refund list and detail, with seller refund evidence.
- The active-order strip on HOME, BUY and SELL, and order links from HOME, Purchases, Sales and the Sell hub.

## 5. Super Admin integration

No gap found. The app already calls the real Admin API, and the case screen shows each party's typed values, OCR readings and integrity signals, the evidence file, and the decision and request-evidence actions. The live test proved a case reaching staff and a rejection. The app itself was not rebuilt for this work.

## 6. D-5 resolution

Resolved by **D-110**, in favour of D-062: the buyer chooses first, and no tabs appear after the order exists. Terms, the removal of "Not now" and locked-listing behaviour are **D-109**. **D-111** removes the seller's typed amount, and **D-112** allows a shortfall under one rupee. Earlier entries stay as written.

## 7. API contract changes

All additive; see `docs/API_CONTRACT.md`. One changed error: another buyer's lock now answers `ORDER_ALREADY_LOCKED`, not `LISTING_UNAVAILABLE`. Both are 409. A buyer's own listing still answers `LISTING_UNAVAILABLE`.

## 8. Database changes

`0017_legal_documents` inserts one policy row. `0018_seller_amount_from_ocr` lets a seller's typed amount be empty, keeps a buyer's required by a new check constraint, and adds a `verification.matching` version with `amount_tolerance_paise` 99.

## 9. Payment route selection flow

1. `payment_routes` lists only routes with a usable destination: active, attached to the listing, and for QR a file that passed checks.
2. The buyer chooses one and presses Continue to payment.
3. The app sends the listing and route only.
4. In one transaction the server locks the listing, picks the first healthy destination in the listing's order, and freezes the instruction.
5. If the route has gone, no order is created, and the choices refresh with nothing selected.

## 10. Evidence pipeline

Unchanged. The app asks for a signed upload bound to the order and role, then sends the typed UTR, the typed amount, the frozen route and the upload ID. The server scans, hashes, reads and analyses the file. The amount is never pre-filled. Replacements create new versions. Files are private, and these screens block screenshots.

**Local finding.** Published `uploads.rules` had no payment groups, so evidence would have failed closed. The cause was my own media test publishing a narrower test policy. A new version restored the groups locally. The live test was not a false pass: it ran after this fix. Any run of `tests/e2e -m media_e2e` against a shared stack repeats this, and also replaces `consent.requirements`.

## 11. OCR and image integrity

Server-side only, with Tesseract 5.5. Current policy `verification.matching` has OCR confidence 60, integrity review score 20 and block score 40. Typed and OCR values are stored apart, and customers see neither readings nor scores.

## 12. UTR matching rules

The D-060 controls in `payments.matching`, with two owner changes. The seller's amount is now the confident OCR reading (D-111), and an unreadable amount holds the order. Amounts may be up to 99 paise below the expected amount (D-112); overpayment has no allowance, and UTR, date, time, route and every fraud control must still pass. **The matcher compares typed and OCR values; this is not bank confirmation.** No bank or provider is contacted.

Live result: evidence with bank wording and the right date gave `MATCHED`, no reasons, automatic completion.

## 13. Fraud and anti-collusion checks

Unchanged and covered by the existing integration suites: repeated UTR, reused evidence, self-trade, related accounts, circular trading, and account status. They were not separately re-staged live in this task.

## 14. Order states

No state was added. `VERIFIED` stays a history entry inside finalization. "Payment Successful" appears nowhere in the app.

## 15. Seller evidence timer

Unchanged. The deadline shown is `seller_evidence_clock_started_at` plus the versioned `freeze_after_hours`. The timer tests passed. No 12-hour wait was run live.

## 16. Super Admin roles and review flow

SUPER_ADMIN decides every case, with step-up and audit. See section 20 for the assignment conflict.

## 17. Tests executed and exact results

| Check | Result |
|---|---|
| Customer app: format, analyze, tests | Clean except 1 style note in a test; **524 of 524** |
| Super Admin tests | 114 of 114; no code change since |
| Backend ruff, mypy | Clean, 365 files |
| Order, evidence and verification suites after the last change | 58 passed |
| Order lock, order fields, legal text | Passed in focused runs |
| Full backend suite, final run | **1,459 passed, 0 failed**, 22 skipped |
| An earlier full run | Hung at about 24% for roughly five hours and was stopped. The rerun on the same code did not hang, and the cause is unknown |
| Owner's 10 real screenshots (5 apps) against an answer key | Amount, UTR, date and time: 10 of 10 each, up from 1 of 10 for amounts |
| 400 generated size cases, ₹20 to ₹10,00,000 | 387 read right, 13 held, none wrong. The 13 are small-amount layouts, and each size from ₹5,000 upwards read 16 of 16 except a plain ₹7348 (14 of 16) |
| Wrong-order attack on those 400 | **0** passed, for smaller or larger payments (D-115) |
| Rupee sign pixel check | 0 of 3,120 digits in 26 fonts taken for the sign; the sign missed only in 1 font, which holds |
| 35 fraud and mismatch scenarios through real OCR | 33 right; every fraud case held for its correct reason; 2 genuine payments falsely held by the image check |
| Earlier run | 2 failed: route inventories missing the new route. Fixed before the final run |
| The 22 skips | Windows has no ffmpeg or Tesseract. Earlier in this work 61 media tests and 10 live-pipeline tests passed in Linux; 2 worker tests were not run |
| Live workflow script | 50 checks: 48 passed, 2 did not |
| Live exact match, rerun | 4 of 4, `MATCHED` |

**The two live misses.** One was my script comparing a list in the wrong order. The other was correct product behaviour: my fake screenshot said UPI on a Bank order and carried yesterday's date, so the matcher held it. That order, `ORD-A3228VAK6JG9`, is still held in `VERIFYING`. The list-order fix was not re-executed against the live stack.

**Proved live:** Bank instruction frozen, an unoffered route creates nothing and is not swapped, a client amount refused, another customer gets 404, the seller's view masked, seller evidence before the buyer's refused, malformed UTR refused, the 12-hour deadline, cancel refused after evidence, a locked listing leaving BUY, the QR image opening through a signed link, cancel returning a listing, a mismatch held with the exact message, no staff case until help is requested, the worker opening review, typed and OCR values shown to staff, a rejection creating no entitlement and releasing the listing, and a sold listing never returning.

**Not run live, covered only by existing automated suites:** duplicate idempotency keys, malware fixture, oversized files, destination limits, removal while in use, self-trade and related-account signals, overpayment and underpayment, timer events, failed finalization rollback. **Not run at all:** a seller changing destinations during a live order.

## 18. Database before and after

| | Start of audit | Now |
|---|---|---|
| Orders | 6 | 10: 4 completed, 4 cancelled, 1 rejected, 1 held |
| Customers | 18 | 38, from the media tests |
| Audit rows | 656 | 969, 0 hash mismatches |

39 valid consistency checks are clean. The exact-match order holds exactly 1 licence, 1 owned item, 1 payment, 1 capacity lot, 2 reward entries, a completed settlement and a sold listing. The outbox check still counts undispatched rows, which is expected until Pub/Sub.

## 19. APK locations

Debug builds for the local stack, no release signing.

| App | Path | SHA-256 starts | Phone |
|---|---|---|---|
| Customer | `D:\STrading-p11a-worktree\mobile\build\app\outputs\flutter-apk\app-debug.apk` | `6db5fcd7f18da89c` | Installed, main profile only |
| Super Admin | `D:\STrading-p11a-worktree\super-admin-mobile\build\app\outputs\flutter-apk\app-debug.apk` | `7afd05bbc72b0cc5` | Installed |

**Phone test, needing about 15 minutes with the phone free**

1. Tell Claude the phone is free and give the current wireless debugging port.
2. Open BUY, then "False payment photo 3", which offers all three methods.
3. Press Buy now, choose a method, press Continue to payment.
4. Check the countdown and frozen details, then press I have paid.
5. Add a test screenshot. Claude places one in Downloads.
6. Claude completes the seller side, and you watch the status change.
7. Open the review case in Super Admin for a mismatched order.

## 20. Remaining limitations and owner decisions

**Decisions needed**

1. **Case assignment.** The brief asks for assignment to FINANCE or ADMIN, and limits for SUPPORT_AGENT. D-080 removed those roles and the assign endpoint, and the brief forbids inventing endpoints. Not built. Recommendation: keep SUPER_ADMIN only for V1.
2. **Transaction date.** The brief says the date must not block, citing D-058. D-080 reversed that, and the matcher holds a date before the order or in the future. It never rejects. Unchanged. Recommendation: keep it, because a screenshot from before the order suggests reused evidence.
3. **Contact details.** The Terms and Privacy texts still show [Support Email], [Privacy Email], [Name and Contact Details] and [Registered Business Address]. These must be real before launch.
4. **D-097** automatic product approval is still unbuilt.

**Reading real screenshots (D-114).** The first real test read the amount on 1 of 10 screenshots, which would have held nearly every genuine payment. Several OCR passes now vote, and the amount has no size limit. Ten screenshots is a small sample, and none was a real matching buyer and seller pair.

**Image check on real screenshots.** 3 of the 10 genuine screenshots scored 20 (`RE_ENCODED_FROM_JPEG`), which the current policy treats as uncertain, so those orders would be held. Whether to soften this is an owner decision. Nothing was changed.

**Overpayment gap closed (D-115).** The order amount no longer chooses between two readings of a number. The backend checks the pixels of the first character, and a number it cannot settle stays unread, so the order holds. One paisa above the order fails.

**Blocked or incomplete**

- Phone verification of the Bank and QR pages, refund screens, the held-order path and Super Admin review.
- D-111 relies more on OCR: the buyer's amount is now compared with two screenshots, not a second person's statement.
- D-112 narrows "underpayment never completes": up to 99 paise is absorbed and recorded nowhere as a shortfall.
- `consent.requirements` must be published in production. A required document with no text would lock everyone out, because "Not now" is gone.
- Session replaced (Q-067), maintenance (Q-063), share links and the referral confirmation (D-6), push and release-mode checks remain.
- Evidence and seller screens have no fixed Flutter test for the file picker path.
- All this work exists only on this PC.

**Phase 12 was not started.**
