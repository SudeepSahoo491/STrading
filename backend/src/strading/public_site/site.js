// STrading public website (owner D-131 as amended by D-133).
//
// Phone ownership is proved by Google/Firebase Phone Authentication with the official web SDK:
// RecaptchaVerifier (app verification), signInWithPhoneNumber() (Google sends the SMS) and
// ConfirmationResult.confirm(). The page then sends only the Firebase ID token to this site's
// own API (/v1/web/auth/*), which verifies it and takes the phone number only from the token.
// The Firebase session is kept in memory and signed out at once; the page holds no secret and
// talks to no SMS provider.

const SDK = "https://www.gstatic.com/firebasejs/12.19.0/";
const $ = (id) => document.getElementById(id);
const PHONE_RE = /^[6-9][0-9]{9}$/;
const CODE_RE = /^[0-9]{6}$/;
const REF_RE = /^\/r\/(REF-[0-9A-HJKMNP-TV-Z]{12})\/?$/i;
const RESEND_SECONDS = 60;

// The API origin: empty when this server serves the page; the branded Firebase Hosting copy
// names the API (owner 2026-11-22). Only a plain https origin is ever used.
const API_BASE = (() => {
  const value = document.querySelector('meta[name="strading-api"]')?.content || "";
  return /^https:\/\/[a-z0-9.-]+$/.test(value) ? value : "";
})();

// ---- small helpers --------------------------------------------------------------------------
async function api(path, body) {
  let response;
  try {
    response = await fetch(API_BASE + path, {
      method: body === undefined ? "GET" : "POST",
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "omit",
      cache: "no-store",
    });
  } catch (_) {
    return { ok: false, message: "You're offline. Check your connection and try again." };
  }
  let envelope = null;
  try {
    envelope = await response.json();
  } catch (_) {
    envelope = null;
  }
  if (response.ok && envelope && envelope.success) return { ok: true, data: envelope.data };
  const error = (envelope && envelope.error) || {};
  const details = Array.isArray(error.details) ? error.details : [];
  let message = error.message || "Something went wrong. Try again.";
  if (error.code === "RATE_LIMITED" && error.retry_after_seconds) {
    const minutes = Math.max(1, Math.ceil(error.retry_after_seconds / 60));
    message = `Too many attempts. Try again in ${minutes} min.`;
  }
  return { ok: false, code: error.code, message, details };
}

// The username rule (D-043), checked here first so the customer sees what to change. The server
// checks it again and stays the only authority.
const USERNAME_RULE = /^[A-Za-z][A-Za-z0-9_]{2,29}$/;
const USERNAME_HELP =
  "Username: 3–30 characters, start with an English letter, then only letters, numbers or _ " +
  "(no spaces, dots or other symbols). For example: ravi_123";

function usernameProblem(value) {
  if (!value) return "Enter a username.";
  if (USERNAME_RULE.test(value)) return "";
  if (/\s/.test(value)) return "A username can't have spaces. Use _ instead, for example ravi_kumar.";
  if (value.length < 3) return "A username needs at least 3 characters.";
  if (!/^[A-Za-z]/.test(value)) return "A username must start with an English letter (A–Z).";
  return USERNAME_HELP;
}

// Firebase error codes -> calm, safe messages (never raw provider text).
function firebaseMessage(error) {
  const code = (error && error.code) || "";
  const messages = {
    "auth/invalid-phone-number": "Enter a valid 10-digit Indian mobile number.",
    "auth/missing-phone-number": "Enter a valid 10-digit Indian mobile number.",
    "auth/too-many-requests": "Too many attempts. Please wait a while and try again.",
    "auth/quota-exceeded": "Codes can't be sent right now. Please try again later.",
    "auth/captcha-check-failed": "The security check failed. Please try again.",
    "auth/invalid-app-credential": "The security check failed. Please try again.",
    "auth/invalid-verification-code": "That code is incorrect. Check it and try again.",
    "auth/code-expired": "This code has expired. Request a new code.",
    "auth/session-expired": "This code has expired. Request a new code.",
    "auth/network-request-failed": "You're offline. Check your connection and try again.",
    "auth/operation-not-allowed": "Phone numbers from this region aren't supported.",
    "auth/unauthorized-domain": "Sign-in isn't available on this address yet.",
  };
  return messages[code] || "Something went wrong. Try again.";
}

function show(el, visible) {
  el.hidden = !visible;
}

function setText(el, text, ok) {
  el.textContent = text || "";
  el.classList.toggle("ok", Boolean(ok));
}

function busy(button, on) {
  button.disabled = on;
  if (on) button.setAttribute("aria-busy", "true");
  else button.removeAttribute("aria-busy");
}

const digits = (value) => value.replace(/\D/g, "").slice(-10);

// ---- state ------------------------------------------------------------------------------------
const state = {
  firebase: null, // { auth, RecaptchaVerifier, signInWithPhoneNumber, signOut }
  downloadUrl: null,
  referralCode: null,
  referralConfirmation: null,
  reg: { confirmation: null, ticket: null, timer: null },
  login: { confirmation: null, timer: null },
  rec: { confirmation: null, timer: null },
};

// ---- tabs and panels --------------------------------------------------------------------------
const panels = ["panel-register", "panel-login", "panel-done", "panel-forgot"];

function open(panel) {
  panels.forEach((id) => show($(id), id === panel));
  const register = panel === "panel-register";
  const login = panel === "panel-login" || panel === "panel-forgot";
  $("tab-register").classList.toggle("is-active", register);
  $("tab-login").classList.toggle("is-active", login);
  $("tab-register").setAttribute("aria-selected", String(register));
  $("tab-login").setAttribute("aria-selected", String(login));
}

$("tab-register").addEventListener("click", () => open("panel-register"));
$("tab-login").addEventListener("click", () => open("panel-login"));
document.querySelectorAll("[data-goto=login]").forEach((b) =>
  b.addEventListener("click", () => open("panel-login")),
);
$("forgot-open").addEventListener("click", () => open("panel-forgot"));

// Show / hide each password independently.
document.querySelectorAll("[data-toggle]").forEach((button) => {
  button.addEventListener("click", () => {
    const input = $(button.getAttribute("data-toggle"));
    const visible = input.type === "password";
    input.type = visible ? "text" : "password";
    button.setAttribute("aria-pressed", String(visible));
    button.setAttribute("aria-label", visible ? "Hide password" : "Show password");
  });
});

// ---- referral (from the referrer's link only; never typed or edited) --------------------------
const match = REF_RE.exec(window.location.pathname);
if (match) {
  state.referralCode = match[1].toUpperCase();
  $("referral-code").textContent = state.referralCode;
  $("referral-note").textContent = "We'll check this code after your phone number is verified.";
} else {
  $("referral-code").textContent = "No referral code";
  $("referral-note").textContent =
    "You opened this page without a referral link. You can still register.";
}

// ---- Firebase (the existing STrading project, configured by the server) -----------------------
async function startFirebase() {
  const result = await api("/v1/web/auth/config");
  state.downloadUrl =
    result.ok && typeof result.data.app_download_url === "string" &&
    result.data.app_download_url.startsWith("https://")
      ? result.data.app_download_url
      : null;
  const config = result.ok ? result.data.firebase : null;
  if (!config) {
    show($("service-notice"), true);
    $("reg-send").disabled = true;
    $("login-send").disabled = true;
    $("rec-send").disabled = true;
    return;
  }
  show($("load-notice"), true);
  try {
    const appModule = await import(`${SDK}firebase-app.js`);
    const authModule = await import(`${SDK}firebase-auth.js`);
    const app = appModule.initializeApp({
      apiKey: config.api_key,
      authDomain: config.auth_domain,
      projectId: config.project_id,
      ...(config.app_id ? { appId: config.app_id } : {}),
    });
    // Nothing is persisted in the browser; the session is signed out after each check.
    const auth = authModule.initializeAuth(app, { persistence: authModule.inMemoryPersistence });
    auth.languageCode = "en";
    state.firebase = {
      auth,
      RecaptchaVerifier: authModule.RecaptchaVerifier,
      signInWithPhoneNumber: authModule.signInWithPhoneNumber,
      signOut: authModule.signOut,
    };
  } catch (_) {
    show($("service-notice"), true);
    $("reg-send").disabled = true;
    $("login-send").disabled = true;
    $("rec-send").disabled = true;
  } finally {
    show($("load-notice"), false);
  }
}

// One invisible reCAPTCHA per send: Google checks the request before it sends any SMS.
function newVerifier() {
  const slot = $("recaptcha-container");
  slot.replaceChildren();
  const holder = document.createElement("div");
  slot.appendChild(holder);
  return new state.firebase.RecaptchaVerifier(state.firebase.auth, holder, { size: "invisible" });
}

function countdown(flow, button) {
  clearInterval(state[flow].timer);
  let left = RESEND_SECONDS;
  button.disabled = true;
  button.textContent = `Resend in ${left}s`;
  state[flow].timer = setInterval(() => {
    left -= 1;
    if (left <= 0) {
      clearInterval(state[flow].timer);
      button.disabled = !state.firebase;
      button.textContent = "Resend code";
    } else {
      button.textContent = `Resend in ${left}s`;
    }
  }, 1000);
}

// Owner D-143: sign-in and password recovery send a code only to a number that has an account.
const NO_ACCOUNT_MESSAGE =
  "No STrading account is registered with this phone number. Please register first using the Register tab.";

async function sendCode(flow, phoneInput, codeInput, button, status, errorEl, requireAccount = false) {
  const phone = digits(phoneInput.value);
  setText(errorEl, "");
  if (!PHONE_RE.test(phone)) {
    setText(errorEl, "Enter a valid 10-digit Indian mobile number.");
    phoneInput.focus();
    return;
  }
  if (!state.firebase) return;
  busy(button, true);
  if (requireAccount) {
    const check = await api("/v1/web/auth/phone-check", { phone: `+91${phone}` });
    if (!check.ok) {
      busy(button, false);
      setText(errorEl, check.code === "PHONE_NOT_REGISTERED" ? NO_ACCOUNT_MESSAGE : check.message);
      return;
    }
  }
  let verifier = null;
  try {
    verifier = newVerifier();
    state[flow].confirmation = await state.firebase.signInWithPhoneNumber(
      state.firebase.auth,
      `+91${phone}`,
      verifier,
    );
    codeInput.disabled = false;
    codeInput.value = "";
    codeInput.focus();
    setText(status, "A 6-digit code is on its way by SMS.", true);
    busy(button, false);
    countdown(flow, button);
  } catch (error) {
    busy(button, false);
    setText(errorEl, firebaseMessage(error));
  } finally {
    if (verifier) verifier.clear();
  }
}

// The code -> a Firebase ID token for the server; the browser keeps no Firebase session.
async function idTokenFor(flow, code) {
  const confirmation = state[flow].confirmation;
  if (!confirmation) throw { code: "auth/session-expired" };
  const credential = await confirmation.confirm(code);
  try {
    return await credential.user.getIdToken();
  } finally {
    await state.firebase.signOut(state.firebase.auth);
  }
}

// ---- registration -----------------------------------------------------------------------------
$("reg-send").addEventListener("click", () =>
  sendCode("reg", $("reg-phone"), $("reg-code"), $("reg-send"), $("reg-code-status"), $("reg-error")),
);

$("reg-phone").addEventListener("input", () => {
  // A changed number needs a new code.
  state.reg.confirmation = null;
  state.reg.ticket = null;
  state.referralConfirmation = null;
  $("reg-details").disabled = true;
  $("reg-submit").disabled = true;
  $("reg-code").disabled = true;
  show($("referral-confirm-row"), false);
});

$("reg-code").addEventListener("input", async (event) => {
  const code = event.target.value.replace(/\D/g, "").slice(0, 6);
  event.target.value = code;
  if (!CODE_RE.test(code) || !state.reg.confirmation || state.reg.ticket) return;
  setText($("reg-error"), "");
  $("reg-code").disabled = true;
  let token;
  try {
    token = await idTokenFor("reg", code);
  } catch (error) {
    $("reg-code").disabled = false;
    setText($("reg-error"), firebaseMessage(error));
    return;
  }
  const result = await api("/v1/web/auth/register/verify-phone", { firebase_id_token: token });
  if (!result.ok) {
    // Firebase accepted this code once; any retry needs a new one.
    state.reg.confirmation = null;
    setText($("reg-error"), result.message);
    setText(
      $("reg-code-status"),
      result.code === "CONFLICT_STATE"
        ? "This number is already registered. Use Login instead."
        : "Request a new code to try again.",
    );
    return;
  }
  state.reg.ticket = result.data.signup_ticket;
  setText($("reg-code-status"), "Phone number verified.", true);
  $("reg-details").disabled = false;
  $("reg-submit").disabled = false;
  $("reg-username").focus();
  await loadReferral();
});

async function loadReferral() {
  if (!state.referralCode || !state.reg.ticket) return;
  const result = await api("/v1/web/auth/referral-preview", {
    signup_ticket: state.reg.ticket,
    referral_code: state.referralCode,
  });
  if (!result.ok) {
    $("referral-note").textContent =
      "This referral link isn't valid any more. You can still register without it.";
    return;
  }
  state.referralConfirmation = result.data.referral_confirmation;
  $("referral-note").textContent = `Referred by ${result.data.referrer_display}.`;
  $("referral-confirm-text").textContent = `Yes, ${result.data.referrer_display} referred me`;
  $("referral-confirm").checked = false;
  show($("referral-confirm-row"), true);
}

$("panel-register").addEventListener("submit", async (event) => {
  event.preventDefault();
  setText($("reg-error"), "");
  if (!state.reg.ticket) {
    setText($("reg-error"), "Verify your phone number with the SMS code first.");
    return;
  }
  const password = $("reg-password").value;
  if (password !== $("reg-password2").value) {
    setText($("reg-error"), "The two passwords don't match.");
    return;
  }
  const usernameIssue = usernameProblem($("reg-username").value.trim());
  if (usernameIssue) {
    setText($("reg-error"), usernameIssue);
    $("reg-username").focus();
    return;
  }
  busy($("reg-submit"), true);
  const confirmed = state.referralConfirmation && $("referral-confirm").checked;
  const result = await api("/v1/web/auth/register", {
    signup_ticket: state.reg.ticket,
    username: $("reg-username").value.trim(),
    password,
    password_confirmation: $("reg-password2").value,
    referral_confirmation: confirmed ? state.referralConfirmation : null,
  });
  busy($("reg-submit"), false);
  if (!result.ok) {
    const usernameRefused =
      result.code === "VALIDATION_ERROR" &&
      result.details.some((detail) => detail && detail.loc === "body.username");
    setText($("reg-error"), usernameRefused ? USERNAME_HELP : result.message);
    if (usernameRefused) $("reg-username").focus();
    if (result.code === "SIGNUP_TICKET_INVALID") {
      state.reg.ticket = null;
      $("reg-details").disabled = true;
      setText($("reg-code-status"), "Your verification expired. Request a new code.");
    }
    return;
  }
  done("Registration complete", "Get the STrading app and sign in there with your phone number.");
});

// ---- existing customer login ------------------------------------------------------------------
$("login-send").addEventListener("click", () =>
  sendCode("login", $("login-phone"), $("login-code"), $("login-send"), $("login-code-status"),
    $("login-error"), true),
);

function loginReady() {
  $("login-submit").disabled = !(
    state.login.confirmation && CODE_RE.test($("login-code").value) && $("login-password").value
  );
}
$("login-code").addEventListener("input", (event) => {
  event.target.value = event.target.value.replace(/\D/g, "").slice(0, 6);
  loginReady();
});
$("login-password").addEventListener("input", loginReady);
$("login-phone").addEventListener("input", () => {
  state.login.confirmation = null;
  $("login-code").disabled = true;
  loginReady();
});

$("panel-login").addEventListener("submit", async (event) => {
  event.preventDefault();
  setText($("login-error"), "");
  busy($("login-submit"), true);
  let token;
  try {
    token = await idTokenFor("login", $("login-code").value);
  } catch (error) {
    busy($("login-submit"), false);
    setText($("login-error"), firebaseMessage(error));
    return;
  }
  // A code works once: a retry needs a new code.
  state.login.confirmation = null;
  $("login-code").disabled = true;
  const result = await api("/v1/web/auth/sign-in", {
    firebase_id_token: token,
    password: $("login-password").value,
  });
  busy($("login-submit"), false);
  if (!result.ok) {
    setText($("login-error"), result.message);
    setText($("login-code-status"), "Request a new code to try again.");
    loginReady();
    return;
  }
  done("You're logged in", "Get the STrading app and sign in there with your phone number.");
});

// ---- forgotten password: phone-code recovery with a safety hold (owner decision Q-072) ---------
$("rec-send").addEventListener("click", () =>
  sendCode("rec", $("rec-phone"), $("rec-code"), $("rec-send"), $("rec-code-status"),
    $("rec-error"), true),
);

function recReady() {
  $("rec-submit").disabled = !(
    state.rec.confirmation && CODE_RE.test($("rec-code").value) &&
    $("rec-password").value && $("rec-password2").value
  );
}
$("rec-code").addEventListener("input", (event) => {
  event.target.value = event.target.value.replace(/\D/g, "").slice(0, 6);
  recReady();
});
$("rec-password").addEventListener("input", recReady);
$("rec-password2").addEventListener("input", recReady);
$("rec-phone").addEventListener("input", () => {
  state.rec.confirmation = null;
  $("rec-code").disabled = true;
  recReady();
});

$("panel-forgot").addEventListener("submit", async (event) => {
  event.preventDefault();
  setText($("rec-error"), "");
  const password = $("rec-password").value;
  if (password !== $("rec-password2").value) {
    setText($("rec-error"), "The two passwords don't match.");
    return;
  }
  busy($("rec-submit"), true);
  let token;
  try {
    token = await idTokenFor("rec", $("rec-code").value);
  } catch (error) {
    busy($("rec-submit"), false);
    setText($("rec-error"), firebaseMessage(error));
    return;
  }
  // A code works once: a retry needs a new code.
  state.rec.confirmation = null;
  $("rec-code").disabled = true;
  const result = await api("/v1/web/auth/password/recover", {
    firebase_id_token: token,
    password,
    password_confirmation: $("rec-password2").value,
  });
  busy($("rec-submit"), false);
  if (!result.ok) {
    setText($("rec-error"), result.message);
    setText($("rec-code-status"), "Request a new code to try again.");
    recReady();
    return;
  }
  const days = Math.max(1, Math.round(result.data.hold_hours / 24));
  done(
    "Password reset",
    `Your new website password is ready. For your safety, payment destinations can't be ` +
      `changed for ${days} days, and the app shows a security notice.`,
  );
});

// ---- success ----------------------------------------------------------------------------------
function done(title, text) {
  ["reg-password", "reg-password2", "login-password", "rec-password", "rec-password2"].forEach(
    (id) => ($(id).value = ""),
  );
  $("done-title").textContent = title;
  $("done-text").textContent = text;
  const link = $("download");
  if (state.downloadUrl) {
    link.href = state.downloadUrl;
    show(link, true);
    show($("download-soon"), false);
  } else {
    show(link, false);
    show($("download-soon"), true);
  }
  open("panel-done");
}

startFirebase();
