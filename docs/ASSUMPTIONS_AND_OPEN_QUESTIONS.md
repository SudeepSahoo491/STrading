# Assumptions, Conflicts and Open Questions

This file lists issues in `STrading.pdf` that are **genuinely unresolved**. The documentation does not invent answers for them.

- **CONFLICT (C-xxx):** two parts of the PDF contradict each other.
- **OPEN (Q-xxx):** the PDF is silent or ambiguous and an owner, legal or business decision is required.
- **ASSUMPTION (A-xxx):** a working interpretation used in these docs. The owner should confirm or correct it.

Each item states the phase it **blocks** (see [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md)). Where [DECISIONS.md](DECISIONS.md) has a *proposed* resolution, it is referenced. Proposals are **not** approved until the owner confirms them.

**Status legend:** 🔴 blocks the phase listed · 🟡 needed before that phase finishes · 🟢 needed before production only.

---

## Part 1 — Conflicts inside the PDF

### C-001 ✅ RESOLVED (owner, P2): the formula wins (D-040) — Reward example numbers contradict the reward formula
- **Formula (§9):** `reward = price × 6.2% + ₹5`. For ₹2,000 that gives **₹129** (§9, §12 LOT-002, §78).
- **Examples that don't match:**
  - §12 and §28: ₹2,000 → reward **₹125**, capacity **₹2,125** ("You can currently list this product up to ₹2,125"; "Maximum allowed ₹2,125").
  - §12: ₹700 → reward **₹47**. The formula gives ₹43.40 + ₹5 = **₹48.40**.
  - §12: pooled total **₹2,872** (747 + 2,125). Using LOT-002 = 2,129 gives **₹2,876**. The remainder after an ₹800 sale is stated as ₹2,072; it should be ₹2,076.
  - §25 and §31: ₹5,000 → reward **₹305**. The formula gives ₹310 + ₹5 = **₹315**. ₹305 matches 6.0% + ₹5.
  - §78: "₹2,125 − ₹800 = ₹1,325" right after stating capacity ₹2,129.
- **Why it matters:** reward and capacity tests need exact expected values.
- **Proposal (D-007):** treat the formula as authoritative and the mismatched examples as typos. Tests will use formula-derived values. **The owner must confirm.**

### C-002 ◐ MOSTLY RESOLVED (owner, P5 prerequisites, 2026-09-27; D-049 items 3, 11 and 12) Price filter ranges and search restriction
- **Owner:** the bands are exactly ₹100–₹500, ₹500–₹1,999 and ₹2,000–₹10,000 (§8). The top band is not ₹30,000. They are discovery filters, not hard listing limits. Without a price filter, results can be sorted by price, ascending or descending. The hard listing limits are ₹101 minimum and ₹10,000 maximum (Q-018).
- **Resolved (Q-048, D-052):** the bands apply exactly as written, inclusive at both ends, so a ₹500 listing appears under both of the first two filters; prices are in paise, so ₹1,999.01–₹1,999.99 falls in no band but appears in unfiltered results.

The original conflict:
- §8: ₹100–₹500, ₹500–₹1,999, **₹2,000–₹10,000**. §25: ₹100–₹500, ₹500–₹1,999, **₹2,000–₹30,000**.
- The bands overlap at ₹500. They leave out prices below ₹100 and above the top band.
- §8 calls these "discovery filters, not hard maximum listing limits". §25 says "anyone can search **only** with these 3 price ranges".
- **Questions:**
  - Which top band is correct?
  - Is ₹500 in the first band or the second?
  - Are listings outside all bands unreachable in Buy?
  - Is the minimum listing price ₹100?
- **Note:** §39 makes the ranges remote-configurable, so the values can change later. The *semantics* still need a decision.

### C-003 ✅ RESOLVED (owner, P2): set-to-target or delta adjustments; "delete" hides from the admin panel only (D-039) — Super-admin "direct balance overwrite" vs the immutable ledger
- §37: "Only the super admin can directly execute `UPDATE users SET balance = ...`" and "can manually overwrite financial/reward values".
- Against that:
  - §52: never use a single mutable `users.balance`; ledgers are the source of truth.
  - §54: never silently rewrite remaining capacity.
  - §38: never alter historical transactions.
  - §67: audit is append-only.
- **Proposal (D-009):** the super admin can **set a target value**. The system writes an immutable "set-to-target" adjustment (delta, before and after) with mandatory reason and audit. No raw SQL mutation. **The owner must confirm** that this meets the intent.

### C-004 ✅ RESOLVED (owner, 2026-10-04; D-085) Admin reward override: lower only, or also above the maximum? *(A product- or listing-level override never exceeds the global maximum, so no hard ceiling is needed; SUPER_ADMIN may change the global reward rate itself as a new versioned policy with step-up, a reason and an effective time; orders keep their snapshot. The private capacity override (D-084) is unrelated.)* *(Earlier, resolved in part by the owner, 2026-09-28: D-064 item 3, SUPER_ADMIN overrides and may delegate the lowering capability to selected ADMIN accounts, FINANCE has none; D-065 item 2, an override targets **one product or one listing only**, never a user, a seller, all products or an order. Still open (P10): a hard ceiling for raising above the maximum (D-080 item 2 removed every second approval); until answered, raising stays SUPER_ADMIN-only with a reason and an expiry.)*
- §9 calls 6.2% the "MAXIMUM REWARD RATE". §10 says "Administrators can lower the reward percentage". §10 also says "Admin (developer) should be allowed to exceed or decrease the global maximum value set through ordinary configuration."
- **Questions:**
  - Who may exceed the maximum: only SUPER_ADMIN, or any ADMIN?
  - Is there any hard ceiling?
  - Does exceeding need second-admin approval?
- **Proposal (D-030, superseded by D-064 item 3):** lowering is available to ADMIN. Exceeding is limited to SUPER_ADMIN with a reason and an expiry.

### C-005 ✅ RESOLVED (owner, P9 prerequisites, 2026-09-29; D-078 item 5, approves D-010) Support replies editable vs append-only records
- §32: "Every admin response is recorded. And, that record also can be changed by the admin." §67: records are append-only and corrections create new events.
- **Resolution:** an edit creates a new revision ("Revisions (original kept)"). The original stays visible to staff and in the audit trail; the user sees the latest version marked "edited". The same applies to targeted admin alerts. Built in P9 (D-079).

### C-006 ✅ RESOLVED (owner, P5 prerequisites, 2026-09-27; D-049 item 3, supersedes D-016) Discovery: anonymous random feed vs search and creator display
- **Owner:** a listing discovery endpoint, not the random feed. The PDF price-filter bands, server-side ascending or descending price sorting, and a refresh that shows current availability. Unavailable, unpublished, frozen and rejected listings are excluded. No free-text search in P5; D-020's technology decision is kept for later.
- The §42 owner note still applies: no seller username or display name on listing cards. **Resolved (Q-048, D-052):** the detail page shows no seller identity and no creator information in P5; the other §25 filters wait for an owner decision.

The original conflict:
- §42: "In the item listing page there will not be the seller's user name and display name. The products will come randomly automatically after each refresh. **People can't manually type product name or user name.**"
- Against that:
  - §25 has a search bar ("Search photos, videos, courses...") and filters for rating, newest and popular.
  - §27 specifies full-text search over title, description, category and tags, with relevance ranking.
  - §25 product cards show **Creator**.
  - §26 product detail shows **Creator** and **Creator information**.
- **Questions:**
  - Is free-text search removed entirely, or only searching for specific product names and usernames?
  - Are "Newest" and "Popular" sort orders still allowed when the feed is random?
  - What creator information may the detail page show without letting buyers target a specific seller?
- **Proposal (D-016):** a randomized feed inside the chosen price band plus category and filter chips. No free-text search. No seller username or display name on cards. Limited, non-identifying creator info on the detail page. **An owner decision is required.**

### C-007 ✅ RESOLVED (owner, P8 go-ahead, 2026-09-29; D-076 item 1) Referral-accountability thresholds *(any 10 distinct restricted or frozen direct referrals, or referrals #1–#4 all restricted or frozen; either opens a referrer-accountability case and automatically freezes the referrer and blocks the link, reversibly; the admin decides; no permanent ban)*
- §0A and §21A: **10 distinct** direct referrals blocked or frozen, **in any order**, triggers an admin freeze case for the referrer.
- §0A: "if the **train-row wise 3** referred users got banned then also a red flag for the referrer". We read this as **3 consecutive referrals in sign-up order**.
- §21A: "suppose the **first 4** referred people #1, #2, #3, #4 got blocked. Then the same condition applied like for 10 users."
- **Questions:**
  1. Is the "3 consecutive" rule a *red flag* (a risk signal only) or a *case* like the 10-rule?
  2. Does "first 4" mean exactly referrals #1–#4, or any 4 consecutive?
  3. Does "blocked" include FROZEN? The 10-rule says "blocked/frozen"; the 3-rule says "banned".
  4. Is the referral link blocked automatically, or only by an admin decision? The PDF says "through admin".
- **Proposal (D-024):** record `sequence_no` per referrer so any of these rules can be evaluated. Create cases only; no automatic blocking. **The rule definitions need owner confirmation.**
- **Owner (2026-09-29, D-069 item 5; D-024 approved):** the PDF rules are preserved. Answered: question 3 for the 10-rule (**blocked or frozen**, any order, creates the admin freeze case); question 4 (the link and the referrer account follow the **admin** block/freeze process, never automatic); the 3-rule creates the PDF's **red-flag / referrer-accountability event** on **banned** referred users. P7 persists the serials and history; P8 evaluates.
- *(Answered by the owner in D-076 item 1; kept for history.)* **Was open (blocked P8):** (1) whether "3 referred users in the recorded referral sequence" means 3 **consecutive** serials (our reading of "train-row wise") or any 3; (2) whether that red flag also opens an admin case or is a risk signal only; (3) whether the §21A "first 4" rule means exactly serials #1–#4 all blocked or frozen (our reading), or any 4 consecutive; (4) which account statuses count as "banned" versus "blocked/frozen".

### C-008 ✅ RESOLVED (owner, P3 prerequisites, 2026-09-26): consumer capabilities plus separate staff roles, including FINANCE (D-031); the FINANCE permission matrix is left to P10 — Role lists differ *(staff roles superseded by D-080 item 1: only SUPER_ADMIN and ADMIN; SUPER_ADMIN alone is active)*
- §4 roles: CUSTOMER, SELLER, CREATOR, SUPPORT_AGENT, MODERATOR, ADMIN, SUPER_ADMIN.
- §36 admin roles: Support Agent, Moderator, **Finance**, Admin, Super Admin.
- **Questions:**
  - Should FINANCE be added?
  - Are SELLER and CREATOR distinct from CUSTOMER, or capabilities any verified user gains?
- **Proposal (D-031):** consumer roles are **capabilities** (every user can buy, sell and create after accepting terms). Staff roles are a separate RBAC set: SUPPORT_AGENT, MODERATOR, FINANCE, ADMIN, SUPER_ADMIN.

### C-009 ✅ RESOLVED (owner, P6 prerequisites, 2026-09-27; D-055) Order status names differ across sections
- **Owner:** one stored order state machine using the §62 names: `AWAITING_BUYER_EVIDENCE` → `AWAITING_SELLER_EVIDENCE` → `VERIFYING` → `UNDER_REVIEW` → `VERIFIED`/`COMPLETED`, or `REJECTED`, `EXPIRED`, `CANCELLED`, `FROZEN`. Buyer evidence comes first; the buyer may cancel only before submitting evidence; `REJECTED` releases the listing; only `AWAITING_BUYER_EVIDENCE` expires automatically; no `REVERSED` order state in P6. `ORDER_LOCKED` and `PAYMENT_INSTRUCTION_SHOWN` are UI labels.

The original conflict:
- The same lifecycle is named differently in different sections:
  - §14: `PAYMENT_PENDING / AWAITING_EVIDENCE`
  - §15: `PENDING / UNDER_REVIEW / PAYMENT_VERIFIED`
  - §56: `VERIFIED / COMPLETED`
  - §62: `ORDER_LOCKED … COMPLETED` (UI)
  - §77: `PAID`
  - §18: settlement states
- **Proposal (D-006, superseded by D-055):** one canonical order state machine, with a documented mapping from every PDF name.

### C-010 ✅ RESOLVED (owner, P9 prerequisites, 2026-09-29; D-078 item 4, approves D-026) Support-reply notification channel
- §32: the user gets an in-app **and push** notification. §80: support reply appears "only in the app's side corner message box".
- **Resolution:** §80 wins: support replies go to the Message Box only, never push. Built in P9 (D-079).

### C-011 ✅ RESOLVED (owner, P5 prerequisites, 2026-09-27; D-049 item 1) Does resale capacity cap ORIGINAL listings?
- **Owner:** yes. ORIGINAL and RESALE listings both use the backend-authoritative capacity ceiling. The effective maximum is the lower of the configured maximum (₹10,000) and the user's available capacity (D-049 item 12). The pooled-capacity legal gate stays; ITEM_BOUND stays the safer production model.
- **Follow-up resolved (Q-045, D-051):** POOLED is the intended model; zero eligible capacity means no sellable listing; while the configured model is ITEM_BOUND (legal gate closed), ORIGINAL listings fail closed.

The original conflict:
- §7 ORIGINAL listing: "price (**But again the price value can be set according to his previous product buys**)". This suggests capacity limits original listings too.
- §8: "The seller can set their desired price subject to platform rules" (configured min/max, category rules).
- §12 and §76 describe capacity only for **resale**.
- **Question:** is an original creator's listing price capped by their purchase-derived capacity? If yes, a new creator with no purchases could never list.

### C-012 ✅ RESOLVED (owner, P5 prerequisites, 2026-09-27; D-049 item 4, D-015 kept) When is resale capacity consumed?
- **Owner:** the seller's publication reserves the capacity; a buyer's Buy atomically locks the one-copy listing; a verified sale consumes the reservation; a cancellation makes the listing available again. Exactly one concurrent buyer wins. All history is kept.
- **Follow-up resolved (Q-047, D-052):** a cancelled order releases only the buyer's hold; the seller's reservation stays; P5 builds the hold interface and P6 calls it.

The original conflict:
- §12: "If the user **lists/sells** one eligible product for ₹800: remaining capacity ₹2,072". §12 also says "When user makes a resale … backend consumes". §77: consume on sale.
- **Proposal (D-015):** **reserve** capacity when the listing is published, **consume** it on a verified sale, **release** it if the listing is cancelled or expires. The sum of active listings can then never exceed capacity.

### C-013 🟢 "No one can reverse engineer it" vs the PDF's own impossibility statements
- §0 asks for security so strong that nobody can reverse engineer the app. §45 and §46 state that this is impossible and set the goal as "reverse engineering does not expose secrets or allow control of protected operations".
- **Resolution:** already resolved by the PDF itself. It is documented here so the owner knows the design target (D-004).

### C-014 ✅ RESOLVED (owner, P7 prerequisites, 2026-09-29; D-072) "Total Reward Earned Today" combines two value types
- §0 says never combine value concepts into one generic balance. §30 defines "Total Reward Earned Today = Purchase Rewards + Confirmed Referral Commission".
- **Proposal:** show the combined total **with its two components visible underneath**, and label it "rewards", never "cash" or "balance". This is pending confirmation.
- **Owner (2026-09-29, D-072):** confirmed. "Total Reward Earned Today" and "Total Reward" show **Purchase Rewards** and **Confirmed Referral Commission**, both labelled as rewards, never as cash or a withdrawable wallet balance.

### C-016 ✅ RESOLVED (owner, 2026-10-04; D-084) The Balance Record's remaining value vs §31 "no combined balance"
- §31: "Do not combine all values into one fake wallet balance"; D-065 shows resale capacity only on the Sell screen.
- The owner asked for a Balance Record with Income and Expense tabs whose rows show the remaining value after each event (reference screenshots).
- **Owner decision:** the remaining value is the **remaining selling capacity**, labelled as such and never as a wallet or cash; recorded events only (private overrides excluded); hidden while pooled capacity is not legally enabled; Sell when a listing is published. This overrides §31 and D-065 for the Balance Record only.

### C-015 ✅ RESOLVED (owner, P6, 2026-09-27; D-061) When does the seller settlement record come into existence?
- **Owner:** a provisional record is created with the order in `PENDING_BUYER_EVIDENCE`, with no completed proceeds; it follows the order through the §18 states, freezes at the 12-hour seller timeout, stays frozen until a staff decision, and completes only in the §56 transaction (D-036 as tightened).

The original conflict:
- §15 and §56 say "create seller entitlement/settlement record" **after** verification.
- But §0A and §17 freeze "the associated seller entitlement/settlement" at **12 h**, before any verification. §18 also lists pre-verification settlement states (`PENDING_BUYER_EVIDENCE`, `PENDING_SELLER_EVIDENCE`, `VERIFYING`).
- **Proposal (D-036):** create a *provisional* settlement record with the order, with no finalized proceeds. Finalize it only in the §56 transaction. **The owner should confirm.**

---

## Part 2 — Open questions

### Legal / distribution (owner + counsel)

**Q-001 🔴 (blocks production and any Play Store release; does not block backend development) Can the manual external payment model ship on Google Play?**
- §34 refers to a "Google Play distributed build". §90 requires a billing strategy that matches Google Play rules for digital goods and warns against embedding UPI flows.
- Google Play's payments policy generally requires Play Billing, or an approved alternative-billing program, for digital goods sold in-app.
- **Question:** will the app be distributed through Google Play, or sideloaded/other stores? Has counsel reviewed this?
- This decides whether `BillingRouter` needs a real mode other than manual.
- **Owner (2026-10-05, D-089):** the consumer app is distributed as an APK only, with no Google Play Store publication. Counsel review and the integrity and referral implications stay open (Q-064, Q-065).

**Q-002 🟢 Legal approvals required by the PDF itself.**
- (a) Pooled resale capacity (§12 legal gate).
- (b) Any cash redemption of commission (§22).
- (c) The overall reward + referral-commission + resale-capacity design. It compounds purchase value into higher resale ceilings, so counsel should review it against the rules for investment schemes, referral/multi-level schemes and prize/reward schemes in the target jurisdiction.
- (d) The first-1000-users promotional bonus with a random amount (D-070, owner, 2026-09-29), as a promotion or prize scheme.

These docs do not reach legal conclusions. They only flag that §12 and §22 require counsel sign-off.

### Money and rewards

**Q-003 ✅ RESOLVED (owner, P6, 2026-09-27; D-062 item 1; confirmed 2026-09-28, D-064 item 1) Seller ₹5 reward.**
- **Owner (2026-09-28):** a fixed ₹5 platform reward for every successfully completed sale, written once, server-side, only in the finalization transaction; not a cash payout or a seller cash balance.
- **Owner:** a `SELLER_EVIDENCE_REWARD` reward-ledger entry of 5 non-cash points (1 point = ₹1) for a genuine UTR and screenshot, credited only when the order is `COMPLETED`, shown as a reward and announced as a "Bonus for successful selling"; no resale capacity.

The original questions:
- §9 says the seller gets ₹5 each time they submit UTR + screenshot after a buyer pays. §24 says the seller is notified of +5 *after UTR verification succeeds*.
- **Questions:**
  - Is it granted on submission or on verification? (Security proposal: on verification only.)
  - Which ledger does it go in? Reward ledger with a distinct `entry_type`?
  - Does it create resale capacity?
  - Does it count in Home's "Total Purchase Rewards"?

**Q-004 ✅ RESOLVED (owner, P2): 1 reward point = ₹1, stored exactly in paise, shown with two decimals (D-040). Reward unit semantics and rounding (§53, §55).**
- The PDF requires an explicit definition.
- **Proposal (D-007):** 1 reward unit = ₹0.01 equivalent (non-cash). Rates are stored in basis points. Round half up to the nearest paise. Confirm.

**Q-008 ✅ RESOLVED (owner, 2026-09-28; D-065 item 1) Commission "added with the selling value" (§22).** *Yes: a **confirmed** referral commission becomes a capacity credit of the referrer (P7 calls the P6 capacity interface on `CONFIRMED`, and reverses it with a compensating entry on `REVERSED`; a commission cancelled before confirmation never counts). It counts under `POOLED`, behind the same legal flag as pooled capacity.*
- Does confirmed referral commission **add to the referrer's resale capacity**? If so, is it gated by the same legal flag as pooled capacity?

**Q-009 🟢 "No cash withdrawal will be added later." (§22)**
- Should this read as "cash withdrawal will never be offered", or "cash withdrawal is not offered now and may be added later"?
- These docs currently assume **no withdrawal, ever, without explicit owner and counsel approval**.

**Q-014 ✅ RESOLVED (owner, P9 prerequisites, 2026-09-29; D-078 items 1–3) Refunds "in terms of total balance" (§38) and balance changes after a payment failure (§35).**
- Is a buyer refund real money returned outside the app (seller to buyer, recorded with evidence), or a resale-capacity/reward credit inside the app?
- §64 describes "seller/buyer refund instruction" with refund evidence, which suggests money returned externally.
- **Resolution:** a refund is real money the **seller** returns to the buyer outside the app, through the original bank/UPI route, after an admin investigated, held the seller-side amount and instructed the seller; the seller's evidence is verified by the admin. If the seller does not refund, the amount becomes the seller's account obligation (a separate ledger, may be negative, settled by an admin). The admin chooses the reversals per case (partial allowed), each an audited adjustment; ₹10,000 or more needs a second admin. STrading moves no money. §35's capacity correction is a staff adjustment (D-039). Built in P9 (D-079).

**Q-017 ✅ RESOLVED (owner, P6 prerequisites, 2026-09-27; D-057) Platform fee and how it is collected.**
- **Owner:** no platform fee in V1. The marketplace fee is a versioned policy with value ₹0; settlement records keep the platform-fee field explicitly zero; gross = the verified order amount; system/payment charge is zero; net = gross; the buyer pays exactly the order amount; no invoice, seller debt, fee receivable or deduction from other value types. A future fee needs a new owner decision and legal review.

The original question:
- §88 records `platform fee` in the seller entitlement, and §89 lists "marketplace fee" policy. But buyers pay the **seller directly**, so the platform never holds the money.
- **Questions:**
  - Is there a platform fee in V1?
  - If yes, how is it collected: invoiced to the seller, paid separately, or deducted from something?
  - What is the amount?

### Payment flow

**Q-005 ✅ RESOLVED (owner, P6 prerequisites, 2026-09-27; D-056) Timers and deadlines.**
- **Owner:** (a) the seller's clock starts when the backend accepts the buyer's UTR + screenshot evidence and the order enters `AWAITING_SELLER_EVIDENCE`; (b) the order lock lasts **29 minutes** (the owner's value; the PDF gives none), stored as versioned policy; (c) the 29-minute lock is also the buyer's evidence deadline, after which the order is `EXPIRED` and the listing released; (d) no automatic unfreeze after a missed 12-hour deadline. Seller timeout actions stay exactly as in the PDF (12 h −2, 48 h −2, every further 24 h −2) and stop once the seller's evidence is submitted.

The original questions:
- (a) Does the seller's **12 h** evidence clock start at order creation (§17 shows "T+0 order pending") or when the buyer submits evidence? The seller can't confirm receipt before the buyer pays.
- (b) How long does the **order lock** last before an abandoned order expires?
- (c) What is the buyer's evidence deadline?
- (d) If a seller submits late evidence after the 12 h freeze, is the entitlement unfrozen automatically once the order is verified, or only by an admin?

**Q-011 ✅ RESOLVED (owner, P8 go-ahead, 2026-09-29; D-076 item 4) The buyer false-UTR penalty (§0A, §18).** *The admin marks incidents after the buyer asked for help; the first two carry no penalty; the third (and every later one) opens a penalty case where the admin enters the exact penalty (no formula, Q-054), on a separate account-level obligation that may go negative; the seller is paid only the price; staff settle it; no behaviour points.*
- What counts as one "incident": an order rejected by admin as a non-genuine payment?
- What is the "configured penalty linked to the attempted product amount" deducted from? There is no wallet. Options: resale capacity, reward, a monetary fine paid externally, or behaviour points.
- Should a false-UTR incident also deduct behaviour points?

**Q-012 ✅ RESOLVED (owner, P6, 2026-09-27; D-062 item 2; confirmed and extended 2026-09-28, D-064 item 2) Approving and verifying payment destinations.**
- **Owner (2026-09-28):** no human approval workflow in V1, but full structural and security validation; up to 5 reusable saved destinations; one destination frozen per order, never switched; an unhealthy destination stops being used for new orders. **New:** a destination may be deleted only when no open order's frozen instruction depends on it (not yet enforced in P6; D-064 item 9a).
- **Owner:** no approval system. The seller supplies bank, UPI or QR details when listing; they are saved (encrypted, masked) for reuse; up to 5 per seller; changes need step-up (§48). The buyer chooses the route at BUY and the backend freezes one healthy destination of that route on the order.

The original questions:
- §0A: seller destinations "can be approved". §21 and §88: "verified destination".
- **Questions:**
  - Who approves a destination: a Finance/Admin role, or automatically?
  - How is it verified without a payout provider? Test transfer, document, manual check?
  - Are destinations configured per seller or per listing? §13 step 8 says "for a specific listing/order".

**Q-013 ✅ RESOLVED (owner, P6, 2026-09-27; D-062 item 3) "Destination unavailable" threshold (§21).**
- **Owner:** 3 distinct buyers cancelling within 1 hour, citing that the destination is not working, stop it for new orders; later orders use another healthy destination; re-activation with step-up restarts the count. Threshold and window are versioned policy.

The original questions:
- Is the trigger **2 or 3** buyer cancellations citing the destination, and within what time window?
- Does it pause the destination automatically, or queue it for admin review?

**Q-016 ✅ RESOLVED (owner, P5 prerequisites, 2026-09-27; D-049 item 2) Listing quantity.**
- **Owner:** every listing is one copy. Buy makes it unavailable to other buyers at once; a successful transaction makes it unavailable permanently; a cancelled order releases it. A seller may create another listing for the same or another eligible product. No multi-copy listings in P5.

The original question:
- Is a listing **single-unit**? That is the order-lock model: "order disappears from ordinary available-buy state", and the listing closes after sale.
- Or can an ORIGINAL product be sold to **many buyers**, each receiving their own licence, like a normal digital store?
- For RESALE the licence transfers, so single-unit is implied.

**Q-029 ✅ RESOLVED (owner, P6 prerequisites, 2026-09-27; D-058) V1 verification source.**
- **Owner:** STrading has no authorized bank/PSP statement, reconciliation API or other authoritative source for V1, so every order is verified manually by staff (`ManualReviewAdapter` only). Matching evidence never verifies automatically; pre-checks are signals only; the reviewer records the amount actually received (overpayment → approve and deduct via D-054; underpayment → never verified). Staffing the queue remains a launch item.

The original question:
- The PDF allows automated verification only through an authorized reconciliation source. None is named.
- **Please confirm:** in V1, **every** order with evidence goes to **manual admin verification**. This has operational staffing implications.
- Is any authorized bank/PSP statement or reconciliation API actually available to the business?

**Q-036 ✅ RESOLVED (owner, P6 prerequisites, 2026-09-27; D-059) Can an order be verified if the seller never submits evidence?**
- **Owner:** never. No order completes without the required seller-side evidence, even with stronger buyer evidence (§0A). The PDF escalation continues; staff may end the order as `CANCELLED` (for example `SELLER_EVIDENCE_MISSING`), which does not count against or penalize the buyer; refunds are P9. A seller's "payment not received" statement is recorded as a review signal only: it does not satisfy the requirement, stop the timeout or change the order state.

The original question (found in the final audit):
- §0A: the order stays PENDING "until the marketplace has received the required buyer **and** seller-side evidence **and** the backend verification process has succeeded."
- If a buyer genuinely paid but the seller never responds, the seller is penalized (12 h / 48 h / +24 h) but the buyer never receives the product.
- **Question:** may an admin verify the order on buyer evidence plus stronger evidence alone (e.g. a transaction video, §15) when the seller is unresponsive? Or must the order be cancelled or refunded?
- The docs currently require both evidence packages and do not invent an exception.

**Q-037 ✅ RESOLVED (owner, 2026-09-28; D-064 item 5 as corrected by D-065 item 1) Can purchase rewards be spent?**
- **Owner (final):** rewards are **not** spent at checkout. They count toward the user's internal **resale-listing capacity**: purchase value + purchase reward + confirmed referral commission + the ₹5 successful-sale reward (for example ₹2,000 + ₹129 + ₹20 + ₹5 = ₹2,154). That is a listing limit shown only on the Sell/listing-price screen, never cash, a wallet or a payment balance. No reward-credit payment exists in V1, so §20's exclusion of "reward-credit usage" has nothing to exclude.
- *Superseded wording (D-064 item 5, kept for history):* "yes, as payment or credit toward another purchase inside STrading".

The original question:
- §20 excludes "reward-credit usage where applicable" from commission. That implies rewards might be usable as credit toward purchases.
- Everywhere else, rewards are only non-cash, non-withdrawable and non-transferable, and feed resale capacity. No section describes spending them.
- **Question:** can a buyer pay part of a price with reward credit? The docs assume **no** until confirmed.

**Q-038 ✅ RESOLVED (owner, P6, 2026-09-27; D-062 item 4; superseded 2026-09-28 by D-064 item 4; superseded again 2026-10-04 by D-080 item 1: SUPER_ADMIN decides every case, with no FINANCE role and no assignment) Which staff roles may approve or reject payment verification?**
- **Owner (2026-09-28):** an `UNDER_REVIEW` order appears first in the SUPER_ADMIN queue; SUPER_ADMIN decides it or assigns it to FINANCE or an authorized ADMIN, who then decides; SUPER_ADMIN keeps final authority; SUPPORT_AGENT never approves. All steps audited, with staff step-up. Built in P10 (D-064 item 9b).
- **Owner:** FINANCE, ADMIN and SUPER_ADMIN approve or reject; SUPPORT_AGENT may only request additional evidence.

The original question:
- §15: "UNDER_REVIEW → **Admin/support** verification". §36: Support Agent = "support only"; Finance = "transactions/settlements".
- The docs currently allow FINANCE/ADMIN/SUPER_ADMIN, and SUPPORT_AGENT only to *request additional evidence*. Should support agents also verify?

**Q-018 ✅ RESOLVED (owner values D-064 item 6; engineering defaults D-065 item 3, 2026-09-28) Configuration values the PDF leaves unset.** *All values below are now versioned policy, seeded or assigned to their phase; none is claimed to come from the PDF.*
- ~~minimum and maximum listing price~~ decided by the owner (D-049 item 12): minimum **₹101**, maximum **₹10,000**, backend-enforced from versioned policy configuration. The effective maximum for a listing is the lower of the configured maximum and the user's available capacity.
- ~~the cancellation-limit consequence~~ owner (2026-09-28, D-064 item 6): exceeding 4 per hour only blocks further cancellations; no behaviour penalty.
- ~~the high-value adjustment threshold that needs second-admin approval~~ owner: ~~**₹10,000 or more**, with a different authorized approver (P10)~~ removed by the owner (D-080 item 2): no second approval anywhere.
- ~~the commission PENDING → CONFIRMED delay~~ owner: ~~**7 days** after `COMPLETED`~~ removed by the owner (D-080 item 5): credited when the purchase completes, the policy version stored on each commission.
- ~~the "large-value listing" threshold that needs step-up authentication~~ owner: **₹5,000 or more** (not yet built; D-064 item 9e).
- ~~per-type upload size limits and allowed file types~~ **owner's strict V1 allowlist (D-067), superseding the D-065 table:** only JPG/JPEG, PNG, WebP, SVG (strictly validated), PDF, MP4 and MKV (H.264 + AAC, probed) and MP3; everything else is rejected, including ZIP and every archive, 3D formats and software. SOFTWARE, 3D_ASSET and OTHER are disabled by policy. Extension, declared type, magic bytes, codec, size, malware scan and SHA-256 are all checked. Seeded as `uploads.rules` version 1; the validator refuses any wider policy. Sizes stay the D-065 engineering defaults.
- evidence size and format limits: payment screenshots JPEG/PNG/WebP up to 8 MiB, seller QR images up to 4 MiB, additional evidence images up to 8 MiB, PDF up to 15 MiB, MP4 up to 50 MiB (owner, D-064 item 7); rights evidence images 10 MiB, PDF 25 MiB, MP4/MKV/MP3 100 MiB (engineering, D-065/D-067). Evidence is never SVG. All published in `uploads.rules` version 1.
- ~~access and refresh token lifetimes~~ set for consumers: access about 10 minutes (D-005), refresh 30 days from each successful rotation (D-042)
- ~~admin session timeout~~ owner (2026-09-28, D-064 item 6): **15 minutes idle** (P10); owner (2026-10-04, D-083 item 3): web **8 hours** absolute; the Android Super Admin app up to **12 hours**.

The owner's values and the engineering defaults above are V1 policy choices, not PDF numbers, and are stored as versioned policy configuration (§89). Nothing in Q-018 is open.

### Behaviour system

**Q-006 ✅ RESOLVED (owner, P8 go-ahead, 2026-09-29; D-076 item 3) Point mechanics.** *Hard maximum 10.0, hard floor 4.0; at the floor the account is restricted automatically and a case opens; one open case at a time, a new one after the last closed; the first admin restoration is exactly +0.5, later ones the admin's choice.*
- (a) Can points go below 0? Is there a floor?
- (b) "At 4 points" vs "4 or below" (§21A): if an admin restores a user to exactly 4, does that immediately re-trigger an intervention case? Should restoration target *above* 4?
- (c) Is the maximum hard-capped at 10?
- (d) Does being at or below 4 automatically restrict activity, or only create a case?

**Q-007 ✅ RESOLVED (owner, P8 go-ahead, 2026-09-29; D-076 item 3) The +0.1 recovery triggers.** *+0.1 per completed purchase (buyer) and per verified, completed sale (seller); never above 10.0; a versioned daily cap, initially +1.0 per UTC day; nothing for an unverified UTR.*
- Is "successful buy" a *verified completed purchase*?
- Is "successful UTR submission as a seller" a *verified* order?
- Should recovery be rate-limited to stop self-trading used to farm points?

### Identity, admin, accounts

**Q-010 ✅ RESOLVED (owner, P3 prerequisites, 2026-09-26): consumer authentication is OTP-only in V1; no consumer passwords in P3; passwords may be added later as an additive feature (D-044). User passwords in V1.**
- §3 prefers OTP only, but §59 lists `/v1/auth/password/change`. Are user passwords included in V1?

**Q-019 ✅ RESOLVED (owner, P7 prerequisites, 2026-09-29; D-069) Referral capture and visibility.** *No manual code field at sign-up; attribution only from a referrer's app/deep link, recorded after the user explicitly confirms it, at account creation; immutable, one level, 0.5 % from Level-A purchases only. Level B shows masked usernames and non-sensitive information only: no phone numbers, no amounts, no Level-B commission.*
- Is a referral code required at sign-up or optional? Can it be entered later?
- How does the referral link carry the code: a deep link at install?
- What Level B information may the referrer see? Privacy suggests masked usernames only.

**Q-020 ✅ RESOLVED (owner, 2026-10-04; D-082) Super Admin identity.** *One profile with a changeable password, one verified phone and two trusted Gmail accounts. Ordinary login: password, Firebase phone OTP, Google OIDC with the primary Gmail and an authenticator-app code. Sensitive recovery: phone OTP and both Gmail accounts, then a 24-hour wait with alerts. Google through OAuth/OIDC only; no STrading email codes; no Google credentials stored.*
- §36: the Super Admin sets an ID and password with "**Gmail + phone number** two-step verification" and can recover a forgotten username or password.
- **Questions:**
  - Should the Gmail verification use Google Sign-In (OIDC) or an emailed code? The latter needs an email-sending service.
  - Which phone number and OTP provider?
  - Is TOTP or a passkey acceptable as an added factor?
- **Proposal:** D-011.

**Q-021 ✅ RESOLVED (owner, 2026-10-04; D-083 item 1, approves D-012) Admin recruitment.** *P10 builds invitation, approval (the Super Admin verifies the UID), suspension and the delegation record; every ADMIN account keeps zero permissions until the owner delegates.*
- §36: an admin can open the backend "after the Super admin will verify admin's UID and password".
- **Proposal (D-012):** an invitation plus approval flow in which the Super Admin never learns admin passwords. Confirm.

**Q-022 ✅ RESOLVED (owner, 2026-11-19, D-146): no deletion in the app; only the owner removes an account with the owner's tool; financial and audit records stay, append-only. Account deletion and data retention.**
- The PDF lists `account_deletion_requests` and `consent_records` tables and a data-retention policy, but defines no flow.
- Play policy requires in-app account deletion. Audit, financial and fraud history must be kept.
- What is retained, for how long, and what is anonymized?

**Q-035 ✅ RESOLVED (owner, P3 prerequisites, 2026-09-26): required at sign-up; unique, case-insensitive; 3–30 ASCII letters, digits or underscore, starting with a letter; users cannot change it; an admin or the Super Admin may rename it only through an audited administrative action (D-043). Username rules.**
- Is the username chosen at sign-up? Unique? Changeable? What character rules apply?
- Public UID: the proposed format is in D-023.

**Q-040 ✅ RESOLVED (D-065 item 5 and D-067 item 2, 2026-09-28; engineering mapping on the §0A gate, owner interpretation for orders in progress) Consent documents and capability mapping (found in P3).** *Account usage needs the current TERMS and PRIVACY; buying (`can_buy`) adds BEHAVIOUR_RULES; product creation (`can_create`) and listing, ORIGINAL or RESALE (`can_sell`), add SELLER_TERMS and LICENCE_TERMS; Owned Things needs the licence and an active account (P7); sensitive actions add step-up. **An order keeps the terms it started under:** it records `consent_policy_version`, and its later steps (evidence, statements, help requests) are judged by that snapshot, never re-gated against newer terms. New transactions need the current version. Backend-only, through the versioned `consent.requirements` policy; unpublished means every capability is off. The document texts and versions are legal content the owner publishes before launch (a Phase 14 item), never invented.*
- §0A requires mandatory terms to be accepted before the relevant functionality, but neither the PDF nor the docs say **which documents each capability needs**, or what the documents say.
- P3 built the gate with no hard-coded list: the versioned policy `consent.requirements` names the documents, their current versions and the documents each of `can_buy`, `can_sell` and `can_create` needs (D-045). **With no published policy, every capability is off (fail closed).**
- **Owner or legal decision needed:** the documents (the terms, the privacy policy, the behaviour rules, seller terms, licence terms), their texts and versions, and the capability mapping. For example, does `can_buy` need the terms, the privacy policy and the behaviour rules, and does `can_sell` also need the seller terms?

**Q-042 ✅ RESOLVED (D-065 item 5, 2026-09-28; a P12 requirement) Cloud custody of the phone-encryption key (D-045 item 14).** *KMS-backed envelope encryption; the consumer API may only encrypt (KMS encrypt-only permission or a public key) and never holds a decrypting key; decryption only in a narrowly scoped, audited server-side function; separate least-privilege encrypt and decrypt permissions; key versions kept for rotation; local and test keys separate; no secrets in the APK.*
- D-027 limits phone decryption to a small audited function. A single cached data key, wrapped by KMS and held by the consumer API, would let that API decrypt every phone.
- **Options:** per-record envelope encryption, where the consumer API may only *encrypt* with KMS and only an audited service may decrypt; or asymmetric encryption, with a public key in the consumer API and the private key only in the audited decryption service; or another model the owner prefers.
- The P3 storage format (key version per value) allows either. **Owner decision needed before P12.**

**Q-041 ✅ RESOLVED (owner, P4 prerequisites, 2026-09-26; D-048 item 7): P4 tests that the API never returns raw bucket or object URLs; the emulator's privacy is not treated as proof of production security; real private Cloud Storage with signed access is verified in P12/staging. The local storage emulator enforces no access control (recorded as D-038 required).**
- `fake-gcs-server` serves every object to anyone, so P4's check "direct object URLs fail (emulator)" cannot be proven locally.
- **Proposal:** in P4, test that the API never returns raw bucket URLs, only short-lived signed URLs; prove bucket privacy (public-access prevention, direct URLs refused) on real Cloud Storage in staging (P12).
- **Owner decision needed:** accept that the P4 verification item is split this way.

**Q-039 ✅ RESOLVED AND IMPLEMENTED (D-065 item 5, D-067 item 3, 2026-09-28) Reserved usernames (found while recording D-043).** *The seeded versioned `usernames.reserved` policy is checked at sign-up (`strading.auth.usernames`) before the ticket is consumed. Normalization: case folding, look-alike digits (0→o, 1→i/l, 3→e, 4→a, 5→s, 7→t), underscores split the name into parts. Distinctive terms (admin, administrator, superadmin, moderator, support, staff, system, security, official, strading, helpdesk) are refused as the whole name, a part, a prefix or a suffix; common words (mod, help, root, trading, platform, team) only as the whole name or an exact part. The refusal is the generic `USERNAME_UNAVAILABLE`; the list is never exposed; a missing policy fails closed; existing names are not renamed.*
- D-043 does not say whether some names are blocked. Examples: `admin`, `support`, `moderator`, `strading`, or names that imitate staff.
- Without a reserved list, a user could register a name that looks like an official account.
- **No rule has been added.** An owner decision is needed: no reserved names, or a reserved list. A list would be kept in versioned configuration so it can grow.

### Content and product

**Q-015 ✅ RESOLVED (owner, 2026-10-05; D-088) Missing screenshots.**
- The PDF refers to "a page example" (§25) and "the sample examples in screenshot" (§61). **No screenshots are included in the PDF.**
- Please add the reference screenshots to the project, e.g. `docs/reference/`, before UI implementation.
- **Owner update:** the examples will go in `docs/reference/little_ui_example/` and cover about 3 tabs. They are small hints only and must not be copied wholesale; the STrading design is intended to be substantially different (see UI_SPEC.md, "Reference UI examples").
- **Resolution:** the owner approved and froze the Cyprus Clay visual design (`docs/design/`); the reference screenshots stay inspiration only.

**Q-024 ✅ RESOLVED (owner D-048 item 3; D-065 item 5; owner D-067, 2026-09-28) Software, executables and archives.** *V1 accepts no archive of any kind (ZIP, 7Z, TAR.GZ …), no executable and no software package. SOFTWARE, 3D_ASSET and OTHER are disabled by policy. Uploaded binaries are never executed; ClamAV, type detection and executable refusal are never bypassed. SOFTWARE stays in the domain model. Widening this needs a code change and the owner's approval (the policy validator enforces the allowlist).*
- Are SOFTWARE products allowed in V1, given §73's warnings? Which formats (APK? ZIP?) are permitted?
- A per-type allow-list is needed.
- **Decided:** the versioned `uploads.rules` policy controls the allowed product and file types, the size limits, whether archives are allowed, and the archive depth, entry-count and compression-ratio limits. With no active policy, uploads fail closed.
- **Still open:** the policy values themselves, and whether executable or installer formats (APK, EXE, JAR, scripts) may ever be sold. The P4 format registry (D-047, approved) contains no executable or installer formats, so they are rejected, including inside archives, until the owner decides. SOFTWARE stays a valid product type (§5): SOFTWARE drafts may exist, but cannot become submit-ready unless the active policy allows a representation (owner clarification, 2026-09-26).

**Q-023 ✅ RESOLVED (owner, P7 prerequisites, 2026-09-29; D-071) Offline viewing.**
- Confirm that V1 has **no** offline viewing (the §30 default).
- **Owner:** confirmed. Offline, the Owned Things page stays visible but purchased content cannot be opened or played, and marketplace content does not load. Any future offline mode needs an explicitly approved policy; it is never introduced silently.

**Q-025 🟢 Jurisdiction and currency.**
- Assumed **India only, INR only** (A-001). Confirm.

**Q-034 🟢 Watermarking.**
- Visible or invisible (forensic) watermarks? For which product types? §45 says "where practical".
- **Owner (2026-09-26, D-048):** deferred. P4 previews are generated without a watermark.

**Q-043 ✅ RESOLVED (owner, P5 go-ahead, 2026-09-27; D-051): V1 has only `PERSONAL_NO_RESALE` and `PERSONAL_RESALE`, STrading platform licences with no copyright or external commercial rights; no commercial-use licence in V1 — Platform licence-type codes and their meaning (found while recording D-048).**
- D-048 decided that licence types are versioned, platform-controlled codes, and that an external licence's name is evidence only. P4 invents no legal licence categories.
- **Owner or legal decision needed before listings and licences (P5/P6):** the code list (for example personal or commercial use), what each code permits (§6 permitted actions, resale, transfer, derivatives), and the terms version each code refers to.
- **Proposal: D-050, PROPOSED FOR OWNER REVIEW (2026-09-27).** A versioned `licence.types` registry (fail closed) with four V1 codes: `PERSONAL_NO_RESALE`, `PERSONAL_RESALE`, `COMMERCIAL_NO_RESALE`, `COMMERCIAL_RESALE`. Every derivative right is off, and every term is perpetual until revoked. It raises one tension for the owner and counsel: what commercial use means for content that can be viewed only inside the app (§0A).

**Q-044 ✅ RESOLVED (D-065 item 4, 2026-09-28; engineering defaults, seeded as `previews.rules` v1) How much of a product a preview may show (found while proposing D-047).** *Photos a downscaled still (≤ 1,024 px); PDF/eBook the first 3 pages or 10%, whichever is smaller; video 30 s or 5%; audio 30 s or 10%; a course a bounded teaser; templates a flattened render; 3D rendered images or video; never the original. P4 generates stills only, within these bounds.*
- D-047 (approved) provides previews in P4 only for images (a reduced copy) and videos (one poster frame).
- **Owner decision needed:** may PDFs, eBooks, audio, courses or templates have previews (for example the first page, or a 30-second clip), and how much may they show?

**Q-045 ✅ RESOLVED (owner, P5 go-ahead, 2026-09-27; D-051 item 2): POOLED is the intended V1 model and ORIGINAL and RESALE listings both use the pooled ceiling; zero eligible capacity means no sellable listing (no free ceiling); the §12 legal gate stays, so while the configured model is ITEM_BOUND, ORIGINAL listings fail closed — The capacity ceiling for ORIGINAL listings (found while recording D-049).**
- D-049 item 1 puts ORIGINAL listings under the capacity ceiling. Two cases have no defined answer:
  - **ITEM_BOUND (the production default).** Capacity is bound to the lot of a purchased item and used to resell that item (§12). An ORIGINAL product was created, not purchased, so it has no lot of its own. Which capacity bounds its listing: none, the user's lots under some rule, or something else?
  - **A user with no eligible purchases** has no capacity in either model. Read literally, they can never list an ORIGINAL product, and a new marketplace would have no first sellers. Is that intended? If not, where does their ceiling come from (for example an admin capacity grant under §35/§37, or the configured maximum alone)?
- **Blocks:** the ORIGINAL listing gate and `resale-preview`. The implementation must not pick an answer.

**Q-046 ✅ RESOLVED (owner, P5 go-ahead, 2026-09-27; D-051 item 3): a listing with a pending required control is neither published nor discoverable (fail closed) — Pending P8 controls and publication (found while recording D-049).**
- D-049 item 9: controls owned by P8 (behaviour restrictions, fraud and risk rules, blocking copyright or fraud cases) stay `PENDING_CONTROL`, and no publication path may claim final approval while a required control is pending.
- Until P8, every listing has pending controls. May such a listing be `PUBLISHED` and discoverable, with its pending controls recorded? Or must it wait in `PENDING_CONTROLS`, not discoverable, until P8 decides? The second answer means no listing can appear in discovery before P8, and P5 discovery could only be tested with test data.
- **Blocks:** the listing state machine (DATABASE_MODEL §5) and what P5 discovery can return.

**Q-047 ✅ RESOLVED (P5, 2026-09-27; D-052, from the owner's P5 rules C and I): P5 builds the listing-side hold as a service interface with a hold token and race tests, and P6's order creation calls it; a cancelled order releases the buyer's hold and the seller's reservation stays; the caller supplies the hold expiry (Q-005) — The Buy lock across phases, and what a cancelled order releases (found while recording D-049).**
- **Split (recorded reading, needs confirmation):** order creation (`POST /v1/orders`) is P6 and includes the payment instruction that P5 must not build (D-049 item 8). P5 builds the listing-side atomic lock, unlock and sold transitions with race tests at the service layer, and P6's order creation calls the lock in its own transaction. Should P5 instead expose a Buy action of its own?
- **What a cancellation releases (recorded reading, needs confirmation):** a cancelled order releases the buyer's hold (the listing returns from `LOCKED` to `PUBLISHED`) and keeps the seller's capacity reservation active, because the listing is available again. Only a seller cancellation, a staff removal or a sale ends the reservation.
- The lock's expiry time depends on Q-005 (timers, P6). *Resolved by D-056: 29 minutes.*

**Q-048 ✅ RESOLVED (P5, 2026-09-27; D-052): `GET /v1/listings`; newest first by default (§27 freshness); price sorting with or without a band; bands inclusive as written; prices in paise (₹1,999.01–₹1,999.99 in no band, visible unfiltered); no other §25 filter in P5; no seller identity on detail (§42); metadata edits for both listing types without re-moderation (owner rule J); price edits only in DRAFT — Discovery and listing details not covered by D-049 (found while recording it).**
- **Discovery path:** the recorded reading is `GET /v1/listings`. PDF §59 names `GET /v1/products` for discovery, and that list endpoint would not be built. Confirm.
- **Order:** the default order when no sort is chosen (needed for stable paging), and whether price sorting is also offered together with a price filter (D-049 speaks of sorting "without a price filter").
- **Band edges:** confirm that a ₹500 listing appears under both of the first two filters; and whether listing prices must be whole rupees (otherwise ₹1,999.01–₹1,999.99 falls in no band).
- **Other filters:** whether the §25 filters (category, licence type, rating, newest, popular, resale permitted) come later.
- **Creator information** the detail page may show (§26), given the §42 note that cards show no seller username or display name.
- **ORIGINAL metadata edits:** D-049 item 6 allows RESALE display-metadata edits without re-moderation. May an ORIGINAL listing's title or description change after moderation, and does that need re-moderation?
- **Price edits:** may a published listing's price change (its capacity reservation would change), or does a new price need a new listing?

**Q-049 ✅ RESOLVED (D-065 item 5, 2026-09-28; the owner's P5 rule A kept) May a rights-holder list an accepted LICENSED_RESALE product as an ORIGINAL listing? (found while implementing P5)** *No: an ORIGINAL listing needs accepted `ORIGINAL_CREATION` provenance; a licensed product is resold through RESALE with the active-licence and resale-right checks. No change to P5.*
- The owner's P5 rule A (D-051 item 4) makes an ORIGINAL listing require accepted `ORIGINAL_CREATION` provenance. P5 implements exactly that.
- PDF §7 describes an ORIGINAL listing as "Creator/rights-holder lists their own legitimately licensed product", and §28's rights gate accepts "a valid ORIGINAL or LICENSED_RESALE right" (also CLAUDE.md's rights gate). Read together, a seller whose external licence was accepted by the platform (`LICENSED_RESALE` provenance) could list that product as an ORIGINAL listing.
- The implemented rule is the stricter one and fails closed: such products cannot be listed in P5. **Owner decision:** keep rule A as it is, or also allow accepted `LICENSED_RESALE` provenance for ORIGINAL listings (and under which licence types).


**Q-050 ✅ RESOLVED (owner, 2026-09-28; D-065 item 1): not a checkout credit. The question below no longer applies: there is no reward-credit payment, no split payment and no seller reimbursement. Rewards, confirmed commission and the ₹5 feed the resale-listing capacity instead (built in P6 for the ₹5; P7 applies it to confirmed commission).** How is a purchase partly paid with reward credit settled with the seller? *(opened 2026-09-28 by D-064 item 5)*
- Q-037 (answer A) lets a buyer use reward credit toward a purchase inside STrading. Under the manual external payment model the buyer pays the seller directly (§0A, §88), so a credited portion never reaches the seller from the buyer.
- **Questions:**
  - Who covers the credited portion for the seller, and in what form (the seller's own non-cash reward, a platform obligation, or something else)? V1 has no payout provider and no cash withdrawal (§22).
  - Is there a maximum share of a price payable with reward credit?
  - Does the credited portion earn a purchase reward, count toward the buyer's resale capacity lot, or count toward the seller's settlement?
  - What amount must the buyer's and seller's evidence show (D-060 compares both with the order amount)?
- *Answered:* every order is paid in full externally (§0A); nothing else is planned.
**Q-051 ✅ RESOLVED (owner, 2026-09-28; D-068) What happens when the buyer's and the seller's payment details do not match?** *(found while confirming D-066)*
- **Owner:** only an exact match of every D-060 check completes automatically. A mismatch (the UTR, the amount, the route or provider, a screenshot or OCR conflict, or any other failed check) never completes and never grants anything. It never adds or deducts money or capacity, and it **never opens staff review automatically**: it is recorded and the order stays `VERIFYING`.
- Review opens only when the buyer or the seller explicitly asks for help (`POST /v1/orders/{id}/verification/request`), or when staff open it on a customer's request. Then staff decide: an underpayment is never approved, and an overpayment may be approved with the excess only recorded (D-066). Any correction is an explicit, audited admin adjustment.

**Q-052 ✅ RESOLVED (owner, P7 prerequisites, 2026-09-29; D-073) The first-1000-users promotion: when it is granted and what reverses it.** *A slot is taken when a new account completes registration: OTP, the mandatory terms and the registration transaction, with no purchase or referral needed and nothing for duplicate, failed, abandoned or rejected registrations. A temporary freeze or block locks the bonus (usable again after a legitimate unblock); a permanent ban makes it permanently unusable through an audited adjustment. The grant record is never deleted or rewritten.* *(found while recording D-070, 2026-09-29)*
- D-070 fixes the amount (random ₹300–₹500), the 1000 slots, one grant per user, the admin counter and the capacity-credit form. Two things it does not say:
  1. **Trigger:** which event takes a slot? *Recommended:* successful consumer account creation (in the same transaction, so the first 1000 accounts created get the 1000 slots). Alternatives: completing the terms gate, or the first completed purchase.
  2. **Fraud or ban:** if a recipient is later banned for fraud, is the credit reversed (an exact compensating entry by an audited admin decision), or kept? The slot is never returned to the pool either way (the count only goes down, D-070).
- Until answered, P7 builds nothing that allocates the promotion.

**Q-053 ✅ RESOLVED (D-146, 2026-11-19): a removed account can never sign in again, so its bonus cannot be used. The promotional bonus when an account is deleted.** *(found while recording D-073)*
- D-073 covers freezes, blocks and permanent bans. It does not say what happens to a bonus when the user deletes their account (`DELETION_PENDING`, then `DELETED`). *Suggestion:* lock at `DELETION_PENDING` (the request can still be withdrawn) and revoke at `DELETED`; the grant record and its slot stay. This needs no answer for P7, which builds no deletion flow.

---

## Part 3 — Working assumptions (please confirm)

- **A-001:** India market, INR currency only, E.164 with +91 as the default region for normalization. Other countries' numbers are rejected until configured.
- **A-002:** "The data must be stored for each user separately with separate column and rows in the Admin Panel" (headings of §51, §53, §54) means the admin panel shows **per-user views** (each user's ledgers, orders and events as separate rows and columns). It does **not** mean a physical table per user, which would be unsafe and unscalable.
- **A-003:** ORIGINAL (§0A) = ORIGINAL_CREATION (§6). PLATFORM_CREATED is reserved for content the platform itself publishes.
- **A-004:** `FEATURE_FLAG_POOLED_RESALE_CAPACITY` is FALSE in **all** environments by default. It may be switched on in dev/staging for testing only.
- **A-005:** `FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER` is FALSE in all environments. No provider SDK is added until a future, explicitly approved phase.
- **A-006:** The admin web app is not distributed through any app store. (The separate Android Super Admin app, D-083 item 4, is Q-060.)

### Found in P8

**Q-054 ✅ RESOLVED (owner, 2026-09-29; D-076 item 4 correction) The false-UTR penalty amount.** *No automatic formula: the third qualifying incident creates a penalty/review case and the admin enters the exact amount for that user and case (no percentage, fixed amount, minimum, maximum or policy). Every later qualifying incident goes through the same admin decision.*

**Q-055 🟢 (P12) The IP-location/ASN data source.** Impossible-travel and ASN-change signals have a provider-agnostic interface and stay unavailable until a source is chosen (owner, D-076 item 6). Its licence or key goes to Secret Manager.

**Q-056 ✅ RESOLVED (P9, 2026-09-29; D-078 item 6, D-079) Report attachments and review signals.** Reports accept up to five attachments from the approved V1 allowlist, processed by the media pipeline. Reviews record a LOW review-farming signal when the reviewer and the seller traded in both directions; a signal never hides a review by itself.

**Q-057 🟢 (after P9) Showing a seller's refund obligation at purchase time.** The owner decided that a seller who does not refund owes the amount on an account obligation "like the penalty" (D-078 item 1). P9 records it on a separate ledger and does **not** add it to the purchase-time `outstanding_penalty` shown to a buyer, because that snapshot is the P8 false-UTR penalty only (D-076 item 4) and P8 behaviour must not change. Should an outstanding refund obligation also be shown (or included) when that user buys something? Until the owner decides, it is visible to staff only and settled manually.

### Found at the P9 commit

**Q-058 ✅ RESOLVED (owner, 2026-10-04; D-080 item 3, D-081) How the secret SUPER_ADMIN capacity override is recorded.** *Hidden from users, ADMIN, histories and reports, with no normal ledger transaction; every override writes one tamper-evident security record in its own hash chain, readable only by SUPER_ADMIN, and an override cannot commit without it.*

**Q-059 ✅ RESOLVED (owner, 2026-10-04; D-083 item 2) Removing override security records from view.** *Deletion stays impossible. SUPER_ADMIN may hide and unhide a record (reason, step-up); the record, its hash chain and the hide and unhide actions are kept, and hidden records stay viewable by SUPER_ADMIN. Built at the service layer with D-084 (2026-10-04), together with revoke/reinstate of an override's effect; the panel is P10.*

### Found in the P10 prerequisite audit

**Q-060 ✅ RESOLVED (owner, 2026-11-01; D-105 items 2 and 6): a privately distributed, signed APK with a Keystore device key; the specifics are D-106.** *The original question, kept as history:* **The Android Super Admin app's distribution and device security.** The owner wants a separate Android Super Admin app (D-083 item 4); A-006 keeps the admin web out of app stores. How is the admin app distributed (for example a private Managed Google Play or internal-testing track, or a signed APK installed directly), and which device controls apply (Play Integrity, certificate pinning, Keystore, screen-capture blocking, rooted-device policy)? Not needed for P10.

### Found in the pre-P10 API resource-consumption audit (2026-10-04)

**Q-061 ✅ RESOLVED (owner, 2026-10-04; D-086) A per-user rate limit for authenticated reads.** *Approved as proposed and built: `api.read.user`, 120 requests per 60-second window per authenticated user, on the existing Redis limiter (fail closed), keyed by the user's public ID and never by the requested resource ID; 40 authenticated consumer GET routes; the licence certificate and content streaming keep their own controls. Negative caching, a Bloom filter and order-detail caching are not required: rate limiting is the control for this case.* The finding: §49 asks for rate limiting on every API and D-028 plans per-user endpoint-class buckets, but the application limiter (`auth.rate_limit`, Redis, fixed windows, hashed identities, fail closed) covers only sensitive actions (sign-in, step-up, order creation, evidence, destinations, uploads, product and listing creation, reviews, certificates, content opening). **Authenticated reads have no limit:** a signed-in client may repeat `GET /v1/orders/{id}` (and `/verification-status`, `/v1/transaction-verification/{id}`, `/v1/listings/{id}`, `/v1/licenses/{id}`, `/v1/owned-items/{id}`, `/v1/support/tickets/{id}`, and every other authenticated GET) without bound. Measured on PostgreSQL: 300 unique random well-formed order IDs gave 300 identical `404 NOT_FOUND` answers and 300 order lookups plus 300 session lookups; a malformed ID never reaches the order table (rejected in-process) but still costs the session lookup. Public IDs carry 60 random bits (not enumerable) and each lookup is one owner-scoped indexed query, so this is general request flooding, not an invalid-ID weakness or cache penetration (there is no cache). Cloud Armor per-IP rules (P12) cover a single address, not one account spread over many addresses. No policy value exists for a read limit, so nothing was built. *Engineering proposal for the owner:* one central dependency on authenticated consumer GET routes, bucket `api.read.user`, keyed by the user's public ID (one active session per account, D-076; never the requested resource ID), **120 requests per 60-second window** (app polling during verification is about 6–12 a minute; this caps one account at 7,200 reads an hour), reusing the existing `429 RATE_LIMITED` with `retry_after_seconds` and `Retry-After`, and failing closed like the existing limiter when Redis is unreachable.

**Q-062 🟡 (before production, P12) How Super Admin security alerts reach the phone and the Gmail accounts.** D-082 item 3 requires alerts to the phone and both trusted Gmail accounts when a recovery is requested (and P10 also alerts on completion, cancellation and a password change). D-082 item 4 rules out STrading email *codes* and says no email-sending provider is needed for sign-in; no owner decision names a channel for *alerts*. P10 (D-087 item 14) records every alert per channel (`core.admin_security_alerts`), logs it locally (masked) and shows alerts and pending recoveries in the admin panel at once; nothing is sent to the phone or Gmail yet. *Options for the owner:* an SMS provider for the phone alert and a transactional email provider for the Gmail alerts (each a credential kept in Secret Manager), or alerts through the separate Android Super Admin app's notifications (Phase 11A), or both. Not blocking P10.

**Q-063 🟢 (with P11) The public UI configuration keys.** §39 and D-083 item 6 make public UI configuration (banners, home section order, feature visibility, maintenance mode, promotional text, category visibility, price filter ranges, support contact, announcements) editable by SUPER_ADMIN. P10 builds the typed configuration endpoint for the keys that exist (`resale_capacity.model`, the feature flags) but defines no public UI keys: their shapes and the consumer read endpoint belong with the Android app's UI contract (P11). *Proposal:* define each key with a strict schema (text lengths, allowed values, no markup) when the app needs it, served by a public `GET /v1/config/public`. **Partly resolved by D-119 item 5:** the endpoint exists and serves maintenance mode (`platform.maintenance`); banners, section order, announcements and the other keys stay open.

### Found at the P11 design approval

**Q-064 ✅ RESOLVED by D-139 (owner, 2026-11-16): option C, hardware Key Attestation with proof of possession on every request plus Play Integrity default verdicts through the Cloud project; the supervised physical-device evidence is still required before production enforcement.** Original question: **Integrity attestation and release signing for APK-only distribution.** The backend requires a passing Play Integrity verdict on sign-in, refresh and sensitive endpoints (SECURITY_MODEL §3.1). Play Integrity's app-recognition verdict is tied to Google Play's records, so an APK not installed from Google Play may not be recognised. The owner must decide how the APK build is attested, how release signing keys are held, and how the APK is distributed and updated. Nothing is configured now (D-089). **Recommendation recorded in D-119 item 7** (owner decision still needed, Phase 12): never require the app or licensing verdicts for an APK; use the device verdict as a risk signal only. Release signing stays a Phase 12 prerequisite.

**Q-065 🟡 (P11 deep links) Fresh-install referral attribution without the Play Install Referrer.** D-069 planned a verified App Link plus the Play Install Referrer for fresh installs. Without Google Play, a referral link opened before the app is installed may not reach the app after installation. The owner must decide how a fresh APK install receives the referral. No referral-code field may be added without a new owner decision (D-069 item 1).

**Q-066 🟡 (before P11 security hardening) Which consumer endpoints require a Play Integrity verdict?** D-004 as adopted by D-065 and SECURITY_MODEL §3.1 require a passing verdict on sign-in, refresh and the money, evidence and listing endpoint classes, and ARCHITECTURE §4.5 also describes an integrity token for opening Owned Things content. The built API gates the sign-in and session paths and the order, payment-destination and refund mutations, but not the listing and product endpoints or `open-session`, so the coverage is not aligned with the documented scope. An explicit owner/security decision is needed on which endpoint classes must require a verdict, and then the code or the documentation is aligned to it. It interacts with Q-064, because APK-only distribution (D-089) may affect the production integrity strategy. Nothing is relaxed until the decision is made.

**Q-067 🟡 (before the session-replaced screen) How does the app know that a newer sign-in replaced its session?** UI_SPEC §9 and screen spec §1.9 show "You signed in on another device" when a new sign-in replaces the session (D-076). The consumer API answers every ended session with the same `401 SESSION_REVOKED`; the revoke reason `REPLACED` is stored but not returned. The app therefore cannot tell a replaced session from an expired or revoked one, and P11 authentication shows the generic session-ended state for all of them (state spec §2). Showing the replaced screen needs an owner decision: a documented reason on the error (a contract addition) or keeping the generic message. Nothing is inferred meanwhile (D-092).

**Q-068 🟡 (before release) May a delivered Owned Things item be delivered again to a new phone or after a reinstall?** D-099 delivers each item once: after the receipt is confirmed, the server refuses another content session for it ("This item is already on your device."). A buyer who reinstalls the app, clears its data or changes phone therefore loses the content on that phone (the licence and the certificate remain). Options: allow re-delivery while the server copy exists (with a limit and an audit trail), or keep one delivery. Owner decision needed; nothing is inferred meanwhile.

**Q-069 🟡 (before any server copy can be deleted) Which flow ends a product, so that D-099's retention pass may delete its original?** The pass deletes an original only for a `REMOVED` product, but no seller-retire or staff-removal flow sets that status today. Until such a flow is approved and built, no original is deleted.

### Found at the D-118 decisions

**Q-070 🟡 (before release) May a licence document skip review too?** D-118 removes approval for ORIGINAL products. A LICENSED_RESALE product still waits for SUPER_ADMIN, because PDF §6 and the rights gate say a licence document proves nothing until the backend accepts it. The owner's words were general, so this was kept and is flagged.

### Found at D-131 and D-133 (the customer website with Firebase phone sign-in and passwords)

**C-017 🟡 (before the website is public; legal review still open) Earnings wording.**
- STrading is "a marketplace, not an investment platform".
- **D-136 (owner, 2026-11-15):** the heading "Earn up to ₹10,000/day" is removed. The heading is now "Sell licensed digital products", with the owner's line: "Some sellers may earn up to ₹10,000 in a day through successful sales. Actual earnings depend on demand, completed sales and other factors, and are not guaranteed."
- **Not legally approved:** an Indian legal review is still required before the site is public.

**Q-071 — retired (D-133):** no MSG91.

**Q-072 🟡 (decided by the owner, D-136; residual risk accepted, legal/security review open) The customer recovery design.**
- **Owner decision (2026-11-15):** website password recovery uses a fresh phone code now. Email OTP is a future second factor and is not built.
- Implemented safeguards (`POST /v1/web/auth/password/recover`):
  - a fresh Firebase token (≤ 5 minutes);
  - per-IP limits and 3 recoveries per phone per day;
  - only an existing website password is replaced (app-only accounts get none);
  - an audit record and a Message Box security notice;
  - a 72-hour hold on payment-destination changes.
- **Residual risk (honest):**
  - A phone code proves only who holds the number today; a reassigned number could take over the website password.
  - It is NOT equivalent to multi-factor recovery.
  - The website password only unlocks the download page; the app signs in by phone code anyway (D-044), so this adds no new route into the account.

**Q-073 — retired (D-133):** the app keeps phone-code sign-in, so there is no cutover.

**Q-074 🟡 (website) The username at website registration.**
- D-043 requires a permanent username at sign-up, so the website form asks for one.
- The owner's field list did not name it; the owner may decide otherwise.

**Q-075 🟡 (website; Telegram resolved by D-152, the APK download still open) The Telegram link and the customer APK download.**
- **D-136:** a premium Telegram button with a soft glow, visibly **disabled** until the owner supplies the real link.
- **D-152 (owner, 2026-11-23; link replaced 2026-11-25, D-154):** the button is enabled and opens the owner's link `https://t.me/+ECFGOe8BAiBiY2M1` in a new tab.
- `STRADING_CUSTOMER_APK_DOWNLOAD_URL` stays unset until a signed customer APK exists (D-089).

**Q-076 🟡 (continuity proven by tests; device checks at first app sign-in still a follow-up) One account across the website and the app.**
- **D-136 (owner):** website sign-up, then a separate APK install and app sign-in with the same phone, must reach the **same** account with the same referral, and never create a second one.
- Proven by tests:
  - same public ID and referral;
  - one `FIREBASE_PHONE` identity;
  - the app's verify answers `SIGNED_IN`, never `REGISTRATION_REQUIRED`;
  - no ticket, hence no referral, for an existing phone;
  - concurrent website and app registration create exactly one account.
- Still open: the P8 shared-device and shared-network checks have no device at website registration. Re-evaluating them at the first app sign-in is the follow-up.

**Q-077 🟡 (before the website is used) Firebase web setup for the website** (the owner, in the console; D-133):
- authorise `firsttracker.in` (and the DEV address used for testing) as Firebase Authentication domains;
- register a Web app in the existing project, or confirm the browser API key and auth domain;
- restrict that browser key to the website's HTTP referrers and the Identity Toolkit API.

The values go in `STRADING_PUBLIC_SITE_FIREBASE_API_KEY`, `…_AUTH_DOMAIN` and `…_APP_ID`. They are public identifiers, not secrets.

**Q-078 🟡 (cost) Website codes are Google SMS.**
- Every website code request is a Google SMS: ₹6.67 after the project's first 10 free SMS a day, plus GST.
- They are protected by reCAPTCHA, Google's per-IP limits and the India-only region policy.
- Optional strengthening (owner decision, with a price check): reCAPTCHA SMS defense, and Identity Platform request logging.
