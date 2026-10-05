/**
 * The admin web's only way to reach admin-api (D-013; SECURITY_MODEL §10).
 *
 * - Same origin only, with the HttpOnly session cookie (`credentials: "same-origin"`); the
 *   session token is never readable from JavaScript.
 * - Every state-changing request carries the session's CSRF token in `X-CSRF-Token`.
 * - Money, entitlement and evidence actions carry a fresh `Idempotency-Key` (§57); a retry after
 *   step-up reuses the same key, so an action never runs twice.
 * - `STAFF_STEP_UP_REQUIRED` opens the step-up dialog and retries once after a successful
 *   step-up; `401` ends the local session (idle timeout, 8-hour limit, revocation).
 * - Responses are the server's envelope `{success, data|error, request_id}`; error messages are
 *   the server's fixed, safe texts.
 */

export type Method = "GET" | "POST" | "PATCH";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | undefined;

  constructor(status: number, code: string, message: string, requestId?: string) {
    super(message);
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

interface Envelope<T> {
  success: boolean;
  data?: T;
  error?: { code: string; message: string };
  request_id?: string;
}

export interface RequestOptions {
  /** Send a fresh Idempotency-Key (money, entitlement and evidence actions, §57). */
  idempotent?: boolean;
}

type StepUpHandler = () => Promise<boolean>;
type ExpiredHandler = () => void;

let csrfToken: string | null = null;
let stepUpHandler: StepUpHandler | null = null;
let expiredHandler: ExpiredHandler | null = null;

export function setCsrfToken(token: string | null): void {
  csrfToken = token;
}

export function onStepUpRequired(handler: StepUpHandler | null): void {
  stepUpHandler = handler;
}

export function onSessionExpired(handler: ExpiredHandler | null): void {
  expiredHandler = handler;
}

function newKey(): string {
  return crypto.randomUUID();
}

async function send<T>(
  method: Method,
  path: string,
  body: unknown,
  idempotencyKey: string | null,
): Promise<T> {
  if (!path.startsWith("/v1/admin/")) {
    throw new ApiError(0, "CLIENT_ERROR", "Only the admin API can be called.");
  }
  const headers: Record<string, string> = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET" && csrfToken) headers["X-CSRF-Token"] = csrfToken;
  if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
  const response = await fetch(path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: "same-origin",
    cache: "no-store",
    redirect: "error",
  });
  let envelope: Envelope<T> | null;
  try {
    envelope = (await response.json()) as Envelope<T>;
  } catch {
    envelope = null;
  }
  if (response.ok && envelope?.success) {
    return envelope.data as T;
  }
  const code = envelope?.error?.code ?? "UNEXPECTED";
  const message = envelope?.error?.message ?? "The request failed. Please try again.";
  throw new ApiError(response.status, code, message, envelope?.request_id);
}

export async function api<T>(
  method: Method,
  path: string,
  body?: unknown,
  options: RequestOptions = {},
): Promise<T> {
  const key = options.idempotent ? newKey() : null;
  try {
    return await send<T>(method, path, body, key);
  } catch (error) {
    if (!(error instanceof ApiError)) throw error;
    if (error.status === 401 && !path.startsWith("/v1/admin/auth/") && expiredHandler) {
      expiredHandler();
    }
    if (error.code === "STAFF_STEP_UP_REQUIRED" && stepUpHandler) {
      const ok = await stepUpHandler();
      if (ok) return await send<T>(method, path, body, key);
    }
    throw error;
  }
}

export const get = <T>(path: string): Promise<T> => api<T>("GET", path);
export const post = <T>(path: string, body: unknown = {}, options?: RequestOptions): Promise<T> =>
  api<T>("POST", path, body, options);
export const patch = <T>(path: string, body: unknown): Promise<T> => api<T>("PATCH", path, body);

/** Query strings from optional filters (values are encoded, empty ones dropped). */
export function query(params: Record<string, string | number | boolean | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [name, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") search.set(name, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}
