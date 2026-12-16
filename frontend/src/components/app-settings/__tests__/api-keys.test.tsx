/**
 * App settings → API keys: the keys an app has are listed, a new one is made
 * for an environment and a role and shown once, and a revoke turns it off.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

let state: any;
const posts: [string, unknown][] = [];
const deletes: string[] = [];
const row = (over: any) => ({ id: "k1", environment: "test", label: "Payroll sync", role: "Recruiter", last4: "a1b2",
  createdAt: "2026-12-16T10:00:00Z", lastUsedAt: null, revokedAt: null, ...over });

vi.mock("@/lib/api", () => ({
  api: {
    get: async () => state,
    post: async (u: string, b: any) => {
      posts.push([u, b]);
      const made = row({ id: "k2", environment: b.environment, role: b.role, label: b.label, last4: "zz99" });
      state = { ...state, keys: [made, ...state.keys] };
      return { key: "fk_test_secretvalue_zz99", row: made };
    },
    delete: async (u: string) => {
      deletes.push(u);
      state = { ...state, keys: state.keys.map((k: any) => (u.endsWith(k.id) ? { ...k, revokedAt: "2026-12-16T11:00:00Z" } : k)) };
      return { row: state.keys[0] };
    },
  },
}));

import { ApiKeysSection } from "../ApiKeysSection";

let root: Root;
let host: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 10; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };

beforeEach(() => {
  posts.length = 0; deletes.length = 0;
  state = {
    keys: [row({})], roles: ["Candidate", "Recruiter"], environments: { test: true, production: false },
    header: "Authorization: Bearer <key>", paths: ["/api/data", "/api/read", "/api/workflows", "/api/feeds"],
  };
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); });

const render = async () => {
  await act(async () => {
    root.render(<QueryClientProvider client={new QueryClient()}><ApiKeysSection projectId="p1" /></QueryClientProvider>);
  });
  await flush();
};

describe("API keys in App settings", () => {
  it("lists the keys with where and as whom they act", async () => {
    await render();
    const rows = [...host.querySelectorAll("[data-api-keys] li")].map((li) => li.textContent);
    expect(rows[0]).toContain("Payroll sync");
    expect(rows[0]).toContain("fk_…a1b2");
    expect(rows[0]).toContain("Test · Recruiter");
    expect(host.textContent).toContain("Nothing is open to an anonymous caller.");
  });

  it("makes a key for the chosen role and shows it once", async () => {
    await render();
    const [, roleSelect] = [...host.querySelectorAll("select")] as HTMLSelectElement[];
    await act(async () => {
      roleSelect.value = "Candidate";
      roleSelect.dispatchEvent(new Event("change", { bubbles: true }));
    });
    await act(async () => { host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); });
    await flush();
    expect(posts).toEqual([["/api/projects/p1/api-keys", { environment: "test", role: "Candidate", label: "" }]]);
    const made = host.querySelector("[data-api-key-made]")!;
    expect(made.textContent).toContain("fk_test_secretvalue_zz99");
    expect(made.textContent).toContain("It is not shown again.");
  });

  it("says to publish first where the environment has no database", async () => {
    await render();
    const [envSelect] = [...host.querySelectorAll("select")] as HTMLSelectElement[];
    await act(async () => {
      envSelect.value = "production";
      envSelect.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(host.textContent).toContain("Publish the app to Production first");
    expect((host.querySelector('button[type="submit"]') as HTMLButtonElement).disabled).toBe(true);
  });

  it("revokes a key after asking", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    await render();
    const revoke = [...host.querySelectorAll("button")].find((b) => b.textContent === "Revoke")!;
    await act(async () => { revoke.click(); });
    await flush();
    expect(deletes).toEqual(["/api/projects/p1/api-keys/k1"]);
    expect(host.textContent).toContain("revoked");
  });
});
