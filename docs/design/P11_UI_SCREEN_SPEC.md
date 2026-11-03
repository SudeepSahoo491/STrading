# STrading P11 screen design specification

**Status: APPROVED AND FROZEN** (owner approval of 2026-10-05 of Cyprus Clay R2.1, decisions C-1 to C-21) (revision 2.1, "Cyprus Clay",
2026-10-05). R2 keeps the R1 screen structure, data and states, which were independent of the
visual direction, and applies the R2 surface language and palette (the clay levels per screen are
in §0; the colours each screen may and must not use are in the design system §3.10). The design
for every P11 screen, using the components and tokens of
[P11_UI_DESIGN_SYSTEM.md](P11_UI_DESIGN_SYSTEM.md) and the states of
[P11_UI_STATE_SPEC.md](P11_UI_STATE_SPEC.md). **Behaviour, wording and data rules stay in
[UI_SPEC](../UI_SPEC.md)**, cited by section rather than repeated. Every amount, status, limit and
label shown comes from the API; the app computes none of them.

Each screen lists: **Route** (how it opens) · **Layout** (top to bottom) · **Data** (endpoints) ·
**States** (beyond the standard async states) · **Notes**. 🔒 marks screens that set
`FLAG_SECURE`. ⚠ marks a dependency on an open item in [P11_UI_DECISIONS.md](P11_UI_DECISIONS.md) §3 D;
✓ C-n marks an approved design decision (§0 of that file).

---

## 0. Clay levels per screen (R2)
Levels from [P11_UI_DESIGN_SYSTEM.md](P11_UI_DESIGN_SYSTEM.md) §6.2: L0 flat, L1 subtle clay,
L1-inset well, L2 elevated clay, L3 overlay. Anything not listed is L0.

| Screen group | L2 (elevated, at most three per screen) | L1 (subtle) | L1-inset | Deliberately flat |
|---|---|---|---|---|
| Splash, sign-in | Primary action | — | Phone and OTP fields | Wordmark, headline |
| Tab roots | Active nav pill; one primary action if any | Nav bar, Message Box button, key cards | Segment track | Rows, lists, pills |
| HOME | Active nav pill | Total Purchase Rewards card (never L2), Bought/Sold/Listed group | Segment track | Rows |
| BUY | Selected band chip, active nav pill | Product cards, unselected chips | — | Card contents, pills |
| Product detail | "Buy now" | Purchase Reward block, licence card | — | Disclaimer, description, reviews |
| Checkout | Payment amount card, "I have paid" | Copy-field group, countdown strip, QR card | UTR field, evidence well | Instructions, notes, timeline |
| Order status | The next action's button (when any) | Status card, timeline card, pending panel | — | Timeline items, pills |
| SELL | Primary action, selected radio card | Wizard cards, destination cards | Price field, upload well | **Capacity indicator (always flat, dashed)** |
| TEAM | Active nav pill | Referral card, stat cards | Code well | Level A/B rows |
| MY | Customer Care button, active nav pill | Rewards panel, behaviour card, milestone boxes, list groups | — | Rows, capacity-credit lines |
| Balance Record | Selected segment, selected chip | — | Segment track | **All rows (a record, not a wallet)** |
| Owned Things | Selected item's "Open" | Library tiles | — | Pills |
| Secure viewer | — | — | — | Entire chrome (dark, flat) |
| Message Box, Customer Care | "New ticket" / composer send | Composer bar | Composer field | Message rows, chat bubbles |
| Restricted, offline, maintenance | The single action ("Ask for help", "Try again") | — | — | Illustration, text |

## 1. Entry

### 1.1 Splash
- **Route:** app start. **Layout (D-108):** Sand background with the official logo centred, in the native
  launch window and in Flutter at the same size; then a fade into Home (valid session) or phone entry. A slim progress bar
  appears only if the session check takes over 1 second, and "Taking longer than usual" after 6 seconds.
- **Data:** the stored refresh token → `POST /v1/auth/refresh`; then `GET /v1/me`.
- **States:** integrity failure, session expired, maintenance ⚠ D-2.

### 1.2 Phone entry
- **Layout:** wordmark (top, 32 dp from the safe area) · `display` headline "Sign in with your
  phone" · one `body-m` line · PrefixField "+91" (fixed, A-001) with the number · primary "Send
  OTP" in the sticky action bar.
- **Data:** `POST /v1/auth/start` with the integrity token.
- **States:** invalid number (inline), rate limited (inline countdown), integrity failure (full
  screen). **Notes:** identical response for new and existing phones (enumeration resistance), so
  the screen never says "account not found".

### 1.3 OTP
- **Layout:** back · `headline-m` "Enter the code" · "Sent to XXXXXX1234" (`body-m`, the last 4
  digits only) with a "Change number" text button · OtpField · resend timer, then "Resend code" ·
  primary "Verify".
- **Data:** Firebase phone verification → `POST /v1/auth/verify`.
- **States:** wrong or expired code (inline), too many attempts (rate limited), auto-filled code
  (fills the boxes and verifies). **Notes:** SMS Retriever / User Consent only; no `READ_SMS` (§66).

### 1.4 Username (new users)
- **Layout:** `headline-m` "Choose your username" · TextField with the hint from UI_SPEC §2 ·
  primary "Continue". It cannot be skipped (D-043).
- **Data:** `POST /v1/auth/register` (with the referral confirmation when present).
- **States:** invalid format (inline, as typed), "This username is not available" (inline,
  `USERNAME_UNAVAILABLE`, no reason given), ticket expired.

### 1.5 Referral confirmation
- **Route:** only when the app was opened from a referrer's App Link (D-069).
- **Layout:** a card with the referral-link glyph · "You were invited by su***p" (`title-m`, the
  server's masked name) · one line explaining that the referral is recorded only if confirmed ·
  primary "Confirm referral" and secondary "Continue without referral", both full width and equal
  in size (no dark pattern).
- **Data:** `POST /v1/auth/referral-preview`; the confirmation travels with register.
- **States:** `REFERRAL_UNAVAILABLE` (inline, continue without stays available).
- **Notes:** no referral-code field exists anywhere (D-069).

### 1.6 Terms gate (D-109)
- **Layout:** `headline-m` "Before you continue" · a list group of the required documents from
  `terms_required` (each row: document name, version, a "Read now" or "Read" pill) · the
  behaviour-rules summary card (12h/48h/24h deductions, the 4-point intervention, the false-UTR
  rule, referral accountability, UI_SPEC §2) · primary "Accept & Continue" (enabled once every
  document has been read to the end). There is no "Not now" (owner, D-109).
- **Data:** `GET /v1/me` (`terms_required`), `POST /v1/consents` per document.
- **Notes:** the text comes from `GET /v1/legal-documents/{document_type}`.

### 1.7 Terms reader (D-109)
- **Layout:** sub-page bar with the document name · the text in `body-l`, max 70 characters per
  line · a sticky bar with "I have read this" that enables only after scrolling to the end (UI_SPEC §2),
  with a hint "Scroll to the end to continue".
- **Data:** `GET /v1/legal-documents/{document_type}`.

### 1.8 Maintenance ⚠ D-2
FullScreenState: maintenance illustration, `display` title, the server text, "Try again".

### 1.9 Session replaced
FullScreenState: protected glyph, "You signed in on another device" (UI_SPEC §9), primary "Sign in".

### 1.10 Restricted account
The account status interstitial and banner of the state spec §3.

## 2. Shell

### 2.1 Tab roots (HOME, BUY, SELL, TEAM, MY)
TabRootTopBar (title or HOME's identity block, the Message Box icon with badge) · content · bottom
navigation (or rail). The active-order strip ✓ C-12 sits under the top bar on HOME and BUY while
an order of the user needs their action: CountdownStrip-style row with the order title, the next
action in words and a chevron.

### 2.2 Message Box ✓ C-8 as amended for V1 (D-102: one list, no sections)
- **Route:** the top-right icon on any tab; full screen.
- **Layout:** sub-page bar "Message Box" · one chronological list (V1, D-102; the five section
  tabs of the original design are not used) · rows: category icon tile, title (`title-s`; weight shows unread), two-line body
  (`body-s`), time (`caption`), unread dot, "Edited" marker · alerts and announcements as
  read-only cards (state spec §11).
- **Data:** `GET /v1/notifications`, `POST /v1/notifications/{id}/read` on open.
- **States:** empty ("No messages" illustration), offline.
- **Notes:** nothing is editable except marking read (D-078). Push text never carries amounts.
- **As built (G3, D-101, D-102):** one list, no section tabs; direct Customer Care ticket replies are not Message Box rows (the server neither lists nor counts them; they are read in the ticket, and MY's Customer Care button shows a red dot while one is unread); read on open, confirmed by the server; a ticket opens the Customer Care thread, a product or listing the seller's screen, an order or refund its own screen (D-117); other targets stay in the Message Box.

### 2.3 Offline
The offline banner and OfflineState (state spec §2).

## 3. HOME (UI_SPEC §4)
- **Layout:**
  1. Identity block in the top bar: username (`title-m`), UID (`mono-id`, copy on long-press),
     `•••1234`.
  2. **Total Purchase Rewards** RewardCard: credit glyph tile, label, `amount-l` value, "Platform
     credit, not cash". An L1 Sand Light card (never L2, no tint, no gradient); no capacity anywhere
     on HOME (D-065).
  3. TextTabs **Bought · Sold · Listed**.
  4. Bought rows: thumbnail or type tile, title, purchase price (money), date, licence pill, and
     the resale-eligibility line from the server (D-116).
  5. Sold rows: title, sale price (money), date, the settlement status (D-116), status pill.
  6. Listed rows: title, asking price (money), listing status pill (state spec §5).
- **Data:** `GET /v1/me`, `GET /v1/rewards/summary`, `GET /v1/orders?role=BUYER|SELLER`,
  `GET /v1/owned-items`, `GET /v1/listings/my`.
- **States:** per-tab empty states ("No purchases yet — explore BUY", UI_SPEC §4), error with retry.

## 4. BUY (UI_SPEC §5)

### 4.1 Discovery
- **Layout:** top bar "Buy" · ChipRow of the **three price bands** served in
  `DiscoveryOut.price_bands` (single select; tapping the selected chip clears it; no "All" chip and
  no search bar, D-049) · a sort control on the right ("Newest", opening a SortSheet: Newest,
  Price low to high, Price high to low) · MediaRowCards.
- **MediaRowCard:** 88 dp preview (or the product-type tile when there is no preview) · title (2
  lines) · product type · licence indicator ("Transferable") · price (`amount-m`, money) · the
  Purchase Reward as a credit chip with the server's label, for example "₹136.99 (6.2% + ₹5)" ·
  tonal "Buy" button. **No seller name** (§42).
- **Data:** `GET /v1/listings?price_band&sort&cursor`.
- **States:** pull-to-refresh (taken listings disappear), infinite scroll, empty ("No products in
  this range" with the shelf illustration), offline.

### 4.2 Product detail
- **Layout:** sub-page bar with a Report action in the overflow · the preview (16:10, or 1:1 for
  photos; the type tile when none) labelled "Preview" · title (`headline-m`) · product type and
  version · price (`amount-l`, money) · **Licence** DefinitionList (licence type, resale rights,
  transferability) · **Purchase Reward** block: credit glyph, the server label, and the mandatory
  disclaimer in full, never collapsed (UI_SPEC §1) · description · file information (type, size,
  pages or duration) · reviews summary (average, count) and the first reviews with masked names ·
  a "Report this product" tertiary button in its own section · sticky action bar: price on the left,
  primary "Buy now" on the right.
- **Data:** `GET /v1/listings/{id}`, `GET /v1/products/{id}/reviews`.
- **States:** unavailable (`LISTING_UNAVAILABLE`), own listing (Buy disabled with the reason),
  restricted or capability off (Buy disabled with the reason).

### 4.3 Reviews (full list)
Sub-page: average and count header, ReviewItems (stars, masked name, date, text), cursor paging.

### 4.4 Report sheet
Bottom sheet: category radio list (the UI_SPEC §5 categories), reason text field, optional
attachments (up to 5, upload cards), primary "Send report". Confirmation: "Report received — we'll
review it." (UI_SPEC §5) only; *owner change 2026-10-11 (D-095): the line that a report does not mean
the product is illegal is no longer shown.*
**Data:** `POST /v1/products/{id}/report`.

### 4.5 Buy confirmation sheet (D-110)
- **Layout:** title "Confirm purchase" · product title · price (`amount-l`, money) · **payment
  method** cards for the routes the server offers (`payment_routes`: Bank Transfer, UPI ID, Scan QR
  Code), because the route is frozen when the order is created (D-062) · reward row: credit glyph,
  the amount, "Pending until verified" with a `schedule` icon · primary "Continue to payment".
- **Data:** `POST /v1/orders` (idempotent).
- **States:** "Order already locked.", route gone (choices refresh, never swapped), cancellation or order limits, step-up, integrity, restricted.

## 5. Checkout (UI_SPEC §6)

### 5.1 Payment instruction 🔒 (`next_action = PAY_AND_SUBMIT_EVIDENCE`)
- **Layout:** FlowTopBar (close keeps the order) · **CountdownStrip** "Order locked for you" ·
  PaymentAmountBlock "Pay exactly" with `amount-xl` and the warning-container note · the frozen
  route's details:
  - **Bank:** CopyFields for beneficiary name, account number, IFSC and order ID.
  - **UPI:** CopyFields for the UPI ID and order ID.
  - **QR:** the QrBlock plus the UPI ID copy field.
  · a "How to pay" note: pay outside the app; no in-app payment launch (UI_SPEC §6) · sticky
  primary "I have paid".
- **Data:** `GET /v1/orders/{id}` (`instruction`, `lock_expires_at`).
- **States:** under 5 minutes (warning strip), expired (state spec §4), the outstanding-penalty
  panel when present (§5.6).

### 5.2 Evidence form 🔒
- **Layout:** FlowTopBar · `headline-m` "Add your payment evidence" · **UtrField** (label
  "UTR / transaction reference", helper "The 12-digit reference from your payment app", `mono-id`)
  · **EvidenceUploadCard** "Payment screenshot" (JPEG, PNG or WebP up to 8 MiB, D-064) · sticky
  primary "Submit evidence".
- **Data:** `POST /v1/orders/{id}/evidence-uploads`, upload, `POST …/buyer-payment-evidence`
  (idempotent; the key is kept for retries).
- **States:** empty or malformed UTR, screenshot missing, too large or the wrong type, order
  expired, already verified, network failure (UI_SPEC §6). On success the screen is replaced by the
  order status with the info panel "Payment evidence submitted. Verification pending." (never a
  green success).

### 5.3 Order status (buyer)
- **Layout:** sub-page bar "Order" with the order ID (copy) · title, amount (`amount-l`, money),
  route · **status block**: StatusPill and the server message (`body-l`) · **NextActionPanel**
  (state spec §4.3) · **OrderTimeline** · **PendingPanel** until `COMPLETED` · details (created
  time, masked destination after payment) · "Cancel order" (tertiary, only while the server allows:
  before buyer evidence) · Contact support (on rejected).
- **Data:** `GET /v1/orders/{id}`, `GET …/verification-status`.
- **States:** every order status and next action (state spec §4).

### 5.4 Remaining payment 🔒 (`PAY_REMAINING_AMOUNT`)
Error-family panel with the server's underpayment message · "Pay the remaining amount" with
`amount-xl` (`payment_shortfall`) · the same CopyFields as §5.1 · primary "Add evidence of the
remaining payment" (D-080 item 7).

### 5.5 Additional evidence 🔒 (`SUBMIT_ADDITIONAL_EVIDENCE`)
Info banner "Additional evidence requested" → a full-screen form: the review case's request text,
up to the allowed files (image, PDF, MP4 within the D-064 limits) as upload cards, an optional note,
primary "Send evidence". **Data:** `POST /v1/payment-review-cases/{case}/evidence-uploads`,
`…/additional-evidence`.

### 5.6 Outstanding penalty
The PenaltyPanel (state spec §4.4) on the Buy confirmation sheet and on the payment instruction,
whenever the order carries `outstanding_penalty`.

### 5.7 Cancel order
Bottom sheet: reason RadioRows (including "Payment details not working", UI_SPEC §6) · destructive
"Cancel order" in a confirmation step · inline `CANCEL_LIMIT_REACHED`. **Data:**
`POST /v1/orders/{id}/cancel`.

### 5.8 Verification and help
VERIFYING, UNDER_REVIEW and REQUEST_HELP panels on the order status screen (state spec §4.3);
"Ask for help" posts `…/verification/request`.

## 6. SELL (UI_SPEC §7)

### 6.1 Sell hub ✓ C-11
Tab root "Sell" · primary card "Start a new listing" · ActiveOrders group (seller orders whose
`next_action` needs the seller, with their deadline text when available ⚠ D-3) · "My listings"
row (count) · "Payment destinations" row (count and any Unavailable) · a short "How selling works"
link to the rules.

### 6.2 Listing wizard (full-screen flow; WizardStepper "Step n of 11")
Bottom bar on every step: secondary "Back", primary "Continue" (validation errors from the server
appear inline on the step).
**As built (D-096):** the API creates a product with its name, description and tags and has no
product update, so "Description and tags" is step 3 and "Upload" step 4; a listing can only be
created for an approved product, so steps 8–11 continue from My products after moderation (step 8 is
"Licence and price": the two V1 licence types, then the price).

| Step | Layout | Data |
|---|---|---|
| 1 Product type | RadioCards with product-type icons; a type the policy disables shows as unavailable only when the server says so ⚠ D-4 | `POST /v1/products` |
| 2 Product name | TextField | (same draft) |
| 3 Upload | Document picker; EvidenceUploadCard-style product upload with progress, then Processing / Ready / Rejected with the reason (state spec §6); the V1 allowlist hint (UI_SPEC §7) | `POST /v1/uploads`, signed PUT, `GET /v1/products/{id}` |
| 4 Description and tags | MultilineField, tag chips input | product update |
| 5 Rights declaration | Two RadioCards with the exact declaration texts, the verbatim ORIGINAL text from the policy | `GET /v1/rights-declarations/current`, `POST …/rights-declaration` |
| 6 Licence and rights evidence (LICENSED_RESALE) | Fields from UI_SPEC §7 (original holder, source licence ID, type, resale permission, transferability, expiry), evidence upload cards, and the "not sufficient" warning list in a warning container | `POST …/rights-evidence` |
| 7 Price | PrefixField "₹" (numeric keypad) · **CapacityCard helper** directly under the field: ceiling glyph, "Maximum price you can set: ₹X" (`title-s`), "Explain the rule" opens an ExplanationSheet with the server's `explanation` · inline errors `PRICE_LIMIT_EXCEEDED` / `PRICE_BELOW_MINIMUM` · the only place the complete available capacity appears (D-065) | `POST /v1/listings/resale-preview` (debounced) |
| 8 Payment destination | RadioCards of saved destinations (route icon, masked identifier, status pill) · "Add destination" (step-up) · the note that buyers see only the destination chosen for their order | `GET /v1/payment-destinations`, `PUT /v1/listings/{id}/payment-destinations` |
| 9 Preview | The MediaRowCard and the product detail exactly as buyers will see them, with a "Preview" ribbon | (local rendering of server data) |
| 10 Submit for moderation | Summary and primary "Submit"; confirmation "Submitted — you'll be notified when approved" (UI_SPEC §7). Skipped for a RESALE of an authorized product (D-049 item 6) | `POST /v1/products/{id}/submit`, `POST /v1/listings` |
| 11 Publish | From the listing detail once approved; primary "Publish"; step-up at ₹5,000+ (D-064); failure explanations from the server; "Awaiting checks" when controls are pending | `POST /v1/listings/{id}/publish` |

### 6.3 My listings
Sub-page list: title, price (money), status pill, type; tap opens the listing detail.
**Data:** `GET /v1/listings/my`.

### 6.4 Listing detail, edit and cancel
Status pill and a short listing timeline (Draft → Awaiting checks → Published → Order locked →
Sold) · details · actions: "Edit details" (title, description and display fields only; content never
changes, D-049 item 6), "Publish", "Cancel listing" (ConfirmDialog, destructive).
**Data:** `GET/PATCH /v1/listings/{id}`, `POST …/cancel`.

### 6.5 Payment destinations
List of up to 5 RadioCard-style rows with route icon, masked identifier and status pill ·
"Add destination" → full-screen form by route (Bank: beneficiary name, account number entered twice,
IFSC; UPI: UPI ID; QR: image upload, PNG/JPEG up to 4 MiB) → StepUpSheet · per-row actions:
"Reactivate" (step-up) and "Remove" (ConfirmDialog; disabled with the reason when an open order
depends on it). **Data:** `/v1/payment-destinations*`.

### 6.6 Seller active order 🔒 (evidence form only)
Order ID (copy), amount (`amount-l`, money), the destination used (masked), buyer and seller evidence
statuses, the OrderTimeline (seller steps), **deadline countdown ⚠ D-3**, the warning container
with the 12h/48h/+24h deduction rule (UI_SPEC §7), and the NextActionPanel.

### 6.7 Seller evidence 🔒
UtrField and EvidenceUploadCard ("Payment received screenshot or confirmation"), primary "Submit
evidence". **Data:** `POST …/evidence-uploads`, `POST …/seller-payment-evidence`.

### 6.8 Payment not received
Bottom sheet explaining that it is recorded as a review signal only and does not stop the deadline
(UI_SPEC §7, D-059); secondary "Report payment not received". **Data:** `POST …/payment-not-received`.

### 6.9 Step-up
StepUpSheet (state spec §2): "Confirm it's you", phone OTP, then the action retries. **Data:**
`POST /v1/auth/step-up`.

## 7. TEAM (UI_SPEC §8)
- **Layout:**
  1. **Referral card:** the code (`mono-id`) with Copy; secondary "Share link" (disabled with
     "Share link not available yet" while `share_link` is null ⚠ D-6).
  2. **Stat cards** (2×2): Total direct referrals · Level A transactions · Commission today ·
     Commission total (credit glyph on the commission values).
  3. Milestones link card ✓ C-10 ("Referral milestones" with the nearest progress, opening MY's
     milestones).
  4. TextTabs **Level A · Level B**. Level A rows: username, eligible transactions, commission
     (credit). Level B: the label "Commission: ₹0 from Level B" once above the list, rows with
     masked usernames and counts only (D-069).
  5. **Referral dashboard** group: total referrals, active direct referrals, eligible transaction
     volume (money), commission earned (credit), reversed commission (credit, neutral sign).
  6. "Commission history" row.
- **Data:** `GET /v1/team`, `/v1/referral/code`, `/dashboard`, `/level-a`, `/level-b`,
  `/commission-history`, `/milestones`.
- **States:** no referrals (two linked tiles illustration), code blocked.
- **As built (D-098):** the layout above, from `GET /v1/team` plus the paged Level A, Level B and
  commission lists and the milestones. With a `share_link` the action copies the link ("Copy invite
  link"); the app has no share-sheet mechanism yet and adds no package for it. A `BLOCKED` code is
  shown "Paused" and cannot be copied or shared. "Commission pending" appears only when the server
  reports a non-zero pending amount.

## 8. MY (UI_SPEC §9)

### 8.1 MY root
- **Layout:**
  1. Header: AvatarTile, username (`title-l`), UID (`mono-id`, copy), `•••1234`.
  2. **Rewards panel:** two columns, "Total Reward Earned Today" and "Total Reward" (`amount-m`,
     credit), with **Purchase Rewards** and **Confirmed Referral Commission** listed beneath each
     (C-014, D-072). Labelled rewards; never cash.
  3. **Behaviour points:** BehaviourMeter with the server's "8.0 / 10"; tap opens the history.
  4. Promotional bonus line, when the user has one: limit family, the server's state (state spec §10).
  5. **Referral milestones:** three MilestoneBoxes.
  6. List groups: **Library** (Owned Things) · **Records** (Balance Record, Purchases, Sales,
     Reward History, Commission History) · **Account** (Security & sessions, Privacy, Account
     settings) · **Legal** (Terms, Privacy Policy) · **Log out** (a text row in True Pink Deep,
     ConfirmDialog).
  7. **Customer Care** extended floating button ✓ C-9.
- **Data:** `/v1/me`, `/v1/rewards/summary`, `/v1/behaviour/summary`, `/v1/referral/milestones`,
  `/v1/rewards/history` (bonus line).
- **States:** restricted (banner; history stays available), offline (only Owned Things).

### 8.2 Behaviour history and rules
History rows: date, rule, change ("−2.0" neutral with sign), before → after, related order link ·
a "Rules" tab with the server's `rules_text` · when restricted, the "Ask for help" primary button.
**Data:** `/v1/behaviour/history`, `/v1/behaviour/summary`, `POST /v1/behaviour/help-request`.

### 8.3 Referral milestones
Three MilestoneBoxes (50 → ₹3,500, 80 → ₹6,000, 150 → ₹10,000 as served), each with progress,
the tonal "Claim" or "Claimed", and the capacity-credit label. **Data:** `/v1/referral/milestones`,
`POST …/{code}/claim`.

### 8.4 Owned Things library
Grid (2 columns on phones): type tile, title, licence pill, and the last sync time when the API
supplies it ⚠ D-4. Tap → Owned item detail. **Data:** `GET /v1/owned-items` (and `viewer` policy).
Empty: "No purchases yet" with the seal illustration.

### 8.5 Owned item detail
Title, type, licence pill, licence ID (`mono-id`), acquired date · primary "Open" (disabled with
the reason unless `can_open`) · "View certificate" · "Sell this item" only when the backend reports
`resale_eligible` (D-116; otherwise the reason, UI_SPEC §7). No download, share or export controls
anywhere (D-071). **Data:** `GET /v1/owned-items/{id}`, `POST …/sync-access`.

### 8.6 Viewers 🔒 (ViewerScaffold, dark)
Common: close, title, ProtectedChip; opening shows OpeningSecurelyState; errors show
ContentUnavailableState (state spec §7). **Data:** `POST /v1/owned-items/{id}/open-session`,
`GET /v1/content-sessions/{id}/files/{index}`.
- **Photo:** pinch and double-tap zoom, swipe between files of the product.
- **PDF / eBook:** vertical pages, a page indicator "3 / 120", zoom; **no text selection** (an
  export path).
- **Video:** custom minimal controls (play, scrub, 10-second skips, full screen); **no casting** and
  no picture-in-picture export; landscape full screen.
- **Audio:** type tile artwork, title, scrubber, play/pause, 10-second skips; playback stops when
  the app leaves the foreground (no background media notification, to keep content inside the app).

### 8.7 Licence certificate 🔒
"View certificate" → the server-generated PDF in the PDF viewer chrome (D-072); no download or
share. **Data:** `GET /v1/licenses/{id}/certificate` → `GET /v1/certificate-grants/{grant}/document`.

### 8.8 Balance Record (D-084)
- **Layout:** sub-page bar "Balance Record" · TextTabs **Income · Expense** · ChipRow (Income: All,
  Buy, Reward, Commission, System; Expense: All, Sell, System) · three-line rows (88 dp): description
  (`title-s`) and the signed amount on the right (`amount-m`, **neutral**, "+₹500.00" / "−₹299.00")
  · the exact time in IST with seconds (`caption`) · "Remaining selling capacity: ₹…" (`amount-s`,
  secondary, ceiling glyph), only when `remaining_shown` · the server's footer label at the end of
  the list.
- **Data:** `GET /v1/balance-record?side&category&cursor`.
- **States:** empty per chip ("No records yet" with the ruled-lines illustration, UI_SPEC §9).
- **Notes:** the MY entry named "Balance History" in the PDF §30 list opens this screen (UI_SPEC §9
  says the Balance Record replaces the §31 presentation). Private overrides never appear (D-084).

### 8.9 Purchases and Sales
Order lists by role: title, amount (money), date, status pill; tap opens the order status (buyer) or
seller active order. **Data:** `GET /v1/orders?role=BUYER|SELLER`.

### 8.10 Reward history and Commission history
Credit-family rows: description, signed amount (neutral), time, related order link; commission rows
add the status pill (state spec §10). **Data:** `/v1/rewards/history`,
`/v1/referral/commission-history`.

### 8.11 Security & sessions
Session rows: platform, app version, created, last seen, "This device" pill on the current one ·
"Sign out" per other session (ConfirmDialog). **Data:** `GET /v1/auth/sessions`,
`DELETE /v1/auth/sessions/{id}`.

### 8.12 Privacy and Account settings
Privacy: what the app collects and does not collect (§66), links to the Privacy Policy. Account
settings: username (read-only, "Your username can't be changed", D-043), phone `•••1234`. No
deletion row until the flow exists ⚠ D-8.

### 8.13 Terms and Privacy Policy
The terms reader layout (§1.7) without the Accept bar; shows the accepted version. ⚠ D-1.

### 8.14 Customer Care
- **Ticket list:** status pills, category, last update; primary "New ticket".
- **New ticket:** category RadioCards (the ten categories, UI_SPEC §9), message, up to 5 attachment
  upload cards with the D-078 limits, primary "Send".
- **Thread:** chat layout; the user's messages on the right (flat Cyprus-tint `#D3E6E1` bubbles),
  Customer Care's on the left (flat Sand Light bubbles with a `support_agent` tile and the "Customer Care" signature);
  "Edited" markers; attachment chips show their processing status only (never re-downloadable,
  D-078); the composer is pinned to the bottom.
- **Data:** `/v1/support/tickets*`, `/v1/support/attachment-uploads`. Works while restricted.
- **Unread replies (D-102):** a staff reply is read here, not in the Message Box; once a thread with a Customer Care reply has been shown, its replies are marked read on the server and MY's red dot follows the server's answer.
- **As built (G2, D-100):** the new-ticket form also has a **Subject** field, because the contract's `TicketIn` requires one; leaving an unsent draft asks first (the standard confirmation dialog); the floating button on MY collapses on scroll and is hidden offline. Refunds (§8.15) and the Message Box are not part of G2.

### 8.15 Refunds
- **Buyer:** refund cases with status pills and a short timeline of the case.
- **Seller:** the refund instruction card (the server text), the amount on hold (money), evidence
  upload cards, primary "Submit refund evidence".
- **Data:** `/v1/refunds*`.

### 8.16 Reviews
On a completed, unrefunded purchase: a "Rate this product" card → bottom sheet with StarRatingInput
(1–5), optional text, the note "Reviews can't be edited after posting", primary "Post review".
**Data:** `POST /v1/products/{id}/reviews`.

### 8.17 Log out
ConfirmDialog "Log out?" → `POST /v1/auth/logout`, local tokens and caches cleared, phone entry.

**As built for MY core (D-098):** §8.1–§8.3 and §8.8–§8.13, §8.16 and §8.17. Not yet built (own
gates): the Library group and §8.4–§8.7 (Owned Things, viewers, certificate), §8.14 Customer Care
with its floating button, and §8.15 refunds; MY offline therefore shows the offline state. Purchases
and Sales rows do not open the order screens (Orders gate). The review composer opens from a
completed purchase; the order list has no review-eligibility field, so the server's answer decides
(refunded, already reviewed). Terms and Privacy Policy say the text can't be opened yet (D-1).
Sessions: "Sign out" for other sessions; this device logs out through the normal log-out.

---

## 9. Screens designed originally (no reference coverage)
Sign-in (phone, OTP, username, referral, terms), HOME, product detail, Buy confirmation, payment
instruction, evidence, order status and timeline, the whole SELL area, Owned Things and the
viewers, certificate, Message Box, Customer Care, refunds, reviews, sessions, restricted, offline,
maintenance and session replaced. The references informed only rhythm and density for BUY, MY,
TEAM and the Balance Record (decisions §3 and the reference analysis in the final report).
