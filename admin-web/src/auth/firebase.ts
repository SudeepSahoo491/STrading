/**
 * Phone OTP and Google sign-in through Firebase Auth (owner D-082): the browser proves the
 * factor with Firebase and hands the resulting ID token to admin-api, which verifies it. No
 * Google password or Gmail credential ever reaches STrading (D-082 item 4).
 *
 * The Firebase web configuration is public and comes from admin-api (`/v1/admin/auth/config`);
 * locally the Firebase Auth emulator replaces Google's services.
 */

import { initializeApp, type FirebaseApp } from "firebase/app";
import {
  type Auth,
  type ConfirmationResult,
  GoogleAuthProvider,
  RecaptchaVerifier,
  connectAuthEmulator,
  getAuth,
  signInWithPhoneNumber,
  signInWithPopup,
  signOut,
} from "firebase/auth";

import type { FirebaseWebConfig } from "../api/types";

let app: FirebaseApp | null = null;
let auth: Auth | null = null;

export function firebaseAuth(config: FirebaseWebConfig): Auth {
  if (auth) return auth;
  if (!config.project_id) throw new Error("Sign-in is not configured.");
  app = initializeApp(
    {
      projectId: config.project_id,
      apiKey: config.api_key ?? "local-emulator",
      authDomain: config.auth_domain ?? `${config.project_id}.firebaseapp.com`,
    },
    "strading-admin",
  );
  auth = getAuth(app);
  if (config.emulator_url) {
    connectAuthEmulator(auth, config.emulator_url, { disableWarnings: true });
    auth.settings.appVerificationDisabledForTesting = true;
  }
  return auth;
}

/** India is the only allowed region (A-001): a bare 10-digit mobile number gets +91. */
export function toE164(phone: string): string {
  const compact = phone.replace(/[\s-]/g, "");
  if (/^[6-9][0-9]{9}$/.test(compact)) return `+91${compact}`;
  if (/^0[6-9][0-9]{9}$/.test(compact)) return `+91${compact.slice(1)}`;
  return compact;
}

/** Send the OTP to `phone`; returns the confirmation to complete with the code. A failed
 * attempt clears its reCAPTCHA, so the step can be retried without reloading the page. */
export async function startPhoneOtp(
  config: FirebaseWebConfig,
  phone: string,
  containerId: string,
): Promise<ConfirmationResult> {
  const instance = firebaseAuth(config);
  const verifier = new RecaptchaVerifier(instance, containerId, { size: "invisible" });
  try {
    return await signInWithPhoneNumber(instance, toE164(phone), verifier);
  } catch (reason) {
    verifier.clear();
    throw reason;
  }
}

/** Complete the OTP and return the Firebase ID token for admin-api. */
export async function confirmPhoneOtp(
  config: FirebaseWebConfig,
  confirmation: ConfirmationResult,
  code: string,
): Promise<string> {
  const credential = await confirmation.confirm(code);
  const token = await credential.user.getIdToken(true);
  // The Firebase session is not the admin session: drop it at once.
  await signOut(firebaseAuth(config));
  return token;
}

/** Google sign-in (OAuth/OIDC) and the Firebase ID token for admin-api. */
export async function googleIdToken(config: FirebaseWebConfig): Promise<string> {
  const instance = firebaseAuth(config);
  const provider = new GoogleAuthProvider();
  provider.setCustomParameters({ prompt: "select_account" });
  const credential = await signInWithPopup(instance, provider);
  const token = await credential.user.getIdToken(true);
  await signOut(instance);
  return token;
}
