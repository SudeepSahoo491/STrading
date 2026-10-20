# P11 UI design decisions: directions, recommendation and approval gate

**Status: APPROVED AND FROZEN** (owner approval of 2026-10-05 of Cyprus Clay R2.1, decisions C-1 to C-21). The approved P11
visual direction is **"Cyprus Clay" (R2 as refined by R2.1)**. Changes to anything frozen here need a
new owner decision. `STrading.pdf`, [UI_SPEC](../UI_SPEC.md) and [DECISIONS](../DECISIONS.md) still
win on behaviour, wording and data; this file is the record of the design rationale and of the
approved visual decisions (§0).

Companion documents:
- [P11_UI_DESIGN_SYSTEM.md](P11_UI_DESIGN_SYSTEM.md): tokens, components, motion, accessibility.
- [P11_UI_SCREEN_SPEC.md](P11_UI_SCREEN_SPEC.md): every P11 screen.
- [P11_UI_STATE_SPEC.md](P11_UI_STATE_SPEC.md): every state and its backend mapping.
- [P11_UI_PREVIEW.html](P11_UI_PREVIEW.html): a local visual board (open it in a browser; it is not published anywhere).
- R1 history (unchanged, superseded): [P11_UI_DESIGN_SYSTEM_R1_SUPERSEDED.md](P11_UI_DESIGN_SYSTEM_R1_SUPERSEDED.md) and [P11_UI_PREVIEW_R1_SUPERSEDED.html](P11_UI_PREVIEW_R1_SUPERSEDED.html).

## Revision history
| Revision | Direction | Status |
|---|---|---|
| R1 (2026-10-05) | **"Verified Clarity"**: petrol, slate and cool graphite; flat hairline surfaces; Inter; light V1 (section 2) | **PREVIOUS CANDIDATE / SUPERSEDED BY CURRENT PROPOSAL.** Its reasoning is kept below as the decision history; its value-separation rules, state system, screen coverage and accessibility targets carry over. |
| R2 (2026-10-05) | **"Cyprus Clay"**: restrained claymorphism on a calm product foundation, built on the owner's reference colours (Cyprus, Sand, Dark Gray, Tiffany, Charcoal Violet, True Pink, Turmeric) (section 2A) | Refined by R2.1 (its structure, depth system and screens stand) |
| R2.1 (2026-10-05) | **Final premium colour refinement** of R2: the palette is split into **brand** (Cyprus, Sand, Dark Gray), **accent** (Charcoal Violet, Tiffany) and **semantic** (Turmeric, True Pink, Info, Frozen and the accessible variants) tiers; **True Pink is a semantic error/destructive colour only, never an STrading brand colour** (owner instruction); explicit usage hierarchy and per-screen accent map (section 2B) | **APPROVED AND FROZEN** (owner, 2026-10-05): the approved P11 visual direction, together with R2 |

R2 follows the owner's design-revision instruction of 2026-10-05: claymorphism or neumorphism
(owner preference: restrained claymorphism, about 80 % clean product design and 20 % tactile), the
named palette, Inter, light V1. The owner's new colour-reference images were **not found in the
workspace** (`docs/reference/little_ui_example/` still holds only the original 11 files), so the
palette is built from the hex values given in the instruction; nothing from those images was copied.

---

## 0. Owner approval (2026-10-05): APPROVED AND FROZEN
The owner approved and froze **Cyprus Clay (R2 + R2.1)** with these decisions:

| # | Approved decision |
|---|---|
| C-1 | Visual direction: **Cyprus Clay**, restrained claymorphism (about 80 % premium clean product design, 20 % tactile depth) |
| C-2 | **Inter**, a single bundled family; tabular figures for financial values |
| C-3 | **Light theme for V1**; dark-ready semantic tokens; dedicated dark secure viewers |
| C-4 | **Material Symbols Rounded** plus a limited set of custom STrading glyphs |
| C-5 | A **separate brand-mark and launcher-icon design stage** (the preview's mark is a concept sketch only) |
| C-6 | **Minimum Android API 24**, subject to the technical and security rationale (platform certificate pinning) |
| C-7 | **English for V1**, localization-ready |
| C-8 | ***Amended for V1 by the owner (2026-10-20, D-102): one chronological Message Box list, no section tabs and no section filter; direct Customer Care ticket replies stay in the ticket with a red dot on Customer Care.*** Originally: the 12 notification categories mapped to the 5 Message Box sections (Orders ← ORDER, PAYMENT, REFUND; Reports ← REPORT; Support ← SUPPORT, BEHAVIOUR; Security ← SECURITY, ACCOUNT; All ← every category), **with backend filtering** (the filter itself is a contract addition still to be specified, §3 D) |
| C-9 | An **extended floating Customer Care action** in MY |
| C-10 | Referral milestones live in **MY**, with a **link card in TEAM** |
| C-11 | The **Sell hub** is the SELL landing screen |
| C-12 | An **active-order strip** on HOME and BUY whenever the user's action is required |
| C-13 | **Portrait and landscape** support |
| C-14 | IST date format **`4 Oct 2026, 12:59:50 pm`** (seconds where UI_SPEC asks for them) |
| C-15 | All new UI copy is reviewed as **one consolidated copy list at the start of P11** |
| C-16 | **Sentence-case** button labels |
| C-17 | **True Pink Deep `#B80D33`** and **Turmeric Deep `#7A5200`** as the accessible text and icon variants |
| C-18 | **Info `#2B5C8A`** and **Frozen `#3E5873`** as supporting semantic colours |
| C-19 | **Cyprus text on the Tiffany tint `#C8F7E5`** for completed and verified states |
| C-20 | **Restricted stays in the True Pink family, visually subdued** (pill and small lock stroke only) |
| C-21 | **Charcoal Violet** for platform credit; every credit amount carries a credit glyph, a credit chip, or an explicit "Purchase Reward" / "platform credit" label |

**Frozen visual system** (details in [P11_UI_DESIGN_SYSTEM.md](P11_UI_DESIGN_SYSTEM.md)):
- **Brand:** Cyprus `#004741`, Sand `#F0EDE4`, Sand Light `#F8F6F0`, Sand Deep `#E5E1D5`, Dark Gray `#171717`.
- **Accent:** Charcoal Violet `#3C1A47`, credit tint `#ECE3EF`, Tiffany `#21F1A8`, verified tint `#C8F7E5`.
- **Semantic:** Turmeric `#FFBE0B`, Turmeric Deep `#7A5200`, True Pink `#FD1843`, True Pink Deep `#B80D33`, True Pink tint `#FFE1E7`, Info `#2B5C8A`, Frozen `#3E5873`.
- **True Pink is not a brand colour:** errors, destructive actions, failed verification, invalid evidence, serious restriction and critical failures only; never primary navigation, primary buttons, normal cards, the splash, normal headings, brand identity, large backgrounds or healthy-state decoration. Tiffany and Turmeric are never normal body text on Sand; the Deep variants are used where text contrast requires them.
- **Style:** restrained claymorphism; clay only for primary actions, selected controls, selected tabs and chips, selected key cards, stat cards and limited floating controls; list rows, Balance Record rows, order timelines, status pills and payment-evidence information stay flat; no excessive gradients, glassmorphism, shadows, 3D decoration, bouncing animation or inflated cards.
- **Money, reward and capacity:** design system §4, unchanged and frozen.
- **Typography, spacing, depth:** Inter with tabular figures; 4 dp base scale; radii 6 / 10 / 16 / 22 / 28 / full pill; depth levels Flat, Subtle Clay, Inset Well, Elevated Clay, Overlay; no clay inside clay; at most three elevated elements per screen; controlled blur and shadow opacity.
- **Navigation:** HOME · BUY · SELL · TEAM · MY; Message Box top right; Customer Care from MY.
- **Motion:** press sink about 90 ms, release about 160 ms, selection about 120 ms, page movement about 300 ms; no bounce or overshoot; no counting-up money; no confetti; reduced motion removes animation and keeps state changes.
- **Accessibility:** text at least 4.5:1; non-text control contrast at least 3:1 where applicable; never colour alone; 48 dp targets; font scaling; TalkBack semantics; reduced motion. Accessibility is never weakened to keep a reference colour.
- **Reference images** remain inspiration only, never templates.

**Owner distribution requirement (2026-10-05):** the consumer app is distributed **as an APK only,
with no Google Play Store publication**. No Google Play App Signing, no signing key and no APK are
created now; release signing and distribution are a later, separate decision, and the Play
Integrity requirements are not redesigned here (§3 D-7).

**Still open after the approval** (not resolved by it, §3 D): D-1 consent-document delivery; D-2 /
Q-063 public configuration; D-3 and D-4 contract additions (the C-8 section filter is no longer needed in V1, D-102);
D-5 the payment-route conflict; D-6 the referral domain; D-7 Q-001 and the Play Integrity
implications of APK-only distribution; D-8 to D-11.

---

## 1. What the design must serve

STrading is not a shop with a payment button. Its core experience is:

1. **Verification.** Evidence is never proof; the backend decides. Status and waiting are first-class
   screens, not edge cases.
2. **Licences, provenance and protected content.** A library, a certificate and a secure viewer.
3. **Five value concepts that must never blur:** product/licence, Purchase Reward, referral
   commission, seller settlement and remaining selling capacity (CLAUDE.md, §79, D-065, D-084).
4. **Restriction and accountability.** Behaviour points, restricted states and help requests.
5. **An untrusted client.** Every number is a server display string; the UI only presents.

So the visual language has to make **state**, **trust** and **value type** legible at a glance.
Decoration is secondary.

## 2. Three original directions

All three are original. None reuses the yellow and black identity, the layouts or the vocabulary of
the reference screenshots.

### Direction 1: "Private Ledger"
| Aspect | Definition |
|---|---|
| Personality | A heritage private bank: calm, editorial, formal |
| Primary | Deep ink navy (about `#1B2B4B`) |
| Secondary | Muted brass (about `#8C6A2F`) for highlights |
| Neutrals | Warm ivory paper (`#FAF7F0`) and warm greys |
| Semantic | Conventional green, amber, red; brass sits close to amber |
| Typography | Serif display (for example Source Serif 4) with a sans body |
| Cards | Paper cards, thin double rules, generous margins |
| Buttons | Navy filled rectangles with small radii; brass outline secondaries |
| Navigation | Bottom bar with a hairline top rule and a serif active label |
| Icons | Fine outline, 1.25 dp strokes |
| Illustration | Engraving-like line art |
| Amounts | Large serif numerals |
| Density | Low |
| Light/dark | Light only; dark looks unnatural with ivory |
| Fit | Signals trust and seriousness |
| Risks | **It makes rewards and selling capacity look like bank balances, which is the exact thing §79 forbids.** Serif numerals read less well at small sizes. Ivory lowers contrast. Brass collides with the "pending" amber. It feels old for a digital-goods marketplace. |
| Premium feel | High, but "bank", not "marketplace" |
| Accessibility | Serif at body sizes and ivory backgrounds need care; brass text barely passes AA (about 4.6:1) |

### Direction 2: "Creator Studio"
| Aspect | Definition |
|---|---|
| Personality | An energetic marketplace for creators: expressive and content-led |
| Primary | Electric indigo (about `#4F3FE0`) |
| Secondary | Coral (about `#C2412D`) |
| Neutrals | Pure white with cool grey and violet-tinted greys |
| Semantic | Bright green, amber, red; coral sits close to error red |
| Typography | Geometric display sans (for example Sora or Plus Jakarta Sans) |
| Cards | Image-first cards, 20–24 dp radii, soft coloured shadows, light gradients |
| Buttons | Pill-shaped gradient primaries |
| Navigation | Floating pill bottom bar |
| Icons | Duotone, filled |
| Illustration | Colourful characters and objects |
| Amounts | Medium weight, tinted in brand colour |
| Density | Low to medium; large imagery |
| Light/dark | Both; it looks good dark |
| Fit | Feels like a creative-goods marketplace |
| Risks | Indigo/violet gradients read as "crypto" or hype fintech, which the brief rules out. A playful tone weakens trust on payment-evidence screens. The image-first layout falls flat: watermarking is deferred and many product types (PDF, audio, eBook) have no visual preview. Coral collides with error. Tinted amounts make rewards look like gains. |
| Premium feel | Medium: trendy rather than premium; it would date quickly |
| Accessibility | Gradients behind text and coloured shadows hurt contrast; floating bars cover content at large font sizes |

### Direction 3: "Verified Clarity" (R1 recommendation — PREVIOUS CANDIDATE / SUPERSEDED BY CURRENT PROPOSAL)
| Aspect | Definition |
|---|---|
| Personality | Precise, calm, evidence-led: a serious technology product that shows its state honestly |
| Primary | **Petrol** (`#0E5A66`): a deep blue-green that sits between info blue and success green, so the brand never looks like a status |
| Secondary | **Slate** (`#3D4A63`) for secondary actions, selection and the "limit" concept |
| Neutrals | Cool graphite scale with a slight blue undertone: `#F6F7F8` background, white surfaces, `#14191F` ink |
| Semantic | Success green, warning amber, error red, info blue, plus dedicated tones for frozen (steel blue) and restricted (berry) |
| Typography | **Inter** (SIL OFL 1.1), one family, with **tabular figures** for every amount |
| Cards | Flat white surfaces on a light grey background, 1 dp hairline border, 12 dp radius, no decorative shadow |
| Buttons | Rounded rectangles (12 dp radius), not pills. One filled primary per screen, tonal for repeated actions |
| Navigation | Bottom bar with an outlined-to-filled icon change and a short petrol indicator bar above the active icon |
| Icons | Material Symbols Rounded (Apache 2.0) at weight 400, plus a small set of custom STrading glyphs for the value concepts and security |
| Illustration | "Tile and line": monoline drawings built on the brand's rounded tile, two colours at most, no people, **no coins, notes or wallets** |
| Amounts | Neutral ink, semibold, tabular figures; size follows an explicit hierarchy where real money is largest |
| Density | Medium: information-rich, with a strict 4 dp rhythm |
| Light/dark | Light for V1, with semantic tokens so a dark theme can be added later; viewers always use a dark immersive surface |
| Fit | Verification, licences and evidence are the product, and this direction makes state the hero. The value-concept glyph system (section 4 of the design system) is native to it. |
| Risks | It can feel austere or cold; mitigated by warm empty states, generous spacing and confident type. Teal tones are common in fintech; differentiated by the flat hairline language, the glyph system and the tile identity. |
| Premium feel | High. The premium comes from hierarchy, alignment and restraint, not effects. It will age well. |
| Accessibility | Every text pair is checked at **4.5:1 or better** (most are 5–16:1); input borders are 3.6:1; status is never shown by colour alone |

### Comparison
| Criterion | 1 Private Ledger | 2 Creator Studio | 3 Verified Clarity |
|---|---|---|---|
| Keeps rewards and capacity from looking like cash | Weak | Weak | **Strong** |
| Trust on payment and evidence screens | Strong | Weak | **Strong** |
| Works without product imagery | Medium | Weak | **Strong** |
| Status legibility | Medium | Medium | **Strong** |
| Distinct from the references | Strong | Strong | Strong |
| Premium without effects | Strong | Weak | **Strong** |
| Performance on ordinary Android devices | Strong | Medium (gradients, shadows) | **Strong** |
| Accessibility headroom | Medium | Weak | **Strong** |
| Implementation complexity | Medium (two families) | High | **Low** (one family, flat surfaces) |

**R1 recommendation (superseded by R2, section 2A): Direction 3, "Verified Clarity".** It was the only direction whose visual grammar
reinforces STrading's hardest requirement: rewards and selling capacity must not resemble money,
while real money must be unmistakable. It also suited a product that has to stay readable during
long waits for verification, and it cost the least to build and test well. R2 keeps exactly those
strengths (the separation rules, the state-first hierarchy, Inter, light V1) and changes the
surface language and palette to the owner's direction.

---

## 2A. Revision 2: "Cyprus Clay" (APPROVED AND FROZEN with R2.1, owner 2026-10-05)

### Claymorphism or neumorphism for STrading
| Criterion | Neumorphism (soft extruded shapes in the background colour) | Claymorphism (own fill colour, soft outer shadow, inner highlight) |
|---|---|---|
| Readability | Elements share the background colour, so edges are nearly invisible; text sits on low-contrast bumps | Each element has its own fill and a clear edge; text contrast is unaffected |
| Accessibility | Fails WCAG 1.4.11 (3:1 for control boundaries) by design; states shown only by shadow direction | Boundaries carry a 3:1 edge where needed; states change fill, icon and text, not just shadow |
| Android usability | Pressed and unpressed look alike in sunlight and on low-cost screens | The pressed state also darkens the fill and sinks 1 dp; legible on any screen |
| Forms | Inset fields are hard to find and their focus is unclear | Inset field with a visible 3:1 outline and a 2 dp focus ring |
| Navigation | The active tab is a faint shadow change | The active tab is a raised Cyprus pill with a filled icon and a bold label |
| Payment screens | Copy fields and amounts lose definition | Amounts and copy fields sit on crisp surfaces |
| Status states | Status colours on extruded grey look muddy | Status pills stay flat and crisp beside tactile controls |
| Premium appearance | Distinctive at first, then dated and washed out | Warm, tactile and current when restrained |
| Performance | Two large shadows on every element, including list rows | Shadows on a few key elements only; rows stay flat |
| Maintainability | Shadows must be retuned for every background colour | One shadow recipe per level, independent of content |

**Selected: restrained claymorphism.** Neumorphism's defining trait (shapes made of the background
colour) is exactly what breaks forms, status and payment legibility, and it cannot meet the 3:1
boundary rule. Claymorphism gives the tactile, expensive feel the owner wants while keeping real
edges, real fills and accessible states.

### Direction 4: "Cyprus Clay"
| Aspect | Definition |
|---|---|
| Personality | Calm, warm, tactile and precise: a high-trust marketplace that feels crafted, not playful |
| Balance | About 80 % clean product design (flat rows, crisp type, hairlines) and 20 % tactile clay (primary actions, selected controls, key cards, stat cards, small floating controls) |
| Primary | **Cyprus `#004741`** (owner reference): primary actions, the active navigation pill, focus rings, brand surfaces |
| Surface | **Sand `#F0EDE4`** (owner reference) as the page background, with two derived tones: Sand Light `#F8F6F0` for raised surfaces and Sand Deep `#E5E1D5` for inset wells |
| Core dark | **Dark Gray `#171717`** (owner reference): primary text, the unread badge, the secure viewer |
| Micro-accent | **Tiffany `#21F1A8`** (owner reference), never as text or a shape on light surfaces (1.26:1 on Sand): numerals on the dark badge, the verified tint, checks and icons on Cyprus, accents in the dark viewer |
| Platform credit | **Charcoal Violet `#3C1A47`** (owner reference): Purchase Reward and referral commission only |
| Error, destructive, restricted (semantic tier, **not brand**; R2.1) | **True Pink `#FD1843`** (owner reference) for 2 dp error outlines and small indicators only; **True Pink Deep `#B80D33`** (accessibility adaptation) for text, icons inside containers and the destructive dialog button |
| Warning, pending | **Turmeric `#FFBE0B`** (owner reference) as a fill with Dark Gray text; **Turmeric Deep `#7A5200`** (accessibility adaptation) for text and icons; a Turmeric tint for pending pills |
| Supporting tones (not in the references) | Info `#2B5C8A` (verifying, under review, evidence submitted) and Frozen `#3E5873` (reversible holds). The references have no blue; without these, "verifying" would have to borrow a brand or error colour |
| Typography | Inter (unchanged), tabular figures for every amount; no condensed display type |
| Shape | Softer than R1: 16 dp buttons and inputs, 22 dp cards, 28 dp sheets, pills for chips and status |
| Depth | Three levels (flat, subtle clay, elevated clay); light from the top; warm-tinted shadows; inner top highlights |
| Light/dark | Light V1 (unchanged); tokens dark-ready; the secure viewer uses Dark Gray |
| Fit | Warm Sand and deep Cyprus read as calm and expensive; tactility makes actions obvious; Charcoal Violet gives platform credit its own identity, far from money |
| Risks | Clay can drift into toy-like inflation: prevented by depth limits (design system §6). Shadows cost rendering time: list rows stay flat. True Pink and Turmeric fail contrast as text: named adaptations. Tiffany can look like "crypto neon": restricted to tiny accents on dark or Cyprus surfaces |
| Premium feel | High: warm, tactile and restrained; distinct from generic Material apps and from crypto styling |
| Accessibility | Every text pair 4.5:1 or better (design system §3.7); control outlines 3.37–3.65:1; no state relies on shadow or colour alone |

**R2 recommendation: Direction 4, "Cyprus Clay"** (with the R2.1 colour refinement below).

---

## 2B. R2.1 final premium colour review (APPROVED AND FROZEN, owner 2026-10-05)

Owner instruction (2026-10-05): True Pink is **not** an STrading brand colour; it is semantic only
(error, destructive action, serious restriction, critical validation failure, critical security
warning) and must never dominate. The palette priority is Cyprus, Sand, Dark Gray, Charcoal
Violet, Tiffany, Turmeric, True Pink. The review below answers the owner's eleven questions.

| # | Question | Finding |
|---|---|---|
| 1 | Does Cyprus + Sand + Dark Gray feel premium? | **Yes.** A deep, desaturated green-teal on a warm off-white with near-black text is the colour logic of high-end editorial and private-banking products: low chroma, high contrast (Sand on Cyprus 9.07:1, Dark Gray on Sand 15.31:1), warm rather than clinical. It looks calm on cheap screens and in sunlight. |
| 2 | Does Charcoal Violet work for platform credit? | **Yes, with one rule.** Its hue is unique in the palette, so credit gets its own identity far from money. But it differs from Dark Gray by only **1.22:1** in lightness, so a small bare violet number can be mistaken for money. Rule (design system §4 rule 0): every credit amount carries the credit glyph, sits in a credit chip (`#ECE3EF`), or sits under a "Purchase Reward" / "platform credit" label. **[C-21]** |
| 3 | Does Tiffany work as a restrained luxury accent? | **Yes, only as a spark on dark or Cyprus surfaces** (7.19:1 on Cyprus, 12.13:1 on Dark Gray): badge numerals, timeline checks, the Customer Care icon, a progress tip, the viewer's Protected icon. Used larger or on Sand (1.26:1) it turns "crypto neon" and fails contrast, so it is capped at ≤ 0.5 % of a screen. |
| 4 | Does Turmeric work as a warning without looking cheap? | **Yes, if it is mostly a tint.** Pending pills and banners use the pale tint `#FFF0C2` with Turmeric Deep text (6.10:1); solid Turmeric appears only as a small marker with Dark Gray text (10.78:1), such as "5 min". Large Turmeric fills would look cheap and are not allowed. |
| 5 | Does True Pink work as an error-only colour? | **Yes.** Saturated pink-red is unmistakable for "stop" or "failed", and because it appears nowhere else it keeps its alarm value. Text and the destructive button use True Pink Deep (`#B80D33`, a deep crimson that reads as serious rather than loud); True Pink itself is limited to 2 dp outlines and small indicators (3.33:1 on Sand, valid for graphics). |
| 6 | Is the palette coherent? | **Yes.** Three calm brand colours carry about 95 % of every screen; two accents each have one job; semantic colours appear only when a state needs them. Each colour keeps a single meaning everywhere. |
| 7 | Does it look premium with restrained claymorphism? | **Yes.** Clay depth sits on Sand and Cyprus surfaces only; warm-tinted shadows blend with Sand; accents and semantic colours are always flat (pills, chips, strokes), so nothing colourful is ever inflated. Premium first, tactile second. |
| 8 | Is it professional on payment and security screens? | **Yes.** The payment instruction is Dark Gray money on Sand Light with Cyprus actions and one Turmeric note; evidence uses Info, never success; the secure viewer is Dark Gray with a single Tiffany Protected icon; the restricted screen stays Sand with a small pink pill and a Cyprus "Ask for help". |
| 9 | Is it strong without product images? | **Yes.** Product-type tiles are Sand Deep wells with Dark Gray-60 % icons inside subtle clay cards; the structure (type, price, credit chip, Cyprus action) carries the card, so missing previews do not leave holes. |
| 10 | Does it work for PDF, audio and video products? | **Yes.** They share the same type-tile language in lists and the Dark Gray immersive viewer when opened; nothing in the palette depends on imagery. |
| 11 | Does it distinguish money, reward and capacity? | **Yes, by four channels, not colour alone:** money is Dark Gray and the largest amount style; platform credit is Charcoal Violet with a glyph or chip and a label, never larger than amount-l; capacity is a flat dashed boundary in ink with a ceiling glyph and the exact words "Remaining selling capacity"; Balance Record amounts stay neutral. |

**Changes in R2.1** (design system §3.1, §3.2, §3.5, §3.9, §3.10, §4, §9):
- The palette is presented as **BRAND / ACCENT / SEMANTIC** tiers; True Pink is semantic only.
- A colour-usage hierarchy: Sand family ≈ 70 %, Dark Gray ≈ 17 %, Cyprus ≈ 8 %, Charcoal Violet
  ≈ 2 % (0 % without credit), Tiffany ≤ 0.5 %, Info/Frozen ≤ 2 % and Turmeric and True Pink
  ≤ 1 % each, only when a state needs them.
- A per-screen accent map listing where each accent and semantic colour may and must not appear.
- Icons inside error and restricted containers use True Pink Deep (5.46:1 instead of 3.19:1).
- Restricted and error illustrations become Sand Deep tiles with a thin True Pink Deep stroke
  (no pink-filled tiles).
- Credit amounts always carry the credit glyph, chip or label.

---

## 3. Approval gate

### A. Already locked by the STrading specification (not reopened by this design)
- Bottom navigation HOME · BUY · SELL · TEAM · MY; the Message Box at the top right; Customer Care in MY (§23, §24, §30).
- All mandatory and forbidden wording (UI_SPEC §1), including "Purchase Reward", the product-detail disclaimer, "Remaining selling capacity", "Total Reward Earned Today" (PDF §30, D-072) and the screen name **"Balance Record"** (owner, D-084).
- The UI displays backend values only. Money arrives as display strings. Phones show the last 4 digits.
- The §62 async states and the D-055 order states; the payment, evidence and verification texts (§62, §63).
- No search bar; exactly three price bands; server-side sorting; no seller identity (D-049, D-052).
- `FLAG_SECURE` on the viewer, payment-instruction and evidence screens (D-019, UI_SPEC global rules).
- ~~No offline viewing~~ Items delivered to the phone open offline; only Owned Things stays visible offline (D-071 as amended by D-099).
- No share, export, save, open-with or download anywhere in Owned Things (D-019, D-071).
- Capacity shown only on the Sell price step and in the Balance Record, and hidden while `remaining_shown = false` (D-065, D-084).
- Level B shows masked usernames and counts only (D-069).
- Restricted accounts: no "banned" or "permanent" wording; history and help stay available (D-076).
- The Balance Record structure: Income (All · Buy · Reward · Commission · System) and Expense (All · Sell · System) (D-084).

### B. Design recommendations (adopted with the approved direction, D-088)
- The whole token set, the component system, the motion rules and the illustration system.
- The value-concept separation rules (design system section 4), including **neutral, never green/red, signed amounts**.
- The timeline, countdown, copy-field, evidence-card and status-pill components.
- The adaptive rules (bottom bar on phones, navigation rail at 600 dp and wider).
- The accessibility targets (WCAG 2.2 AA, 48 dp targets, text scaling to 200 %).
- Hardening that follows directly from "no export" (D-071): no text selection in the PDF viewer, no casting or picture-in-picture from the video player, audio that plays only while the app is in the foreground, and the Android 13+ "sensitive" clipboard flag on copied account numbers. *(D-099: the owner allows text selection and copy in the PDF viewer; links stay intercepted.)*
- The order-timeline steps derived for display from backend status and evidence status (no client decisions).

### C. Owner approval required — **all approved by the owner on 2026-10-05 as recommended (§0)**
Each item below lists the options, the recommendation (now approved), the reason and the impact.

**C-1. Visual direction** *(revised in R2)*
- Options: 4 Cyprus Clay (restrained claymorphism, R2) · 3 Verified Clarity (flat, R1) · a neumorphic variant.
- Recommended: **4 Cyprus Clay.**
- Why: section 2A: the owner's tactile, premium feel with accessible edges and states; neumorphism fails the 3:1 boundary rule and form legibility.
- Impact: every token, component and screen in the R2 documents assumes it.

**C-2. Typeface**
- Options: Inter (one family) · Inter body with Manrope headings · Roboto (system default) · IBM Plex Sans.
- Recommended: **Inter, one family, bundled** (weights 400, 500, 600, 700).
- Why: SIL OFL 1.1 (free to bundle; the licence text goes on the app's licences page); includes the ₹ sign (U+20B9) and tabular figures; excellent at small sizes; one family keeps the APK smaller and the hierarchy disciplined. Roboto is acceptable but generic; two families add size for little gain.
- Impact: about 4 bundled font files; a glyph-coverage test in P11.

**C-3. Theme**
- Options: light only · dark only · both.
- Recommended: **light only for V1**, built on semantic tokens so dark can be added later; the content viewers always use a dark immersive surface.
- Why: payment instructions, copy fields, QR codes and screenshots read best dark-on-light; one theme halves visual QA and golden tests; the battery gain of dark is small for this app's usage.
- Impact: no dark theme at launch; adding one later is a token mapping, not a redesign.

**C-4. Icon set**
- Options: Material Symbols Rounded (Apache 2.0) · Phosphor (MIT) · Lucide (ISC).
- Recommended: **Material Symbols Rounded**, plus about 10 custom STrading glyphs.
- Why: complete coverage, Android-native optical sizing and good TalkBack familiarity; the custom glyphs carry the value concepts and security marks.
- Impact: the custom glyphs need the brand design stage (C-5).

**C-5. Brand mark and launcher icon**
- Options: commission a designer from the brief in the design system · generate concepts in a separate design-generation stage for owner selection · a text-only wordmark for V1.
- Recommended: **a separate brand design stage** working from the "provenance tile" brief; the preview's mark is a concept sketch, not a logo.
- Why: a logo must be drawn properly (optical balance, small-size hinting, adaptive-icon layers) and checked for conflicts with existing marks; that is out of scope for a token specification.
- Impact: until it exists, P11 can use a typographic placeholder; the launcher icon and splash are finalized before release.

**C-6. Minimum Android version**
- Options: API 21 (Flutter's floor) · **API 24 (Android 7.0)** · API 26 (Android 8.0).
- Recommended: **API 24**; the target SDK is set with the later release decision (Q-064), since the app is not published on Google Play (D-089).
- Why: certificate pinning through the platform network security config (with backup pins, SECURITY_MODEL §9) needs API 24; Keystore AES-GCM needs API 23. API 26 would drop more devices without a security need.
- Impact: devices on Android 5–6 cannot install the app.

**C-7. Language**
- Options: English only · English and Hindi at launch.
- Recommended: **English only for V1**, built for localization (no text in images, 30 % text-expansion room, a Devanagari fallback font reserved).
- Why: every mandatory string is defined in English, and the legal texts are not yet published in any language.
- Impact: Hindi later is a translation task, not a redesign.

**C-8. Message Box sections** *(amended for V1, D-102: one list; the options below are design history)*
- The API has 12 notification categories; UI_SPEC has 5 sections and the API filters by one category at a time.
- Options: (a) map the categories to sections and add a backend `section` filter; (b) map them and have the app request each category of a section separately and merge the results; (c) show only "All" with category icons in V1.
- Recommended: **(a)**, with the mapping: Orders ← ORDER, PAYMENT, REFUND; Reports ← REPORT; Support ← SUPPORT, BEHAVIOUR; Security ← SECURITY, ACCOUNT; All ← every category (REWARD, LISTING, ALERT and ANNOUNCEMENT appear in All only). This follows the UI_SPEC §11 table (behaviour changes and evidence requests belong to Support).
- Why: filtering a paginated list on the client would be wrong; (b) makes paging fragile.
- Impact: a small backend contract addition in P11.

**C-9. Customer Care placement in MY** ("icon at the bottom", PDF §30)
- Options: an extended floating button at the bottom right of MY (collapses on scroll) · a fixed full-width row pinned above the navigation bar · the last row of the MY list.
- Recommended: **the extended floating button**.
- Why: always visible and reachable with one thumb, and literally at the bottom, without taking a permanent strip of screen.
- Impact: none beyond MY.

**C-10. Referral milestones location**
- UI_SPEC §9 and D-080 item 8 place them in MY.
- Options: MY only · MY plus a link card in TEAM.
- Recommended: **MY plus a link card in TEAM** (the boxes live in MY; TEAM only links to them).
- Why: referrers look in TEAM for referral progress.
- Impact: one extra card.

**C-11. SELL tab landing screen**
- UI_SPEC defines the wizard but not what the SELL tab shows first.
- Options: open the wizard directly · a Sell hub (start a listing, my listings, active sales orders, payment destinations).
- Recommended: **the Sell hub.**
- Why: sellers return mostly to manage listings and to answer active orders under a deadline, not to start new listings.
- Impact: one hub screen.

**C-12. Active-order strip**
- Options: none · a compact strip on HOME and BUY while one of the user's orders needs their action (countdown or evidence due).
- Recommended: **the strip**, fed only by the user's order list and the backend `next_action`.
- Why: a locked order expires in 29 minutes (D-056) and a seller faces deductions at 12 hours; a missed action costs the user.
- Impact: none on the backend if the order list is used; it is a navigation aid, not a new rule.

**C-13. Orientation**
- Options: portrait only on phones · portrait and landscape everywhere.
- Recommended: **portrait and landscape everywhere**, with single-column reflow; video goes full-screen in landscape.
- Why: WCAG 2.2 criterion 1.3.4 discourages orientation locks, and Android 16 ignores them on large screens anyway.
- Impact: landscape layouts are reflows, not new designs; more test cases.

**C-14. Date and time format**
- Options: `4/10/2026, 12:59:50 am` · `4 Oct 2026, 12:59:50 pm` · 24-hour.
- Recommended: **`4 Oct 2026, 12:59:50 pm`** (IST), with seconds where UI_SPEC asks for them (Balance Record) and without them elsewhere.
- Why: a month name removes the day/month ambiguity; the 12-hour clock is the common Indian convention.
- Impact: one formatter.

**C-17. Accessibility adaptations of two semantic colours** *(new in R2; R2.1 wording)*
- True Pink `#FD1843` measures 3.33:1 on Sand and 3.90:1 for white text on it; Turmeric `#FFBE0B` measures 1.42:1 on Sand.
- Options: (a) keep the owner's hex values for outlines, small indicators and tints, and add **True Pink Deep `#B80D33`** (5.71:1 on Sand; 5.46:1 on the error container; white on it 6.68:1) and **Turmeric Deep `#7A5200`** (5.91:1 on Sand) for text and icons; (b) darken the owner's colours themselves; (c) use the owner's colours as text anyway.
- Recommended: **(a).** The owner's hex values stay exactly as given; text, icons inside containers and the destructive button use the variants. The contrast review found no better solution.
- Why: (c) fails WCAG AA; (b) changes the agreed reference colours.
- Impact: two extra tokens.

**C-18. Supporting colours outside the reference palette** *(new in R2)*
- Options: add Info `#2B5C8A` and Frozen `#3E5873` · reuse Cyprus for verifying and Charcoal Violet or True Pink for holds.
- Recommended: **add Info and Frozen.**
- Why: "verifying" in Cyprus would look like an action or a success; holds in Pink would look like errors; Violet is reserved for platform credit.
- Impact: two supporting families, used only in status pills and banners.

**C-19. Verified / success tone** *(new in R2)*
- Options: Cyprus text on a Tiffany tint (`#C8F7E5`, 9.05:1) · a separate green.
- Recommended: **Cyprus on the Tiffany tint**, with a check icon.
- Why: it ties Tiffany's micro-accent to verified, completed moments, keeps the palette small, and stays distinct from the solid Cyprus primary button (tint versus fill, pill versus button).
- Impact: completed and verified pills use brand colours; "evidence submitted" stays in Info so nothing looks verified early.

**C-20. Restricted-account colour** *(new in R2, owner-directed)*
- The owner's hierarchy assigns True Pink to error, destructive and restricted semantics.
- Options: True Pink family for restricted, with a lock icon and a softer container · a separate restricted tone (R1 used berry).
- Recommended: **follow the owner's assignment**, with mitigations (R2.1): pink appears only as the Restricted pill (pale container `#FFE1E7`, True Pink Deep lock icon) and a thin lock stroke in the illustration; the screen stays Sand with a Cyprus "Ask for help" action; calm wording that never says "banned" or "permanent" (D-076).
- Impact: restricted and error share a semantic family; they differ by icon, wording and context, and neither ever fills a large area.

**C-21. Charcoal Violet legibility at small sizes** *(new in R2.1)*
- Charcoal Violet `#3C1A47` and Dark Gray `#171717` differ by only 1.22:1 in lightness, so at small sizes a violet credit amount can look like a money amount.
- Options: (a) keep Charcoal Violet everywhere and require the credit glyph, chip or label beside every credit amount; (b) add a lighter credit tone for small credit text, for example `#6B3A7D` (7.10:1 on Sand; 2.16:1 lighter than Dark Gray); (c) both.
- Recommended: **(a).** It keeps the owner's colour exactly and makes the distinction structural (glyph, chip, label), which also works for colour-blind users and in greyscale.
- Why: colour alone should never separate money from credit; a second violet would add a token for a problem the glyph rule already solves.
- Impact: a hard rule in the design system (§4 rule 0) and a check in the P11 widget tests.

**C-15. Proposed microcopy**
- The state and screen specs add short texts that UI_SPEC does not define (for example "Checking
  your evidence", "Please sign in again", "This item was just taken by another buyer", "Share link
  not available yet", the status-pill labels, the upload rejection reasons in plain words).
- Options: approve them as drafted · review them as a single copy list before P11 screens are built.
- Recommended: **review them as one copy list** at the start of P11; every UI_SPEC and PDF text
  stays verbatim.
- Why: wording is part of STrading's legal and trust posture (forbidden terms, no cash framing).
- Impact: one review pass; no design change.

**C-16. Button text case**
- Options: sentence case ("Buy now", "Report") · upper case as the PDF writes the names (BUY NOW, REPORT).
- Recommended: **sentence case.**
- Why: calmer, more readable, and consistent with modern Android; the PDF names identify the buttons rather than prescribe their case.
- Impact: none beyond styling.

### D. Open product, legal or security decisions (not resolved here)
| # | Issue | Affected design | Status |
|---|---|---|---|
| D-1 | **How consent documents reach the app.** The policy holds only types and versions; no endpoint serves the text. | Terms gate, terms reader, Terms and Privacy Policy screens | Needs an owner decision and a backend endpoint before those screens can be finished |
| D-2 | **Q-063 public configuration** (maintenance mode, banners, announcements, reward-label template); `MAINTENANCE_MODE` is never raised today | Maintenance screen, Home banners | The design exists; the data source is pending |
| D-3 | **No seller-evidence deadline in the order response.** UI_SPEC §7 asks for a countdown | Seller active-order screen | Needs a contract addition |
| D-4 | **Contract gaps:** settlement status on Sold rows; `resale_eligible` for "Sell this item"; "last sync time" for Owned Things; enum-typed statuses; the product types the upload policy allows | HOME, Owned Things, Sell step 1 | Needs contract additions; the design shows each element only when the API supplies it |
| D-5 | **Route selection.** UI_SPEC §6 shows Bank and UPI tabs on the payment-instruction screen, but D-062 and the built API freeze **one route chosen at Buy**, and the instruction carries that route only | Buy confirmation, payment instruction | The design follows D-062 and the API (route chosen in the Buy confirmation sheet). UI_SPEC §6 needs a correction once the owner confirms. |
| D-6 | Referral link domain and `assetlinks.json` (D-069) | TEAM Share, referral confirmation | The Share action shows "not available yet" until `share_link` is supplied |
| D-7 | Q-001 and distribution: the owner set **APK-only distribution, no Google Play** (2026-10-05). Still open: Play Integrity under sideloaded distribution, fresh-install referral attribution without the Play Install Referrer, release signing and the distribution channel | Play Integrity, referral confirmation, release | Release and security decision for later; not a design blocker |
| D-8 | Q-022: account deletion | Account Settings | No deletion row is designed until the flow exists |
| D-9 | Q-057: a seller's refund obligation at purchase time | Order screen | Only the existing outstanding-penalty panel is designed |
| D-10 | FCM and push registration | Notifications | Push permission prompt and settings wait for FCM |
| D-11 | "Scanning" is not a backend upload state (the API reports processing, ready, rejected or failed) | Upload cards | Shown as part of the "Processing" copy; no separate state is invented |

UI_SPEC's two stale lines (product previews "watermarked", although watermarking is deferred by
D-048; a promotional-bonus "permanent restriction", although D-076 has none) and its HOME "remaining
listing limit" were corrected in the P11 documentation clean-up (2026-10-05). The payment-route
conflict (D-5) stays open.

### E. Not needed for P11
- A dark theme (C-3 approved: light only for V1).
- Hindi and other languages (C-7 approved: English for V1).
- Restyling the server-generated licence certificate PDF (a backend change; optional later).
- Watermarking (Q-034, deferred).
- Tablet-specific layouts beyond the adaptive rules.
- The Android Super Admin app (Phase 11A) and the admin web.
- Google Play store-listing graphics (not needed: APK-only distribution, owner 2026-10-05).
- Marketing illustrations or a website.

---

## 4. Remaining items before Flutter implementation
1. ~~Owner approval of C-1 to C-21~~ **Done: approved and frozen on 2026-10-05 (§0).**
2. The brand design stage (C-5 approved as a separate stage); P11 may use a typographic placeholder until it delivers.
3. D-1 (consent document delivery) for the terms screens.
4. ~~Recording the approval in the authoritative documents~~ **Done (2026-10-05):** D-088 and D-089 in DECISIONS; UI_SPEC and ASSUMPTIONS updated; the stale UI_SPEC lines corrected in the documentation clean-up. D-5 stays open.
5. ~~The owner's explicit P11 implementation go-ahead~~ **Done (2026-10-05):** the foundation go-ahead (D-090); each feature gate gets its own go-ahead.

The other D items do not block starting P11: each affected element is designed to appear only when
the API supplies it.
