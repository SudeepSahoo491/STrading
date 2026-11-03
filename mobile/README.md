# mobile/ — STrading consumer app (Flutter, Android)

Phase 11. The foundation (D-090) and consumer sign-in (D-091 B6, D-092); no other
feature screens yet. The app is an
untrusted client: it displays backend values and never computes money, rewards,
capacity, statuses or eligibility. Behaviour and wording: [UI_SPEC](../docs/UI_SPEC.md).
Visual design (frozen, D-088): [docs/design/](../docs/design/).

## Run locally
```
docker compose up --build -d          # from the repo root: API, PostgreSQL, Redis, Firebase Auth emulator
flutter pub get
flutter run --dart-define-from-file=config/local.json   # Android emulator → API 10.0.2.2:8000, Auth emulator 10.0.2.2:9099
flutter analyze
flutter test                          # unit, widget and contract tests
flutter test test_e2e --concurrency=1 # sign-in, HOME and BUY end to end on the local stack (skips if down)
```
`config/local.json` holds non-secret local values only. Builds without a valid
configuration (unknown environment, non-HTTPS API, staging/production without pins, a
Firebase Auth emulator outside local/test/dev) show a configuration screen and make no
request. Sign-in codes come from the Firebase Auth emulator (no SMS; the emulator prints
them and lists them at `http://127.0.0.1:9099/emulator/v1/projects/demo-strading/verificationCodes`).
Staging and production have no phone provider until the real Firebase project (P12).

**A USB phone (debug only, D-093):** forward the two local ports over the cable, then build
or run with the device configuration. Nothing is exposed on the network.
```
adb reverse tcp:8000 tcp:8000 && adb reverse tcp:9099 tcp:9099
flutter run --dart-define-from-file=config/local-device.json
```
Never build a release APK or AAB, or sign with anything but the SDK debug key (D-089, Q-064).

Do not build or sign an APK: distribution is APK-only with no Google Play (D-089), and
release signing is an open decision (Q-064). Release builds carry no signing config.

## Structure
- `lib/app/`: bootstrap and error boundary, router (5 tabs + Message Box), shell.
- `lib/core/`: build configuration, safe logging, the API client (envelope, typed
  failures, idempotent actions, read retries, offline detection, pinning policy),
  security (Keystore-backed tokens, session cleanup, integrity abstraction,
  FLAG_SECURE and sensitive copy).
- `lib/design/`: Cyprus Clay tokens, `ClaySurface` with its rules, reusable components
  and the money / platform credit / selling capacity components.
- `lib/features/auth/`: sign-in (phone, code, username), session restore, refresh and
  sign out, and the session, integrity, terms-gate and restricted-account screens.
- `test/`: unit, widget and contract tests (the contract tests read
  `../backend/openapi/api-v1.json`).

## Rules that tests enforce
- No admin code, hosts or routes in the consumer app.
- Every API path used exists in the committed consumer contract.
- No "wallet", "quota", "earn"-style or "Payment Successful" wording in UI strings.
- Credit amounts always carry the credit glyph and a label; capacity uses the exact
  wording "Remaining selling capacity" on a flat dashed boundary; signed amounts are
  neutral.
- Text contrast at least 4.5:1, control outlines at least 3:1, targets at least 48 dp.
- The integrity stub exists only in local, test and dev (Q-064, Q-066 open).
- The Firebase Auth emulator only in local, test and dev; no production Firebase
  configuration is committed.
