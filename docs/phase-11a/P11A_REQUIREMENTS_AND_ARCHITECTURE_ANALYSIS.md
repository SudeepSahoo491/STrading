# Phase 11A: Requirements and Architecture Analysis

**Historical (written before the build).** P11A was then built (D-105 to D-124) and closed as complete on 2026-11-03 (D-125). **Original status: analysis only.** P11A implementation had not started. Q-060 remains open. Nothing here is an approved decision; every proposal below needs the owner's approval. No code, migration, contract, credential or production system was touched. Written 2026-11-01 against `feature/p11-message-box` at `b2887ac`.

**How to read this report:** "Proposal" means a recommendation awaiting approval. Requirement IDs (D-xxx, Q-xxx, C-xxx, §xx) are the project's own. New labels here (P-1, AT-01, T-01, OD-1) exist only inside this report and are not decision IDs.

## Reading coverage

The documentation is about 1 MB. Not all of it was read word for word.

| Coverage | Material |
|---|---|
| Read in full | `docs/SECURITY_MODEL.md`; `staff/sessions.py`; `admin_api/security.py`; `admin_api/main.py`; `core/config.py`; `core/middleware.py`; `staff/crypto.py`; D-082; D-083; Phase 11A to 14 of `IMPLEMENTATION_PLAN.md`; Q-060, Q-062, Q-064; `admin-web/README.md` |
| Read in part | D-087 (items 4 and 22 cut off at the end); `API_CONTRACT.md` §12 (long rows cut off); `staff/recovery.py`; `admin_api/deps.py`; `admin_api/routes/auth.py`; `admin-web/src/api/client.ts`, `session.tsx`, `App.tsx` |
| Searched for every reference to D-082, D-083, D-087, Q-060, Q-062, 11A and the Super Admin app, not read in full | `MASTER_SPEC.md`, `ARCHITECTURE.md`, `DATABASE_MODEL.md`, `UI_SPEC.md`, `ASSUMPTIONS_AND_OPEN_QUESTIONS.md`, `docs/design/*`, the rest of `DECISIONS.md` |
| Not reviewed | `admin-web/src/pages/*` line by line. The Android screen detail in section 6 comes from the routes and the API, so it must be confirmed against those pages before each screen is built |

`backend/README.md` does not exist.

## 1. Executive summary

P11A is a **separate Android app for the single Super Admin**, on the existing `admin-api`. It covers D-082 sign-in and recovery, a 12-hour rotating-refresh session, step-up for sensitive actions, and the Super Admin panel's queues and actions.

**The most important finding: P11A cannot be Android-only.** P10 built the admin API for browsers. The Android session the app needs does not exist yet. D-087 item 6 says so directly: "P10 issues web sessions only (the app's rotating refresh is Phase 11A)."

| Exists today | Missing for Android |
|---|---|
| `client_type` allows `ANDROID`; database caps it at 12 hours | `create_session` always writes `WEB` |
| Session list, logout, revoke-all, step-up | Any refresh endpoint or refresh-token storage |
| 129 authorized operations with central capability checks | A way to send a session without a cookie: `Authorization` is refused outright |
| 40 capabilities, ADMIN refused everywhere | Idle rule by client type: the 15-minute idle timeout applies to every session |

So P11A needs a **small backend addition** (a new migration, new endpoints, changes to session code). Section 4.3 sets this out for owner approval. It is required by D-083 item 3, not an invented feature.

**Recommendations:**
- **Architecture:** a separate Flutter app in its own top-level folder.
- **Q-060:** a privately distributed signed APK, a device-held key, and server-side limits as the real protection.
- **Git:** do not branch from `develop` (section 14).

**P11A is not blocked by Orders, checkout, refunds screens or D-097.** It is blocked by Q-060 and the owner decisions in section 15.

## 2. Full P11A requirements

| ID | Requirement | Source |
|---|---|---|
| R-01 | A separate Android app for the Super Admin only | D-083 item 4; plan Phase 11A |
| R-02 | Never part of the consumer APK | §61; D-083 item 4 |
| R-03 | Uses the same admin-api | D-083 item 4 |
| R-04 | D-082 login | Plan Phase 11A |
| R-05 | D-082 recovery | Plan Phase 11A |
| R-06 | Persistent session across normal restarts, on rotating refresh | D-083 item 3 |
| R-07 | At most 12 hours, then full re-login | D-083 item 3 |
| R-08 | Ends earlier on logout (which revokes), revocation, security event or required re-authentication | D-083 item 3 |
| R-09 | Fresh step-up for sensitive operations | D-083 item 3; SECURITY_MODEL §4 |
| R-10 | Password or factor changes and suspicious events can revoke sessions | D-083 item 3 |
| R-11 | The Super Admin panel's queues and actions | Plan Phase 11A |
| R-12 | Automated scan: consumer APK has no admin code | Plan verification |
| R-13 | Logout revokes the session | Plan verification |
| R-14 | Re-login required after 12 hours | Plan verification |
| R-15 | Password or factor change revokes the app's session | Plan verification |
| R-16 | Distribution and device security decided first | Q-060 |
| R-17 | Tokens and keys held through Keystore; no plaintext token storage | SECURITY_MODEL §5 |
| R-18 | No secrets embedded; a pipeline scan of the APK | SECURITY_MODEL §9 |
| R-19 | R8, `debuggable=false`, no backup, cleartext off, pinning with backup pins | SECURITY_MODEL §9 (release stage) |
| R-20 | Consumer tokens refused; staff identities separate | SECURITY_MODEL §1, §3.2, D-087 item 9 |
| R-21 | Every admin action audited with reason | SECURITY_MODEL §10, §11 |
| R-22 | Local development uses the Firebase Auth emulator | D-082 notes |
| R-23 | Owner rule: no real Super Admin credentials, no production | Owner instruction for P11A |

## 3. D-082 and D-083 traceability

| Requirement | Backend today | API | Tests | Android work |
|---|---|---|---|---|
| Password, then phone OTP, primary Gmail, TOTP | Built, order enforced | `/auth/login`, `/auth/flow/phone`, `/auth/flow/google`, `/auth/login/complete` | `test_sign_in_needs_every_factor_in_order` | Four-step flow UI; Firebase phone and Google in the app |
| Secondary Gmail not used for sign-in | Built | Same | Same | None |
| Each Firebase token earned after the flow began | Built | Same | `test_a_firebase_token_from_before_the_flow_is_refused` | Fresh sign-in per flow, no cached token |
| Five failures end a flow; generic errors | Built | Same | `test_wrong_password_and_unknown_user_look_the_same_and_are_audited` | Generic messages only |
| TOTP never replayed | Built | `/auth/login/complete` | `test_an_authenticator_code_is_never_accepted_twice` | Wait for the next code on refusal |
| Recovery: phone and both Gmail, 24-hour wait, one pending | Built, database CHECK | `/recovery`, `/recovery/request`, `/recovery/{id}/complete` | `test_admin_recovery.py` (9 tests) | Recovery UI; safe holding of the completion token (OD-7) |
| Alerts per channel | Recorded locally; delivery is Q-062 | `/auth/alerts` | Recovery tests | Alert list |
| Password change after step-up | Built | `/auth/password` | `test_password_change_revokes_every_other_session` | Screen; see C-1 |
| Single SUPER_ADMIN, bootstrap once | Built | `/bootstrap*` | `test_bootstrap_*` | **None proposed:** stays web (OD-3) |
| Android session, 12 hours | **Schema only** | **None** | `test_the_database_caps_the_web_session_at_8_hours` covers web only | Backend addition, then client |
| Rotating refresh and reuse detection | **Missing** | **None** | **None** | Backend addition, then client |
| Logout revokes | Built, cookie only | `/auth/logout` | Auth tests | Needs a non-cookie credential |
| Sign out everywhere | Built | `/auth/sessions/revoke-all` | `test_revoke_all_ends_every_session_including_this_one` | Screen |
| Step-up: password + fresh TOTP, 5 minutes | Built, per session | `/auth/step-up` | `test_step_up_is_required_and_expires` | Dialog with one retry and the same idempotency key |

**Session behaviour, as built:**

| Topic | Today | Needed for Android |
|---|---|---|
| Token | Opaque, 256-bit, stored hashed | Same idea; plus refresh token |
| Absolute limit | 8 hours, set by one service value | 12 hours by client type; refresh never extends it |
| Idle | 15 minutes for every session | D-083 item 3 sets idle for web only, so Android needs an exemption (C-3) |
| Reuse detection | None | New: a rotated token presented again revokes the session |
| Device binding | None | Owner choice (OD-5) |
| Concurrent sessions | Allowed, listed in `/auth/sessions` | Web and Android together; `client_type` already shown |
| Password change | Revokes every **other** session (`keep=context.session_id`) | C-1 |
| Factor change | Only through recovery, which revokes all | Satisfied once Android sessions exist |
| Offline or cut-off refresh | Not applicable | Must be designed: the old token stays valid until the client confirms the new one, or a lost response triggers false theft detection. The consumer app hit this on 2026-10-21 (P4_HANDOFF) |

**Step-up as built:** `step_up_at` lives on the session and lasts 5 minutes. 59 of 129 operations need it. The app should keep nothing locally except the expiry time from `step_up_valid_until`. A biometric prompt can never replace it (D-087 item 8).

## 4. P10 capabilities already implemented

### 4.1 Confirmed from code

- **Consumer tokens refused:** any `Authorization` header gives 401 (`deps.py`, tested).
- **SUPER_ADMIN only:** `DELEGABLE` is empty, so every ADMIN is refused; service-layer checks run as well.
- **One gate per route:** 107 capability routes, 13 public flows, 9 signed-in routes (`test_every_admin_route_has_exactly_one_gate`).
- **Audit:** logins, refusals, session endings and staff actions, using a hash-chained log.
- **Rate limits:** per IP, per account, per step-up and per staff member, on Redis, failing closed.
- **No second approval anywhere** (D-080 item 2).

### 4.2 Browser-only assumptions Android must not inherit

| Assumption | Where | Effect |
|---|---|---|
| Session in a `__Host-` cookie | `routes/auth.py` `_set_cookie` | Android needs a body-returned token |
| CSRF token on every write | `deps.py` `_common` | Exists because cookies are sent automatically. A header token isn't, so CSRF should be skipped only for that credential |
| Firebase web configuration | `/auth/config` | Android needs its own Firebase app configuration (public values) |
| `signInWithPopup`, `RecaptchaVerifier` | `admin-web/src/auth/firebase.ts` | Android uses native Firebase sign-in |
| Evidence through signed URLs | Payments routes | Must not be opened in a browser; show in a protected in-app view |

### 4.3 Proposal P-1: backend addition (needs owner approval, not implemented)

| Part | Proposal |
|---|---|
| Migration `0016` | `core.admin_refresh_tokens`: session link, token hash, issued and rotated times. Extend `REVOKE_REASONS` with a refresh-reuse reason. The 12-hour CHECK already exists |
| Issue | `POST /v1/admin/auth/android/login/complete`: like login completion, but writes `client_type='ANDROID'` and returns tokens in the body, no cookie |
| Refresh | `POST /v1/admin/auth/android/refresh`: rotates, row locked, reuse revokes the session, never extends `absolute_expires_at` |
| Credential | A dedicated header, for example `X-Staff-Session`. **`Authorization` stays refused**, so D-087 item 9 and its test stay true |
| Idle | Apply the 15-minute rule only to `WEB` |
| CSRF | Skip only for the header credential; origin checks unchanged |
| Lifetime | `create_session` takes a client type; a 12-hour setting that may only be shortened |
| Docs | D-087 items 6 and 9, `API_CONTRACT.md` §12, SECURITY_MODEL §3.2, OpenAPI regeneration |

Client type comes from the endpoint, so it is a label and not proof of an Android device. That gap is what Q-060's attestation choice addresses.

## 5. Admin API endpoint and schema mapping

**Appendix A lists all 129 operations**, generated from the code: gate, capability, step-up, idempotency, request and response model.

| Group | Operations |
|---|---|
| admin-auth | 22 |
| admin-conduct | 13 |
| admin-payments | 13 |
| admin-refunds | 13 |
| admin-moderation | 12 |
| admin-support | 12 |
| admin-capacity | 10 |
| admin-system | 10 |
| admin-staff | 9 |
| admin-users | 8 |
| admin-rewards | 7 |

The OpenAPI file has 131 operations; the other 2 are health checks. Field-level schemas are in `backend/openapi/admin-api-v1.json`. The Idempotency column in Appendix A comes from a name-based code scan, so confirm it against `API_CONTRACT.md` before relying on it.

## 6. Required Android screens and user journeys

Plan wording says "the Super Admin panel's queues and actions". Whether that means every web page is OD-2. All screens need these states: loading, empty, a calm error with `request_id`, offline read-only notice, session ended, and step-up needed. Writes are never queued offline. Every action needs a reason where the API requires it.

| Screen | Purpose | API group | Capability (read) | Step-up | Acceptance |
|---|---|---|---|---|---|
| Sign-in | D-082 four steps | admin-auth | Public flow | n/a | AT-01 to AT-05 |
| Recovery | Three proofs, wait, complete | admin-auth | Public flow | n/a | AT-06 |
| Account and security | Sessions, alerts, password, sign out everywhere, recoveries | admin-auth | Signed in | Password, revoke-all, cancel | AT-07 to AT-12 |
| Dashboard | Counts and health | admin-system | `dashboard.read` | Per Appendix A | AT-20 |
| Verification queue and case | Evidence, decide, request evidence | admin-payments | `payments.read` | Yes | AT-21, AT-27 |
| Orders | Review, cancel, rerun, false UTR | admin-payments | `orders.read` | Yes for actions | AT-21 |
| Refunds | Hold, instruct, verify, reverse | admin-refunds | `refunds.read` | Yes | AT-21 |
| Moderation | Product decisions | admin-moderation | `products.read` | Per matrix | AT-21 |
| Reports | Escalate or close | admin-moderation | `reports.manage` | Per Appendix A | AT-21 |
| Reviews | Hide, unhide | admin-moderation | `reviews.manage` | Per Appendix A | AT-21 |
| Fraud and risk | Signals, risk reviews | admin-moderation / conduct | `fraud.read` | Per Appendix A | AT-21 |
| Behaviour | Restore, keep restricted | admin-conduct | `behaviour.read` | Yes | AT-21 |
| Referral accountability | Decide cases | admin-conduct | `referrals.read` | Yes | AT-21 |
| Support | Tickets, replies, revisions, status | admin-support | `support.read` | No | AT-21 |
| Messages | Alerts, broadcasts | admin-support | `notifications.manage` | No | AT-21 |
| Users | Summary, Balance Record, rename, phone reveal, blocks | admin-users | `users.read` | Reveal and blocks | AT-21, AT-27 |
| Capacity | Method 1 and Private Balance Overrides | admin-capacity | `adjustments.read` | Yes, also for reads of overrides | AT-21 |
| Rewards | Policy and overrides | admin-rewards | `rewards.read` | Yes | AT-21 |
| Staff | Invite, approve, suspend | admin-staff | `staff.read` | Yes | AT-21 |
| Audit | Read and verify | admin-system | `audit.read` | Yes | AT-21 |
| Configuration | Config and flags | admin-system | `config.read` | Yes | AT-21 |
| System health | Status | admin-system | `system.read` | Per Appendix A | AT-20 |

**Journeys:**
1. **Sign in:** username and password, phone OTP, primary Gmail, TOTP, home.
2. **Reopen within 12 hours:** the app unlocks, refreshes, stays signed in.
3. **After 12 hours:** the server refuses; full sign-in with every factor.
4. **Sensitive action:** the server asks for step-up, then one retry with the same idempotency key.
5. **Recovery:** phone, both Gmail accounts, new value, 24-hour wait, complete, all sessions revoked.
6. **Lost phone:** sign out everywhere from the admin web, or recovery if factors are lost.

## 7. Separate-app architecture comparison

| Criterion | Separate Flutter app | Native Kotlin app |
|---|---|---|
| Isolation from consumer APK | Full, with own ID and dependencies | Full |
| Fits D-002 and the current skill set | Yes | New UI stack |
| API client and tests | Same testing style as 510 consumer tests | New test stack |
| Keystore access | Plugin plus small Kotlin channel, as consumer G1 already does | Direct |
| Biometric and device credential | `local_auth` or Kotlin channel | Direct `BiometricPrompt` |
| Firebase sign-in | `firebase_auth` plugin, pinned as in consumer | Direct SDK |
| Accessibility, responsive UI | Proven in P11 | Would be rebuilt |
| Build and CI | A second copy of `flutter-ci.yml` | New Gradle-based CI |
| Reverse engineering | Dart snapshot; no secrets either way | R8-obfuscated bytecode; no secrets either way |
| Long-term burden | One language with the consumer app | Two UI stacks |

**Recommendation: a separate Flutter app** in a new top-level folder such as `super-admin-mobile/`, with application ID such as `com.strading.superadmin`. Security rests on the server in both cases, so the lower maintenance burden decides it. Kotlin stays limited to Keystore and screen-protection channels.

**Separation rules:**
- Own `pubspec.yaml`, lockfile, Gradle project and CI job.
- **No path or package dependency on `mobile/`, in either direction.** Design tokens are copied, not imported.
- Own Keystore aliases and storage. Different application IDs give separate Android sandboxes.
- Own signing identity when signing is authorized.
- Consumer tokens never reach this app.
- Debug network configuration allows only local hosts.

## 8. Q-060 distribution and device-security proposal

**Q-060 stays open.** Choosing below does not resolve it until the owner approves.

### Distribution options

| | Option A: private signed APK | Option B: private Google Play track |
|---|---|---|
| How | Owner holds the signing key; installs through a private channel, verifying SHA-256 | Managed Google Play private app or internal track |
| Access control | Artifact never public; owner's control | Play account and testers list |
| Updates | Manual; Android enforces the same signature | Automatic |
| Update authenticity | Signature plus published hash | Play signing |
| Integrity | Play Integrity unreliable, same concern as Q-064 | Play Integrity recognition works |
| Operational effort | Low setup, manual updates, key custody by owner | Play Console account, listing and review steps |
| P12 dependency | Pins, domain, Firebase app registration | Those, plus Play Console |
| Fit with D-089 | Same model as the consumer app | D-089 covers the consumer app only, so allowed, but it is a new channel |

**Local development for both:** a debug build installed with `adb`, against the local stack and emulators.

### Device-security controls

| Control | Enforced by | Proposal |
|---|---|---|
| 12-hour limit, rotation, reuse detection, revocation | **Server** | Required |
| Capability and step-up on every action | **Server** | Required |
| Refresh token sealed by Keystore AES-GCM in no-backup storage; access token in memory | Client | Required |
| No backup, no plaintext cache of evidence | Client | Required |
| `FLAG_SECURE` on the whole app | Client | Recommended |
| Refuse to run without a device screen lock | Client | Recommended |
| App lock with biometric or device credential on open | Client | Recommended: convenience barrier, never replaces step-up |
| Device key: Keystore private key registered at login, proving possession on refresh | **Server + client** | Recommended (OD-5). D-004's "not required" covers consumers; this adds protection where attestation is weak |
| Certificate pinning with backup pins | Client | Release stage, P12 domain needed |
| Root and tamper signals | Sent as signals only | SECURITY_MODEL §9: never a trusted gate |
| Device registration | Server | Comes with the device key |

**Lost or stolen phone:**
- Sign out everywhere from the admin web. That needs the password and TOTP.
- Exposure ends at 12 hours at most, even with no action.
- A lost authenticator or Gmail goes through 24-hour recovery.

**Serious risk to decide (T-09):** if one phone holds the app, the SIM receiving OTPs, the Gmail session and the authenticator, D-082's separate factors collapse into one device. **Recommendation:** keep the authenticator on a different device.

### Recommendation

**Option A with the device key,** plus every control above. It matches D-089, needs no new platform, and works now for local development. Moving to Option B later remains possible. The main cost is manual updates and owner custody of the signing key.

## 9. Security threat and mitigation matrix

| ID | Threat | Mitigation | Residual risk |
|---|---|---|---|
| T-01 | Admin code reaches consumer APK | Separate project; automated scan | Low |
| T-02 | Consumer token used on admin API | `Authorization` refused | Low |
| T-03 | Stolen refresh token | Keystore, rotation, reuse detection, device key | Low to medium |
| T-04 | Lost response during refresh looks like theft | Retry design, tests | Medium until tested |
| T-05 | App session outlives 12 hours | Server-side limit, database CHECK | Low |
| T-06 | Screenshots or recents leak evidence | `FLAG_SECURE`, no cached evidence | Low |
| T-07 | Secrets in APK | None embedded; scan | Low |
| T-08 | Modified APK | Server authority; attestation weak under Option A; device key helps | Medium |
| T-09 | All factors on one lost phone | TOTP on a second device | **High if ignored** |
| T-10 | Replay of TOTP or flow | Already built | Low |
| T-11 | Interception | TLS, pinning at release | Medium until P12 |
| T-12 | Sensitive data in logs or crash reports | Masked logging; no crash SDK proposed | Low |
| T-13 | Malicious content from users rendered in admin views | Plain text only; no WebView | Low |
| T-14 | Double action on a retry | Idempotency keys, same key after step-up | Low |
| T-15 | Rate limits hit shared address | audit finding B-1: trusted proxy headers, P12 | Medium, production only |
| T-16 | Recovery completion token stolen from device | Keystore sealing, or never stored (OD-7) | Low |

## 10. P11A dependency graph

```
P10 admin-api (done)
  └─ Q-060 owner decision ─┐
  └─ OD-1 to OD-8 ─────────┤
  └─ Safe Git baseline ────┤
                           ▼
             P-1 backend addition (migration 0016, endpoints, tests)
                           ▼
             Separate app skeleton + secure storage
                           ▼
             Sign-in → session → step-up → recovery
                           ▼
             Queues and actions
                           ▼
             Verification (AT-xx), debug device check
```

| Item | Blocks P11A? | Why |
|---|---|---|
| Orders, checkout, consumer refund screens | **No** | Admin queues already exist in the API. Test data for them may need API-created records |
| D-097 | **No** | Would change queue content, not the app's contract |
| Other unmerged P11 consumer screens | **No** | Separate app |
| Migration 0015 (unmerged) | **Yes, for branching** | See section 14 |
| Q-062 | **No** | Before production. Push through this app is one option there, so it should not be designed out |
| Q-064 | **No for local work** | Consumer-focused, but the same attestation problem appears in Q-060 |
| Q-066 | **No** | Consumer endpoints |
| Local Super Admin access | **Yes, for testing** | Recovery `ARC-JE28DN5HTGWS` pending; a second recovery is needed for the authenticator |
| P12 | **No for local work** | IAP, real Firebase, domain and pins come later |

## 11. P11A acceptance-test matrix

Evidence means: automated test output, server log with masked values, database row, or device record.

| ID | Test | Expected | Evidence |
|---|---|---|---|
| AT-01 | Sign-in needs every factor in order | Skipped or wrong order refused | Integration test |
| AT-02 | Wrong password vs unknown user | Same response; audited | Integration test |
| AT-03 | Old Firebase token | Refused | Integration test |
| AT-04 | Reused TOTP | Refused | Integration test |
| AT-05 | Five failed factors | Flow ends | Integration test |
| AT-06 | Recovery | Both Gmail needed; 24-hour wait; all sessions revoked | Integration test; device record |
| AT-07 | Logout | Server revokes; next call 401 | DB row; log |
| AT-08 | 12-hour limit | Refresh and calls refused at 12h, no matter how many refreshes | Fake-clock test |
| AT-09 | Refresh rotation | New token issued; old one invalid | Integration test |
| AT-10 | Refresh reuse | Session revoked and audited | Integration test |
| AT-11 | Password change from the web | App session revoked | Integration and device |
| AT-12 | Authenticator change | App session revoked | Integration test |
| AT-13 | Consumer token on admin API | 401 | Existing test extended |
| AT-14 | Consumer token on refresh | Refused | Integration test |
| AT-15 | ADMIN on Android session | Refused everywhere | Authorization matrix |
| AT-16 | Bootstrap after setup | 404 | Existing test |
| AT-17 | Step-up missing or expired | `STAFF_STEP_UP_REQUIRED`; retry keeps idempotency key | Integration; widget test |
| AT-18 | App restart within 12 hours | Stays signed in | Device |
| AT-19 | Network cut during refresh | No false revocation; recovers | Fault-injection test |
| AT-20 | Every screen's states | Loading, empty, error, offline, ended | Widget tests |
| AT-21 | Every action | Right endpoint, reason sent, audit row | Contract and integration tests |
| AT-22 | **Consumer APK has no admin code** | Scan finds no admin paths, packages or strings | Scan output on a debug APK |
| AT-23 | Admin app has no consumer code or tokens | Scan clean | Scan output |
| AT-24 | Local storage | No plaintext token; only sealed files | `run-as` inspection |
| AT-25 | Backup | No tokens in backups | Manifest check |
| AT-26 | Logs | No tokens, OTPs, passwords | Log scan |
| AT-27 | Evidence and phone reveal | `FLAG_SECURE`; no file left behind; audited | Device; DB row |
| AT-28 | No secrets in source, assets, build config | Gitleaks and APK scan clean | Scan output |
| AT-29 | API contract | App matches OpenAPI; drift fails CI | CI job |
| AT-30 | Accessibility | 200% text, landscape, semantics | Device, without TalkBack |

## 12. Features explicitly outside P11A

- Consumer app changes of any kind.
- Bootstrap and ADMIN invitation acceptance in the app (OD-3).
- New authentication factors.
- ADMIN delegation (zero permissions stay).
- Push notifications, unless the owner chooses this under Q-062.
- Production onboarding, release signing, distribution.

## 13. P12, P13 and P14 deferred work

| Phase | Item |
|---|---|
| P12 | IAP design for a mobile client (C-4); real Firebase Android app and OAuth client; domain and pins; KMS; trusted proxy headers; delivery of alerts (Q-062); production signing custody |
| P13 | Penetration test, threat-model review, DAST, fuzzing, reverse-engineering review |
| P14 | Production onboarding of the real Super Admin; monitoring; incident runbook for a lost device |

## 14. Git and worktree preservation

**Current state:** branch `feature/p11-message-box` at `b2887ac`. 14 entries are uncommitted in the main tree (11 modified, 3 untracked), and 2 in the security worktree. Commits `528a011`, `a07e9c6` and `b2887ac` are not on GitHub; neither is `fix/p11-backend-security-deps`. Nothing is staged.

**Do not branch from `develop`.** Migration `0015` exists only on the unmerged P11 branches. A `0016` built from `develop` would chain from `0014` and create two Alembic heads when merged.

**Proposal, in order, each needing a separate go-ahead:**
1. Owner repairs or approves repairing the Git hook. All worktrees share `.git/hooks`, so a new worktree would not avoid it.
2. Commit the existing work on `feature/p11-message-box`: the D-103 fixes first, docs separately, using explicit paths only.
3. Push that branch and the G1 and G2 branches as backups.
4. Bring in the dependency fix, the stale-count correction and the remaining audit fixes so CI can pass.
5. Create `feature/p11a-super-admin-app` from that commit in a new worktree such as `D:\STrading-p11a-worktree`.

This keeps P11A away from the dirty consumer tree and gives it migration `0015`. No branch or worktree was created now.

## 15. Unresolved owner decisions

| ID | Decision | Recommendation |
|---|---|---|
| OD-1 | **Q-060:** Option A or B | Option A, private signed APK |
| OD-2 | Full panel on Android, or a subset first | All queues and actions, delivered in stages: security, then queues, then configuration |
| OD-3 | Keep bootstrap and invitation acceptance web-only | Yes |
| OD-4 | Approve backend addition P-1, including a new migration and contract change | Yes: D-083 item 3 needs it |
| OD-5 | Device key on refresh | Yes |
| OD-6 | Password changed **inside the app**: keep or end that session (C-1) | End it and require sign-in, matching the plan's wording |
| OD-7 | Recovery completion token: sealed on the device, or shown once for the owner to keep | Sealed on the device |
| OD-8 | App lock with biometric or device credential | Yes, without weakening step-up |
| OD-9 | Authenticator on a separate device | Yes, as an operating rule |

## 16. Contradictions and stale statements found

Listed for the owner. None was resolved here.

| ID | Issue | Where |
|---|---|---|
| C-1 | Plan: a password change revokes the app's session. Code and contract: revokes every **other** session | Plan Phase 11A; `staff/auth.py:427`; `API_CONTRACT.md` §12 |
| C-2 | "P10 builds the admin-api with sessions ready for it" vs no Android issuance | D-083 item 4; D-087 item 6 |
| C-3 | 15-minute idle (D-064 item 6) applies to every session in code; D-083 item 3 sets it for web | `staff/sessions.py:166` |
| C-4 | IAP guards the admin host, described for web; staging and prod refuse everything until it exists. No document says how a phone app passes IAP | D-013; D-087 item 15; SECURITY_MODEL §3.2 |
| C-5 | `SECURITY_MODEL.md` §6 mentions proof-of-possession signatures on sensitive routes, while §3.1 says device binding isn't required in V1 | SECURITY_MODEL |
| C-6 | `SECURITY_MODEL.md` §6 says the admin API "allows only the admin origin" for CORS; D-087 says no CORS is needed | SECURITY_MODEL; D-087 item 22 |
| C-7 | Docs say 129 operations; OpenAPI shows 131 with health | D-087 item 1 |

## Appendix A: all admin operations (generated from code)

| Group | Method | Path | Gate | Capability | Step-up | Idempotency | Request | Response |
|---|---|---|---|---|---|---|---|---|
| admin-auth | GET | /v1/admin/auth/alerts | signed-in | - | - | - | - | AlertList |
| admin-auth | GET | /v1/admin/auth/config | public-flow | - | - | - | - | AuthConfigOut |
| admin-auth | GET | /v1/admin/auth/session | signed-in | - | - | - | - | SessionOut |
| admin-auth | GET | /v1/admin/auth/sessions | signed-in | - | - | - | - | SessionList |
| admin-auth | GET | /v1/admin/recovery | signed-in | - | - | - | - | RecoveryList |
| admin-auth | POST | /v1/admin/auth/flow/authenticator | public-flow | - | - | - | FlowIn | EnrolmentOut |
| admin-auth | POST | /v1/admin/auth/flow/google | public-flow | - | - | - | GoogleStepIn | StepOut |
| admin-auth | POST | /v1/admin/auth/flow/phone | public-flow | - | - | - | PhoneStepIn | StepOut |
| admin-auth | POST | /v1/admin/auth/login | public-flow | - | - | - | LoginIn | FlowOut |
| admin-auth | POST | /v1/admin/auth/login/complete | public-flow | - | - | - | LoginCompleteIn | SessionOut |
| admin-auth | POST | /v1/admin/auth/logout | signed-in | - | - | - | - | LoggedOut |
| admin-auth | POST | /v1/admin/auth/password | signed-in | - | yes | - | PasswordIn | RevokedOut |
| admin-auth | POST | /v1/admin/auth/sessions/revoke-all | signed-in | - | yes | - | - | RevokedOut |
| admin-auth | POST | /v1/admin/auth/step-up | signed-in | - | - | - | StepUpIn | StepUpOut |
| admin-auth | POST | /v1/admin/bootstrap | public-flow | - | - | - | BootstrapIn | FlowOut |
| admin-auth | POST | /v1/admin/bootstrap/complete | public-flow | - | - | - | AccountSetupIn | AccountOut |
| admin-auth | POST | /v1/admin/invitations/accept | public-flow | - | - | - | InvitationAcceptIn | FlowOut |
| admin-auth | POST | /v1/admin/invitations/accept/complete | public-flow | - | - | - | AccountSetupIn | AccountOut |
| admin-auth | POST | /v1/admin/recovery | public-flow | - | - | - | RecoveryStartIn | FlowOut |
| admin-auth | POST | /v1/admin/recovery/request | public-flow | - | - | - | RecoveryRequestIn | RecoveryRequestedOut |
| admin-auth | POST | /v1/admin/recovery/{recovery_id}/cancel | signed-in | - | yes | - | ReasonIn | RecoveryOut |
| admin-auth | POST | /v1/admin/recovery/{recovery_id}/complete | public-flow | - | - | - | RecoveryCompleteIn | RecoveryCompletedOut |
| admin-capacity | GET | /v1/admin/adjustments | capability | adjustments.read | - | - | - | AdjustmentList |
| admin-capacity | GET | /v1/admin/private-overrides | capability | private_overrides.manage | yes | - | - | OverrideRecordList |
| admin-capacity | GET | /v1/admin/private-overrides/users/{user_id}/capacity | capability | private_overrides.manage | yes | - | - | EffectiveCapacityOut |
| admin-capacity | GET | /v1/admin/private-overrides/verify | capability | private_overrides.manage | yes | - | - | ChainOut |
| admin-capacity | GET | /v1/admin/private-overrides/{override_id}/actions | capability | private_overrides.manage | yes | - | - | ActionRecordList |
| admin-capacity | POST | /v1/admin/adjustments | capability | adjustments.manage | yes | yes | AdjustmentIn | AdjustmentCreated |
| admin-capacity | POST | /v1/admin/adjustments/{adjustment_id}/hide | capability | adjustments.manage | yes | - | ReasonIn | VisibilityOut |
| admin-capacity | POST | /v1/admin/adjustments/{adjustment_id}/unhide | capability | adjustments.manage | yes | - | ReasonIn | VisibilityOut |
| admin-capacity | POST | /v1/admin/private-overrides | capability | private_overrides.manage | yes | - | OverrideIn | OverrideOut |
| admin-capacity | POST | /v1/admin/private-overrides/{override_id}/{action} | capability | private_overrides.manage | yes | - | ReasonIn | OverrideActionOut |
| admin-conduct | GET | /v1/admin/behaviour | capability | behaviour.read | - | - | - | BehaviourList |
| admin-conduct | GET | /v1/admin/false-utr-incidents | capability | penalties.manage | yes | - | - | IncidentList |
| admin-conduct | GET | /v1/admin/intervention-cases | capability | behaviour.read | - | - | - | InterventionList |
| admin-conduct | GET | /v1/admin/penalties | capability | penalties.manage | yes | - | - | PenaltyList |
| admin-conduct | GET | /v1/admin/referral-accountability | capability | referrals.read | - | - | - | AccountabilityList |
| admin-conduct | GET | /v1/admin/referrals | capability | referrals.read | - | - | - | ReferralList |
| admin-conduct | POST | /v1/admin/behaviour/{user_id}/keep-restricted | capability | behaviour.manage | yes | - | KeepIn | PointsOut |
| admin-conduct | POST | /v1/admin/behaviour/{user_id}/restore | capability | behaviour.manage | yes | - | RestoreIn | PointsOut |
| admin-conduct | POST | /v1/admin/penalties | capability | penalties.manage | yes | yes | PenaltyIn | EntryOut |
| admin-conduct | POST | /v1/admin/penalties/incidents/{incident_id}/no-penalty | capability | penalties.manage | yes | - | ReasonIn | EntryOut |
| admin-conduct | POST | /v1/admin/penalties/settlements | capability | penalties.manage | yes | yes | SettlementIn | EntryOut |
| admin-conduct | POST | /v1/admin/penalties/{entry_id}/reverse | capability | penalties.manage | yes | yes | ReasonIn | EntryOut |
| admin-conduct | POST | /v1/admin/referral-accountability/{case_id}/decision | capability | referrals.manage | yes | - | AccountabilityDecisionIn | AccountabilityOut |
| admin-moderation | GET | /v1/admin/fraud | capability | fraud.read | - | - | - | SignalList |
| admin-moderation | GET | /v1/admin/listings | capability | listings.read | - | - | - | ListingList |
| admin-moderation | GET | /v1/admin/products | capability | products.read | - | - | - | ProductList |
| admin-moderation | GET | /v1/admin/products/{product_id} | capability | products.read | - | - | - | ProductDetail |
| admin-moderation | GET | /v1/admin/reports | capability | reports.manage | - | - | - | ReportList |
| admin-moderation | GET | /v1/admin/reviews | capability | reviews.manage | - | - | - | ReviewList |
| admin-moderation | GET | /v1/admin/risk-reviews | capability | fraud.read | - | - | - | CaseList |
| admin-moderation | POST | /v1/admin/moderation/{product_id}/decision | capability | moderation.manage | - | - | ModerationIn | DoneOut |
| admin-moderation | POST | /v1/admin/reports/{case_id}/action | capability | reports.manage | - | - | ReportActionIn | DoneOut |
| admin-moderation | POST | /v1/admin/reviews/{review_id}/hide | capability | reviews.manage | - | - | HideIn | DoneOut |
| admin-moderation | POST | /v1/admin/reviews/{review_id}/unhide | capability | reviews.manage | - | - | ReasonIn | DoneOut |
| admin-moderation | POST | /v1/admin/risk-reviews/{case_id}/decision | capability | fraud.manage | - | - | RiskDecisionIn | DoneOut |
| admin-payments | GET | /v1/admin/orders | capability | orders.read | - | - | - | OrderList |
| admin-payments | GET | /v1/admin/orders/{order_id} | capability | orders.read | - | - | - | OrderDetail |
| admin-payments | GET | /v1/admin/payment-evidence | capability | payments.read | yes | - | - | EvidenceList |
| admin-payments | GET | /v1/admin/payment-evidence/{evidence_id}/file | capability | payments.read | yes | - | - | EvidenceFileOut |
| admin-payments | GET | /v1/admin/payment-review-cases/{case_id} | capability | payments.read | yes | - | - | ReviewCaseDetail |
| admin-payments | GET | /v1/admin/payments | capability | payments.read | yes | - | - | PaymentList |
| admin-payments | GET | /v1/admin/verification | capability | payments.read | yes | - | - | ReviewCaseList |
| admin-payments | POST | /v1/admin/orders/{order_id}/cancel | capability | payments.decide | yes | yes | CancelIn | OrderActionOut |
| admin-payments | POST | /v1/admin/orders/{order_id}/false-utr | capability | penalties.manage | yes | - | ReasonIn | FalseUtrOut |
| admin-payments | POST | /v1/admin/orders/{order_id}/open-review | capability | payments.decide | yes | - | ReasonIn | OrderActionOut |
| admin-payments | POST | /v1/admin/orders/{order_id}/verification/run | capability | payments.decide | yes | yes | - | OrderActionOut |
| admin-payments | POST | /v1/admin/payment-review-cases/{case_id}/decision | capability | payments.decide | yes | yes | DecisionIn | DecisionOut |
| admin-payments | POST | /v1/admin/payment-review-cases/{case_id}/request-evidence | capability | payments.decide | yes | - | EvidenceRequestIn | ReviewCaseItem |
| admin-refunds | GET | /v1/admin/refund-obligations | capability | refunds.read | - | - | - | ObligationList |
| admin-refunds | GET | /v1/admin/refunds | capability | refunds.read | - | - | - | RefundList |
| admin-refunds | GET | /v1/admin/refunds/{refund_id} | capability | refunds.read | - | - | - | RefundDetail |
| admin-refunds | POST | /v1/admin/refund-obligations/settle | capability | refunds.manage | yes | yes | SettleIn | EntryOut |
| admin-refunds | POST | /v1/admin/refund-obligations/{entry_id}/reverse | capability | refunds.manage | yes | yes | ReasonIn | EntryOut |
| admin-refunds | POST | /v1/admin/refunds | capability | refunds.manage | yes | yes | OpenIn | RefundDetail |
| admin-refunds | POST | /v1/admin/refunds/{refund_id}/complete | capability | refunds.manage | yes | yes | CompleteIn | OutcomeOut |
| admin-refunds | POST | /v1/admin/refunds/{refund_id}/hold | capability | refunds.manage | yes | yes | AmountIn | RefundDetail |
| admin-refunds | POST | /v1/admin/refunds/{refund_id}/instruct | capability | refunds.manage | yes | yes | InstructIn | RefundDetail |
| admin-refunds | POST | /v1/admin/refunds/{refund_id}/reject | capability | refunds.manage | yes | - | ReasonIn | RefundDetail |
| admin-refunds | POST | /v1/admin/refunds/{refund_id}/release-hold | capability | refunds.manage | yes | - | ReasonIn | RefundDetail |
| admin-refunds | POST | /v1/admin/refunds/{refund_id}/seller-default | capability | refunds.manage | yes | yes | ReasonIn | OutcomeOut |
| admin-refunds | POST | /v1/admin/refunds/{refund_id}/verify-evidence | capability | refunds.manage | yes | - | VerifyIn | RefundDetail |
| admin-rewards | GET | /v1/admin/commissions | capability | rewards.read | - | - | - | CommissionList |
| admin-rewards | GET | /v1/admin/reward-overrides | capability | rewards.read | - | - | - | OverrideList |
| admin-rewards | GET | /v1/admin/reward-policy | capability | rewards.read | - | - | - | RewardPolicyOut |
| admin-rewards | GET | /v1/admin/rewards | capability | rewards.read | - | - | - | RewardList |
| admin-rewards | POST | /v1/admin/reward-overrides | capability | reward_overrides.manage | yes | yes | OverrideIn | OverrideCreated |
| admin-rewards | POST | /v1/admin/reward-overrides/{override_id}/revoke | capability | reward_overrides.manage | yes | yes | ReasonIn | OverrideCreated |
| admin-rewards | POST | /v1/admin/reward-policy | capability | reward_policy.manage | yes | yes | RewardPolicyIn | PublishedOut |
| admin-staff | GET | /v1/admin/admins | capability | staff.read | - | - | - | StaffList |
| admin-staff | GET | /v1/admin/admins/{staff_id} | capability | staff.read | - | - | - | StaffDetail |
| admin-staff | GET | /v1/admin/invitations | capability | staff.read | - | - | - | InvitationList |
| admin-staff | POST | /v1/admin/admins/{staff_id}/approve | capability | staff.manage | yes | - | ReasonIn | StatusOut |
| admin-staff | POST | /v1/admin/admins/{staff_id}/capabilities | capability | staff.manage | yes | - | DelegationIn | StatusOut |
| admin-staff | POST | /v1/admin/admins/{staff_id}/restore | capability | staff.manage | yes | - | ReasonIn | StatusOut |
| admin-staff | POST | /v1/admin/admins/{staff_id}/suspend | capability | staff.manage | yes | - | ReasonIn | StatusOut |
| admin-staff | POST | /v1/admin/invitations | capability | staff.manage | yes | - | InvitationIn | InvitationCreated |
| admin-staff | POST | /v1/admin/invitations/{invitation_id}/revoke | capability | staff.manage | yes | - | ReasonIn | InvitationList |
| admin-support | GET | /v1/admin/alerts | capability | notifications.manage | - | - | - | AlertList |
| admin-support | GET | /v1/admin/broadcasts | capability | notifications.manage | - | - | - | BroadcastList |
| admin-support | GET | /v1/admin/notification-templates | capability | notifications.manage | - | - | - | TemplateList |
| admin-support | GET | /v1/admin/support | capability | support.read | - | - | - | TicketList |
| admin-support | GET | /v1/admin/support/tickets/{ticket_id} | capability | support.read | - | - | - | TicketDetail |
| admin-support | PATCH | /v1/admin/alerts/{alert_id} | capability | notifications.manage | - | - | AlertReviseIn | AlertOut |
| admin-support | PATCH | /v1/admin/support/tickets/{ticket_id}/messages/{message_id} | capability | support.manage | - | - | EditIn | TicketDetail |
| admin-support | POST | /v1/admin/alerts | capability | notifications.manage | - | - | AlertIn | AlertOut |
| admin-support | POST | /v1/admin/broadcasts | capability | notifications.manage | - | - | BroadcastIn | BroadcastOut |
| admin-support | POST | /v1/admin/support/tickets/{ticket_id}/messages | capability | support.manage | - | - | ReplyIn | TicketDetail |
| admin-support | POST | /v1/admin/support/tickets/{ticket_id}/priority | capability | support.manage | - | - | PriorityIn | TicketDetail |
| admin-support | POST | /v1/admin/support/tickets/{ticket_id}/status | capability | support.manage | - | - | TicketStatusIn | TicketDetail |
| admin-system | GET | /v1/admin/audit | capability | audit.read | yes | - | - | AuditList |
| admin-system | GET | /v1/admin/audit/verify | capability | audit.read | yes | - | - | ChainOut |
| admin-system | GET | /v1/admin/config | capability | config.read | - | - | - | ConfigState |
| admin-system | GET | /v1/admin/dashboard | capability | dashboard.read | - | - | - | DashboardOut |
| admin-system | GET | /v1/admin/licenses | capability | licences.read | - | - | - | LicenceList |
| admin-system | GET | /v1/admin/licenses/{licence_id} | capability | licences.read | - | - | - | LicenceDetail |
| admin-system | GET | /v1/admin/owned-items | capability | owned_items.read | - | - | - | OwnedList |
| admin-system | GET | /v1/admin/system-health | capability | system.read | - | - | - | SystemHealthOut |
| admin-system | POST | /v1/admin/config | capability | config.manage | yes | yes | ConfigIn | VersionOut |
| admin-system | POST | /v1/admin/feature-flags | capability | feature_flags.manage | yes | yes | FlagIn | VersionOut |
| admin-users | GET | /v1/admin/users | capability | users.read | - | - | - | UserList |
| admin-users | GET | /v1/admin/users/{user_id} | capability | users.read | - | - | - | UserDetail |
| admin-users | GET | /v1/admin/users/{user_id}/balance-record | capability | users.read | - | - | - | BalanceRecordOut |
| admin-users | POST | /v1/admin/freezes | capability | freezes.manage | yes | yes | FreezeIn | FreezeOut |
| admin-users | POST | /v1/admin/users/{user_id}/phone-block | capability | users.manage | yes | - | ReasonIn | StatusOut |
| admin-users | POST | /v1/admin/users/{user_id}/phone-block/lift | capability | users.manage | yes | - | ReasonIn | StatusOut |
| admin-users | POST | /v1/admin/users/{user_id}/reveal-phone | capability | users.reveal_phone | yes | - | ReasonIn | PhoneOut |
| admin-users | POST | /v1/admin/users/{user_id}/username | capability | users.manage | - | - | RenameIn | RenameOut |
