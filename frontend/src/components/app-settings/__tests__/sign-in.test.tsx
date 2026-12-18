/**
 * App settings → Sign-in: the ways in are switched; a provider card opens a
 * four-step flow with a copy button per redirect address; the keys pasted are
 * saved through the API, checked, and never shown again.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

const SECRET = "GOCSPX-secret-typed-once";
let state: any;
const calls: [string, string, unknown][] = [];

const google = (over: any = {}) => ({
  id: "google", name: "Google", kind: "oidc", provider: "google", brand: "google", domains: [], provisioning: "just_in_time",
  signUpRole: "ROLE-001", roleFrom: null, issuer: "https://accounts.google.com", issuerFixed: true, tenant: null,
  keys: { clientId: { set: true, from: "app" }, clientSecret: { set: true, from: "app" }, issuer: { set: false, from: null } },
  status: "not_checked", check: null,
  callbacks: [{ kind: "test", label: "Test", address: "https://p1-test.vercel.app", url: "https://p1-test.vercel.app/api/auth/callback/google" },
              { kind: "production", label: "Live", address: "https://p1.vercel.app", url: "https://p1.vercel.app/api/auth/callback/google" }],
  names: { issuer: "SSO_GOOGLE_ISSUER", clientId: "SSO_GOOGLE_CLIENT_ID", clientSecret: "SSO_GOOGLE_CLIENT_SECRET" }, ...over,
});

vi.mock("@/lib/api", () => ({
  api: {
    get: async () => state,
    put: async (u: string, b: any) => { calls.push(["PUT", u, b]); state = { ...state, ...b }; return { view: state }; },
    post: async (u: string, b: any) => {
      calls.push(["POST", u, b]);
      if (u.endsWith("/check")) {
        state = { ...state, providers: [google({ status: "connected" })] };
        return { ok: true, said: "Google accepted the client ID and secret.", view: state };
      }
      state = { ...state, providers: [google({ keys: { clientId: { set: false, from: null }, clientSecret: { set: false, from: null }, issuer: { set: false, from: null } }, status: "needs_keys" })] };
      return { entry: "google", view: state };
    },
    patch: async (u: string, b: any) => { calls.push(["PATCH", u, b]); state = { ...state, providers: [google()] }; return { said: "Saved.", view: state }; },
    delete: async (u: string) => { calls.push(["DELETE", u, null]); state = { ...state, providers: [] }; return { view: state }; },
  },
}));

import { SignInSection } from "../SignInSection";

let root: Root;
let host: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 10; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };

beforeEach(() => {
  calls.length = 0;
  state = {
    password: true, magicLink: false, providers: [], samlBridge: false,
    roles: [{ id: "ROLE-001", name: "Patient" }, { id: "ROLE-002", name: "Nurse" }],
    addresses: [{ kind: "test", label: "Test", address: "https://p1-test.vercel.app" }, { kind: "production", label: "Live", address: "https://p1.vercel.app" }],
    cards: ["google", "microsoft", "linkedin", "okta", "oidc", "saml"].map((p) => ({
      provider: p, name: p === "oidc" ? "OpenID Connect" : p[0].toUpperCase() + p.slice(1), kind: p === "saml" ? "saml" : "oidc",
      asks: p === "microsoft" ? ["tenant"] : p === "okta" || p === "oidc" ? ["issuer"] : p === "saml" ? ["metadata"] : [],
      console: "", steps: "Register a web client." })),
  };
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); });

const render = async () => {
  await act(async () => {
    root.render(<QueryClientProvider client={new QueryClient()}><SignInSection projectId="p1" /></QueryClientProvider>);
  });
  await flush();
};
const type = async (el: HTMLInputElement, value: string) => {
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
    setter.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
};
const button = (words: string) => [...host.querySelectorAll("button")].find((b) => b.textContent?.includes(words))!;

describe("Sign-in in App settings", () => {
  it("offers every provider with its mark", async () => {
    await render();
    const cards = [...host.querySelectorAll("[data-sign-in-gallery] button")];
    expect(cards.map((c) => c.textContent?.trim())).toEqual(["Google", "Microsoft", "Linkedin", "Okta", "OpenID Connect", "Saml"]);
    expect(cards.every((c) => c.querySelector("svg"))).toBe(true);
  });

  it("switches a way in", async () => {
    await render();
    const [, magic] = [...host.querySelectorAll('input[type="checkbox"]')] as HTMLInputElement[];
    await act(async () => { magic.click(); });
    await flush();
    expect(calls).toEqual([["PUT", "/api/projects/p1/sign-in", { magicLink: true }]]);
  });

  it("walks a new provider through the four steps and never shows the secret again", async () => {
    await render();
    await act(async () => { (host.querySelector('[data-sign-in-card="google"]') as HTMLButtonElement).click(); });
    const lines = [...host.querySelectorAll("[data-sign-in-callback]")].map((li) => li.textContent);
    expect(lines).toEqual(["Testhttps://p1-test.vercel.app/api/auth/callback/google", "Livehttps://p1.vercel.app/api/auth/callback/google"]);
    expect(host.querySelectorAll('[aria-label^="Copy the"]').length).toBe(2);
    const [clientId, secret] = [...host.querySelectorAll("[data-sign-in-flow] input")].filter(
      (i) => (i as HTMLInputElement).type === "text" || (i as HTMLInputElement).type === "password") as HTMLInputElement[];
    await type(clientId, "123.apps.googleusercontent.com");
    await type(secret, SECRET);
    await act(async () => { button("Save and check connection").click(); });
    await flush();
    expect(calls.map(([m, u]) => `${m} ${u}`)).toEqual([
      "POST /api/projects/p1/sign-in/providers",
      "PATCH /api/projects/p1/sign-in/providers/google",
      "POST /api/projects/p1/sign-in/providers/google/check",
    ]);
    const patch = calls[1][2] as any;
    expect(patch.keys).toEqual({ clientId: "123.apps.googleusercontent.com", clientSecret: SECRET });
    expect(patch.provisioning).toBe("just_in_time");
    expect(patch.signUpRole).toBe("ROLE-001");
    expect(host.querySelector("[data-sign-in-check]")!.textContent).toContain("accepted the client ID and secret");
    expect(host.innerHTML).not.toContain(SECRET);
    expect(host.textContent).toContain("Connected");
  });
});
