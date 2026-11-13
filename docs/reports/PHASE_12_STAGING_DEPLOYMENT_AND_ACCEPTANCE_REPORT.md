# Phase 12: STAGING provisioning, deployment and acceptance

**Date:** 2026-11-13. **Authorisation:** the owner's master authorisation "Complete Phase 12 STAGING end-to-end" (D-134 decisions). **Branch:** `feature/p12-staging-preparation`.

**Status: infrastructure provisioned and verified. The first deployment and acceptance are BLOCKED on owner actions (§6).** **Phase 12 STAGING is NOT complete.**

**Not touched:**
- No real SMS was sent.
- No DNS, production or public website change.
- DEV unchanged, except the single approved read-only registry grant (§2.4).

*Written for the owner.*

---

## 1. What was done

| Step | Result |
|---|---|
| State storage | `gs://strading-staging-uniqueid-tfstate` (asia-south1): uniform access, public access **enforced off**, versioning (keep 20 old versions), 7-day soft delete, no force-destroy. The bootstrap's own state is migrated into it (`bootstrap/default.tfstate`). The STAGING environment uses it (`env/default.tfstate`). The local planning backend is retired. |
| Fresh plan on the real state | **188 to add, 0 to change, 0 to destroy**: the 187 reviewed resources plus the approved DEV registry grant. **44 of 44** machine checks passed (`check_staging_plan.ps1`). |
| Apply | 176 created in the first run, then 10 more, then 1 (§1.1); **188 of 188 created.** Plus 1 approved follow-up grant (§1.2). |
| Secrets | `seed-secrets.sh`: 6 application keys generated fresh inside a throwaway container and piped straight into Secret Manager (never printed or written). Verified **present and different from DEV's** (hash comparison in memory). |
| Budget | **₹6,000 a month**, STAGING project only, alerts at 50 %, 80 % and 100 % of actual spend and 100 % of forecast, to the owner's e-mail channel. **An alert, never a spending cap.** |
| DEV registry grant | `roles/artifactregistry.reader` for `strading-deployer@strading-staging-uniqueid` on DEV's repository `strading` only (§2.4) |
| Deploy workflow | `.github/workflows/deploy-staging.yml` (§4); actionlint clean |
| Firebase | STAGING is a Firebase project; Android apps registered (§5). Fingerprints pending (§6) |
| Billing export | Private dataset `strading-dev-uniqueid:billing_export` (asia-south1, no table expiry) created. Linking the export is a console-only owner step (§6) |

### 1.1 Two first-apply ordering problems (fixed without weakening anything)

1. **Propagation:** the IAM API, enabled moments earlier by the same apply, hadn't propagated, so the two custom roles failed (Google's message: wait and retry). Re-planned and created later. A grant on one of them then failed because the four-second-old role hadn't propagated; it was re-planned and created a minute later.
2. **Secret versions:** `api` and `admin-api` reference secret versions, which didn't exist until seeding. Their first revisions failed (`SecretsAccessCheckFailed`), and Terraform marked them tainted (replace).
   - Replacing them would have meant switching off deletion protection, which I didn't do.
   - Instead, after seeding, the taint was removed (a state-only change), and a new revision of the **same Google placeholder image** was created for each.
   - All four services are now Ready on the placeholder. **No application image is deployed yet.**
   - Terraform ignores the image, so its plan shows only the known harmless revision-name difference.

### 1.2 One approved follow-up grant

`roles/containeranalysis.occurrences.viewer` (read-only) for STAGING's deployer. The workflow must read Artifact Analysis results to refuse a vulnerable image. STAGING only; DEV's plan re-checked unchanged.

## 2. Verified state (read-only checks after apply)

### 2.1 Services and data

| Item | Verified |
|---|---|
| Cloud Run | `api` (ingress all; website variables absent), `admin-api` (ingress all, **IAP on**, invoker = IAP agent only), `jobs-worker` and `media-processor` (internal only). All **Ready**, on the placeholder image |
| Cloud SQL | `strading-staging-pg`: RUNNABLE, `db-f1-micro`, **no public IP**, `ENCRYPTED_ONLY`, 14 backups, PITR 7 days, deletion protection |
| Valkey | `strading-staging-valkey`: ACTIVE, shared-core nano, IAM authentication, TLS |
| Buckets | 5 application buckets + state bucket: public access prevention **enforced**, uniform access |
| Monitoring | **10 alert policies + 1 uptime check** + the e-mail channel. (The preparation report said "11 alert policies"; one of them is the uptime check.) |
| Identity Platform | Phone on, **no test numbers**, SMS region **IN** only, authorised domain only `strading-staging-uniqueid.firebaseapp.com`, e-mail sign-in off |
| Deploy gate (live) | `repository == SudeepSahoo491/STrading && ref == refs/heads/main && workflow_ref == …/deploy-staging.yml@refs/heads/main && event_name == workflow_dispatch && actor_id == 230702542` |

### 2.2 Secrets (readers verified)

| Secret | Readers |
|---|---|
| phone-encryption-key, phone-hmac-key, payment-data-encryption-key, payment-data-hmac-key | api, admin-api |
| access-token-signing-key | api |
| staff-secret-encryption-key | admin-api |
| db-migration-url (written by Terraform write-only; never in state) | migrate |

No other identity can read any of them. **No bootstrap-token secret exists yet** (§6).

### 2.3 Keys

- **STAGING Android key `bc58d69b…`:** auto-created by Firebase, used by both apps. Not yet restricted, because an Android restriction needs the signing fingerprints.
- **STAGING Browser key `9e17efa4…`:** auto-created and **unused** (no Web App). **Restricted** to `https://strading-staging-uniqueid.firebaseapp.com/*` and to Identity Toolkit and Token Service, so it can't be used elsewhere.
- **Separation:** no DEV key is used anywhere in STAGING.

### 2.4 DEV unchanged apart from the approved grant

- **DEV repository `strading`, before and after:** `artifactregistry.reader` went from 6 to 7 members (added: only STAGING's deployer); `writer` unchanged (1); nothing removed.
- **STAGING identities in DEV's project IAM:** none.
- **DEV's Terraform plan** (read-only, after every module change): only its 4 known revision-name resets.
- **DEV's services:** still on `api-00014-gin`, `admin-api-00013-soc`, `jobs-worker-00013-law`, `media-processor-00013-xez`.

## 3. Cost now

- **Billed from today:** the database (≈ ₹876 a month), Valkey (≈ ₹2,301), and the small fixed items from the preparation report.
- **Planning figure:** ≈ ₹4,300 a month idle, GST included.
- **Nothing heavy is running:** Cloud Run is on the placeholder, scaling to zero.
- **Data:** no billing export data exists yet, so no actual-spend figure is available (§6).

## 4. The deployment workflow (`deploy-staging.yml`)

- **Trigger:** `workflow_dispatch` only.
- **Early job refusal:** unless `main`, `workflow_dispatch` and actor `230702542`. Google refuses credentials otherwise anyway.

**`deploy` steps:**
1. The `source_commit` must be on `develop`, with a successful `backend-ci` push run whose `deploy-dev` job succeeded: the images DEV deployed, which passed Trivy.
2. Resolve the DEV digests and copy them **by digest** with `crane` (v0.22.1, checksum pinned and verified). The copied digest must equal the source.
3. **Artifact Analysis** must finish, with no fixable critical or high finding.
4. Run the migration job, then the signature mirror.
5. Start no-traffic candidates (tag `c-<sha12>`).
6. `check_candidates.py` (Ready + `/health/ready`).
7. **Smoke tests:**
   - `/health/live` and `/health/ready` 200;
   - `/`, `/v1/web/auth/config` and `/docs` 404;
   - `/v1/auth/sessions` 401;
   - admin without IAP 302/401/403.
8. Move traffic.
9. Record the digests and revisions.

**`rollback`:** every service back to an existing `c-<sha12>` tag.

**Unverified until its first run:** the Artifact Analysis field names it parses (no STAGING image has been scanned yet).

## 5. Firebase (STAGING)

| Item | Value |
|---|---|
| Firebase project | `strading-staging-uniqueid` (ACTIVE) |
| Customer app | `com.strading.app` → `1:1059947366395:android:96c71f1117aa2af386ad5e` |
| Super Admin app | `com.strading.superadmin` → `1:1059947366395:android:753eb22867fde7cb86ad5e` |
| Web App | **none** (the website stays disabled) |
| Fingerprints | **not registered**: no STAGING or release signing key exists (§6) |

The apps' build values are written to `D:\STrading-dev-local\firebase-staging-<package>.json`, outside Git.

## 6. Blockers: owner actions required (exact values)

### B1. Release path for the gated workflow (approval needed)

- **Why:** the approved gate admits only `deploy-staging.yml` **on `main`**. `main` is the default branch and still sits at the Phase 0 checkpoint (`983a94e`), **93 commits behind `develop`**. None of this work is on it.
- **Required, each with your approval:**
  1. **PR `feature/p12-staging-preparation` → `develop`.** Merging redeploys DEV through `deploy-dev`, with F6 included; that pipeline doesn't run Terraform. Note: the merged `run.tf` stops ignoring revision names, which DEV already uses.
  2. **PR `develop` → `main`** (the first release to `main`; backend-ci runs tests on `main`, and no workflow deploys from `main`).
  3. Then **you** start **Actions → deploy-staging → Run workflow** on `main`, with `action = deploy` and `source_commit` = the `develop` merge commit that DEV deployed.
- **Not done:** I won't merge to bypass or loosen the gate.

### B2. Google Auth Platform, IAP and Google sign-in for the Super Admin (console only; Google's OAuth-client API is retired)

**A. Google Auth Platform** (https://console.cloud.google.com/auth/overview?project=strading-staging-uniqueid):
1. **Branding:** app name `STrading STAGING`, support and developer e-mail `sudeep491busi@gmail.com`.
2. **Audience:** External, **Testing**; test users `sudeep491busi@gmail.com` and `sudeepsahoogo491@gmail.com`.
3. **Data access:** only `openid` and `.../auth/userinfo.email`.
4. **Clients → Web application** `STrading STAGING admin (IAP + Google sign-in)`:
   - redirect URIs `https://strading-staging-uniqueid.firebaseapp.com/__/auth/handler`, then (after creating it) `https://iap.googleapis.com/v1/oauth/clientIds/<THIS-WEB-CLIENT-ID>:handleRedirect`;
   - send me the **client ID** only; keep the secret in the console.
5. **Clients → Android** `STrading STAGING Super Admin app`, package `com.strading.superadmin`, SHA-1 from B3; send me the client ID.

**B. IAP** (https://console.cloud.google.com/security/iap?project=strading-staging-uniqueid → `admin-api` → Settings): **Custom OAuth**, with the web client ID and secret from A4.

**C. Google sign-in provider** (https://console.cloud.google.com/customer-identity/providers?project=strading-staging-uniqueid): Add provider → Google, with the web client ID and secret → enable.

**Afterwards I:**
- add the Android client to IAP's programmatic-access allowlist (field-masked API update; never `gcloud iap settings set`);
- configure the Super Admin app for STAGING.

### B3. Signing fingerprints for STAGING (decision needed)

- **Current state:** no release or STAGING signing key exists (`STRADING_SIGNING_PROPERTIES` unset; only this PC's debug key, which DEV registered).
- **Choose one:**
  1. **(recommended)** Create a STAGING or release keystore yourself, kept outside the repository. I then read only its **public** SHA-1 and SHA-256, register them for both apps, and restrict the STAGING Android key to them.
  2. Approve using this PC's debug key for STAGING testing, as in DEV.
- **What it unblocks:** phone sign-in on the apps, and the Android OAuth client in B2.

### B4. Play Integrity in STAGING (Q-064)

- **The constraint:** STAGING runs `STRADING_INTEGRITY_MODE=play` (DEV uses the stub). Real Play Integrity verdicts need the app linked in Google Play Console; under APK-only distribution (D-089) that is unresolved (Q-064). Until then, **customer sign-in on STAGING is refused** at the integrity check.
- **Decision needed:** link the apps in Play Console (internal testing), or approve another integrity mode for STAGING testing.
- **Not done:** I won't weaken it on my own.

### B5. Billing export (console only)

https://console.cloud.google.com/billing/017F27-C90937-6B4991/export → **BigQuery export** → **Standard usage cost** → Edit settings → project `strading-dev-uniqueid`, dataset **`billing_export`** → Save. Optionally also **Pricing**.
- **Role needed:** Billing Account Administrator.
- **Data:** arrives within about a day and covers DEV and STAGING.
- **Expected cost:** ≈ ₹0.

## 7. Acceptance checklist (status)

| Area | Status |
|---|---|
| Four services Ready; correct project and region | **PASS** (placeholder image) |
| Health/readiness with database and Valkey | **BLOCKED** (needs the application image: B1) |
| Storage permissions; secret access | **PASS** (IAM verified); runtime access after B1 |
| Monitoring, alerts, budget, backups configured | **PASS** |
| Migrations 0001→0029, roles and grants | **BLOCKED** (B1) |
| Backup restore to a temporary instance; DEV unaffected | **BLOCKED** (needs migrated data: B1) |
| Firebase phone auth, customer registration and sign-in | **BLOCKED** (B1, B3, B4) |
| Super Admin bootstrap (1-hour single-use token) | **BLOCKED** (B1, B2) |
| IAP restrictions | **PARTIAL**: invoker = IAP agent only (verified); a live refusal test after B1 |
| DEV tokens rejected; invalid and expired tokens; rate limits; F6 503 | **BLOCKED** (B1); covered by CI tests meanwhile |
| Customer-to-customer, uploads, private storage, error shapes, secret scans | **BLOCKED** (B1) |
| Immutable digest promotion, candidate checks, traffic switch, rollback drill | **BLOCKED** (B1) |
| Android customer and Super Admin apps on STAGING; real Play Integrity | **BLOCKED** (B3, B4); no physical-device test performed |
| Website disabled | **PASS** (no website variables, no Web App) |
| SMS | **0 sent** (limit: at most 10 a day when testing starts) |
| DEV and production unchanged | **PASS** (§2.4; there is no production) |

**Public launch stays blocked** by Q-072, C-017, Q-075 and Q-076 (unchanged, not complete).

## 8. Readiness for Phase 13

**Not ready.** Phase 12 STAGING completes only after:
1. B1–B4 are resolved;
2. the first gated deployment;
3. the acceptance checklist passes (including the restore and rollback drills);
4. the final report.

The environment is otherwise frozen: no further changes without your instruction.
