# Phase 12 cloud-first architecture and cost review

> **Superseded on 2026-11-09 by `PHASE_12_FINAL_CLOUD_PLAN_AND_SECURITY_REVIEW.md`** (security-first plan, IAP kept, managed Valkey, event-driven workers, ~$162/month). One correction: the admin API does *not* require IAP in DEV today (`staff/services.py` exempts `dev`); only staging and prod fail closed.

**Date:** 2026-11-09. **Inspection and review only:** no billable resource created, no Terraform applied, no DNS changed, no key changed. The only cloud change ever made is enabling the free Cloud Billing (catalog) API in DEV to read official prices.

*Written for the owner, before approving Phase 12 infrastructure.*

## 1. Verified current state

| Question | Answer (evidence) |
|---|---|
| What exists in Google Cloud? | **Nothing of STrading.** `strading-dev-uniqueid` and `strading-staging-uniqueid` are ACTIVE in organisation `sudeepsahoogo491-org`, billing account `017F27-C90937-6B4991` enabled on both. The Cloud Run, Cloud SQL, Memorystore and Compute Engine APIs are **not enabled** in either project, so no service, database, Redis, VM, load balancer or IP exists; `gcloud storage buckets list` returns none. Enabled APIs are Google's defaults (BigQuery, Logging, Monitoring, Storage…) plus `cloudbilling` in DEV. |
| What runs only locally today? | **Everything.** The whole product runs in Docker Compose on the laptop: PostgreSQL, Redis, `api`, `admin-api`, `order-jobs`, `media-processor`, ClamAV, the GCS and Firebase emulators. There are no Terraform files (`infra/` holds only the local emulator config). |
| CI/CD | GitHub Actions runs tests only (backend-ci, flutter-ci, super-admin-ci; all green on `develop` `2206f7f`). Nothing deploys. |
| Does the planned cloud design depend on the laptop or Docker Desktop? | **No.** Once deployed, every runtime component (APIs, workers, media, database, Redis, storage, secrets, keys, logs, backups, the referral site) runs in Google Cloud. The laptop is used only to edit code, run Git, run Terraform, and build and sign APKs. Images are built by CI; Terraform state lives in a Cloud Storage bucket, not on the laptop. |
| Is the architecture genuinely cloud-hosted? | Yes by design (ARCHITECTURE §3, §6). It is not deployed yet. |

**Code facts that shape the design (verified in `develop`):**

- `python -m strading.jobs.worker --once` and `python -m strading.media.worker --once` already exist: both workers can run as **Cloud Run Jobs** without code changes.
- Redis is required in the cloud: authentication rate limits **fail closed** without it (`auth/rate_limit.py`), and the admin API's staff services refuse to start without `STRADING_REDIS_URL` outside local/test.
- **The admin API requires IAP in dev, staging and prod** (`staff/services.py`: "until then staging and prod refuse every admin request (fail closed)"). With no admin website and a private Android app, this needs an owner decision and a code change (see §6, change 1).

## 2. Official prices used (Cloud Billing Catalog API, 2026-11-09, USD, asia-south1 unless stated)

| SKU | Price |
|---|---|
| Cloud SQL PostgreSQL zonal micro / small | $0.0126 / $0.042 per hour |
| Cloud SQL dedicated vCPU / RAM | $0.0496 per vCPU-hour / $0.0084 per GiB-hour |
| Cloud SQL storage / backups | $0.204 / $0.096 per GiB-month |
| Memorystore Redis Basic | $0.063 per GiB-hour (1 GiB minimum) |
| E2 VM core / RAM; balanced disk | $0.0262 per core-hour / $0.00351 per GiB-hour; $0.12 per GiB-month |
| Global load balancer forwarding rules (first 5) | $0.025 per hour |
| LB inbound data processing (Mumbai) | $0.01 per GiB |
| Cloud Armor | $5 per policy-month, $1 per rule-month, $0.75 per million requests |
| Cloud Run instance-based (services, jobs) | $0.000018 per vCPU-second, $0.000002 per GiB-second |
| Cloud Run request-based | $0.000024 per vCPU-second, $0.0000025 per GiB-second, $0.40 per million requests |
| Cloud Storage Standard (Mumbai) | $0.023 per GiB-month |
| Internet egress Mumbai → India (premium) | $0.12 per GiB (first TiB) |
| Identity Platform SMS to India | **$0.07 per SMS**; first 50,000 monthly active users free |
| Cloud Scheduler | first 93 jobs free, then $0.0032 per job-month |
| Logging | first 50 GiB per project free, then $0.50 per GiB |
| Artifact Registry | first 0.5 GiB free, then $0.10 per GiB-month |
| Secret Manager / KMS | $0.06 per secret version or key version per month; $0.000003 per operation |

Estimates ignore Cloud Run's monthly free allowance (conservative). **Tax:** Google Cloud invoices to Indian customers normally add 18% GST; confirm on the billing account. Prices are estimates from the catalog, not guaranteed maximums.

## 3. Estimate A — zero users, both environments fully provisioned (the original plan)

Per environment: Cloud SQL micro with 10 GiB and backups (~$12), Memorystore 1 GiB ($46), a global load balancer ($18), Cloud Armor (~$10), workers always on (order-jobs 1 vCPU/0.5 GiB ≈ $50; media-processor with ClamAV, 1 vCPU/3 GiB ≈ $63), secrets/keys/registry/storage (~$2). APIs scale to zero (~$0).

| | Fixed (idle) | Usage | Storage/backup | Network | SMS | Total |
|---|---|---|---|---|---|---|
| Per environment | ~$199 | ~$0 | ~$3 | ~$0 | $0 | **~$201** |
| **DEV + STAGING** | | | | | | **~$402/month** (~$474 with 18% GST) |

## 4. Estimate B — zero users, recommended cost-efficient cloud-first configuration

**STAGING (release-candidate, full shape):** Cloud SQL micro, zonal, backups + 7-day PITR (~$12); Memorystore 1 GiB ($46); one global load balancer serving the referral site, `api-staging` and `admin-api-staging` (~$18); Cloud Armor in stages: one policy with rate-limit and preconfigured WAF rules (~$8); order-jobs as a Cloud Run Job every minute (~10 s × 1 vCPU each ≈ $8); media-processor event-driven, scaling to zero (~$0 idle); rest ~$2. **≈ $94.**

**DEV (development, still fully in the cloud):** Cloud SQL micro (~$12; may be stopped when unused: storage only, ~$3); Redis on an e2-micro VM (~$8.5, self-managed) *or* Memorystore ($46); no load balancer or Cloud Armor: the APIs use their Google `*.run.app` HTTPS URLs; order-jobs job (~$8); media event-driven (~$0); rest ~$1.5. **≈ $30** (≈ $68 with Memorystore).

| | Fixed (idle) | Usage | Storage/backup | Network | SMS | Total |
|---|---|---|---|---|---|---|
| STAGING | ~$82 | ~$8 (scheduled jobs) | ~$3 | ~$0 | $0 | ~$94 |
| DEV | ~$19 | ~$8 | ~$3 | ~$0 | $0 | ~$30 |
| **Total** | | | | | | **~$124/month** (~$146 with GST); ~$162 if DEV uses Memorystore |

**What scales to zero:** both APIs, the media-processor, Cloud Run Jobs, the referral site (static). **Charges while idle:** Cloud SQL (unless stopped), Memorystore or the Redis VM, the load balancer, the Cloud Armor policy and rules, stored data. **Can be stopped without data loss:** the DEV Cloud SQL instance and the DEV Redis VM (Redis holds only rate-limit counters and short-lived nonces; nothing permanent). Memorystore cannot be paused, only deleted.

## 5. Estimate C — one environment under load (shape of a future production, Phase 14)

Assumptions per monthly active user (MAU): 1.3 OTP SMS (sign-in on a new device plus the web referral verification of new users), 300 API requests at ~100 ms, ~25 MB downloaded (listing previews plus one Owned Things delivery), ~4 MB new uploads and evidence; database sized up as usage grows; zonal database (HA would roughly double the database line).

| MAU | Database | Fixed others (LB, Armor, Redis, jobs, misc) | SMS | Compute + network + logging | **Total/month** | With GST |
|---|---|---|---|---|---|---|
| 100 | micro ~$12 | ~$82 | ~$9 | ~$1 | **~$104** | ~$123 |
| 1,000 | small ~$34 | ~$82 | ~$91 | ~$7 | **~$214** | ~$253 |
| 10,000 | 2 vCPU / 8 GiB ~$137 | ~$82 | **~$910** | ~$80 | **~$1,209** | ~$1,427 |

**SMS dominates at scale.** STrading already keeps users signed in (no refresh expiry, D-099), so OTPs are sent only at first sign-in or on a new phone; the web referral verification adds one more SMS per new user.

## 6. Recommended configuration and its differences from the Phase 12 plan

1. **Admin API without IAP (decision D-127, code change).** IAP was planned for an admin *website*. There is no admin website and the Super Admin app is a private Android app, which IAP does not suit. Proposal: the cloud admin API accepts the Android app without IAP, protected by the existing four-factor sign-in, the Android device key, the 12-hour session, server-side roles, the action password and Cloud Armor rate limits; `staff/services.py` gets an explicit owner-approved setting instead of failing closed for "IAP missing". The admin web stays local-only (never deployed).
2. **Workers as Cloud Run Jobs (no code change for order-jobs):** order-jobs runs `--once` every minute through Cloud Scheduler instead of a 24/7 instance. Its timers (29-minute lock, 12 h/48 h seller clocks) tolerate one-minute granularity.
3. **Media-processor event-driven (small code change, planned anyway: D-048 "Pub/Sub in P12"):** an upload event starts a media job, so idle cost is zero. ClamAV runs inside the job, with virus signatures baked into the image and refreshed daily by CI (a cold start then takes seconds, not a 300 MB download).
4. **DEV is lean but cloud-hosted:** no load balancer, Cloud Armor or custom hostnames; `*.run.app` URLs for `api-dev` and `admin-api-dev`; Redis on a small VM. DEV data is synthetic and disposable.
5. **One load balancer, in STAGING only (for now):** it serves `firsttracker.in` (referral pages, customer APK download, `assetlinks.json`) from a static Cloud Storage backend, plus `api-staging` and `admin-api-staging`. `api.firsttracker.in` stays reserved for production.
6. **Cloud Armor in stages:** stage 1 = one policy with rate-based bans and Google's preconfigured WAF rules; more rules after observing traffic.
7. **Retention:** backups 7 days (STAGING) / 3 days (DEV); PITR 7 days in STAGING; logs at the free 30-day default; uploads and evidence follow the existing retention rules (D-099, evidence retention); no extra log sinks to paid storage.
8. **New for the owner's referral flow (decision D-128):** web OTP with the existing Firebase phone sign-in, a pending referral bound to the verified phone, attached once at sign-up (one migration, two endpoints).

## 7. Reliability and recovery (what will and will not be true)

| Event | Recovery | Implemented in Phase 12? |
|---|---|---|
| Laptop destroyed | Nothing runs on it. Code is on GitHub; Terraform state in Cloud Storage; deploys from GitHub Actions. **Release signing keys must have an offline encrypted backup**, or app updates become impossible. | Yes (key backup is the owner's step) |
| A Cloud Run instance fails | Cloud Run restarts it; services are stateless; health checks | Yes |
| A deployment introduces a bug | Shift traffic back to the previous Cloud Run revision (minutes). Migrations are forward-only and must stay backward-compatible; a destructive mistake means a restore | Yes, with a tested rollback |
| Database corrupted | Point-in-time restore to a new instance (STAGING), then switch over; proven by a restore drill | Yes (drill required before acceptance) |
| Database instance unavailable | Zonal instance: no automatic failover; recover by restoring the latest backup to a new instance (hours). Automatic failover needs a regional (HA) instance (about double the database cost), recommended for production in Phase 14 | Restore only; **no HA in Phase 12** |
| Region outage | Single region: the service is down until the region recovers. Cross-region backup copies would allow a manual rebuild in another Indian region (Delhi, `asia-south2`), taking hours | **Not implemented**; a Phase 14 decision |

No high-availability or disaster-recovery promise is made beyond this table.

## 8. Decisions needed before anything billable

1. Region `asia-south1` and estimate **B** (recommended) or **A**; DEV Redis on a VM (cheaper) or Memorystore (managed).
2. D-127: admin API without IAP for the private Android app (code change in `staff/services.py`).
3. D-128: the web-OTP pending-referral flow.
4. The media-processor event-driven change (Pub/Sub, as D-048 planned).
5. Release signing keys: the owner generates both keystores in `D:\STrading-keys\`, never in Git, with an offline encrypted backup.
