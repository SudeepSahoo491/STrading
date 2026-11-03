# STrading P11 state specification

**Status: APPROVED AND FROZEN** (owner approval of 2026-10-05 of Cyprus Clay R2.1, decisions C-1 to C-21) (revision 2.1, "Cyprus Clay",
2026-10-05). The state mappings are unchanged from R1; R2 changes only the colours behind each
family (design system §3.5: verified = Cyprus on a Tiffany tint, info and frozen are supporting
tones, warning = Turmeric, error and restricted = True Pink with True Pink Deep text). R2.1: True Pink
is a semantic colour only (never brand); it appears only on the error, destructive and restricted
patterns below and never fills a large area. This maps every
backend state the app can receive to one visual pattern from
[P11_UI_DESIGN_SYSTEM.md](P11_UI_DESIGN_SYSTEM.md). It never changes a state's meaning: the
backend decides every state, and the app re-fetches it rather than assuming it (§62). Messages
shown to the user come from the server's `message` fields or from UI_SPEC; pill labels below are
short display names for those states.

Values were taken from the current `develop` code and contract (2026-10-05): `orders/views.py`,
`owned/views.py`, `licences/views.py`, `refunds/views.py`, `support/views.py`,
`notifications/templates.py`, `rewards/views.py`, `referrals/*`, `behaviour/views.py`, and the
`core.users`, `core.listings` and product check constraints.

---

## 1. Screen-level async pattern (every async screen, §62)
| State | Pattern |
|---|---|
| INITIAL | The screen frame (bars, titles, tabs) renders at once; nothing else, for at most 300 ms |
| LOADING | Skeleton matching the final layout (after 300 ms); for actions, the button's own loading state |
| SUCCESS | Content fades in (220 ms; instant under reduced motion) |
| EMPTY | EmptyState: the state's illustration, heading, one line, at most one action (texts from UI_SPEC where defined, for example "No purchases yet — explore BUY", "No records yet") |
| ERROR | ErrorState in place of content: error illustration, "Something went wrong" style heading, the safe server message if any, a **Retry** button; the request ID is not shown to users |
| RETRY | Retry re-runs the same request (same `Idempotency-Key` for a mutation, UI_SPEC §6); the button shows its loading state; repeated failures keep the same pattern |

Pull-to-refresh is available on every list and on the order status screen. Pagination uses the
server cursor; the next page shows a row skeleton at the end of the list, and a failed page shows
an inline "Couldn't load more · Retry" row instead of replacing the list.

## 2. App-level states
| State | Trigger (backend) | Pattern |
|---|---|---|
| OFFLINE | No connectivity | A persistent **offline banner** under the top bar ("You're offline", `cloud_off`, info family). BUY, SELL, TEAM and HOME bodies show OfflineState. In MY only the **Owned Things** entry stays visible; opening an item shows the sheet "Connect to the internet to open this item" (UI_SPEC §3, D-071). Cached Owned Things titles and types only; nothing else is cached. When the connection returns, the banner disappears and the visible screen refreshes once |
| MAINTENANCE | `MAINTENANCE_MODE` or the Q-063 flag (**not built yet**, decisions D-2) | FullScreenState: maintenance illustration, `display` title, the server text, "Try again" |
| SESSION EXPIRED | The refresh fails with `UNAUTHENTICATED` or the refresh token has expired | Return to phone entry with a neutral snackbar "Please sign in again"; no alarm styling |
| SESSION REVOKED | `SESSION_REVOKED` (logout elsewhere, revoked in Sessions, refresh reuse) | Same as session expired; local tokens and cached content are cleared first |
| SESSION REPLACED | A new sign-in on another device (D-076) | FullScreenState: "You signed in on another device" (UI_SPEC §9), a single "Sign in" button |
| STEP-UP REQUIRED | `STEP_UP_REQUIRED` (403) | StepUpSheet: "Confirm it's you", a fresh phone OTP, then the original action is retried automatically with the same idempotency key |
| INTEGRITY FAILURE | `INTEGRITY_CHECK_FAILED` (403) | At sign-in: FullScreenState "This device can't be verified" (UI_SPEC §2) with Retry and Customer Care information. On a sensitive action: an error sheet with the same text. A failed verdict on refresh revokes the session server-side (B5), which then follows SESSION REVOKED |
| RATE LIMITED | `RATE_LIMITED` (429) with `retry_after_seconds` | Inline error under the action: "Too many attempts, try again in N min" (UI_SPEC §2); the button stays disabled until the time passes, with a visible countdown |
| TERMS NOT ACCEPTED | `TERMS_NOT_ACCEPTED`, or `terms_required` not empty | The action opens the terms gate (D-1 pending for the document text) |
| CAPABILITY OFF | `capabilities.can_buy` / `can_sell` / `can_create` false | The affected primary action is disabled with a short reason row beneath ("Accept the buyer terms to buy"), linking to the terms gate |

## 3. Account states
Account `status` (`core.users`): ACTIVE, FROZEN, BLOCKED, SUSPENDED, DELETION_PENDING, DELETED
(PERMANENTLY_RESTRICTED is retired, D-076). Restriction sources from `/v1/behaviour/summary`:
BEHAVIOUR_FLOOR, REFERRAL_ACCOUNTABILITY, ADMIN_DECISION.

| State | Pattern |
|---|---|
| ACTIVE | Normal |
| RESTRICTED (`restricted = true`) / FROZEN / BLOCKED / SUSPENDED | Once per session, a full-screen **account status interstitial**: restricted illustration, the status as a pill (restricted family; frozen uses the frozen family), the reason category in plain words, what still works (sign-in, history, rewards, commission, Customer Care) and what does not (buying, selling, other financial actions), then **Ask for help** (`POST /v1/behaviour/help-request`, UI_SPEC §9) and **Continue**. Afterwards a compact restricted banner stays on BUY and SELL, and financial actions show a lock icon and open a short sheet explaining why. Never the words "banned" or "permanent" (D-076) |
| DELETION_PENDING / DELETED | No flow exists yet (Q-022); not designed |

Behaviour points use the BehaviourMeter: 10 segments, the server's display ("8.0 / 10"), the 4.0
floor marked. The meter fills in Cyprus; it takes the restricted colour only when the server
reports `restricted = true`. **No colour thresholds are invented** for other values.

## 4. Orders

### 4.1 Status display (both roles)
| Status (D-055) | Pill | Family | Buyer screen | Seller screen |
|---|---|---|---|---|
| AWAITING_BUYER_EVIDENCE | Order locked | info (`lock_clock`) | CountdownStrip + payment instruction (labels "Order locked" and "Payment instruction shown" are UI labels of this state, UI_SPEC §6) | Waiting for the buyer's payment evidence |
| AWAITING_SELLER_EVIDENCE | Awaiting seller evidence | pending | "Payment evidence submitted. Verification pending." in an **info** panel (never green) | Seller evidence form, deadline (decisions D-3: no deadline field yet), the 12h/48h/+24h deduction warning (UI_SPEC §7) |
| VERIFYING | Verifying | info, animated | "Verifying payment..." | Same |
| UNDER_REVIEW | Under review | info (`policy`) | "Payment verification pending." | Same |
| VERIFIED | Verified | success | Transitional; shown as verified, completion pending | Same |
| COMPLETED | Completed | success | Server message + "Open in Owned Things" (primary) | Server message; ₹5 sale reward line (credit) |
| REJECTED | Not verified | error | "Payment could not be verified." + Contact support (UI_SPEC §6) | Same |
| EXPIRED | Expired | neutral | "The time to pay for this order has ended." | Same |
| CANCELLED | Cancelled | neutral | Server message | Same |
| FROZEN | On hold | frozen | "This order is on hold while it is reviewed." | Same; seller may still submit evidence when the server allows (`SUBMIT_EVIDENCE`) |

The **pending panel** ("Pending until verification": product access, licence, reward, resale
capacity) shows whenever the server's `pending` flags are true, and disappears only when it reports
`COMPLETED` (§62).

### 4.2 Timeline (derived only for display from `status`, `buyer_evidence_status`, `seller_evidence_status`)
Buyer steps: **Order locked → Your payment details → Verification → Completed.** (D-121 item 6: the buyer never sees the seller's evidence; for the buyer the seller's step reads "Payment being checked".)
Seller steps: **Buyer's payment evidence → Your evidence → Verification → Completed.**
- Evidence statuses NONE (upcoming), SUBMITTED (current, "Submitted"), ACCEPTED (done), REJECTED
  (problem node, error, "Rejected: add new evidence" when the next action asks for it).
- VERIFYING and UNDER_REVIEW mark "Verification" as current; FROZEN shows a frozen node on the
  current step; REJECTED, EXPIRED and CANCELLED end the timeline at the current step with a terminal
  node.
- The timeline never decides anything: it does not enable actions. Actions come only from
  `next_action`.

### 4.3 `next_action` mapping (semantics unchanged)
| `next_action` | Who | Pattern |
|---|---|---|
| PAY_AND_SUBMIT_EVIDENCE | Buyer | Payment instruction screen: PaymentAmountBlock, CopyFields or QrBlock, the server note; primary "I have paid" opens the evidence form |
| WAIT_FOR_EVIDENCE_CHECK | Either | Info panel "Checking your evidence"; verifying indicator; no action; auto-refresh |
| WAIT_FOR_SELLER | Buyer | Info panel with the server message; the timeline's seller step is current; no action |
| WAIT_FOR_BUYER | Seller | Info panel "Waiting for the buyer's payment evidence"; no action |
| SUBMIT_EVIDENCE | Seller | Seller evidence form (UTR + screenshot); primary "Submit evidence"; secondary "Payment not received" (a review signal only, UI_SPEC §7) |
| WAIT_FOR_VERIFICATION | Either | Verifying or under-review panel with the server message; auto-refresh |
| SUBMIT_ADDITIONAL_EVIDENCE | The party asked | Info banner "Additional evidence requested" with "Add evidence" (review-case upload, UI_SPEC §6) |
| PAY_REMAINING_AMOUNT | Buyer | **Error-family panel** with the server's underpayment message; `amount-xl` remaining amount (`payment_shortfall`, money); the same payment details as CopyFields; primary "Add evidence of the remaining payment" (D-080 item 7) |
| REQUEST_HELP | Either | Neutral panel with the server's mismatch message; secondary "Ask for help" (`POST …/verification/request`, D-068). After the request, the panel shows the server's "Help requested" message |
| OPEN_OWNED_ITEM | Buyer | Completed state with primary "Open in Owned Things" |
| NONE | Either | Status and message only |

Polling: while the next action is a WAIT_* value, the order screen refreshes on open, on
pull-to-refresh and at a modest interval while visible (within the D-086 read limit; the interval
is set in the P11 engineering decision).

### 4.4 Outstanding penalty (buyer, D-076 item 4)
PenaltyPanel under the order amount: "Payable to seller" (money), "Outstanding account penalty"
(money, error-family label), "Total obligation" (money), and the server note. Never merged into one
figure.

## 5. Listings and products
| Listing status | Pill | Family | Notes |
|---|---|---|---|
| DRAFT | Draft | neutral | Edit and continue |
| PENDING_CONTROLS | Awaiting checks | pending | Not visible to buyers (D-051 item 3) |
| PUBLISHED | Published | success | |
| LOCKED | Order locked | info | Other buyers see "Order locked" (UI_SPEC §1) |
| SOLD | Sold | success | |
| CANCELLED | Cancelled | neutral | |
| FROZEN | Frozen | frozen | |
| REMOVED | Removed | error | Not listed in UI_SPEC; the backend has it (staff removal) |

Product moderation: NOT_SUBMITTED (neutral "Not submitted"), PENDING ("In moderation", pending),
APPROVED (success), REJECTED (error, with the server's reason). A RESALE of an authorized product
skips moderation (D-049 item 6).

## 6. Uploads (product files, evidence, QR, attachments)
| State | Source | Pattern |
|---|---|---|
| Selecting | Client | System picker (photo picker for images; the document picker for product files) |
| Uploading | Client (signed URL PUT) | Linear progress with percentage; cancel available |
| Upload failed (network) | Client | Inline error with Retry (same upload ticket while valid) |
| PROCESSING | Server (version `PROCESSING`; attachments and evidence `PROCESSING`) | Spinner and "Checking file" (the copy covers type checks and the malware scan) |
| SCANNING | **Not a backend state** | Folded into PROCESSING (decisions D-11); no separate state is invented |
| READY / CLEAN / ACCEPTED | Server | Check icon, "Ready" (success) |
| REJECTED | Server, with a reason code | Error, with the reason in plain words: TYPE_NOT_ALLOWED "This file type isn't accepted", TYPE_MISMATCH "The file doesn't match its type", SIZE_EXCEEDED "The file is too large", EXECUTABLE_CONTENT / POLYGLOT / ARCHIVE_UNSAFE / MALWARE_DETECTED "This file can't be accepted for safety reasons", CORRUPT "The file is damaged", MISSING_OBJECT "The upload didn't arrive. Try again". Scanner internals are never shown (D-047 item 19) |
| FAILED | Server | Error "Processing failed. Try again" |

## 7. Licences and Owned Things
| State | Source | Pattern |
|---|---|---|
| Licence ACTIVE | `licence_status` | "Active" (success, `verified`) |
| Licence TRANSFERRED | | "Transferred" (secondary, `swap_horiz`); cannot open |
| Licence REVOKED | | "Revoked" (error) |
| Licence SUSPENDED | | "Suspended" (frozen) |
| Licence EXPIRED | | "Expired" (neutral) |
| `can_open = false` / `access_status` not ACTIVE | | Open is disabled; the row explains why |
| Opening | `open-session` in progress | OpeningSecurelyState: protected glyph, "Opening securely…" |
| `LICENSE_INACTIVE` | 403 | ContentUnavailableState "Licence no longer active" (UI_SPEC §9) |
| `CONTENT_ACCESS_DENIED` | 403 | ContentUnavailableState "Access suspended — contact support" (UI_SPEC §9) |
| `ACCESS_GRANT_EXPIRED` | 403 | Silently request a new session once; then ContentUnavailableState with Retry |
| Offline | Client | "Connect to the internet to open this item" (UI_SPEC §9) |
| Revoked on sync | `sync-access` | The cache is purged; the row updates to the new licence state |

## 8. Payment destinations
Active (success pill) and Unavailable (neutral pill, "Paused for new orders" when the server reports
the D-062 pause). A destination that an open order depends on cannot be removed: the Remove action
is disabled with that reason (D-064 item 2e). At 5 saved destinations, "Add destination" is disabled
with "You can save up to 5".

## 9. Refunds, tickets and reviews
| Refund status | Pill | Family |
|---|---|---|
| INVESTIGATING | Investigating | info |
| AWAITING_SELLER_REFUND | Awaiting seller refund | pending |
| REFUND_VERIFIED | Refund verified | success |
| SELLER_DEFAULTED | Seller did not refund | error |
| RESOLVED | Resolved | success |
| REJECTED | Rejected | error |
Refund evidence: PROCESSING, ACCEPTED, REJECTED (upload pattern, section 6).

| Ticket status | Pill | Family |
|---|---|---|
| OPEN | Open | info |
| IN_PROGRESS | In progress | info |
| AWAITING_USER | Waiting for you | pending |
| RESOLVED | Resolved | success |
| CLOSED | Closed | neutral |
Users never choose priority or status (D-078). Staff replies are signed "Customer Care" and show an
"edited" marker when revised (D-010).

Reviews: posted (final, no edit), hidden by moderation (not shown to others; the author sees
nothing new), not eligible (the composer is not offered).

## 10. Rewards, commission, capacity credits and referrals
| Item | States | Pattern |
|---|---|---|
| Reward history entry | PURCHASE_REWARD, SELLER_EVIDENCE_REWARD, ADJUSTMENT, REVERSAL | Credit glyph rows; reversals show the sign "−" in neutral ink with a `undo` badge |
| Commission | PENDING, CONFIRMED, CANCELLED, REVERSED | Confirmed: credit; Reversed: neutral with `undo`; Cancelled: neutral; Pending is shown only if the server returns it (commission is credited at completion since D-080) |
| Promotional bonus | USABLE, LOCKED, REVOKED | Usable: limit family; Locked: "Locked while your account is restricted" with a lock badge; Revoked: "No longer usable" (neutral) |
| Milestone box | LOCKED, CLAIMABLE, CLAIMED | Locked: progress bar ("32 / 50 referrals with a completed purchase", server counts); Claimable: tonal "Claim" button; Claimed: "Claimed" with a check. Label: "Listing capacity credit: not cash, not withdrawable, not usable at checkout" |
| Referral code | ACTIVE, BLOCKED | Blocked: the code and Share are disabled with the server's reason category |
| Balance Record | `remaining_shown` true or false | False: the "Remaining selling capacity" line is omitted entirely |

## 11. Message Box
Categories (API): ORDER, PAYMENT, REWARD, BEHAVIOUR, REPORT, SUPPORT, SECURITY, LISTING, ACCOUNT,
REFUND, ALERT, ANNOUNCEMENT. Kinds: SYSTEM, ALERT, ANNOUNCEMENT. **V1 (C-8 amended, D-102):** one
chronological list of every category, no section tabs and no section filter (the original
five-section mapping is design history). A direct staff reply in the user's ticket
(`SUPPORT_REPLY`) is not a Message Box row and is not in `unread_count`; it is read in the ticket.

| Item | Pattern |
|---|---|
| Unread | 8 dp `primary` dot, title weight 600 |
| Read | No dot, title weight 500 |
| `edited` | "Edited" caption after the time |
| ALERT kind | Read-only card with the alert icon; targeted to this user |
| ANNOUNCEMENT kind | Info-container card; read-only |
| Target present | Row navigates to an existing screen only (ticket thread, seller product, seller listing, order, refund; D-117); report, case and review targets have no screen and stay in the list |
| Customer Care dot (MY) | Red dot with a light ring on the floating button while `has_unread_replies` is true; the label stays "Customer Care" and the value reads "New reply"; cleared only by the server's answer after a thread was shown |

## 12. Error codes → pattern
| Code | Pattern |
|---|---|
| `VALIDATION_ERROR` | Inline under the named field (`error.details.loc`) |
| `UNAUTHENTICATED`, `SESSION_REVOKED` | Section 2 session states |
| `STEP_UP_REQUIRED`, `INTEGRITY_CHECK_FAILED`, `RATE_LIMITED` | Section 2 |
| `FORBIDDEN`, `NOT_FOUND` | ErrorState "This item isn't available" (no detail, IDOR-safe) |
| `TERMS_NOT_ACCEPTED` | Terms gate |
| `ACCOUNT_RESTRICTED`, `BEHAVIOUR_RESTRICTED` | Restricted sheet (section 3) |
| `USERNAME_UNAVAILABLE` | Inline "This username is not available" (no reason, UI_SPEC §2) |
| `SIGNUP_TICKET_INVALID` | Return to phone entry with "Your code expired. Start again" |
| `REFERRAL_UNAVAILABLE` | Inline on the referral card; "Continue without referral" stays available (D-069) |
| `PRICE_LIMIT_EXCEEDED` | Inline on the price field: "Price exceeds your maximum of ₹X" (`max_allowed`, UI_SPEC §7) |
| `PRICE_BELOW_MINIMUM` | Inline: "The minimum price is ₹101" (`min_allowed`) |
| `RIGHTS_NOT_VERIFIED`, `RESALE_NOT_PERMITTED` | Inline on the wizard step with the reason ("Your licence does not permit resale", UI_SPEC §7) |
| `LISTING_UNAVAILABLE`, `ORDER_LOCKED` | Sheet "This item was just taken by another buyer"; the list refreshes |
| `CANCEL_LIMIT_REACHED` | Inline in the cancel sheet: "You've reached the cancellation limit (4 per hour)" (UI_SPEC §6) |
| `SELF_TRADE_BLOCKED` | Inline "You can't buy your own listing" |
| `EVIDENCE_INVALID` | Inline on the UTR or screenshot field |
| `PAYMENT_PENDING`, `VERIFICATION_PENDING` | Info panel with the server message |
| `VERIFICATION_REJECTED` | Rejected order state |
| `IDEMPOTENCY_KEY_REUSED`, `CONFLICT_STATE` | Refresh the screen's state, then a snackbar "This changed while you were here" |
| `UPLOAD_REJECTED` | Upload card rejected state (section 6) |
| `LICENSE_INACTIVE`, `CONTENT_ACCESS_DENIED`, `ACCESS_GRANT_EXPIRED` | Section 7 |
| `PAYLOAD_TOO_LARGE` | Inline "This is too large to send" |
| `MAINTENANCE_MODE` | Maintenance state |
| `SERVICE_UNAVAILABLE`, `INTERNAL_ERROR`, network failure | ErrorState with Retry; mutations keep their idempotency key |

## 13. Announcements for assistive technology
| Event | Announcement | Priority |
|---|---|---|
| Order status changes on screen | The new pill label and the server message | Polite |
| Evidence submitted | "Payment evidence submitted. Verification pending." | Polite |
| Countdown | At 10, 5 and 1 minute left | Polite |
| Blocking error | The error text | Assertive |
| Copied | "Account number copied" (names the field) | Polite |
| Upload progress | At 25 %, 50 %, 75 %, done | Polite |
| Offline / back online | "You're offline" / "Back online" | Polite |
