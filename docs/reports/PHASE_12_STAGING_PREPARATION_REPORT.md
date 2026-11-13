# Phase 12: STAGING preparation (approved Model B), implementation and plan only

**Date:** 2026-11-13.
**Branch:** `feature/p12-staging-preparation` (from `develop` `a5065ba`); uncommitted.
**Decisions:** Model B as approved (`PHASE_12_STAGING_COST_OPTIMISATION_REVIEW.md`).

**Not done (not authorised):**
- no Terraform apply, and no cloud resource created, changed or deleted;
- no API enabled;
- no Firebase project or app, no billing export, no IAM, DNS or IAP change;
- no deployment, commit or push;
- no SMS.

The Terraform plan was produced with a **planning-only local backend** (the STAGING state bucket doesn't exist yet), so even the plan wrote nothing to the cloud.

*Written for the owner.*

---

## 1. Summary

| Item | Result |
|---|---|
| Model B Terraform (`envs/staging` + module changes) | Written; `fmt`, `init`, `validate` clean |
| STAGING plan | **187 to add, 0 to change, 0 to destroy**, all in `strading-staging-uniqueid` |
| Machine review of the plan | **41 of 41 checks passed** (§4.2) |
| DEV impact of the shared-module changes | **None.** DEV's plan is unchanged apart from the two deferred bootstrap resources, which are no longer listed (§4.3) |
| Unexpected replacements, deletions, public exposure, privilege expansion | **None** |
| Monthly cost, Model B as configured | **≈ ₹4,300 idle · ≈ ₹4,816 normal · ≈ ₹11,800 heavy**, GST included (§5) |
| F6 | Implemented and verified. Unit 1,048 passed; F6 passed **3 of 3** full integration batches (136 of 136). The occasional one-test failures on this PC are database-connection timeouts that also happen **without** F6 (§6) |

## 2. Files

**New:**
- `infra/terraform/envs/staging/main.tf`: the STAGING root (project, state bucket, Model B sizes, the deploy gate, everything public switched off).
- `infra/terraform/envs/staging/.terraform.lock.hcl`: a byte-identical copy of DEV's, so both environments use the same provider versions (google and google-beta 7.46.2, random 3.9.1).
- `infra/terraform/modules/environment/edge.tf`: the future load balancer, Cloud Armor and IAP-on-backend design (§9). **Inactive** (`edge = null`).

**Changed in the shared module.** Every change is inert for DEV or only reduces DEV's pending changes:

| File | Change | Effect on DEV |
|---|---|---|
| `variables.tf` | `edge` (null), `admin_bootstrap_secret_enabled` (false), `staging_deployer` (required for STAGING), `db_connections_alert_threshold` (null) | none |
| `secrets.tf` | The bootstrap-token secret and its grant exist only when `admin_bootstrap_secret_enabled` | They are no longer pending in DEV's plan (they were never applied) |
| `wif.tf` | STAGING's deploy condition: one workflow, `main`, `workflow_dispatch`, the owner's account ID | none (DEV branch unchanged) |
| `iap_identity.tf` | `localhost` authorised only in DEV | none |
| `monitoring.tf` | An optional connection alert | none (null in DEV) |
| `run.tf` | A precondition that the `api` keeps 1 vCPU / 1 GiB unless the F6 limits are also passed | none (DEV matches) |

**Also changed:**
- `.gitignore`: `override.tf`, `*_override.tf` (and `.json`), so a local override can't be committed.
- `docs/reports/PHASE_12_STAGING_COST_OPTIMISATION_REVIEW.md`, this report.
- The F6 files (§6).

**Local only, never in Git:**
- the planning backend override and plan files, in the session scratchpad;
- helper scripts `tf-staging.ps1` and `check_staging_plan.ps1` in `D:\STrading\docs\handoff-tools\`.

## 3. Model B as configured

| Area | STAGING setting |
|---|---|
| Project | `strading-staging-uniqueid` (number `1059947366395`), state bucket `strading-staging-uniqueid-tfstate` (prefix `env`; to be created by `bootstrap`) |
| Database | Cloud SQL PostgreSQL 16 `db-f1-micro`, zonal, 10 GiB SSD (autogrow to 20), **14 backups, PITR 7 days**, private IP only, TLS required, IAM database authentication, deletion protection |
| Valkey | Its own `SHARED_CORE_NANO` node, IAM authentication, TLS, private endpoint, no persistence, deletion protection |
| Cloud Run | `api` (public; website **off**), `admin-api` (**IAP on Cloud Run**, invoker = IAP agent only), `jobs-worker` and `media-processor` (internal only). Max instances 2 / 1 / 2 / 1, min 0, deletion protection |
| Network | Its own VPC `10.30.0.0/24`, private-services range `10.31.0.0/20`, deny-all ingress firewall. No NAT (not needed) |
| Identity Platform | Phone sign-in only, **no test numbers**, SMS region **India only**, authorised domain only `strading-staging-uniqueid.firebaseapp.com` |
| Secrets | 6 application secrets + the migration URL, each CMEK-encrypted in Mumbai and readable only by the services listed in §4.2; **no bootstrap secret** |
| Images | Its own Artifact Registry (keep 10, delete after 30 days); **Artifact Analysis** on |
| Monitoring | 10 alert policies (logs, dead letters, 5xx, database CPU/disk, **connections > 18**, uptime-failure) plus 1 uptime check on the `api` URL, owner e-mail channel (corrected 2026-11-13; earlier "11 alert policies" counted the uptime check) |
| Budget | ₹6,000 a month, alerts at 50/80/100 % and forecast (**alerts only, never a cap**) |
| Deploy identity | Its own deployer; Google accepts only `deploy-staging.yml` on `main`, started manually by account `230702542` |
| Not provisioned | Load balancer, Cloud Armor, TLS certificates, public website, bootstrap secret, billing export, Firebase apps, deploy workflow |

**Why `db-f1-micro` is enough to start** (DEV's identical tier over the last 3 days, including deployments and the 33-check acceptance run; Cloud Monitoring, read-only):

| Metric | Measured |
|---|---|
| Connections | peak **6** of about 25 |
| CPU | peak 53 %, average 13 % |
| Memory used (with cache) | ≈ 180 of 614 MiB (29 %) |
| Disk | 11 % |
| Restarts | none |

- **One metric is misleading:** Cloud SQL's "memory utilisation" reads 100 % constantly on this shared-core tier because its "usage" series reports the quota itself, so total usage is used instead.
- **One log event:** a write-ahead-log archive warning at 2026-11-11 23:15 UTC, transient, with no restart.
- **Remaining risk: connection bursts.** All pools at full overflow could exceed 25, hence the low instance caps and the alert at 18.
- **Upgrade rule:** move to `g1-small` (+₹2,044 a month) only if the alert fires repeatedly, CPU stays above 80 %, or acceptance shows connection errors.

## 4. The plan

**Saved outside Git:** `staging-model-b.plan`, plus a text copy, in the session scratchpad's `tfplan-staging` folder. It can't be applied as-is: its local planning state has no cloud backend, by design.

### 4.1 Resource by resource (all **create**; nothing updated, replaced or destroyed)

| Group | Resources | What they are |
|---|---|---|
| APIs | 23 `google_project_service` | The services Model B needs, including `containerscanning` (Artifact Analysis); `disable_on_destroy = false` |
| Identities | 8 service accounts | api, admin-api, jobs, media, migrate, clamav, invoker, deployer: one each, no keys |
| Project IAM | 25 members | `cloudsql.client` ×5, `cloudsql.instanceUser` ×4, `logging.logWriter` ×6, `monitoring.metricWriter` ×6, `memorystore.dbConnectionUser` ×2, `run.developer` ×1 (deployer). **No owner, editor, viewer or admin role** |
| Service-account IAM | 11 | Self-signing of storage URLs (api, admin-api), Pub/Sub and Tasks token minting for the invoker, deployer act-as and Workload Identity |
| Custom roles | 2 | Object deleter (delete + get only), weekly SQL export |
| Workload Identity | pool + provider | GitHub OIDC with the owner-only deploy condition |
| Network | VPC, subnet, deny-all firewall, private-services range and peering, Memorystore connection policy | Private only |
| Cloud SQL | instance, database `strading`, 4 IAM users + `postgres` (write-only password; never in state) | §3 |
| Valkey | 1 instance | §3 |
| KMS | key ring, key (90-day rotation, `prevent_destroy`), Secret Manager's encrypt/decrypt grant | CMEK for secrets |
| Secrets | 7 secrets, 1 version (migration URL, write-only), 11 reader grants | Readers: the api and admin-api keys as in DEV; the migration URL for `migrate` only |
| Storage | 5 buckets + 13 grants | quarantine, approved, previews, clamav-mirror, db-exports; public access prevention enforced, uniform access, soft delete, no force-destroy |
| Artifact Registry | repository + 7 grants | reader for the 6 runtimes, writer for the deployer |
| Cloud Run | 4 services, 2 jobs (migrate, clamav-mirror), 4 service invoker grants, 1 job invoker grant | §3 |
| IAP | 2 `iap_web_cloud_run_service_iam_member` | The owner's two Google accounts only |
| Messaging | 4 topics, 4 subscriptions (push with OIDC, dead letters), 10 publisher grants, 2 dead-letter grants, task queue and its enqueuer grant | Wake-ups and timers |
| Scheduling | 4 Scheduler jobs | sweep every 10 min, media self-test daily, signature mirror every 6 h, weekly SQL export |
| Monitoring | 11 alert policies, uptime check, e-mail channel | §3 |
| Billing | 1 budget | §3 |
| Identity Platform | 1 config | §3 |

### 4.2 Machine review (41 checks, all PASS)

- **Scope:** creations only; nothing names the DEV project or its number; every resource is in `strading-staging-uniqueid`; no DEV identity receives anything.
- **Not provisioned:** no load balancer, Cloud Armor, TLS proxy, NAT or router; the only global address is the internal private-services range; no bootstrap secret.
- **Exposure:**
  - the single public grant is `run.invoker` for `allUsers` on the customer `api` (the app and website must reach it; it authenticates every request itself);
  - `admin-api`'s only invoker is the IAP service agent, and it verifies IAP's signed assertion for audience `/projects/1059947366395/locations/asia-south1/services/admin-api`;
  - the workers are internal only;
  - the only human grants are IAP access for the owner's two accounts.
- **Secrets:** no secret in a plain environment variable; all secrets CMEK; the migration URL is written through a write-only argument, so no secret value is in the plan.
- **Runtime:** `STRADING_ENV=staging`; Firebase project `strading-staging-uniqueid`; **real Play Integrity** (not DEV's stub); no website variables.
- **Data:** the database and Valkey settings above; buckets are STAGING-named and private.
- **Identity:** phone only, no test numbers, India only, only the STAGING handler domain, e-mail sign-in off.
- **Deploy gate:** `repository` + `ref == main` + `workflow_ref == …/deploy-staging.yml@refs/heads/main` + `event_name == workflow_dispatch` + `actor_id == 230702542`.
- **Other:** the Artifact Analysis API is on; the budget is ₹6,000 (alerts only); the connection alert is at 18.

### 4.3 DEV unchanged

- **Method:** a read-only DEV plan with the new module (`-lock=false`, DEV's real state, DEV's values mounted read-only): `0 to add, 4 to change, 0 to destroy`.
- **The 4 changes:** exactly the existing revision-name resets on the four services, with every other field identical.
- **What disappeared:** the two deferred bootstrap resources (`2 to add`) are no longer listed, because they are now gated off by default.
- **Conclusion:** nothing new would change in DEV.

## 5. Cost (Model B as configured; INR, list prices)

Prices are from the Google Cloud Billing Catalog in INR, read 2026-11-12, except two labelled items. There is no billing export, so **nothing here is verified spend**.

**Fixed: billed every month, even idle:**

| Item | Monthly | Source |
|---|---|---|
| Cloud SQL `db-f1-micro` | ₹876 | catalogue (₹1.1999 an hour) |
| Cloud SQL SSD 10 GiB | ₹194 | derived (≈ ₹19.4 a GiB-month) |
| Backups (14) + PITR logs (7 days) | ≈ ₹50 | estimate (₹9.14 a GiB-month; a small database) |
| Valkey nano | ₹2,301 | catalogue (₹3.1521 an hour) |
| Valkey private endpoints | ₹0 | Google: no hourly charge for Memorystore's PSC endpoints; cross-zone traffic $0.01 a GiB ≈ ₹0 |
| Secret Manager (7 active versions; the 6 free are used by DEV) | ₹40 | catalogue (₹5.71 a version) |
| KMS (1 key version; +1 every 90 days) | ₹6 → ₹23 after a year | catalogue |
| Cloud Scheduler (4 jobs; the 3 free are used by DEV) | ₹38 | catalogue |
| Artifact Registry (~2 GiB of images) | ₹19 | catalogue (₹9.52 a GiB beyond 0.5 free) |
| Scheduled compute (sweeps, signature mirror, self-test, export) | ≈ ₹114 | estimate, ignoring Cloud Run's free tier (shared with DEV) |
| Alerting, uptime checks, Pub/Sub, Tasks, logging (< 50 GiB), budget, IAM, VPC, internal addresses | ₹0 | free tiers or no catalogue charge |
| **Fixed total** | **₹3,644** + GST ₹656 = **₹4,300** | |

**Usage-based:**

| Scenario | Releases (Artifact Analysis ₹24.8 an image) | Compute, network, storage | SMS | Usage | **Total before GST** | **GST 18 %** | **Total** |
|---|---|---|---|---|---|---|---|
| Idle | 0 | ₹0 | ₹0 | ₹0 | ₹3,644 | ₹656 | **≈ ₹4,300** |
| Normal (20 testers, 60k requests, 300 uploads, ~150 OTPs) | 3 (6 images) ₹149 | ≈ ₹288 | ₹0 (inside 10 free a day) | ₹437 | ₹4,081 | ₹735 | **≈ ₹4,816** |
| Heavy (100 testers, 500k requests, 1,000 uploads, ~1,000 OTPs) | 6 (12 images) ₹298 | ≈ ₹1,392 | ≈ 700 billable × ₹6.67 = ₹4,666 | ₹6,356 | ₹10,000 | ₹1,800 | **≈ ₹11,800** |

**Compared with the review estimate (Model B, ₹4,532 idle including Artifact Analysis):**
- **Secret Manager and KMS:** now priced exactly (₹46 instead of ₹133).
- **Newly included:** Scheduler beyond the free tier (₹38) and registry storage beyond the free tier (₹19).
- **Artifact Analysis:** moved to usage, because it's charged per promoted image.
- **Checked and found to be ₹0:** Valkey's private endpoints and alerting.

**Intentionally not provisioned yet** (cost when added):
- load balancer ₹1,738;
- Cloud Armor ₹952 (5 rules) to ₹1,143 (7 rules);
- managed TLS ₹0;
- the state bucket ≈ ₹1;
- the bootstrap secret ≈ ₹6 while it exists;
- the billing export ≈ ₹0 (§10).

**Upgrade path, only if measured:** the database at `g1-small` adds +₹2,044 a month.

## 6. F6 verification (bounded password hashing)

**Implementation reviewed** (`customer_auth/passwords.py`, `service.py`, `api/main.py`, `core/config.py`):
- **Pool:** `HashCapacity` is its own `ThreadPoolExecutor` with `workers = min(floor(vCPU), floor(25 % of memory / 64 MiB))`, which is **1** for the 1 vCPU / 1 GiB `api`. At most `8 × workers` wait; the next caller gets `PasswordWorkOverloaded` at once (no unbounded queue).
- **Release:** a slot is freed by the work's done-callback, so exceptions release it. A cancelled request still queued is withdrawn; one whose hash is running keeps its slot until the thread ends, so the memory bound holds.
- **Overload response:** `SERVICE_UNAVAILABLE` (503), `Retry-After: 2`, a fixed customer message, no internal detail. The sign-up ticket and per-phone limits are untouched.
- **Unchanged:** Argon2 parameters (64 MiB, t=3, p=2), the dummy-hash timing equalisation, all policies and limits.
- **Measured basis** (container at 1 vCPU / 1 GiB): 64 MiB per running hash; 1 at a time ≈ 0.35 s; 8 at once ≈ 0.56 s each and +513 MiB. Python reports 16 CPUs inside the 1-vCPU container, so the limits come from settings, not runtime detection.

**Tests:**
- `test_password_capacity.py` (12): sizing; the memory share; never more than the workers running; extra callers refused; failures release capacity; cancellation (queued and running) without leaks or deadlock; real Argon2 through the pool; a real 6-hash burst peaking at 1; the 503 response.
- An integration test: on a full pool, registration and sign-in answer 503 with `Retry-After`, no row is written, the ticket survives, and both succeed afterwards.

**Results (the intermittent failures are resolved as environmental; F6 is not the cause):**
- **Clean:** unit tests 1,048 passed; ruff, mypy, bandit and OpenAPI clean; `test_password_capacity.py` and the website integration tests (26) passed.
- **Flaky batch:** the 9-file integration batch on the **F6 code** (136 tests) failed **one test per run, a different one each time**:
  - `test_auth_flow.py::test_invalid_identity_tokens_are_rejected[claims0]`, then
  - `test_admin_authorization.py::test_admin_recruitment_lifecycle_with_zero_permissions`.
- **Re-runs:** each passes on its own; `claims0` passed 10 of 10 alone, and `test_auth_flow.py` passed 3 full runs (42 of 42 each).
- **Baseline:** the same 9-file batch on the **pre-F6 code** (`develop` `a5065ba`, 135 tests) **passed completely: 135 of 135** in one run.
- **Comparison (2026-11-13):** five full batches, alternating the two versions under the same conditions:

  | Run | Code | Result |
  |---|---|---|
  | 1 | F6 | **136 of 136** |
  | 2 | pre-F6 | **1 failure**: `test_sessions_p8.py::test_a_provider_can_supply_travel_and_asn_signals` |
  | 3 | F6 | **136 of 136** |
  | 4 | pre-F6 | 135 of 135 |
  | 5 | F6 | **136 of 136** |

- **The failure's cause:** a `TimeoutError` while `asyncpg` connected to the test PostgreSQL container, which is this PC's Docker-on-Windows environment; the very first timeout seen earlier was the same class.
- **Conclusion:**
  - the one-off failures move between unrelated tests (customer, Super Admin, sessions) and also happen **without** F6;
  - F6's code passed every full batch in this comparison (3 of 3);
  - **F6 does not cause them.**
- **Still open (not an F6 issue):** these environmental timeouts on this PC. GitHub CI on Linux remains the authoritative full run; it runs when you approve a push.
- **Final pre-commit validation (2026-11-13):**
  - ruff, ruff format, mypy (406 files), bandit (0 issues), OpenAPI: clean;
  - unit 1,048 passed (10 skipped, the media end-to-end tests);
  - F6 focused 17 passed;
  - customer app 544 and Super Admin 128 passed, analyze and format clean;
  - Terraform fmt and validate clean for STAGING, DEV and bootstrap.
- **The 9-file integration batch:**
  - the first run had **1 failure and 1 error**: `test_auth_flow.py::test_invalid_usernames_are_rejected[1alice]` and `test_auth_sessions.py::test_idempotency_uses_the_authenticated_principal`. Both pass alone (10 of 10), and the next two batches passed **136 of 136**.
  - Across the day, F6's code passed **5 of 6** full batches.
  - The exception's traceback wasn't kept (only the summary was recorded), so its cause is not proven. It matches the pattern of the timeouts above, which also occur without F6.


## 7. Security and isolation review

| Requirement | Design | Evidence now | Still to prove in STAGING acceptance |
|---|---|---|---|
| DEV/STAGING database isolation | Separate instances in separate projects; separate passwords and IAM users | Plan: a STAGING instance only; no DEV identity granted | Connect as a STAGING identity to the DEV instance and be refused |
| Independent migrations and rollback | STAGING's own `migrate` job and identity; the migration URL readable only by it | Plan grants | Run 0001→0029 on the empty STAGING database; a code rollback leaves the data intact |
| IAP restrictions | IAP on the Cloud Run service; invoker = IAP agent; the backend verifies the IAP assertion and audience; IAP is required in STAGING (fail closed) | Plan checks; backend tests in CI | Without a Google login: refused. With another account: refused. With the owner's: allowed |
| Least-privilege IAM | One account per workload; no basic or admin roles; resource-level grants for secrets and buckets | Plan checks | IAM review after apply (Policy Analyzer) |
| Firebase isolation | Separate Firebase project; the backend accepts only tokens whose audience and issuer are `strading-staging-uniqueid` | CI: `test_invalid_identity_tokens_are_rejected[claims0]` (another project's token refused) | A DEV token against STAGING: refused |
| Upload and storage isolation | STAGING-named private buckets; only the media processor writes approved and previews; signed URLs by the api's own identity | Plan checks | DEV's signed-upload acceptance repeated |
| Secret separation | Its own Secret Manager and KMS; values generated fresh by `seed-secrets` for STAGING, never copied from DEV | Plan | Seed, then confirm each secret's readers |
| Rate-limit isolation | Its own Valkey; nothing shared | Plan | Per-IP and per-phone 429s in STAGING don't move DEV counters |
| Contention and failure | No runtime dependency on DEV; the hashing pool is bounded; connection caps and alert | §3, §6 | Burst test of sign-ins (503s, no crash); connection peak under the acceptance load |
| Backup restore without touching DEV | Restore a STAGING backup to a **new temporary instance** (`db-f1-micro`, a few hours ≈ ₹10), verify, delete it | Separate instance | The restore test |
| Rollback and immutable promotion | Deploy by digest only; no-traffic candidates, checks, then traffic; traffic rollback to a named revision | The DEV pipeline proves the pattern | The `deploy-staging.yml` workflow (§8) and a rollback drill |

**Rules carried into STAGING unchanged:**
- customer data needs a valid session; object-level authorisation; no customer-to-customer access;
- no passwords, hashes or tokens in logs;
- no Super Admin routes on the customer API;
- strict Firebase token checks;
- rate limits;
- strict upload validation;
- standard error envelopes;
- no service-account keys;
- no public database;
- **interactive API docs refused in STAGING by the settings**.

## 8. Deploy gate, promotion and image scanning

**Gate:** the Workload Identity condition above (§4.2) is enforced by Google, so it doesn't rely on GitHub's paid environment protection rules.
- **What it guarantees:** no branch, pull request, other workflow or other account can obtain STAGING credentials.
- **Limitations:**
  - anyone who controls your GitHub account (or a token with workflow permission) could start the workflow, so keep 2FA on;
  - you approve by starting the run yourself; there is no second reviewer.

**Promotion (to build; needs one DEV IAM change, deliberately not in this plan).** `deploy-staging.yml` (`workflow_dispatch`, `main`) will:
1. take the **digest** that DEV deployed and accepted;
2. copy it from DEV's registry to STAGING's;
3. let Artifact Analysis scan it in STAGING;
4. migrate, start no-traffic candidates, check them, move traffic.

The copy needs **`artifactregistry.reader` for STAGING's deployer on DEV's repository** (read-only images, no secrets). Rollback must live in the same workflow (an input), because the condition admits only that file.

**Scanning together:**
- **CI:** Trivy blocks fixable critical or high findings at build time, and produces an SBOM.
- **STAGING:** Artifact Analysis scans each promoted digest and keeps re-evaluating it against **new** vulnerabilities, so a release candidate that was clean at build time is flagged if a vulnerability is published later.
- **Order:** the deploy step will refuse a digest that didn't come from a green `deploy-dev` run.

## 9. Future edge (documented, not provisioned)

`modules/environment/edge.tf`, activated only by setting `edge` (an owner decision when website routing or launch needs it):
- a global external Application Load Balancer with Google-managed TLS for the site, API and admin hosts;
- an HTTP→HTTPS redirect, a modern TLS policy;
- unknown hosts redirected to the site;
- Cloud Armor: per-IP throttles for the admin and API hosts, plus the preconfigured WAF (SQLi, XSS, LFI, RCE, scanners, protocol, method), each with a preview switch;
- IAP on the admin backend.

**Before activation:**
1. Switch `api` and `admin-api` ingress to "internal + load balancer" (planned with the edge).
2. Move the admin IAP audience to the backend-service format (the backend already accepts it).
3. Point the uptime check at the load-balancer host.
4. Change the deploy candidate check, because tagged `run.app` URLs become unreachable.
5. Make Hostinger DNS changes, one at a time, yourself.

**Cost:** ≈ ₹2,690 a month before GST.

## 10. Billing export (prepared; not enabled)

- **Use:** real STAGING and DEV spend for future reviews.
- **Cost:**
  - BigQuery storage for a billing export of this size is a few MB a month, inside the 10 GiB free storage;
  - queries fit inside the 1 TiB free each month.
  - **Expected ≈ ₹0.** Above the free tiers, storage is about $0.02 a GiB-month and queries about $6.25 a TiB.

**Activation steps** (you, in the console; Terraform can't configure the export itself):
1. **BigQuery → `strading-dev-uniqueid` → Create dataset:**
   - ID `billing_export`;
   - location **asia-south1 (Mumbai)** if offered, otherwise the nearest one the export page accepts;
   - no table expiry.
   - The BigQuery API is already on in DEV.
2. **Billing → (account `017F27-C90937-6B4991`) → Billing export → BigQuery export → Standard usage cost → Edit settings:**
   - project `strading-dev-uniqueid`, dataset `billing_export` → Save.
   - Optionally also **Pricing**.
3. **Data** arrives within about a day and covers both projects (the export is per billing account).

Requires: Billing Account Administrator, plus BigQuery User on the project. No service-account key or new identity.

## 11. Bootstrap token (recommendation; nothing created)

**Steps:**
1. **Roles:**
   - migration `0001` creates the group roles;
   - the migrate job's `cloud_db_users` step grants them to the services' IAM users;
   - the only password is the built-in `postgres` login, generated by Terraform as an ephemeral value and written only to the CMEK migration-URL secret, **readable only by `migrate`** and **never in state**.
2. **Approval:** you approve; `admin_bootstrap_secret_enabled = true`; a **targeted** apply creates only `admin-bootstrap-token` (CMEK) and the `secretVersionAdder` grant for `migrate`. That grant can **add** a version, never read one; no service can read it.
3. **Generate:** run one execution of the `migrate` job with arguments `python -m strading.tools.admin_bootstrap_token --hours 1 --to-secret projects/strading-staging-uniqueid/secrets/admin-bootstrap-token`.
   - The database keeps only the token's SHA-256, valid for **1 hour** and spent the moment a bootstrap starts.
   - The tool refuses to run once a Super Admin exists.
   - The job prints only the version name and expiry, never the token.
4. **Use:** read the version in your own terminal (`gcloud secrets versions access`), enter it in the Super Admin first-run screen once, then **destroy the version**.
5. **Retire:** set `admin_bootstrap_secret_enabled = false` and apply (targeted) to remove the secret and the grant.

**Where the token never appears:** Terraform state, Git, job logs. Secret Manager's audit log records who accessed the version, not its value.

The same method serves DEV when you approve it there.

## 12. Firebase for STAGING (steps for you, later; nothing changed now)

1. **Firebase console → Add project → choose the existing Google Cloud project `strading-staging-uniqueid`** (no new GCP project). Keep Analytics off.
2. **Phone sign-in:**
   - Identity Platform's configuration comes from Terraform: phone on, India only, no test numbers, the handler domain only.
   - Don't add test numbers or domains in the console: Terraform would remove them.
3. **Android apps:**
   - register `com.strading.app` and `com.strading.superadmin` with their STAGING signing SHA-1 and SHA-256;
   - their auto-created Android key stays separate from any web key.
4. **Website, only when authorised:**
   - add a Web App "STrading website (STAGING)";
   - confirm **its** Browser key by key ID;
   - write its values straight from Firebase into a new git-ignored `website-staging.tfvars`;
   - restrict that key to the STAGING site origin and to Identity Toolkit and Token Service.
5. **Never reuse anything from DEV:** no DEV value, key, app ID or test number.

## 13. STAGING acceptance checklist (after an approved apply and deploy)

1. **Deployment approval:**
   - only your manual run of `deploy-staging.yml` on `main` gets credentials;
   - a run from another branch or workflow is refused.
2. **Database:** migration 0001→0029 on the empty database; role and grant verification; connection peak under load.
3. **Backup restore:** restore to a new temporary instance, verify, delete; DEV untouched.
4. **IAP refusal tests** (anonymous, wrong account, owner).
5. **Website and Firebase:** the website stays off (404) until approved; app phone sign-in with **real SMS, only with your cost approval**; a DEV token refused.
6. **Android sign-in:** both apps against STAGING with real Play Integrity.
7. **Authorisation and cross-customer (IDOR) tests:** the DEV acceptance set (other customer 404, anonymous 401, signed uploads).
8. **Password-hashing burst** (F6): 503s with `Retry-After`, no crash, memory stable.
9. **Limits:** per-IP and per-phone limits; isolation from DEV counters.
10. **Cloud Armor:** not applicable until the edge exists.
11. **Uploads and storage:** quarantine privacy, the clean file READY, EICAR rejected.
12. **Secret exposure scans:** responses, logs and the served files (gitleaks on the repository).
13. **Error responses:** no internals.
14. **Health:** all four services Ready; `/health/ready` 200.
15. **Rollback and recovery drill:** traffic back to the previous revision; database restore drill.

**Public website launch stays blocked by:** Q-072 (password recovery), C-017 (legal review), Q-075 (Telegram link and APK) and Q-076 (referral re-check). None is complete.

## 14. Your approvals still needed

1. **Apply STAGING:**
   - first `bootstrap` (the state bucket),
   - then `envs/staging` (this plan's 187 creations, re-planned against the real state),
   - then seed the STAGING secrets with `seed-secrets`.
2. **The STAGING budget** of ₹6,000 (alerts only).
3. **The deploy gate** (§8): workflow `deploy-staging.yml`, branch `main`, your account; then I write the workflow.
4. **One DEV IAM change** for promotion: read-only access to DEV's image registry for STAGING's deployer.
5. **The bootstrap method** (§11).
6. **Firebase for STAGING** (§12), including Android SHA fingerprints from the STAGING signing keys.
7. **The billing export** (§10).
8. **Real SMS in STAGING acceptance:** cost confirmed first; the free 10 a day cover light testing.
9. **Commit and push** this branch for CI (it also carries the DEV report updates).
