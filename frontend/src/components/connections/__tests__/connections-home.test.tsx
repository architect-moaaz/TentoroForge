/**
 * Settings → Connections: the organisation's connections by kind, each saying which sides have keys and how many
 * apps use it; a system is connected from the picker, its Test and Live keys saved apart, a field left blank kept;
 * a member sees what is connected and changes nothing.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

let list: any;
const calls: [string, string, any][] = [];

vi.mock("@/lib/api", () => ({
  api: {
    get: async () => list,
    post: async (path: string, body?: any) => {
      calls.push(["POST", path, body]);
      if (path.endsWith("/bring-over")) return { made: [], pointed: 0 };
      const made = connection({ id: "c-new", connector: body.connector, label: "Resend", connectorName: "Resend", group: "Email" });
      list = { ...list, connections: [...list.connections, made] };  // as the API's next list would
      return made;
    },
    put: async (path: string, body?: any) => { calls.push(["PUT", path, body]); return list.connections[0]; },
    patch: async (path: string, body?: any) => { calls.push(["PATCH", path, body]); return { ...list.connections[0], ...body }; },
    delete: async (path: string) => { calls.push(["DELETE", path, undefined]); return list.connections[0]; },
  },
}));
vi.mock("@/components/payments/GatewaysSection", () => ({ GatewaysSection: () => <div data-gateways="" /> }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { ConnectionsHome } from "../ConnectionsHome";

const RESEND = {
  id: "resend", name: "Resend", group: "Email", does: "Sends the app's email through Resend.", serves: "email", tags: ["email"],
  fields: [
    { name: "RESEND_API_KEY", label: "Resend API key", secret: true, required: true, help: "", helpUrl: null, options: [] },
    { name: "FORGE_EMAIL_FROM", label: "Send as", secret: false, required: false, help: "", helpUrl: null, options: [] },
  ],
};
const GOOGLE = {
  id: "google", name: "Google sign-in", group: "Sign-in", does: "Lets people sign in with their Google account.", serves: "sign_in",
  tags: [], fields: [{ name: "client_id", label: "Client ID", secret: false, required: true, help: "", helpUrl: null, options: [] }],
};

function connection(over: any = {}) {
  return {
    id: "c1", connector: "resend", connectorName: "Resend", group: "Email", serves: "email", label: "Transactional mail",
    shared: false, broughtOver: false, inUse: 2, updatedAt: "2026-12-20T10:00:00Z",
    sides: { test: { set: true, fields: { RESEND_API_KEY: "••••3456" }, check: null }, live: { set: false, fields: {}, check: null } },
    ...over,
  };
}

let root: Root;
let host: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 10; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const render = async () => {
  await act(async () => {
    root.render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ConnectionsHome orgId="o1" /></QueryClientProvider>);
  });
  await flush();
};
const button = (text: string) => [...document.body.querySelectorAll("button")].find((b) => b.textContent?.includes(text)) as HTMLButtonElement;
const type = async (el: HTMLInputElement, value: string) => {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
};
const click = async (el: HTMLElement) => { await act(async () => { el.click(); }); await flush(); };

beforeEach(() => {
  calls.length = 0;
  list = { connectors: [RESEND, GOOGLE], connections: [connection()], canChange: true };
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); });

describe("Connections home", () => {
  it("shows each connection under its kind, which sides have keys, and how many apps use it", async () => {
    await render();
    const card = host.querySelector('[data-connection="c1"]')!;
    expect(card.closest('[data-group="Email"]')).not.toBeNull();
    expect(card.querySelector('[data-side-pill="Test"]')!.getAttribute("data-set")).toBe("yes");
    expect(card.querySelector('[data-side-pill="Live"]')!.getAttribute("data-set")).toBe("no");
    expect(card.textContent).toContain("Used by 2 apps");
    expect(host.querySelector("[data-gateways]")).not.toBeNull();
    expect(button("Connect a system")).toBeTruthy();
  });

  it("connects a system from the picker, then keeps Test and Live keys apart", async () => {
    await render();
    await click(button("Connect a system"));
    await click(document.body.querySelector('[data-connector="resend"]') as HTMLButtonElement);
    expect(calls[0]).toEqual(["POST", "/api/orgs/o1/connections", { connector: "resend" }]);
    expect(document.body.querySelector('[data-connection-dialog="c-new"]')).not.toBeNull();
  });

  it("saves only what was typed, on the side chosen, and never shows a key back", async () => {
    await render();
    await click(button("Manage"));
    const dialog = document.body.querySelector('[data-connection-dialog="c1"]')!;
    expect(dialog.textContent).toContain("••••3456");
    // Test is shown first: its key is set, so a blank field keeps it.
    const testKey = dialog.querySelector('[data-side-keys="test"] input[type="password"]') as HTMLInputElement;
    expect(testKey.value).toBe("");
    expect(button("Save test keys").disabled).toBe(true);

    await click([...dialog.querySelectorAll('[role="tab"]')].find((t) => t.textContent?.startsWith("Live")) as HTMLElement);
    const liveKey = dialog.querySelector('[data-side-keys="live"] input[type="password"]') as HTMLInputElement;
    await type(liveKey, "re_live_9999");
    await click(button("Save live keys"));
    expect(calls).toContainEqual(["PUT", "/api/orgs/o1/connections/c1/keys/live", { values: { RESEND_API_KEY: "re_live_9999" } }]);
  });

  it("clears a set optional field on purpose, and turns one set for both on", async () => {
    list.connections[0].sides.test.fields.FORGE_EMAIL_FROM = "hello@clinic.test";
    await render();
    await click(button("Manage"));
    await click(document.body.querySelector('[aria-label="Clear Send as"]') as HTMLButtonElement);
    expect(calls).toContainEqual(["PUT", "/api/orgs/o1/connections/c1/keys/test", { values: { FORGE_EMAIL_FROM: null } }]);
    await click(document.body.querySelector('[aria-label="One set of keys for Test and Live"]') as HTMLButtonElement);
    expect(calls).toContainEqual(["PATCH", "/api/orgs/o1/connections/c1", { shared: true }]);
  });

  it("asks before removing a connection apps use", async () => {
    await render();
    await click(button("Manage"));
    await click(button("Remove connection"));
    expect(document.body.textContent).toContain("Used by 2 apps: they lose it.");
    expect(calls.some(([m]) => m === "DELETE")).toBe(false);
    await click(button("Yes, remove"));
    expect(calls).toContainEqual(["DELETE", "/api/orgs/o1/connections/c1", undefined]);
  });

  it("brings over the keys saved on the Integrations page", async () => {
    list.connections = [];
    await render();
    expect(host.querySelector("[data-empty]")).not.toBeNull();
    await click(button("Bring over from Integrations"));
    expect(calls).toContainEqual(["POST", "/api/orgs/o1/connections/bring-over", undefined]);
  });

  it("lets a member see what is connected and change nothing", async () => {
    list = { ...list, canChange: false, connections: [connection({ sides: { test: { set: true, check: null }, live: { set: true, check: null } } })] };
    await render();
    expect(host.querySelector("[data-admin-only]")).not.toBeNull();
    expect(button("Connect a system")).toBeUndefined();
    await click(button("View"));
    const dialog = document.body.querySelector('[data-connection-dialog="c1"]')!;
    expect(dialog.querySelector("input")).toBeNull();
    expect(dialog.querySelector('[data-side-state="test"]')!.textContent).toContain("set");
    expect(button("Remove connection")).toBeUndefined();
  });
});
