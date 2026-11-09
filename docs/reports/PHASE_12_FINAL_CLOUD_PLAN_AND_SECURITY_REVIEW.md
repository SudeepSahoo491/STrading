# Phase 12: final cloud plan and security review (for approval)

**Date:** 2026-11-09. **Review only.** No billable resource was created, no Terraform was applied, no DNS was changed and no key was changed. This plan **supersedes** `PHASE_12_CLOUD_ARCHITECTURE_AND_COST_REVIEW.md` (the "$124" review). It follows the owner's priorities in order: (1) security and customer data, (2) independence from the laptop, (3) automation, backups, recovery and monitoring, (4) cost.

*Written for the owner, to approve before any DEV infrastructure is built.*

---

## 0. Repository security review: what the cloud plan must fix

This was a targeted review of everything the deployment touches: workers, the upload pipeline, storage, the scanner, the admin authentication, client IP handling and CI. It is not a full penetration test. CI already runs ruff, mypy, bandit, semgrep, pip-audit and gitleaks on every push.

| # | Finding (file) | Risk if deployed as-is | Fix in Phase 12 |
|---|---|---|---|
| F1 | **Client IP behind Cloud Run** (`api/routes/auth.py:64`, `admin_api/deps.py:165`). The rate-limit identity is `request.client.host`. Behind Cloud Run and the load balancer, that is Google's proxy, not the user. | Per-IP limits would treat **every user as one IP**. One attacker could exhaust the sign-in limit for everyone (denial of service), and per-IP abuse limits would stop working. | Take the client address from `X-Forwarded-For`, trusting only the exact number of Google hops for that environment. Add tests for spoofed headers. |
| F2 | **The admin API in DEV has no IAP requirement** (`staff/services.py:31`: `IAP_NOT_REQUIRED_ENVIRONMENTS` includes `dev`). STAGING and prod fail closed. *(My earlier review wrongly said DEV also required IAP.)* | A DEV admin API on a public `run.app` URL would be protected only by the sign-in factors. | Require the IAP check in DEV too (§4). |
| F3 | **No IAP header verifier exists yet.** It was planned for Phase 12 (D-013). | The admin API cannot run in STAGING at all until it exists (fail closed, which is safe). | Implement the verification of `X-Goog-IAP-JWT-Assertion` (ES256, Google keys, exact audience) and bind its identity to the signed-in Super Admin's Google account (§4). |
| F4 | **No cloud URL signer** (`storage/services.py`). Uploads and previews return `503` outside local and test. | Uploads would be impossible (fail closed, safe). | Add an IAM `signBlob` signer through the service identity, with no key file. Only the upload signer may create objects in quarantine. |
| F5 | **Cloud object stores are missing** (`owned/content_store.py`; `jobs/worker.py` `_deletion_store` returns `None` without the emulator). | Owned Things cannot open (`503`), and the retention passes silently delete nothing in the cloud. | Add the Google Cloud Storage stores using the service identity. A retention pass with no store must alert, not pass silently. |
| F6 | **The workers poll** (`jobs/worker.py`, `media/worker.py`). | It works, but only as an always-on instance or a one-minute schedule. | Event-driven wake-ups (§2). The job logic itself does not change. |
| F7 | **ClamAV in the cloud** (`media/clamav.py`, `infra/local/clamav/clamd.conf`). The worker downloads a file to temporary storage, then streams a second copy to clamd. Nothing checks how old the signatures are. | On Cloud Run, temporary storage is held in memory, so a 2 GiB file uses about 4 GiB of RAM. Outdated signatures would go unnoticed. | Scan the local file by path (one copy). Refuse to mark anything clean when the signatures are older than 48 hours: the file stays quarantined and an alert fires (§5). |
| F8 | **Firebase is emulator-only in both apps** (`super-admin-mobile/lib/core/identity.dart`). | Real sign-in cannot work yet. | Real Identity Platform/Firebase setup per environment. |

Good, already in place, and kept as-is:
- Fail-closed settings everywhere.
- Strict upload validation: content type, extension, magic bytes, structure and polyglots, codecs, archive limits, pixel limits and subprocess timeouts.
- Hashed, single-use refresh tokens with reuse detection.
- The Keystore P-256 device key for the Super Admin app.
- Separate database roles.
- Append-only audit.
- Idempotency keys.

---

## 1. Final architecture

```
                    Android customer app                    Super Admin app (private APK)
                           │ HTTPS                                   │ HTTPS + Google ID token (IAP)
 ┌─────────────────────────┼───────────────────── STAGING project ──┼──────────────────────────────┐
 │  firsttracker.in ──► Global HTTPS Load Balancer (Google-managed TLS) ◄── admin-api-staging        │
 │  api-staging ──────►   │ Cloud Armor policy (rate limits, WAF)     │ IAP on the admin backend     │
 │                        ├─► static bucket: /r/{CODE}, /download, /.well-known/assetlinks.json    │
 │                        ├─► Cloud Run api        (public via LB only; scale 0→N, max set)        │
 │                        └─► Cloud Run admin-api  (LB + IAP only; scale 0→2)                       │
 │                                                                                                   │
 │  Cloud Run jobs-worker   ◄── Pub/Sub push (outbox wake-ups)  ◄── Cloud Tasks (timers at deadline) │
 │  Cloud Run media-proc.   ◄── Pub/Sub push (upload.received)        ◄── Cloud Scheduler (sweeps)  │
 │    └ clamd inside, signatures from a private mirror bucket (Cloud Run Job refreshes every 6 h)     │
 │  (both internal-only ingress, invoker = push/scheduler identity only; dead-letter topics)         │
 │                                                                                                   │
 │  Private VPC ── Cloud SQL PostgreSQL 16 (private IP only, TLS required, backups + PITR)          │
 │             └─ Memorystore for Valkey (private endpoint, TLS + AUTH)                              │
 │  Buckets: quarantine │ approved │ previews │ referral-site │ clamav-mirror │ db-exports           │
 │  Secret Manager · KMS · Artifact Registry (+ Artifact Analysis) · Logging · Monitoring · Budgets  │
 └───────────────────────────────────────────────────────────────────────────────────────────────────┘
 DEV project: the same services and isolation, but no load balancer or Cloud Armor; Google *.run.app
 URLs; IAP set directly on the admin-api Cloud Run service; Identity Platform test phone numbers (no SMS).
 GitHub Actions ──(Workload Identity Federation, no keys)──► build · scan · push · deploy DEV;
 STAGING only after the owner approves the GitHub "staging" environment.
```

Nothing in this diagram runs on the laptop. The laptop edits code, runs Git, reviews Terraform plans, and builds and signs APKs. None of that is needed for the deployed system to keep running.

---

## 2. DEV and STAGING resource inventory

Each environment is its own project, with its own database, Redis, buckets, secrets, keys, service identities and Terraform state. **No data, database, credential or service account is shared between DEV and STAGING.** Images move from DEV to STAGING only as copies of the same digest.

| Component | DEV | STAGING | Security settings |
|---|---|---|---|
| `api` (customer FastAPI) | Cloud Run, 1 vCPU / 1 GiB, min 0, max 3, `run.app` | Cloud Run, min 0, max 5, ingress **internal + load balancer only** | Own service account; secrets mounted per service; Direct VPC egress to private ranges |
| `admin-api` | Cloud Run, min 0, max 1, **IAP on the service** | Cloud Run, min 0, max 2, LB-only ingress, **IAP on the backend** | Own service account; IAP + the four sign-in factors + device key |
| `jobs-worker` | Cloud Run, internal ingress, max 2 | same, max 3 | Not callable from the internet; invoker = Pub/Sub, Tasks and Scheduler identities only |
| `media-processor` (+ clamd) | Cloud Run 2 vCPU / 8 GiB, concurrency 1, max 1 | max 2 | Internal only; the **only** identity that can read quarantine and write approved/previews |
| `clamav-mirror` | Cloud Run Job every 6 h | same | Writes only the mirror bucket |
| `migrate` | Cloud Run Job, run by the pipeline before traffic moves | same | Only identity with the schema-owner database login |
| PostgreSQL 16 | Cloud SQL `db-f1-micro` (labelled **test only**), 10 GiB, 3-day backups, PITR 3 days | Cloud SQL `db-custom-1-3840` (1 dedicated vCPU, 3.75 GiB), 20 GiB SSD, 14 daily backups, **PITR 7 days**, deletion protection | **No public IP**, TLS required, passwords in Secret Manager, the existing separate DB roles |
| Redis-compatible | Memorystore for **Valkey** shared-core-nano, 1 node | same | Private endpoint only, in-transit TLS, AUTH; holds only rate-limit counters and short-lived nonces |
| Pub/Sub | topics `outbox-events`, `upload-received` + dead-letter topics | same | Push with OIDC tokens; 5 attempts, then dead letter + alert |
| Cloud Tasks | queue `order-timers` | same | OIDC to jobs-worker; bounded retries |
| Cloud Scheduler | sweep every 10 min, retention daily, EICAR self-test daily, mirror every 6 h | same | OIDC |
| Buckets | quarantine, approved, previews, clamav-mirror, db-exports | + referral-site (public read: pages, APK, `assetlinks.json` only) | Public access prevention on every private bucket; uniform access; soft delete; quarantine lifecycle 30 days |
| Load balancer + TLS | none | one global external ALB, Google-managed certificates for `firsttracker.in`, `api-staging`, `admin-api-staging`; HTTP→HTTPS | `api.firsttracker.in` is reserved for production |
| Cloud Armor | none (DEV data is synthetic) | one policy: per-IP rate limits (API, admin), preconfigured WAF (SQLi, XSS, LFI/RCE, scanners, protocol) | In addition to app authentication, **never instead of it** |
| Secret Manager / KMS | per-service secrets; one KMS key ring for the key custody of Q-042 | same | Each secret readable only by the service that needs it |
| Artifact Registry | 1 repository, cleanup keeps the last 10 | 1 repository (promoted digests only), **Artifact Analysis on** | Pull only by digest |
| Identity Platform | phone auth with **fictional test numbers** (no SMS cost) | real SMS, region allowlist **India only**, abuse protection | |
| Monitoring | uptime checks, alert policies, log-based alerts | same | Email to the owner |
| Budgets | monthly budget, alerts 50 / 80 / 100 % (+ 100 % forecast) | same | |

---

## 3. Automation and responsibilities

### How normal work becomes automatic (event-driven, no one-minute polling)
- **Outbox → Pub/Sub.**
  - After each commit, the API publishes the new outbox row IDs to `outbox-events` as a *wake-up*. The database outbox stays the single source of truth.
  - `jobs-worker` receives the push and runs the existing idempotent passes (`payments.jobs.run_once`, notifications). The row locks and unique keys make duplicates harmless.
- **Timers → Cloud Tasks.**
  - Whenever a deadline is set (the 29-minute lock, the 12 h, 48 h and +24 h seller clocks, evidence acceptance), a task is scheduled for that exact time.
  - The task only wakes the worker, which re-reads the database and acts only if the deadline is really due. Timers become **more precise** than one-minute polling, and cost nothing when idle.
- **Safety sweep every 10 minutes.** A Cloud Scheduler call runs the same passes, so a lost publish or a task that failed creation can never leave an order stuck. It costs about $1 a month instead of about $8 for a one-minute job.
- **Uploads → `upload-received` → media-processor.** The push handler claims the event through the existing lease, validates, scans and promotes the file. Pub/Sub retries with backoff; after 5 failures the message goes to the dead-letter topic and an alert fires. Very long files are finished by the sweep (a request may run up to 60 min).
- **Retention:** a daily scheduled pass.
- **Signatures:** refreshed every 6 h.
- **Scanner self-test:** daily.

### Deployment pipeline (GitHub Actions, Workload Identity Federation, no stored keys)
1. On a merge to `develop`: the existing tests, lint, type checks, bandit, semgrep, pip-audit and gitleaks must pass.
2. Images are built by GitHub's hosted runners (remote, not the laptop).
3. **Trivy scans the image in CI. A critical or high finding that has a fix blocks the pipeline**, unless it has a documented exception with an owner-approved expiry date (`security/scan-exceptions.yaml`).
4. The image is pushed to DEV Artifact Registry by digest.
5. DEV: the `migrate` job runs, then a new revision deploys **with no traffic**. Smoke tests run against its tagged URL, and **only then** does traffic move. A failing build never serves users.
6. **STAGING needs the owner's approval** (GitHub environment `staging`, required reviewer: you). The same digest is copied to STAGING's registry, Artifact Analysis must report no blocking findings, then the same migrate → no-traffic → smoke → traffic steps run.
7. **Rollback:** a one-click workflow moves traffic back to the previous known-good revision. Migrations are additive (expand and contract), so the previous revision keeps working.
8. Workload Identity Federation is restricted to `SudeepSahoo491/STrading`. The DEV deployer is accepted only from `develop`; the STAGING deployer only from the `staging` environment. There are no service-account keys anywhere.

### Who does what

| Automatic | Needs your approval | Needs you (manual) |
|---|---|---|
| Scaling, restarting failed instances, health checks | Promoting a release to STAGING | Each Hostinger DNS change (one at a time, as agreed) |
| Job delivery, retries, dead-lettering, timers, sweeps | Every Terraform apply (I show the plan first) | Generating the signing keys and keeping their offline backup |
| Upload scanning and promotion; signature updates; daily self-test | A database restore or switch-over | Building and signing APKs on the laptop, then running the upload script |
| Backups, PITR logs, weekly export, Cloud SQL patching (maintenance window) | Any scan exception | Reading alert emails and deciding |
| Deploy to DEV after tests and scans pass | A new paid service, or a budget change | Paying the Google Cloud bill; 2-Step Verification on both Gmail accounts |
| Alerts, budget emails, log retention | P13, P14, production | Super Admin decisions in the app |

---

## 4. Super Admin: IAP compatibility and security review

**What the app does today** (inspected: `staff/android.py`, `staff/services.py`, `admin_api/deps.py`, `super-admin-mobile/lib/core/*`):
- **Sign-in:** password → Firebase phone OTP → Google sign-in **through Firebase** (a Firebase/Identity Platform ID token) → authenticator code.
- **Device registration:** a non-exportable Android Keystore P-256 key, registered with a signed statement.
- **Tokens:** an opaque 10-minute access token in `X-Staff-Session`. The single-use refresh token works only with a fresh device-key signature and a nonce, and reuse revokes the session.
- **Limits and protections:** a 12-hour absolute session, never extended; step-up with the action password; audit on every action.
- **IAP:** STAGING and prod refuse everything because no IAP verifier exists yet (fail closed); DEV is exempt (F2).

**What Google documents** (docs.cloud.google.com/iap/docs/authentication-howto, checked 2026-11-09):
- **Token:** a native Android app may call an IAP resource with a **Google ID token from Google Sign-In** whose audience is the IAP OAuth client ID. The app's own Android OAuth client must be on the IAP **programmatic-access allowlist**.
- **Header:** sent as `Authorization: Bearer …`, or as `Proxy-Authorization: Bearer …` when the app uses `Authorization` itself.
- **Identities:** "Identity Platform and Workforce Identity Federation identities are not supported for programmatic access."
- **External accounts:** a custom OAuth client is needed for users outside the organisation.
- **Cloud Run:** IAP can be enabled directly on a Cloud Run service (no load balancer).

**Is IAP compatible?**
- **Yes, with one addition.** The Firebase ID token the app uses now cannot pass IAP. However, your two Super Admin accounts are ordinary Gmail accounts, which **are** Google identities.
- The app therefore needs to fetch one more token: a Google ID token for the IAP audience, through Android Credential Manager.
- It sends that token in `Proxy-Authorization` on every admin request, next to its existing headers. Nothing in the four factors, the device key or the 12-hour session changes.
- Google ID tokens last about one hour and are renewed silently. The account picker appears only if silent renewal fails.

| | A. Keep IAP (recommended) | B. No IAP, hardened app-level protection |
|---|---|---|
| Who can reach the admin API | Only requests carrying a valid Google token for one of the **two allowed Gmail accounts**. Everyone else is stopped at Google's edge and never reaches STrading code. | Anyone on the internet can reach the sign-in endpoints; protection starts in our code. |
| Factors | IAP Google account + password + phone OTP + Google (Firebase) + authenticator + device key | The same five, without the IAP layer |
| Brute force and scanning | Absorbed by Google before our code | Cloud Armor and Redis rate limits |
| Changes needed | IAP verifier in the backend (F3), required in DEV too (F2). The verified IAP identity must equal the signed-in admin's Google account. Credential Manager in the app, plus `Proxy-Authorization` on every request. A custom OAuth client with an `openid email` scope only. Both Gmail accounts granted IAP access, so recovery still works with the secondary account. | Per-request device-key signatures over the method, path, body hash, timestamp and nonce, with nonces kept in Valkey (replay protection). A generic 404 for unauthenticated calls. Strict Cloud Armor limits on the admin host. Certificate pinning in the app. |
| Usability | One Google account choice at first sign-in; otherwise invisible | Unchanged |
| Cost | IAP itself is free; the load balancer exists in STAGING anyway | $0 |
| Residual risk | Depends on the Gmail accounts' own security: use 2-Step Verification and passkeys on both | Larger attack surface |

**Recommendation: A, keep IAP**, as you prefer, subject to one gate: a **free DEV test** that the real Super Admin APK passes IAP on Cloud Run with the custom OAuth client, done with you watching on the phone. If Google refuses the flow in practice, I come back to you with B in full before changing anything.

Both options keep and need:
- tests for unauthenticated, expired, forged, wrong-audience, replayed and wrong-role requests;
- the existing audit;
- no service-account key or shared secret in the APK, ever.

---

## 5. Uploaded-file malware scanning (customer content)

**Existing implementation, kept:**
- **Validation order** (`media/pipeline.py`): executables, scripts and installers are refused → the type is detected from the content, and must match the declared type and the extension recorded at upload, within the policy's allowlist and size → the structure must be exactly that format (polyglots and corrupt files are refused) → codec rules → the archive rules (zip bombs, path traversal, nesting, encryption, ratio) → SHA-256 → **ClamAV: "nothing is clean without a completed clean scan."**
- **Errors and timeouts** are retried and never treated as clean.
- **ClamAV limits** (`clamd.conf`): `AlertExceedsMax`, `AlertEncrypted`, `AlertBrokenExecutables`, `MaxRecursion 16`.
- **Pillow** has a pixel-bomb guard, and every tool has a subprocess timeout.

**In the cloud:**
1. **Quarantine first.** The app receives only a short-lived signed PUT into the private `quarantine` bucket, bound to the exact type and a maximum size, so storage itself refuses anything else.
2. **Nobody can read quarantine except the media-processor identity.** Nothing serves files from it: previews come only from `previews` and Owned Things content only from `approved`, and **only the media-processor identity can write those two buckets.** Bypassing the scan through another endpoint is therefore impossible by IAM design, not just by code.
3. **Trigger:** the `upload.received` outbox event → Pub/Sub → media-processor. The sweep catches anything missed.
4. **Scanner:** clamd runs inside the media-processor container and loads its signatures from the private `clamav-mirror` bucket at start (a cold start takes about 30–40 s, fine for background processing).
5. **Signature updates:** a Cloud Run Job runs `freshclam` (or `cvdupdate`) every 6 hours into the mirror. This follows Google's published reference architecture for malware scanning of Cloud Storage uploads, and respects ClamAV's download rate limits.
6. **Freshness guard (new):** if the loaded signatures are older than 48 hours, or clamd will not start, every file stays quarantined (a retry, never clean) and an alert fires.
7. **Self-test (new):** a daily scheduled check scans the harmless EICAR test string and must get `FOUND`, otherwise an alert fires. Scanner errors, dead letters and the signature age are on the monitoring dashboard.
8. **Audit:** results are logged, and rejections are written to the existing audit and security log. A rejected object stays in quarantine for 30 days for investigation, then is deleted by the bucket's lifecycle rule.
9. **Memory:** clamd scans the downloaded file by path (one copy, F7), on an 8 GiB, concurrency-1 instance.

---

## 6. Container and supply-chain scanning (a different job from §5)

- **CI (every build, free):**
  - pip-audit (dependencies), bandit and semgrep (code), gitleaks (secrets);
  - **Trivy on the built image**, blocking critical and high findings that have a fix;
  - **SBOM** recorded with each image.
- **Artifact Analysis** on the **STAGING** registry: scans each promoted image and keeps watching for **new** vulnerabilities in images in use, with an alert on a new critical or high finding. Running it on STAGING only (not DEV) avoids paying twice for the same digest.
- **Policy:**
  - critical and high findings with a fix block deployment;
  - findings with no fix need a dated exception that you approve;
  - medium and low are reported.
- **Maintenance:**
  - Dependabot for pip, pub, npm, GitHub Actions and Docker base images (`python:3.12.x-slim`, `clamav`);
  - a weekly scheduled rebuild picks up base-image fixes;
  - deploys use digests only.

---

## 7. Backup, recovery and monitoring plan

- **Cloud SQL:**
  - automated daily backups (STAGING 14 kept, DEV 3), PITR (STAGING 7 days);
  - deletion protection, with backups retained after instance deletion;
  - a weekly logical export to the `db-exports` bucket (soft delete, separate from the instance).
- **Storage:** soft delete on every bucket; the approved originals are never deleted except by the audited retention pass.
- **The real restore test (in STAGING, before acceptance):**
  1. a PITR clone to a new instance at a chosen minute;
  2. check the migration version, row counts, and the hashes of the ledger and audit chains;
  3. point a test API revision at it and run the smoke tests;
  4. measure the time, then delete the clone.

  The measured time goes into the acceptance report. **Recovery is called proven only after this test passes.**
- **Monitoring:**
  - uptime checks on the API health endpoints and the referral site;
  - alerts on 5xx error rates, latency, instance crashes, dead-letter messages, sweep failures, the scanner self-test, signature age, Cloud SQL CPU, storage and connections, backup failures, and budget emails;
  - a log-based alert when **any resource is created or IAM is changed by anyone other than the deployer identity**.

### What happens if…

| Event | What happens | Your action | Honest recovery time |
|---|---|---|---|
| 1. The laptop is destroyed | **Nothing stops.** Code is on GitHub, Terraform state and everything else are in Google Cloud. | Restore the signing keys from the offline backup to a new PC. **Without that backup, app updates become impossible** (users would need to reinstall). | 0 for the service |
| 2. An API instance fails | Cloud Run replaces it automatically; requests retry | None | seconds |
| 3. A deployment breaks the app | It is caught by the smoke tests before receiving traffic. If a bug gets through anyway, one-click rollback. | Trigger the rollback (or approve it) | ~5 minutes |
| 4. Database corrupted (mistake or attack) | PITR clone to the minute before the damage, then switch the services to it | Approve the restore point | ~30–90 minutes; changes after the restore point are lost |
| 4b. The database zone fails | Zonal instance: **no automatic failover**. Restore the latest backup into another Mumbai zone. | Approve | ~1–2 hours |
| 5. A Mumbai region outage | **STrading is down until Google restores the region.** There is no cross-region standby in Phase 12. | Wait | as long as Google's outage |

**Not provided in Phase 12, and not claimed:** zero downtime, automatic failover (a regional "HA" database, about 2× the database cost) and cross-region disaster recovery (backup copies and a rebuild plan for `asia-south2` Delhi). These are Phase 14 decisions.

---

## 8. Itemised monthly cost

Prices are in USD, before tax, from the official Cloud Billing Catalog API (asia-south1), read on 2026-11-09:
- Cloud SQL $0.0496 per vCPU-hour and $0.0084 per GiB-hour; micro $0.0126 per hour; SSD $0.204 per GiB-month; backups $0.096 per GiB-month.
- **Valkey shared-core-nano $0.0331 per hour**; Memorystore for Redis Basic $0.063 per GiB-hour; an e2-micro VM about $8.5.
- Load balancer $0.025 per hour (first 5 rules); Cloud Armor $5 per policy + $1 per rule + $0.75 per million requests.
- Cloud Run (request-based) $0.000024 per vCPU-second, $0.0000025 per GiB-second, $0.40 per million requests.
- Pub/Sub first 10 GiB free; Cloud Tasks first 1 M operations free; uptime checks first 1 M free (no alerting charge was listed in the catalog).
- **Artifact Analysis $0.26 per image scanned.**
- Egress to India $0.12 per GiB; storage $0.023 per GiB-month; **SMS to India $0.07**; Secret Manager / KMS $0.06 per version.

Cloud Run's free allowance is ignored, so the figures are conservative. **18% GST is added on the invoice.**

### 8a. Zero users, both environments

| Resource | DEV | STAGING |
|---|---|---|
| Cloud SQL instance | $9.20 (micro, test only) | $59.20 (1 dedicated vCPU, 3.75 GiB) |
| Cloud SQL storage | $2.04 (10 GiB) | $4.08 (20 GiB) |
| **Backups** (automated + PITR logs + weekly export) | $0.40 | $1.10 |
| Valkey (managed) | $24.16 | $24.16 |
| Load balancer | — | $18.25 |
| Cloud Armor (1 policy, 7 rules) | — | $12.00 |
| APIs, workers, media (idle, scale to zero) | $0 | $0 |
| Sweeps, timers, signature mirror, EICAR self-test | $1.20 | $1.20 |
| Pub/Sub, Cloud Tasks, Scheduler (free tiers) | $0 | $0 |
| Secret Manager + KMS | $1.40 | $1.40 |
| Artifact Registry storage | $0.15 | $0.15 |
| **Image scanning** (Trivy free; Artifact Analysis ~6 promoted images) | $0 | $1.60 |
| Logging / Monitoring / budgets (free tiers) | $0 | $0 |
| Network (idle) | $0 | ~$0.10 |
| SMS | $0 (test numbers) | $0 |
| **Total before GST** | **≈ $38.5** | **≈ $123.2** |
| **With 18% GST** | ≈ $45 | ≈ $145 |

**Both environments, zero users: ≈ $162 a month (≈ $191 with GST).**

| Fixed vs variable at zero users | DEV | STAGING |
|---|---|---|
| Fixed (always charged) | $37 | $120 |
| Variable (scheduled checks, scanning, network) | $1.5 | $3 |

### 8b. Moderate test activity (20 testers, ~60,000 API requests, 300 uploads, ~6 GiB downloads per month)

| Additional cost | DEV | STAGING |
|---|---|---|
| Compute: APIs, workers, media incl. clamd cold starts | ~$2 | ~$3 |
| Network egress (~6 GiB) | ~$0.7 | ~$0.7 |
| Storage growth | ~$0.2 | ~$0.2 |
| SMS (DEV test numbers; STAGING ~150 real OTPs) | $0 | ~$10.5 |
| Cloud Armor requests | — | ~$0.1 |
| **Monthly total** | **≈ $41** | **≈ $138** |

**Both environments with moderate testing: ≈ $179 a month (≈ $211 with GST).**

### 8c. Increasing customer usage (one environment with the STAGING shape; this is what production would roughly cost, a Phase 14 decision)

Assumptions per monthly active user: 1.3 OTP SMS, 300 API requests, ~25 MB downloaded, ~2 uploads.

| MAU | Database (zonal) | Fixed others (Valkey, LB, Armor, sweeps, secrets, scanning) | SMS | Compute + network + storage + logging | **Total / month** | With GST | Regional HA database adds |
|---|---|---|---|---|---|---|---|
| 100 | $64 (1 vCPU) | $60 | $9 | $1 | **≈ $134** | ≈ $158 | +$63 |
| 1,000 | $67 | $60 | $91 | $8 | **≈ $226** | ≈ $267 | +$66 |
| 10,000 | $147 (2 vCPU / 8 GiB, 100 GiB) | $63 | **$910** | $75 | **≈ $1,195** | ≈ $1,410 | +$142 |

**SMS is the dominant cost as usage grows.** STrading already keeps users signed in, so an OTP is sent only on a new phone or for the web referral check. The protections:
- India-only SMS region policy;
- per-phone and per-IP limits;
- abuse protection on the web OTP page (it also stops SMS-pumping fraud, which is a real billing risk).

### 8d. Cost of each important security component (STAGING)

| Component | Monthly | |
|---|---|---|
| Cloud Armor | $12 + $0.75 per million requests | |
| IAP | $0 | |
| Private networking for SQL and Valkey | $0 | |
| Malware scanning | ~$0.3 idle; ~$0.003 per cold-start upload | |
| Image scanning | ~$1.6 | |
| Secret Manager + KMS | ~$1.4 | |
| Monitoring and alerts | $0 within free tiers | |
| Backups + PITR + exports | ~$1.1 | |
| Budgets | $0 | |
| **Total** | **≈ $16 a month** | That is about 13% of the STAGING bill. Nothing essential is removed to save money. |

---

## 9. Differences from the previous "$124" estimate

| Item | Previous ($124) | Now | Why | Monthly effect |
|---|---|---|---|---|
| DEV Redis | e2-micro VM, self-managed | **Memorystore for Valkey (managed)** | No VM to patch, firewall or recover; TLS + AUTH; private endpoint. Valkey nano is cheaper than Memorystore for Redis ($24 vs $46). | +$15.7 |
| STAGING Redis | Memorystore for Redis 1 GiB ($46) | **Valkey nano ($24)** | The same managed protections; a Redis-compatible protocol | −$21.8 |
| STAGING database | micro (shared core) | **1 dedicated vCPU, 3.75 GiB**, 14 backups, PITR 7 days | A realistic release candidate; a shared-core micro is a test instance. Still zonal, **not HA**. | +$52 |
| STAGING Cloud Armor | 1 policy, about 3 rules | 1 policy, 7 rules (rate limits + the full preconfigured WAF set) | Network protection in addition to authentication | +$4 |
| Order jobs | Cloud Run Job every minute (~$8) | **Event-driven** (Pub/Sub + Cloud Tasks) + 10-min sweep (~$1.2) | You asked for no one-minute polling; timers are also more precise | −$6.8 per env (−$13.6) |
| Media | event-driven | event-driven **+ signature mirror, freshness guard, EICAR self-test** | A scanner that is updated, monitored and tested | +$0.3 |
| Admin API | IAP removed (D-127 draft) | **IAP kept** + Google ID token in the app | Your preference; Google documents a native-app flow | $0 |
| Image scanning | not costed | Trivy in CI + Artifact Analysis on STAGING | Supply-chain security | +$1.6 |
| DEV SMS | not specified | test phone numbers | No SMS cost or abuse risk in DEV | $0 |
| Budgets, anomaly alerts | not included | included | Your request | $0 |
| **Total, zero users** | **$124** | **≈ $162** (≈ $191 with GST) | | **+$38** |

**Cheaper options** (not recommended, but available):
- STAGING database on shared-core `db-g1-small`: −$28.5 (a shared core, no SLA);
- Artifact Analysis off: −$1.6 (CI scanning only);
- a DEV Redis VM: −$15.6 (and you take on maintaining it).

---

## 10. Billing protection

- **Budgets:** one per project, with emails at **50%, 80% and 100%** of actual spend and at 100% of *forecast* spend, to the owner's email.
  - Suggested amounts: **DEV $60**, **STAGING $180** (your decision).
  - **These are warnings, not limits:** Google keeps charging after 100%.
- **Spend caps:** Google Cloud has no general hard spending cap. The only documented automatic stop disables billing on the whole project from a budget notification, which **stops every service**: the database, the APIs, storage access. Resources can even be deleted if billing stays off. **I will not set this up.** If you want it, the only reasonable place is DEV (disposable data), and only with your explicit approval.
- **Limits that actually stop runaway cost:**
  - Cloud Run maximum instances on every service;
  - a storage auto-increase cap on Cloud SQL;
  - Cloud Armor rate limits;
  - SMS region allowlist + per-phone and per-IP OTP limits + abuse protection;
  - quotas on Identity Platform SMS;
  - lifecycle rules on buckets;
  - the alert on unexpected resource creation.

---

## 11. Owner decisions needed (nothing is created before these)

1. **Approve this architecture and the ≈ $162/month zero-user budget** (≈ $191 with GST), region `asia-south1`, separate DEV and STAGING projects.
2. **Database:** STAGING `db-custom-1-3840` (recommended) or `db-g1-small`; DEV `db-f1-micro` (test only).
3. **Redis:** Memorystore for Valkey nano in both environments (recommended).
4. **Super Admin:** keep IAP (option A), with the free DEV test on your phone first. Fall back to B only after you see the full design.
5. **Code changes F1–F8** (client IP, IAP verifier and DEV requirement, cloud signer and stores, event-driven wake-ups, scanner freshness and self-test, real Identity Platform), recorded as new decisions. D-128 (the web-OTP referral flow) stays as proposed.
6. **Deployment:** automatic to DEV after tests and scans; STAGING only with your approval in GitHub; the vulnerability policy as in §6.
7. **Budgets:** DEV $60, STAGING $180, alerts at 50/80/100%; **no** automatic billing shut-off (or DEV only, if you want it).
8. **Signing keys:** you generate both keystores in `D:\STrading-keys\` with my commands, never in Git, with an encrypted offline backup.
9. **Backup retention:** STAGING 14 daily backups + 7-day PITR; DEV 3 days.

After approval: **DEV first** (Terraform plan shown to you, then apply, deploy, the IAP test, the scanner tests), validated and reported; then STAGING under the same rules, with the real restore test. P13 and P14 remain separate approvals.
