# mobile/ — STrading consumer app (Flutter, Android)

Phase 11. **Foundation only** so far (D-090): no feature screens yet. The app is an
untrusted client: it displays backend values and never computes money, rewards,
capacity, statuses or eligibility. Behaviour and wording: [UI_SPEC](../docs/UI_SPEC.md).
Visual design (frozen, D-088): [docs/design/](../docs/design/).

## Run locally
```
flutter pub get
flutter run --dart-define-from-file=config/local.json   # emulator → local API at 10.0.2.2:8000
flutter analyze
flutter test
```
`config/local.json` holds non-secret local values only. Builds without a valid
configuration (unknown environment, non-HTTPS API, staging/production without pins)
show a configuration screen and make no request.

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
