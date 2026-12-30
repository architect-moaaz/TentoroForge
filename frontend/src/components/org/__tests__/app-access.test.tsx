// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const get = vi.hoisted(() => vi.fn());
const post = vi.hoisted(() => vi.fn());
const put = vi.hoisted(() => vi.fn());
const upload = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", async (orig) => ({ ...(await orig<typeof import("@/lib/api")>()), api: { get, post, put, upload, delete: vi.fn() } }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { AppAccess, whoOpens, type AppRule } from "../AppAccess";
import { ClosedAppPanel, closedAppOf } from "../RequestAccess";
import { UploadList } from "../UploadList";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver;

let root: Root; let box: HTMLElement; let client: QueryClient;
const settle = () => act(async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 0)); });
async function show(ui: React.ReactElement) {
  box = document.createElement("div"); document.body.appendChild(box); root = createRoot(box);
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  await act(async () => { root.render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>); });
  await settle();
}
const button = (name: string) => Array.from(document.querySelectorAll("button")).find((b) => b.textContent?.trim() === name || b.getAttribute("aria-label") === name) as HTMLButtonElement;
const press = async (name: string) => { await act(async () => { button(name).click(); }); await settle(); };
const page = () => document.body.textContent ?? "";
beforeEach(() => { get.mockReset(); post.mockReset(); put.mockReset(); upload.mockReset(); });
afterEach(() => { act(() => root.unmount()); client.clear(); document.body.innerHTML = ""; });

const rule = (over: Partial<AppRule> = {}): AppRule => ({
  project_id: "p1", name: "Leave Tracker", description: "", status: "ready", mode: "auto", open_to_all: false, allow_outsiders: false,
  departments: [{ id: "d1", name: "HR" }], groups: [], roles: [], people: [], guess: "HR", because: ["leave"], for_public: false, no_match: false, let_in: 0, ...over,
});
const asked = { id: "r1", app_name: "Leave Tracker", project_id: "p1", email: "sam@x.co", name: "Sam", department: "Sales", title: null, known: true, source: "forge", email_proved: true, note: "Month end", status: "pending", asked_at: "2026-12-29T00:00:00Z", decided_at: null, decided_by: null, decision_note: null };
const server = (admin: boolean, requests: unknown[] = [asked]) => get.mockImplementation(async (path: string) => {
  if (path.endsWith("/my-place")) return { role: admin ? "admin" : "member", is_admin: admin, waiting: admin ? 1 : 0 };
  if (path.includes("/requests/mine")) return requests;
  if (path.includes("/app-access/requests")) return requests;
  if (path.endsWith("/app-access/apps")) return { apps: [rule()], live_checks: true };
  if (path.endsWith("/departments")) return [{ id: "d1", name: "HR" }, { id: "d2", name: "Sales" }];
  return [];
});

describe("App access", () => {
  it("lets an admin approve, and shows what was asked", async () => {
    server(true); post.mockResolvedValue({});
    await show(<AppAccess orgId="o" />);
    expect(page()).toContain("Month end");
    expect(page()).not.toContain("Email not confirmed");
    await press("Approve Sam for Leave Tracker");
    expect(post).toHaveBeenCalledWith("/api/orgs/o/app-access/requests/r1/approve", {});
  });
  it("warns when the address was never proved", async () => {
    server(true, [{ ...asked, email_proved: false }]);
    await show(<AppAccess orgId="o" />);
    expect(page()).toContain("Email not confirmed");
  });
  it("saves another department for an app", async () => {
    server(true); put.mockResolvedValue({});
    await show(<AppAccess orgId="o" />);
    await press("Who can open each app");
    await press("Change who can open Leave Tracker");
    const pick = (text: string) => Array.from(document.querySelectorAll("label")).find((l) => l.textContent?.startsWith(text))!.querySelector("input")!;
    await act(async () => { pick("Only who I choose").click(); });
    await act(async () => { pick("Sales").click(); });
    await press("Save");
    expect(put).toHaveBeenCalledWith("/api/orgs/o/app-access/apps/p1", { mode: "restricted", allow_outsiders: false, department_ids: ["d1", "d2"], group_ids: [], role_ids: [] });
  });
  it("gives a member only their own requests", async () => {
    server(false);
    await show(<AppAccess orgId="o" />);
    expect(page()).toContain("Leave Tracker");
    expect(button("Approve Sam for Leave Tracker")).toBeUndefined();
    expect(get.mock.calls.some(([p]) => String(p).endsWith("/app-access/apps"))).toBe(false);
  });
  it("says who opens an app", () => {
    expect(whoOpens(rule())).toBe("HR");
    expect(whoOpens(rule({ open_to_all: true, departments: [] }))).toBe("Everyone in the organisation");
    expect(whoOpens(rule({ mode: "restricted", departments: [] }))).toBe("Admins only");
    expect(whoOpens(rule({ no_match: true, departments: [] }))).toContain("no such department");
  });
});

describe("a closed app", () => {
  it("is told apart from any other refusal", () => {
    expect(closedAppOf({ detail: { code: "APP_ACCESS_REQUIRED", app: "h", name: "X", request: null } })?.app).toBe("h");
    expect(closedAppOf({ detail: "Not a member" })).toBeNull();
    expect(closedAppOf(null)).toBeNull();
  });
  it("is asked for by its listed name, then waits", async () => {
    post.mockResolvedValue({});
    await show(<ClosedAppPanel orgId="o" app={{ app: "handle", name: "Leave Tracker", request: null }} />);
    await press("Request access"); await press("Send request");
    expect(post).toHaveBeenCalledWith("/api/orgs/o/app-access/requests", { app: "handle", note: "" });
    expect(page()).toContain("Waiting for an admin");
  });
  it("shows why a request was refused", async () => {
    post.mockRejectedValue(new Error("Wait an hour"));
    await show(<ClosedAppPanel orgId="o" app={{ app: "h", name: "X", request: "rejected" }} />);
    await press("Ask again"); await press("Send request");
    expect(page()).toContain("Wait an hour");
  });
});

describe("an uploaded list", () => {
  const row = (email: string, problems: unknown[] = [], action = "add") => ({ values: { first_name: "A", email }, action, changes: {}, problems, line: 2 });
  const choose = async () => {
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    Object.defineProperty(input, "files", { value: [new File(["x"], "staff.csv")], configurable: true });
    await act(async () => { input.dispatchEvent(new Event("change", { bubbles: true })); }); await settle();
  };
  it("saves nothing until approved, then only what is ticked", async () => {
    upload.mockResolvedValue({ fields: ["first_name", "email"], taken: {}, unused: ["Shoe size"], rows: [row("a@x.co"), row("b@x.co", [], "same"), row("c@x.co")] });
    post.mockImplementation(async (p: string, b: { rows: unknown[] }) => p.endsWith("/save") ? { added: 1, changed: 0, same: 0, departments: 0, teams: 0 } : { rows: b.rows.map(() => ({ values: {}, action: "add", changes: {}, problems: [] })) });
    await show(<UploadList orgId="o" kind="people" />);
    await choose();
    expect(page()).toContain("Shoe size"); expect(post).not.toHaveBeenCalled();
    await act(async () => { (document.querySelectorAll('button[aria-label="Delete row 2"]')[2] as HTMLButtonElement).click(); }); await settle();
    await press("Approve 1 person");
    const save = post.mock.calls.find(([p]) => String(p).endsWith("/save"))!;
    expect(save[1].rows).toEqual([{ first_name: "A", email: "a@x.co" }]);
  });
  it("holds a list with a row that cannot be saved, and takes the suggestion", async () => {
    upload.mockResolvedValue({ fields: ["first_name", "email"], taken: {}, unused: [], rows: [row("a@gmial.com", [{ field: "email", message: "Not right.", stops: true, use: "a@gmail.com" }])] });
    post.mockImplementation(async (_: string, b: { rows: unknown[] }) => ({ rows: b.rows.map(() => ({ values: {}, action: "add", changes: {}, problems: [] })) }));
    await show(<UploadList orgId="o" kind="people" />);
    await choose();
    expect(button("Approve 1 person").disabled).toBe(true);
    await press("Use a@gmail.com");
    expect(post.mock.calls[0][1].rows[0].email).toBe("a@gmail.com");
    expect(button("Approve 1 person").disabled).toBe(false);
  });
  it("says why a file was not read", async () => {
    upload.mockRejectedValue(new Error("This file is empty."));
    await show(<UploadList orgId="o" kind="people" />);
    await choose();
    expect(page()).toContain("This file is empty.");
  });
});
