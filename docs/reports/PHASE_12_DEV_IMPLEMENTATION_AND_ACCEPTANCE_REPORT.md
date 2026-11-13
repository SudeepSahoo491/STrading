# Phase 12: DEV implementation and acceptance report

**Date:** 2026-11-11. **Environment:** DEV only, project `strading-dev-uniqueid`, region `asia-south1`.

**Status:** DEV is built, deployed and accepted, **except for the items that wait for your bootstrap decision (§5)**. STAGING and production were not touched; STAGING's APIs aren't even enabled. No P13 or P14 work was done.

*Written for the owner.*

## 1. What is running

| Part | DEV state |
|---|---|
| **Infrastructure** | 185 Terraform resources. State in `gs://strading-dev-uniqueid-tfstate` (versioned). Only the reviewed, saved plans were applied. |
| **Services** (Cloud Run) | `api`, `admin-api`, `jobs-worker` and `media-processor`. All serve revision 00009, image `develop` 6f4a966, at 100 % traffic. |
| **Database** | Cloud SQL PostgreSQL 16 with IAM database login (no passwords in the apps), private IP, 3 daily backups and point-in-time recovery. |
| **Cache and limits** | Memorystore for Valkey, with IAM authentication and TLS. |
| **Events** | Pub/Sub push with signed (OIDC) requests, dead-letter queues and alert emails; Cloud Tasks and Cloud Scheduler for timers. There is no one-minute polling. |
| **Secrets** | Secret Manager, encrypted with our own KMS keys (CMEK). None are in Git, the images or the APKs. |
| **Images** | Artifact Registry. Every image is scanned by Trivy (HIGH and CRITICAL block the deploy) and gets an SBOM; deploys pin the image digest. |
| **Admin** | `admin-api` sits behind IAP, which admits only your two Gmail accounts. The API also checks the IAP token itself and binds it to the Super Admin's Google account. |
| **Sign-in** | Identity Platform: phone sign-in with SMS to India only, and the Google provider. There are four fictional DEV test numbers, and email sign-in is off. |
| **Cost guard** | Budget ₹5,000 a month, with alerts at 50 %, 80 % and 100 %, plus one when the forecast reaches 100 %. Planned running cost is about $37 a month while idle. |

## 2. Security fixes made for the cloud (F1–F8)

| # | Fix | Proof |
|---|---|---|
| F1 | The real client IP comes from `X-Forwarded-For`, trusting only Google's hops. | Live: 300 requests allowed, then 429; a forged `X-Forwarded-For` was still limited. |
| F2/F3 | IAP is required in DEV too. The API verifies the IAP token (ES256, exact audience) and binds it to the signed-in Super Admin. | Live: without a token, IAP redirects (302). Integration tests. |
| F4 | Upload URLs are signed through IAM `signBlob`, with no key file. | Live: a signed V4 upload (900 s) went into private quarantine; that URL can't read the file. |
| F5 | Cloud Storage stores for Owned Things and retention. A pass with no store raises an alert instead of passing silently. | Tests. The live check of Owned Things waits for §5. |
| F6 | Workers are woken by events (Pub/Sub and Cloud Tasks), not by polling. | Live: Pub/Sub push 200 on both workers. |
| F7 | ClamAV scans by file path (one copy). It refuses to mark files clean when the signatures are older than 48 hours. | Live: the scanner self-test detects EICAR. |
| F8 | Both apps use the real Firebase project, set through build settings (no `google-services.json`). | Tests (customer 544, Super Admin 128); live sign-in with test numbers. |

## 3. Automation (CI/CD)

- **Every push** runs: ruff, mypy, bandit, semgrep, pip-audit, gitleaks, the full backend suite on real PostgreSQL (1,619 tests), and the Flutter suites for both apps.
- **A merge to `develop` deploys DEV automatically.** GitHub signs in to Google through Workload Identity Federation, with no stored keys. The deploy:
  1. builds the images, then runs Trivy and makes an SBOM;
  2. runs the database migrations;
  3. refreshes the virus-signature mirror;
  4. starts the new revision with no traffic;
  5. checks it;
  6. only then moves the traffic.
- **Rollback** is a separate manual workflow. STAGING will need your approval for every deploy.

## 4. DEV acceptance results

| Check | Result |
|---|---|
| Health and readiness: database via IAM, Valkey via IAM and TLS | **Pass** |
| Admin API blocked without IAP; workers not reachable from the internet | **Pass** |
| Per-IP rate limit, including a forged `X-Forwarded-For` | **Pass** |
| Virus scanner in the cloud (EICAR self-test, signatures fresh) | **Pass** |
| Pub/Sub push, dead-letter path, alert emails (you confirmed 2 emails) | **Pass** |
| Point-in-time restore: a clone matched the source exactly, in 34 min 18 s; the clone was deleted | **Pass** |
| Customer flow with a test number (0 SMS), `infra/scripts/dev_acceptance.py`: sign-in, register, terms, product, signed upload, clean PNG ready in 24 s, EICAR-in-PDF rejected as `MALWARE_DETECTED`, quarantine private, other users get 404 | **Pass, 28/28** |
| D-130 live, `infra/scripts/dev_auth_check.py`: a forged phone token is refused; destination add and remove work with the session only and are refused without one; you get the security alert | **Pass** |
| Super Admin privileged actions need the action password and TOTP; no SMS | **Pass** (tests in CI; no live Super Admin yet) |
| SMS region policy: India only (read-only check) | **Pass**, already in Terraform |

**Bugs found and fixed during acceptance:**
- Trivy blocked the base image (fixed with OS updates).
- The ClamAV log setting and the signature-mirror order.
- The Pub/Sub token audience.
- Tainted services after missing secret versions.

## 5. Not yet accepted: waiting for your bootstrap decision

These all need the first Super Admin. Product approval (and so any order) needs the Super Admin, because the automatic approval (D-097) belongs to Phases 12–14 and isn't built.

| Item | Needs |
|---|---|
| Super Admin first activation and the IAP test on your phone | Approval to apply the bootstrap-secret plan (2 resources) and issue the token. Real SMS to your number: probably 1–2, likely ₹0 within the 10 free SMS a day. |
| Product approval, then an order, then the **Cloud Tasks order timer** (29-minute expiry) in the cloud | The Super Admin, to approve a test product |
| **Owned Things** opening from Cloud Storage after a completed purchase | A completed test order (above) |

## 6. Not built in DEV, by decision

- **Play Integrity verifier:** DEV uses the stub. The recommendation for Q-064 and Q-066 is to use the device verdict only, as a risk signal, because the app is distributed as an APK only. That needs your decision before it is built.
- **D-128 referral site:** STAGING.
- **D-097 automatic product approval:** carried into Phases 12–14 (D-125).

## 7. Your decisions still open

1. **Bootstrap:** apply the bootstrap-secret plan, issue the token, then the first Super Admin activation (§5). See the [authentication and SMS cost review](PHASE_12_AUTHENTICATION_AND_SMS_COST_REVIEW.md) §5.
2. **Listing check at ₹5,000 or more:** keep it or replace it (cost review §3B).
3. **Cooldown for new payment destinations** (cost review §2).
4. **Firebase API key restrictions:** I give you console steps; you make the change.
5. **Play Integrity** under APK-only distribution (Q-064, Q-066).
6. After DEV acceptance is complete: **approval to start STAGING.** Nothing is created before it.

**Decided:** stay on Identity Platform, which bills India at $0.07 per SMS after the first 10 free SMS a day, with SMS to India only (D-130 item 5).

## 8. Customer website rollout in DEV (D-133, 2026-11-12)

**Status: deployed and accepted in DEV.** STAGING and production untouched. No real SMS: only the four fictional DEV test numbers.

### 8.1 Code, CI and deployment

| Item | Result |
|---|---|
| Commits | `5d805a3` (website, passwords, migration 0029; MSG91 removed; Android app identical to `84d53c8`), `7599554` (docs), `5d5b013` (one switch for the whole website, `strict-origin`, Terraform) |
| Feature CI on `5d5b013` | backend-ci [43249719295](https://github.com/SudeepSahoo491/STrading/actions/runs/43249719295): 1,695 passed, 10 skipped, 91 % coverage, all 8 jobs passed, `deploy-dev` **skipped**; flutter-ci [43249719326](https://github.com/SudeepSahoo491/STrading/actions/runs/43249719326): 544 passed; super-admin-ci [43249719350](https://github.com/SudeepSahoo491/STrading/actions/runs/43249719350): 128 passed |
| Pull request | [#7](https://github.com/SudeepSahoo491/STrading/pull/7): all checks passed; merged with a normal merge commit, no override. **`develop` has no enforced branch protection**: GitHub doesn't offer it for private repositories on the free plan. |
| Merge commit on `develop` | `a5065ba5770a69bb1fdb96c5b7f27dbdf16748d5` |
| DEV deployment | backend-ci [43259520475](https://github.com/SudeepSahoo491/STrading/actions/runs/43259520475): all checks passed, then each step: both Trivy scans, SBOM, push, **migrate**, signature refresh, no-traffic candidates, candidate checks and the traffic switch |

**Serving revisions (100 % each, tag `c-a5065ba5770a`), all Ready:**

| Service | Revision | Website variables |
|---|---|---|
| `api` | `api-00014-gin` | 4 (27 variables in all) |
| `admin-api` | `admin-api-00013-soc` | none |
| `jobs-worker` | `jobs-worker-00013-law` | none |
| `media-processor` | `media-processor-00013-xez` | none |

`/health/live` and `/health/ready`: 200.

### 8.2 Migration 0029

- Execution `migrate-v98m5` succeeded (exit 0, 2026-11-12 17:05 UTC). The job runs `alembic upgrade head && …cloud_db_users`, and the role-grant step that follows the upgrade ran.
- **Functional proof:** website registration (201) and password sign-in (200) write and read `core.user_passwords`, which exists only after 0029.
- Additive: one new table. The downgrade refuses while passwords exist.

### 8.3 Terraform (targeted applies only)

| Apply | Result |
|---|---|
| 1. `google_identity_platform_config.auth` and `svc["api"]` (saved plan, strictly verified) | Identity Platform **applied**: authorised domain `api-14537563512.asia-south1.run.app` added; phone sign-in, the 4 test numbers and the `IN` region unchanged. The `api` update **failed with 409**: the ignored, pipeline-stamped revision name was re-sent. Nothing changed on the service. |
| Fix | `template.revision` is no longer ignored. The provider field is optional, so Terraform clears it and Cloud Run generates a name. |
| 2. `svc["api"]` only (saved plan, strictly verified: 1 update, only the 4 variables plus the name reset) | **Applied.** A new revision with no traffic; image, the 23 existing variables, traffic, scaling, network and IAM unchanged. |

**Full plan after deployment:** `2 to add, 4 to change, 0 to destroy`.
- The 4 changes are a **revision-name reset only** on each service; traffic and every other field are identical. This appears after every pipeline deployment and is harmless.
- The 2 additions are the **deferred bootstrap-token secret and its IAM member** (owner decision: not applied).

The Firebase web values are not marked `sensitive` in Terraform (owner F9). They live only in the git-ignored `website-dev.tfvars`, and plan output is masked by a local wrapper.

### 8.4 Firebase Browser key

- The Web App "STrading website" uses the Browser key `21a82343-…`, verified by key ID and by comparing the key strings in memory. The Android key `45b3e288-…` and both Android apps are unchanged.
- **Restriction applied:** referrers `https://api-14537563512.asia-south1.run.app/*` and `https://strading-dev-uniqueid.firebaseapp.com/*`; APIs **Identity Toolkit** and **Token Service** only. Those are the only Google hosts that Firebase JS SDK 12.19.0 calls; `sandbox.googleapis.com` is Google's internal test host.
- **Verified live:** the DEV origin is accepted; a foreign origin, `firsttracker.in` and no referrer are refused (`API_KEY_HTTP_REFERRER_BLOCKED`).
- The website now sends `Referrer-Policy: strict-origin` (header and meta): the origin only, never the path, so a referral code never leaks.

### 8.5 Security audit and acceptance (deployed DEV, 33 of 33 passed)

| Area | Checks passed |
|---|---|
| Page | Served; `strict-origin`; strict CSP (no inline code or eval, no framing, pinned SDK); no key, app ID, credential or internal detail in the page or its files (also a new CI test) |
| Public configuration | Only `api_key`, `auth_domain`, `project_id`, `app_id` and `app_download_url` (null). The key **is the Browser key, not the Android key**; the app ID is the "STrading website" Web App. |
| Browser key | Refused from a foreign origin (403) |
| Registration | Forged token 401; unknown field 422; weak password and mismatch 422 with the ticket kept; registration 201 with no session or cookie; the ticket works once (401 after); same phone again 409, never a second account |
| Sign-in | Phone + password 200; wrong password generic 401; **per-phone limit: 429 after 10 attempts** |
| App | A website account signs in to the app by phone code (`SIGNED_IN`); an app-only customer is told it has no website password (409) and still signs in to the app |
| Private data | Customer data needs a session (401); no admin routes on the customer API (404); the admin API refuses callers without IAP (302 to Google sign-in); no password-reset endpoint; error responses carry no stack trace, SQL or path |

**Covered by CI on every change:** Firebase token signature, issuer, audience, provider and `auth_time`; cross-customer access refused; storage and upload validation; the switch-off behaviour (no website route exists).

**Noted, by earlier design:** DEV serves `/docs` and `/openapi.json` (the public customer API contract). STAGING and production refuse to start with them on.

### 8.6 Remaining DEV items

1. All four test numbers now have accounts. Another fictional number is needed before a new website registration can be tested (Terraform `dev_test_phone_numbers`, owner approval).
2. The Android app was checked through the API, not on the phone. A phone check needs the owner's go-ahead.
3. The bootstrap-token resources (§5) remain deferred.
4. Recorded, not blocking DEV:
   - Q-072 (recovery), C-017 (earnings wording, legal);
   - Q-075 (Telegram link, APK), Q-076 (referral re-check);
   - F6 (password-hash concurrency cap, before STAGING);
   - the customer Android key separation.

## 9. STAGING execution checklist (nothing done yet)

STAGING is its own project (`strading-staging-uniqueid`), with its own database, Valkey, buckets, secrets, keys, service accounts and Terraform state. **Nothing from DEV is reused: no Firebase value, key, secret or data.**

1. **Owner approvals:**
   - the STAGING go-ahead;
   - the GitHub `staging` environment with you as required reviewer;
   - the bootstrap-token method;
   - the STAGING budget (₹15,000 planned).
2. **Fix before STAGING:** F6, a concurrency cap for password hashing.
3. **Terraform `envs/staging`** (new; its own state prefix), from the shared module: plan → your review → apply.
   - It includes the load balancer with Google-managed TLS, Cloud Armor, ingress "internal + load balancer", IAP on the admin backend, Artifact Analysis, 14 backups and 7-day PITR.
   - **Website off** (`public_site_enabled = false`).
4. **Firebase/Identity Platform for STAGING** (its own project): phone sign-in, region `IN`, **no test numbers**, your real phone only for Super Admin (real SMS, cost confirmed first).
5. **Its own Firebase Web App** "STrading website (STAGING)":
   - confirm **its** Browser key by key ID;
   - write its values straight from Firebase into a **new git-ignored `website-staging.tfvars`**, never the DEV file.
6. **Authorised domains through Terraform:** `firsttracker.in` once it routes to the STAGING load balancer (a Hostinger DNS change, one at a time, your action).
7. **Restrict the STAGING Browser key:** `https://firsttracker.in/*` and the STAGING auth domain only; Identity Toolkit and Token Service only. Test the live referrer before and after.
8. **STAGING deploy workflow:** the same image digest promoted from DEV, your approval per deploy, then migrate → no-traffic candidates → checks → traffic.
9. **Acceptance in STAGING:**
   - the restore test and IAP refusal;
   - the website and app checks from §8.5;
   - the per-IP limit through the load balancer;
   - the security audit again.
10. **Before the website is public:** C-017 legal review, the Telegram link and APK (Q-075), the recovery design (Q-072) and the referral re-check (Q-076).
