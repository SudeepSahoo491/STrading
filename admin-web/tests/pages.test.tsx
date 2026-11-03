import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import { routes } from "../src/App";
import { SessionProvider } from "../src/auth/session";
import { fail, mockApi, ok, SESSION } from "./helpers";

function renderAt(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const view = render(
    <SessionProvider>
      <RouterProvider router={router} />
    </SessionProvider>,
  );
  return { router, container: view.container };
}

describe("protected pages", () => {
  it("send a signed-out visitor to the sign-in page", async () => {
    mockApi(() => fail(401, "UNAUTHENTICATED"));
    const { router } = renderAt("/users");
    await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
    expect(
      await screen.findByRole("heading", { name: "STrading Admin sign-in" }),
    ).toBeInTheDocument();
  });

  it("refuse a page whose capability the staff member lacks", async () => {
    mockApi((call) =>
      call.url.endsWith("/auth/session")
        ? ok({ ...SESSION, staff: { ...SESSION.staff, role: "ADMIN" }, capabilities: [] })
        : ok({ items: [], next_cursor: null }),
    );
    renderAt("/staff");
    expect(await screen.findByRole("alert")).toHaveTextContent("do not have permission");
  });

  it("show only the sections the session allows", async () => {
    mockApi((call) =>
      call.url.endsWith("/auth/session") ? ok(SESSION) : ok({ items: [], next_cursor: null }),
    );
    renderAt("/users");
    const nav = await screen.findByRole("navigation", { name: "Admin sections" });
    expect(nav).toHaveTextContent("Users");
    expect(nav).not.toHaveTextContent("Audit log");
  });
});

describe("every operation the API offers has a tool", () => {
  it("shows the false UTR incidents and penalty actions", async () => {
    mockApi((call) =>
      call.url.endsWith("/auth/session") ? ok(SESSION) : ok({ items: [], next_cursor: null }),
    );
    renderAt("/penalties");
    expect(await screen.findByRole("heading", { name: "False UTR & penalties" })).toBeVisible();
    expect(await screen.findByRole("button", { name: "Set the exact penalty" })).toBeVisible();
  });
});

describe("user content is rendered as text (XSS, §49)", () => {
  it("never turns a ticket message into markup", async () => {
    const attack = "<img src=x onerror=\"alert(1)\"><script>alert(2)</script>";
    mockApi((call) => {
      if (call.url.endsWith("/auth/session")) return ok(SESSION);
      return ok({
        ticket_id: "TKT-AAAAAAAAAAAA",
        user_id: "USR-AAAAAAAAAAAA",
        category: "ACCOUNT",
        subject: attack,
        priority: "NORMAL",
        status: "OPEN",
        source: "USER",
        last_message_at: null,
        created_at: "2026-10-05T00:00:00Z",
        messages: [
          {
            message_id: "MSG-AAAAAAAAAAAA",
            author_type: "USER",
            author_staff_id: null,
            revisions: [{ body: attack }],
            attachments: [],
          },
        ],
      });
    });
    const { container } = renderAt("/support/TKT-AAAAAAAAAAAA");
    await screen.findAllByText(attack, { exact: false });
    expect(container.querySelector("main script")).toBeNull();
    expect(container.querySelector("main img")).toBeNull();
  });
});

describe("step-up", () => {
  it("asks for password and code, then retries the action with the same key", async () => {
    let stepped = false;
    const calls = mockApi((call) => {
      if (call.url.endsWith("/auth/session")) return ok(SESSION);
      if (call.url.endsWith("/auth/step-up")) {
        stepped = true;
        return ok({ step_up_valid_until: "2026-10-05T10:05:00Z" });
      }
      if (call.url === "/v1/admin/private-overrides" && call.method === "POST") {
        return stepped
          ? ok({ override_id: "OVR-AAAAAAAAAAAA" })
          : fail(403, "STAFF_STEP_UP_REQUIRED");
      }
      return ok({ items: [], next_cursor: null, ok: true, rows_checked: 0 });
    });
    renderAt("/capacity");
    const user = userEvent.setup();
    const legend = await screen.findByText("Apply a private override", { selector: "legend" });
    const form = legend.closest("form") as HTMLFormElement;
    const inputs = form.querySelectorAll<HTMLElement>("input, textarea");
    await user.type(inputs[0] as HTMLElement, "USR-AAAAAAAAAAAA");
    await user.type(inputs[1] as HTMLElement, "99900");
    await user.type(inputs[2] as HTMLElement, "Selected account");
    globalThis.confirm = () => true;
    await user.click(form.querySelector("button[type=submit]") as HTMLElement);
    const dialog = await screen.findByRole("dialog");
    await user.type(dialog.querySelector("input[type=password]") as HTMLElement, "Correct-Horse-1");
    await user.type(dialog.querySelector("input[inputmode=numeric]") as HTMLElement, "123456");
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    const posts = () =>
      calls.filter((c) => c.url === "/v1/admin/private-overrides" && c.method === "POST");
    await waitFor(() => expect(posts()).toHaveLength(2));
    expect(posts()[1]?.headers["Idempotency-Key"]).toBe(posts()[0]?.headers["Idempotency-Key"]);
    expect(posts()[0]?.headers["X-CSRF-Token"]).toBe("csrf-token-value");
  });
});

describe("the capacity page keeps the two mechanisms apart (D-084)", () => {
  it("shows Normal Adjustments and Private Overrides as separate sections", async () => {
    mockApi((call) =>
      call.url.endsWith("/auth/session")
        ? ok(SESSION)
        : ok({ items: [], next_cursor: null, ok: true, rows_checked: 0 }),
    );
    renderAt("/capacity");
    expect(
      await screen.findByRole("heading", {
        name: "Normal Balance/Capacity Adjustments (Method 1)",
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Private Balance Overrides (Method 2)" }),
    ).toBeInTheDocument();
  });

  it("hides the private section without its capability", async () => {
    mockApi((call) =>
      call.url.endsWith("/auth/session")
        ? ok({ ...SESSION, capabilities: ["adjustments.read"] })
        : ok({ items: [], next_cursor: null }),
    );
    renderAt("/capacity");
    await screen.findByRole("heading", {
      name: "Normal Balance/Capacity Adjustments (Method 1)",
    });
    expect(screen.queryByText("Private Balance Overrides (Method 2)")).toBeNull();
  });
});
