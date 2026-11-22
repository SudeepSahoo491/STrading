# Phase 14 report — Production readiness

**Status: COMPLETE (2026-11-19).** The server is live and the owner published the customer app
0.1.1 (build 3) with the update prompt switched on. Written for the owner. Decisions: D-146.

## 1. The production environment

By the owner's decision there is **no separate production project**: `strading-staging-uniqueid`
(Google Cloud, Mumbai) is the live environment. Its Terraform name stays `staging`, because a
rename would rebuild every resource; no member ever sees it. The owner also decided on **no added
fixed cost**. A dedicated-core database and an always-warm file checker (about ₹9,000 a month)
were measured, costed and declined.

## 2. Production checklist

| Item | Result |
|---|---|
| Phone sign-in without a browser page (D-142) | reCAPTCHA Enterprise `ENFORCE` with SMS bot score; verified on the owner's phone |
| Super Admin behind IAP, phone app in the programmatic clients | Done (owner's script); Super Admin phone app signs in |
| Device security (D-139) | Hardware key attestation and proof of possession; Play Integrity mode `play` with the release certificate only |
| Certificate pinning (D-140) | In the release builds |
| Pooled resale capacity (D-144) | Flag on, model `POOLED` (owner's approval) |
| Legal documents and consent | Terms & Conditions and Privacy Policy 1.0 (owner-approved) published; every capability needs both |
| Upload policies (D-064 item 8) | `payment_evidence`, `payment_qr`, `additional_evidence`, codecs (MP4, MKV) and the V1 allow-list published |
| Reserved usernames (Q-039) | Published and enforced |
| Phone custody (Q-042) | KMS envelope encryption; the consumer API can only encrypt |
| Runtime images | OCR (PaddleOCR PP-OCRv6 Medium, models baked in and SHA-256-checked; Tesseract until 2026-11-22, D-148), FFmpeg/ffprobe, fpcalc and ClamAV checked at build time in CI; the media pipeline end-to-end test passes in CI on every change |
| Malware scanner | Signatures from the private mirror every 6 hours; daily EICAR self-test passing |
| Backups and restore | 14 daily backups, 7 days of point-in-time recovery; weekly export; restore drill passed 2026-11-15 |
| Rollback | Every release keeps tagged earlier versions; rollback drill passed 2026-11-18 |
| Monitoring | E-mail alerts: failures, dead letters, scanner, database, uptime, 5xx, unexpected permission changes, monthly budget (₹6,000, warnings only) |
| Upload bursts (owner) | Up to 3 file checkers while files wait (pay per use); waiting files stay queued in the database; 20 delivery attempts |
| Invite links | The Team tab copies `<website>/r/<code>`; the website registers with the code filled in |
| First member | The owner registers at the website's main address without a referral |
| App updates (#18) | `app.update` on the server; the app shows "Update required" or "Update available" with the website download |
| Download name (#19) | `STrading.apk` |
| Account deletion | Owner only, with the owner's tool (D-146) |

## 3. Release

| Component | Version |
|---|---|
| Server | develop `50d159b` = main `e3d06b1` (PRs #54, #56; releases #55, #57), deployed through DEV to the live environment (§5) |
| Customer app | 0.1.1 (build 3), SHA-256 `10D271DF2E6C145699FACE70E0C3D2E4EE76AFEEA559D01C984853F20BDA20AF`, release key `D3E2…5CAA`; built and published by the owner on 2026-11-19 (`app.update` latest 3, minimum 3). Members install it from the website; later builds reach them through the update prompt. |
| Super Admin app | 0.1.0, rebuilt 2026-11-19 with SDK 36, SHA-256 `5E9616D7E56EF0CFDDE87A5FFC8F80542699074F8B4B07BC81C715011EA6FAEC` (owner's local copy; build 1 on the phone still works) |

## 4. Not included (owner's decisions or outside professionals)

- A lawyer's review of the legal texts, and a professional penetration test (Phase 13 report §4).
- Change request #4: SMS without the Android app code (own SMS provider and DLT registration).
- A load balancer with Cloud Armor, a dedicated database tier and a warm file
  checker: possible later on the owner's request, each with a cost.

## 5. Release record

| Step | Result |
|---|---|
| CI on the final code (develop `50d159b`) | Green: lint and types, every unit and integration test (including the new API fuzz test), security, Semgrep, secret scan, container build, media pipeline end to end, admin web; both apps analyze and test (customer 574 tests). DEV deployed. |
| First live deploy (source `84189e1`, run 44409607164) | **Stopped safely** by the candidate check: the new API version answered 500 on readiness and never served anyone; the live version stayed. Cause: a latent Phase 12 bug: on a cold start the readiness time limit cancelled the Cloud SQL connector's one-time key setup, after which every connection failed. Fixed in PR #56: the probe runs shielded. |
| Live deploy (source `50d159b`, run 44425103932) | **Success.** api `api-00026-jiv`, admin-api `admin-api-00024-doz`, jobs-worker `jobs-worker-00017-gaz`, media-processor `media-processor-00017-fun` at 100 %; all 8 rollback tags kept. |
| Live checks | Health 200; website 200 with HSTS; the website's download link is `…/STrading.apk` (reachable); invite links configured; `/v1/config/public` answers `app_update: null` until build 3 is published. |
| Infrastructure (Terraform, applied 2026-11-19) | 0 added, 6 changed, 0 destroyed: invite links, `STrading.apk`, file checker up to 3, 20 upload wake-up attempts. No added fixed cost. |
| Owner's last step | Build 0.1.1 (build 3), then `publish-customer-apk.ps1` (uploads, verifies, switches on the update prompt), then the phone check. Steps: `docs/OWNER_RELEASE_STEPS.md` in the owner's checkout. |
| App published (owner, 2026-11-19 08:43 IST) | `STrading.apk` build 3 on the website; `/v1/config/public` answers `app_update` latest 3, minimum 3. The owner accepted the release; members install it themselves from the website. |

## 6. Release of 2026-11-22 (owner requests after testing)

| Change | What it does |
|---|---|
| OCR (D-148, PR #65) | PaddleOCR PP-OCRv6 Medium replaces Tesseract for payment screenshots, with a dedicated receipt reader (direction, masked UPI IDs, no digit corrections; anything unclear goes to review). Owner's reference set: 252/252 fields, 9/9 buyer/seller pairs, also inside the built image with networking off. About 7–10 s per screenshot. |
| Buyer reward capacity (D-147, PR #64) | Every completed purchase raises the buyer's selling capacity by the purchase reward (not the price) and shows it as its own Balance Record row. Migration `0032` credited earlier purchases the same way (audited). Message Box: "Purchase reward added: ₹11.26", "Sale reward added: ₹5.00". |
| Branded website (D-149, PRs #66, #67) | The website on Firebase Hosting (`strading-staging-web`) for `staging.firsttracker.in`; the page calls the API directly; the API answers cross-origin only on `/v1/web/*` and only for the two website addresses. `firsttracker.in` itself is untouched. |

| Step | Result |
|---|---|
| CI on the final code (develop `7708ae6`) | Green: every backend job (lint and types, tests with the real PP-OCRv6 engine, security, Semgrep, secret scan, container build, media pipeline end to end, admin web) and DEV deployed; both apps green. The first run (`f53216f`) failed only Bandit and Semgrep on the website publishing tool; fixed in PR #67. |
| Infrastructure (Terraform, applied 2026-11-22) | 3 added (Firebase Hosting API, Hosting site, custom domain), 5 changed (API CORS origins, Firebase authorised domains, revision names), 0 destroyed. No added fixed cost. |
| Website publish | Release `sites/strading-staging-web/releases/1795322622276000`; `https://strading-staging-web.web.app` serves `/`, `/r/<code>` and the assets with the same security headers. |
| Live deploy (source `7708ae6`, release PR #68, run 44997948168) | **Success.** api `api-00029-rec`, admin-api `admin-api-00027-wov`, jobs-worker `jobs-worker-00020-sub`, media-processor `media-processor-00020-yec` at 100 %; all earlier rollback tags kept. |
| Live checks | Health 200. CORS: the website's preflight 204, another origin refused. Migration `0032`: the tested buyer's Balance Record shows "Purchase reward" +₹11.26 for `ORD-HC13D1HDW88T`, remaining ₹875.26; the seller's rows unchanged (read-only check). The file checker starts cleanly; OCR runs on the next payment screenshot. |
| Domain (owner) | The owner chose `strading.firsttracker.in` and added its CNAME; Terraform replaced the custom domain (1 added, 5 changed, 1 destroyed); Firebase verified it and issued the certificate. Invite links moved to it (0 added, 1 changed). |
| Buyer price capacity (D-150, PR #70, release #72, run 45021144908) | **Success** (source `a82fc4d`): api `api-00033-dax`, admin-api `admin-api-00030-puc`, jobs-worker `jobs-worker-00023-wic`, media-processor `media-processor-00023-dim` at 100 %; all rollback tags kept. Migration `0033`: the tested buyer's Balance Record shows "Purchased …" +₹101.00 (Buy) and "Purchase reward" +₹11.26, remaining ₹976.26; the seller's rows unchanged. |
| Branded domain live | `https://strading.firsttracker.in` serves the website and `/r/<code>`; the API answers its preflight 204; invite links use `https://strading.firsttracker.in/r/<code>`. |
