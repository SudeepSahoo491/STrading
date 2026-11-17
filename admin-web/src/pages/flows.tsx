/**
 * Staff sign-in, the one-time bootstrap, invitation acceptance and Super Admin recovery
 * (owner D-082, D-083 item 1). The server drives every flow: it says which factor comes next
 * (phone OTP, a Google account, authenticator enrolment) and verifies each proof itself.
 */

import type { ConfirmationResult } from "firebase/auth";
import { type FormEvent, useEffect, useState } from "react";
import { useNavigate } from "react-router";

import { get, post } from "../api/client";
import type { AuthConfig, FlowState, StaffSession } from "../api/types";
import { confirmPhoneOtp, googleIdToken, startPhoneOtp } from "../auth/firebase";
import { useSession } from "../auth/session";
import { ErrorNote } from "../components/ui";

const STEP_LABELS: Record<string, string> = {
  PHONE: "Verify your phone with a one-time code",
  NEW_PHONE: "Verify the new phone with a one-time code",
  GOOGLE_PRIMARY: "Sign in with your primary Gmail account",
  GOOGLE_SECONDARY: "Sign in with your secondary Gmail account",
  NEW_GOOGLE: "Sign in with the new Gmail account",
  TOTP_ENROLMENT: "Set up your authenticator app",
  GOOGLE_ANY: "Sign in with one of your trusted Gmail accounts",
  AUTHENTICATOR: "Enter the code from your authenticator app",
};

function useAuthConfig(): AuthConfig | null {
  const [config, setConfig] = useState<AuthConfig | null>(null);
  useEffect(() => {
    get<AuthConfig>("/v1/admin/auth/config").then(setConfig).catch(() => setConfig(null));
  }, []);
  return config;
}

/** One server-driven verification step; calls `onState` with the server's next state. */
export function FlowSteps({
  flowToken,
  state,
  onState,
}: {
  flowToken: string;
  state: FlowState;
  onState: (state: FlowState) => void;
}) {
  const config = useAuthConfig();
  const [phone, setPhone] = useState("");
  const [otp, setOtp] = useState("");
  const [confirmation, setConfirmation] = useState<ConfirmationResult | null>(null);
  const [enrolment, setEnrolment] = useState<{ otpauth_uri: string; secret: string } | null>(null);
  const [totp, setTotp] = useState("");
  const [error, setError] = useState<unknown>(null);
  const step = state.next_step;
  if (!step) return null;

  async function sendOtp(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      if (!config) throw new Error("Sign-in is not configured.");
      setConfirmation(await startPhoneOtp(config.firebase, phone, "recaptcha"));
    } catch (reason) {
      setError(reason);
    }
  }

  async function confirmOtp(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      if (!config || !confirmation) return;
      const token = await confirmPhoneOtp(config.firebase, confirmation, otp);
      onState(
        await post<FlowState>("/v1/admin/auth/flow/phone", {
          flow_token: flowToken,
          firebase_id_token: token,
        }),
      );
      setConfirmation(null);
      setOtp("");
    } catch (reason) {
      setError(reason);
    }
  }

  async function google() {
    setError(null);
    try {
      if (!config) throw new Error("Sign-in is not configured.");
      const token = await googleIdToken(config.firebase);
      onState(
        await post<FlowState>("/v1/admin/auth/flow/google", {
          flow_token: flowToken,
          google_id_token: token,
        }),
      );
    } catch (reason) {
      setError(reason);
    }
  }

  /** D-120: a code from the current authenticator, as a recovery step. */
  async function authenticator(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      onState(
        await post<FlowState>("/v1/admin/auth/flow/authenticator-code", {
          flow_token: flowToken,
          totp_code: totp.trim(),
        }),
      );
      setTotp("");
    } catch (reason) {
      setError(reason);
    }
  }

  async function enrol() {
    setError(null);
    try {
      // The secret is shown until the owner confirms it is in the authenticator app; moving on
      // at once unmounted this step and the secret was never seen (first STAGING bootstrap).
      setEnrolment(
        await post<{ otpauth_uri: string; secret: string }>("/v1/admin/auth/flow/authenticator", {
          flow_token: flowToken,
        }),
      );
    } catch (reason) {
      setError(reason);
    }
  }

  return (
    <section className="flow-step">
      <h2>{STEP_LABELS[step] ?? step}</h2>
      {step === "PHONE" || step === "NEW_PHONE" ? (
        confirmation ? (
          <form onSubmit={(event) => void confirmOtp(event)}>
            <label>
              One-time code
              <input
                inputMode="numeric"
                autoComplete="one-time-code"
                value={otp}
                onChange={(event) => setOtp(event.target.value)}
                required
              />
            </label>
            <button type="submit">Verify</button>
          </form>
        ) : (
          <form onSubmit={(event) => void sendOtp(event)}>
            <label>
              Phone number
              <input
                type="tel"
                autoComplete="tel"
                value={phone}
                onChange={(event) => setPhone(event.target.value)}
                required
              />
            </label>
            <button type="submit">Send code</button>
          </form>
        )
      ) : null}
      {step === "GOOGLE_SECONDARY" ? (
        <p className="small">
          Behind Google&apos;s access check each trusted-Gmail step must use the account the
          browser is signed in with. First open{" "}
          <code>/?gcp-iap-mode=CLEAR_LOGIN_COOKIE</code> in a new tab and sign in there with your
          secondary Gmail, then come back to this tab.
        </p>
      ) : null}
      {step.startsWith("GOOGLE") || step === "NEW_GOOGLE" ? (
        <button type="button" onClick={() => void google()}>
          Continue with Google
        </button>
      ) : null}
      {step === "AUTHENTICATOR" ? (
        <form onSubmit={(event) => void authenticator(event)}>
          <label>
            6-digit code
            <input
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={6}
              value={totp}
              onChange={(event) => setTotp(event.target.value)}
              required
            />
          </label>
          <button type="submit">Verify</button>
        </form>
      ) : null}
      {step === "TOTP_ENROLMENT" && !enrolment ? (
        <button type="button" onClick={() => void enrol()}>
          Create authenticator secret
        </button>
      ) : null}
      {enrolment ? (
        <div className="secret">
          <p>
            In your authenticator app choose &quot;Enter a setup key&quot;, type this key (time
            based), then continue. It is shown only now.
          </p>
          <p>
            Setup key: <code>{enrolment.secret}</code>
          </p>
          <p className="small">
            Link: <code>{enrolment.otpauth_uri}</code>
          </p>
          <button
            type="button"
            onClick={() =>
              onState({
                ...state,
                next_step: null,
                completed_steps: [...state.completed_steps, step],
              })
            }
          >
            I&apos;ve added it to my authenticator
          </button>
        </div>
      ) : null}
      <div id="recaptcha" />
      <ErrorNote error={error} />
    </section>
  );
}

// ---- sign-in -----------------------------------------------------------------------------------
export function LoginPage() {
  const { adopt } = useSession();
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [flow, setFlow] = useState<{ token: string; state: FlowState } | null>(null);
  const [code, setCode] = useState("");
  const [error, setError] = useState<unknown>(null);

  async function start(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      const state = await post<FlowState>("/v1/admin/auth/login", { username, password });
      setPassword("");
      setFlow({ token: state.flow_token ?? "", state });
    } catch (reason) {
      setError(reason);
    }
  }

  async function complete(event: FormEvent) {
    event.preventDefault();
    if (!flow) return;
    setError(null);
    try {
      adopt(
        await post<StaffSession>("/v1/admin/auth/login/complete", {
          flow_token: flow.token,
          totp_code: code,
        }),
      );
      navigate("/");
    } catch (reason) {
      setError(reason);
    }
  }

  return (
    <main className="auth">
      <h1>STrading Admin sign-in</h1>
      {!flow ? (
        <form onSubmit={(event) => void start(event)}>
          <label>
            Username
            <input
              autoComplete="username"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              required
            />
          </label>
          <label>
            Password
            <input
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              required
            />
          </label>
          <button type="submit">Continue</button>
        </form>
      ) : flow.state.next_step ? (
        <FlowSteps
          flowToken={flow.token}
          state={flow.state}
          onState={(state) => setFlow({ token: flow.token, state })}
        />
      ) : (
        <form onSubmit={(event) => void complete(event)}>
          <label>
            Authenticator code
            <input
              inputMode="numeric"
              autoComplete="one-time-code"
              pattern="[0-9]{6}"
              value={code}
              onChange={(event) => setCode(event.target.value)}
              required
            />
          </label>
          <button type="submit">Sign in</button>
        </form>
      )}
      <ErrorNote error={error} />
      <p className="small">
        <a href="/recovery">Forgot your password or username, or lost a factor?</a>
      </p>
    </main>
  );
}

// ---- account setup (bootstrap and invitation) --------------------------------------------------
function AccountSetup({ start, complete, title, tokenLabel }: {
  start: string;
  complete: string;
  title: string;
  tokenLabel: string;
}) {
  const [token, setToken] = useState("");
  const [flow, setFlow] = useState<{ token: string; state: FlowState } | null>(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [done, setDone] = useState<{ staff_id: string; status: string } | null>(null);
  const [error, setError] = useState<unknown>(null);
  const field = start.includes("bootstrap") ? "bootstrap_token" : "invitation_token";

  async function begin(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      const state = await post<FlowState>(start, { [field]: token });
      setToken("");
      setFlow({ token: state.flow_token ?? "", state });
    } catch (reason) {
      setError(reason);
    }
  }

  async function finish(event: FormEvent) {
    event.preventDefault();
    if (!flow) return;
    setError(null);
    try {
      setDone(
        await post<{ staff_id: string; status: string }>(complete, {
          flow_token: flow.token,
          username,
          password,
          totp_code: code,
        }),
      );
    } catch (reason) {
      setError(reason);
    }
  }

  return (
    <main className="auth">
      <h1>{title}</h1>
      {done ? (
        <p>
          Account {done.staff_id} created ({done.status}).{" "}
          {done.status === "PENDING_APPROVAL"
            ? "Tell the Super Admin this staff ID so they can approve it."
            : "You can sign in now."}
        </p>
      ) : !flow ? (
        <form onSubmit={(event) => void begin(event)}>
          <label>
            {tokenLabel}
            <input value={token} onChange={(event) => setToken(event.target.value)} required />
          </label>
          <button type="submit">Start</button>
        </form>
      ) : flow.state.next_step ? (
        <FlowSteps
          flowToken={flow.token}
          state={flow.state}
          onState={(state) => setFlow({ token: flow.token, state })}
        />
      ) : (
        <form onSubmit={(event) => void finish(event)}>
          <label>
            Username
            <input value={username} onChange={(event) => setUsername(event.target.value)} required />
          </label>
          <label>
            Password (at least 12 characters)
            <input
              type="password"
              autoComplete="new-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              required
            />
          </label>
          <label>
            Authenticator code
            <input
              inputMode="numeric"
              pattern="[0-9]{6}"
              value={code}
              onChange={(event) => setCode(event.target.value)}
              required
            />
          </label>
          <button type="submit">Create account</button>
        </form>
      )}
      <ErrorNote error={error} />
    </main>
  );
}

export function BootstrapPage() {
  return (
    <AccountSetup
      start="/v1/admin/bootstrap"
      complete="/v1/admin/bootstrap/complete"
      title="First-run Super Admin setup"
      tokenLabel="One-time bootstrap token"
    />
  );
}

export function InvitationPage() {
  return (
    <AccountSetup
      start="/v1/admin/invitations/accept"
      complete="/v1/admin/invitations/accept/complete"
      title="Accept your staff invitation"
      tokenLabel="Invitation token"
    />
  );
}

// ---- recovery (D-082 item 3) -------------------------------------------------------------------
const OPERATIONS: Record<string, string> = {
  RESET_PASSWORD: "Forgot password",
  RECOVER_USERNAME: "Forgot username",
  RESET_AUTHENTICATOR: "Lost authenticator",
  CHANGE_PHONE: "Change phone",
  CHANGE_PRIMARY_GMAIL: "Change primary Gmail",
  CHANGE_SECONDARY_GMAIL: "Change secondary Gmail",
};
/** D-120: a forgotten password or username has two ways, each ending with the authenticator. */
const METHODS: Record<string, string> = {
  PHONE: "Phone number and authenticator code",
  GMAIL: "Gmail and authenticator code",
};
const METHOD_OPERATIONS = new Set(["RESET_PASSWORD", "RECOVER_USERNAME"]);

export function RecoveryPage() {
  const [operation, setOperation] = useState("RESET_PASSWORD");
  const [method, setMethod] = useState("PHONE");
  const hasMethods = METHOD_OPERATIONS.has(operation);
  const [flow, setFlow] = useState<{ token: string; state: FlowState } | null>(null);
  const [newPassword, setNewPassword] = useState("");
  const [code, setCode] = useState("");
  const [requested, setRequested] = useState<Record<string, string> | null>(null);
  const [completion, setCompletion] = useState({ id: "", token: "" });
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<unknown>(null);

  async function begin(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      const state = await post<FlowState>("/v1/admin/recovery", {
        operation,
        method: hasMethods ? method : undefined,
      });
      setFlow({ token: state.flow_token ?? "", state });
    } catch (reason) {
      setError(reason);
    }
  }

  async function request(event: FormEvent) {
    event.preventDefault();
    if (!flow) return;
    setError(null);
    try {
      setRequested(
        await post<Record<string, string>>("/v1/admin/recovery/request", {
          flow_token: flow.token,
          new_password: operation === "RESET_PASSWORD" ? newPassword : undefined,
          totp_code: operation === "RESET_AUTHENTICATOR" ? code : undefined,
        }),
      );
      setNewPassword("");
    } catch (reason) {
      setError(reason);
    }
  }

  async function complete(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      setResult(
        await post<Record<string, unknown>>(`/v1/admin/recovery/${encodeURIComponent(completion.id)}/complete`, {
          completion_token: completion.token,
        }),
      );
    } catch (reason) {
      setError(reason);
    }
  }

  return (
    <main className="auth">
      <h1>Super Admin recovery</h1>
      <p>
        For your security, every recovery takes effect 24 hours after you request it, every
        channel is alerted, and every signed-in session is then signed out.
      </p>
      {!flow ? (
        <form onSubmit={(event) => void begin(event)}>
          <label>
            What do you need?
            <select value={operation} onChange={(event) => setOperation(event.target.value)}>
              {Object.entries(OPERATIONS).map(([op, label]) => (
                <option key={op} value={op}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          {hasMethods ? (
            <fieldset>
              <legend>How do you want to verify?</legend>
              {Object.entries(METHODS).map(([value, label]) => (
                <label key={value}>
                  <input
                    type="radio"
                    name="method"
                    value={value}
                    checked={method === value}
                    onChange={() => setMethod(value)}
                  />{" "}
                  {label}
                </label>
              ))}
            </fieldset>
          ) : (
            <p className="small">You need your registered phone number and both trusted Gmail accounts.</p>
          )}
          <button type="submit">Continue</button>
        </form>
      ) : flow.state.next_step ? (
        <FlowSteps
          flowToken={flow.token}
          state={flow.state}
          onState={(state) => setFlow({ token: flow.token, state })}
        />
      ) : requested ? (
        <div>
          <p>
            Recovery {requested.recovery_id} takes effect at {requested.effective_at}. Keep this
            completion token; it is shown once:
          </p>
          <p>
            <code>{requested.completion_token}</code>
          </p>
        </div>
      ) : (
        <form onSubmit={(event) => void request(event)}>
          {operation === "RESET_PASSWORD" ? (
            <label>
              New password
              <input
                type="password"
                autoComplete="new-password"
                value={newPassword}
                onChange={(event) => setNewPassword(event.target.value)}
                required
              />
            </label>
          ) : null}
          {operation === "RESET_AUTHENTICATOR" ? (
            <label>
              Code from the new authenticator
              <input value={code} onChange={(event) => setCode(event.target.value)} required />
            </label>
          ) : null}
          <button type="submit">Request (effective in 24 hours)</button>
        </form>
      )}
      <form onSubmit={(event) => void complete(event)}>
        <h2>Complete a recovery after the wait</h2>
        <label>
          Recovery ID
          <input
            value={completion.id}
            onChange={(event) => setCompletion({ ...completion, id: event.target.value })}
            required
          />
        </label>
        <label>
          Completion token
          <input
            value={completion.token}
            onChange={(event) => setCompletion({ ...completion, token: event.target.value })}
            required
          />
        </label>
        <button type="submit">Complete</button>
      </form>
      {result ? (
        <p>
          Completed {String(result.operation)}.{" "}
          {result.username ? `Your username is ${String(result.username)}.` : ""} Every session
          was signed out.
        </p>
      ) : null}
      <ErrorNote error={error} />
    </main>
  );
}
