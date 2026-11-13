# Phase 12 readiness and prerequisites

**Date:** 2026-11-03. **Status: Phase 12 implementation has NOT started.** Nothing was deployed, no cloud, Firebase, DNS or Play resource was created, no domain was registered, no signing key was generated and no production migration was run.

*Written for the owner, before the Phase 12 implementation command.*

Sources read: `docs/IMPLEMENTATION_PLAN.md` (Phase 12, and Phase 11's carried items), `docs/ARCHITECTURE.md` §3.5, §3.6, §6, §7, `docs/DECISIONS.md` (D-021, D-022, D-033, D-046, D-048, D-063, D-064 item 8, D-065 item 5, D-069, D-082, D-089, D-099, D-105, D-119 item 7, D-124 to D-126), `docs/ASSUMPTIONS_AND_OPEN_QUESTIONS.md` (Q-042, Q-055, Q-062 to Q-069), `docs/phase-11a/P11A_DISTRIBUTION_AND_SIGNING.md`, and the integrated code on `develop` (`cd121be`). Google's Play Integrity pages were read on 2026-11-03 (sources in §6).

## 1. What Phase 12 is (as documented)

`IMPLEMENTATION_PLAN.md`, Phase 12 "Infrastructure and delivery (cloud)":

- **Prerequisite:** the owner explicitly authorises cloud work and supplies the project, billing and domains through the console or their own tooling, never by pasting secrets into chat. Q-042 (phone-key custody, resolved as KMS envelope encryption).
- **Scope:** Terraform for dev and staging (D-021): projects, VPC, private Cloud SQL, buckets with public-access prevention, Secret Manager entries (values set by the owner), KMS, Cloud Run services, service accounts per §70, Cloud Tasks / Pub/Sub / Scheduler, load balancer with Cloud Armor and IAP, log sinks, alerts, backups and PITR; CI/CD with Workload Identity Federation.
- **Carried-in follow-ups:** the Play Integrity verifier (depends on Q-064); Firebase revocation and disabled-user checks; KMS access-token signing with `kid` rotation; the phone-key custody of Q-042; the Secret Manager HMAC key; trusted proxy headers; a migration identity that can create `citext`; B6 edge rate limits; B7 one Redis client for readiness and the rate limiter; the P6 payment-data keys through Secret Manager, then KMS; production-style images with Tesseract, FFmpeg, fpcalc/Chromaprint and ClamAV and a CI build-time check; and the GitHub branch-hygiene decision for `feature/p1-foundation` and `feature/p2-database-foundation`.
- **Verification:** the owner reviews the IaC plan before any apply; automated checks for no public buckets, no public database IP, no service-account keys and least privilege; staging end-to-end smoke tests; a restore drill.

Carried into Phases 12 to 14 by D-125 (they need cloud, signing or production services): release builds with R8 and signing (Q-064, D-089), the release-APK scan, the pinning MITM test, App Links and fresh-install referral (D-6, Q-065), push (D-10), the Play Integrity scope (Q-066), session replaced (Q-067), Q-063, D-097, the D-4 display fields, and Q-060's distribution for the Super Admin app.

Production itself (the `prod` project, a production release and go-live) is Phase 14; Phase 13 is security assurance and the legal gates. Phase 12 ends at a working **staging** environment.

## 2. Phase 12 requirements matrix

Kind: **Doc** = explicitly documented requirement; **Dec** = owner decision already made; **Inf** = technical prerequisite inferred from the code; **Open** = unresolved owner decision.

| # | Requirement | Source | Kind | Existing dependency | Current status | Required work | External dependency | Owner input | Blocker |
|---|---|---|---|---|---|---|---|---|---|
| 1 | Cloud authorisation, GCP organisation/billing, project IDs dev/staging/prod | Plan P12; ARCH §7 | Doc | — | Not started | Owner creates or names projects and billing | Google Cloud | **Yes** (accounts, billing, cost) | Yes, until given |
| 2 | Terraform in `/infra`, state in a locked GCS bucket | D-021 | Dec | `infra/` has local emulators only | Not implemented | Write modules for every resource below | Terraform, GCS | Review the plan before apply | — |
| 3 | VPC, private Cloud SQL PostgreSQL 16, IAM DB auth, PITR, encrypted backups | ARCH §3.5; D-022 | Doc | Alembic 0001–0028, roles app/admin/migrator/readonly/staff | Ready in code | Instance, private IP, IAM users, migration identity that can create `citext` | Cloud SQL | Region, size (cost) | — |
| 4 | Private buckets with public-access prevention and versioning; payment evidence separate | ARCH §3.5 | Doc | GCS-emulator code paths, signed URLs | Ready with limitations | Buckets; signed URLs through IAM signBlob (cloud path not built) | Cloud Storage | — | — |
| 5 | Secret Manager entries (HMAC keys, bootstrap token, OAuth client secret) | ARCH §3.6, §7; D-022 | Doc | Settings read env values; local keys only | Not implemented for cloud | Secret wiring at runtime; owner sets values in the console | Secret Manager | **Yes** (values, never in chat) | — |
| 6 | KMS: phone and bank envelope keys (encrypt-only API), JWT signing with `kid` rotation | Q-042/D-065 item 5; D-046 | Dec | Local AES/EC keys in settings | Not implemented | KMS key rings, envelope encryption, audited decrypt function | Cloud KMS | — | — |
| 7 | Cloud Run: api, admin-api, order-jobs worker, media-processor | ARCH §3; plan | Doc | `backend/Dockerfile`; compose services | Ready with limitations | Artifact Registry images; service accounts per §70 | Cloud Run | — | — |
| 8 | Production-style images with Tesseract, FFmpeg, fpcalc, ClamAV + CI build-time check | D-064 item 8 | Dec | Local media image used in CI | Ready with limitations | Pinned production image and the CI check; ClamAV service | — | — | — |
| 9 | Pub/Sub for the outbox (the worker polls today), Cloud Tasks, Scheduler | D-048; plan | Dec | Outbox + polling worker | Not implemented | Topics, triggers, schedules | Pub/Sub, Scheduler | — | — |
| 10 | Memorystore Redis; B7 one Redis client | ARCH §3.5; D-046 | Doc | Redis used for rate limits | Ready with limitations | Instance; B7 refactor | Memorystore | — | — |
| 11 | Load balancer, Google-managed TLS, Cloud Armor (WAF, B6 edge limits), IAP for the admin host; trusted proxy headers | ARCH §3.6; plan | Doc | App-level rate limits exist | Not implemented | LB, certificates, Armor policies, IAP, proxy-header trust | DNS | **Domain** (§3) | Yes, needs the domain |
| 12 | Firebase projects per env; revocation and disabled-user checks | ARCH §6, §7; D-046 | Doc | Firebase Auth emulator locally | Not implemented | Projects, Android config per env, server checks | Firebase | **Yes** (projects) | — |
| 13 | Google OAuth client for the Super Admin's Gmail verification | D-082; ARCH §7 | Dec | Admin sign-in built against emulators | Not implemented for cloud | OAuth client and consent screen | Google Cloud | **Yes** | — |
| 14 | Log sinks (application, security, payment, audit, fraud), Monitoring, Error Reporting, alerts | ARCH §3.6; plan | Doc | Structured JSON logs with masked fields | Ready with limitations | Sinks, dashboards, alert policies | Cloud Logging | Alert recipients | — |
| 15 | Backups, PITR, GCS versioning, a restore drill into staging | ARCH §6; plan | Doc | — | Not implemented | Policies and a recorded drill | — | — | — |
| 16 | CI/CD with Workload Identity Federation, no stored keys, deploy with revisions and rollback | ARCH §6; D-022 | Doc | `backend-ci`, `flutter-ci`, `super-admin-ci` workflows | Not implemented (tests only) | WIF pool, deploy jobs, protected `main` for prod | GitHub, Google Cloud | GitHub admin | — |
| 17 | Play Integrity verifier | Plan; Q-064, Q-066 | Open | Interface and stub only | Not implemented | See §6 | Google Cloud project | **Decision** | Yes, needs the decision |
| 18 | Referral domain, landing page, `/r/{code}`, App Links | D-069; D-6; Q-065 | Open | Backend preview/confirm/attribution built | App side not built | See §3 | Domain, hosting | **Domain**, Q-065 | Yes, needs the domain |
| 19 | Release signing and APK distribution (both apps) | D-089; D-105; Q-064 | Open | No release signing on purpose | Not implemented | See §5 | — | **Key custody decision** | Yes, for any release |
| 20 | Push (FCM) for the four pushable messages | D-10; D-078 | Doc | Deliveries logged locally | Not implemented | FCM per env | Firebase | — | — |
| 21 | Super Admin security alerts to phone and Gmail | Q-062 | Open | Alerts recorded and shown in the panel | Not implemented | Channel choice | SMS/email provider or the Super Admin app | **Decision** | Before production |
| 22 | IP location / ASN source | Q-055 | Open | Provider-agnostic interface | Not implemented | Choose a source | Data provider | **Decision** | No (signal stays off) |
| 23 | GitHub branch hygiene for p1/p2 branch names | Plan P12 | Doc | — | Open | Keep or delete two branch names | GitHub | **Decision** | No |

## 3. Referral links, domain and hosting

**Built and verified in the integrated code (`backend/src/strading/referrals/`):**

- **Codes:** `REF-` plus 12 Crockford Base32 characters (`codes.py`, `CODE_RE`); the PDF's `REF-A7H3` was an example. One code per user, created on first use, unique by a database constraint, with a status (`ACTIVE`/`BLOCKED`). Nobody types it.
- **Share link:** `share_link()` returns `<STRADING_REFERRAL_LINK_BASE_URL>/r/<code>` once the HTTPS base URL is configured; until then the app shows "Share link not available yet" (seen on the phone, 2026-11-03).
- **Attribution (D-069):** there is no code field. `POST /v1/auth/referral-preview` takes the sign-up ticket of a phone that has just passed OTP plus the code from the link, and answers only the referrer's masked username and a one-time confirmation token (`referral_attribution_offers`). The referral is recorded only after the user confirms, inside the account-creation transaction (`/v1/auth/register`). It is immutable, one referrer, no self-referral, with accountability rules (D-076) and the milestone boxes (D-124).
- **Not built:** the app does not handle `/r/` links and never calls the preview; there is no App Links intent filter in `AndroidManifest.xml`; there is no landing page.

**What Phase 12 needs (the owner supplies the domain with the Phase 12 command):**

1. **Hosts:** `api.<domain>` and `admin.<domain>` (load balancer, Google-managed TLS, IAP on admin), and the public referral host (for example `<domain>` or `go.<domain>`), which serves:
   - `/.well-known/assetlinks.json`, listing `com.strading.app` and the **release signing certificate's SHA-256**. Android verifies App Links against this file whatever the install source, so App Links work for an APK, but only after the release key exists (§5).
   - `/r/{code}`, a static landing page: it opens the app when installed (the App Link) and otherwise shows the masked inviter (optional), a download button for the APK, the install steps, and **"after installing, tap the link again before signing up"**.
   - a download page with the APK, its SHA-256 and the signing-certificate fingerprint.
2. **App work:** an intent filter with `android:autoVerify="true"` for `https://<domain>/r/*`; carrying the code into the sign-up flow; calling the preview after OTP; the "Invited by …" screen with **Confirm**; sending the confirmation token at registration.
3. **Fresh installs (Q-065, owner decision still open).** Without the Play Install Referrer the link opened before installation cannot reach the app. The owner's described flow (install, then re-open the link) works, **with one constraint from D-069: attribution happens only when the account is created.** A user who signs up before re-opening the link can no longer be attributed. The landing page and the app's first screen must say this clearly.
4. **Anti-abuse (built):** the code alone gives nothing; the preview needs a fresh OTP ticket; the preview is rate-limited and answers nothing for unknown or blocked codes; attribution is once per account.

## 4. Domain prerequisites (owner input)

- The domain itself, registered and controlled by the owner, and access to its DNS.
- DNS records to create later: A/AAAA for the load balancer (api, admin and the referral host), and any verification records the certificate needs.
- Whether the referral host is the bare domain or a subdomain.
- Not done now (by instruction): no domain registered, no DNS record, no website deployed.

## 5. Release signing and APK distribution (decision preparation)

**Current configuration (verified):**

- Consumer app `com.strading.app`: debug builds use the Android debug key; the `release` build type has **no signing config on purpose** (`mobile/android/app/build.gradle.kts`), so a release build is unsigned and can never be signed with the debug key.
- Super Admin app `com.strading.superadmin`: the same (`super-admin-mobile/android/app/build.gradle.kts`); its process is written in `docs/phase-11a/P11A_DISTRIBUTION_AND_SIGNING.md`.
- No release keystore exists; nothing signing-related is in Git (the secret scan of the worktree on 2026-11-03 found no keys).

**What the owner must decide before any release (Q-064):**

| Topic | What is needed | Recommendation |
|---|---|---|
| Keys | Two keys: one for the consumer app, one for the Super Admin app, never shared, never the debug key | Owner creates each key on a machine the owner controls (`keytool`, EC P-256 or RSA 4096, long validity) |
| Storage | Keystore file + passwords | Offline, encrypted (for example an encrypted USB drive), never in Git, chat, the APK, CI logs or the phone |
| Backup | A second encrypted copy in a separate place | Required: **a lost key means no update can ever be installed over the existing app**; every user would have to uninstall and lose the app's local data (Owned Things deliveries, Q-068) |
| Access | Who may sign | The owner only; builds on a trusted machine from a reviewed commit |
| Build procedure | Release build with R8, the key supplied at build time | Record the APK SHA-256 and `apksigner verify --print-certs` output in private release notes |
| Integrity | How users check a download | Publish the SHA-256 and the certificate fingerprint on the download page |
| Updates | How users get new versions | Same key forever; Android refuses an update signed differently; the app can show "a new version is available" from the public config (maintenance and version broadcasts exist, D-119) |
| App Links | The certificate fingerprint goes into `assetlinks.json` | Needs the consumer key before App Links can be verified |

No key is generated and no signing configuration is changed until the owner approves.

## 6. Play Integrity recommendation

Sources (Google, read 2026-11-03): [Integrity verdicts](https://developer.android.com/google/play/integrity/verdicts), [Overview](https://developer.android.com/google/play/integrity/overview), [Setup](https://developer.android.com/google/play/integrity/setup).

- **What works for a privately distributed APK:** the API needs only a Google Cloud project with the API enabled. The default verdicts are returned: `deviceRecognitionVerdict` = `MEETS_DEVICE_INTEGRITY` on genuine certified devices (on Android 13+, hardware-backed proof of a locked bootloader and a certified OS image), and `requestDetails` for binding and replay protection.
- **What does not:** `appRecognitionVerdict` is `UNRECOGNIZED_VERSION` (the certificate does not match Google Play records) or `UNEVALUATED`; `appLicensingVerdict` is `UNLICENSED` ("the user sideloads your app"). On Android 13+ the optional `MEETS_BASIC_INTEGRITY`/`MEETS_STRONG_INTEGRITY` labels are returned only to Play-licensed apps, and the optional verdicts (device activity, app access risk, Play Protect) need a project linked in the Play Console.
- **Limits:** 10,000 token requests and 10,000 server decryptions a day by default; "to be eligible for a quota increase, your app must be available on Google Play". Devices without Google Play services get no verdict. Google itself advises using it "alongside other signals … not as your sole anti-abuse mechanism", gathering telemetry before enforcing, and planning for outages.
- **Cost:** no charge for the API itself is documented on these pages (device recall may be priced later); the cost is engineering and operations.

**Recommendation (matches D-119 item 7; the owner still decides):** integrate in Phase 12 **as a risk signal only**, through standard requests on sign-in, refresh and the money/evidence/listing endpoint classes (Q-066 to be decided). Never require `PLAY_RECOGNIZED` or `LICENSED` (they would reject every genuine user of the APK). A missing, failed or unavailable verdict is never proof of fraud: it adds risk weight, can trigger step-up or review, and is logged; the server-side controls already carry the security (sessions, step-up, rate limits, payment matching, fraud rules). Stay within 10,000 requests a day. **Alternative to consider:** Android Key Attestation (a hardware-attested key whose attestation names the app package and signing certificate) gives app-identity evidence without Google Play.

## 7. P1–P11A foundations checked against the code

| Dependency | Evidence | Status |
|---|---|---|
| Backend architecture (api, admin-api, workers, media-processor) | `strading.api.main`, `strading.admin_api`, `order-jobs`, compose services; 1530 tests pass | READY |
| API readiness and contracts | `backend/openapi/api-v1.json`, `admin-api-v1.json`, drift check passes | READY |
| Authentication (Firebase phone OTP, backend sessions, Super Admin four factors) | built against the emulator; production Firebase checks are a P12 follow-up | READY WITH LIMITATIONS |
| Database migrations | Alembic 0001–0028, applied locally, reversible test passes | READY (needs the cloud migration identity) |
| File storage and private evidence storage | GCS emulator, signed URLs, scanning, retention | READY WITH LIMITATIONS (cloud signing path) |
| Configuration | `strading.core.config`, typed settings, stub integrity refused outside local/test/dev | READY |
| Secrets management | local keys in git-ignored files; no secrets in Git | NOT IMPLEMENTED for the cloud (Secret Manager, KMS) |
| Background workers | outbox + polling worker, timers, projector | READY (Pub/Sub later, D-048) |
| Notifications | Message Box built; push logged locally | READY WITH LIMITATIONS (FCM) |
| Logging and error handling | JSON logs, masked fields, envelope errors | READY WITH LIMITATIONS (sinks) |
| Security and audit logs | hash-chained audit, override chain, step-up, rate limits | READY |
| Deployment configuration | Dockerfile only | NOT IMPLEMENTED (Terraform, CI deploy) |
| Referral records and codes | §3 | READY (backend); NOT IMPLEMENTED (app link handling) |
| APK packaging | debug APKs build and run | READY WITH LIMITATIONS (release build) |
| App signing | §5 | OWNER INPUT REQUIRED |
| Deep-link support | no intent filter | NOT IMPLEMENTED (needs domain + key) |
| Maintenance mode | built (D-119), admin web and Super Admin app | READY |
| Backup and restore | — | NOT IMPLEMENTED (P12 scope) |
| Database migration strategy | Alembic in a `migrate` job, migrator role | READY WITH LIMITATIONS (cloud identity) |

## 8. Owner decisions needed (complete list, not asked yet)

1. Authorise cloud work; name the GCP organisation/billing and the dev/staging project IDs; region; spending limits.
2. The domain and its DNS access; the referral host name.
3. Release-key custody, backup and access for both apps (Q-064, §5).
4. Play Integrity: risk-signal use as recommended, and which endpoint classes ask for a verdict (Q-064, Q-066).
5. Fresh-install referral (Q-065): accept "install, then tap the link again before signing up".
6. Super Admin security-alert channel (Q-062).
7. IP-location/ASN source (Q-055), or keep the signal off.
8. Firebase projects per environment.
9. Branch-name hygiene for `feature/p1-foundation` and `feature/p2-database-foundation`.
10. Still open from earlier phases and not Phase 12 blockers: Q-057, Q-063, Q-067, Q-068, Q-069, D-097 and the consent document texts (legal, before launch).

Cost estimates are not given here: they depend on the region, sizes and traffic the owner chooses and must be taken from Google's pricing calculator at that time.

## 9. Recommended order (critical path in bold)

| Step | Task | Dependencies | Owner input | Deliverable | Acceptance | Blockers |
|---|---|---|---|---|---|---|
| 1 | **Owner decisions 1–4** | — | Yes | Recorded decisions | Written in DECISIONS | Owner |
| 2 | **Terraform skeleton, state bucket, dev and staging projects** | 1 | Plan review | `/infra` modules | `terraform plan` reviewed | 1 |
| 3 | **Network, Cloud SQL, buckets, Secret Manager, KMS, service accounts** | 2 | Secret values in console | Applied staging | Policy tests: no public bucket/IP, no SA keys | 2 |
| 4 | Code follow-ups: KMS envelope + JWT `kid`, Secret Manager wiring, signBlob URLs, trusted proxy, B7, Firebase checks, migration identity | 3 | — | Backend changes + tests | Tests pass | — |
| 5 | **Images and CI/CD with WIF; deploy api, admin-api, workers, media-processor; run migrations in staging** | 3, 4 | — | Running staging | Health checks, migrations at head | — |
| 6 | **Load balancer, TLS, Cloud Armor, IAP, DNS** | 5, domain | DNS | `api.`/`admin.` hosts | TLS valid, IAP enforced | Domain |
| 7 | Logging sinks, alerts, backups, PITR, restore drill | 5 | Alert recipients | Ops baseline | Drill recorded | — |
| 8 | Firebase staging, Google OAuth client, FCM | 5 | Projects | Real sign-in in staging | Phone OTP + Super Admin sign-in work | 1 |
| 9 | **Release signing (owner key), release builds with R8, certificate pinning** | 6, key | Key | Signed APKs | `apksigner` verified; pin test | Key |
| 10 | **Referral host: `assetlinks.json`, `/r/{code}`, download page; app App Link handling and the Confirm screen** | 6, 9 | Domain | Referral flow | Link → app → masked inviter → Confirm → attributed | Domain, key |
| 11 | Play Integrity as a risk signal | 8, decision 4 | Decision | Verifier + telemetry | Verdicts logged, never a hard block | Decision |
| 12 | Staging end-to-end smoke tests and security checks | 5–11 | — | Test record | All pass | — |

Phase 13 (security assurance, legal gates) and Phase 14 (production readiness, the `prod` project, go-live and the Phase 14 runtime checklist) follow.

## 10. Conclusion

**READY AFTER OWNER INPUT.** P1–P11A provide the application foundations Phase 12 needs (verified in code and tests). Phase 12's own work, infrastructure, secrets, KMS, deployment, signing, App Links and integrity, is not implemented yet, as planned. It cannot start until the owner gives decisions 1–4 (cloud authorisation and projects, the domain, release-key custody and the Play Integrity approach) with the Phase 12 command. No major architecture or security decision blocks it: the architecture (D-021, D-022, ARCHITECTURE §3, §6) is already chosen.
