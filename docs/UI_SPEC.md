# STrading — UI Specification (Android app)

Derived from `STrading.pdf` §0A, §3, §9, §12–§15, §23–§31, §42, §62, §63, §79 and §80. The PDF refers to reference screenshots that are **not included** (Q-015, resolved by D-088). **The visual design is approved and frozen (D-088):** the "Cyprus Clay" design in `docs/design/` (P11_UI_DESIGN_SYSTEM, P11_UI_SCREEN_SPEC, P11_UI_STATE_SPEC) defines how every screen here looks; this spec still defines behaviour, wording and data. The admin web UI is summarized in §10.

**Reference UI examples (owner instruction)**
- The owner's example screenshots go in `docs/reference/little_ui_example/`. They cover **about 3 tabs**.
- They are **small hints only**: a layout idea, a style cue or an element placement. **Do not copy any screen wholesale.** The owner's words: *"my STrading marketplace is fully more different."*
- This spec and the PDF always win. Where an example conflicts with them, follow the spec. The other tabs have no example; design them from this spec in a consistent style.
- When unsure what an example is meant to show, ask the owner rather than copying it.

**Global UI rules**
- The UI **only displays** values returned by the backend. It never computes price limits, rewards, commissions, capacity, statuses or eligibility (§1).
- Every async screen implements **INITIAL · LOADING · SUCCESS · EMPTY · ERROR · RETRY** (§62).
- Money comes as backend display strings (e.g. "₹2,129"). Paise are never shown (§55).
- Phone numbers show the **last 4 digits only** (§3), e.g. `XXXXXX1234`.
- Sensitive screens (Owned Things viewer, payment instruction, evidence upload) set `FLAG_SECURE` (D-019).
- Dates and times are shown in IST as `4 Oct 2026, 12:59:50 pm` (seconds where a screen asks for them); button labels use sentence case (D-088).

## 1. Mandatory and forbidden wording

**Mandatory**
- Product detail: *"Purchase reward is a promotional platform credit. It is not an investment and does not guarantee financial return."* (§26)
- Reward label: **"Purchase Reward"** (§9). Card format `₹___ (6.2% + ₹5)`, template from remote config (§25).
- Sell price guidance: *"Maximum price you can set: ₹X"* / *"You can currently list this product up to ₹X."* / *"Maximum listing price available for this account: ₹X"*, with an "explain the rule" link (§12, §13, §79).
- After evidence: *"Payment evidence submitted. Verification pending."* (§62)
- *"Verifying payment..."*, *"Payment verification pending."*, *"Payment could not be verified."* (§63)
- Other buyers see a locked listing as *"Order locked"* (§56).

**Forbidden anywhere in the UI** (§9, §12, §22, §30, §79)
- "Investment", "Investment Return", "guaranteed profit", "interest", "cash appreciation"
- "Wallet ₹…", "Asset ₹…", "Asset balance ₹…", "Investment ₹…", "₹… cash balance"
- "cash earned", unless commission becomes withdrawable (it is not)
- "Payment Successful" before the backend reports COMPLETED (§62)
- "Chargeback" for ordinary deductions. Use "System/Payment Charge" (§88).

## 2. App entry and authentication (§3)
```
Splash → (session valid?) → Home
          └─ no → Phone entry → OTP entry → [new user: choose username (required, D-043); if opened from a referral link: confirm the referral (D-069)]
                  → Mandatory terms & behaviour rules acceptance (§0A) → Home
```
- **Phone entry:** country fixed to +91 (A-001); number validation; "Send OTP". Errors: invalid number, rate limited ("Too many attempts, try again in N min"), integrity failure ("This device can't be verified").
- **OTP entry:** 6 digits, resend timer, auto-fill via SMS Retriever/User Consent. The app never requests `READ_SMS` (§66). Errors: wrong/expired OTP, too many attempts.
- **Username (new users only, D-043):**
  - Shown after the OTP is verified; it cannot be skipped.
  - Hint: "3–30 characters: letters, numbers and _. Must start with a letter. You can't change it later."
  - Errors: invalid format; "This username is not available" (a case-insensitive match, or a name reserved against staff/system/platform impersonation; the app never shows why, Q-039/D-067).
  - There is no username-change option anywhere in the consumer app.
- **Referral (D-069):** there is **no referral-code field**. Only when the app was opened from a referrer's link, a card shows "You were invited by su***p" with **Confirm referral** and **Continue without referral**. Nothing is recorded unless the user taps Confirm. A referral cannot be added after the account exists.
- **Terms gate:** the terms, privacy policy and **behaviour rules** (12h/48h/24h deductions, 4-point intervention, false-UTR rule, referral accountability) must be scrolled and accepted. There is no "Not now": nobody passes without accepting (owner, D-109).
- **Account restricted states:** FROZEN / BLOCKED / SUSPENDED screens with the reason category and a Customer Care entry.

## 3. Navigation (§23)
Bottom navigation, 5 tabs: **HOME · BUY · SELL · TEAM · MY**.
- **Top-right message box icon (§24)** on every tab, with an unread badge. It opens the inbox with sections *All · Orders · Reports · Support · Security*. Sections map the notification categories (D-088): Orders ← ORDER, PAYMENT, REFUND; Reports ← REPORT; Support ← SUPPORT, BEHAVIOUR; Security ← SECURITY, ACCOUNT; All ← every category. The server filters by section (the API filter is still to be specified).
- **Active-order strip (D-088):** on HOME and BUY, a compact strip appears whenever one of the user's orders needs their action (from the backend `next_action`), linking to that order.
- **SELL tab:** opens the Sell hub (§7).
- **Offline (§30):** a banner "You're offline". BUY, SELL and TEAM show an offline state. In MY, only **Owned Things** stays visible: the list may show cached titles, but no item opens or plays offline ("Connect to the internet to open this item"). Discovery and new marketplace content do not load. V1 has no offline viewing, and it is never added without an explicitly approved policy (D-071). *(D-099: items already delivered to this phone open offline from the encrypted store, including video and audio; titles and types stay visible; the certificate stays online only; with no network at start the app opens a restricted offline library for the last account.)*
- **Maintenance mode** (remote config) shows a full-screen notice with the server's text and "Try again", plus "Open my orders" so a running order can still be finished (D-119 item 5). A refused action shows the same text.

## 4. HOME (§24)
- **Header:** username, UID, `•••1234`.
- **Main card:** "Total Purchase Rewards" (informational; subtitle "Platform credit, not cash").
- **Sections:** tabs or segments.
  - **Bought:** product, purchase price, date, licence, resale eligibility badge.
  - **Sold:** product, sale price, date, settlement status (VERIFIED / FROZEN / COMPLETED / REVERSED…).
  - **Listed for Sale:** product, asking price, status (Draft / Awaiting checks / Published / Order locked / Sold / Cancelled / Frozen; the listing states of D-049). Remaining selling capacity is **not** shown on HOME (D-065); it appears only on the Sell price step and in the Balance Record (D-084).
- Pooled capacity is **never** shown as a balance here (§24). Home shows the purchase rewards, the ₹5 successful-sale reward (message box and reward history) and referral commission under the TEAM/commission rules, but **never the combined resale-listing capacity**, never as a wallet and never as "cash balance" (owner, D-065 item 1). No Home endpoint returns a capacity total.
- Message-box events: every app update, buy completed, sale completed, the seller's "+₹5 reward" after successful UTR verification (§24, Q-003).
- **States:** EMPTY ("No purchases yet — explore BUY"), ERROR with retry.

## 5. BUY (§8, §25, §26, §42; owner decision D-049 item 3, which supersedes D-016)
- **Top:** three **price-band chips**, visually separated: **₹100–₹500**, **₹500–₹1,999**, **₹2,000–₹10,000** (exactly the PDF §8 bands, served by the backend; D-049 item 11). Choosing a chip sends the band to `GET /v1/listings`; the app never filters locally. The bands are discovery filters, not listing limits.
- **Sort:** newest first by default; price low → high, or high → low; applied by the server, with or without a band (D-049 item 3, D-052).
- **No search bar** in P5: free-text search is not part of P5 unless the owner approves it later (D-049 item 3; §42: people can't type product names or usernames).
- **Filters:** only the price bands in P5. Category, licence type, rating, popular and resale permitted wait for an owner decision (D-052).
- **Refresh:** pull-to-refresh re-queries the server, and the list shows current availability: a listing another buyer has locked disappears. Infinite scroll uses the server cursor.
- **Product card:** preview, title, product type, price, purchase reward `₹___ (6.2% + ₹5)`, licence indicator (e.g. "Transferable"), **BUY** button. **No seller username or display name** (§42).
- **Product detail (§26):**
  - preview, title, product type, description, file info (type, size, pages/duration)
  - price, licence type, resale rights, purchase reward + the **mandatory disclaimer**
  - no creator information in P5 (D-052); never the seller's username or display name (§42)
  - reviews, licence details, product version info
  - buttons **BUY NOW** and **REPORT**
- **Report sheet (§11, §33):** category (unusually high price, misleading, poor quality, stolen, copyright infringement, unauthorized resale, fake ownership, piracy, prohibited/illegal content, duplicate, fraud, other), reason text, optional attachments. Confirmation: "Report received — we'll review it." The status later appears in Message box › Reports.

## 6. Checkout / manual payment flow (§14, §15, §62, §63)
```
BUY NOW → confirm sheet (price, reward "pending until verified", licence, choose a payment method, "Continue to payment"; D-110)
 → POST /orders → [ORDER_LOCKED] countdown (lock_expires_at)
     (ORDER_LOCKED and PAYMENT_INSTRUCTION_SHOWN are UI labels for the stored AWAITING_BUYER_EVIDENCE state, D-055)
 → Payment instruction screen [PAYMENT_INSTRUCTION_SHOWN]
     *(D-110: no tabs. The method is chosen in the Buy sheet, then only the frozen route is shown.)*
     Bank: amount, beneficiary name, account number, IFSC, order ID   — each with Copy
     UPI:  amount, UPI ID/VPA, QR (if configured), order ID            — Copy
     (No in-app UPI payment launch/intent: not in the PDF, and §90 warns against embedding UPI flows. It could only be added after Q-001 and owner approval.)
     Warning: "Pay exactly ₹X. Include order ID ORD-… in the remark if your app allows."
 → "I have paid" → Evidence form [AWAITING_BUYER_EVIDENCE]
     UTR / transaction reference (validated format, 12-digit UPI RRN or bank ref pattern per policy)
     Payment screenshot (system photo picker; size/type limits)
     Submit → "Payment evidence submitted. Verification pending."
 → Order status screen (always re-fetched): AWAITING_SELLER_EVIDENCE → VERIFYING ("Verifying payment...")
     → details did not match (still VERIFYING, next_action REQUEST_HELP): "The payment details did not
       match automatically. If you need help, ask for a review." + [Ask for help] (D-068)
     → UNDER_REVIEW ("Payment verification pending.", after a help request, or automatically
       when only the paid amount differs from the order amount, D-078) → VERIFIED/COMPLETED → "Open in Owned Things"
      → underpaid (UNDER_REVIEW, next_action PAY_REMAINING_AMOUNT, D-080 item 7): "Payment failed: the
        amount paid is less than the order price…" + the remaining amount + the same payment details +
        [Add evidence of the remaining payment]; the purchase completes only after the full amount is verified
     → REJECTED ("Payment could not be verified." + Contact support)
     → EXPIRED / CANCELLED / FROZEN (with explanation)
```
- While the order is not completed, show a **pending panel**: product access pending, licence pending, reward pending, resale capacity pending (§62).
- **Additional evidence requested:** a banner plus a deep link to the support conversation, where the buyer can upload a video, screenshot or UTR (§15).
- **Cancel order:** reason picker (including "Payment details not working", which feeds §21). The backend may reject with "You've reached the cancellation limit (4 per hour)" (§17).
- **Validation errors:**
  - UTR empty or malformed
  - screenshot missing, too large or unsupported type
  - order expired
  - order already verified
  - network failure (retry with the same idempotency key)

## 7. SELL (§13, §28, §76)
**Sell hub (landing, D-088):** start a new listing; the seller's orders that need action; My listings; Payment destinations.

**Wizard** (each step is validated server-side on submit; client validation is only a convenience):
1. **Product type/category** (PHOTO…OTHER).
2. **Product name.**
3. **Upload file:** progress; the server-side scan result appears later ("Processing / Scanning / Ready / Rejected: reason"). V1 accepts only JPG/JPEG, PNG, WebP, SVG, PDF, MP4/MKV (H.264 + AAC) and MP3; SOFTWARE, 3D asset and Other products cannot upload files in V1 (D-067). The app sends the file name; the server checks its extension, the type, the content and the codecs.
4. **Description / metadata** (tags).
5. **Ownership / rights declaration:** radio choice:
   - "I created this product and control the necessary rights."
   - "I acquired a licence that explicitly permits resale/redistribution/transfer."

   Plus the verbatim ORIGINAL declaration text (§6).
6. **Licence / resale rights:** for LICENSED_RESALE, the original rights holder, source licence ID, licence type, resale permission, transferability, expiry and evidence upload. Plus a warning list of *not sufficient* sources (YouTube, Google Images, Telegram, personal-use licences, pirated content…) (§6).
7. **Price:** as the user types, a debounced call to `POST /v1/listings/resale-preview` shows "Maximum price you can set: ₹X" and the rule explanation. X is the server's effective maximum: the lower of ₹10,000 and the account's available listing limit, for ORIGINAL and RESALE alike (D-049 items 1 and 12). This is the **only** screen that shows the complete available capacity: purchase value + purchase reward + confirmed referral commission + the ₹5 successful-sale rewards (owner, D-065 item 1), worded as a listing limit ("Maximum listing value available: ₹X" is also acceptable). The app never computes X. At ₹5,000 or more the server asks for OTP step-up before creating or publishing the listing (`STEP_UP_REQUIRED`, D-064/D-065). Over the limit: an inline error "Price exceeds your maximum of ₹X" (`PRICE_LIMIT_EXCEEDED`, §76). Below ₹101: "The minimum price is ₹101" (`PRICE_BELOW_MINIMUM`).
8. **Manual payment destination:** choose from saved destinations (up to 5), or add one (step-up OTP). There is no approval step (D-062 item 2, D-064 item 2). Status chips: Active / Unavailable. A destination an open order depends on cannot be deleted (D-064 item 2e). The screen explains that the buyer sees only the destination chosen for their order. **Built in P6, not P5** (D-049 item 8).
9. **Preview listing:** as buyers will see it.
10. **Submit:** an ORIGINAL product goes straight on to its price (D-118). A LICENSED_RESALE product waits for review: "Submitted — you'll be notified when approved" (message box). A RESALE of an already-authorized product skips this step (D-049 item 6).
11. **Publish:** after approval. It can fail with an explanation if eligibility changed (behaviour restriction, frozen product, fraud hold). While checks that arrive in P8 are pending, the listing shows "Awaiting checks" (`PENDING_CONTROLS`) and buyers cannot see it (D-051 item 3).

**Editing a resale listing:** the title, description and display fields can change without new moderation; the underlying file or content never changes through an edit (D-049 item 6).

**Resale entry point:** from Home › Bought or Owned Things, "Sell this item" appears only when the backend reports `resale_eligible = true`. Otherwise the reason is shown ("Your licence does not permit resale").

**Seller active order view (§18, §28):** order ID, amount, the selected destination with Copy, buyer evidence status, seller evidence status, **seller evidence deadline countdown**, and a warning about behaviour deductions (12h/48h/+24h). The seller submits UTR + screenshot/confirmation here. **Late window (D-119):** between 12 h and 16 h the screen says when late evidence opens and offers no submit button; from 16 h to 64 h it shows the window's end and "Late evidence is always checked by our team before the sale completes."; after 64 h it shows the server's waiting state. A buyer whose order expired or was cancelled sees "I paid. Ask for help", which opens a Customer Care ticket linked to the order.

## 8. TEAM (§19, §29)
- **Top:** referral code, Copy, Share referral link.
- **Cards:** Total Direct Referrals · Level A Transactions · Commission Earned (**Daily** + **Total**).
- **Referral milestones link card (D-088):** shows the nearest milestone's progress and opens the milestone boxes in MY (§9).
- **LEVEL A list:** username, eligible transactions, commission (PDF §29, D-069). Never a phone number.
- **LEVEL B list:** users referred by Level A, display only: masked usernames and counts, with the label "Commission: ₹0 from Level B". Never phone numbers or amounts (D-069).
- **Referral dashboard:** total referrals, active direct referrals, eligible transaction volume, commission earned, reversed commission. A commission is credited when the purchase completes (D-080 item 5), so nothing waits as pending.
- Commission wording: "Referral commission (platform credit)". Never "cash".

## 9. MY (§21A, §30, §31, §32)
- **Header:** username, UID, `•••1234`.
- **Total Reward Earned Today** and **Total Reward** = Purchase Rewards + Confirmed Referral Commission, with both components shown underneath and labelled as rewards, never cash or a wallet balance (C-014, D-072).
- **Promotional bonus (D-070):** if the user received one, a single line "Promotional bonus ₹467 — adds to the price you can set when listing. Not cash." in the history, and its effect appears only in the Sell screen's maximum price. Never on Home as a balance. The line shows the state the server reports (D-073): usable; "Locked while your account is restricted"; or "No longer usable" when the server reports the bonus as revoked. Every account restriction is reversible (D-076).
- **Behaviour Points:** "8.0 / 10". Tapping opens the history (each event: date, rule, change, before→after, related order) and the applicable rules text. **Restricted (P8, D-076):** at 4.0 or during a referral-accountability review the account shows a restricted screen: sign-in, history, reward and commission history stay available, buying, selling and other financial actions are unavailable, and an **Ask for help** button sends the help request (`POST /v1/behaviour/help-request`); the screen never says "banned" or "permanent".
- **Report product (§11, §33, P8):** every public product has *Report*: a category and a written reason; the confirmation says the report was received for review *(owner, 2026-10-11, D-095: the app no longer adds that a report does not mean the product is illegal)*.
- **Order with an outstanding penalty (P8, D-076):** the buyer's order screen shows the order amount payable to the seller and, separately, the outstanding account penalty and the total obligation, with the note that the penalty is never paid to the seller and is settled with STrading support.
- **Session replaced (P8):** signing in on another device ends the previous session; the old device shows "You signed in on another device" and returns to sign-in.
- **Referral milestone boxes (D-080 item 8):** three independent boxes: 50 completed direct referrals → ₹3,500, 80 → ₹6,000, 150 → ₹10,000, each with progress ("32 / 50 referrals with a completed purchase") and a Claim button once reached (claimed once; then "Claimed"). Label: "Listing capacity credit: not cash, not withdrawable, not usable at checkout." Never shown as a balance or as part of Total Reward.
- **Sections:** **Owned Things** · Balance History · Purchases · Sales · Reward History · Commission History · Security (sessions list/revoke, step-up) · Privacy · Account Settings · Log Out · Terms · Privacy Policy. **Customer Care** is an extended floating action at the bottom of MY (D-088).
- **Owned Things (§30):**
  - A library grid showing type icon, title, licence status (Active / Revoked / Transferred) and the last sync time.
  - Open → `open-session` → in-app viewer: photo viewer, PDF/eBook reader, video/audio player. `FLAG_SECURE` (watermarking deferred, D-048).
  - Licence certificate (D-072): "View certificate" opens the server-generated PDF in the in-app viewer; no download, share or export.
  - **No** download, save-as, share, "open with" or export controls.
  - Errors: "Licence no longer active", "Connect to the internet to open this item", "Access suspended — contact support".
- **Balance Record (owner, D-084; replaces the §31 Balance History presentation):**
  - Two tabs: **Income** (chips All · Buy · Reward · Commission · System) and **Expense** (chips All · Sell · System).
  - Each row: the description (e.g. "Purchased Premium Course", "Purchase reward", "Level-1 referral commission", "Listed for sale", "Listing returned", "Selling-capacity correction"), the signed amount (+₹500.00 / −₹299.00), the exact date and time (IST, with seconds), and **"Remaining selling capacity: ₹…"** after that event. Newest first; infinite scroll on the cursor.
  - Empty state with an illustration and "No records yet" when a chip has none.
  - While pooled capacity is not legally enabled, the remaining line is not shown (`remaining_shown = false`).
  - A footer label: selling capacity is the most you can set when listing; not cash, not withdrawable, not an investment. Never "wallet", "balance to withdraw" or "cash".
  - Private SUPER_ADMIN overrides never appear. The reference screenshots are layout hints only; STrading's design differs.
- **Customer Care (§32):** ticket list; new ticket (category: Payment, Purchase, Sale, Reward, Commission, Licence, Copyright, Fraud, Account, Other); chat thread; admin replies arrive in the inbox and reopen the same thread (§80); "edited" markers (D-010). **P9 (D-078):** up to 5 attachments per message (JPG/PNG/WebP/SVG ≤ 8 MiB, PDF ≤ 15 MiB, MP4/MKV ≤ 50 MiB, MP3 ≤ 100 MiB) shown with their processing status only (never re-downloadable); staff replies are signed "Customer Care"; the user cannot choose priority or status. A buyer asks for a refund here, with proof; the **Refunds** view (from the order or the ticket) then shows the case status to the buyer, and to the seller the refund instruction, the amount on hold and an upload for the refund evidence. Works while the account is restricted.
- **Reviews (§74, P9):** on a completed, unrefunded purchase the buyer can rate 1–5 with optional text, once; a posted review cannot be edited. Product detail shows visible reviews with masked names and the average.

## 10. Admin web (summary; §35–§39)
- **Responsive**, PC and phone.
- **Screens:**
  - Login (Super Admin, D-082: password → phone OTP → Google sign-in with the primary Gmail → authenticator code), recovery (phone and both Gmail accounts, 24-hour wait), first-run bootstrap (token-gated, D-011), invitations and approvals (D-083 item 1)
  - Dashboard
  - Users (per-user tabs: profile, orders, reward ledger, capacity lots/consumptions/adjustments, commissions, behaviour events, sessions, cases, audit — A-002)
  - Balance/Capacity (D-084): **Normal Balance/Capacity Adjustments** (Method 1, recorded, visible to the user) and, separately, **Private Balance Overrides** (Method 2, SUPER_ADMIN only: add a signed delta, hide/unhide, revoke/reinstate, action history, chain verification)
  - Sellers & destinations
  - Products & moderation queue
  - Orders & **verification queue** (evidence viewer with signed URLs, risk signals, VERIFY/REJECT/REQUEST EVIDENCE)
  - Settlements, Rewards & overrides, Referral commissions, Licences & provenance chain, Resales
  - Reports/Copyright, Fraud cases, Behaviour & intervention cases, Referral-accountability cases
  - Support, Reviews, Notifications
  - Remote config, Feature flags, Audit logs, System health
- **Every destructive or financial action** has a confirm dialog with a mandatory reason and step-up. There is no second-approver flow (D-080 item 2).
- **Staff roles (D-080 item 1):** the Super Admin panel controls everything; ADMIN accounts see nothing until the owner delegates permissions.
- **Sessions (D-083 item 3):** web 15 minutes idle, 8 hours at most. The separate **Android Super Admin app** (D-083 item 4, Phase 11A) stays signed in across restarts for up to 12 hours.

## 11. Notifications (§80, D-026)
| Event | Inbox section | Push |
|---|---|---|
| Payment verified | Orders | ✅ |
| Payment evidence submitted | Orders | ✅ |
| Payment/verification pending | Orders | — |
| Additional evidence required | Support | — |
| Seller evidence overdue | Support | — |
| Behaviour points changed | Support | — |
| Payment failed | Orders | ✅ |
| Product listed | All | — |
| Product sold | Orders | ✅ |
| Report received / resolved | Reports | — |
| Support reply | Not a Message Box row in V1: read in the ticket; red dot on Customer Care (D-102) | — (C-010) |
| Listing approved / rejected | All | — |
| Account security alert | Security | — |
| Seller +₹5 reward | All | — |

Push text never contains amounts, UTRs or bank details. Example: "Update on order ORD-7K2Q".

**P9 (owner D-078, built):** the Message Box also shows every reward message (purchase reward, sale reward, confirmed commission, promotional bonus, reward adjustments) and every behaviour-point increase or decrease; **targeted admin alerts** (read-only cards from a fixed template, e.g. a refund instruction with the amount and order, marked "edited" when staff revise them; never pushed); and **broadcast announcements** (new version, maintenance, announcements; read-only; never pushed). Nothing in the Message Box is editable by the user except marking it read. Texts come from the server's template catalogue; the app never composes them.
