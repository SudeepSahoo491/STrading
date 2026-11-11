# Phase 12: authentication and SMS cost review (DEV)

**Date:** 2026-11-11. **Scope:** DEV code and configuration only.

**Not done (each needs your separate approval):**
- no Terraform applied;
- no bootstrap token issued;
- no Super Admin bootstrapped;
- no real SMS sent;
- no STAGING or production change.

*Written for the owner.*

## 1. Every operation that sends an SMS today, and the proposal

Real SMS is sent only when a **real** phone number signs in or steps up. The four fictional DEV numbers (`+919999000001`–`04`) never send an SMS and cost ₹0.

| # | Operation (where) | Before | After this change | SMS impact | Security note |
|---|---|---|---|---|---|
| 1 | Customer sign-up / sign-in (`/v1/auth/start` + `/verify`) | Phone OTP | **Unchanged**: phone OTP | 1 SMS per sign-in on a new phone, after a logout or a reinstall | The only proof of the account's phone (D-044) |
| 2 | Opening the app with a valid session, browsing, estimates, balances, history | No OTP (rotating refresh token, D-099) | Unchanged | 0 | Proven by a test (§4) |
| 3 | **Payment destination** add / remove / reactivate (`/v1/payment-destinations`) | **SMS step-up** (D-062/D-064) | **No SMS** (D-130). Still requires the seller's own session, `can_sell` on an active account, Play Integrity, ownership checks and an Idempotency-Key. Audited with masked values; **security alert to the owner** | −1 SMS per change | See §2 (the main risk) |
| 4 | Listing at **₹5,000 or more** (create, price change, publish; `listing.step_up`) | SMS step-up | **Unchanged: your decision** (not in your list) | 1 SMS per such action (one step-up covers 5 minutes of such actions) | Protects high-value listings from a stolen session |
| 5 | Super Admin login (D-082: password, phone, Google, authenticator) | Phone OTP each login | **Unchanged** (your instruction) | 1 SMS per login (at most about 2 a day: the session lasts 12 h) | One of the four factors |
| 6 | Super Admin privileged actions (adjustments, overrides, payments, refunds, users, configuration…) | **Action password + authenticator (TOTP)**, D-121 | **Unchanged**: already **no SMS** | 0 | Verified server-side; proven by a new test |
| 7 | Super Admin bootstrap / invitation / recovery / phone change | Phone OTP (+ both Gmails, authenticator) | Unchanged | 1 SMS each (rare) | Account-takeover protection |
| 8 | Password reset / username recovery (Super Admin) | Phone or Gmail method (D-120) | Unchanged | 0 with the Gmail method | |

## 2. The security trade-off you accepted for payment destinations

The SMS step-up existed for **one real reason**: if someone steals a seller's *signed-in* phone or session, they could add their own bank account and receive buyers' payments.

**Without it, these protections remain:**
- the attacker must hold the seller's live session, which is device-bound with one active session per account (D-076);
- Play Integrity checks the device;
- each change appears in the audit trail, with masked values;
- **the owner is alerted at once** in the Message Box: "A payment destination on your account was added, removed or reactivated…";
- **a running order never changes**: its payment instruction is frozen at order time;
- destinations used by three different buyers' complaints within an hour pause automatically (D-062).

**The residual risk:** the alert arrives on the same phone the attacker may hold.

**Optional stronger safeguards (your decisions; not built, so as not to invent rules):**
- a **cooldown** (for example, a new destination can't receive orders for 24 hours);
- a Customer Care alert for destination changes within minutes of a new-device sign-in.

## 3. Official prices and your cost cases (corrected 2026-11-11)

**Your decision (2026-11-11):** keep Firebase Authentication with Google Identity Platform. Don't migrate to plain Firebase Authentication.

**Correction:** an earlier version showed a "Firebase Auth price list" with 10,000 free SMS a month, then ₹0.95. That came from an old Cloud Billing Catalog entry and is **not current**.
- **Firebase pricing:** phone authentication is "Billed per SMS sent" at the Identity Platform rates.
- **Firebase Authentication limits:** phone SMS is available on the "Pay as you go (Blaze) plan only". Without Identity Platform there is a **3,000 SMS per day** cap; with it, "No limit".
- **Plain Firebase Authentication would not lower the price.** It would only add the cap.

**Official price** ([Identity Platform pricing](https://cloud.google.com/identity-platform/pricing), checked 2026-11-11):
- "The first ten SMS that you send per day are not billed."
- India (IN) costs **$0.07 per SMS**. In INR, the Cloud Billing Catalog lists **₹6.6661** per SMS, before 18 % GST.
- The 10 free SMS are **per project per day**, shared by everyone: customers, the Super Admin, resends and failed attempts.
- Monthly active users are free up to 50,000.

| Case | SMS / month | Free (10/day) | Billed | Cost / month | With 18 % GST |
|---|---|---|---|---|---|
| 1 Super Admin login per day, no other SMS | 30 | 30 | 0 | **₹0** | ₹0 |
| 2 Super Admin logins per day, no other SMS | 60 | 60 | 0 | **₹0** | ₹0 |
| 100 customer sign-ins per day | 3,000 | 300 | 2,700 | **₹17,998** | ₹21,238 |
| 1,000 customer sign-ins per day | 30,000 | 300 | 29,700 | **₹1,97,983** | ₹2,33,620 |

**How to read the table:**
- "Sign-ins" are SMS sign-ins on a new phone, after a logout or after a reinstall. App opens send no SMS.
- Once customers use more than 10 SMS a day (production), each Super Admin login SMS costs ₹6.67.
- Fictional test numbers send no SMS and cost ₹0.

**Ways to lower the cost:**
1. **Send fewer SMS** (in place): no SMS on app open, and no SMS for payment destinations (D-130).
2. **Listing check at ₹5,000 or more:** your decision; see §3B.
3. **Later, a DLT-registered Indian SMS gateway or WhatsApp OTP:**
   - not verified; market prices are roughly ₹0.15–0.30 per message;
   - it needs TRAI DLT registration (entity, sender ID, template), our own carefully tested OTP verification, a security review, verified pricing and a migration plan;
   - it would be a separate project needing your approval. Nothing is built.

## 3A. SMS security and abuse protection (DEV, checked 2026-11-11, read-only)

| Protection | State in DEV | Evidence |
|---|---|---|
| **SMS region policy** | **On: allowlist-only, India (`IN`) only.** SMS can't be sent to any other country, which blocks international SMS-pumping fraud. Already in Terraform and live; **no change needed.** | Identity Platform config `smsRegionConfig.allowlistOnly.allowedRegions = ["IN"]`; `infra/terraform/modules/environment/iap_identity.tf` |
| Fictional test numbers | DEV only (4 numbers); no SMS is sent. STAGING and production get none. | Terraform `var.env == "dev"` |
| App verification before an SMS | Firebase's own check: on Android, the request must come from the registered app (package plus SHA-256 certificate, via Play Integrity), with reCAPTCHA as the fallback. Other requests get no SMS. | Firebase Android SDK behaviour; both apps registered with SHA-1 and SHA-256 |
| Google's built-in limits | Per IP address: 150 verification requests an hour; 50 SMS a minute and 500 an hour. Per project: 900 SMS a minute. Per phone number: a limit exists, but Google doesn't publish it. | [Firebase Authentication limits](https://firebase.google.com/docs/auth/limits) |
| Backend limits on `/v1/auth/start` | 5 per phone number an hour, and 300 per IP an hour. These limit sign-in attempts at our server, but the SMS itself is requested from Google by the app, so the Google limits above are what limit SMS. | `auth/service.py`, `core/config.py`; the per-IP limit was proven live (300, then 429) |
| reCAPTCHA Enterprise **SMS defense** (toll-fraud risk scoring) | **Not enabled** (`recaptchaConfig` is empty). | Identity Platform config |
| Authentication request logging | **Off** (`monitoring.requestLogging` is empty). | Identity Platform config |
| Budget alert | ₹5,000 for DEV, with alerts at 50 %, 80 % and 100 %; SMS charges count toward it. | Terraform budget |
| Firebase API keys | **Not restricted yet**, so anyone holding the key can call the API. App verification still applies. | Your pending decision (§6, item 4) |

**Nothing was weakened or changed.** These strengthenings are proposals only; none is applied:
- **Restrict the Firebase API keys** to the two Android apps (your pending decision).
- **Turn on Identity Platform request logging**, so that SMS abuse is visible. The cost is a few rupees a month in DEV.
- **Look at reCAPTCHA Enterprise SMS defense before STAGING.**
  - It needs the reCAPTCHA Enterprise API, its own pricing check, and app support checked first.
  - If it's turned on before the apps support it, real users could be blocked from signing in.

## 3B. The listing check at ₹5,000 or more (kept; for your final decision)

**What it does:** creating, re-pricing or publishing a listing at ₹5,000 or more needs a fresh phone OTP (`listing.step_up`, D-064). One check covers 5 minutes of such actions.

**Cost:** at most one SMS per such listing session, ₹6.67 after the 10 free SMS a day.
- Example: 10 high-value listing sessions a day ≈ 300 SMS a month ≈ ₹2,000.
- Within the free allowance, it costs ₹0.

**Security, now more important after D-130:**
- Payment destinations no longer need an SMS.
- So, for someone holding a stolen signed-in phone or session, this check is the **last SMS barrier** before they can:
  1. add their own UPI or bank destination;
  2. list a ₹5,000–₹10,000 item;
  3. collect buyers' payments.
- Without it, the remaining protections are the owner's Message Box alert, the audit trail, the automatic pause after 3 complaints in an hour, the one-session-per-account rule, and the frozen per-order instruction. Each running order keeps its frozen instruction, but a new order made after the change would pay the attacker.

**My recommendation:** keep it, unless you add the destination cooldown. A 24-hour cooldown would close the same gap without an SMS. Either way, the decision is yours.

## 4. Code changes and tests

**Backend:**
- `api/routes/payment_destinations.py`: the SMS step-up was removed from add, remove and reactivate.
- `payments/destinations.py`: each change emits `payment_destination.changed` (IDs only).
- `notifications/projector.py` and `templates.py`: the new `PAYMENT_DESTINATION_CHANGED` security alert.
- `tools/admin_bootstrap_token.py`: the `--to-secret` delivery (§5).
- Recorded as decision D-130.

**Apps:** no change is needed. The customer app shows the OTP sheet only when the server asks for a step-up, which it no longer does for destinations. The Super Admin app's privileged actions already ask for the action password and authenticator code inside the app.

| Your acceptance item | Evidence |
|---|---|
| 1. Login still requires phone OTP | Existing auth integration tests (sign-in needs a verified Firebase phone token); DEV acceptance, 28/28, signed in with test numbers |
| 2. Valid sessions don't trigger SMS | Existing refresh-token tests (D-099); no route requires a step-up (new test) |
| 3. Estimates and browsing never send an OTP | New `test_no_consumer_route_requires_an_sms_step_up_dependency` (with a positive control, so it can't pass vacuously) |
| 4–5. Destination changes: no SMS, still authenticated and authorised | `test_destination_rules`: unauthenticated 401, own session 201. New `test_changes_need_no_otp_and_are_audited_and_announced`: no step-up recorded, a stranger can't remove it (404), audit masked, 2 security alerts |
| 6–7. Super Admin privileged actions: missing or invalid TOTP refused, valid works, no SMS | New `test_privileged_step_up_needs_a_valid_authenticator_code_and_no_sms` (wrong code 401, missing 422, a phone token is an unknown field 422, valid 200), plus the existing D-121 tests |
| 8. No server-side bypass | The IDOR, capability and IAP tests (the existing suite plus F2/F3) |
| 9. Audit never records OTP, TOTP, passwords or secrets | New check: the used TOTP code isn't in the audit log. The existing `test_no_token_or_key_reaches_the_audit_log_or_the_database_in_clear`. Destination audit holds no full account number |
| 10. No STAGING or production change | Nothing was applied; STAGING's APIs aren't even switched on |

**Runs, all in Linux containers on this PC:**
- the new and updated tests pass;
- ruff and mypy are clean (393 files);
- the full suite runs in GitHub CI when this branch is pushed.

## 5. Bootstrap token delivery: Terraform plan (NOT applied)

**Plan: 2 to add, 0 to change, 0 to destroy (DEV only).**
1. **`google_secret_manager_secret.bootstrap_token`:** `admin-bootstrap-token` in `asia-south1`, encrypted with the existing CMEK key `strading-dev/secrets`, labelled `purpose=one-time-bootstrap`.
2. **`google_secret_manager_secret_iam_member.bootstrap_token_adder`:** `roles/secretmanager.secretVersionAdder` on **this secret only**, for `strading-migrate@strading-dev-uniqueid.iam.gserviceaccount.com`. It can **add** a version but **cannot read** one.
   - No service can read it; only you, as project owner, can.

**Cost:** the secret itself is free. A version costs $0.06 a month while it exists, so about ₹0 in practice, because it's destroyed right after use.

**Flow, after your approval:**
1. I run the migrate job with `--hours 1 --to-secret …`. Its log shows only "stored as version N, expires at T".
2. You run `gcloud secrets versions access latest --secret=admin-bootstrap-token --project=strading-dev-uniqueid` in **your own** PowerShell and type the token into the app.
3. The token is spent the moment bootstrap starts, and it expires within 1 hour regardless.
4. The version is destroyed afterwards.

**Tests:**
- the tool never prints the token, refuses other secrets, refuses production and refuses printing in the cloud (9 passed);
- integration (4 passed): an expired token is refused; an interrupted bootstrap spends the token, which can't be resumed; no token once the Super Admin exists; garbage or missing tokens are refused.

## 6. Owner decisions still open

1. **Bootstrap:** apply the bootstrap-secret plan (§5), issue the token and choose a time for the first Super Admin activation. This sends real SMS to your number, probably 1–2. In DEV that's likely ₹0, within the 10 free a day.
2. **Listing check at ₹5,000 or more:** keep it or replace it (§3B).
3. **Cooldown for new payment destinations** (§2).
4. **Firebase API key restrictions:** I'll give you exact console steps; you make the change.

Decided on 2026-11-11: stay on Identity Platform (§3).
