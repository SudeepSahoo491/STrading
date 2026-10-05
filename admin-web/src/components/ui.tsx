/**
 * Shared admin web building blocks. Every value is rendered as text by React (escaped): user
 * content such as ticket messages, product titles and reasons can never inject markup (XSS,
 * §49). There is no raw-HTML rendering anywhere in the admin web (enforced by lint and tests).
 */

import { type FormEvent, type ReactNode, useCallback, useEffect, useState } from "react";
import { Link, Navigate, NavLink, useLocation } from "react-router";

import { ApiError, get, onStepUpRequired, post, type RequestOptions } from "../api/client";
import type { Money, Page, Row } from "../api/types";
import { useSession } from "../auth/session";

// ---- formatting --------------------------------------------------------------------------------
export function isMoney(value: unknown): value is Money {
  return typeof value === "object" && value !== null && "amount_paise" in value && "display" in value;
}

export function text(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (isMoney(value)) return value.display;
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  const message =
    error instanceof ApiError
      ? `${error.message} (${error.code})`
      : "Something went wrong. Please try again.";
  return (
    <p role="alert" className="error">
      {message}
    </p>
  );
}

// ---- data loading ------------------------------------------------------------------------------
export function useLoad<T>(path: string | null): {
  data: T | null;
  error: unknown;
  reload: () => void;
} {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!path) return;
    let live = true;
    get<T>(path)
      .then((value) => {
        if (!live) return;
        setData(value);
        setError(null);
      })
      .catch((reason: unknown) => live && setError(reason));
    return () => {
      live = false;
    };
  }, [path, tick]);
  return { data, error, reload: () => setTick((n) => n + 1) };
}

// ---- tables ------------------------------------------------------------------------------------
export interface Column {
  key: string;
  label: string;
  link?: (row: Row) => string;
}

export function DataTable({ rows, columns }: { rows: Row[]; columns: Column[] }) {
  if (rows.length === 0) return <p className="empty">Nothing here.</p>;
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.key} scope="col">
                {column.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={String(row[columns[0]?.key ?? ""] ?? index)}>
              {columns.map((column) => (
                <td key={column.key}>
                  {column.link ? (
                    <Link to={column.link(row)}>{text(row[column.key])}</Link>
                  ) : (
                    text(row[column.key])
                  )}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function PagedTable({
  path,
  columns,
  title,
  filters,
}: {
  path: string;
  columns: Column[];
  title?: string;
  filters?: ReactNode;
}) {
  const [rows, setRows] = useState<Row[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const load = useCallback(
    (after: string | null) => {
      const join = path.includes("?") ? "&" : "?";
      const url = after ? `${path}${join}cursor=${encodeURIComponent(after)}` : path;
      return get<Page<Row>>(url)
        .then((page) => {
          setRows((current) => (after ? [...current, ...page.items] : page.items));
          setCursor(page.next_cursor);
          setError(null);
        })
        .catch((reason: unknown) => setError(reason));
    },
    [path],
  );
  useEffect(() => {
    let live = true;
    get<Page<Row>>(path)
      .then((page) => {
        if (!live) return;
        setRows(page.items);
        setCursor(page.next_cursor);
        setError(null);
      })
      .catch((reason: unknown) => live && setError(reason));
    return () => {
      live = false;
    };
  }, [path]);
  return (
    <section>
      {title ? <h2>{title}</h2> : null}
      {filters}
      <ErrorNote error={error} />
      <DataTable rows={rows} columns={columns} />
      {cursor ? (
        <button type="button" onClick={() => void load(cursor)}>
          Load more
        </button>
      ) : null}
    </section>
  );
}

// ---- actions -----------------------------------------------------------------------------------
export interface Field {
  name: string;
  label: string;
  type?: "text" | "number" | "checkbox" | "textarea" | "datetime-local" | "select";
  options?: string[];
  required?: boolean;
}

export function ActionForm({
  label,
  path,
  fields,
  options,
  onDone,
  confirm,
}: {
  label: string;
  path: string;
  fields: Field[];
  options?: RequestOptions;
  onDone?: (result: unknown) => void;
  confirm?: string;
}) {
  const [values, setValues] = useState<Record<string, string | boolean>>({});
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (confirm && !window.confirm(confirm)) return;
    setBusy(true);
    setError(null);
    const body: Record<string, unknown> = {};
    for (const field of fields) {
      const raw = values[field.name];
      if (field.type === "checkbox") body[field.name] = Boolean(raw);
      else if (raw === undefined || raw === "") continue;
      else if (field.type === "number") body[field.name] = Number(raw);
      else if (field.type === "datetime-local") body[field.name] = new Date(String(raw)).toISOString();
      else body[field.name] = raw;
    }
    try {
      const result = await post(path, body, options);
      setValues({});
      onDone?.(result);
    } catch (reason) {
      setError(reason);
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="action" onSubmit={(event) => void submit(event)}>
      <fieldset disabled={busy}>
        <legend>{label}</legend>
        {fields.map((field) => (
          <label key={field.name}>
            {field.label}
            {field.type === "textarea" ? (
              <textarea
                required={field.required ?? false}
                value={String(values[field.name] ?? "")}
                onChange={(event) => setValues({ ...values, [field.name]: event.target.value })}
              />
            ) : field.type === "select" ? (
              <select
                required={field.required ?? false}
                value={String(values[field.name] ?? "")}
                onChange={(event) => setValues({ ...values, [field.name]: event.target.value })}
              >
                <option value="">Choose…</option>
                {(field.options ?? []).map((option) => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
            ) : (
              <input
                type={field.type ?? "text"}
                required={field.type !== "checkbox" && (field.required ?? false)}
                checked={field.type === "checkbox" ? Boolean(values[field.name]) : undefined}
                value={field.type === "checkbox" ? undefined : String(values[field.name] ?? "")}
                onChange={(event) =>
                  setValues({
                    ...values,
                    [field.name]:
                      field.type === "checkbox" ? event.target.checked : event.target.value,
                  })
                }
              />
            )}
          </label>
        ))}
        <button type="submit">{label}</button>
      </fieldset>
      <ErrorNote error={error} />
    </form>
  );
}

export const REASON: Field = { name: "reason", label: "Reason", type: "textarea", required: true };

// ---- step-up (§48, D-083 item 3) ---------------------------------------------------------------
export function StepUpDialog() {
  const [pending, setPending] = useState<((ok: boolean) => void) | null>(null);
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState<unknown>(null);
  const { refresh } = useSession();

  useEffect(() => {
    onStepUpRequired(
      () =>
        new Promise<boolean>((resolve) => {
          setPending(() => resolve);
        }),
    );
    return () => onStepUpRequired(null);
  }, []);

  if (!pending) return null;
  async function confirm(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      await post("/v1/admin/auth/step-up", { password, totp_code: code });
      setPassword("");
      setCode("");
      await refresh();
      pending?.(true);
      setPending(null);
    } catch (reason) {
      setError(reason);
    }
  }
  return (
    <div className="dialog" role="dialog" aria-modal="true" aria-labelledby="step-up-title">
      <form onSubmit={(event) => void confirm(event)}>
        <h2 id="step-up-title">Confirm it is you</h2>
        <p>This action needs your password and a fresh authenticator code.</p>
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
        <ErrorNote error={error} />
        <button type="submit">Confirm</button>
        <button
          type="button"
          onClick={() => {
            pending(false);
            setPending(null);
          }}
        >
          Cancel
        </button>
      </form>
    </div>
  );
}

// ---- routing guards ----------------------------------------------------------------------------
export function RequireSession({ children }: { children: ReactNode }) {
  const { session, loading } = useSession();
  const location = useLocation();
  if (loading) return <p>Loading…</p>;
  if (!session) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  return <>{children}</>;
}

export function RequireCapability({
  capability,
  children,
}: {
  capability: string;
  children: ReactNode;
}) {
  const { can } = useSession();
  if (!can(capability)) {
    return (
      <p role="alert" className="error">
        You do not have permission to open this page.
      </p>
    );
  }
  return <>{children}</>;
}

// ---- layout ------------------------------------------------------------------------------------
export const NAV: { to: string; label: string; capability: string }[] = [
  { to: "/", label: "Dashboard", capability: "dashboard.read" },
  { to: "/verification", label: "Payment reviews", capability: "payments.read" },
  { to: "/orders", label: "Orders", capability: "orders.read" },
  { to: "/refunds", label: "Refunds & disputes", capability: "refunds.read" },
  { to: "/moderation", label: "Moderation", capability: "products.read" },
  { to: "/reports", label: "Reports", capability: "reports.manage" },
  { to: "/reviews", label: "Reviews", capability: "reviews.manage" },
  { to: "/fraud", label: "Fraud", capability: "fraud.read" },
  { to: "/behaviour", label: "Behaviour", capability: "behaviour.read" },
  { to: "/referrals", label: "Referral accountability", capability: "referrals.read" },
  { to: "/support", label: "Customer Care", capability: "support.read" },
  { to: "/messages", label: "Message Box", capability: "notifications.manage" },
  { to: "/users", label: "Users", capability: "users.read" },
  { to: "/capacity", label: "Balance & capacity", capability: "adjustments.read" },
  { to: "/rewards", label: "Reward configuration", capability: "rewards.read" },
  { to: "/staff", label: "Staff", capability: "staff.read" },
  { to: "/audit", label: "Audit log", capability: "audit.read" },
  { to: "/config", label: "Configuration", capability: "config.read" },
  { to: "/health", label: "System health", capability: "system.read" },
];

export function Layout({ children }: { children: ReactNode }) {
  const { session, can, logout } = useSession();
  return (
    <div className="shell">
      <header>
        <strong>STrading Admin</strong>
        <span className="who">
          {session?.staff.username} · {session?.staff.role}
        </span>
        <NavLink to="/account">Account</NavLink>
        <button type="button" onClick={() => void logout()}>
          Sign out
        </button>
      </header>
      {session && session.pending_recoveries.length > 0 ? (
        <p role="alert" className="warning">
          A recovery request is pending for this account. If you did not start it, cancel it on
          the Account page.
        </p>
      ) : null}
      <nav aria-label="Admin sections">
        {NAV.filter((item) => can(item.capability)).map((item) => (
          <NavLink key={item.to} to={item.to} end={item.to === "/"}>
            {item.label}
          </NavLink>
        ))}
      </nav>
      <main>{children}</main>
      <StepUpDialog />
    </div>
  );
}

/** A simple text filter bound to a query parameter. */
export function useFilter(initial = ""): [string, (value: string) => void] {
  return useState(initial);
}
