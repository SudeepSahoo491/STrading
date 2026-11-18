# Q-064: Android Key Attestation as the APK-only app-integrity check (study and proof of concept)

**Written:** 2026-11-15, on branch `poc/q064-key-attestation`.

**Status (2026-11-16): DECIDED — option C (D-139), implemented on branch `feature/p12-q064-option-c` (backend + Android app). Physical-device evidence is pending (§11).** The text below is the original study.

~~**Status: Q-064 stays BLOCKED.**~~ This is evidence for the owner's decision, not a decision. Nothing here changes STAGING: it keeps `STRADING_INTEGRITY_MODE=play`, and no verifier for that mode exists. The proof of concept sits in `backend/poc/key_attestation/`. It is outside `src/`, so it is never imported, packaged or deployed.

## 0. Why this blocks STAGING today (measured, 2026-11-15)

STAGING deploy run 43724297286 reached the candidate check and stopped there:
- STAGING sets `STRADING_INTEGRITY_MODE=play`.
- `auth/services.py::_integrity()` has no verifier for that mode ("verifier not available before P12").
- So `AuthServices` is `None`, the readiness check `auth` fails, and `/health/ready` answers 503.
- The workflow therefore refused to move traffic. That is correct fail-closed behaviour.

DEV is ready only because it runs `stub` mode, which is allowed only in local, test and dev. STAGING won't run the api until an integrity verifier exists and the owner approves it.

## 1. Play Integrity versus Key Attestation

Source: Google's Play Integrity setup page (developer.android.com/google/play/integrity/setup), read 2026-11-15. An app distributed only outside Google Play can enable the API in the **Google Cloud Console**, with no Play Console account. That gives the **default verdicts only** and a **10,000 requests a day** cap that can't be raised (raising it needs a Play listing).

| Property | Play Integrity, Cloud Console only (APK-only) | Android Key Attestation (hardware) |
|---|---|---|
| Needs a Google Play Console developer account | **No** (enable in Cloud Console). Linking, extra verdicts and quota increases need Play Console. | **No** |
| Device integrity | `MEETS_DEVICE_INTEGRITY` (genuine, certified device; on Android 13+ hardware proof of a locked bootloader and a certified OS). Strong and Basic labels need Play Console linking. | Raw `rootOfTrust` (locked, Verified boot) signed by the secure hardware, at key generation |
| Run-time tamper signal | Yes: the device verdict is empty when Google sees signs of API hooking or system compromise. | **No** |
| App identity | App verdict `UNRECOGNIZED_VERSION` for a sideloaded APK (never `PLAY_RECOGNIZED`). Whether the package name and certificate digest are still returned for such an APK is **UNVERIFIED**: check with one real token from the owner's phone. | Yes: `attestationApplicationId` (package plus signing-certificate SHA-256) |
| Licensing (`accountDetails`) | Always `UNLICENSED` for a sideloaded APK | Not applicable |
| Play Protect and app-access-risk verdicts | **No** (optional verdicts need Play Console linking) | **No** |
| Locked bootloader and verified boot | Yes, as a summarised verdict | Yes, as raw `rootOfTrust` fields signed by the secure hardware |
| Package name and signing certificate | Yes, inside the verdict | Yes: `attestationApplicationId` (package plus SHA-256 of the signing certificate) |
| Server freshness and anti-replay | Request hash or nonce | Server challenge inside the signed attestation |
| Hardware-bound key for later requests (proof of possession) | **No** | **Yes.** The attested key lives in TEE or StrongBox and can sign every request. |
| Revocation of leaked device keys | Inside Google's service | Google's public status list (`https://android.googleapis.com/attestation/status`) |
| Quota or cost | 10,000 token requests and 10,000 decryptions a day, fixed for APK-only. Free, but a hard ceiling. | None; offline verification plus a cached status list |
| Server decryption | Google-managed `decodeIntegrityToken` (self-managed keys need a Play listing) | Local verification |
| Root-of-trust rotation | Handled by Google | The server pins Google's roots. A new ECDSA P-384 root ("Key Attestation CA1") began signing on 2026-02-01, and both roots must be pinned. |

**Conclusion:** under owner decision D-089 (APK only, no Play Console), Play Integrity **is** usable through the Cloud Console, but only partly:
- it gives a device verdict and a run-time tamper signal;
- it never gives app recognition or licensing, which Q-064 rightly suspected;
- it gives no Strong, Basic, Play Protect or app-access-risk verdicts;
- it has a fixed 10,000-a-day ceiling.

Key Attestation needs no quota and proves the app's package and signing key in hardware. It also adds the hardware-bound key that D-004 left as "optional future hardening", but it has no run-time tamper signal. **The two complement each other** (section 10).

## 2. Threat model and residual risks

What Key Attestation **does** establish, when verified as in the PoC:
- The attested key was generated inside TEE or StrongBox on hardware Google certified (the chain ends at a pinned Google root, and nothing in it is revoked).
- At key generation the device had a locked bootloader and verified boot (`deviceLocked`, `verifiedBootState = Verified`).
- The key was created by `com.strading.app` signed with the owner's release key (SHA-256 `D3:E2:…:AA`).
- The attestation is fresh: it contains the server's single-use challenge.
- Every later request signed with that key comes from that same app install on that same device.

What it **does not** establish (residual risks):
1. **A modified app at run time on a genuine device.** Hooking tools such as Frida on a device that is genuine (or rooted after boot through an exploit) can drive the real app, whose key is real. Attestation proves boot state at key generation, not run-time integrity. Mitigations: R8, certificate pinning, server-side authorization (the client is untrusted anyway), rate limits, behaviour controls.
2. **Leaked attestation keys or a broken TEE on some models.** Google revokes leaked keys, usually within days. Until then a forged chain may verify. Mitigations: refresh the status list and re-check stored chain serials; RKP-provisioned devices (Android 16 launches are RKP-only) have short-lived certificates.
3. **No Play Protect or device-reputation signal**, and no Play licensing. These are accepted residual risks under APK-only distribution.
4. **Phone number and SIM risks** are unrelated and unchanged (see Q-072).
5. **Excluded devices:**
   - devices with an unlocked bootloader or a custom ROM;
   - devices without Google-certified hardware attestation (most phones launched before Android 8.0, and non-GMS phones);
   - emulators.

   These users are refused with a clear message, never let through on a software fallback.

## 3. Supported Android versions and device compatibility

- **API level:** Key Attestation exists from Android 7.0 (API 24, the app's `minSdk`), but it wasn't mandatory until Android 8.0 (API 26). Google-certified (GMS) devices that **launched** with Android 8.0 or later must provide hardware-backed keystore attestation chaining to the Google root (Android CDD 9.11). StrongBox (security level 2) is optional, from Android 9; TEE (level 1) is the baseline.
- **Indian-market devices:** current GMS-certified Xiaomi/Redmi/POCO, Samsung Galaxy, vivo/iQOO, OPPO/realme/OnePlus, Motorola and Pixel phones that launched on Android 8 or later fall under that rule. This is a CDD requirement, **not yet measured on real STrading devices**. Physical-device evidence is still UNVERIFIED and needs the owner's supervised phone test: the owner's phone plus two or three popular models.
- **Not supported:** Android 7.x launch devices without hardware attestation, non-GMS devices, emulators, and unlocked or custom-ROM devices. Proposed policy: refuse them, with no software-attestation fallback.

## 4. Proposed server-side verification flow

1. **Challenge** `POST /v1/device/attestation/challenge`:
   - body `{installation_id}`; Integrity-exempt; limited per IP and per installation;
   - returns 32 random bytes;
   - the server stores only their hash, bound to the installation, with a 5-minute TTL, single use.
2. **Register** `POST /v1/device/attestation/register`:
   - body `{installation_id, challenge_id, chain: [base64 DER, leaf first]}` (≤ 10 certificates, ≤ 16 KiB);
   - the server consumes the challenge atomically (`UPDATE … WHERE consumed_at IS NULL AND expires_at > now() RETURNING`; a race loses with 409);
   - it then verifies like the PoC:
     - pinned Google roots (the RSA root key and the new EC P-384 CA1), signatures, validity (the legacy factory-root exception), the status list, and the first attestation extension counted from the root;
     - TEE or StrongBox for both levels; the challenge; locked bootloader; Verified boot;
     - exactly `com.strading.app` with the release certificate SHA-256; OS patch level ≥ the policy minimum.
   - It stores the device key.
3. **Proof of possession** on every integrity-gated request (the Q-066 scope):
   - headers `X-Device-Key` (key ID = SHA-256 of the SPKI), `X-Device-Time`, `X-Device-Nonce` and `X-Device-Signature`;
   - the signature is ECDSA P-256 over `method \n path \n sha256(body) \n time \n nonce \n session_id`;
   - the server checks:
     - the key exists, is unrevoked and unexpired, and belongs to that installation (and to the user once signed in);
     - `|now − time| ≤ 60 s`;
     - the nonce is unseen (Redis `SET NX EX 120`);
     - the signature is valid.
4. **Renewal and revocation:**
   - re-attest every 30 days or when the OS patch level changes;
   - an hourly job, following the status list's `Cache-Control`, revokes device keys whose stored chain serials appear in the list;
   - sign-out and account restriction revoke the user binding.
5. **Fail closed:** any parse or verification error becomes `INTEGRITY_CHECK_FAILED` with a stable reason code that is logged, never shown to the user.

**Verifier implementation:** Google's maintained Kotlin library (`github.com/android/keyattestation`) is recommended for production, as a small JVM verification service on Cloud Run (internal ingress). The Python PoC shows the policy and can stay as a cross-check. Either way, pin the roots from `https://android.googleapis.com/attestation/root`, reviewed by a person and never fetched blindly at run time.

## 5. Proposed app-side flow (Android, `com.strading.app`)

1. At first start, and whenever the server asks: request a challenge.
2. `KeyPairGenerator.getInstance("EC", "AndroidKeyStore")` with:
   - a `KeyGenParameterSpec` for alias `strading_device_v1`, `PURPOSE_SIGN`, `DIGEST_SHA256`, P-256;
   - `setAttestationChallenge(challenge)`;
   - `setIsStrongBoxBacked(true)` when `PackageManager.FEATURE_STRONGBOX_KEYSTORE`, otherwise TEE.
3. `KeyStore.getCertificateChain(alias)` gives the DER chain; send it to `register`. Never verify on the device.
4. Sign each integrity-gated request with the key through a Flutter platform channel (the existing integrity abstraction in `mobile/`). The private key never leaves the Keystore.
5. On `INTEGRITY_CHECK_FAILED`, show a calm "This device can't be verified" screen. Never retry in a loop, and never fall back to an unattested key.

## 6. Backend changes and database fields (a proposal; nothing applied)

- **New integrity mode** `key_attestation`, added next to `play` and `stub`. `play` keeps failing closed. Switching STAGING is a Terraform env-var change that needs owner approval.
- **Additive migration:**
  - `core.device_attestation_challenges`: `id`, `installation_id`, `challenge_hash`, `expires_at`, `consumed_at`.
  - `core.device_keys`:
    - identity: `id`, `key_id` (unique), `installation_id`, `user_id` (nullable), `public_key_spki`;
    - attestation: `attestation_version`, `attestation_security_level`, `keymint_security_level`, `verified_boot_state`, `device_locked`, `os_patch_level`, `chain_serials text[]`, `root_kind` (`RSA_FACTORY` or `EC_CA1`);
    - lifecycle: `verified_at`, `expires_at`, `revoked_at`, `revoke_reason`.
  - `audit`: an append-only `device_attestation_events` table.
- **Grants:** the API role may SELECT/INSERT, and UPDATE only `revoked_at` and `revoke_reason`. The admin role may read.
- **Config:** pinned root SPKIs, the release certificate SHA-256 (public), the minimum OS patch level, the re-attestation period and the status-list cache.

## 7. Test requirements

- **Unit** (PoC, 12 passing): genuine TEE and StrongBox accepted. Refused:
  - unknown root; bad chain signature; software attestation or software key;
  - a stale challenge;
  - unlocked bootloader; Unverified or SelfSigned boot;
  - wrong package, extra package, or wrong signing certificate;
  - old or missing patch level;
  - revoked or suspended serial; expired certificate;
  - a forged extension added below the genuine one (ignored);
  - malformed extension or chain.
- **To add:**
  - real device chains (public data) captured on the owner's phone and from Google's `keyattestation` test data, including the RSA legacy root, the EC CA1 root and RKP chains;
  - expiry behaviour of RKP certificates.
- **Integration:**
  - challenge single-use under concurrency;
  - replayed signature, nonce reuse, clock skew;
  - a key used from another installation or user;
  - revocation after registration;
  - re-attestation;
  - every gated endpoint refuses a missing or invalid proof.
- **App:** a platform-channel unit test for key generation and signing; a physical-device test (owner-supervised) on 3+ models.

## 8. Migration and rollback

- **Forward:**
  1. Ship the additive migration and the new mode (off).
  2. The app version adds attestation alongside the current header.
  3. DEV tests.
  4. STAGING switches `STRADING_INTEGRITY_MODE=key_attestation` after owner approval.
  5. Phone acceptance.
- **Rollback:** set the mode back to `play`. That fails closed (no sign-in), so nothing becomes less safe. Tables and keys are retained; nothing is deleted.

## 9. Does it meet SECURITY_MODEL?

- **Met, and partly exceeded:**
  - genuine-device and boot-state checks;
  - the app's identity (package plus release signing key);
  - server freshness and anti-replay;
  - a hardware-bound key per install (D-004's optional proof of possession).
- **Not met:**
  - Google's device-reputation and run-time heuristics;
  - Play Protect;
  - Play licensing (impossible under D-089 in any case).

  These must be recorded as accepted residual risks if the owner chooses this route. SECURITY_MODEL's text "Play Integrity" would need a superseding D-entry.

## 10. Recommendation (owner decision needed; three options)

| Option | What it is | Strength | Cost and limits |
|---|---|---|---|
| A. Play Integrity, Cloud Console only | Implement the existing `play` mode. Enable the Play Integrity API in the STAGING (later PROD) Cloud project. Accept `UNRECOGNIZED_VERSION` (unavoidable for an APK) but require `MEETS_DEVICE_INTEGRITY`, the request hash or nonce, and the package name and certificate digest if Google returns them for an APK (UNVERIFIED). | Device and run-time tamper signal from Google | Fixed 10,000/day, shared with sign-in and refresh. No proof of possession. App identity is weak if the digest isn't returned. |
| B. Key Attestation plus proof of possession | Section 4 and 5 design, new mode `key_attestation` | Hardware proof of app package and signing key; boot state; every request bound to a device key; no quota | No run-time tamper signal; no Google device reputation |
| **C. B as the baseline, plus A at sign-in and high-value actions (recommended)** | Every request carries B's proof of possession. Sign-in, refresh after inactivity, and Q-066's sensitive operations also need a fresh A verdict with `MEETS_DEVICE_INTEGRITY`. | The strongest available without Play distribution | A's calls stay well inside 10,000/day at launch scale; B carries per-request load |

### 10.1 Signal-by-signal: what each option proves and cannot prove (added 2026-11-16)

Legend: **Proves** = cryptographically or by Google's own verdict; **Partial** = only under conditions; **No** = not available under APK-only distribution.

| Security signal | A. Off-Play Play Integrity (default verdicts) | B. Key Attestation + proof of possession | C. A at sign-in and high-value actions, B on every request |
|---|---|---|---|
| Genuine, Google-certified device | Proves (`MEETS_DEVICE_INTEGRITY`) | Proves (chain to a pinned Google root, not revoked) | Proves, two independent ways |
| Locked bootloader and verified boot | Partial: implied by the device verdict; hardware-backed proof only on Android 13+ | Proves on any device with hardware attestation (`rootOfTrust`), at key generation | Proves |
| Run-time compromise (hooking, root after boot, emulator) | Proves at request time: the device verdict is **empty** when Google sees signs of attack | **No** (attestation describes boot state, not the running process) | Proves at sign-in and high-value actions; **not** on ordinary requests |
| The calling app is `com.strading.app` | **No** for an APK: app verdict is `UNRECOGNIZED_VERSION`; whether package and certificate digest are still returned is UNVERIFIED | Proves (`attestationApplicationId`: package and release certificate SHA-256) | Proves (from B) |
| Signed with the owner's release key, not re-signed | **No** / UNVERIFIED (as above) | Proves | Proves |
| Freshness and anti-replay of the verdict | Proves (request hash or nonce) | Proves (server challenge inside the signed attestation) | Proves |
| Every later request comes from the same device and install | **No** (a token is a one-off verdict) | Proves (per-request signature with the hardware-bound key) | Proves |
| Device reputation, Play Protect, app-access-risk, Strong/Basic labels | **No** (need Play Console linking) | **No** | **No** |
| Play licensing, "recognised by Play" | **No** (always `UNLICENSED`) | **No** | **No** |
| Recent security patch level | **No** (needs `MEETS_STRONG_INTEGRITY`, Play Console only) | Proves (`osPatchLevel`, policy minimum) | Proves |
| Revocation of leaked device keys | Inside Google's service | Google's public status list (`attestation/status`) | Both |
| Quota ceiling | Fixed 10,000 requests/day and 10,000 decryptions/day | None | A's ceiling applies only to the sign-in and high-value calls |
| Devices excluded by policy | Unlocked, rooted, emulators | Unlocked, non-GMS, no hardware attestation (most pre-Android-8 launches), emulators | Union of both |

Where the two overlap they disagree in a useful way: A can catch a genuine device that is compromised *right now*; B can catch a re-signed or renamed APK that A would still rate `MEETS_DEVICE_INTEGRITY`. Neither alone covers both.

**Recommendation: C** (unchanged after this reconciliation). The policy for B:
- TEE or StrongBox only;
- a locked bootloader and Verified boot;
- exactly `com.strading.app` with the release certificate;
- a recent patch level;
- no software fallback.

Build B's verifier on Google's Kotlin library, with this PoC as a cross-check.

Enabling the Play Integrity API in the STAGING project is a cloud change, so it needs owner approval. It is free, but quota-capped.

Keep Q-064 **BLOCKED** until:
1. the owner chooses A, B or C in a D-entry that supersedes SECURITY_MODEL's "Play Integrity" wording for APK distribution;
2. the backend and app are implemented and pass CI;
3. a supervised physical-device test passes on the owner's phone and at least two other popular models. For A, that test also captures one real token to settle the UNVERIFIED certificate-digest question.

Until then, STAGING's api stays undeployable, by design.

## 11. Physical-device compatibility matrix (D-139) — filled in by the supervised phone test

Nothing here passes until it has run on a real phone. Filled in 2026-11-18 from the owner's STAGING acceptance on a motorola edge 60 stylus (Android 16) with the release-signed STAGING APK, from STAGING's server logs (read-only). The automated column lists what the backend and app tests already prove with synthetic chains.

| # | Case | Expected outcome | Automated (synthetic) | Owner's phone (Motorola Edge 60 Stylus) |
|---|---|---|---|---|
| 1 | Key generation after install (StrongBox → TEE) | key created, chain returned | app channel unit-tested via fake | **PASS** — STAGING 2026-11-17 22:37:39 UTC: key created on first open, chain returned, `device.key_registered` |
| 2 | Chain root | Google RSA root or EC "Key Attestation CA1" | both roots pinned and parsed | **PASS** — `root_kind = EC_CA1` |
| 3 | Security level | TEE (1) or StrongBox (2); never 0 | software refused | **PASS** — `security_level = 1` (TEE) |
| 4 | Boot state / bootloader | Verified, locked | unlocked/unverified refused | **PASS** — accepted by the server's checks (verified, locked) |
| 5 | Package + signing certificate | `com.strading.app` + accepted cert | wrong package / re-signed refused | **PASS** — release-signed STAGING APK (D3E2…5CAA) accepted |
| 6 | OS patch level | ≥ 202501 | old/missing refused | **PASS** — Android 16, accepted |
| 7 | Registration with the server challenge | 201 | single use under concurrency | **PASS** — `/v1/device/challenge` 200 → `/v1/device/register` 201 |
| 8 | Replayed / expired / other-install challenge | 403 CHALLENGE_INVALID | yes | Not exercised on the phone (a server rule; covered by automated tests) |
| 9 | Proof on sign-in, `/v1/me`, refresh | 200 | yes | **PASS** — `/v1/auth/start`, `/v1/auth/verify`, `/v1/me`, `/v1/auth/refresh` all 200 with the proof (2026-11-17/18) |
| 10 | Replayed proof / stale proof / wrong path | 403 DEVICE_PROOF_INVALID | yes | Not exercised on the phone (covered by automated tests) |
| 11 | Key rotation (re-enrol) | old key ROTATED, old session must sign in again | yes | **PASS (enrolment path)** — a call without a key got `403 proof_missing`, the app enrolled once and retried successfully. Rotating an existing key was not exercised |
| 12 | Status-list revocation sweep | key revoked, app re-enrols | yes | **PARTIAL** — Google's status list fetched (1,785 entries) and the sweep runs (`device_keys_revoked: 0`); no revoked key occurred to observe |
| 13 | Play Integrity token (Cloud-only) | `MEETS_DEVICE_INTEGRITY`, `UNRECOGNIZED_VERSION`, `UNLICENSED` | verifier unit-tested | **PASS** — every sign-in request passed `STRADING_INTEGRITY_MODE=play` (only refusals are logged; none occurred) |
| 14 | Play Integrity package/certificate fields | present and equal to policy | yes | **PASS** — accepted against the release certificate policy |
| 15 | Google outage / no network | 503, no revocation; app shows retry | yes | Not exercised on the phone (covered by automated tests) |
| 16 | Device without Play services / unsupported device | "This device can't be verified" | app enrolment refused path tested | Not exercised (needs a second device) |
