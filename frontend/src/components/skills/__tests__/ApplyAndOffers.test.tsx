/** Choosing apps for a skill, and the app answering the offer. */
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
  (window as any).ResizeObserver = class {
    observe() {} unobserve() {} disconnect() {}
  };
}
if (typeof window !== "undefined" && !(window as any).PointerEvent) {
  (window as any).PointerEvent = class extends Event {} as any;
}
if (typeof Element !== "undefined" && !(Element.prototype as any).hasPointerCapture) {
  (Element.prototype as any).hasPointerCapture = () => false;
  (Element.prototype as any).releasePointerCapture = () => {};
  (Element.prototype as any).setPointerCapture = () => {};
  (Element.prototype as any).scrollIntoView = () => {};
}

// Silence the delete-row window.confirm — not exercised here but the button
// is present in the DOM.
if (typeof window !== "undefined") {
  window.confirm = () => true;
}

// ---- mocks --------------------------------------------------------------------
const apiGet = vi.fn<(url: string) => Promise<any>>();
const apiPost = vi.fn<(url: string, body?: unknown) => Promise<any>>();
vi.mock("@/lib/api", () => ({ api: { get: (u: string) => apiGet(u), post: (u: string, b?: unknown) => apiPost(u, b) } }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));
vi.mock("next/link", () => ({ default: ({ href, children }: any) => <a href={href}>{children}</a> }));

import { ApplyToApps } from "@/components/skills/ApplyToApps";
import { SkillOffers } from "@/components/skills/SkillOffers";
import { useSmithDraftStore } from "@/stores/smithDraft";

const skill: any = {
  ref: "library:copywriting", slug: "copywriting", source: "library", name: "Copywriting", summary: "Words that sell.", description: "",
  category: "content", category_name: "Content", tags: [], author: "a", license: "MIT", source_url: "", source_ref: "", size: 1, files: [], on_for_org: false,
};
const apps = [
  { id: "a1", short_id: "s1", name: "Zenith Yoga", status: "off", via: "" },
  { id: "a2", short_id: "s2", name: "Task Board", status: "off", via: "" },
  { id: "a3", short_id: "s3", name: "Expense Desk", status: "on", via: "app" },
  { id: "a4", short_id: "s4", name: "Blog", status: "offered", via: "" },
];

let container: HTMLDivElement; let root: Root; let client: QueryClient;
async function mount(node: React.ReactNode) {
  container = document.createElement("div"); document.body.appendChild(container); root = createRoot(container);
  client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  await act(async () => { root.render(<QueryClientProvider client={client}>{node}</QueryClientProvider>); });
  await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
  await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
}
beforeEach(() => { apiGet.mockReset(); apiPost.mockReset(); });
afterEach(() => { act(() => root?.unmount()); container?.remove(); client?.clear(); document.body.innerHTML = ""; });
const $ = (s: string) => document.querySelector(s) as HTMLElement | null;
const click = async (el: Element | null) => { await act(async () => { (el as HTMLElement).click(); }); };

describe("Use in apps", () => {
  it("lists apps, locks the ones already set, and offers to the chosen ones by default", async () => {
    apiGet.mockResolvedValue({ apps, max_in_use: 12 });
    apiPost.mockResolvedValue({ results: [{ id: "a1", name: "Zenith Yoga", result: "offered", note: "" }, { id: "a2", name: "Task Board", result: "offered", note: "" }], offered: 2, switched_on: 0, skipped: 0 });
    await mount(<ApplyToApps orgId="o1" skill={skill} open onOpenChange={() => {}} />);
    expect((document.querySelector('input[aria-label="Expense Desk"]') as HTMLInputElement).disabled).toBe(true);
    expect((document.querySelector('input[aria-label="Blog"]') as HTMLInputElement).disabled).toBe(true);
    expect(($('[data-testid="apply-submit"]') as HTMLButtonElement).disabled).toBe(true);
    await click(document.querySelector('input[aria-label="Zenith Yoga"]'));
    await click(document.querySelector('input[aria-label="Task Board"]'));
    await click($('[data-testid="apply-submit"]'));
    expect(apiPost).toHaveBeenCalledWith("/api/orgs/o1/skills/library/copywriting/apply", { project_ids: ["a1", "a2"], mode: "ask", note: "" });
    expect($('[data-testid="apply-done"]')?.textContent).toContain("2 apps will ask when opened");
  });

  it("All chooses every app that can still take it, and 'now' switches on without asking", async () => {
    apiGet.mockResolvedValue({ apps, max_in_use: 12 });
    apiPost.mockResolvedValue({ results: [], offered: 0, switched_on: 2, skipped: 0 });
    await mount(<ApplyToApps orgId="o1" skill={skill} open onOpenChange={() => {}} />);
    await click(Array.from(document.querySelectorAll("button")).find((b) => b.textContent === "All 2 apps") as HTMLElement);
    await click(document.querySelector('input[aria-label="Switch it on now"]'));
    await click($('[data-testid="apply-submit"]'));
    expect(apiPost).toHaveBeenCalledWith("/api/orgs/o1/skills/library/copywriting/apply", { project_ids: ["a1", "a2"], mode: "now", note: "" });
  });

  it("says so when there are no apps, and when they cannot be loaded", async () => {
    apiGet.mockResolvedValue({ apps: [], max_in_use: 12 });
    await mount(<ApplyToApps orgId="o1" skill={skill} open onOpenChange={() => {}} />);
    expect(document.body.textContent).toContain("no apps yet");
    act(() => root.unmount()); container.remove();
    apiGet.mockRejectedValue(new Error("x"));
    await mount(<ApplyToApps orgId="o1" skill={skill} open onOpenChange={() => {}} />);
    expect(document.body.textContent).toContain("could not be loaded");
  });
});

describe("The app asks", () => {
  const offerState = { offers: [{ skill, by: "me@x.y", note: "for the landing page", at: "" }], in_use: [], catalogue: [], categories: [], gone: [], max_in_use: 12 };

  it("shows nothing when nothing is waiting", async () => {
    apiGet.mockResolvedValue({ ...offerState, offers: [] });
    await mount(<SkillOffers projectId="p1" />);
    expect($('[data-testid="skill-offers"]')).toBeNull();
  });

  it("asks with what the skill does, and yes switches it on", async () => {
    apiGet.mockResolvedValue(offerState);
    apiPost.mockResolvedValue({ changed: true, note: "", in_use: [] });
    await mount(<SkillOffers projectId="p1" />);
    expect($('[data-testid="skill-offer"]')?.textContent).toContain("You picked “Copywriting” for this app");
    expect($('[data-testid="skill-offer"]')?.textContent).toContain("Words that sell.");
    expect($('[data-testid="skill-offer"]')?.textContent).toContain("for the landing page");
    await click(Array.from(document.querySelectorAll("button")).find((b) => b.textContent === "Yes, use it") as HTMLElement);
    expect(apiPost).toHaveBeenCalledWith("/api/projects/p1/skills/library/copywriting/answer", { accept: true });
  });

  it("'use it and review' also hands Smith the review request", async () => {
    apiGet.mockResolvedValue(offerState);
    apiPost.mockResolvedValue({ changed: true, note: "", in_use: [] });
    const onAsk = vi.fn();
    await mount(<SkillOffers projectId="p1" onAsk={onAsk} />);
    await click(Array.from(document.querySelectorAll("button")).find((b) => b.textContent === "Use it and review my app") as HTMLElement);
    expect(useSmithDraftStore.getState().text).toContain("Copywriting");
    expect(onAsk).toHaveBeenCalled();
  });

  it("'not now' declines without switching anything on", async () => {
    apiGet.mockResolvedValue(offerState);
    apiPost.mockResolvedValue({ changed: true, note: "", in_use: [] });
    await mount(<SkillOffers projectId="p1" />);
    await click(Array.from(document.querySelectorAll("button")).find((b) => b.textContent === "Not now") as HTMLElement);
    expect(apiPost).toHaveBeenCalledWith("/api/projects/p1/skills/library/copywriting/answer", { accept: false });
  });
});
