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

## 3. Official prices and your cost cases

**Prices** come from the Cloud Billing Catalog API, read on 2026-11-11, in INR, before 18% GST:
- **Identity Platform**, "SMS messages sent in Region IN": **₹6.6661 per SMS** ($0.07).
  - This is what **DEV** uses: the project was upgraded to Identity Platform, which can't be reversed.
- **Identity Platform** monthly active users: the first 50,000 free.
- **Firebase Auth**, "Verification of phone number in US, Canada and India": **₹0 for the first 10,000 a month, then ₹0.9523** each.
  - This is the plain Firebase Authentication price list.
  - *Whether STAGING and production can stay on it, and which protections would be lost (the India-only SMS region policy and abuse controls), is not yet verified. It needs a separate migration plan and your approval.*

**Assumption:** one SMS per sign-in, i.e. the code arrives first time. "Logins" means SMS-triggering sign-ins, not app opens.

| Case | SMS / month | Identity Platform (DEV today) | Firebase Auth price list (if STAGING/production could stay on it) |
|---|---|---|---|
| 1 Super Admin login per day | 30 | **₹200** | ₹0 (within 10,000 free) |
| 2 Super Admin logins per day | 60 | **₹400** | ₹0 |
| 100 customer sign-ins per day | 3,000 | **₹19,998** | ₹0 |
| 1,000 customer sign-ins per day | 30,000 | **₹1,99,983** | ₹19,046 (20,000 × ₹0.9523) |

GST (18%) is added on top. Resent codes add to these numbers. **SMS is the largest cost driver at scale**, so the price-list question in §3 is worth deciding before STAGING.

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

1. **Apply** the bootstrap-secret plan (§5), and choose a time to bootstrap. That sends real SMS to your number: probably 1–2 × ₹6.67.
2. **Listing step-up at ₹5,000+:** keep the SMS, or replace it (for example with the alert approach used for destinations)?
3. **Destination safeguards:** add a cooldown or a Customer Care alert (§2)?
4. **STAGING/production price list:** I prepare a migration plan comparing Identity Platform (₹6.67 per SMS) with the Firebase Authentication price list (10,000 free, then ₹0.95), including what each loses.
5. **Firebase API keys:** restrict both auto-created keys to the two Android apps' package and certificate (console change, before STAGING).
