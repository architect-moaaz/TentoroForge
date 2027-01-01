/**
 * Settings → Roles: the built-in roles are shown and cannot be ticked; a
 * custom role's boxes are ticked, held as unsaved, and saved with the role's
 * whole set; a new role is added by name; somebody without "Manage roles"
 * reads the grid and changes nothing.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

let listing: any;
const puts: [string, any][] = [];
const posts: [string, any][] = [];

vi.mock("sonner", () => ({ toast: { success: () => {}, error: () => {} } }));
vi.mock("@/lib/api", () => ({
  api: {
    get: async (u: string) => (u.endsWith("/projects") ? [{ id: "p1", name: "Corner Shop" }, { id: "p2", name: "Acme Orders" }] : listing),
    put: async (u: string, b: any) => { puts.push([u, b]); return {}; },
    post: async (u: string, b: any) => { posts.push([u, b]); return { id: "r9", name: b.name, actions: b.actions, projects: [], builtin: false }; },
    delete: async () => ({}),
  },
}));

import { PermissionMatrix } from "../PermissionMatrix";

const CATALOGUE = [
  { id: "app.view", label: "See apps", group: "Apps", description: "Open apps." },
  { id: "app.delete", label: "Delete apps", group: "Apps", description: "Remove an app." },
  { id: "app.publish_production", label: "Publish to Production", group: "Publishing", description: "Go live." },
  { id: "org.roles", label: "Manage roles", group: "Organisation", description: "Roles." },
];
const ALL = CATALOGUE.map((c) => c.id);

let root: Root;
let host: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 10; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const cell = (role: string, action: string) => host.querySelector<HTMLInputElement>(`[data-cell="${role}:${action}"]`)!;

beforeEach(() => {
  puts.length = 0; posts.length = 0;
  listing = {
    groups: ["Apps", "Publishing", "Data", "Organisation"],
    catalogue: CATALOGUE,
    builtin: [
      { id: "owner", name: "Owner", description: "", actions: ALL, projects: [], builtin: true },
      { id: "member", name: "Member", description: "", actions: ["app.view", "app.delete", "app.publish_production"], projects: [], builtin: true },
    ],
    custom: [{ id: "r1", name: "Builder", description: null, actions: ["app.view"], projects: [], builtin: false, member_count: 2 }],
    can_manage_roles: true,
    can_manage_members: true,
  };
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); });

const render = async () => {
  await act(async () => {
    root.render(<QueryClientProvider client={new QueryClient()}><PermissionMatrix orgId="o1" /></QueryClientProvider>);
  });
  await flush();
};

describe("PermissionMatrix", () => {
  it("shows the built-in roles fixed and groups the permissions", async () => {
    await render();
    expect(cell("owner", "org.roles").checked).toBe(true);
    expect(cell("owner", "org.roles").disabled).toBe(true);
    expect(cell("member", "org.roles").checked).toBe(false);
    expect(cell("member", "app.delete").disabled).toBe(true);
    const groups = [...host.querySelectorAll("tbody th")].map((th) => th.textContent);
    // A group with no permission in the catalogue draws no heading.
    expect(groups).toEqual(["Apps", "Publishing", "Organisation"]);
    expect(host.textContent).toContain("2 people");
  });

  it("holds ticks as unsaved and saves the role's whole set", async () => {
    await render();
    expect(host.querySelector("[data-unsaved]")).toBeNull();
    await act(async () => { cell("r1", "app.publish_production").click(); });
    await act(async () => { cell("r1", "app.view").click(); });
    expect(host.querySelector("[data-unsaved]")?.textContent).toContain("Builder");
    const save = [...host.querySelectorAll("button")].find((b) => b.textContent === "Save changes")!;
    await act(async () => { save.click(); });
    await flush();
    expect(puts).toEqual([["/api/orgs/o1/platform-roles/r1", { actions: ["app.publish_production"], projects: [] }]]);
  });

  it("limits a role to chosen apps", async () => {
    await render();
    const scope = [...host.querySelectorAll("button")].find((b) => b.textContent === "all apps")!;
    await act(async () => { scope.click(); });
    const shop = [...host.querySelectorAll<HTMLLabelElement>("[data-role-scope] label")].find((l) => l.textContent?.includes("Corner Shop"))!;
    await act(async () => { shop.querySelector("input")!.click(); });
    const save = [...host.querySelectorAll("button")].find((b) => b.textContent === "Save changes")!;
    await act(async () => { save.click(); });
    await flush();
    expect(puts).toEqual([["/api/orgs/o1/platform-roles/r1", { actions: ["app.view"], projects: ["p1"] }]]);
  });

  it("adds a role by name", async () => {
    await render();
    const input = host.querySelector<HTMLInputElement>('input[aria-label="New role name"]')!;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
      setter.call(input, "Reviewer");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    const add = [...host.querySelectorAll("button")].find((b) => b.textContent?.includes("Add role"))!;
    await act(async () => { add.click(); });
    await flush();
    expect(posts).toEqual([["/api/orgs/o1/platform-roles", { name: "Reviewer", actions: ["app.view"], projects: [] }]]);
  });

  it("is read only for somebody who may not manage roles", async () => {
    listing.can_manage_roles = false;
    await render();
    expect(host.querySelector('input[aria-label="New role name"]')).toBeNull();
    expect(cell("r1", "app.view").disabled).toBe(true);
    expect([...host.querySelectorAll("button")].some((b) => b.title?.startsWith("Delete"))).toBe(false);
  });
});
