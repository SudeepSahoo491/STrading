import { describe, expect, it, vi } from "vitest";

import {
  ApiError,
  api,
  onSessionExpired,
  onStepUpRequired,
  post,
  setCsrfToken,
} from "../src/api/client";
import { fail, mockApi, ok } from "./helpers";

describe("the admin API client", () => {
  it("sends the CSRF token on writes only, and the cookie same-origin", async () => {
    setCsrfToken("csrf-1");
    const calls = mockApi(() => ok({ done: true }));
    await api("GET", "/v1/admin/users");
    await post("/v1/admin/auth/logout");
    expect(calls[0]?.headers["X-CSRF-Token"]).toBeUndefined();
    expect(calls[1]?.headers["X-CSRF-Token"]).toBe("csrf-1");
    expect(calls.every((call) => call.credentials === "same-origin")).toBe(true);
  });

  it("adds a fresh Idempotency-Key to money actions only", async () => {
    const calls = mockApi(() => ok({}));
    await post("/v1/admin/adjustments", { amount_paise: 1 }, { idempotent: true });
    await post("/v1/admin/adjustments", { amount_paise: 1 }, { idempotent: true });
    await post("/v1/admin/support/tickets/TKT-AAAAAAAAAAAA/messages", { body: "x" });
    const keys = calls.map((call) => call.headers["Idempotency-Key"]);
    expect(keys[0]).toMatch(/^[0-9a-f-]{36}$/);
    expect(keys[1]).not.toBe(keys[0]);
    expect(keys[2]).toBeUndefined();
  });

  it("refuses to call anything but the admin API", async () => {
    mockApi(() => ok({}));
    await expect(api("GET", "https://evil.example/v1/admin/users")).rejects.toBeInstanceOf(ApiError);
    await expect(api("GET", "/v1/orders")).rejects.toBeInstanceOf(ApiError);
  });

  it("retries once after step-up, with the same idempotency key", async () => {
    let first = true;
    const calls = mockApi(() => {
      if (first) {
        first = false;
        return fail(403, "STAFF_STEP_UP_REQUIRED");
      }
      return ok({ done: true });
    });
    const handler = vi.fn(async () => true);
    onStepUpRequired(handler);
    await post("/v1/admin/private-overrides", { amount_paise: 1 }, { idempotent: true });
    onStepUpRequired(null);
    expect(handler).toHaveBeenCalledOnce();
    expect(calls).toHaveLength(2);
    expect(calls[1]?.headers["Idempotency-Key"]).toBe(calls[0]?.headers["Idempotency-Key"]);
  });

  it("does not retry when step-up is cancelled", async () => {
    const calls = mockApi(() => fail(403, "STAFF_STEP_UP_REQUIRED"));
    onStepUpRequired(async () => false);
    await expect(post("/v1/admin/adjustments", {}, { idempotent: true })).rejects.toMatchObject({
      code: "STAFF_STEP_UP_REQUIRED",
    });
    onStepUpRequired(null);
    expect(calls).toHaveLength(1);
  });

  it("ends the local session on 401 (idle timeout, 8-hour limit, revocation)", async () => {
    mockApi(() => fail(401, "SESSION_REVOKED"));
    const expired = vi.fn();
    onSessionExpired(expired);
    await expect(api("GET", "/v1/admin/users")).rejects.toMatchObject({ code: "SESSION_REVOKED" });
    onSessionExpired(null);
    expect(expired).toHaveBeenCalledOnce();
  });

  it("surfaces only the server's safe error text", async () => {
    mockApi(() => fail(409, "CONFLICT_STATE", "The request conflicts with the current state."));
    await expect(post("/v1/admin/freezes", {})).rejects.toMatchObject({
      status: 409,
      message: "The request conflicts with the current state.",
    });
  });
});
