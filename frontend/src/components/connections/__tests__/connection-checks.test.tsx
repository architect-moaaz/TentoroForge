/**
 * A connection's dialog, past its keys: Test answers in plain words with the fix; a system connected by signing in
 * offers "Sign in" once its client ID is saved; Provider setup lists the values to copy, and a tick is sent; an
 * action that changes something asks before it runs. The home card says Connected / Needs action / Failing.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

const calls: [string, string, any][] = [];
let setupItems: any[] = [];
let testResult: any = { ok: false, said: "HubSpot refused the access token.", fix: "Copy the private app's token again." };

vi.mock("@/lib/api", () => ({
  api: {
    get: async (path: string) => (path.endsWith("/setup") ? { items: setupItems } : { connectors: [], connections: [], canChange: true }),
    post: async (path: string, body?: any) => {
      calls.push(["POST", path, body]);
      if (path.includes("/test/")) return { ...conn(), result: testResult };
      if (path.includes("/sign-in/")) return { url: "https://login.salesforce.com/authorize?x=1" };
      if (path.includes("/try")) return { ok: true, status: 201, outputs: { contact_id: "901" }, said: "", fix: "" };
      if (path.endsWith("/setup/register")) {
        return { items: setupItems.map((i) => ({ ...i, values: i.values.map((v: any) => ({ ...v, done: true })), done: true })),
                 resumed: [], answers: [{ item: setupItems[0].label, side: "live", ok: true, said: "Added 1 address at Microsoft.", fix: "" }] };
      }
      return {};
    },
    put: async (path: string, body?: any) => {
      calls.push(["PUT", path, body]);
      return { items: setupItems.map((i) => ({ ...i, values: i.values.map((v: any) => (v.key === body.key ? { ...v, done: true, ticked: true } : v)) })), resumed: [] };
    },
    patch: async () => ({}), delete: async () => ({}),
  },
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { ProviderSetup, SideTest, TryAction } from "../ConnectionChecks";

const HUBSPOT = {
  id: "hubspot", name: "HubSpot", group: "Business systems", does: "Adds and finds contacts.", serves: "system", tags: [],
  fields: [{ name: "access_token", label: "Private app access token", secret: true, required: true, help: "", helpUrl: null, options: [] }],
  actions: [
    { id: "create_contact", name: "Add a contact", does: "Adds a contact to HubSpot.", writes: true, outputs: ["contact_id"],
      inputs: [{ name: "email", label: "Email", type: "email", required: true, help: "", options: [] }] },
  ],
};

function conn(over: any = {}) {
  return {
    id: "c1", connector: "hubspot", connectorName: "HubSpot", group: "Business systems", serves: "system", label: "HubSpot",
    shared: false, broughtOver: false, inUse: 1, updatedAt: "2026-12-20T10:00:00Z",
    sides: { test: { set: true, fields: {}, check: null }, live: { set: false, fields: {}, check: null } },
    status: { state: "needs_action", reasons: ["Not tested on Test yet."] },
    ...over,
  };
}

let root: Root;
let host: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 10; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const render = async (el: React.ReactElement) => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  await act(async () => root.render(<QueryClientProvider client={qc}>{el}</QueryClientProvider>));
  await flush();
};
const button = (text: string) => [...host.querySelectorAll("button")].find((b) => b.textContent?.includes(text)) as HTMLButtonElement;

beforeEach(() => {
  calls.length = 0;
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); });

describe("a connection's checks", () => {
  it("tests one side and says what happened and the fix", async () => {
    await render(<SideTest orgId="o1" connection={conn() as any} connector={HUBSPOT as any} side="test" canChange />);
    await act(async () => button("Test").click());
    await flush();
    expect(calls.some(([m, p]) => m === "POST" && p === "/api/orgs/o1/connections/c1/test/test")).toBe(true);
    const said = host.querySelector("[data-check-result='false']")!;
    expect(said.textContent).toContain("HubSpot refused the access token.");
    expect(said.textContent).toContain("To fix it: Copy the private app's token again.");
  });

  it("offers Sign in only once the client ID is saved", async () => {
    const sf = { ...HUBSPOT, id: "salesforce", name: "Salesforce", signIn: true };
    await render(<SideTest orgId="o1" connection={conn({ sides: { test: { set: false, check: null }, live: { set: false, check: null } } }) as any}
                           connector={sf as any} side="test" canChange />);
    expect(button("Sign in to Salesforce").disabled).toBe(true);
    const open = vi.spyOn(window, "open").mockReturnValue({} as Window);
    await render(<SideTest orgId="o1" connection={conn({ sides: { test: { set: true, check: null }, live: { set: false, check: null } } }) as any}
                           connector={sf as any} side="test" canChange />);
    await act(async () => button("Sign in to Salesforce").click());
    await flush();
    expect(open).toHaveBeenCalledWith("https://login.salesforce.com/authorize?x=1", "forge-connection-signin", expect.any(String));
  });

  it("lists what to set at the provider with values to copy, and sends a tick", async () => {
    setupItems = [{
      id: "redirects", kind: "callback", label: "The apps' sign-in return addresses", how: "Add each address.", helpUrl: null,
      checkable: true, done: false,
      values: [{ key: "redirects|live|https://app.clinic.test/api/auth/callback/google", side: "live", app: "Clinic",
                 value: "https://app.clinic.test/api/auth/callback/google", done: false, ticked: false,
                 check: { ok: false, said: "Google does not know it yet.", at: "" } }],
    }];
    await render(<ProviderSetup orgId="o1" connection={conn() as any} canChange />);
    expect(host.textContent).toContain("1 thing to set at the provider.");
    expect(host.textContent).toContain("https://app.clinic.test/api/auth/callback/google");
    expect(host.textContent).toContain("Google does not know it yet.");
    const box = host.querySelector("input[type=checkbox]") as HTMLInputElement;
    await act(async () => box.click());
    await flush();
    expect(calls).toContainEqual(["PUT", "/api/orgs/o1/connections/c1/setup",
      { key: "redirects|live|https://app.clinic.test/api/auth/callback/google", done: true }]);
    expect(host.textContent).toContain("Everything is set at the provider.");
  });

  it("asks before an action that changes something runs, then shows what a step gets", async () => {
    await render(<TryAction orgId="o1" connection={conn() as any} connector={HUBSPOT as any} side="test" />);
    expect(button("Run it…")).toBeTruthy();
    expect(calls.length).toBe(0);
    await act(async () => button("Run it…").click());
    expect(host.textContent).toContain("This changes something in HubSpot (Test). Run it?");
    await act(async () => button("Run").click());
    await flush();
    expect(calls.some(([, p]) => p === "/api/orgs/o1/connections/c1/actions/create_contact/try")).toBe(true);
    expect(host.querySelector("[data-try-result='ok']")!.textContent).toContain("contact_id: 901");
  });

  it("adds the addresses at Microsoft when asked, and says what happened", async () => {
    setupItems = [{
      id: "redirects", kind: "callback", label: "The apps' sign-in return addresses", how: "", helpUrl: null, checkable: true,
      registers: "microsoft_graph", registerLabel: "Add them for me at Microsoft", done: false,
      values: [{ key: "redirects|live|https://app.clinic.test/api/auth/callback/microsoft", side: "live", app: "Clinic",
                 value: "https://app.clinic.test/api/auth/callback/microsoft", done: false, ticked: false, check: null }],
    }];
    await render(<ProviderSetup orgId="o1" connection={conn() as any} canChange />);
    await act(async () => button("Add them for me at Microsoft").click());
    await flush();
    expect(calls.some(([m, p]) => m === "POST" && p === "/api/orgs/o1/connections/c1/setup/register")).toBe(true);
    expect(host.querySelector("[data-register-answer='true']")!.textContent).toContain("Live: Added 1 address at Microsoft.");
    expect(host.textContent).toContain("Everything is set at the provider.");
    expect(button("Add them for me at Microsoft")).toBeUndefined();
  });
});
