# Phase 12: STAGING cost optimisation (reuse versus isolation)

**Date:** 2026-11-12. **Type:** architecture and cost review only.
- Nothing was provisioned, applied, enabled or changed in Google Cloud, Firebase, DNS or IAM.
- All inspection was read-only. No secret value was read or shown.

*Written for the owner.*

---

## 1. Summary

- **Recommended: Model B, "separate projects, right-sized, edge later".** About **₹4,500 a month with GST** when idle, and about **₹4,900** at normal test activity.
  - The approved full design (Model C) costs about **₹14,200**; Model B saves about **₹9,300 a month (≈ 66 %)**.
  - The shared-infrastructure model (Model A) would save only about **₹1,800 a month** more than B. It breaks database isolation, independent recovery and the release-testing of migrations, so I don't recommend it.
- **The money is in four resources, not in duplication:**

  | Resource | Monthly, before GST |
  |---|---|
  | The STAGING database size in the approved design | ₹5,638 |
  | Valkey | ₹2,301 |
  | The load balancer | ₹1,738 |
  | Cloud Armor | ₹1,143 |

  Everything else costs under ₹150 a month in total, or nothing while idle.
- **Sharing the database does not save money.** DEV's `db-f1-micro` allows only 25 connections. Hosting STAGING on it would mean upgrading DEV to `g1-small` (+₹2,044 a month), which costs more than a separate STAGING micro (₹876). It would also share instance-wide roles, the superuser, backups and restores (§4).
- **DEV has no load balancer, NAT or Cloud Armor** (verified). There is nothing expensive at the edge to reuse. STAGING's edge (₹2,690 a month) can wait until the website or public launch needs it; the Terraform switch for it is drafted.
- **Separate projects are the cheaper choice for several items:**
  - each project gets its own free allowances: 50 GiB of logs a month and **10 free SMS a day** for Identity Platform;
  - separation costs ₹0 for VPCs, IAM, buckets and Cloud Run when idle.
- **No verified billing data exists.** DEV has no billing export (no BigQuery dataset), so every figure is an estimate from Google's price list, read in INR on 2026-11-12. Enabling a billing export would give real numbers; that's your decision.

## 2. What DEV actually runs (read-only audit)

| Resource | DEV configuration (verified) | Monthly list price before GST |
|---|---|---|
| Cloud SQL PostgreSQL 16 | `db-f1-micro` (shared core, 0.6 GB, about 25 connections), zonal, 10 GiB SSD, 3 backups, PITR 3 days, private IP only | ₹876 + ₹194 storage + ~₹30 backups |
| Memorystore for Valkey | `SHARED_CORE_NANO`, 1 node (1.4 GB), no replica, private endpoint (2 PSC forwarding rules) | ₹2,301 |
| Cloud Run | 4 services + 2 jobs, scale to zero | ₹0 idle |
| VPC | 1 network, 1 subnet, deny-all ingress firewall, private-services range | ₹0 |
| Load balancer, NAT, Cloud Armor | **none** (the 2 forwarding rules are Valkey's private endpoints) | ₹0 |
| Static addresses | 4, all internal (VPC peering, PSC, serverless) | ₹0 |
| Artifact Registry | 1 repository (keep last 10, delete after 30 days) | ~₹14 |
| Secret Manager + KMS (CMEK, 90-day rotation) | 7 secrets, 1 key | ~₹133 |
| Pub/Sub, Cloud Tasks, Scheduler, monitoring, budget | within free tiers | ~₹114 (sweeps and mirror runs) |
| Identity Platform | phone sign-in, 4 test numbers (no SMS), allowlist `IN` | ₹0 |
| **DEV estimate** | | **≈ ₹3,660 a month, ≈ ₹4,320 with GST** (unverified: no billing export) |

**What the code dictates:**
- STAGING **must** have Redis or Valkey: the backend refuses to start authentication without it outside local and test.
- Valkey holds **only rate-limit counters**: `rl:<bucket>:<sha256 of the phone hash or IP>:<window>`, with **no environment prefix**.
- PostgreSQL roles (`strading_app`, `strading_staff`, …) are **instance-wide names** fixed in already-applied migrations.
- Each service opens a pool of 5 connections plus 5 overflow.

## 3. Prices used (Google Cloud Billing Catalog, INR, asia-south1, read 2026-11-12)

| Item | Price | Per month (730 h) |
|---|---|---|
| Cloud SQL Micro, zonal | ₹1.1999 an hour | ₹876 |
| Cloud SQL Small (`g1-small`), zonal | ₹3.9997 an hour | ₹2,920 |
| Cloud SQL vCPU / RAM, zonal | ₹4.7234 a vCPU-hour / ₹0.7999 a GiB-hour | 1 vCPU + 3.75 GiB = **₹5,638** |
| Cloud SQL backups | ₹9.14 a GiB-month | — |
| Cloud SQL SSD | ≈ ₹19.4 a GiB-month (derived from the 2026-11-09 USD catalogue) | 10 GiB ₹194 · 20 GiB ₹389 |
| Valkey shared-core nano, Mumbai | ₹3.1521 an hour | **₹2,301** |
| Global load-balancer forwarding rules (minimum, first 5) | ₹2.3807 an hour | **₹1,738** |
| Cloud Armor (standard) | ₹95.23 a rule-month; policy ≈ ₹476; ≈ ₹71 a million requests | 5 rules ₹952 · 7 rules ₹1,143 |
| Artifact Analysis | ≈ ₹24.8 an image scanned | ~6 images ≈ ₹149 |
| Identity Platform SMS, India | ₹6.6661 (+ GST), **first 10 a day per project free** | — |
| Egress to India | ≈ ₹11.4 a GiB | — |

GST of 18 % is added to every invoice line.

## 4. Resource-by-resource sharing matrix

**Legend:**
- **REUSE:** one resource safely serves both.
- **SEPARATE:** must be independent.
- **CONDITIONAL:** shareable only with safeguards.
- **AVOID:** unneeded cost.

| Resource | Verdict | Why |
|---|---|---|
| **GCP project boundary** | **SEPARATE** (already exists, ₹0) | The strongest isolation available, free. IAM, quotas, audit logs and budgets stay per environment, and each project gets its own free tiers. |
| **External Application Load Balancer** | **AVOID now; STAGING-only later** | DEV has none, so there's nothing to reuse. Putting DEV behind a STAGING load balancer adds DEV cost and cross-project wiring (Shared VPC) and saves nothing. A load balancer shared with future production would be unsafe. Not needed until the website or public edge is tested (§6). |
| **Cloud Armor** | **AVOID now; with the load balancer later** | It only works on a load balancer. One policy can't usefully span projects. |
| **VPC and subnets** | **SEPARATE** (₹0) | A VPC is free. Sharing (Shared VPC) saves nothing and puts both environments' private addresses in one network. |
| **Cloud NAT** | **AVOID** | Neither environment needs NAT: Cloud Run reaches Google APIs directly, and private ranges through Direct VPC egress. |
| **Cloud SQL instance** | **SEPARATE, right-sized** (`db-f1-micro`, ₹876) | Sharing fails on isolation and doesn't save money (details below this table). |
| **Valkey** | **SEPARATE** (nano, ₹2,301); sharing is **CONDITIONAL, not recommended** | Sharing would save ₹2,301 but needs three things: (1) a code change for environment key prefixes; (2) cross-project private connectivity (Shared VPC or PSC); (3) STAGING identities getting `memorystore.dbConnectionUser` in DEV. IAM authentication grants **all-or-nothing** access to the instance, so a compromise of the less-hardened DEV (stub Play Integrity, test numbers, public API docs) could **reset STAGING's rate limits** and enable brute force. The counters are keyed by hashes of **real** STAGING phone numbers, so customer-derived data would sit in DEV. DEV maintenance would also stop STAGING sign-in. |
| **Artifact Registry** | **SEPARATE** (~₹14) | DEV's cleanup policy deletes images after 30 days, so a STAGING revision pulling from DEV could lose its image at the next cold start. Promoted digests are copied; the saving from sharing is ₹14. |
| **Artifact Analysis** | **SEPARATE, STAGING only** (~₹149) | Scans only promoted release candidates. On the DEV repository it would scan every DEV image and cost more. Optional: skip it and rely on Trivy in CI (saves ₹149). |
| **Logging and monitoring** | **SEPARATE** (₹0) | Each project gets 50 GiB of logs a month free; sharing a sink would *use up* one allowance and mix environments' alerts. |
| **Cloud Storage** | **SEPARATE buckets** (₹0 when empty) | Buckets have no fixed cost. Separate buckets keep IAM boundaries simple; prefixes in one bucket would need per-prefix IAM conditions, which is where mistakes happen. |
| **Backups** | **SEPARATE, per instance** (~₹50–105) | Cloud SQL backups belong to the instance; independent retention and restore need independent instances. |
| **Secret Manager** | **SEPARATE** (~₹67) | Values must differ, and readers must be the environment's own identities. |
| **KMS (CMEK)** | **SEPARATE** (~₹66) | The key protects the environment's secrets; one key ring per project. |
| **Service accounts and IAM** | **SEPARATE** (₹0) | Least privilege per environment; no cross-project grants needed in Model B. |
| **Workload Identity / deployer** | **SEPARATE** (₹0) | STAGING's pool accepts only the STAGING deploy workflow (deploy gate, §8). |
| **Cloud Run services and jobs** | **SEPARATE** (₹0 idle) | Independent revisions, traffic and rollbacks; min 0, scale to zero. |
| **Pub/Sub, Cloud Tasks, Scheduler** | **SEPARATE** (free tiers) | Each points to its own environment's workers. Shared queues would let one environment wake the other. |
| **Firebase / Identity Platform** | **SEPARATE** (owner requirement) | Separate users, Web App, Browser key, authorised domains, and **another 10 free SMS a day**. |
| **Budgets and alerts** | **SEPARATE** (₹0) | A budget per project shows each environment's spend. |
| **Billing account and organisation** | **REUSE** (₹0) | Already shared; no isolation impact. |
| **Container images** | **REUSE by digest** (₹0) | STAGING tests exactly the build DEV accepted. |

**Why the database is not shared, in detail:**
- **Roles span the instance.** PostgreSQL roles apply to the whole instance, and the schema's role names are fixed in applied migrations, which must never be edited. Two databases would therefore share `strading_app`, `strading_staff`, …; only per-database `CONNECT` revocation would keep each environment's logins out of the other database.
- **The superuser spans the instance.** The migration job uses the instance superuser, which can enter every database. Shared roles and their attributes would also be changed by DEV migrations **before** STAGING tests that release.
- **Backups and restores span the instance.** One retention setting covers everything, and a restore overwrites every database: a STAGING restore test would roll back DEV.
- **Capacity:** about 25 connections on `f1-micro`.

## 5. The three models (INR a month)

Fixed costs are listed first. Usage scenarios:
- **Low:** idle, occasional checks.
- **Normal:** 20 testers, ~60,000 API requests, 300 uploads, ~6 GiB downloaded, ~150 OTPs (within the free 10 a day).
- **Higher:** 100 testers, ~500,000 requests, ~30 GiB, ~1,000 OTPs (about 700 billable).

### Model A: shared infrastructure (comparison only; not recommended)

- **Shared:** DEV's Cloud SQL instance (a second database), DEV's Valkey (key prefixes), DEV's registry.
- **Separate:** project, Cloud Run, identities, secrets, Firebase.
- **No edge.**

| Item | Monthly |
|---|---|
| Upgrade the shared SQL instance from micro to small (connections) | **+₹2,044, charged to DEV** |
| Shared Valkey | ₹0 |
| STAGING secrets, KMS, sweeps, network | ₹257 |
| **Fixed, before GST** | **₹2,301** (≈ ₹2,715 with GST) |
| **One-time:** Shared VPC or PSC wiring, the key-prefix code change, cross-project IAM | engineering time only |

**Trade-offs:**
- **Fails the requirements:** independent database, independent migrations and rollback, and independent recovery.
- **Couples security:** DEV and STAGING security become linked through Valkey.
- **Affects DEV:** a DEV database outage or maintenance window takes STAGING down too, and vice versa.

### Model B: separate projects, right-sized, edge later (**recommended**)

- **Shared:** billing account, organisation, images by digest.
- **Everything else separate, at the cheapest safe size.**

| Item | Monthly |
|---|---|
| Cloud SQL `db-f1-micro`, 10 GiB SSD, **14 backups, PITR 7 days** | ₹876 + ₹194 + ~₹50 |
| Valkey nano | ₹2,301 |
| Secret Manager + KMS | ₹133 |
| Sweeps, timers, signature mirror, self-test | ₹114 |
| Artifact Registry + Artifact Analysis | ₹14 + ₹149 |
| Network (idle) | ₹10 |
| Load balancer + Cloud Armor | **₹0 (deferred)** |
| **Fixed, before GST** | **₹3,841** (≈ **₹4,532** with GST) |
| **One-time** | none beyond engineering time |

**Security and reliability:**
- **Full data, identity, secret, Firebase and recovery isolation**, and no runtime dependency on DEV.
- **Admin access:** the admin API uses **Cloud Run IAP directly** (DEV's proven setup).
- **Android app:** uses STAGING's `run.app` address.
- **No Cloud Armor yet:** the app's own per-IP and per-phone limits, token checks and authorisation remain the protection. The website stays off.
- **The micro instance is a test tier:** shared core, no SLA, about 25 connections. Run STAGING with low `max_instances` (api 2, admin 1, jobs 2, media 1). Upgrade to `g1-small` (+₹2,044) if acceptance shows pressure.

### Model B + edge (when the website or a public launch needs it)

- Model B plus the global load balancer (₹1,738) and Cloud Armor with 5 rules (₹952).
- Fixed cost: **₹6,531** before GST (≈ **₹7,707** with GST).
- The drafted `edge.tf` switch turns this on: TLS, WAF, rate limits, IAP on the admin backend, and ingress through the load balancer only.

### Model C: fully isolated, approved design (baseline)

| Item | Monthly |
|---|---|
| Cloud SQL 1 vCPU / 3.75 GiB, 20 GiB, 14 backups, PITR 7 | ₹5,638 + ₹389 + ₹105 |
| Valkey nano | ₹2,301 |
| Load balancer | ₹1,738 |
| Cloud Armor (7 rules) | ₹1,143 |
| Secrets/KMS, sweeps, registry + analysis, network | ₹420 |
| **Fixed, before GST** | **₹11,734** (≈ **₹13,846** with GST) |

### Comparison (with 18 % GST)

| Model | Low | Normal | Higher | Saving vs C (normal) | Extra cost on DEV |
|---|---|---|---|---|---|
| A, shared (not recommended) | ≈ ₹2,800 | ≈ ₹3,100 | ≈ ₹9,800 | ≈ ₹11,100 | **+₹2,412** (the SQL upgrade) |
| **B, recommended** | **≈ ₹4,600** | **≈ ₹4,900** | **≈ ₹11,600** | **≈ ₹9,300 (66 %)** | ₹0 |
| B + edge | ≈ ₹7,800 | ≈ ₹8,100 | ≈ ₹14,800 | ≈ ₹6,100 | ₹0 |
| C, fully isolated | ≈ ₹13,900 | ≈ ₹14,200 | ≈ ₹20,900 | — | ₹0 |

**What the usage-based part contains:**
- **Low:** ≈ ₹60.
- **Normal:** ≈ ₹300 for compute, network and storage; SMS ₹0, because 150 OTPs fit inside the free 10 a day.
- **Higher:** ≈ ₹6,000, mostly about 700 billable SMS at ₹6.67 plus GST.
- **SMS dominates as testing grows.** The separate Firebase project's own free 10 a day keeps normal testing at ₹0.

## 6. Recommended architecture (Model B)

```
 GitHub (develop → main) ──OIDC──► DEV deployer (develop only)       STAGING deployer (owner-only gate, §8)
        │ build, scan, push digest                                             │ copy the same digest
        ▼                                                                      ▼
┌──────── strading-dev-uniqueid (unchanged) ────────┐   ┌──────── strading-staging-uniqueid ─────────────┐
│ Cloud Run: api · admin-api (IAP) · jobs · media    │   │ Cloud Run: api · admin-api (IAP) · jobs · media │
│ Cloud SQL f1-micro (DEV data)    Valkey nano       │   │ Cloud SQL f1-micro (STAGING data, 14 backups,   │
│ Buckets · Secrets · KMS · Registry                 │   │   PITR 7)    Valkey nano                        │
│ Identity Platform: test numbers only               │   │ Buckets · Secrets · KMS · Registry + Analysis   │
│ No load balancer · no NAT · no Armor               │   │ Identity Platform/Firebase: own project,        │
└────────────────────────────────────────────────────┘   │   real SMS (India only), own Web App + key      │
         nothing shared at runtime ◄──────────────────►  │ No load balancer yet (edge.tf switch later)     │
                                                          └─────────────────────────────────────────────────┘
 Shared only: billing account, organisation, the owner's identity, and container images by digest.
```

## 7. Protecting DEV (Model B)

| Risk | Why it can't happen |
|---|---|
| A STAGING deploy changes DEV services | Different project. STAGING's deployer has no role in DEV, and DEV's pool accepts only `develop`. |
| A STAGING migration changes the DEV database | Different instance and different credentials. STAGING's migrate identity has no role in DEV. |
| STAGING tests corrupt DEV data | No shared database, Valkey, bucket or queue. |
| STAGING identities read DEV secrets | No cross-project grant exists. |
| DEV testing disturbs STAGING acceptance | Separate quotas, rate-limit counters, instances and SMS allowances. |
| One environment's failure takes the other down | No runtime dependency. Shared only: billing (a suspended billing account would stop both: keep it in good standing) and the organisation. |
| Capacity contention | None between environments. Within STAGING: about 25 database connections on micro, so keep `max_instances` low; the hashing pool is now bounded (F6). |

## 8. Related decisions (unchanged by this review)

- **Deploy gate:** GitHub required reviewers aren't available for private repositories on Free, Pro or Team. The recommended gate is enforced by Google instead: STAGING's Workload Identity accepts only a token for `deploy-staging.yml` on `main`, run manually by your account (ID `230702542`). Details follow in the STAGING preparation report.
- **Bootstrap token:** still deferred; a separate recommendation will follow.

## 9. Status of work in progress

- **F6 (bounded password hashing) is implemented and tested** on `feature/p12-staging-preparation`:
  - **sizing:** 1 worker for 1 vCPU / 1 GiB and at most 8 waiting, from a measured 64 MiB per hash;
  - **overload:** a calm 503 with `Retry-After`;
  - **results:** unit 1,048 passed, website integration tests passed, bandit and the contracts clean;
  - **one flaky case:** one app sign-in test failed once in a 136-test batch on this PC and passes alone (5/5) and in its file (42/42).
- **The STAGING Terraform is a paused, uncommitted draft:**
  - `edge.tf` and new variables, inactive unless `edge` is set;
  - no `envs/staging` yet, no plan run.
  - Per your instruction, no further Terraform changes until you approve a model.

## 10. Decisions for you

1. **Model:** B (recommended), B + edge now, or C.
2. **STAGING database size:** `db-f1-micro` (₹876) to start, upgrading only if acceptance shows pressure; or `g1-small` (₹2,920) from day one.
3. **Valkey:** separate (recommended) or shared with DEV (saves ₹2,301; the risks are in §4).
4. **Artifact Analysis:** keep (₹149) or rely on Trivy only.
5. **Enable a billing export** so future cost reviews use real numbers (no meaningful cost).
6. After your choice, I update the Terraform (`envs/staging`) for that model and produce the plan, with no apply.
