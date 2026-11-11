# Phase 12 DEV: your one-time console steps (IAP and sign-in)

*Written for the owner. Project: `strading-dev-uniqueid` (DEV only).*

Google only lets the account owner create OAuth clients; there is no API for it. These steps take about 15 minutes.

**Never send me a client *secret* or any password.** You type the secret into the Google console yourself. The client **IDs** are public (they end in `.apps.googleusercontent.com`), so paste those to me.

## A. Google Auth Platform (the consent screen and clients)

Open https://console.cloud.google.com/auth/overview?project=strading-dev-uniqueid

1. **Branding:**
   - App name: `STrading DEV`
   - User support email: `sudeep491busi@gmail.com`
   - Developer contact: the same address. Save.
2. **Audience:**
   - User type **External**, publishing status **Testing**.
   - **Test users:** add `sudeep491busi@gmail.com` and `sudeepsahoogo491@gmail.com`.
3. **Data access:** add only the scopes `openid` and `.../auth/userinfo.email`. Add nothing else.
4. **Clients → Create client → Web application:**
   - Name: `STrading DEV admin (IAP + Google sign-in)`.
   - Authorized redirect URIs:
     - `https://strading-dev-uniqueid.firebaseapp.com/__/auth/handler`
     - After creating it, edit the client and also add `https://iap.googleapis.com/v1/oauth/clientIds/<THIS-WEB-CLIENT-ID>:handleRedirect`.
   - Copy the **Client ID**, and send it to me.
   - Keep the **Client secret** in the console. Don't send it to me.
5. **Clients → Create client → Android:**
   - Name: `STrading DEV Super Admin app`.
   - Package name: `com.strading.superadmin`.
   - SHA-1: `5F:65:7E:A4:23:50:68:36:8A:38:1D:BC:FE:54:28:65:05:36:8F:A4` (the public fingerprint of this PC's debug signing key, used by DEV builds; your release key is added later).
   - Send me the **Client ID**.

## B. IAP uses your web client

Open https://console.cloud.google.com/security/iap?project=strading-dev-uniqueid, find **admin-api** (Cloud Run), then its **Settings** (⋮ → Settings):

- Under **OAuth**, choose **Custom OAuth** and enter the **web** client ID and its **secret**, from step A4. Save.

## C. Add Firebase to the project (needed for phone OTP and Google sign-in in the apps)

1. Open https://console.firebase.google.com and choose **Add project**.
2. Pick the **existing** Google Cloud project `strading-dev-uniqueid`. Don't create a new one.
   - Accept the terms.
   - **Turn Google Analytics off.**
3. In the new Firebase project, **Add app → Android** twice. The SHA certificates are needed for phone sign-in on Android.

| Package | Nickname | SHA-1 | SHA-256 |
|---|---|---|---|
| `com.strading.app` | `customer DEV` | the SHA-1 above | `FD:CF:A2:6A:63:59:2B:FD:1B:8B:D4:C6:76:DD:61:E7:EB:21:B1:4F:05:30:43:19:2A:EB:69:3B:DA:1D:CA:A8` |
| `com.strading.superadmin` | `super admin DEV` | the SHA-1 above | the SHA-256 above |

   You do **not** need to download `google-services.json` or send it to me. I read the public app settings from the project myself.

## D. Google sign-in for the Super Admin (Identity Platform)

1. Open https://console.cloud.google.com/customer-identity/providers?project=strading-dev-uniqueid
2. Choose **Add a provider → Google**.
3. Enter the **web** client ID and **secret** from step A4.
4. Enable it and save.

## What I do afterwards (with your approval of a small Terraform plan first)

- Add the Android client ID to IAP's programmatic-access allowlist.
- Add **fictional DEV test phone numbers** to Identity Platform, so automated tests sign in without real SMS.
- Configure both apps for the real DEV Firebase project.
- Add the Super Admin app's Google ID token for IAP (`Proxy-Authorization`).
- Bootstrap the DEV Super Admin with you.
- Run the remaining upload and test-virus checks through the API.
- Do the IAP test on your phone, telling you before I touch the phone.
