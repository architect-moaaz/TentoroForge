/**
 * App settings → Connections: one row per thing the app connects for, a Test choice and a Live choice; the first
 * choice points both sides, a later one only its own; a side with no keys, or a removed connection, says so.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

let state: any;
const puts: [string, any][] = [];

vi.mock("@/lib/api", () => ({
  api: {
    get: async () => state,
    put: async (path: string, body: any) => { puts.push([path, body]); return { need: "email", test: null, live: null }; },
  },
}));
vi.mock("next/link", () => ({ default: ({ href, children, ...rest }: any) => <a href={href} {...rest}>{children}</a> }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { ConnectionsSection } from "../ConnectionsSection";

const side = (over: any = {}) => ({ connectionId: null, label: null, gone: false, keysSet: false, ...over });
const OPTIONS = [
  { id: "c1", label: "Transactional mail", connector: "resend", connectorName: "Resend" },
  { id: "c2", label: "Your mail server", connector: "smtp", connectorName: "Your mail server" },
];

let root: Root;
let host: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 10; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const render = async () => {
  await act(async () => {
    root.render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ConnectionsSection projectId="p1" /></QueryClientProvider>);
  });
  await flush();
};
const choose = async (el: HTMLSelectElement, value: string) => {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value")!.set!.call(el, value);
    el.dispatchEvent(new Event("change", { bubbles: true }));
  });
  await flush();
};
const select = (need: string, s: string) => host.querySelector(`[data-need="${need}"] select[data-side="${s}"]`) as HTMLSelectElement;

beforeEach(() => {
  puts.length = 0;
  state = {
    orgId: "o1", canChange: true,
    needs: [
      { need: "email", kind: "email", label: "Email the app sends", declared: true, chosen: false,
        sides: { test: side(), live: side() }, options: OPTIONS },
      { need: "sign_in:google", kind: "sign_in", label: "Sign in with Google", declared: true, chosen: true,
        sides: { test: side({ connectionId: "g1", label: "Google sign-in", keysSet: true }),
                 live: side({ connectionId: "g1", label: "Google sign-in", keysSet: false }) },
        options: [{ id: "g1", label: "Google sign-in", connector: "google", connectorName: "Google sign-in" },
                  { id: "g2", label: "Google (client's own)", connector: "google", connectorName: "Google sign-in" }] },
    ],
  };
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); });

describe("Connections in App settings", () => {
  it("lists what the app connects for, and says which still use the Integrations keys", async () => {
    await render();
    expect([...host.querySelectorAll("[data-need]")].map((n) => n.getAttribute("data-need"))).toEqual(["email", "sign_in:google"]);
    expect(host.querySelector('[data-need="email"] [data-uses-integrations]')).not.toBeNull();
    expect(host.querySelector('[data-need="sign_in:google"] [data-uses-integrations]')).toBeNull();
    expect(host.querySelector('[data-need="sign_in:google"] [data-no-keys="live"]')).not.toBeNull();
    expect(host.querySelector('a[href="/org/o1/settings/connections"]')).not.toBeNull();
  });

  it("points both sides with the first choice, and one side after that", async () => {
    await render();
    await choose(select("email", "test"), "c1");
    expect(puts[0]).toEqual(["/api/projects/p1/connections/email", { test: "c1", live: "c1" }]);
    await choose(select("sign_in:google", "live"), "g2");
    expect(puts[1]).toEqual([`/api/projects/p1/connections/${encodeURIComponent("sign_in:google")}`, { live: "g2" }]);
    await choose(select("sign_in:google", "test"), "");
    expect(puts[2][1]).toEqual({ test: null });
  });

  it("says when a chosen connection was removed", async () => {
    state.needs[1].sides.live = side({ connectionId: "gone1", gone: true });
    await render();
    expect(host.querySelector('[data-need="sign_in:google"]')!.textContent).toContain("That connection was removed");
  });

  it("is read-only for a member, and says when the app connects to nothing", async () => {
    state.canChange = false;
    await render();
    expect(select("email", "test").disabled).toBe(true);
    state = { orgId: "o1", canChange: true, needs: [] };
    act(() => root.unmount());
    root = createRoot(host);
    await render();
    expect(host.querySelector("[data-no-needs]")).not.toBeNull();
  });
});
