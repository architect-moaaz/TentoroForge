/** The feature skills library, adding one to an app, making one from an app, and the helpers behind them. */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

// ---- jsdom polyfills --------------------------------------------------------
(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
if (typeof window !== "undefined" && !window.matchMedia) {
  window.matchMedia = ((q: string) => ({
    matches: false, media: q, onchange: null,
    addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  })) as unknown as typeof window.matchMedia;
}
if (typeof window !== "undefined" && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
}
if (typeof Element !== "undefined" && !(Element.prototype as any).hasPointerCapture) {
  (Element.prototype as any).hasPointerCapture = () => false;
  (Element.prototype as any).releasePointerCapture = () => {};
  (Element.prototype as any).setPointerCapture = () => {};
  (Element.prototype as any).scrollIntoView = () => {};
}

// ---- mocks --------------------------------------------------------------------
const apiGet = vi.fn<(url: string) => Promise<any>>();
const apiPost = vi.fn<(url: string, body?: unknown) => Promise<any>>();
const apiPut = vi.fn<(url: string, body?: unknown) => Promise<any>>();
vi.mock("@/lib/api", () => ({
  api: {
    get: (u: string) => apiGet(u), post: (u: string, b?: unknown) => apiPost(u, b),
    put: (u: string, b?: unknown) => apiPut(u, b), delete: vi.fn(),
  },
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

import { FeatureSkills } from "@/components/skills/FeatureSkills";
import { AddFeatureSkill } from "@/components/skills/AddFeatureSkill";
import { ExtractFeatureSkill } from "@/components/skills/ExtractFeatureSkill";
import { answersFor, defaultsOf, fieldChoices, holdsSummary, missingParams, readJson, type FeatureSkill } from "@/lib/featureSkills";

const params = [
  { name: "entity", label: "Record that needs approval", kind: "entity", default: "", required: true },
  { name: "threshold", label: "Approve above", kind: "number", default: 100, required: true },
  { name: "amountField", label: "Amount field", kind: "field", default: "total", required: true, of: "entity" },
] as const;
const skill: FeatureSkill = {
  slug: "approval-chain", name: "Approval chain", description: "Records above a threshold wait for an approver.",
  category: "product", category_name: "Product", version: "1.1.0",
  versions: [{ version: "1.1.0", notes: "", author: "a", created_at: "" }, { version: "1.0.0", notes: "", author: "a", created_at: "" }],
  author: "a", parameters: params as any, applies_to: ["workflows"], agents: ["workflow"], holds: { entities: 1, pages: 1, workflows: 1 },
  can_edit: true, apps_using: 0,
};
const parts = {
  applied: [],
  parts: {
    entities: [{ id: "ENTITY-001", name: "Order", table: "orders", fields: ["id", "total", "status"] }],
    roles: [{ id: "ROLE-001", name: "Clerk" }],
    pages: [{ id: "PAGE-001", name: "Orders", route: "/orders" }],
    workflows: [{ id: "FLOW-001", name: "Place an order" }],
  },
};

let container: HTMLDivElement; let root: Root; let client: QueryClient;
async function settle() {
  for (let i = 0; i < 4; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
}
async function mount(node: React.ReactNode) {
  container = document.createElement("div"); document.body.appendChild(container); root = createRoot(container);
  client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  await act(async () => { root.render(<QueryClientProvider client={client}>{node}</QueryClientProvider>); });
  await settle();
}
beforeEach(() => { apiGet.mockReset(); apiPost.mockReset(); apiPut.mockReset(); });
afterEach(() => { act(() => root?.unmount()); container?.remove(); client?.clear(); document.body.innerHTML = ""; });
const $ = (s: string) => document.querySelector(s) as HTMLElement | null;
const click = async (el: Element | null) => { await act(async () => { (el as HTMLElement).click(); }); await settle(); };
async function choose(el: Element | null, value: string) {
  await act(async () => {
    const s = el as HTMLSelectElement;
    const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value")!.set!;
    set.call(s, value);
    s.dispatchEvent(new Event("change", { bubbles: true }));
  });
  await settle();
}

describe("The helpers", () => {
  it("start from the defaults, say what is missing and send numbers as numbers", () => {
    const v = defaultsOf(params as any);
    expect(v).toEqual({ entity: "", threshold: "100", amountField: "total" });
    expect(missingParams(params as any, v)).toEqual(["Record that needs approval"]);
    expect(answersFor(params as any, { ...v, entity: "Order" })).toEqual({ entity: "Order", threshold: 100, amountField: "total" });
  });

  it("offer the fields of the chosen record type, read JSON in words and sum up a fragment", () => {
    expect(fieldChoices(params[2] as any, { entity: "Order" }, parts.parts)).toEqual(["id", "total", "status"]);
    expect(fieldChoices(params[2] as any, { entity: "Invoice" }, parts.parts)).toEqual([]);
    expect(readJson("[1]", "object").error).toContain("object");
    expect(readJson("{", "object").error).toContain("not valid JSON");
    expect(readJson('{"pages": []}', "object").value).toEqual({ pages: [] });
    expect(holdsSummary({ entities: 2, pages: 1, workflows: 0 })).toBe("2 entities · 1 page");
  });
});

describe("The library", () => {
  it("lists the skills and opens one with its versions, parameters and fragment", async () => {
    apiGet.mockImplementation(async (u: string) => {
      if (u === "/api/orgs/o1/feature-skills") return { skills: [skill], categories: [{ key: "product", name: "Product" }], can_manage: true };
      if (u.startsWith("/api/orgs/o1/feature-skills/approval-chain?version=")) {
        return { ...skill, guidance: "Hold records above the threshold.", fragment: { pages: [{ id: "PAGE-001" }] }, components: [], proofs: [{ says: "The approvals page opens", kind: "page" }], notes: "" };
      }
      throw new Error(u);
    });
    await mount(<FeatureSkills orgId="o1" />);
    expect($('[data-testid="feature-approval-chain"]')?.textContent).toContain("1 entity · 1 page · 1 workflow");
    await click($('[data-testid="feature-approval-chain"]'));
    expect(apiGet).toHaveBeenCalledWith("/api/orgs/o1/feature-skills/approval-chain?version=1.1.0");
    expect($('[data-testid="feature-params"]')?.textContent).toContain("{{threshold}}");
    expect($('[data-testid="feature-fragment"]')?.textContent).toContain("PAGE-001");
    expect(document.body.textContent).toContain("The approvals page opens");
    await choose($('[data-testid="feature-version"]'), "1.0.0");
    expect(apiGet).toHaveBeenCalledWith("/api/orgs/o1/feature-skills/approval-chain?version=1.0.0");
  });

  it("says how to start when the library is empty", async () => {
    apiGet.mockResolvedValue({ skills: [], categories: [], can_manage: false });
    await mount(<FeatureSkills orgId="o1" />);
    expect($('[data-testid="feature-empty"]')).not.toBeNull();
    expect($('[data-testid="create-from-app"]')).not.toBeNull();
  });
});

describe("Add to an app", () => {
  it("answers from the app's own names, previews without changing anything, then adds", async () => {
    apiGet.mockImplementation(async (u: string) => {
      if (u.endsWith("/apps")) return { apps: [{ id: "p1", name: "Corner Shop", versions: [] }] };
      if (u === "/api/projects/p1/feature-skills") return parts;
      throw new Error(u);
    });
    const preview = {
      skill: "approval-chain", name: "Approval chain", version: "1.1.0", dry_run: true, params: {},
      added: [{ id: "PAGE-002", kind: "page", name: "Order approvals" }, { id: "FLOW-002", kind: "workflow", name: "Approve an order" }],
      reused: [{ id: "ENTITY-001", kind: "entity", name: "Order", fields_added: ["approvedBy"] }],
      proofs: [{ id: "skill:approval-chain:1", says: "The approvals page opens", kind: "page" }],
      summary: "Would add 1 page and 1 workflow, on Order.", diff: [{ op: "add", path: "/pages/1" }],
    };
    apiPost.mockImplementation(async (u: string) => (u.endsWith("/preview") ? preview : { ...preview, dry_run: false, summary: "Added 1 page and 1 workflow, on Order." }));
    await mount(<AddFeatureSkill orgId="o1" skill={skill} open onOpenChange={() => {}} />);
    expect(($('[data-testid="add-preview-button"]') as HTMLButtonElement).disabled).toBe(true);
    await choose($('[data-testid="add-app"]'), "p1");
    await choose($("#param-entity"), "Order");
    // The field list is the chosen record type's own.
    expect(Array.from(($("#param-amountField") as HTMLSelectElement).options).map((o) => o.value)).toEqual(["", "id", "total", "status"]);
    expect(($('[data-testid="add-apply"]') as HTMLButtonElement).disabled).toBe(true);
    await click($('[data-testid="add-preview-button"]'));
    expect(apiPost).toHaveBeenCalledWith("/api/projects/p1/feature-skills/approval-chain/preview",
      { version: "1.1.0", params: { entity: "Order", threshold: 100, amountField: "total" } });
    expect($('[data-testid="add-preview"]')?.textContent).toContain("Order approvals");
    expect($('[data-testid="add-preview"]')?.textContent).toContain("Order (+ approvedBy)");
    expect($('[data-testid="add-preview"]')?.textContent).toContain("Nothing has been changed yet");
    await click($('[data-testid="add-apply"]'));
    expect(apiPost).toHaveBeenLastCalledWith("/api/projects/p1/feature-skills/approval-chain/apply",
      { version: "1.1.0", params: { entity: "Order", threshold: 100, amountField: "total" } });
    expect($('[data-testid="add-feature-done"]')?.textContent).toContain("Added 1 page and 1 workflow");
  });

  it("shows the server's refusal in its words", async () => {
    apiGet.mockImplementation(async (u: string) => (u.endsWith("/apps") ? { apps: [{ id: "p1", name: "Corner Shop", versions: [] }] } : parts));
    apiPost.mockRejectedValue(Object.assign(new Error("x"), { status: 422, detail: "Amount field: Order has no field called total." }));
    await mount(<AddFeatureSkill orgId="o1" skill={skill} open onOpenChange={() => {}} />);
    await choose($('[data-testid="add-app"]'), "p1");
    await choose($("#param-entity"), "Order");
    await click($('[data-testid="add-preview-button"]'));
    expect($('[data-testid="add-error"]')).not.toBeNull();
    expect(($('[data-testid="add-apply"]') as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("Create from an app", () => {
  it("sends the chosen parts and hands the draft on", async () => {
    apiGet.mockImplementation(async (u: string) => (u === "/api/orgs/o1/projects" ? [{ id: "p1", name: "Acme Help Desk" }] : parts));
    const draft = { name: "Order handling", parameters: [], fragment: {}, proofs: [] };
    apiPost.mockResolvedValue(draft);
    const onDraft = vi.fn();
    await mount(<ExtractFeatureSkill orgId="o1" open onOpenChange={() => {}} onDraft={onDraft} />);
    await choose($('[data-testid="extract-app"]'), "p1");
    expect(($('[data-testid="extract-submit"]') as HTMLButtonElement).disabled).toBe(true);
    await click($('[data-testid="pick-ENTITY-001"]'));
    await click($('[data-testid="pick-PAGE-001"]'));
    await click($('[data-testid="extract-submit"]'));
    expect(apiPost).toHaveBeenCalledWith("/api/projects/p1/feature-skills/extract",
      { entities: ["ENTITY-001"], pages: ["PAGE-001"], workflows: [], name: "" });
    expect(onDraft).toHaveBeenCalledWith(draft);
  });
});
