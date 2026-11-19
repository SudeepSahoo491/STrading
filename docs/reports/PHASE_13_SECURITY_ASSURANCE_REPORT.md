# Phase 13 report — Security assurance and legal gates

**Status: engineering work COMPLETE (2026-11-19).** Two gates remain with the owner and outside
professionals: a lawyer's review and a professional penetration test (§4). Written for the
owner. Decisions: D-146.

## 1. What was tested and how

| Test | How | Result |
|---|---|---|
| Dependency scanning | CI on every change: `pip-audit` on the locked Python set, `npm audit` (high) on the admin web | No open finding (CI green) |
| Container scanning | CI: Trivy on the API and media images (fixable critical/high fail the build); deploy-staging refuses a candidate with such findings | No open finding |
| Static analysis | CI: Bandit, Semgrep (`p/python`, `p/security-audit`, TypeScript/React), mypy, Gitleaks over the whole history | Clean |
| DAST | OWASP ZAP 2.16.1 baseline (spider and passive rules, no attacks) on the live website and an invite-link page, run inside the isolated CI distribution | **0 failures**, 9 warnings; 2 fixed (below), the rest accepted with reasons |
| API fuzzing | New integration test `test_api_fuzz.py`: every consumer endpoint in the API's own OpenAPI schema, signed out and signed in, with generated path values, queries and bodies (wrong types, oversize, injection-shaped strings, control characters, NUL); no answer may be a server error, every refusal must be in the error envelope | Runs in CI on every change |
| Load and concurrency | 20 parallel clients for 60 s on the live website, `/v1/config/public`, `/health/ready` and a site asset; concurrency is also covered by the integration suite (orders, payments, capacity, idempotency property tests) | 3,684 requests (61 a second), **0 errors**; median ~0.2 s, 95th percentile ~1 s measured from a home connection in India |
| File-checker bursts | Measured on the live environment: a warm checker 0.5–4.6 s per file, a new instance ~25 s (ClamAV start) | Up to 3 checkers run while files wait (pay per use); waiting files stay queued in the database; wake-ups retry 20 times (D-146) |
| Threat model | All 28 threats of SECURITY_MODEL §13 reviewed against what is built (§2) | No threat without a control; residual risks listed |
| Privacy review (§66) | §3 | Done; legal review pending (§4) |

**ZAP findings.** Fixed: the forms now declare `POST` (the spider had submitted them by GET with
test values in the URL; real browsers were already stopped by the CSP `form-action 'none'`), and
the website sends HSTS. Accepted: cache-control and "storable content" on public pages and static
files (no personal data); "suspicious comments" in `site.js` (developer comments, no secrets);
"modern web application" and "authentication request" (informational); COEP for Spectre isolation
(it would block the reCAPTCHA check; COOP and CORP are set); "ZAP out of date" (the scanner itself).

**Engineering items carried from Phase 12, now done.** Refused requests log their error code
(never the message). `X-Forwarded-Proto` is not trusted; the admin web keeps an explicit origin
list. The Super Admin's Google steps keep requiring the browser's IAP account. Q-066 keeps the
current set of endpoints that need a fresh Play Integrity verdict. Both apps compile against
Android SDK 36 and NDK 27. A Play Integrity quota alert is built but off (no added cost, D-146).
Account deletion: no deletion in the app; only the owner removes an account with the owner's tool
(Q-022 and Q-053 resolved, D-146). Warm file checker: declined by the owner (cost).

## 2. Threat model review (SECURITY_MODEL §13)

| # | Threat | Built and verified | Residual risk / note |
|---|---|---|---|
| 1–3, 21–22 | Fake payment, screenshot, UTR; fake buyer/seller evidence | Evidence never finalizes alone; manual review queue; OCR and screenshot integrity; one UTR per completed order; incident counting and penalty cases | Depends on reviewers following the queue |
| 4 | Replayed webhook | No payment webhooks exist | Revisit if a payment provider is added |
| 5 | Duplicate callback | Idempotency keys, unique constraints, finalization guard | — |
| 6 | Account takeover | Firebase phone OTP with invisible reCAPTCHA, rotating refresh with reuse detection, **hardware device key on every request** (D-139), Play Integrity, step-up | SIM swap remains a phone-carrier risk |
| 7 | Phone-number abuse | E.164 + HMAC uniqueness, per-phone and per-IP limits, reCAPTCHA SMS defence, no SMS to unregistered numbers (D-143) | Account existence is answered (owner's choice, D-143) |
| 8–11 | Multi-account, referral farming, self- and circular trading | One phone per account, single immutable referrer, one level, no commission on sign-up, buyer≠seller, fraud signals and cases | Detection is signal-based; cases need review |
| 12, 28 | Stolen content, forged provenance | Rights declarations, evidence review, fingerprints, platform records only after acceptance | Human review |
| 13 | Malware uploads | Quarantine, type allow-list, ClamAV with fresh signatures and a daily EICAR self-test, no execution | — |
| 14 | API abuse | Auth, app rate limits, size limits, Play Integrity, device-key proof | No Cloud Armor edge (no load balancer, D-146 no added cost) |
| 15 | Database compromise | Private IP, IAM auth, least-privilege roles, KMS envelope encryption of phones and payment data | — |
| 16 | Admin compromise | IAP, four factors, step-up, single SUPER_ADMIN, hash-chained audit | — |
| 17 | Price manipulation | Server-side price rules and capacity (pooled, D-144) | — |
| 18–19 | Refund and chargeback abuse | Refunds controlled by staff with evidence; no cards | — |
| 20 | Reverse engineering | No secrets in the APK, R8, integrity, certificate pinning, server authority | — |
| 23 | Collusive evidence | Matching evidence never auto-verifies; relationship signals | Human review |
| 24 | Payment-instruction substitution | Per-order snapshot, approved destinations, changes blocked on active orders | — |
| 25–26 | Behaviour-score manipulation, referral-freeze farming | Server-only points; cases decided by staff; immutable history | — |
| 27 | Local content extraction | Keystore-sealed chunks, FLAG_SECURE, no export, offline viewer | Watermarking deferred (D-048) |

## 3. Privacy review (§66)

- **Collected:** phone number (encrypted with KMS; the consumer API can only encrypt), username,
  device key and integrity results, orders and payment evidence (screenshots, UTR), payment
  destinations (encrypted), support messages, audit records. No contacts, location, camera roll
  or advertising identifiers.
- **Shown:** members see usernames, never phone numbers; the website never shows another
  member's data.
- **Logs:** masked (phones, account numbers, tokens, OTPs, e-mail addresses); no query strings
  in access logs.
- **Retention:** payment evidence is removed after its retention period unless an open case or
  ticket needs it (D-119); financial and audit records are kept, append-only.
- **Deletion:** the owner removes accounts with the owner's tool (D-146); the Privacy Policy
  v1.0 (owner-approved) describes how to ask.
- **Processors:** Google Cloud (Mumbai), Firebase Authentication (phone verification).

## 4. Held by the owner or outside professionals

| Gate | Who | Status |
|---|---|---|
| Lawyer's review of the Terms, Privacy Policy, earnings wording (C-017) and APK-only distribution; Q-001, Q-002, Q-009 | Owner with counsel | Not started |
| Professional penetration test (§81), including the device key and proof of possession | Owner engages a firm | Not started |
| Change request #4: SMS without the Android app code | Owner: own SMS provider and India DLT registration | Waiting |
