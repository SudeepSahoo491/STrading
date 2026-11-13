# Phase 12 DEV: Terraform plan for approval (nothing applied)

**Date:** 2026-11-09. **Status: waiting for the owner's explicit confirmation before `apply`** (D-127 item 9).
No billable resource exists; the plan was computed read-only against `strading-dev-uniqueid`.

*Written for the owner.*

## 1. What the plan creates

`terraform plan` (Terraform 1.17.0, google and google-beta providers 7.46.2, run in the official HashiCorp container): **184 to add, 0 to change, 0 to destroy.** It also needs one tiny bootstrap step first: the private, versioned state bucket `strading-dev-uniqueid-tfstate`.

| Area | Resources | Notes |
|---|---|---|
| APIs | 22 | Run, SQL, Valkey (Memorystore), Pub/Sub, Tasks, Scheduler, Secret Manager, KMS, IAP, Identity Platform, monitoring… (Artifact Analysis **not** in DEV) |
| Network | VPC, 1 subnet, deny-all-ingress firewall, private services range + peering, Memorystore connection policy | Database and Valkey get **private addresses only** |
| Identities | 8 service accounts (api, admin-api, jobs, media, migrate, clamav, invoker, deployer), 2 custom roles, 25 project + 11 account-level grants | One identity per workload; **no keys** (the organisation forbids key creation) |
| Database | Cloud SQL PostgreSQL 16 `db-f1-micro` (**test only**), 10 GiB SSD (auto-grow to 20 GiB), 3 backups + 3 days PITR, deletion protection, TLS required, no public IP; database `strading`; 4 IAM users + the `postgres` migration login | Services log in with **IAM, no passwords**. The migration password is generated ephemerally and written only through write-only arguments: **it is never in the Terraform state**. |
| Valkey | Memorystore for Valkey, shared-core-nano, 1 node, cluster mode off, **IAM auth + TLS**, deletion protection, no persistence | Private endpoint, no hourly charge for it |
| Keys and secrets | KMS key ring `strading-dev` + key `secrets` (90-day rotation), 7 secrets encrypted with that key (CMEK), 12 reader grants | Values are seeded afterwards by `infra/scripts/seed-secrets.sh` (generated in memory, piped to Secret Manager, never overwritten) |
| Storage | 5 private buckets (quarantine, approved, previews, clamav-mirror, db-exports), uniform access, public access **prevented**, 7-day soft delete; Artifact Registry (immutable tags, keep 10) | Only `media` can write approved/previews; `api` can only *create* in quarantine |
| Cloud Run | `api` (public, app authenticates), `admin-api` (**IAP**), `jobs-worker` and `media-processor` (internal only, invoker identity only), jobs `migrate` and `clamav-mirror` | All scale to zero; max instances 3/1/2/1; images deployed later by CI |
| Messaging | 2 Pub/Sub topics + 2 dead-letter topics, push subscriptions (OIDC, 5 attempts → dead letter), 2 inspection subscriptions; Cloud Tasks queue `order-timers` | |
| Scheduler | jobs sweep (10 min), scanner self-test (daily 03:30 IST), ClamAV mirror (every 6 h), weekly logical export (Sunday 04:00 IST) | |
| IAP / identity | IAP access for `user:<owner primary Gmail>`; Identity Platform config (phone sign-in, **SMS India only**) | Secondary Gmail added when you give it |
| CI/CD | Workload Identity pool + provider (only `SudeepSahoo491/STrading`, only `refs/heads/develop`), deployer grants | |
| Monitoring and billing | Email channel, 9 alert policies, 1 uptime check, **monthly budget $60** with 50/80/100 % (+100 % forecast) | |

## 2. Resource-by-resource monthly cost (DEV, zero users, USD before 18 % GST)

Official Cloud Billing Catalog prices, asia-south1 (2026-11-09).

| Resource | Monthly |
|---|---|
| Cloud SQL `db-f1-micro` ($0.0126/h) | $9.20 |
| Cloud SQL SSD 10 GiB ($0.204/GiB) | $2.04 |
| Backups + PITR logs (~2 GiB × $0.096) | $0.19 |
| Valkey shared-core-nano ($0.0331/h) | $24.16 |
| Valkey private endpoint | $0.00 |
| Cloud Run services, idle (scale to zero) | $0.00 |
| Jobs sweep, 4,320 wake-ups × ~4 s | ~$0.46 |
| Scanner self-test, 30 cold starts | ~$0.08 |
| ClamAV mirror job, 120 runs | ~$0.32 |
| Cloud Scheduler, 4 jobs (3 free per billing account) | $0.10 |
| Pub/Sub, Cloud Tasks (free tiers) | $0.00 |
| Secret Manager, 7 versions + accesses | ~$0.43 |
| KMS, 1 key version | $0.06 |
| Artifact Registry, ~2–5 GiB of images | $0.15–0.45 |
| Buckets (mirror ~0.4 GiB) | ~$0.01 |
| Logging, Monitoring, uptime check, alerts, budget | $0.00 (free tiers) |
| Identity Platform (DEV test numbers, no SMS) | $0.00 |
| Network, idle | ~$0.00 |
| **Total** | **≈ $37.2–37.5** (≈ $44 with GST) |

**Compared with the approved estimate (DEV ≈ $38.5):** about $1 lower.
- The 10-minute media sweep was removed: it would have cold-started ClamAV 4,320 times a month (~$12). The jobs sweep now wakes the media processor only when an upload has actually been waiting for 2 minutes.
- KMS costs $0.06 instead of the $0.2 estimated.

**No material increase.** Usage costs (uploads, egress) are as in the final plan §8b.

## 3. Irreversible or security-sensitive actions in this plan

1. **Identity Platform** is enabled on the project. Google does not allow downgrading it back to legacy Firebase Auth. SMS is billed only when real phone numbers are used.
2. **KMS key ring:** Google never deletes key rings. Key versions can only be scheduled for destruction, after a waiting period. Destroying the key would make the seeded application keys unreadable. Terraform blocks this with `prevent_destroy`.
3. **Deletion protection** on the Cloud SQL instance (both Terraform and Google's API), Valkey and every Cloud Run service and job. Removing anything takes deliberate extra steps. A deleted Cloud SQL instance name cannot be reused for about a week.
4. **`allUsers` may call the customer API**, as intended: the app authenticates every request itself.
5. **GitHub trust:** the `develop` branch of this repository may deploy to DEV through Workload Identity Federation.
6. **Pub/Sub's service agent** may mint tokens as the `invoker` identity, which is how pushes authenticate.
7. **Budget:** a budget object is created on the billing account `017F27-C90937-6B4991`.
8. **Your Gmail address** is used as the alert recipient and the IAP member. It is passed as a variable, never committed, but Terraform stores it in the private state bucket.
9. **The admin API cannot be reached until the IAP step is complete** (fail closed). That needs the OAuth clients you create in the console and the app change, then the test on your phone.

Nothing in this plan deletes anything, changes DNS, touches production or creates a signing key.

## 4. Apply sequence after your confirmation

1. Create the state bucket (bootstrap), then initialise DEV with it. The bootstrap's own small state goes into the same bucket.
2. `terraform apply` of exactly the shown plan (re-planned and diffed first; any difference comes back to you).
3. `infra/scripts/seed-secrets.sh strading-dev-uniqueid`: the six application keys, generated in memory.
4. **Push `feature/p12-dev-cloud` and merge it into `develop`:** CI tests, scans and deploys DEV. This is a Git push and merge, so it needs your OK at that time.
5. Verify:
   - migrations on Cloud SQL;
   - health;
   - IAM database and Valkey logins;
   - an upload through quarantine with a clean file and the EICAR test file;
   - the scanner self-test;
   - the jobs wake-ups, timers and dead letters;
   - the per-IP limits through Cloud Run;
   - backups and a PITR clone, then delete the clone;
   - alerts and the budget.
6. **IAP with the Super Admin app:**
   - you create two OAuth clients in the Google Auth Platform console (Google retired the API for this), using click-by-click steps I'll give you;
   - I add the IAP settings and the app's Google token (`Proxy-Authorization`);
   - we test on your phone, with you watching.
7. The DEV implementation report.

## 5. Code changes already made and tested (branch `feature/p12-dev-cloud`, not pushed)

| Commit | Content |
|---|---|
| `4584289` | D-127 and the two review reports |
| `1e824fc` | F1–F5: the trusted client IP, IAP enforced in every cloud environment (sessions and the Google step bound to the IAP account), the IAM signBlob signer, cloud stores |
| `f736a26` | F6/F7, Cloud SQL and Valkey: event-driven wake-ups, worker services, in-container ClamAV with the freshness guard and EICAR self-test, Cloud SQL IAM auth, Valkey TLS + IAM |
| *(this commit)* | the upload-waiting sweep, Terraform (bootstrap + module + DEV), the seed script, the CI deploy job with Trivy, SBOM, digest deploys, the no-traffic check, rollback, Dependabot, Gradle release signing from outside the repository |

New tests include:
- client IP (13);
- IAP assertion and gate (24, including integration);
- wake-ups and push authentication (21);
- worker services (3);
- timer deadlines and the upload sweep (3);
- scanner by path, freshness and EICAR (6);
- Cloud SQL users and connector rules (3);
- Redis TLS and IAM (4);
- settings rules.

The full backend suite result is in the reply that accompanies this report.

**Not yet built** (needed before the end of Phase 12, not before this apply):
- the Play Integrity verifier (risk signal only; DEV uses the stub, which STAGING refuses);
- the Super Admin app's IAP token (needs the OAuth client IDs);
- the real Firebase configuration in both apps;
- D-128 (the web OTP referral flow and site, STAGING).

## 6. Release signing keys: your steps (Claude never generates or sees them)

**Verified:**
- package IDs `com.strading.app` (customer) and `com.strading.superadmin` (Super Admin);
- Java/keytool: Temurin 17.0.20.1 at `D:\DevTools\Java\temurin-17\bin`;
- `D:\STrading-keys` does not exist yet, so nothing can be overwritten.

**Strategy:** each app gets its own RSA 4096-bit key valid for 30 years in a PKCS12 file.
- **Direct APK distribution:** the signing identity is permanent. Every update must be signed with the same key, and App Links (`assetlinks.json`) publish its SHA-256 fingerprint.
- **Possible future Google Play:** Play App Signing can import an existing app signing key (its encrypted-upload tool), so these keys remain usable.

In **PowerShell** (`keytool` asks for the password itself, hidden, so it never appears on screen or in the command history):

```powershell
$keys = 'D:\STrading-keys'
if ((Test-Path "$keys\customer-release.p12") -or (Test-Path "$keys\superadmin-release.p12")) { throw 'A keystore already exists: stop.' }
New-Item -ItemType Directory -Path $keys -Force | Out-Null
icacls $keys /inheritance:r /grant:r "${env:USERNAME}:(OI)(CI)F" | Out-Null
$keytool = 'D:\DevTools\Java\temurin-17\bin\keytool.exe'
& $keytool -genkeypair -storetype PKCS12 -keystore "$keys\customer-release.p12" -alias customer-release -keyalg RSA -keysize 4096 -validity 10950 -dname 'CN=STrading, O=STrading, C=IN'
& $keytool -genkeypair -storetype PKCS12 -keystore "$keys\superadmin-release.p12" -alias superadmin-release -keyalg RSA -keysize 4096 -validity 10950 -dname 'CN=STrading Super Admin, O=STrading, C=IN'
# Public fingerprints only (safe to share; needed for App Links and OAuth):
& $keytool -list -v -keystore "$keys\customer-release.p12" -alias customer-release | Select-String 'SHA1:|SHA256:'
& $keytool -list -v -keystore "$keys\superadmin-release.p12" -alias superadmin-release | Select-String 'SHA1:|SHA256:'
# Properties for Gradle (no password in them):
"storeFile=D:/STrading-keys/customer-release.p12`nkeyAlias=customer-release" | Set-Content -Encoding ascii "$keys\customer-release.properties"
"storeFile=D:/STrading-keys/superadmin-release.p12`nkeyAlias=superadmin-release" | Set-Content -Encoding ascii "$keys\superadmin-release.properties"
```

Use a different strong password for each keystore and keep them in a password manager. **Building a signed release** (the password lives only in that window's memory):

```powershell
$env:STRADING_SIGNING_PROPERTIES = 'D:\STrading-keys\superadmin-release.properties'
$env:STRADING_SIGNING_PASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR((Read-Host 'Keystore password' -AsSecureString)))
flutter build apk --release
Remove-Item Env:STRADING_SIGNING_PASSWORD
```

**Encrypted offline backups** (losing a key means existing installs can never be updated):
- Make two copies, on two separate USB drives kept in different places. Each copy is an encrypted archive:
  ```powershell
  7z a -t7z -mhe=on -p "D:\backup\strading-keys-2026-11.7z" D:\STrading-keys\*
  ```
  7-Zip uses AES-256 and asks for a passphrase that is different from the keystore passwords. Alternatively use a VeraCrypt container.
- Test opening one copy.
- Write the passphrase down on paper and store it separately from the drives.
- Never put the keys in Git, Google Drive or any cloud storage, or send them by email or chat.

Gradle now refuses a keystore or properties file inside the repository. Without the two variables, a release build stays unsigned and never falls back to the debug key.
