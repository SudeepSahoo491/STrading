import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import { routes } from "../src/App";
import { toE164 } from "../src/auth/firebase";
import { SessionProvider } from "../src/auth/session";
import { fail, mockApi, ok } from "./helpers";

const CONFIG = {
  firebase: { project_id: "demo-strading", api_key: "demo-key", auth_domain: "demo.firebaseapp.com", emulator_url: null },
  idle_timeout_seconds: 900,
  absolute_lifetime_seconds: 43200,
  step_up_seconds: 300,
};

describe("phone numbers (A-001: India only)", () => {
  it("adds +91 to a bare 10-digit mobile number and leaves E.164 alone", () => {
    expect(toE164("9093843043")).toBe("+919093843043");
    expect(toE164("90938 43043")).toBe("+919093843043");
    expect(toE164("09093843043")).toBe("+919093843043");
    expect(toE164("+919093843043")).toBe("+919093843043");
    expect(toE164("12345")).toBe("12345"); // not a mobile number: Firebase refuses it
  });
});

describe("first-run setup keeps the authenticator setup key on screen", () => {
  it("shows the key until the owner confirms it, then asks for the final details", async () => {
    mockApi((call) => {
      if (call.url.endsWith("/v1/admin/auth/session")) return fail(401, "UNAUTHENTICATED");
      if (call.url.endsWith("/v1/admin/auth/config")) return ok(CONFIG);
      if (call.url.endsWith("/v1/admin/bootstrap")) {
        return ok({
          flow_token: "flow-1",
          next_step: "TOTP_ENROLMENT",
          completed_steps: ["PHONE", "GOOGLE_PRIMARY", "GOOGLE_SECONDARY"],
          expires_at: "2026-11-18T00:00:00Z",
        });
      }
      if (call.url.endsWith("/v1/admin/auth/flow/authenticator")) {
        return ok({ otpauth_uri: "otpauth://totp/STrading:owner?secret=JBSWY3DPEHPK3PXP", secret: "JBSWY3DPEHPK3PXP" });
      }
      return fail(404, "NOT_FOUND");
    });
    const router = createMemoryRouter(routes, { initialEntries: ["/bootstrap"] });
    render(
      <SessionProvider>
        <RouterProvider router={router} />
      </SessionProvider>,
    );
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("One-time bootstrap token"), "token-1");
    await user.click(screen.getByRole("button", { name: "Start" }));
    await user.click(await screen.findByRole("button", { name: "Create authenticator secret" }));

    expect(await screen.findByText("JBSWY3DPEHPK3PXP")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create account" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create authenticator secret" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "I've added it to my authenticator" }));
    expect(await screen.findByRole("button", { name: "Create account" })).toBeInTheDocument();
  });
});
