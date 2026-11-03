# STrading P11 design system: "Cyprus Clay" (R2.1)

**Status: APPROVED AND FROZEN** (owner approval of 2026-10-05 of Cyprus Clay R2.1, decisions C-1 to C-21) (revision 2.1, final premium colour refinement, 2026-10-05). Markers
such as **[C-n]** below now point to approved decisions (see [P11_UI_DECISIONS.md](P11_UI_DECISIONS.md) §0). Built on Direction 4 in [P11_UI_DECISIONS.md](P11_UI_DECISIONS.md) §2A:
restrained claymorphism on a calm, clean product foundation, using the owner's palette. R2.1
separates the palette into **brand, accent and semantic tiers**: True Pink is a semantic
error/destructive colour only, never a brand colour (owner, 2026-10-05; decisions §2B). The previous candidate, "Verified Clarity"
(R1), is kept unchanged in
[P11_UI_DESIGN_SYSTEM_R1_SUPERSEDED.md](P11_UI_DESIGN_SYSTEM_R1_SUPERSEDED.md) as decision history.

Items marked **[C-n]** need the owner decision of that number. This document defines *how things
look and behave*; *what* they say and *which* data they show stays in [UI_SPEC](../UI_SPEC.md) and
the PDF, which always win. The UI never computes money, rewards, capacity, statuses or eligibility.

Contents: 1 Principles · 2 Brand · 3 Colour · 4 Value-concept separation · 5 Typography ·
6 Clay depth system · 7 Spacing, layout and shape · 8 Icons · 9 Illustration · 10 Components ·
11 Navigation · 12 Motion · 13 Accessibility · 14 Responsive and adaptive · 15 Theme ·
16 Token reference · 17 Component inventory · 18 Visual quality and consistency review ·
19 Changes from R1

---

## 1. Principles

1. **80 % calm product, 20 % tactile clay.** Rows, text, lists and records stay flat and crisp.
   Tactility is reserved for what you press, what is selected, and the few cards that matter.
2. **State before decoration.** Every screen answers "what is happening, and what can I do next?"
   first. Status pills stay flat and crisp so they never look like buttons.
3. **Real money is the loudest number.** Only an amount someone actually pays may use the largest
   amount style. Platform credit (Charcoal Violet) and selling capacity (dashed, untextured) are
   always quieter and always labelled (section 4).
4. **Bright colours are seasoning.** Sand, Cyprus and Dark Gray carry about 95 % of every screen.
   Tiffany, True Pink and Turmeric appear only as small, meaningful accents.
5. **Depth never carries meaning alone.** Every pressed, selected, focused, disabled, error or
   restricted state also changes fill, outline, icon or text.
6. **Honest waiting.** Verification can take time; waiting states are calm and re-fetched from the
   server, and nothing celebrates early (never "Payment Successful" before `COMPLETED`, §62).
7. **Fast on ordinary phones.** Shadows only on a handful of elements per screen; no blur, no
   glass, no large gradients; list rows never carry shadows.

## 2. Brand direction

**Name treatment.** Always "STrading": capital S and T, then lower-case "rading"; never "Strading"
or "S-Trading".

**Wordmark.** Inter Bold "ST" with Inter Medium "rading", tracking −1 %; Cyprus on Sand, Sand on
Cyprus. A typographic wordmark is the placeholder until the brand stage delivers the final mark
**[C-5]**.

**Mark concept: the provenance tile.** A soft clay tile (the same superellipse used for icon tiles)
holding an angular S made of two offset bars joined by a diagonal: an S, and an item moving from
one owner to the next (provenance and licence transfer). In R2 the tile is Sand on Cyprus with a
thin Tiffany edge highlight. The preview shows a **concept sketch, not a logo**; the real mark
needs a separate brand design stage (optical balance, small-size hinting, adaptive-icon layers, a
trademark search) **[C-5]**.

| Place | Treatment |
|---|---|
| Launcher icon | The owner's official icon on a matching cream layer (D-108, superseding the Cyprus layer and tile-S concept) |
| Splash | Sand background with the official logo, native and Flutter at the same size; a subtle one-time shadow rise (D-108) |
| Sign-in | The wordmark above the headline on the phone-entry screen only |
| Navigation | No logo in the bars; the brand is carried by Cyprus, Sand and the tile shape |
| Certificates | The certificate is a server-generated PDF (D-072); restyling it is a backend change and not P11 |
| Secure content | The viewer bar shows a "Protected" chip (shield, Tiffany icon on Dark Gray); nothing is drawn over the content (watermarking deferred, D-048) |

**Personality in words:** calm, warm, exact, crafted. Never hype, never neon, never celebration of
money, never toy-like.

## 3. Colour system

Light theme for V1 **[C-3]**. Every pair below was measured with the WCAG 2.x formula. Text needs
4.5:1 (3:1 at 18 sp or larger, or 14 sp bold or larger); control boundaries, focus rings and
meaningful icons need 3:1.

### 3.1 Palette tiers (owner hex values, used exactly as given)
The tiers decide **where a colour may appear at all**. Only the brand tier carries STrading's
identity; accents have one job each; semantic colours appear only when a state needs them.

**BRAND: the identity (always present)**
| Priority | Name | Hex | Role | Never |
|---|---|---|---|---|
| 1 | Cyprus | `#004741` | Primary brand and primary interaction: primary buttons, the active nav pill, selected controls, links, focus rings, the splash and launcher icon | A warning, error or status colour |
| 2 | Sand | `#F0EDE4` | The warm premium surface family (with Sand Light and Sand Deep, §3.3) | — |
| 3 | Dark Gray | `#171717` | Primary text, **real money**, deep surfaces (badge, snackbar, secure viewer) | — |

**ACCENT: one job each (small, intentional)**
| Priority | Name | Hex | Its only job | Never |
|---|---|---|---|---|
| 4 | Charcoal Violet | `#3C1A47` | Platform credit: Purchase Reward, referral commission, the ₹5 sale reward | Anything that is not platform credit; capacity; money; decoration |
| 5 | Tiffany | `#21F1A8` | A restrained highlight on Cyprus, Dark Gray or Charcoal Violet surfaces (badge numerals, timeline checks, the Customer Care icon, progress tips, the viewer's Protected icon, the splash tile edge) and the verified tint | Text, icons or outlines on light surfaces (1.26:1 on Sand); rewards; large areas |

**SEMANTIC: only when a state calls for it (absent on a healthy screen)**
| Priority | Name | Hex | Meaning | Never |
|---|---|---|---|---|
| 6 | Turmeric | `#FFBE0B` | Warning and pending attention, as a tint container or a small solid marker with Dark Gray text | Text or icons on light surfaces (1.42:1 on Sand); large fills; branding |
| 7 | True Pink | `#FD1843` | **Error, destructive action, serious restriction, critical validation failure, critical security warning.** A semantic colour, **not an STrading brand colour** | Home, primary navigation, primary buttons, main cards, large backgrounds, branding, the splash, normal headings, normal product cards, decoration; small text on light surfaces (3.33:1); white text on it (3.90:1) |
| — | Info (supporting) **[C-18]** | `#2B5C8A` | Verifying, under review, evidence submitted, order locked, offline | Branding, decoration |
| — | Frozen (supporting) **[C-18]** | `#3E5873` | Reversible holds | Branding, decoration |

### 3.2 Accessibility adaptations of semantic colours (derived; the owner hex values above are not changed) **[C-17]**
| Token | Hex | Adapts | Why | Measured |
|---|---|---|---|---|
| `color.error-text` (True Pink Deep) | `#B80D33` | True Pink | Error and destructive text, error and restricted icons inside containers, the destructive button fill | 5.71 on Sand, 6.18 on Sand Light, 5.46 on the error container, 5.11 on Sand Deep; white on it 6.68 |
| `color.warning-text` (Turmeric Deep) | `#7A5200` | Turmeric | Warning text and small icons | 5.91 on Sand, 6.40 on Sand Light |

### 3.3 Surfaces and neutrals (derived from Sand and Dark Gray)
| Token | Hex | Use | Contrast |
|---|---|---|---|
| `color.background` | `#F0EDE4` (Sand) | Page background | — |
| `color.surface` (Sand Light) | `#F8F6F0` | Raised clay surfaces: cards, sheets, bars, the nav bar | — |
| `color.surface-inset` (Sand Deep) | `#E5E1D5` | Inset wells: inputs, OTP boxes, unselected segment tracks, skeletons, disabled fills | tertiary text 4.63 |
| `color.hairline` | `#171717` at 6 % | Card edges, row dividers | decorative |
| `color.border-strong` | `#858072` | Input, checkbox and radio outlines; the dashed capacity boundary | 3.37 on Sand, 3.65 on Sand Light |
| `color.text-primary` | `#171717` (Dark Gray) | Body, titles, **all money amounts** | 15.31 on Sand, 16.59 on Sand Light |
| `color.text-secondary` | `#57534B` | Labels, metadata, default icons | 6.54 on Sand, 7.08 on Sand Light, 5.85 on Sand Deep |
| `color.text-tertiary` | `#67625A` | Timestamps, captions | 5.17 on Sand, 5.60 on Sand Light, 4.63 on Sand Deep |
| `color.text-disabled` | `#A39E92` | Disabled text (exempt; always on Sand Deep with no shadow) | 2.04 |
| `color.scrim` | `#171717` at 48 % | Behind sheets and dialogs | — |

### 3.4 Action tokens (brand tier) and accent tokens
| Token | Hex | Use | Contrast |
|---|---|---|---|
| `color.primary` | `#004741` (Cyprus) | Primary buttons, active nav pill, links, selected controls, focus ring | 9.07 on Sand |
| `color.primary.pressed` | `#00332F` | Pressed primary | Sand on it 11.84 |
| `color.on-primary` | `#F0EDE4` (Sand) | Text and icons on Cyprus | 9.07 |
| `color.primary-container` | `#D3E6E1` | Tonal buttons, selected chip fill | Cyprus on it 8.18 |
| `color.accent` | `#21F1A8` (Tiffany) | Only on Cyprus (7.19), Dark Gray (12.13) or Charcoal Violet (9.93) surfaces | — |
| `color.verified-container` | `#C8F7E5` (Tiffany tint) | Verified and completed pills **[C-19]** | Cyprus on it 9.05 |

### 3.5 Semantic and status families
| Family | Foreground (text/icon) | Container | On container | Notes |
|---|---|---|---|---|
| Verified / success **[C-19]** | Cyprus `#004741` | `#C8F7E5` | Cyprus (9.05) | Check icon; only after the backend reports it |
| Info (supporting) **[C-18]** | `#2B5C8A` (5.98 on Sand) | `#DFE8F1` | `#12324F` (10.63) | Verifying, under review, evidence submitted, order locked |
| Warning / pending | Turmeric Deep `#7A5200` | `#FFF0C2` | `#4D3300` (10.34) | Turmeric `#FFBE0B` as a solid marker with Dark Gray text (10.78) |
| Error / destructive | True Pink Deep `#B80D33` | `#FFE1E7` | `#6E0A20` (9.94) | True Pink `#FD1843` itself only for 2 dp error outlines on Sand or Sand Light (3.33:1) and the thin error indicator bar; inside containers icons use True Pink Deep (5.46:1, versus 3.19:1 for True Pink) |
| Restricted **[C-20]** | True Pink Deep `#B80D33` | `#FFE1E7` | `#6E0A20` | The pill and a small lock only; the restricted screen itself stays Sand, calm, with a Cyprus "Ask for help" action; never "banned" or "permanent" |
| Frozen (supporting) **[C-18]** | `#3E5873` (6.30 on Sand) | `#E1E6EC` | `#1F3247` (10.42) | Reversible holds: orders, settlements, listings, suspended licences |
| Neutral | `#57534B` | `#E4E0D6` | `#57534B` (5.81) | Expired, cancelled, draft, transferred |

### 3.6 Status mapping (flat pills: container, icon and text)
| Status | Family | Icon (Material Symbols Rounded) |
|---|---|---|
| Pending (waiting for someone's action) | warning | `schedule` |
| Verifying | info | `progress_activity` (static `hourglass_top` under reduced motion) |
| Under review | info | `policy` |
| Evidence submitted | info | `fact_check` |
| Order locked | info | `lock_clock` |
| Completed / verified | verified | `check_circle` |
| Rejected / not verified | error | `cancel` |
| Expired | neutral | `hourglass_disabled` |
| Cancelled | neutral | `block` |
| Frozen / on hold | frozen | `ac_unit` |
| Restricted (account) | restricted | `lock` |
| Licence active | verified | `verified` |
| Licence revoked | error | `remove_moderator` |
| Licence transferred | neutral | `swap_horiz` |
| Licence suspended | frozen | `pause_circle` |
| Licence expired | neutral | `event_busy` |
| Draft | neutral | `edit_note` |
| Awaiting checks | warning | `pending_actions` |
| Published | verified | `storefront` |
| Sold | verified | `sell` |
| Removed | error | `delete_forever` |

### 3.7 Value-concept colours
| Token | Value | Concept | Contrast |
|---|---|---|---|
| `value.money` | Dark Gray `#171717`, no tint | Prices, order amounts, amounts to pay, seller settlement, refunds, penalties | 15.31 on Sand |
| `value.credit` | Charcoal Violet `#3C1A47`; container `#ECE3EF` | Purchase Reward, referral commission, the ₹5 sale reward | 12.54 on Sand, 13.58 on Sand Light, 11.74 on its container |
| `value.limit` | Ink `#4A463F` with a dashed `border-strong` boundary, no fill, no shadow | Remaining selling capacity and capacity credits (promotional bonus, milestone boxes) | 8.01 on Sand, 8.68 on Sand Light |

### 3.8 Secure viewer (always dark)
| Token | Hex | Contrast |
|---|---|---|
| `viewer.background` | `#171717` (Dark Gray) | — |
| `viewer.surface` | `#232323` | — |
| `viewer.text` | `#EDEAE2` | 14.91 on background, 13.07 on surface |
| `viewer.text-secondary` | `#A8A397` | 7.13 |
| `viewer.accent` | `#21F1A8` (Tiffany) | 12.13 on background, 10.64 on surface |

### 3.9 Colour-usage hierarchy (design guidance, not pixel counting)
| Tier | Colour | Typical share of a screen | Rule |
|---|---|---|---|
| Brand | Sand family (Sand, Sand Light, Sand Deep) | **≈ 70 %** | The canvas: backgrounds, cards, wells |
| Brand | Dark Gray | **≈ 17 %** | Text, money, icons, deep surfaces |
| Brand | Cyprus | **≈ 8 %** | One primary action, the active nav pill, selected controls, links; the only saturated colour on most screens |
| Accent | Charcoal Violet | **≈ 2 %**, and **0 %** on screens without platform credit | Credit glyphs, credit chips, credit amounts |
| Accent | Tiffany | **≤ 0.5 %** | Never more than a badge, a check, a 3 dp edge or a small icon |
| Semantic | Info, Frozen | **0 %** normally; **≤ 2 %** when a state needs them | Pills, banners |
| Semantic | Turmeric | **0 %** normally; **≤ 1 %** when something is pending or needs attention | Tint containers and a small marker |
| Semantic | True Pink | **0 %** on a healthy screen; **≤ 1 %** when there is an error, a destructive confirmation or a restriction | Outlines, small icons, pills, the destructive button inside a dialog |

On any screen, at most **one** semantic family besides Info should be prominent; if a screen would
show warning and error together, the error wins the emphasis and the warning drops to text.

### 3.10 Where each accent and semantic colour appears (and must not)
| Screen | Cyprus (identity) | Charcoal Violet | Tiffany | Turmeric | True Pink | Info / Frozen |
|---|---|---|---|---|---|---|
| Home | Active nav, links, active-order strip chevron | Total Purchase Rewards card (glyph + amount) | Badge numerals | Active-order strip only when under 5 minutes | **Must not** (no pink on Home; a rejected order shows only as a pill inside its row if listed) | Active-order strip icon |
| Buy discovery | Selected band chip, Sort, nav | Reward chips on cards | Badge numerals | **Must not** | **Must not** | **Must not** |
| Product detail | "Buy now" | Purchase Reward block | **Must not** | **Must not** | **Must not** ("Report" is a Cyprus text button, not pink) | **Must not** |
| Buy confirmation (checkout) | "Lock order", selected route | Pending reward row (with a clock icon) | **Must not** | Clock icon on the pending reward | Outstanding-penalty label only, when present | — |
| Payment instruction | "I have paid", copy icons | **Must not** (no reward here) | Countdown progress tip | The "Pay exactly" note; the countdown under 5 minutes | Only if the order expired or failed | Countdown icon |
| Payment evidence | "Submit evidence" | **Must not** | **Must not** | **Must not** | Field validation errors only | "Checking file" pill |
| Order timeline | Done nodes and connector | Pending panel's reward line | Checks inside done nodes | "Awaiting …" pills | Not verified, rejected evidence, the underpayment panel | Verifying, under review, on hold |
| Sell hub | Primary action, nav | **Must not** | Badge numerals | "Needs your action" tile | **Must not** | — |
| Sell wizard | Primary action, stepper, selected radio card | **Must not** (capacity is never violet) | Stepper tip | The "not sufficient sources" warning on the rights step | Price and validation errors only | Upload processing |
| Team | Nav, selected segment, copy | Commission values | Badge numerals | **Must not** | Only if the referral code is blocked (pill) | — |
| My | Customer Care button, behaviour meter, nav | Rewards panel | Customer Care icon, badge numerals | **Must not** | Log out row text; the restricted state | — |
| Balance Record | Selected segment and chip | Credit row tiles only | **Must not** | **Must not** | **Must not** (expense rows are never pink) | — |
| Owned Things | "Open" | **Must not** | Inside verified pills (tint) | **Must not** | Revoked pill only | Suspended (frozen) pill |
| Secure viewer | **Must not** (Dark Gray chrome) | **Must not** | The Protected icon, progress | **Must not** | **Must not** (unavailable content uses the calm content-unavailable state) | — |
| Message Box | Unread dots, section underline | Reward message tiles | Badge numerals | Pending-action messages | Payment-failed messages only (icon tile) | Verification messages, announcements |
| Customer Care | Send button, the user's bubbles (Cyprus tint) | **Must not** | **Must not** | "Waiting for you" status | Rejected attachments only | Ticket status |
| Restricted account | "Ask for help" | **Must not** | **Must not** | **Must not** | The Restricted pill and the small lock stroke only; never a pink background or pink button | — |
| Offline | "Try again" | **Must not** | **Must not** | **Must not** | **Must not** | Offline banner |
| Maintenance | "Try again" | **Must not** | **Must not** | The illustration tile tint only | **Must not** | — |

Cyprus stays the recognizable identity on every screen (navigation, primary action, selection);
the accents rotate with the content, so screens do not feel repetitive, while each colour keeps
one meaning everywhere.

## 4. Money, reward and capacity: visual separation rules

This remains STrading's most important visual rule (CLAUDE.md, §9, §22, §79, D-065, D-072, D-084).

| Concept | Colour | Glyph | Largest style | Surface treatment | Mandatory label |
|---|---|---|---|---|---|
| **Actual payment / money** | `value.money` Dark Gray | none, or `payments` beside "Pay" | `type.amount-xl`, **only** on the payment instruction and the remaining-payment panel | Clean subtle-clay card; no tint, no gradient, no card-number or chip motif | "Pay exactly", "Price", "Order amount", "Payable to seller" |
| **Purchase Reward** | `value.credit` Charcoal Violet | the custom **credit glyph** (four-point spark in a tile) | `type.amount-l` (Home's main card); `amount-m` elsewhere | Subtle-clay card **at most**, never elevated; violet glyph tile; the card itself stays Sand Light | "Purchase Reward" and "Platform credit, not cash" (UI_SPEC §4); the product-detail disclaimer (UI_SPEC §1) |
| **Referral commission** | `value.credit` | credit glyph with a link badge | `type.amount-m` | Credit chip or stat card | "Referral commission (platform credit)" (UI_SPEC §8) |
| **₹5 successful-sale reward** | `value.credit` | credit glyph | `type.amount-s` | Credit chip | the server's history text (D-062) |
| **Remaining selling capacity** | `value.limit` Ink | the custom **ceiling glyph** | `type.amount-m` | **Dashed boundary, flat, never tactile, never filled** | Exactly "Remaining selling capacity" (Balance Record) or "Maximum price you can set: ₹X" (price step) |
| **Capacity credits** (promotional bonus, milestones) | `value.limit` | ceiling glyph with a gift or flag badge | `type.amount-m` | Dashed boundary, flat | "Listing capacity credit: not cash, not withdrawable, not usable at checkout" (UI_SPEC §9) |
| **Seller settlement** | `value.money` | none | `type.amount-m` | Flat row with a status pill | the server's status |
| **Balance Record events** | `value.money` **neutral** signed amount | a neutral category tile (credit glyph for reward and commission rows) | `type.amount-m` | Flat rows | the server's description; "Remaining selling capacity: ₹…" beneath |

**Rules**
0. **A credit amount is never a bare violet number.** Charcoal Violet and Dark Gray differ by only
   1.22:1 in lightness, so at small sizes hue alone cannot separate credit from money. Every credit
   amount carries the credit glyph, sits in a credit chip, or sits under a "Purchase Reward" /
   "platform credit" label.
1. **Signed amounts are never green or red** ("+₹500.00" and "−₹299.00" in Dark Gray with an
   explicit sign); income and expense are separated by the tab, not by colour.
2. **No counting-up animations**, tickers or odometers for any amount.
3. **No celebration** (confetti, sparkles bursting, coins) for rewards, commission or completion.
4. **No wallet, coin, note, bank-card or piggy-bank imagery**, and no "balance card" composition
   (big number on a gradient card with a chip or card-number motif).
5. **Capacity is never tactile.** Clay depth means "something you can press or hold"; capacity is a
   boundary, so it is always a flat dashed outline. It never appears on HOME and is hidden entirely
   while `remaining_shown = false` (D-065, D-084).
6. **Rewards are never elevated clay** and never the brightest element on a screen; Tiffany is
   never used on a reward.
7. **Combined totals keep their components visible** (C-014, D-072).
8. **Pending rewards** show the credit glyph *and* a `schedule` icon and the word "Pending" (§62).
9. **Penalties and the amount payable to the seller are never merged** (D-076 item 4).
10. **The Balance Record is a record:** a list of dated events with a remaining-capacity line, never
    a header total, never a hero number.

## 5. Typography

**Inter** stays (SIL OFL 1.1, bundled; weights 400, 500, 600, 700) **[C-2]**: it renders crisply
on Sand, includes the ₹ sign (U+20B9) and tabular figures, and its neutral voice balances the
softer clay shapes. No condensed or poster display face (the owner's instruction): STrading is a
product, not a brand carousel. Fallbacks: Roboto, then system sans; a Noto Sans Devanagari
fallback is reserved for Hindi **[C-7]**. P11 adds a glyph-coverage test.

| Token | Size / line (sp) | Weight | Tracking | Use |
|---|---|---|---|---|
| `type.display` | 32 / 40 | 700 | −1.5 % | Splash-to-sign-in headline, full-screen states |
| `type.headline-l` | 28 / 36 | 600 | −1 % | Terminal-state titles |
| `type.headline-m` | 24 / 32 | 600 | −0.8 % | Product title, wizard step titles |
| `type.title-l` | 20 / 28 | 600 | −0.5 % | Tab-root titles, sheet titles |
| `type.title-m` | 17 / 24 | 600 | −0.2 % | Sub-page bars, card titles, section headers |
| `type.title-s` | 15 / 20 | 600 | 0 | Row titles |
| `type.body-l` | 16 / 24 | 400 | 0 | Server messages, reading text |
| `type.body-m` | 14 / 20 | 400 | +0.1 % | Default body |
| `type.body-s` | 13 / 18 | 400 | +0.1 % | Secondary lines, disclaimers |
| `type.label-l` | 15 / 20 | 600 | +0.1 % | Buttons |
| `type.label-m` | 13 / 16 | 500 | +0.2 % | Chips, tabs, pills, nav labels |
| `type.label-s` | 11 / 14 | 600 | +0.4 % | Badges |
| `type.caption` | 12 / 16 | 400 | +0.2 % | Timestamps, help text |
| `type.amount-xl` | 32 / 38 | 700, `tnum` | −1 % | **Only** the amount to pay |
| `type.amount-l` | 24 / 30 | 600, `tnum` | −0.5 % | Order amount, product price, Home's Total Purchase Rewards |
| `type.amount-m` | 17 / 22 | 600, `tnum` | 0 | Card prices, list amounts, stat values |
| `type.amount-s` | 14 / 20 | 500, `tnum` | 0 | Secondary amounts, the capacity line |
| `type.mono-id` | 14 / 20 | 500, `tnum` `zero` | +0.5 % | Order IDs, UTR, referral code, account numbers |

Rules (unchanged from R1): at most three weights per screen; the ₹ sign comes inside the server's
display string and never breaks from its digits; amounts are never truncated (step down one token,
then move the label above; minimum 14 sp); IDs wrap only at hyphens; no text on images or
gradients; sentence case **[C-16]**.

## 6. Clay depth system

### 6.1 Light and material
- **Light source:** directly above, slightly in front. Highlights sit on top edges; shadows fall
  straight down. A vertical light keeps rows aligned and calm, and matches Android's elevation
  model.
- **Material:** a soft, matte, slightly warm surface. Shadows are tinted warm brown
  (`rgb(60 50 30)`), never grey or black, so they blend with Sand instead of looking dirty.
- **Clay recipe:** a fill one step lighter than the surface beneath it, a 1 dp inner highlight on the
  top edge (white at 70–80 %), a 2 dp inner shade on the bottom edge (Dark Gray at 4–6 %), and one
  or two soft outer shadows.

### 6.2 Levels
| Level | Name | Recipe (light from the top) | Used for |
|---|---|---|---|
| L0 | **Flat** | No shadow; Sand or Sand Light fill; a 6 % hairline where an edge is needed | List rows, records, text areas, dividers, top bars, status pills, banners, chat bubbles, timelines, capacity boundaries, the secure viewer chrome |
| L1 | **Subtle clay** | Fill `surface`; inner top highlight 1 dp white 75 %; inner bottom shade 1 dp 4 %; outer shadows `0 2 4` at 5 % and `0 6 14` at 6 % (warm) | Content cards, product cards, stat cards, the reward card, the referral card, secondary buttons, unselected filter chips, copy-field groups, the countdown strip, the bottom navigation bar, small floating icon buttons (back, Message Box) |
| L1-inset | **Inset well** | Fill `surface-inset`; inner top shade `0 2 3` at 6 %; a visible 1 dp `border-strong` outline (3:1) | Text fields, OTP boxes, the UTR field, the evidence-upload well, segment tracks |
| L2 | **Elevated clay** | Inner top highlight 1 dp white 80 % (18 % on Cyprus); inner bottom shade 2 dp 6 % (25 % on Cyprus); outer shadows `0 3 6` at 7 % and `0 12 24` at 10 % (Cyprus-tinted at 25 % for Cyprus fills) | Primary buttons, the active navigation pill, selected chips and segments, the Customer Care floating button, the hero card of a flow (the payment-amount card) |
| L3 | **Overlay** | Not clay: `0 -4 24` at 12 % plus the scrim; sheets keep a 1 dp top highlight | Bottom sheets, dialogs, menus, snackbars |

### 6.3 Interaction states (depth plus a non-shadow cue, always)
| State | Depth change | Non-shadow cue |
|---|---|---|
| Pressed | L2 or L1 → pressed: outer shadows collapse to `0 1 2`, the inner shade moves to the top (`inset 0 2 4`), the element sinks 1 dp | Fill darkens one step (Cyprus → `#00332F`; Sand Light → Sand) |
| Selected | Rises from flat or L1 to L2 | Fill changes (to Cyprus or primary-container), a check or filled icon, label weight 600 |
| Focused | Unchanged | 2 dp Cyprus ring outside a 2 dp Sand gap (9.07:1 against Sand) |
| Disabled | Drops to L0 (no shadow, no highlight) | `surface-inset` fill, `text-disabled` content, and a reason where it matters |
| Loading | Unchanged, interaction off | A 20 dp progress indicator replaces the label; width stays |
| Error | Unchanged | 2 dp True Pink outline, error icon, True Pink Deep message |
| Success (local, e.g. copied) | Unchanged | Check icon for 1.5 s and an announcement; never used for payment before `COMPLETED` |

### 6.4 Depth limits (what keeps it premium, not toy-like)
1. **No clay inside clay**, except a selected control inside a subtle card.
2. **At most one L2 element per region** (usually the primary action) and at most three L2 elements
   per screen (primary action, active nav pill, a floating action).
3. **List rows, records, status pills, text and timelines are never tactile.**
4. Maximum blur 24 dp; maximum outer-shadow opacity 12 %; no coloured glow except the subtle Cyprus
   tint under Cyprus buttons; no "puffy" radii above 28 dp; no 3D objects or extruded icons.
5. **Capacity is never tactile; rewards are never L2.**

### 6.5 Implementation note (for P11, not code)
Flutter has no native inset box shadow. The inner highlight and shade are drawn with a thin
gradient or border overlay on the element (or a small custom painter), not with extra blurred
layers; outer shadows use at most two shadow layers. Decorations are defined once per level and
reused, so performance and maintenance stay predictable.

## 7. Spacing, layout and shape

**Spacing** (4 dp base, unchanged from R1): `space.1` 4 · `space.2` 8 · `space.3` 12 ·
`space.4` 16 · `space.5` 20 · `space.6` 24 · `space.8` 32 · `space.10` 40 · `space.12` 48 ·
`space.16` 64. Page margin 16 dp (compact), 24 dp (medium and wider); section gap 24 dp; card
padding 16 dp (20 dp for hero cards); row heights 56 / 72 / 88 dp; 8 dp between related items.
Clay shadows need room: tactile elements keep at least 12 dp from neighbours so shadows never
overlap.

**Grid and widths:** one column under 600 dp; a 640 dp centred column with a navigation rail at
600–839 dp; list and detail panes at 840 dp and wider.

**Radius** (softer than R1, never blobby):
`radius.xs` 6 (badges, progress) · `radius.sm` 10 (thumbnails, OTP boxes) · `radius.md` 16
(buttons, inputs, list groups, icon tiles, snackbars) · `radius.lg` 22 (cards) · `radius.xl` 28
(sheets, dialogs, hero cards) · `radius.full` (chips, status pills, nav pill, badges, floating
icon buttons). Buttons stay rounded rectangles (16 dp), so actions remain distinct from pill-shaped
states and filters.

**Dividers:** 6 % Dark Gray hairlines; inset between rows of one group.

## 8. Icons
Material Symbols **Rounded**, weight 400, optical size 24 **[C-4]**: the rounded terminals match
the clay radii. Outlined when inactive; filled for the active nav destination and selected states.
Sizes 24 / 20 / 16 dp; touch target always 48 dp. Icons are never extruded or 3D; tactility belongs
to the button around them. List icons sit in a 40 dp `radius.md` tile: flat `surface-inset` for
neutral rows, the semantic container for status rows, `#ECE3EF` for credit rows.
Custom STrading glyphs (brand stage, same grid and 2 dp stroke): credit, ceiling, provenance S,
licence seal, evidence, UTR, protected, transfer, restricted, referral link.
Navigation: HOME `home`, BUY `storefront`, SELL `sell`, TEAM `group`, MY `account_circle`; Message
Box `inbox`; Customer Care `support_agent`.
Forbidden: wallets, coins, cash, bank cards, piggy banks, trophies, slot-machine or neon imagery.

## 9. Illustration: "Soft tile"
Original spot illustrations, 120 dp (96 dp on small phones), built from the brand tile as softly
shaded clay blocks (one L1-style highlight, no outer glow) with 1.5 dp Dark Gray-60 % line details.
Colours: Sand Light blocks, one Cyprus-tint `#D3E6E1` block, and at most one semantic touch where
the state needs it: Sand Deep tiles for offline, restricted and error with a **thin True Pink Deep
stroke** on the lock or exclamation (R2.1: no pink-filled tiles, so restriction and error screens
stay calm), and a `#FFF0C2` tint for maintenance.
No people, no faces, no coins or money, no glossy 3D renders.

| State | Motif |
|---|---|
| No products | Three soft tiles on a shelf, the third outlined and dashed |
| No purchases | A tile with an outline licence seal |
| No sales / listings | A tile with an outline tag |
| No referrals | Two tiles joined by a dotted line |
| No messages | An open box with a small check above it |
| No history | A tile with three ruled lines |
| No tickets | A tile with a speech outline |
| Offline | A tile with a broken signal arc |
| Restricted | A Sand Deep tile with a padlock in a True Pink Deep stroke |
| Maintenance | A tile with a wrench over a gear outline (turmeric tint) |
| Error | A notched Sand Deep tile with an exclamation mark in a True Pink Deep stroke |
| Secure content unavailable | A tile with a shield and a slash |

## 10. Components
Every component follows the state table in §6.3. "Level" refers to §6.2.

### 10.1 Buttons (48 dp minimum; 52 dp full-width primary)
| Variant | Level | Look |
|---|---|---|
| Primary | L2 | Cyprus fill, Sand `label-l`, 16 dp radius, Cyprus-tinted shadow. One per screen or sheet |
| Secondary | L1 | Sand Light fill, Dark Gray label, a 1 dp `border-strong` outline (3:1) |
| Tonal | L1 | `primary-container` fill, Cyprus label (repeated actions: "Buy" on cards, "Claim") |
| Tertiary / text | L0 | No fill, Cyprus label, 48 dp target |
| Destructive | L2 | True Pink Deep `#B80D33` fill, white label (6.68:1); only inside a confirmation |
| Floating icon button | L1 | 40 dp circle (48 dp target), Sand Light: back, close, Message Box |
| Extended floating button | L2 | Cyprus, Sand label, Tiffany icon (7.19:1): Customer Care **[C-9]** |

### 10.2 Cards, rows and data
- **Card:** L1, `radius.lg`, 16 dp padding. Navigating cards add a chevron.
- **List group:** an L1 card holding flat rows with inset hairlines.
- **Row:** L0; 40 dp tile or 56 dp thumbnail, `title-s`, up to two secondary lines, trailing amount
  (`amount-m`, right-aligned, tabular), status pill or chevron.
- **Stat card:** L1, dense 12 dp padding, `label-m` label above an `amount-m` value; credit values
  carry the credit glyph.
- **Reward card:** L1 only; Charcoal Violet glyph tile and amount; "Platform credit, not cash".
- **Referral card:** L1; code in `mono-id` inside an inset well with a Copy icon button; secondary
  "Share link" (disabled with "Share link not available yet" while `share_link` is null, D-069).
- **Capacity indicator:** L0 dashed `border-strong` boundary, ceiling glyph, `value.limit` ink,
  mandatory label. Never a card, never tactile.

### 10.3 Chips, tabs, pills, badges
- **Filter chip:** 36 dp (48 dp target), pill. Unselected L1 subtle (Sand Light, Dark Gray-60 %
  label). Selected **L2**, Cyprus fill, Sand label, leading check.
- **Segmented tabs** (Income/Expense, Bought/Sold/Listed, Level A/B): an inset track (L1-inset);
  the selected segment rises as an L2 Sand Light pill with a Dark Gray 600 label; unselected labels
  `text-secondary`.
- **Section tabs** (Message Box): text tabs with a 3 dp Cyprus underline (flat; there are five).
- **Status pill:** L0 flat, 24 dp, pill, container + 16 dp icon + `label-m`.
- **Badge:** Dark Gray fill with **Tiffany numerals** (12.13:1), 18 dp minimum, "99+" cap. Visible on
  Sand (15.31:1).

### 10.4 Inputs
- **Text field:** L1-inset, 56 dp, `radius.md`, 1 dp `border-strong`; focus adds the 2 dp Cyprus
  ring; error uses a 2 dp True Pink outline and a True Pink Deep message with an icon. Label above
  the field; fixed prefixes ("+91", "₹").
- **OTP:** six 48×56 dp inset boxes (`radius.sm`), `mono-id` 20 sp digits; the active box shows the
  focus ring; one semantic field for TalkBack; SMS Retriever / User Consent auto-fill.
- **Selectors:** radio cards (L1; the selected card rises to L2 with a Cyprus outline and a check);
  long lists in bottom sheets; no dropdowns for money or rights choices.
- **Checkbox / radio:** 22 dp, `border-strong` outline, Cyprus fill and Sand check when on; the row is
  the 48 dp target.

### 10.5 Overlays and messages
- **Dialog:** L3, `radius.xl`, title, one or two sentences, secondary "Keep" and the destructive
  action. The scrim never confirms.
- **Bottom sheet:** L3, `radius.xl` top corners, handle, sticky action row.
- **Snackbar:** L3, Dark Gray fill, Sand text, optional Tiffany action label (12.13:1).
- **Banner:** L0, semantic container, icon, text, optional text button.

### 10.6 Progress and time
- **Stepper:** "Step 3 of 11 · Upload" above an inset 6 dp track with a Cyprus fill and a 2 dp
  Tiffany leading cap.
- **Countdown strip:** L1, `lock_clock` icon, "Order locked for you", `amount-m` `mm:ss` (tabular),
  an inset progress track; from 5 minutes left: Turmeric tint container, a solid Turmeric "5 min"
  marker with Dark Gray text, and the words "5 minutes left".
- **Progress:** linear for uploads (announced at 25 % steps); skeletons for content.

### 10.7 Payment and evidence
- **Payment amount card:** the flow's hero, L2 Sand Light, `radius.xl`: "Pay exactly", `amount-xl`
  Dark Gray, a copy button, the server note in a warning banner beneath. Clean, no tint, no card
  motif.
- **Copy field:** flat row inside an L1 group; label, `mono-id` value, a 48 dp copy icon button. On
  copy: Cyprus check for 1.5 s, a snackbar naming the field, an announcement, and the Android 13+
  sensitive-clip flag.
- **QR block:** a pure white tile (needed for scanning) inside an L1 card, the masked UPI ID beneath,
  and "You can also copy the UPI ID" (screenshots are blocked by `FLAG_SECURE`).
- **Evidence upload card:** empty = an inset well with a Cyprus `add_photo_alternate` icon and the type
  and size hint (**not dashed**: dashed is reserved for capacity); selected = an L1 card with a
  thumbnail, name, size, Replace and Remove; uploading = progress; processing = spinner "Checking
  file"; accepted = verified pill; rejected = error pill and the reason.
- **Timeline item:** flat; 24 dp node and 2 dp connector. Upcoming: hollow `border-strong` ring.
  Current: a Cyprus ring with a Cyprus centre. Done: a Cyprus disc with a **Tiffany check** (7.19:1)
  and a Cyprus connector. Problem: a warning or error node with its icon. Terminal: the status colour
  and icon, connector removed.
- **Pending panel:** an L1 card "Pending until verification" with four rows, each with a Turmeric
  Deep `schedule` icon and "Pending".

## 11. Navigation
Structure unchanged (decisions §3 A): HOME · BUY · SELL · TEAM · MY; Message Box top right;
Customer Care in MY.

- **Bottom navigation:** an L1 Sand Light bar (its soft shadow cast upward), 72 dp plus the system
  inset. Each destination: icon and a one-word label. **Active:** an L2 Cyprus pill (56×32 dp)
  behind a filled Sand icon, the label in Cyprus weight 600. **Inactive:** outlined icon and label in
  `text-secondary`. Re-tapping scrolls to top; each tab keeps its own back stack.
- **Navigation rail** at 600 dp and wider: same destinations and active pill, vertical.
- **Top bars:** flat Sand (L0); a 6 % hairline appears when content scrolls beneath. Tab roots
  (64 dp): title (`title-l`) or HOME's identity block on the left; the Message Box as an L1 floating
  icon button with the Dark Gray / Tiffany badge on the right of every tab. Sub-pages (56 dp): an L1
  floating back button, then the title (`title-m`).
- **Full-screen flows:** an L1 floating close button; closing never cancels an order or a listing.
- **Customer Care:** the L2 Cyprus extended floating button on MY **[C-9]**, collapsing to a circle
  on scroll.
- **Modal rules, deep links, back behaviour and the open navigation decisions (C-8 to C-12):**
  unchanged from R1.

## 12. Motion
Tactile, quick and quiet. No springs that overshoot (toy-like), no bounce.

| Token | Duration | Easing | Use |
|---|---|---|---|
| `motion.press` | 90 ms in, 160 ms out | standard `(0.2, 0, 0, 1)` | Press depth (sink 1 dp, shadow collapse) and release |
| `motion.fast` | 120 ms | standard | Chip and segment selection (rise to L2), icon swaps |
| `motion.standard` | 220 ms | standard | Sheets, banners, content fade-in |
| `motion.page` | 300 ms | enter decelerate `(0, 0, 0, 1)`; exit accelerate `(0.3, 0, 1, 1)` | Route transitions (shared-axis forward and back; fade-through between tabs) |

**Animate:** press depth, selection rise, route changes, sheets, the segment pill sliding, skeleton
fades, upload progress, the verifying indicator, a timeline node changing state (220 ms cross-fade).
**Never animate:** amounts, rewards or commission appearing, celebrations, parallax, looping
decoration, floating or wobbling elements, countdown digits.
**Skeletons:** inset-well blocks matching the layout, a gentle 1.2 s opacity pulse, shown after
300 ms only.
**Reduced motion:** press and selection change fill instantly (depth may still change, without
animation); transitions become instant or a 100 ms fade; skeletons stop pulsing.

## 13. Accessibility
Target WCAG 2.2 AA plus Android guidance (unchanged from R1), with R2 specifics:
- **Contrast:** every text pair in §3 is 4.5:1 or better; control outlines 3.37–3.65:1; focus ring
  9.07:1; Tiffany, True Pink and Turmeric are never used where they fail (§3.1, §3.2).
- **Depth is never the only cue** (§6.3); every state also changes fill, outline, icon or text.
- **Touch targets** 48×48 dp; tactile elements keep 12 dp clearance.
- **Text scaling to 200 %:** rows stack, amounts move under labels, the nav bar grows; clay shadows
  scale with the element and never clip text.
- **TalkBack:** labelled icon buttons ("Message Box, 3 unread"); amounts read with their meaning
  ("Purchase Reward, 136 rupees 99 paise, platform credit"); signed rows read "plus" and "minus";
  IDs read character by character; rows are single focus nodes with separate trailing actions.
- **Live regions:** order status changes polite, blocking errors assertive, the countdown at 10, 5
  and 1 minute.
- **Reduced motion and time limits:** as R1 (the 29-minute lock is a server rule, D-056, always
  visible and announced).
- **Secure screens:** `FLAG_SECURE` blocks screenshots only; TalkBack keeps working.

## 14. Responsive and adaptive
Unchanged from R1: one adaptive design; small phones step `amount-xl` down and use 96 dp
illustrations; navigation rail and a 640 dp column at 600 dp and wider; list-detail panes at
840 dp and wider; portrait and landscape **[C-13]**; minimum Android API 24 **[C-6]**. On small or
low-end devices, L1 outer shadows drop to one layer automatically (a performance rule, not a
visual change).

## 15. Theme
**Light only for V1 [C-3]**, unchanged: Sand reads warm and premium; payment details, QR codes and
evidence read best dark-on-light; one theme halves visual QA. Every colour is a semantic token, so a
future dark theme maps Sand → Dark Gray surfaces without redesign. The secure viewer is always dark
(Dark Gray `#171717`). No dark theme is introduced for fashion.

## 16. Token reference
| Group | Tokens |
|---|---|
| Brand tier | `brand.cyprus`, `brand.sand`, `brand.dark-gray` |
| Accent tier | `accent.charcoal-violet`, `accent.tiffany` |
| Semantic tier | `semantic.turmeric`, `semantic.true-pink`, `semantic.info`, `semantic.frozen`; accessible variants `color.error-text` `#B80D33`, `color.warning-text` `#7A5200` |
| Surfaces | `color.background`, `.surface`, `.surface-inset`, `.hairline`, `.border-strong`, `.scrim` |
| Text | `color.text-primary`, `.text-secondary`, `.text-tertiary`, `.text-disabled` |
| Action | `color.primary`, `.primary.pressed`, `.on-primary`, `.primary-container`, `.accent`, `.verified-container` |
| Semantic | `verified`, `info`, `warning`, `error`, `restricted`, `frozen`, `neutral`: each with foreground, container and on-container |
| Value | `value.money`, `value.credit` (+ container), `value.limit` |
| Viewer | `viewer.background`, `.surface`, `.text`, `.text-secondary`, `.accent` |
| Type | as §5 (18 tokens) |
| Space | `space.1` … `space.16` |
| Radius | `radius.xs` 6, `.sm` 10, `.md` 16, `.lg` 22, `.xl` 28, `.full` |
| Depth | `clay.flat`, `clay.subtle`, `clay.inset`, `clay.elevated`, `clay.overlay`, `clay.pressed` |
| Motion | `motion.press`, `.fast`, `.standard`, `.page`; easings standard, decelerate, accelerate |
| Size | `size.touch` 48, `.icon` 24/20/16, `.icon-tile` 40, `.thumb` 56, `.thumb-card` 88, `.button` 48, `.button-l` 52, `.field` 56, `.chip` 36, `.pill` 24, `.nav` 72, `.nav-pill` 56×32, `.topbar-root` 64, `.topbar` 56, `.fab-icon` 40, `.illustration` 120 |

After approval these tables are copied once into a machine-readable tokens file for P11.

## 17. Component inventory
Unchanged from R1 in scope (structure, actions, content, value, selection, input, payment and
evidence, feedback, overlays, secure content, identity, progress), with R2 additions:
`ClaySurface` (levels L0–L3), `FloatingIconButton`, `SegmentedTabs` with a rising pill,
`DarkBadge`, `InsetWell`. Full list: AppScaffold, TabRootTopBar, SubPageTopBar, FlowTopBar,
BottomNavBar, NavRail, StickyActionBar, Section; PrimaryButton, SecondaryButton, TonalButton,
TextButton, DestructiveButton, FloatingIconButton, ExtendedFab; Card, ListGroup, ListRow,
MediaRowCard, ProductTile, StatCard, DefinitionList, ReviewItem, ChatBubble, AttachmentChip;
MoneyAmount, CreditAmount, LimitAmount, SignedAmount, RewardCard, CapacityIndicator,
PendingRewardChip, PenaltyPanel; FilterChip, ChipRow, SegmentedTabs, TextTabs, RadioCard,
CheckboxRow, RadioRow, SortSheet; TextField, PrefixField, OtpField, UtrField, MultilineField,
StarRatingInput, InsetWell; CountdownStrip, PaymentAmountCard, CopyField, QrBlock,
EvidenceUploadCard, OrderTimeline, TimelineItem, PendingPanel, NextActionPanel, ActiveOrderStrip;
StatusPill, DarkBadge, Banner, Snackbar, InlineError, Skeleton, ProgressLinear, ProgressInButton,
EmptyState, ErrorState, OfflineState, FullScreenState; BottomSheet, ConfirmDialog, StepUpSheet,
ExplanationSheet; ViewerScaffold, ProtectedChip, PhotoViewer, PdfViewer, VideoPlayer, AudioPlayer,
OpeningSecurelyState, ContentUnavailableState; Wordmark, BrandTile, AvatarTile; WizardStepper,
MilestoneBox, BehaviourMeter; ClaySurface.

## 18. Visual quality and consistency review (performed on the R2 preview)
| Question | Finding |
|---|---|
| Expensive and intentional? | Yes: warm Sand, deep Cyprus, restrained depth on few elements, generous spacing |
| Avoids generic Material look? | Yes: warm palette, clay depth levels, Cyprus nav pill, dark badge with Tiffany numerals, soft-tile illustrations |
| Avoids crypto look? | Yes: no neon fields, no gradients behind text, Tiffany limited to tiny accents, no dark default theme |
| Avoids children's app? | Yes: depth limits, no bounce, radii ≤ 28 dp, no 3D objects or characters |
| Avoids social-media styling? | Yes: no avatars-first feeds, no reactions, no stories; record and status layouts |
| Cards, shadows, radii consistent? | One recipe per level; cards 22 dp, buttons and inputs 16 dp, sheets 28 dp, pills full |
| Icons and type consistent? | One icon family (Rounded); one type family; amounts always tabular |
| States consistent? | Every state pairs depth with fill, icon or text (§6.3) |
| Payment trustworthy? | Clean amount card, crisp copy fields, info (not success) for submitted evidence |
| Security serious? | Dark Gray viewer with a Tiffany "Protected" chip; restrained, no decoration |
| Restrictions clear but not frightening? | Pale pink container, lock, calm wording, "Ask for help" as the primary action |
| Reward not cash? | Charcoal Violet, credit glyph, "platform credit" label, never elevated, never largest |
| Capacity not cash? | Flat dashed boundary, ceiling glyph, exact label, never on HOME |
| Balance Record a record? | Flat dated rows, neutral signed amounts, no header total |
| Readable, targets, scaling? | All pairs AA; 48 dp targets; 200 % scaling rules |
| R2.1 premium colour review | True Pink reclassified as semantic only and limited to outlines, small icons, pills and the destructive dialog button; restricted and error illustrations moved to Sand Deep with a thin True Pink Deep stroke; icons inside error containers use True Pink Deep (5.46:1); Charcoal Violet amounts always carry the credit glyph or chip, because violet and Dark Gray differ by only 1.22:1 in lightness |
| Contradictions found and fixed | Dashed evidence wells would echo capacity: evidence wells are now inset, dashed is capacity-only. A Tiffany badge on Sand would fail 3:1: the badge is Dark Gray with Tiffany numerals. True Pink text fails AA: True Pink Deep for text. Turmeric text fails: Turmeric Deep. A tactile reward card would look like a balance card: rewards are capped at L1. |

## 19. Changes from R1 ("Verified Clarity")
| Area | R1 | R2 |
|---|---|---|
| Surface language | Flat, hairline, no decorative shadow | Restrained claymorphism with three depth levels and strict limits |
| Primary | Petrol `#0E5A66` | Cyprus `#004741` |
| Background | Cool graphite `#F6F7F8`, white cards | Sand `#F0EDE4`, Sand Light cards, Sand Deep wells |
| Text | `#14191F` | Dark Gray `#171717` |
| Platform credit | Orchid `#7B3FA0` | Charcoal Violet `#3C1A47` |
| Error | `#B3261E` | True Pink `#FD1843` (accents) with True Pink Deep `#B80D33` (text) |
| Warning | `#8A5300` | Turmeric `#FFBE0B` (fills) with Turmeric Deep `#7A5200` (text) |
| Success | Green `#1A6E43` | Cyprus on a Tiffany tint |
| Restricted | Berry `#9A2F4E` | True Pink family (owner-directed) |
| Micro-accent | None | Tiffany `#21F1A8`, dark surfaces only |
| Radii | 4/8/12/16 | 6/10/16/22/28 |
| Nav active state | 3 dp indicator bar | Elevated Cyprus pill |
| Badge | Petrol with white digits | Dark Gray with Tiffany numerals |
| Evidence upload empty state | Dashed | Inset well (dashed is capacity-only) |
| Viewer | `#0D1114` | Dark Gray `#171717` with Tiffany accent |
| Palette structure (R2.1) | One flat list | Brand (Cyprus, Sand, Dark Gray) · Accent (Charcoal Violet, Tiffany) · Semantic (Turmeric, True Pink, Info, Frozen and the two accessible variants) |
| True Pink (R2.1) | Listed among the brand references | Semantic only; never brand, splash, Home, navigation, primary buttons, main cards or large areas |
| Restricted and error illustrations (R2.1) | Pink-tinted tiles | Sand Deep tiles with a thin True Pink Deep stroke |
| Unchanged | Inter; light V1; value-separation rules; state system; screen coverage; accessibility targets; adaptive rules; navigation structure | |
