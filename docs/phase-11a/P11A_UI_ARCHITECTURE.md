# Super Admin app: workspace UI architecture

*Written for the owner and whoever builds the Super Admin app.* Plan for the premium workspace redesign (2026-11-01). It changes presentation only: sign-in, the device key, sessions and server authorization are unchanged.

## Structure

- **One shell, one workspace.** `AdminShell` holds the navigation and a nested navigator for content, so navigation persists across screens and a record opened from a list returns to that list with its filters intact.
- **Adaptive navigation.** Phone (under 700 dp): drawer. Tablet (700 to 1099 dp): compact rail with tooltips. Wide (1100 dp and up): full sidebar that collapses to the rail.
- **Dashboard first.** A successful sign-in lands on Dashboard.
- **Design.** Cyprus and Sand from the approved brand (D-088), light theme, Inter, restrained shadows. Reusable page headers, summary cards, tables, record cards, tabs, filters, status badges, skeletons, empty and error states, and confirmation dialogs.
- **No raw JSON.** Records render as labelled values, money as its display text, dates in IST, and nested data as sections.

## Navigation and backend map

| Group | Workspace | Reads | Actions | Capability |
|---|---|---|---|---|
| Overview | Dashboard | `/dashboard`, `/system-health` | Links only | `dashboard.read` |
| | System health | `/system-health` | None | `system.read` |
| Money & Reviews | Payment Reviews | `/verification`, `/payments`, `/payment-evidence`, `/payment-review-cases/{id}` | Decide, request evidence | `payments.read`, `payments.decide` |
| | Orders | `/orders`, `/orders/{id}` | Open review, run verification, cancel, false UTR, freeze | `orders.read`, `payments.decide` |
| | Freezes & Blocks | `/users?status`, `/orders?status`, `/listings?status` | `/freezes` | `freezes.manage` |
| | Refunds & Disputes | `/refunds`, `/refunds/{id}`, `/refund-obligations` | Hold, instruct, verify, complete, default, reject, settle | `refunds.read`, `refunds.manage` |
| People & Conduct | Users | `/users`, `/users/{id}`, `/users/{id}/balance-record`, per-user ledgers | Reveal phone, rename, phone block, balance override | `users.read`, `users.manage` |
| | Behaviour | `/users`, `/behaviour`, `/intervention-cases` | Restore, keep restricted | `behaviour.read`, `behaviour.manage` |
| | False UTR & Penalties | `/false-utr-incidents`, `/penalties` | Set, no penalty, settle, reverse | `penalties.manage` |
| | Referrals | `/users`, `/referrals`, `/referral-accountability` | Decide case | `referrals.read`, `referrals.manage` |
| Content | Moderation | `/products`, `/products/{id}`, `/listings` | Decide | `products.read`, `moderation.manage` |
| | Product Reports | `/reports` | Escalate or close | `reports.manage` |
| | Reviews | `/reviews` | Hide, unhide | `reviews.manage` |
| | Fraud & Risk | `/fraud`, `/risk-reviews` | Decide risk review | `fraud.read`, `fraud.manage` |
| Customer Care | Customer Care | `/support`, `/support/tickets/{id}` | Reply, edit reply, status, priority | `support.read`, `support.manage` |
| | Message Box | `/alerts`, `/broadcasts`, `/notification-templates` | Alert, revise, broadcast | `notifications.manage` |
| Control | Record an Adjustment | `/adjustments`, `/private-overrides` | Adjust, hide, unhide, override actions | `adjustments.read`, `adjustments.manage`, `private_overrides.manage` |
| | Rewards | `/reward-policy`, `/reward-overrides`, `/rewards`, `/commissions` | Publish rate, override, revoke | `rewards.read`, `reward_policy.manage`, `reward_overrides.manage` |
| | Staff | `/admins`, `/invitations` | Invite, revoke, approve, suspend, restore | `staff.read`, `staff.manage` |
| | Audit Log | `/audit`, `/audit/verify` | None | `audit.read` |
| | Configuration | `/config` | Feature flag, capacity model | `config.read`, `feature_flags.manage`, `config.manage` |
| Account | My Account & Security | `/auth/session`, `/auth/devices`, `/auth/sessions`, `/auth/alerts`, `/recovery` | Password, device revoke, sign out everywhere, cancel recovery | Signed in |

**Moderation stays separate.** It is the approval queue for new products (`moderation_status`). Product Reports are complaints about published products, handled through `/reports/{case_id}/action`.

**Moved out of the sidebar.** Licences and Owned Things are tabs on a user. Private overrides open from a user's balance, and their records live in Record an Adjustment.

**Balance.** The server's value is selling capacity, a listing limit and never cash. The profile shows `capacity.recorded_total`, which excludes private overrides. Selecting it opens the controlled change, which reads the effective total from `/private-overrides/users/{id}/capacity` after step-up, then applies the audited private override (D-084), a signed delta recorded in its own chain. The result before confirmation is a labelled preview; the confirmed figure is the server's. It is separate from a recorded adjustment, which appears in the user's Balance Record.

## Step-up

The server decides. A read that needs step-up shows an explanation and a **Verify** button; the app never opens a dialog by itself for a read. A write asks once and retries with the same idempotency key. Simultaneous requests share one dialog. The Audit Log shows the state from `step_up_valid_until`. Chain integrity is a separate check with its own result.

## Backend gaps (documented, not faked)

| Request | Finding | Result |
|---|---|---|
| A list of all freezes with reason, creator and date | No such endpoint | Users, orders and listings are listed by status. Reasons show on a user's restrictions |
| Settlement and referral-code freeze lists | No list endpoint | The freeze action accepts these by ID; no list is shown |
| Flag an order as suspicious | No endpoint | Not shown. Open review and false UTR are the real actions |
| Dismiss a review | No separate operation | Cases are decided, or orders cancelled, through existing actions |
| Order text search | Filters by user and status only | Those two filters |
| Referral search by phone or code | `/referrals` needs a referrer ID | Search users by ID or username, then open their referrals |
| Ticket assignment | No field or endpoint | Not shown |
| Recent activity on Dashboard | Comes from `/audit`, which needs step-up | Shown after verification |
| Counts of orders needing attention and open reports | `/dashboard` has no such field | Live lists of the five newest, never an estimated number |
| A freeze's own reason, creator and expiry | Not on list rows; freezes have no expiry | A user's restrictions and an order's history show them on the full record |
| Delivery state on an order | Not in the order contract | The buyer's Licences and Owned Things tabs |
| A user's full phone number in a payment case | Cases carry user IDs only | Opens the user; the number needs the audited reveal |
| Ticket attachment viewing | No staff read route | Type, status and size only |
| Column sort on the server | No sort parameter | Headers sort the loaded rows |
| Phone number in lists | Only the last four digits | Full number through the audited reveal |
| User-side Message Box history | No staff read route | Alerts and broadcasts only |

New endpoints for these need a separate owner decision. None is added here, and the redesign has no migration. Practical testing led to one backend bug fix (D-107 item 10).

## Eligibility

Forms appear only for records in a state the server accepts, mirroring its rules: for example, a closed case offers no decision and a frozen order offers Unfreeze. This is a convenience, not a control. `admin-api` still refuses an ineligible action, and the app shows that refusal instead of success.

## Code layout

| File | Contents |
|---|---|
| `lib/design/theme.dart`, `lib/design/widgets.dart` | Palette, type, and the shared components |
| `lib/features/shell.dart` | Sidebar, rail, drawer and the nested navigators |
| `lib/features/dashboard_page.dart` | Dashboard |
| `lib/features/generic_pages.dart` | Generic workspace, lists, forms, step-up panel |
| `lib/features/record_pages.dart` | Order, payment case and ticket |
| `lib/features/user_pages.dart` | User, balance change, Behaviour, Referrals |
| `lib/features/control_pages.dart` | Freezes, Adjustment, Audit Log, Configuration, Rewards, Message Box |
| `lib/features/catalog.dart` | Every operation as data; the contract tests read it |

`test/catalog_test.dart` proves every column, filter and form field against the OpenAPI contract.
