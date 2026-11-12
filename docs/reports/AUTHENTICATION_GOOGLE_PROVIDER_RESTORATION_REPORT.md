# Customer authentication: Google/Firebase restoration report

**Date:** 2026-11-12. **Decision:** D-133 (the owner's corrected "selective restoration"). **Branch:** prepared on the local `feature/p12-customer-auth-msg91` at `84d53c8` (= `develop` = `origin/develop`); committed on `feature/p12-customer-website-firebase-auth` for CI only (§11).

**Not done:**
- nothing merged into `develop` or deployed (committed and pushed to a feature branch only, so GitHub CI runs; §11);
- no real SMS sent;
- no MSG91 call, purchase or DLT registration;
- no Firebase, Google Cloud, billing or IAM change;
- no Firebase user or customer data touched.

*Written for the owner.*

---

## 1. What was found (Phase 1, read-only)

| Check | Finding |
|---|---|
| Git | All MSG91-era work was **uncommitted** on the local branch `feature/p12-customer-auth-msg91` (HEAD `84d53c8`, the same as `develop` and `origin/develop`). No commit or remote branch mentions MSG91. |
| Changed tracked files | 30: backend auth, settings and models; the OpenAPI file; the app's sign-in code and tests; docs |
| New files | 30: the `customer_auth` package (passwords, codes, the **MSG91 Flow adapter**, spend caps), the website, migration 0029, app password/forgot pages, tests, reports |
| **MSG91 integration** | `customer_auth/sms.py`: the Flow adapter calling `control.msg91.com/api/v5/flow`, the Authkey read from Secret Manager `msg91-authkey`. Settings `STRADING_CUSTOMER_SMS_PROVIDER` and `STRADING_MSG91_*` (off by default). Tables `phone_otp_challenges` and `sms_spend_counters` (migration 0029). No new package dependency. |
| What it had disrupted | The **Android app's** Firebase phone-code sign-in and in-app registration were **replaced** by phone + password. The backend refused phone-code sign-in for accounts with a password. |
| DEV deployment | Untouched. All services run `84d53c8` (revision 00011, 100 %). No MSG91 or customer-SMS setting on Cloud Run. **No `msg91-authkey` secret.** The database is at 0028 (0029 was never in any image). Identity Platform: phone sign-in on, 4 fictional test numbers, SMS region allowlist `IN`. |
| Super Admin | `staff/`, `admin_api/`, `super-admin-mobile/`, `admin-web/` and `infra/`: **no changes** |
| Firebase users, accounts, sessions, data | Untouched. No cloud write was made. Tests used throwaway local databases. |

## 2. Backup (before any edit)

Location: **`D:/STrading-dev-local/backups/d131-customer-auth-msg91-2026-11-12/`** (outside Git, on your PC).

| File | Contents |
|---|---|
| `tracked-changes.patch` | Every change to existing files (`git diff --binary`) |
| `untracked-files.tar` | All 30 new files: passwords, website, Forgot Password, migration 0029, MSG91 adapter, tests, reports |
| `base-commit.txt`, `git-status.txt` | The base commit and the status at backup time |
| `docs-after-park-2026-11-12.patch` | The docs as they were between your two decisions |
| `SHA256SUMS` | `9eb058e6…` (patch), `257b5598…` (tar) |
| `README.txt` | How to restore |

**Verified readable:** applying the patch to a clean copy of `84d53c8` and extracting the tar rebuilt the complete work: the customer_auth package, the website, migration 0029 and the D-131 decisions. Nothing was deleted from the backup.

## 3. What was restored: the Android customer app (exactly `84d53c8`)

Each file was restored individually with `git restore --source=HEAD -- <file>`. No blanket restore, reset or clean was used.

**App code:**
- `mobile/lib/features/auth/application/sign_in_controller.dart`: phone → Firebase code → username registration;
- `mobile/lib/features/auth/presentation/sign_in_page.dart`;
- `mobile/lib/features/auth/data/auth_repository.dart`;
- `mobile/lib/features/auth/application/auth_route_guard.dart`;
- `mobile/lib/app/routes.dart`, `mobile/lib/app/router.dart`;
- `mobile/lib/core/network/api_paths.dart`;
- `mobile/lib/design/components/inputs.dart`;
- `mobile/lib/features/my/presentation/my_page.dart`.

**App tests:**
- `mobile/test/features/auth/auth_fakes.dart`, `auth_pages_test.dart`, `sign_in_flow_test.dart`;
- `mobile/test_e2e/auth_e2e_test.dart`, `home_buy_e2e_test.dart`, `sell_e2e_test.dart`, `team_my_e2e_test.dart`.

**Removed from the app (in the backup):**
- `mobile/lib/features/auth/presentation/forgot_password_page.dart` and `mobile/lib/features/my/presentation/password_page.dart`;
- `mobile/test/features/team_my/password_page_test.dart`, `mobile/test_e2e/legacy_account.dart`.

**Result:** `git diff 84d53c8 -- mobile super-admin-mobile admin-web infra .github` is **empty**. The app is byte-identical to the deployed, tested version:
- Firebase phone-code sign-in, in-app registration, backend sessions and logout, exactly as before;
- no password sign-in in the app.

**Also restored to `84d53c8`, then changed only where the website needs it (§4):**
- `backend/src/strading/auth/service.py`, `core/config.py`, `api/main.py`, `db/models/__init__.py`;
- `backend/openapi/api-v1.json`;
- `backend/tests/integration/test_migrations.py`.

**Restored and kept unchanged:**
- `backend/src/strading/db/models/identity.py` (no `PHONE_OTP` provider);
- `notifications/projector.py`, `templates.py`.

**The rule that blocked phone-code sign-in for password accounts is not restored**, so no customer can be locked out of the app.

## 4. The website: preserved and rewired to Google/Firebase

**Brought back from the backup:**
- `customer_auth/passwords.py`, `common_passwords.txt`, `__init__.py`;
- `public_site/index.html`, `site.css`, `app-icon.png`, `__init__.py`;
- `api/routes/public_site.py`;
- `db/models/customer_auth.py`;
- migration `0029`;
- the tests `test_customer_passwords.py`, `test_public_site.py`, `test_customer_auth_isolation.py` and `integration/test_customer_credentials_grants.py`.

They were then changed as follows.

| Part | Change |
|---|---|
| `public_site/site.js` | **Rewritten** for the official Firebase web SDK 12.19.0 (pinned; the admin web's version): `RecaptchaVerifier` (invisible reCAPTCHA), `signInWithPhoneNumber`, `ConfirmationResult.confirm()`, then `getIdToken()` and an immediate `signOut()`. In-memory persistence. Sends only the ID token to `/v1/web/auth/*`. Loading, success and failure states, with Firebase error codes mapped to calm messages. |
| `public_site/index.html` | An earnings disclaimer under the heading ("an upper limit, not a promise … never guaranteed"); the footer says "not an investment or earning scheme". **"Join Our Community"** Telegram box (placeholder text, no link). "Login" labels. reCAPTCHA slot. Forgot Password text rewritten (the app keeps working by SMS code; a reset needs support and identity checks). |
| `public_site/site.css` | Disclaimer, loading spinners, desktop width, and a fix so `hidden` always hides (found by the browser check). |
| `api/routes/public_site.py` | The CSP now allows only Firebase Phone Authentication's origins: the pinned SDK on `www.gstatic.com/firebasejs/12.19.0/`, reCAPTCHA scripts and frames, the project's auth domain, and Google's identity endpoints. Still no inline code, no eval, no framing. |
| `customer_auth/service.py` | **New**: the Firebase-token website flows (§5) |
| `api/routes/customer_auth.py` | **New**: `/v1/web/auth/config`, `register/verify-phone`, `referral-preview`, `register`, `sign-in`. No app password routes. |
| `auth/service.py` | The account-creation step moved into a shared `create_account` (no behaviour change for the app), plus small helpers: `verified_phone`, `user_by_phone_hash`, `referral_signals`, `limit_ip` |
| `core/config.py` | `public_site_enabled` (off), `public_site_firebase_api_key`, `_auth_domain`, `_app_id` (public identifiers), `web_phone_token_max_age_seconds` (300), `web_sign_in_limit_per_phone_per_hour` (10), `customer_apk_download_url` (unset) |
| `api/main.py`, `db/models/__init__.py` | Wiring |
| OpenAPI `api-v1.json` | 5 paths added; **no existing path or schema changed**. `admin-api-v1.json` unchanged. |
| Tests | New `integration/test_customer_web_auth.py` (Firebase emulator tokens). `test_public_site.py`, `test_customer_auth_isolation.py` and the grants test rewritten. The route lists in `test_auth_sessions.py`, `test_openapi.py` and `test_read_limit_coverage.py` now include the 5 public website routes. |

**Not brought back:**
- `customer_auth/sms.py` (MSG91), `otp.py`, `spend.py`;
- the app password routes;
- the `PHONE_OTP` provider;
- the "Password changed" alert;
- the legacy sign-in switch;
- the MSG91 and password-app tests.

They remain in the backup.

## 5. Website authentication: how it works now

1. The page loads the public Firebase web configuration of the **existing** project from `/v1/web/auth/config`. Without it, the page says registration opens soon.
2. **Send code:**
   - invisible reCAPTCHA (Google's app verification), then `signInWithPhoneNumber(+91…)`;
   - **Google sends the SMS**, India only, under Google's limits;
   - resend after 60 s.
3. **Code typed:** `confirm(code)` gives a Firebase ID token, and the browser signs Firebase out at once.
4. **Backend** (`/register/verify-phone` or `/sign-in`):
   - verifies the token with the app's own verifier: signature, the STrading project, provider `phone`;
   - requires a sign-in **at most 5 minutes old**;
   - takes the phone **only from the token**.
5. **Registration:**
   - new phone only; an existing phone gets "already exists, please log in", never a second account;
   - single-use ticket, then the referral preview (masked referrer, explicit confirmation), then username, password and confirmation (all checked on the server);
   - one transaction; the account keeps `FIREBASE_PHONE` and the same Firebase UID as the app.
6. **Login:**
   - a Firebase-verified phone plus the website password;
   - the same answer for a wrong password and an unknown number;
   - an app-only account is told it has no website password;
   - 10 tries per phone an hour.
7. **Success:** the app download option ("available soon" until a signed APK exists). **No browser session or cookie.** Your instruction to "create or reuse the backend session" is met by the existing app session after the customer installs the app. A browser session would add cookie and CSRF exposure with no current use.
8. **Forgot Password:** an explanation only. **There is no reset endpoint.** An SMS code alone never sets or resets a password for an existing account (recycled numbers), so recovery needs your design decision (Q-072).

## 6. Migration 0029

- **Status:** kept and **reduced to `core.user_passwords`**.
- Never applied to any database and never committed, so editing it is safe. It follows 0028, and nothing depends on it.
- **Removed from it:**
  - `phone_otp_challenges` and `sms_spend_counters` (MSG91-only, now unreferenced; a test proves they don't exist);
  - the `PHONE_OTP` identity provider (website accounts use `FIREBASE_PHONE`).
- **Grants:** only the customer API reads or writes hashes; reporting sees only when a password was set; staff and admin roles have no access.
- The downgrade refuses while passwords exist.
- Tests: upgrade → downgrade → upgrade, and every revision reversible.

## 7. Tests and exact results (Linux test image and Flutter on this PC; no real SMS anywhere)

| Suite | Result |
|---|---|
| New website tests (registration, referral and tampering, duplicates and concurrency, Firebase token checks, login, app-only accounts, limits, no reset endpoint, grants) | **22 passed** (integration, real PostgreSQL) |
| Website serving, passwords, isolation and no-MSG91 tests | **29 passed** |
| Android auth, sessions, capabilities, Super Admin auth/Android/authorization/bootstrap/TOTP, destinations, migrations | **132 passed**, plus 1 route-list test updated for the 5 new public routes, then **17/17** for that file |
| All backend unit tests | **1,022 passed**, 10 skipped |
| Full backend suite on this PC (1,693 tests, 51 min) | **1,632 passed, 12 failed, 39 errors** (see below: this PC's test setup, not the code) |
| Re-runs on their own | The 8 files with the 12 failures: 131 passed, 2 failed, 1 error, all different tests from the first run. Those 2 alone: **2 passed**. Website tests alone: **19 passed**. |
| **Same files on the untouched deployed code `84d53c8`**, run the same way on this PC | **4 failed, 11 passed, 22 errors**: the same failure pattern. That code passed GitHub CI completely (1,619 passed). |
| ruff, ruff format, mypy strict (405 files), bandit, semgrep (`p/python`, `p/security-audit`), gitleaks | **all clean** |
| OpenAPI freshness | both files up to date; **the admin file is unchanged** |
| Customer app (identical to `84d53c8`): `flutter analyze`, `dart format`, `flutter test` | no issues, clean, **544 passed** |
| Super Admin app: `flutter test` | **128 passed** |
| Responsive check (headless Chrome at 360, 390 and 1366 px) | Correct layout, no sideways scrolling. One bug found and fixed (the empty referral confirmation was visible). |

**Why some tests fail only on this PC:**
- The backend tests run inside a Linux container on Windows, and the test fixtures assume a native Linux machine, as in GitHub CI.
- **ClamAV:** the test virus scanner is started with a config file bind-mounted by a path that only exists on Linux. Docker on Windows refuses to start it (`400 Bad Request`), which errors every test that needs it: media worker, product uploads and the P4 listing chain. Mounting the repository at Docker Desktop's host path fixes this.
- **Storage:** the fake Cloud Storage server is reached at `127.0.0.1`, which inside a container is the container itself. Host networking did not fix it.
- **Timing:** a few order and review tests fail intermittently under the load of the full run, and pass on their own.

**None of the failing files changed** except my website file, whose tests pass alone. The same failures appear on the untouched deployed code. **GitHub CI on Linux is the authoritative full run.** It needs a push, which waits for your approval.

**What these prove:**
- **Android:** OTP sign-in and registration, backend session creation and logout, rate limits and nonce rules (existing suites).
- **Website registration:** works with a Firebase-verified phone; an existing customer gets no second account; 3 parallel registrations create exactly 1 account; weak passwords and mismatches are refused while the ticket survives; a ticket works once.
- **Firebase tokens:** another project's, a non-phone provider's, expired, forged and stale (over 5 minutes) tokens are refused, and the phone comes only from the token.
- **Referral:** a confirmed referral is recorded; invalid, forged and other-phone confirmations are refused.
- **Website login:** works with the correct password; a wrong password and an unknown number get the same answer; app-only accounts are never blocked from the app; per-phone limit; no reset endpoint.
- **Isolation:** customer and Super Admin code never import each other; the admin API is identical with any website settings; the Super Admin phone step accepts only its Firebase token.
- **No MSG91:** no source file, setting, route or table refers to MSG91.

**No real SMS was sent.** Tests use Firebase-emulator tokens and fakes. MSG91 was never called. No Firebase test number was used live.

## 8. Cost and abuse protection (Phase 3; review only, nothing changed)

1. **Price:**
   - Identity Platform SMS to India costs **$0.07 (₹6.67) per SMS** plus 18 % GST.
   - **"The first ten SMS that you send per day are not billed"**, per project ([Identity Platform pricing](https://cloud.google.com/identity-platform/pricing), checked 2026-11-11).
2. **What sends an SMS:**
   - app sign-in or registration on a new phone, after logout or after reinstall: 1 each;
   - each resend: 1 (the app allows a resend after 30 s; the website after 60 s);
   - the ₹5,000+ listing check (your pending decision): 1;
   - **each website code request: 1.**
   - **No SMS for** app opens, valid sessions, payment destinations (D-130) or Super Admin step-ups (TOTP).
3. **Limits that exist today:**
   - backend `/v1/auth/start`: 5 per phone an hour and 300 per IP an hour;
   - step-up: 10 per user an hour;
   - website: per-IP limits, and login 10 per phone an hour;
   - Google: 150 verification requests an hour, 50 SMS a minute and 500 an hour per IP, and 900 SMS a minute per project ([Firebase limits](https://firebase.google.com/docs/auth/limits)).
4. **App verification:**
   - **Android:** Firebase checks the registered app through Play Integrity, using both apps' SHA-1 and SHA-256, with reCAPTCHA as the fallback.
   - **Website:** reCAPTCHA.
   - **Not enabled:** reCAPTCHA Enterprise SMS fraud protection.
   - The backend's own Play Integrity check is a stub in DEV (Q-064/Q-066).
   - The Firebase API keys are not yet restricted (your pending decision).
5. **India only:** Identity Platform's SMS region policy is allowlist-only `IN` (live and in Terraform). The backend also refuses non-Indian numbers. The app can't override either.
6. **Monitoring actual SMS:**
   - Cloud Monitoring metrics `identitytoolkit.googleapis.com/usage/sent_sms_count`, `…/verification_sms_count` and `…/blocked_sms_count` (they exist in the DEV project);
   - the Firebase console's Authentication **Usage** tab;
   - the billing report filtered by the SKU "SMS messages sent in Region IN".
7. **Budgets:**
   - DEV has ₹5,000 with alerts at 50 %, 80 % and 100 %, and at 100 % of forecast. **A budget only alerts: it never stops spending.**
   - More can be created in Billing → Budgets & alerts, or by a Terraform plan with your approval.
8. **Tightening without breaking login** (your decision; not applied):
   - backend per-phone start limit 5 → 3 an hour;
   - app resend delay 30 s → 60 s;
   - a log-based alert when `sent_sms_count` exceeds, for example, 10 a day (the free allowance).

   I found no verified Identity Platform setting that caps SMS per day; the realistic hard stops are the region policy, the limits and switching phone sign-in off in an emergency.

## 9. Firebase Console steps still needed from you (for the website; I changed nothing)

1. **Authorised domains:**
   - Firebase console → project **strading-dev-uniqueid** → Authentication → **Settings** → **Authorized domains** → **Add domain**: `firsttracker.in`.
   - To test in DEV before the domain is live, also add the DEV API host serving the site: `api-14537563512.asia-south1.run.app`.
2. **Web app config:**
   - Project settings → General → **Your apps** → **Add app → Web** (nickname "STrading website"; no Hosting needed), **or** use an existing Web app.
   - Copy `apiKey`, `authDomain` (`strading-dev-uniqueid.firebaseapp.com`) and `appId`. These are public identifiers, not secrets; you may send them to me, or I'll take them from the console with your approval.
3. **Restrict the browser key:**
   - Google Cloud console → APIs & Services → Credentials → that key → **Application restrictions: Websites**: `https://firsttracker.in/*` (plus the DEV host while testing).
   - **API restrictions:** Identity Toolkit API (and Token Service API).
   - This ties into your pending API-key decision.
4. **Phone provider:** already enabled (Authentication → Sign-in method → Phone). Leave as is. The 4 fictional test numbers work only in DEV.
5. **Later, with my Terraform plan for your approval** (not done):
   - DEV settings `STRADING_PUBLIC_SITE_ENABLED=true` and the three `STRADING_PUBLIC_SITE_FIREBASE_*` values;
   - a DEV deploy.

**Super Admin Firebase settings:** don't change anything. The website needs nothing from them.

## 10. Remaining manual actions and decisions

1. **MSG91:** disable the unused Authkey in the MSG91 dashboard if you like. Nothing in STrading uses it.
2. **Q-077:** the Firebase steps in §9.
3. **Q-072:** the password recovery design. Until then, Forgot Password only explains.
4. **C-017:** a legal review of "Earn up to ₹10,000/day" (now with a disclaimer).
5. **Q-074:** the username field on the website (kept for D-043).
6. **Q-075:** the Telegram link and the APK download.
7. **Q-076:** referral fraud re-check at the first app sign-in.
8. **Q-078:** website SMS cost and optional reCAPTCHA SMS defense.
9. **Before review:** your review of this branch; then commit, push and deploy only on your word.
10. **Still pending from before:** the ₹5,000 listing check, the destination cooldown, the bootstrap, the Firebase API key restrictions, and Play Integrity.

## 11. Pre-commit review (owner's go-ahead for a feature-branch commit and CI run)

| Check | Result |
|---|---|
| Every tracked and untracked change read again | 33 files committed. The cost review (`AUTHENTICATION_PROVIDER_COST_OPTIMISATION_REVIEW.md`) is kept on this PC, uncommitted: it is not part of the restoration and nothing links to it. |
| Backup | Both SHA-256 sums match. The patch applies cleanly to a fresh copy of `84d53c8`, and the archive holds all 30 files, including the MSG91 adapter. |
| Android, Super Admin, infrastructure | `git diff 84d53c8` is empty, with no new files, for `mobile/`, `super-admin-mobile/`, `admin-web/`, `infra/`, `.github/`, `staff/`, `admin_api/`, the admin OpenAPI file, the Dockerfile, compose, `pyproject.toml` and `uv.lock`. |
| MSG91 | No source file, migration, setting, route, workflow or infrastructure file mentions it. Only tests that prove its absence, and the decision history, do. No `msg91` secret exists in DEV. |
| Firebase and Google Cloud (read only) | Identity Platform is unchanged: phone on, 4 test numbers, allowlist `IN`, authorised domains only `localhost` and the default `firebaseapp.com`. All four DEV services are still on revision 00011. The Cloud Build API is disabled. |
| Push safety | `deploy-dev` runs only when `develop` is pushed. A `feature/**` push runs only the test, lint, security, container-build (not pushed), media-e2e, admin-web, secret-scan and both Flutter workflows. Rollback is manual only. There is no STAGING deployment workflow, and no Cloud Build trigger can exist. |
| Review fix | The website now asks for a new code when the server refuses the phone check after Firebase accepted the code, instead of leaving the code field locked (`site.js`, syntax-checked with Node 22). |
| Follow-up (D-133 item 9) | A future account purge must also delete the account's `core.user_passwords` row. Today website login refuses deleted accounts. |

**Local checks repeated (Linux test image; Flutter on Windows):**
- ruff format, ruff, mypy strict (405 files), bandit, semgrep (`p/python`, `p/security-audit`): clean.
- gitleaks (backend, docs, CLAUDE.md): no leaks.
- OpenAPI freshness: both files up to date.
- Hook checks on the 33 files (size ≤ 512 KB, merge markers, JSON, private keys, end of file, whitespace, LF): clean.
- **Backend unit tests:** 1,022 passed, 10 skipped.
  - Every skip is in `tests/e2e/test_media_pipeline_e2e.py`, which needs the running media stack (`docker compose --profile media up`).
  - CI runs that stack in its `media-e2e` job.
- **Integration suites** (website, password grants, app sign-in and sessions, capabilities, single session, Super Admin sign-in, Android admin, authorisation, bootstrap, TOTP, recovery, IAP, destinations, migrations):
  - first run: 181 passed and 1 error, an `asyncio` timeout while the Flutter tests ran in parallel;
  - re-run alone: **182 passed**.
- **Customer app:** analyze clean, **544 passed**. **Super Admin app:** analyze clean, **128 passed**.

**The full local suite (§7)** is not repeated. Its failures and errors are the environment-dependent fixtures listed there: the ClamAV bind mount, fake Cloud Storage reached at `127.0.0.1` from inside a container, and timing under load. The deployed code shows the same pattern, and the files involved are unchanged. **GitHub CI on Linux is the authoritative full run.** Its result is reported to the owner and recorded in the next commit.

## 12. GitHub CI results (commit `5d805a3`)

All results below are for commit `5d805a3c220d9fed52de5c4a952e10eab5eb40fd` on `feature/p12-customer-website-firebase-auth`, from the push of 2026-11-12.

| Workflow | Run | Result |
|---|---|---|
| backend-ci | https://github.com/SudeepSahoo491/STrading/actions/runs/43214167219 | **Success.** 1,683 passed, 10 skipped, 91 % coverage. All jobs passed: lint-type, test, security, semgrep, container-build, media-e2e, admin-web, secret-scan. **deploy-dev skipped.** |
| flutter-ci | https://github.com/SudeepSahoo491/STrading/actions/runs/43214167013 | **Success.** 544 tests passed, analyze clean. |
| super-admin-ci | https://github.com/SudeepSahoo491/STrading/actions/runs/43214167003 | **Success.** 128 tests passed, analyze clean. |

**What this confirms:**
- The full backend suite passes on Linux. The local failures in §7 came from this PC's test setup, not the code.
- **The feature branch did not deploy.** `deploy-dev` runs only on a push to `develop`, and it was skipped. There is no STAGING deployment workflow, and the Cloud Build API is disabled in the DEV project.
- **DEV is still on revision 00011 for all four services** (`api`, `admin-api`, `jobs-worker`, `media-processor`; checked read-only after CI finished).
- **No Firebase, Google Cloud, IAM, Terraform or Super Admin configuration was changed. No SMS was sent.**
- The review fix and the D-133 item 9 follow-up (a future account purge must delete `core.user_passwords`) are documented in §11 and in DECISIONS.md.

**Still not done:** no merge into `develop`, no deployment, no migration on any shared database. Each waits for the owner's approval.
