# Phase 11A verification record

*Written for the owner and anyone reviewing Phase 11A before release.* Status as of 2026-11-01. Local only: the isolated `strading-p11a` stack with local test accounts and local test policies. No production system was touched.

**Status: the redesign is verified on the phone and against the real local server.** Open items are listed at the end. Phase 11A's release-stage items stay with their later phases.

## Automated checks (final code)

| Check | Result |
|---|---|
| Super Admin analyzer | Clean |
| Super Admin Flutter tests | 113 passed |
| Backend suite, real PostgreSQL | 1,445 passed, 0 failed, 22 skipped |
| OpenAPI contracts | Up to date |
| Contract tests | Every list column, list filter and form field exists in `admin-api-v1.json` |
| Kotlin unit tests | 5 passed earlier; the redesign changed no Kotlin file, so they were not rerun |

## Practical test, real local server

Real customer API and Admin API, with the real media pipeline (ClamAV, Tesseract). 18 demo customers (`demo_user_01` to `16`, `live_check_one`, `live_check_two`).

| Area | Proven |
|---|---|
| Freeze, unfreeze | Visible to admin with the reason. A customer with real capabilities loses buying and selling, keeps sign-in and help, and gets them back |
| Block, unblock | Listed for admin; buying and selling stop and return. Sign-in stays possible |
| Phone block | Sign-in refused, then allowed after the lift |
| Messages | All 6 alert templates reach only the target. Read clears unread. Revisions show as edited. A broadcast reached the 3 customers checked |
| Customer Care | Ticket, reply, customer answer, edited reply, priority, close. No reply after closing. No staff ID reaches the customer |
| Recorded adjustment | Delta and set-to-target. Same key acts once. Shown in the customer's Balance Record. Hide affects admin views only |
| Hidden override | Selling limit moved ₹6,558 to ₹7,058 and back on revoke. Absent from Balance Record, messages, account data, ordinary user record, adjustment history and Audit Log. Hide, unhide, revoke and reinstate all work, with records kept |
| Moderation, listings | Real upload, scan, rights declaration, approval, publication |
| Fraud & Risk | Copied evidence held an order; the seller's next listing was held; a review released it |
| Payment Reviews | Held, help requested, case, evidence file opened, more evidence requested, verified, completed |
| Automatic matching | Proper, distinct evidence reached `MATCHED` and completed without staff |
| Money effects | ₹67 reward (6.2% + ₹5), ₹5 commission, seller reward, licence, Owned Thing |
| Reviews, reports | Hide and unhide reach customers; report escalated and closed |
| Refunds | Hold, release, instruct, seller evidence, verify, complete with 5 reversals (licence revoked, original ledger rows kept). Seller default, obligation, settle. A part-settled obligation cannot be reversed |
| False UTR | Three incidents; from the third a penalty case; exact amount on a separate obligation; part-settled |
| Referrals | Confirmed link, relationship shown both sides, link block. First four restricted: automatic case and referrer freeze, lifted by decision |
| Configuration, Rewards, Staff | Flag and model changed and read back. Override created and revoked; above the global rate refused. Future rate version published. Invitation created and revoked |
| Integrity | Audit chain and override chain intact (633 audit rows at the last check) |

## On the phone (Motorola Edge 60 Stylus, final build family)

- All 22 workspaces opened through the drawer.
- Step-up: Verify from a read, automatic on a write, cancel leaves the change unapplied.
- Balance change: ₹499 to ₹600.50, server confirmed.
- Order detail, evidence screenshot (after step-up), Actions menu that changes with state.
- Freeze and unfreeze pressed on the phone, then seen in the customer app: "Your account is restricted", and the normal Home afterwards.
- Alert with real text pressed on the phone and read in the customer's Message Box.
- Ticket typed in the customer app, reply pressed on the phone, shown to the customer with a New reply dot that cleared after reading.
- Log out, full sign-in with every factor, device revoke (session ended, new key on next sign-in, old key no longer current), and cold start with the server unreachable, then Try again.

Screenshots are blocked by `FLAG_SECURE`, so screens were checked through the accessibility tree, not by eye. The owner should judge the look.

## Defects found by this testing, all fixed

1. Admin licence record crashed (`licence_version` typed as text). Fixed, regression test added.
2. Alert amounts were sent as text. Fixed.
3. Alerts had no field for a message, so only fixed text could be sent. Fixed.
4. Staff invitation Revoke never appeared (`PENDING` instead of `OPEN`). Fixed.
5. Reverse was offered on settlement rows. Fixed.
6. Cards merged their contents for screen readers. Fixed.
7. Sidebar items could not be activated by a screen reader. Fixed.
8. Saving crashed on reload (`setState` returned a Future). Fixed.
9. Collapsed sidebar overflowed. Fixed.
10. Dashboard filters showed fewer rows than the count. Fixed.

## Open

- **Reply dot:** if a customer reads a ticket before the worker's notification pass, the dot stays on until the ticket is opened again. Consumer backend behaviour, not changed.
- **Blocked accounts can still sign in.** Only a phone block stops sign-in. This matches the documents but needs the owner's confirmation.
- **Not tested live:** Behaviour restore and keep-restricted (needs the 4.0 floor, which takes a 12-hour-plus clock; covered by the backend suite), password change on the phone (it would change the local test password), and recovery (24-hour wait).
- **Not every button was pressed on the phone.** The remaining actions were exercised through the same routes from the test scripts.
- **The 22 skipped backend tests** were not listed for this run; earlier they were the Linux media tests.
