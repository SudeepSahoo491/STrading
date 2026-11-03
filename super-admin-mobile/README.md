# super-admin-mobile/ — the STrading Super Admin app (Phase 11A)

A separate Android app for the single Super Admin (D-083 item 4, D-105, D-106), on the existing `admin-api`. It is never part of the consumer APK and shares no code, storage, signing key or tokens with `mobile/`. The app is an untrusted client: it shows server data and asks; admin-api authorizes every call.

- Application ID: `com.strading.superadmin`
- Distribution: a privately distributed signed APK ([process](../docs/phase-11a/P11A_DISTRIBUTION_AND_SIGNING.md))
- First-time setup and invitation acceptance stay on the admin web

## Security model in short

| Layer | Where | What it does |
|---|---|---|
| Sign-in | Server | Password, phone OTP, primary Google account, authenticator (D-082) |
| Device key | Keystore + server | A non-exportable P-256 key signs every refresh |
| Session | Server | 12 hours at most, rotating refresh, reuse revokes it |
| Step-up | Server | Password and a fresh authenticator code for 5 minutes |
| Authorization | Server | One capability per route, on every call |
| App lock, screen lock, `FLAG_SECURE` | Phone | Local barriers only |

## Run locally

From the repository root, start the backend (see the root README), then:

```sh
adb reverse tcp:8001 tcp:8001
adb reverse tcp:9099 tcp:9099
adb reverse tcp:4443 tcp:4443
flutter run --dart-define-from-file=config/local-device.json
```

`config/local-device.json` holds non-secret local values only. A build without a valid configuration opens nothing.

## Checks

```sh
dart format --set-exit-if-changed --line-length 100 .
flutter analyze
flutter test
```

Kotlin tests: `gradlew :app:testDebugUnitTest` in `android/`.

## Layout

| Path | Contents |
|---|---|
| `android/app/src/main/kotlin/` | Keystore device key, sealed store, app lock |
| `lib/core/` | Configuration, API client, session, identity providers |
| `lib/features/catalog.dart` | Every screen and action, as data |
| `lib/design/` | Theme and shared components |
| `lib/features/shell.dart` | Sidebar, rail, drawer and workspace navigation |
| `lib/features/generic_pages.dart` | Generic workspaces, lists and forms |
| `lib/features/dashboard_page.dart`, `record_pages.dart`, `user_pages.dart`, `control_pages.dart` | Workspaces with their own workflow |
| `test/catalog_test.dart` | Proves every Admin API operation has a place in the app, and every column, filter and form field exists in the contract |
| `test/workspace_test.dart` | Navigation, step-up, balance, adjustment and freeze behaviour |
| `test/isolation_test.dart` | Proves the separation from the consumer app |
