/**
 * App settings → Permissions: roles are the columns and each record action,
 * process, module and part of a screen a row. Ticking a box saves who may as
 * the decision; "Use the pages" hands a decided row back; roles are added,
 * renamed and deleted, and the last administrator role cannot be deleted.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

let view: any;
const calls: [string, string, unknown][] = [];

vi.mock("@/lib/api", () => ({
  api: {
    get: async () => view,
    put: async (u: string, b: any) => {
      calls.push(["PUT", u, b]);
      return { ...view, said: "Saved." };
    },
  },
}));

import { PermissionsSection, actionLabel } from "../PermissionsSection";

let root: Root;
let host: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 10; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const render = async () => {
  await act(async () => {
    root.render(<QueryClientProvider client={new QueryClient()}><PermissionsSection projectId="p1" /></QueryClientProvider>);
  });
  await flush();
};
const buttonNamed = (text: string) =>
  [...host.querySelectorAll("button")].find((b) => b.textContent?.trim().startsWith(text)) as HTMLButtonElement;
const labelled = (label: string) => host.querySelector(`[aria-label="${label}"]`) as HTMLInputElement;
const click = async (el: Element) => { await act(async () => { (el as HTMLElement).click(); }); await flush(); };
const setValue = async (el: HTMLInputElement, value: string) => {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await flush();
};

const cell = (action: string, allowed: string[], extra: Record<string, unknown> = {}) =>
  ({ action, allowed, open: false, public: false, decided: false, ...extra });

beforeEach(() => {
  calls.length = 0;
  view = {
    roles: [
      { id: "ROLE-001", name: "Clerk", description: "", admin: false, signup: true },
      { id: "ROLE-002", name: "Manager", description: "", admin: false, signup: false },
      { id: "ROLE-003", name: "Admin", description: "", admin: true, signup: false },
    ],
    records: [{ subject: "orders", id: "ENTITY-001", kind: "entity", label: "Order", actions: [
      cell("read", ["Clerk", "Manager", "Admin"]),
      cell("delete", ["Admin"], { decided: true }),
    ] }],
    processes: [{ subject: "FLOW-001", id: "FLOW-001", kind: "workflow", label: "Refund an order",
                  actions: [cell("execute", ["Manager", "Admin"])] }],
    modules: [{ subject: "MODULE-002", id: "MODULE-002", kind: "module", label: "Billing",
                actions: [cell("view", ["Clerk", "Manager", "Admin"], { open: true })] }],
    sections: [],
    limits: { roles: 50, name: 60 },
  };
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
});

describe("PermissionsSection", () => {
  it("draws roles as columns and each action as a row, saying where its answer comes from", async () => {
    await render();
    const heads = [...host.querySelectorAll("thead th")].map((th) => th.textContent);
    expect(heads).toEqual(["What", "Clerk", "Manager", "Admin", ""]);
    expect(labelled("Clerk may see Order").checked).toBe(true);
    expect(labelled("Clerk may delete Order").checked).toBe(false);
    expect(labelled("Admin may delete Order").checked).toBe(true);
    expect(host.textContent).toContain("· decided");
    expect(host.textContent).toContain("· from the pages");
    expect(labelled("Clerk may run Refund an order").checked).toBe(false);
  });

  it("saves a ticked box as who may, by role name", async () => {
    await render();
    expect(buttonNamed("Save permissions").disabled).toBe(true);
    await click(labelled("Manager may delete Order"));
    await click(buttonNamed("Save permissions"));
    expect(calls).toHaveLength(1);
    const [, url, body] = calls[0] as [string, string, any];
    expect(url).toBe("/api/projects/p1/permissions");
    expect(body.roles).toBeNull();
    expect(body.cells).toEqual([{ subject: "orders", action: "delete", roles: ["Manager", "Admin"] }]);
    expect(host.textContent).toContain("Saved.");
  });

  it("hands a decided row back to the pages", async () => {
    await render();
    await click(buttonNamed("Use the pages"));
    await click(buttonNamed("Save permissions"));
    expect((calls[0][2] as any).cells).toEqual([{ subject: "orders", action: "delete", reset: true }]);
  });

  it("adds and renames roles, and will not delete the last admin or the sign-up role", async () => {
    await render();
    expect(labelled("Delete Admin").disabled).toBe(true);
    expect(labelled("Delete Clerk").disabled).toBe(true);
    expect(labelled("Delete Manager").disabled).toBe(false);
    await setValue(labelled("Name of Manager"), "Supervisor");
    await setValue(labelled("New role"), "Auditor");
    await click(buttonNamed("Add role"));
    await click(buttonNamed("Save permissions"));
    expect((calls[0][2] as any).roles).toEqual([
      { id: "ROLE-001", name: "Clerk" }, { id: "ROLE-002", name: "Supervisor" },
      { id: "ROLE-003", name: "Admin" }, { id: null, name: "Auditor" },
    ]);
  });

  it("names actions in plain words", () => {
    expect(actionLabel("read", "entity")).toBe("See");
    expect(actionLabel("execute", "workflow")).toBe("Run");
    expect(actionLabel("mark_paid", "entity")).toBe("Mark paid");
    expect(actionLabel("view", "module")).toBe("See");
  });
});
