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
