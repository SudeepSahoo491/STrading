# STrading P11 design system: "Verified Clarity" (R1)

**Status: PREVIOUS CANDIDATE / SUPERSEDED BY CURRENT PROPOSAL** (R1, 2026-10-05). Kept unchanged as decision history; the current proposal is [P11_UI_DESIGN_SYSTEM.md](P11_UI_DESIGN_SYSTEM.md) (R2, "Cyprus Clay"). Built on the
recommended Direction 3 ([P11_UI_DECISIONS.md](P11_UI_DECISIONS.md) §2). Items marked
**[C-n]** need the owner decision of that number. This document defines *how things look and
behave*; *what* they say and *which* data they show stays in [UI_SPEC](../UI_SPEC.md) and the PDF,
which always win. The UI never computes money, rewards, capacity, statuses or eligibility.

Contents: 1 Principles · 2 Brand · 3 Colour · 4 Value-concept separation · 5 Typography ·
6 Spacing, layout, shape and elevation · 7 Icons · 8 Illustration · 9 Components · 10 Navigation ·
11 Motion · 12 Accessibility · 13 Responsive and adaptive · 14 Theme · 15 Token reference ·
16 Component inventory · 17 Consistency review

---

## 1. Principles

1. **State before decoration.** Every screen answers "what is happening, and what can I do next?"
   before anything else. Status pills, timelines and the next action get the strongest hierarchy.
2. **Real money is the loudest number.** Only the amount someone actually pays or receives outside
   the app may use the largest amount style. Rewards and capacity are always quieter, always
   labelled, and never styled as a balance (section 4).
3. **One accent, used with intent.** Petrol marks the primary action and the active place. Status
   colours are reserved for status. Nothing is coloured just to be colourful.
4. **Flat and precise.** White surfaces on a light grey background, 1 dp hairlines, a strict
   4 dp rhythm. Elevation only for things that float (sheets, dialogs, snackbars, sticky bars).
5. **Honest waiting.** Verification can take time. Waiting states are calm, specific and
   re-fetched from the server; they never celebrate early (never "Payment Successful" before
   `COMPLETED`, §62).
6. **Never colour alone.** Every state has a text label and an icon or shape as well.
7. **Fast on ordinary phones.** No blur, no gradients behind text, no large shadows, no
   full-screen animations. Skeletons instead of spinners for content.

## 2. Brand direction

**Name treatment.** Always "STrading": capital S and T, then lower-case "rading". The capital pair
is the recognizable unit; it is never written "Strading" or "S-Trading".

**Wordmark direction.** Inter Semibold for "ST" and Inter Medium for "rading", tracking −1 %, with
the "ST" pair set slightly tighter. Petrol on light surfaces, white on petrol. A typographic
wordmark is usable as a placeholder until the brand stage delivers the final mark **[C-5]**.

**Mark concept: the provenance tile.** A rounded square (the "tile", the same superellipse used for
icon containers throughout the app) holding an abstract S made of two offset horizontal bars joined
by a short diagonal. It reads as an S, and as an item moving from one owner to the next: provenance
and licence transfer, the heart of STrading. The upper bar extends into a T crossbar in the full
wordmark. Geometry for the brand stage: a 24-unit grid, bar thickness 4 units, corner radius
6 units, optical centre slightly above the geometric centre, legible at 16 px.
The preview file contains a **concept sketch only, not a logo.** A proper mark needs a separate
brand design stage (optical balance, small-size hinting, adaptive-icon layers, a trademark search)
**[C-5]**.

**Where the identity appears**
| Place | Treatment |
|---|---|
| Launcher icon | Android adaptive icon: petrol background layer, white tile-S foreground; a monochrome layer for themed icons |
| Splash | The Android 12+ system splash: the mark centred on the white surface, no animation beyond the system's; the app's first screen fades in |
| Sign-in | The wordmark above the headline on the phone-entry screen only |
| Navigation | **No logo in the bars.** Space goes to content; the brand is carried by colour and the tile shape |
| Certificates | The licence certificate is a server-generated PDF (D-072). Restyling it is a backend change and is not P11 (decisions §3 E) |
| Secure content | The viewer's top bar shows a small "Protected" chip (lock in a tile). No brand or overlay is drawn on the content itself; watermarking is deferred (D-048) |

**Personality in words:** exact, calm, transparent, respectful. Never hype, never urgency for
its own sake, never celebration of money.

## 3. Colour system

Light theme for V1 **[C-3]**. Every pair below was measured with the WCAG 2.x formula. Text needs
4.5:1 (3:1 at 18 sp and larger, or 14 sp bold and larger); interface boundaries such as input
outlines and focus rings need 3:1.

### 3.1 Brand and action
| Token | Value | Use | Contrast |
|---|---|---|---|
| `color.primary` | `#0E5A66` | Primary buttons, active navigation, links, focus ring, selected controls | 7.86 on white |
| `color.primary.pressed` | `#0A4650` | Pressed primary | white text 10.47 |
| `color.on-primary` | `#FFFFFF` | Text and icons on primary | 7.86 |
| `color.primary-container` | `#D5ECEE` | Tonal buttons, selected chips' fill, the brand tile background | primary text 6.38; on-container 10.65 |
| `color.on-primary-container` | `#06363D` | Text on primary container | 10.65 |
| `color.secondary` | `#3D4A63` | Secondary emphasis, the "limit" concept, transferred licences | 8.91 on white |
| `color.on-secondary` | `#FFFFFF` | Text on secondary | 8.91 |
| `color.secondary-container` | `#E3E7EF` | Secondary tonal fills | secondary text 7.18 |
| `color.on-secondary-container` | `#1E2638` | Text on secondary container | 12.19 |

### 3.2 Neutrals
| Token | Value | Use | Contrast |
|---|---|---|---|
| `color.background` | `#F6F7F8` | Page background | n/a |
| `color.surface` | `#FFFFFF` | Cards, sheets, bars, inputs | n/a |
| `color.surface-sunken` | `#EEF1F3` | Unselected chips, read-only fields, skeleton blocks, disabled fills | tertiary text 4.57 |
| `color.surface-elevated` | `#FFFFFF` + `elevation.2/3` | Sheets, dialogs, menus | n/a |
| `color.border` | `#D9DEE3` | Decorative card and group outlines (never the only cue) | 1.35 (decorative) |
| `color.border-strong` | `#7D8893` | Input outlines, checkbox and radio outlines, the dashed "limit" outline | 3.61 on white, 3.37 on background |
| `color.divider` | `#E6E9EC` | Row separators | decorative |
| `color.text-primary` | `#14191F` | Body text, titles, **all money amounts** | 17.67 on white, 16.47 on background |
| `color.text-secondary` | `#4E5965` | Labels, metadata, helper text, icons | 7.14 on white, 6.66 on background |
| `color.text-tertiary` | `#646E79` | Timestamps, captions | 5.19 on white, 4.84 on background, 4.57 on sunken |
| `color.text-disabled` | `#8A949E` | Disabled text (exempt from contrast rules; always paired with a sunken fill) | 3.08 |
| `color.icon` | `#4E5965` | Default icons | 7.14 |
| `color.scrim` | `#14191F` at 48 % | Behind sheets and dialogs | n/a |

### 3.3 Semantic
| Family | Foreground | Container | On container | Foreground on white |
|---|---|---|---|---|
| `success` | `#1A6E43` | `#DDF2E5` | `#0E3F26` | 6.26 (5.34 on container) |
| `warning` | `#8A5300` | `#FCEFD9` | `#4A2C00` | 6.33 (5.57) |
| `error` | `#B3261E` | `#FBE3E1` | `#5F1410` | 6.54 (5.35) |
| `info` | `#2457B3` | `#E1EAF8` | `#102E63` | 6.80 (5.61) |

### 3.4 Status mapping
Every status is shown as a **status pill**: a container fill, a foreground icon and a text label.
The icon and label carry the meaning; the colour only reinforces it.

| Status | Family | Icon (Material Symbols Rounded) | Notes |
|---|---|---|---|
| Pending (waiting for someone's action) | warning | `schedule` | Order awaiting evidence, refund awaiting seller |
| Verifying | info | `progress_activity` (animated) | Static `hourglass_top` under reduced motion |
| Under review | info | `policy` | A person is reviewing |
| Completed / verified | success | `check_circle` | Never shown before the backend says `COMPLETED` |
| Rejected | error | `cancel` | |
| Expired | neutral (`text-secondary` on `#ECEFF2`) | `hourglass_disabled` | |
| Cancelled | neutral | `block` | |
| Frozen | `status.frozen` `#3C5A80` on `#E3EAF3` (on-container `#1F3350`) | `ac_unit` | Order, settlement or listing on hold |
| Restricted (account) | `status.restricted` `#9A2F4E` on `#F7E1E8` (on-container `#5A1A2D`) | `lock` | Never "banned" or "permanent" |
| Licence active | success | `verified` | |
| Licence revoked | error | `remove_moderator` | |
| Licence transferred | secondary on secondary-container | `swap_horiz` | Resold; a new licence belongs to the buyer |
| Licence suspended | frozen | `pause_circle` | |
| Licence expired | neutral | `event_busy` | |
| Draft | neutral | `edit_note` | Listings and products |
| Awaiting checks | warning | `pending_actions` | `PENDING_CONTROLS` |
| Published | success | `storefront` | |
| Order locked | info | `lock_clock` | Listing held by a buyer |
| Sold | success | `sell` | |
| Removed | error | `delete_forever` | Listing removed by staff |

`frozen` and `restricted` get their own hues because they are not errors: they are reversible
holds, and they must not look like a failure or a warning.

### 3.5 Value-concept colours (see section 4)
| Token | Value | Concept |
|---|---|---|
| `value.money` | `text-primary` `#14191F` (no tint) | Real money: prices, order amounts, amounts to pay, seller settlement, refunds, penalties |
| `value.credit` | `#7B3FA0`, container `#F3E8F8`, on-container `#3E1A54` | Platform credit: Purchase Reward, referral commission, the ₹5 sale reward. 6.86 on white, 5.79 on container |
| `value.limit` | `secondary` `#3D4A63` with a dashed `border-strong` outline and no fill | Remaining selling capacity and the capacity credits (promotional bonus, milestone boxes) |

### 3.6 Secure viewer surface (always dark, regardless of theme)
| Token | Value | Contrast |
|---|---|---|
| `viewer.background` | `#0D1114` | n/a |
| `viewer.surface` | `#1A2026` | n/a |
| `viewer.text` | `#E8ECEF` | 15.96 on background, 13.83 on surface |
| `viewer.text-secondary` | `#9AA4AE` | 7.49 |
| `viewer.accent` | `#7CC4CE` | 9.61 (focus ring, progress) |

A dark surface keeps attention on the content, reduces glare for video and reading, and makes the
protected context visually distinct from the rest of the app.

## 4. Money, reward and capacity: visual separation rules

This is STrading's most important visual rule (CLAUDE.md, §9, §22, §79, D-065, D-072, D-084). Each
concept gets its own **colour family, glyph, size ceiling and label**, so they cannot be confused
even in a screenshot without context.

| Concept | Colour | Glyph | Largest allowed style | Container | Mandatory label |
|---|---|---|---|---|---|
| **Actual payment / money** (price, order amount, amount to pay, remaining amount, refund, penalty) | `value.money` neutral ink | none, or `payments` only next to "Pay" | `type.amount-xl`, **only** on the payment instruction and the remaining-payment panel | none, or plain surface | The context label: "Price", "Pay exactly", "Order amount", "Payable to seller" |
| **Purchase Reward** | `value.credit` | the custom **credit glyph** (a four-point spark inside a tile) | `type.amount-l` (Home's main card); `amount-m` elsewhere | `value.credit` container, or a credit chip | "Purchase Reward", plus "Platform credit, not cash" on Home (UI_SPEC §4); the product-detail disclaimer (UI_SPEC §1) |
| **Referral commission** | `value.credit` | the credit glyph with a link badge | `type.amount-m` | credit chip | "Referral commission (platform credit)" (UI_SPEC §8) |
| **₹5 successful-sale reward** | `value.credit` | the credit glyph | `type.amount-s` | credit chip | the server's history text (D-062) |
| **Remaining selling capacity** | `value.limit` | the custom **ceiling glyph** (an upward arrow under a bar) | `type.amount-m`; `type.title-s` as helper text on the price step | a **dashed** outline, never a filled card | "Maximum price you can set: ₹X" (price step) or "Remaining selling capacity: ₹X" (Balance Record) |
| **Capacity credits** (promotional bonus, milestone boxes) | `value.limit` | the ceiling glyph with a gift or flag badge | `type.amount-m` | dashed outline | "Listing capacity credit: not cash, not withdrawable, not usable at checkout" (UI_SPEC §9) |
| **Seller settlement** | `value.money` | none | `type.amount-m` | plain, with a status pill | the server's settlement or order status |
| **Balance Record events** | `value.money` **neutral** for the signed amount | a category icon in a neutral tile | `type.amount-m` | list row | the server's description; "Remaining selling capacity" line beneath |

**Rules**
1. **Signed amounts are never green or red.** "+₹500.00" and "−₹299.00" are neutral ink with an
   explicit sign. Green would read as profit and red as loss, which is cash framing.
2. **No counting-up animations** for any amount: no tickers, odometers or slot-machine effects.
3. **No celebration** (confetti, coins, sparkles) for rewards, commission or completion.
4. **No wallet, coin, note, bank-card or piggy-bank imagery** anywhere in the app.
5. **Rewards are never presented as a card that looks like a bank card**: no card-number layout,
   no chip graphic, no gradient "balance card".
6. **Capacity never appears on HOME**, never in a hero position, and never as a filled card. Its
   dashed outline means "a boundary", not "stored value" (D-065, D-084).
7. **Capacity is hidden entirely while `remaining_shown = false`**, including its row line; no
   placeholder dash that hints at a hidden balance.
8. **Combined totals keep their components visible.** "Total Reward Earned Today" and "Total Reward"
   always show Purchase Rewards and Confirmed Referral Commission beneath them (C-014, D-072).
9. **Pending rewards** on an unfinished order are shown with the credit glyph *and* a `schedule`
   icon and the word "Pending" (§62); never in the credit colour alone.
10. **Penalties and the amount payable to the seller are never merged into one figure.** The
    outstanding-penalty panel shows "Payable to seller", the separate penalty and the total
    obligation as three labelled rows (D-076 item 4).

## 5. Typography

**Family: Inter** (SIL Open Font License 1.1), bundled in the app, weights 400, 500, 600 and 700
**[C-2]**. Tabular figures (OpenType `tnum`) on every amount, count, countdown and ID. Fallbacks:
Roboto, then the system sans; a Noto Sans Devanagari fallback is reserved for a future Hindi
version **[C-7]**. The licence text appears on the app's open-source licences page. P11 adds a
glyph-coverage test (including ₹, U+20B9).

### 5.1 Scale (sp; line height in parentheses)
| Token | Size / line | Weight | Tracking | Use |
|---|---|---|---|---|
| `type.display` | 32 (40) | 600 | −0.5 % | Sign-in headline, full-screen states (maintenance, session replaced) |
| `type.headline-l` | 28 (36) | 600 | −0.4 % | Rare: success and terminal state titles |
| `type.headline-m` | 24 (32) | 600 | −0.3 % | Product title on detail, wizard step titles |
| `type.title-l` | 20 (28) | 600 | −0.2 % | Tab-root titles, sheet titles |
| `type.title-m` | 17 (24) | 600 | −0.1 % | Sub-page top bars, card titles, section headers |
| `type.title-s` | 15 (20) | 600 | 0 | Row titles, list group headers |
| `type.body-l` | 16 (24) | 400 | 0 | Primary reading text, server messages |
| `type.body-m` | 14 (20) | 400 | +0.1 % | Default body, descriptions |
| `type.body-s` | 13 (18) | 400 | +0.1 % | Secondary lines, disclaimers |
| `type.label-l` | 15 (20) | 600 | +0.1 % | Buttons |
| `type.label-m` | 13 (16) | 500 | +0.2 % | Chips, tabs, pills, navigation labels |
| `type.label-s` | 11 (14) | 600 | +0.4 % | Badges, small counters |
| `type.caption` | 12 (16) | 400 | +0.2 % | Timestamps, field help |
| `type.amount-xl` | 32 (38) | 600, `tnum` | −0.5 % | **Only** the amount to pay (payment instruction, remaining payment) |
| `type.amount-l` | 24 (30) | 600, `tnum` | −0.3 % | Order amount, product price on detail, Home's Total Purchase Rewards |
| `type.amount-m` | 17 (22) | 600, `tnum` | 0 | Card prices, list amounts, stat values |
| `type.amount-s` | 14 (20) | 500, `tnum` | 0 | Secondary amounts, the "Remaining selling capacity" line |
| `type.mono-id` | 14 (20) | 500, `tnum`, `zero` (slashed zero) | +0.5 % | Order IDs, UTR, referral code, account numbers |

### 5.2 Rules
- **Weight hierarchy:** 600 for titles and amounts, 500 for labels, 400 for reading. 700 only for
  the wordmark and the single number of a stat card when a card has no title. Never more than three
  weights on one screen.
- **The ₹ sign** comes inside the server's display string ("₹2,129"). It inherits the amount's
  weight, is never separated from its digits by a line break, and is never re-formatted by the app.
- **Long numbers:** amounts are never truncated or ellipsized. If an amount does not fit, it steps
  down one amount token; if it still does not fit, its label moves above it. Minimum 14 sp.
  Indian digit grouping ("₹1,25,000.00") comes from the server.
- **IDs and codes** use `type.mono-id` and may wrap only at their hyphen.
- **Text never sits on images or gradients.**
- **Sentence case** everywhere, including buttons ("Ask for help", not "ASK FOR HELP"). The PDF's
  upper-case button names (BUY NOW, REPORT) are spec names; the design renders them as "Buy now" and
  "Report" in sentence case **[C-16]**.

## 6. Spacing, layout, shape and elevation

### 6.1 Spacing (4 dp base)
`space.1` 4 · `space.2` 8 · `space.3` 12 · `space.4` 16 · `space.5` 20 · `space.6` 24 ·
`space.8` 32 · `space.10` 40 · `space.12` 48 · `space.16` 64. No other values.

| Rule | Value |
|---|---|
| Page margin | 16 dp (compact width); 24 dp (medium and expanded) |
| Between sections | 24 dp; 32 dp before a new major group |
| Inside a card | 16 dp; 12 dp for dense cards (stat cards, chips groups) |
| Between related items | 8 dp; between label and value 4 dp |
| List rows (minimum height) | 56 dp single line · 72 dp two lines · 88 dp three lines (Balance Record) |
| Row inner padding | 16 dp horizontal, 12 dp vertical |
| Icon to text | 12 dp in rows, 8 dp in buttons and chips |
| Bottom action bar | 16 dp padding, plus the system navigation inset |

### 6.2 Grid and widths
- Compact (< 600 dp): one column, 16 dp margins.
- Medium (600–839 dp): content column up to 640 dp wide, centred; navigation rail.
- Expanded (≥ 840 dp): list and detail side by side for lists that open details (Message Box,
  Customer Care, orders, Owned Things); forms and flows stay in a centred 640 dp column.
- Reading width: body text lines stay under about 70 characters on any screen.

### 6.3 Corner radius
`radius.xs` 4 (badges, progress bars) · `radius.sm` 8 (inputs, small thumbnails, OTP boxes) ·
`radius.md` 12 (buttons, cards, list groups, tiles, snackbars) · `radius.lg` 16 (bottom-sheet top
corners, dialogs) · `radius.full` (status pills, filter chips, avatars' badge).
Buttons are rounded rectangles, not pills: they read as calm and precise, and they separate
actions (rectangles) from states and filters (pills).

### 6.4 Elevation (no coloured shadows, no blur)
| Token | Shadow | Use |
|---|---|---|
| `elevation.0` | none (hairline `color.border` instead) | Cards, rows, inputs |
| `elevation.1` | 0 1 2 at 6 % ink + bottom divider | Top bar after content scrolls under it; sticky bottom action bars |
| `elevation.2` | 0 4 16 at 10 % ink | Bottom sheets, menus |
| `elevation.3` | 0 8 24 at 14 % ink | Dialogs, snackbars |

### 6.5 Dividers
Full-width dividers between list groups; inset dividers (starting at the text, 16 dp plus icon
width) between rows of the same group. No divider between a card and its own title.

## 7. Icons
- **Library:** Material Symbols Rounded, weight 400, grade 0, optical size 24 **[C-4]**. Outlined
  for inactive, filled (FILL 1) for the active navigation destination and for selected states only.
- **Sizes:** 24 dp standard, 20 dp inside chips and dense rows, 16 dp inside pills; touch target
  always 48 dp.
- **Icon tiles:** list icons sit in a 40 dp `radius.md` tile with a `surface-sunken` fill (neutral)
  or the matching semantic container.
- **Custom STrading glyphs** (to draw in the brand stage, on the same 24 dp grid and 2 dp stroke as
  the library): credit (spark in a tile), ceiling (capacity limit), provenance S, licence seal,
  evidence (receipt with a check), UTR (hash in a tile), protected (shield in a tile), transfer,
  restricted (lock in a tile), referral link.
- **Navigation icons:** HOME `home`, BUY `storefront`, SELL `sell`, TEAM `group`, MY
  `account_circle`; Message Box `inbox` (a box, as the PDF calls it, rather than a bell); Customer
  Care `support_agent`.
- **Forbidden icons:** `account_balance_wallet`, `savings`, `paid` coins, bank cards, cash, piggy
  banks, trophies or slot-machine imagery.

## 8. Illustration system: "Tile and line"
Original, minimal spot illustrations, 120 dp (96 dp on small phones), built from the brand tile and
1.5 dp monoline strokes. Two colours only: `color.text-tertiary` for lines and `primary-container`
for one flat fill block; the restricted and error drawings use their semantic container as the
fill instead. No people, no faces, no 3D, no shadows, **no money imagery**.

| State | Motif |
|---|---|
| No products (discovery) | Three outline tiles on a shelf line, the third dashed |
| No purchases | A tile with an outline licence seal |
| No sales / no listings | A tile with an outline tag |
| No referrals | Two tiles joined by a dotted line |
| No messages | An open box shape with a small check above it |
| No history (any record list) | A tile with three ruled lines |
| No tickets | A tile with a speech outline |
| Offline | A tile with a broken signal arc |
| Restricted | A tile with a padlock (restricted container fill) |
| Maintenance | A tile with a wrench crossing a gear outline |
| Error | A tile with a notched corner and an exclamation mark (error container fill) |
| Secure content unavailable | A tile with a shield and a diagonal slash |

Each empty state: illustration, a `title-m` heading, one `body-m` line, and at most one action
(for example "Explore BUY", UI_SPEC §4). Texts come from UI_SPEC where it defines them.

## 9. Components

### 9.1 Shared state rules
| State | Visual rule |
|---|---|
| Default | As specified per component |
| Pressed | An 8 % ink overlay (12 % on primary fills: `primary.pressed`); no scale or bounce |
| Focused (keyboard, switch access) | A 2 dp `color.primary` ring outside a 2 dp white gap, following the shape's radius |
| Disabled | `surface-sunken` fill, `text-disabled` content, no shadow; a reason is shown nearby when the reason matters (for example a restricted account) |
| Loading | The label is replaced by a 20 dp progress indicator of the same colour; width does not change; the control stays disabled |
| Error | `error` outline (2 dp) and an error message below with an `error` icon; the message is announced |
| Selected | Primary-container fill with primary content, or a filled icon; never colour alone (plus a check or an indicator) |
| Success | Used only for confirmed actions (for example "Copied"); a `check` icon for 1.5 seconds, never for payment before `COMPLETED` |

### 9.2 Buttons (48 dp minimum height; 52 dp for a full-width primary)
| Variant | Look | Rule |
|---|---|---|
| Primary | `primary` fill, white `label-l`, `radius.md` | At most one per screen or sheet; the next step |
| Secondary | `surface` fill, 1 dp `border-strong`, `text-primary` label | Alternatives of equal standing ("Continue without referral") |
| Tonal | `primary-container` fill, `on-primary-container` label | Repeated actions in lists ("Buy" on product cards, "Claim") |
| Tertiary / text | No fill, `primary` label, 48 dp touch area | Low-emphasis actions ("Report", "Resend code", "Explain the rule") |
| Destructive | `error` fill, white label; only inside a confirmation dialog | Cancel order, cancel listing, remove destination, revoke session, log out |
| Icon button | 48 dp target, 24 dp icon | Top-bar actions, copy |

### 9.3 Cards and rows
- **Card:** `surface`, 1 dp `border`, `radius.md`, 16 dp padding, `elevation.0`. Tappable cards
  show the pressed overlay and a trailing `chevron_right` when they navigate.
- **List group:** rows inside one card with inset dividers.
- **Row anatomy:** leading 40 dp icon tile or 56 dp thumbnail · title (`title-s`) · up to two
  secondary lines (`body-s`, `caption`) · trailing amount (`amount-m`) and/or status pill and/or
  chevron. Amounts align to the right edge and to each other (tabular figures).
- **Stat card:** dense card, label (`label-m`, secondary) above the value (`amount-m` or a count);
  credit values carry the credit glyph; never a background tint.
- **Reward card** (Home, MY): credit family; `credit` container only on the glyph tile, the card
  itself stays white; label, value, the "Platform credit, not cash" line.
- **Capacity card** (Sell price step, Balance Record context): dashed `border-strong` outline,
  no fill, ceiling glyph, `amount-m` value, mandatory label.
- **Referral card** (TEAM): referral code in `mono-id`, Copy icon button, a secondary "Share link"
  button (disabled with the reason "Share link not available yet" while the server returns no
  link, D-069).

### 9.4 Chips, tabs, pills, badges
- **Filter chip** (price bands, Balance Record categories): 32 dp tall (48 dp touch), `radius.full`,
  unselected `surface-sunken` with `text-secondary`; selected `primary-container` with
  `on-primary-container` text and a leading `check`. Single-select; the row scrolls horizontally.
- **Tabs** (Income/Expense, Level A/B, Bought/Sold/Listed, Message Box sections): text tabs with a
  3 dp `primary` underline under the selected label, `title-s`; selected text `text-primary`,
  others `text-secondary`. Swiping between tabs is supported.
- **Status pill:** 24 dp tall, `radius.full`, container fill, 16 dp icon, `label-m` text.
- **Badge:** unread count on the Message Box icon: `primary` fill, white `label-s`, 16 dp min
  diameter, "99+" cap; a plain 8 dp dot where counts are unknown.

### 9.5 Inputs
- **Text field:** outlined, 56 dp, `radius.sm`, 1 dp `border-strong` (2 dp `primary` when focused,
  2 dp `error` when invalid); label above the field (not floating) in `label-m`; helper or error
  text below in `caption`. Prefixes such as "+91" and "₹" are fixed, non-editable adornments.
- **OTP field:** six 48×56 dp boxes, `radius.sm`, `mono-id` 20 sp digits; one semantic text field
  for accessibility; SMS Retriever / User Consent auto-fill (no `READ_SMS`, §66); paste fills all
  boxes; the resend timer below in `caption`.
- **Selectors:** radio cards for few options with descriptions (product type, rights declaration,
  destination); a bottom-sheet list for longer lists (ticket category, cancel reason). No dropdown
  menus for choices that affect money or rights; a sheet keeps each option readable.
- **Checkbox and radio:** 20 dp, `border-strong` outline, `primary` when checked; the whole row is
  the 48 dp target.
- **Switch:** not needed in P11 (no user-controlled settings are specified); defined for later use
  only.

### 9.6 Dialogs, sheets, snackbars, banners
- **Dialog:** only for confirming destructive or irreversible actions; title (`title-l`), one or two
  sentences, a secondary "Keep" and the destructive action on the right. Tapping the scrim does not
  confirm.
- **Bottom sheet:** for short tasks and choices (Buy confirmation, report, sort, cancel reason,
  step-up OTP, the capacity explanation). `radius.lg` top corners, a drag handle, a title, content,
  a sticky action row. Sheets that collect input expand above the keyboard.
- **Snackbar:** confirmation of a completed local action ("Order ID copied"); one line, 4 seconds,
  optional single action; never for errors that block a task (those stay inline).
- **Banner:** persistent, in-flow message at the top of a screen: offline, restricted account,
  additional evidence requested, maintenance warning. Semantic container fill, icon, text, optional
  action.

### 9.7 Progress and time
- **Stepper (sell wizard):** "Step 3 of 11 · Upload" in `label-m` above a 4 dp linear bar
  (`primary` on `surface-sunken`).
- **Progress:** linear determinate for uploads (percentage announced at 25 % steps); circular
  indeterminate only inside buttons and small status areas; skeletons for content (section 11).
- **Countdown:** `type.amount-m` `mm:ss` with tabular figures, a `lock_clock` icon and a 4 dp bar
  showing the time left; the label "Order locked for you"; from 5 minutes left the strip switches to
  the warning container and adds the text "5 minutes left" (time from the server's
  `lock_expires_at`; the device clock only counts down).

### 9.8 Payment and evidence components
- **Copy field:** label (`label-m`), value (`mono-id` 16 sp, account numbers grouped in fours for
  reading only), a 48 dp copy icon button. On copy: the icon becomes a check for 1.5 seconds, a
  snackbar names what was copied, TalkBack announces it, and Android 13+ marks the clip as
  sensitive (decisions §3 B).
- **Payment amount block:** "Pay exactly" label, `amount-xl` money, copy button, the server note
  ("Pay exactly this amount. Include the order ID in the remark if your app allows.") in a warning
  container directly beneath.
- **QR block:** a white 240 dp tile with the quiet zone, the masked UPI ID below, and the line
  "You can also copy the UPI ID". Because the screen blocks screenshots (`FLAG_SECURE`), the copy
  fields stay the main route when paying from the same phone.
- **Evidence upload card:** empty state (dashed outline, `add_photo_alternate`, "Add payment
  screenshot", type and size hint); selected state (thumbnail, file name, size, Replace and Remove);
  uploading (linear progress); processing (spinner, "Checking file"); accepted (check); rejected
  (error with the reason text). Uses the system photo picker; no camera or storage permission.
- **Timeline item:** a 24 dp node and a 2 dp connector. Upcoming: hollow `border-strong` ring.
  Current: `primary` ring with a filled centre. Done: `primary` filled with a check. Problem:
  warning or error node with its icon. Terminal (rejected, expired, cancelled): the node takes the
  status colour and icon and the connector after it is removed. Each item: title (`title-s`),
  optional time (`caption`), optional detail (`body-s`).
- **Pending panel** (§62): a card titled "Pending until verification" listing product access,
  licence, reward and resale capacity, each with a `schedule` icon and "Pending".

## 10. Navigation system
Structure is locked (decisions §3 A): **HOME · BUY · SELL · TEAM · MY**, the Message Box at the top
right, Customer Care in MY.

- **Bottom navigation bar** (compact): 64 dp plus the system inset, `surface` with a top
  `divider`. Each destination: icon (outlined inactive, filled active) and a one-word label
  (`label-m`). Active: icon and label `primary`, label weight 600, a 16×3 dp `primary` bar above
  the icon. Inactive: `text-secondary`. Re-tapping the active destination scrolls to the top.
  Each tab keeps its own back stack.
- **Navigation rail** (medium and expanded widths): the same five destinations vertically, same
  active treatment (the bar moves to the left edge of the icon).
- **Top app bar, tab roots:** 64 dp; title (`title-l`) on the left (HOME shows the username, UID
  and `•••1234` instead, UI_SPEC §4); the Message Box icon with its badge on the right of **every
  tab** (UI_SPEC §3 proposes all tabs). It gains `elevation.1` when content scrolls under it.
- **Top app bar, sub-pages:** 56 dp; back arrow, title (`title-m`), up to two actions.
- **Full-screen flows** (sign-in, checkout, the sell wizard, adding a destination): a close (×)
  icon instead of back. Closing a flow with unsent input asks for confirmation. Closing never
  cancels an order or a listing: a locked order stays locked and remains reachable from the
  active-order strip **[C-12]**, Purchases and the Message Box; a product or listing draft stays a
  draft on the server (there is no draft deletion endpoint).
- **System back:** goes up one level. On a flow's first step it behaves like close. During an
  upload it asks before leaving.
- **Modal rules:** sheets for short choices; dialogs only for destructive confirmation; full-screen
  routes for multi-step tasks and viewers.
- **Message Box:** opens full screen from any tab; section tabs All · Orders · Reports · Support ·
  Security **[C-8]**.
- **Customer Care:** an extended floating button at the bottom right of MY **[C-9]**.
- **SELL tab:** opens on the Sell hub **[C-11]**.
- **Deep links:** a referral App Link opens the sign-in flow and shows the referral confirmation
  after OTP (D-069); notification targets open their screen inside the right tab's stack.

**Unresolved and therefore listed for approval:** C-8 (Message Box sections), C-9 (Customer Care),
C-10 (milestones entry in TEAM), C-11 (Sell hub), C-12 (active-order strip).

## 11. Motion
Motion explains change; it never decorates.

| Token | Duration | Easing | Use |
|---|---|---|---|
| `motion.fast` | 120 ms | standard `cubic-bezier(0.2, 0, 0, 1)` | Press feedback, chip and tab selection, icon swaps |
| `motion.standard` | 220 ms | standard | Sheets, banners appearing, content fade-in after loading |
| `motion.page` | 300 ms | enter decelerate `(0, 0, 0, 1)`; exit accelerate `(0.3, 0, 1, 1)` | Route transitions (shared-axis horizontal for forward and back; fade-through between tabs) |

**Animate:** route changes, sheet entry and exit, the tab underline, skeleton-to-content fades,
upload progress, the verifying indicator, the timeline node changing to its new state (a 220 ms
cross-fade), pull-to-refresh.

**Never animate:** amounts (no counting up), rewards or commission appearing, status changes as
celebration, confetti or particles, parallax, auto-playing carousels, looping decorative motion,
the countdown digits (they change, they do not flip or slide).

**Skeletons:** blocks in `surface-sunken` matching the final layout; a gentle opacity pulse
(1.2 s cycle). They appear only after 300 ms of waiting, so fast responses never flash.

**Reduced motion:** when the system removes animations (or the animator scale is 0), every
transition becomes an instant change or a 100 ms fade, skeletons stop pulsing, and the verifying
indicator becomes a static icon.

## 12. Accessibility (designed in, not added later)
Target: **WCAG 2.2 level AA** plus Android accessibility guidance.

| Area | Rule |
|---|---|
| Touch targets | 48×48 dp minimum, 8 dp apart |
| Contrast | 4.5:1 text, 3:1 large text and interface boundaries (all tokens verified, section 3) |
| Text scaling | Every screen works at 200 % (Android 14 non-linear scaling): rows stack, amounts move under their labels, bars grow taller, nothing truncates amounts or statuses; navigation labels may truncate only beyond 200 % |
| TalkBack labels | Every icon button has a label ("Copy account number", "Message Box, 3 unread"). Amounts are read from the display string with their meaning: "Purchase Reward, 136 rupees 99 paise, platform credit". Signed rows read "plus" and "minus". IDs are read character by character |
| Grouping | A row is one focusable node with a combined label; its trailing action (copy, chevron) is a separate node |
| Focus order | Top bar, banners, main content top to bottom, the sticky action bar, then navigation |
| Status messages | Order status changes and evidence results use a polite live region; errors that block a task use an assertive one; the countdown announces at 10, 5 and 1 minute, never every second |
| Non-colour cues | Every status has text and an icon; selected chips have a check; errors have an icon and text |
| Forms | Labels are always visible (no placeholder-only fields); errors name the field and the fix; focus moves to the first invalid field on submit |
| Motion | Respects the system's remove-animations setting (section 11) |
| Time limits | The 29-minute order lock is a server rule (D-056) and cannot be extended by the app; the countdown is always visible and announced so users are not surprised |
| Secure screens | `FLAG_SECURE` blocks screenshots only; TalkBack keeps working |
| Viewers | Player controls are labelled; PDF pages announce "Page 3 of 120" |

## 13. Responsive and adaptive
One design that adapts; no separate tablet design.

| Device | Rule |
|---|---|
| Small phones (< 360 dp width) | `amount-xl` steps down to `amount-l`; 96 dp illustrations; stat cards stack in one column; the Buy confirmation sheet becomes full height |
| Normal phones (360–411 dp) | Reference layout |
| Large phones (412–599 dp) | Same layout with more breathing room; 2-column Owned Things grid stays 2 columns |
| Foldables and tablets (≥ 600 dp) | Navigation rail; 640 dp content column; list-detail panes at ≥ 840 dp for the Message Box, Customer Care, orders and Owned Things; Owned Things grid 3–4 columns; panes avoid the hinge |
| Portrait | Reference orientation |
| Landscape | Supported everywhere with single-column reflow **[C-13]**; sticky bottom bars become trailing side panels on expanded widths; video goes full screen |
| Minimum Android version | API 24 (Android 7.0) **[C-6]** |

## 14. Theme recommendation
**Light only for V1 [C-3]**, with every colour referenced through semantic tokens so a dark theme
is a later mapping exercise. Reasons:
- **Payment screens:** account numbers, IFSC codes, UTRs and QR codes read and scan best dark on light.
- **Evidence:** users compare their payment-app screenshots, which are mostly light, against the app.
- **Premium:** a disciplined light theme with hairlines reads as precise and trustworthy; dark
  themes drift towards the "crypto" look the brief rules out.
- **Secure viewer:** always dark anyway (section 3.6), so media and reading get the benefit of a
  dark surface where it matters.
- **Cost:** one theme halves visual QA and golden-test baselines.
- **Battery:** the saving of dark mode on OLED is real but small for an app used in short sessions.

## 15. Token reference
Tokens are listed in their sections above; this is the index for implementation.

| Group | Tokens |
|---|---|
| Colour, action | `color.primary`, `.primary.pressed`, `.on-primary`, `.primary-container`, `.on-primary-container`, `.secondary`, `.on-secondary`, `.secondary-container`, `.on-secondary-container` |
| Colour, neutral | `color.background`, `.surface`, `.surface-sunken`, `.surface-elevated`, `.border`, `.border-strong`, `.divider`, `.text-primary`, `.text-secondary`, `.text-tertiary`, `.text-disabled`, `.icon`, `.scrim`, `.focus` (= primary) |
| Colour, semantic | `success`, `warning`, `error`, `info`: each with `-container` and `-on-container` |
| Colour, status | `status.frozen`, `status.restricted` (each with container and on-container); every other status maps to a semantic family (section 3.4) |
| Colour, value | `value.money`, `value.credit` (+ container, on-container), `value.limit` |
| Colour, viewer | `viewer.background`, `.surface`, `.text`, `.text-secondary`, `.accent` |
| Type | `type.display`, `.headline-l`, `.headline-m`, `.title-l`, `.title-m`, `.title-s`, `.body-l`, `.body-m`, `.body-s`, `.label-l`, `.label-m`, `.label-s`, `.caption`, `.amount-xl`, `.amount-l`, `.amount-m`, `.amount-s`, `.mono-id` |
| Space | `space.1` … `space.16` (4, 8, 12, 16, 20, 24, 32, 40, 48, 64) |
| Radius | `radius.xs` 4, `.sm` 8, `.md` 12, `.lg` 16, `.full` |
| Elevation | `elevation.0` … `elevation.3` |
| Motion | `motion.fast` 120, `.standard` 220, `.page` 300; easings standard, decelerate, accelerate |
| Size | `size.touch` 48, `.icon` 24, `.icon-sm` 20, `.icon-xs` 16, `.icon-tile` 40, `.thumb` 56, `.thumb-card` 88, `.button` 48, `.button-l` 52, `.field` 56, `.chip` 32, `.pill` 24, `.nav` 64, `.topbar-root` 64, `.topbar` 56, `.illustration` 120 |

After approval these tables are copied once into a machine-readable tokens file for P11; this
document stays the reference.

## 16. Reusable component inventory
| Group | Components |
|---|---|
| Structure | AppScaffold, TabRootTopBar, SubPageTopBar, FlowTopBar (close), BottomNavBar, NavRail, StickyActionBar, Section, SectionHeader |
| Actions | PrimaryButton, SecondaryButton, TonalButton, TextButton, DestructiveButton, IconButton, ExtendedFab (Customer Care) |
| Content | Card, ListGroup, ListRow, MediaRowCard (product), ProductTile (type tile when no preview), StatCard, DefinitionList (licence and file info), ReviewItem, ChatBubble, AttachmentChip |
| Value | MoneyAmount, CreditAmount, LimitAmount, SignedAmount, RewardCard, CapacityCard, PendingRewardChip, PenaltyPanel |
| Selection | FilterChip, ChipRow, TextTabs, SegmentedTabs, RadioCard, CheckboxRow, RadioRow, SortSheet |
| Input | TextField, PrefixField (+91, ₹), OtpField, UtrField, MultilineField, StarRatingInput |
| Payment and evidence | CountdownStrip, PaymentAmountBlock, CopyField, QrBlock, EvidenceUploadCard, OrderTimeline, TimelineItem, PendingPanel, NextActionPanel, ActiveOrderStrip |
| Feedback | StatusPill, Badge, Banner, Snackbar, InlineError, Skeleton (row, card, detail), ProgressLinear, ProgressInButton, EmptyState, ErrorState, OfflineState, FullScreenState (maintenance, session replaced, integrity failure) |
| Overlays | BottomSheet, ConfirmDialog, StepUpSheet, ExplanationSheet (capacity rule) |
| Secure content | ViewerScaffold (dark), ProtectedChip, PhotoViewer, PdfViewer, VideoPlayer, AudioPlayer, OpeningSecurelyState, ContentUnavailableState |
| Identity | Wordmark, BrandTile, AvatarTile (first letter of the username in a tile) |
| Progress | WizardStepper, MilestoneBox (progress bar from the server's two counts), BehaviourMeter (10 segments with the 4.0 floor marked) |

## 17. Consistency review (performed)
| Check | Result |
|---|---|
| Typography | One family; 18 tokens; amounts always tabular; no ad-hoc sizes |
| Spacing | Every dimension is a 4 dp multiple from the scale |
| Components | One button shape for actions, one pill shape for states and filters; no exceptions found |
| Icons | One library, one weight; custom glyphs share the grid and stroke |
| Colour | Primary never used for status; status colours never used for decoration; value families never overlap (credit violet is used for nothing else; the limit concept is always dashed) |
| States | Every status in [P11_UI_STATE_SPEC.md](P11_UI_STATE_SPEC.md) has a pill definition here |
| Terminology | "Remaining selling capacity", "Purchase Reward", "platform credit"; "Balance Record" only as the D-084 screen name; no "balance", "quota", "earn" (except the spec's "Total Reward Earned Today") or "wallet" |
| Accessibility | All text pairs ≥ 4.5:1 (lowest: tertiary text on sunken fill, 4.57); input outlines 3.61 |
| Money vs reward vs capacity | Distinct colour, glyph, size ceiling and container for each (section 4) |
| Contradictions found and fixed | A green "success" tone for "evidence submitted" would imply payment success, so evidence submission uses `info`. Green and red signed amounts would imply profit and loss, so signed amounts are neutral. A filled capacity card would read as stored value, so capacity is dashed. A pill-shaped primary button would echo the references, so buttons are rounded rectangles |
| Premium | No gradients, glass, 3D, oversized radii or decorative shadows; the hierarchy carries the design |
| Android usability | 48 dp targets, system back respected, system photo picker, SMS Retriever, edge-to-edge insets |
