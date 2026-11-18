# Phase 12 completion report — Infrastructure and delivery (cloud)

**Status: COMPLETE (2026-11-18).** Written for the owner.

Phase 12 delivered the DEV and STAGING cloud environments, the delivery pipeline, the device
security model (Q-064 Option C) and a release-signed app that the owner tested end to end on
STAGING. Every change the owner asked for during that testing is built, tested and deployed.

## 1. What Phase 12 delivered

| Area | Result | Record |
|---|---|---|
| Cloud environments | DEV and STAGING in Google Cloud (asia-south1, Mumbai), all through Terraform: private Cloud SQL, Valkey, KMS, Secret Manager, Cloud Run services and jobs, Pub/Sub, Cloud Tasks, Scheduler, budgets, alerts, buckets with public access prevented (one approved exception: the customer APK download) | D-127, D-129, D-134, D-138, D-141 |
| Delivery pipeline | backend, app and Super Admin CI; DEV deploys from `develop`; STAGING promotes DEV's exact image digests (never a rebuild), with candidates, smoke tests, traffic and kept rollback tags | D-130, D-138 |
| Isolated CI runner | single-use runners in a dedicated WSL distribution with its own Docker daemon, never the laptop's Docker | owner's 9 requirements, 2026-11-17 |
| Device security (Q-064 Option C) | hardware key attestation (StrongBox or TEE) with pinned Google roots and the revocation list, proof of possession on every request, Play Integrity through Google Cloud only | D-139 |
| Network security | certificate pinning to Google Trust Services roots in STAGING and production builds | D-140 |
| Super Admin | IAP directly on Cloud Run; the admin website behind IAP; bootstrap completed (two Gmails, an authenticator); the Super Admin phone app signs in | D-139 notes, handoff 2026-11-18 |
| Customer website | registration with referral links, sign-in, password recovery, APK download | D-131, D-133, D-141 |
| Phone sign-in | Firebase phone verification with the invisible in-app reCAPTCHA check, so there is no browser page | D-142 |
| App signs in only | registration only on the website; a number with no account is told so before any SMS | D-143 |
| Listing capacity | pooled capacity in STAGING (owner approval); production at launch | D-144 |
| Legal texts | the owner's approved Terms & Conditions and Privacy Policy, version 1.0, published in STAGING (`legal.documents` v3, `consent.requirements` v2) | change request #10 |

## 2. Verification

| Check | Result |
|---|---|
| CI on the final code (develop `ba66221`) | backend: lint and types, every unit and integration test, security, Semgrep, secret scan, container build, media pipeline end to end, admin web; app and Super Admin: analyze and all tests. **Green.** DEV deployed. |
| STAGING deploy (run 44332966315, source `ba66221`) | **Success.** api `api-00018-biz`, admin-api `admin-api-00020-his`, jobs-worker `jobs-worker-00013-haq`, media-processor `media-processor-00013-kis` at 100 %; all earlier rollback tags kept. |
| STAGING checks | health live and ready 200; website 200; an unregistered number is refused with `PHONE_NOT_REGISTERED` before any SMS; the admin service refuses anonymous access (302 to Google). |
| Restore drill (§83) | **Passed** 2026-11-15 (STAGING report §9). |
| Rollback and traffic drill | **Passed** 2026-11-18: API traffic moved to the previous version in 6 seconds (the previous version answered), then back in 6 seconds; site healthy throughout; tags kept. |
| Physical device | owner's motorola edge 60 stylus, Android 16: 11 cases passed, 1 partly (no revoked key occurred to observe), 4 not exercised on the device and covered by automated tests (study §11). |
| Owner acceptance | the owner tested the website and both apps on STAGING on 2026-11-17/18. Every reported problem and change request (#1–#17) is fixed and deployed (`docs/OWNER_CHANGE_REQUESTS.md` in the owner's checkout). |

## 3. Release artefacts (STAGING)

| App | Version | SHA-256 | Signer |
|---|---|---|---|
| Customer `com.strading.app` | 0.1.0 (build 2) | `E19D7932352FDF63F0AC6BE00AAF3E941570A46DA65E93F6CBB2814E54B967CA` | release key `D3E2…5CAA`, v2 verified |
| Super Admin `com.strading.superadmin` | 0.1.0 (build 1, unchanged) | `F80B6E84C201D89A41817D83FAEF6BF0D0E218051EEF49F206780C270B645553` | release key `84FE…236A`, v2 verified |

The website's download link serves the customer build 2 (downloaded and compared: identical). The
bucket keeps build 1 as a previous version and holds no Super Admin file.

## 4. Carried into Phase 13 (security assurance and legal gates)

- A lawyer's review of the Terms & Conditions and Privacy Policy before production.
- Account deletion in the app (Q-022, Q-053), with the owner's retention decisions.
- Log the error code of refused requests (today only the status is logged).
- The Super Admin secondary-Gmail rule behind IAP; trusting `X-Forwarded-Proto` behind Cloud Run.
- A cold API revision's first readiness probe can exceed 2 seconds; the file checker needs about 25 seconds to wake (consider one warm instance).
- Restrict the browser API key by referrer.
- Build warnings: compile against Android SDK 36 and NDK 27 (plugins ask for it).
- Owner answer pending: change request #4 (the Android app hash at the end of the SMS; recommended to keep).

## 5. Carried into Phase 14 (production readiness)

- The production project and Terraform environment, production Firebase and Identity Platform with the reCAPTCHA setting of D-142, production IAP with the web client in its programmatic clients (the owner runs the settings script), production secrets.
- Domain and DNS (`firsttracker.in`) and the certificate pins check.
- Pooled resale capacity with the owner's approval reference (D-144).
- In-app update prompt for website-installed apps (change request #18): latest version, download link and a minimum version.
- Release-signed production APKs, production acceptance, backup and restore and rollback drills in production.

## 6. Housekeeping

- The local development stack is recreated when Docker Desktop runs on the laptop (fresh test data, never a recovery).
- The isolated CI runner stays for Phases 13 and 14: no runner is registered between jobs, and the WSL distribution is stopped when idle.
- The deferred move of Claude's storage from C: to D:\Claude starts only after the owner confirms testing is complete and gives the go-ahead.
