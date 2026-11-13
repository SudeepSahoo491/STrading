import { vi } from "vitest";

export interface Call {
  url: string;
  method: string;
  headers: Record<string, string>;
  body: unknown;
  credentials: RequestCredentials | undefined;
}

/** Replace fetch with a scripted admin-api; returns the recorded calls. */
export function mockApi(
  handler: (call: Call) => { status?: number; body: unknown },
): Call[] {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const call: Call = {
      url: String(input),
      method: init?.method ?? "GET",
      headers: (init?.headers ?? {}) as Record<string, string>,
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
      credentials: init?.credentials,
    };
    calls.push(call);
    const { status = 200, body } = handler(call);
    return new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  });
  return calls;
}

export const ok = (data: unknown) => ({ body: { success: true, data, request_id: "REQ-1" } });
export const fail = (status: number, code: string, message = "Refused.") => ({
  status,
  body: { success: false, error: { code, message }, request_id: "REQ-1" },
});

export const SESSION = {
  staff: { staff_id: "STF-AAAAAAAAAAAA", username: "owner_admin", role: "SUPER_ADMIN" },
  capabilities: ["dashboard.read", "penalties.manage", "users.read", "support.read", "adjustments.read", "private_overrides.manage"],
  session_id: "ASN-AAAAAAAAAAAA",
  csrf_token: "csrf-token-value",
  absolute_expires_at: "2026-10-05T18:00:00Z",
  idle_timeout_seconds: 900,
  step_up_valid_until: null,
  pending_recoveries: [],
};
