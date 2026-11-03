# Super Admin app: private distribution and signing

**Status:** process for later, approved in principle by the owner (D-105 item 2). No production signing key, release credential or release APK exists. Creating them is Phase 14 work and needs the owner's go-ahead.

*Written for the owner, who holds the signing key and installs the app.*

## Rules

- The Super Admin app is a **privately distributed, signed APK**. It is never listed publicly and never shipped with the consumer app.
- It has its own application ID, `com.strading.superadmin`, and its own signing key, which is never the consumer app's key and never a debug key.
- Only the owner holds the signing key. It is never stored in Git, in chat, in the APK or on the phone.

## Local development (today)

A debug build, signed with the local Android debug key, installed with `adb`. It reaches only the local stack through `adb reverse`, and it refuses to run in a release configuration.

## Creating the production signing key (later, by the owner)

1. Create the key on a machine the owner controls: `keytool -genkeypair -alias strading-super-admin -keyalg EC -groupname secp256r1 -validity 9125 -keystore <private path>`.
2. Keep the keystore and its password offline, with an encrypted backup somewhere separate. Losing the key means Android refuses updates and the app must be reinstalled from scratch.
3. Record only the certificate's SHA-256 fingerprint in the private release notes: `keytool -list -v -keystore <private path>`.

## Building a release (later)

Release builds need the real domain, certificate pins and Firebase Android configuration from P12. They must be built from a reviewed commit, on a trusted machine, with the key supplied at build time and never committed.

## Installing or updating

1. Copy the APK to the phone over a private channel the owner controls, for example a cable or the owner's private storage.
2. **Verify before installing, on the PC:**
   - `sha256sum app-release.apk` matches the hash in the private release notes.
   - `apksigner verify --print-certs app-release.apk` shows the recorded certificate fingerprint.
3. Install: `adb install -r app-release.apk`. Android refuses an update whose signature differs, so a replaced APK cannot silently take over.
4. Remove the APK from any temporary location.

Updates are manual. There is no auto-update and no public download link.

## If the phone is lost

1. On the admin web, sign in and revoke the device, or sign out every session. The session ends at once; without any action it ends within 12 hours at most.
2. If the web sign-in is impossible because a factor is gone, use recovery from any device: the registered phone number, both trusted Gmail accounts, then the 24-hour wait.
3. Install the app on the replacement phone. It creates a new device key at the next sign-in. A revoked key can never be registered again.

**Keep the authenticator on a separate device** (D-105 item 10), so one lost phone cannot hold every factor.
