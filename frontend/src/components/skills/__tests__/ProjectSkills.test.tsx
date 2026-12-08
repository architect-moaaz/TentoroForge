/** The in-app Skills picker: what is on, turning one on or off, asking Smith. */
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

// ---- api mock ---------------------------------------------------------------
const apiGet = vi.fn<(url: string) => Promise<any>>();
const apiPut = vi.fn<(url: string, body?: unknown) => Promise<any>>(async () => ({}));
vi.mock("@/lib/api", () => ({ api: { get: (u: string) => apiGet(u), put: (u: string, b?: unknown) => apiPut(u, b) } }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

import { ProjectSkillsButton } from "@/components/skills/ProjectSkills";
import { useSmithDraftStore } from "@/stores/smithDraft";

const mk = (slug: string, name: string, extra: any = {}) => ({
  ref: `library:${slug}`, slug, source: "library", name, summary: `${name} summary`, description: "", category: "seo",
  category_name: "SEO", tags: [], author: "a", license: "MIT", source_url: "", source_ref: "", size: 1, files: [], on_for_org: false, ...extra,
});
const state = (n = 0) => ({
  in_use: [{ skill: mk("seo-audit", "SEO Audit"), via: "smith", by: "", at: "" }],
  catalogue: [mk("seo-audit", "SEO Audit"), mk("copywriting", "Copywriting"), mk("pricing", "Pricing")],
  categories: [], gone: n ? ["library:old"] : [], max_in_use: 12,
});

let container: HTMLDivElement; let root: Root; let client: QueryClient;
async function renderIt(props: Record<string, unknown> = {}) {
  container = document.createElement("div"); document.body.appendChild(container); root = createRoot(container);
  client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  await act(async () => { root.render(<QueryClientProvider client={client}><ProjectSkillsButton projectId="p1" {...props} /></QueryClientProvider>); });
  await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
  await act(async () => { (container.querySelector('[data-testid="skills-button"]') as HTMLButtonElement).click(); });
  await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
}
beforeEach(() => { apiGet.mockReset(); apiPut.mockClear(); });
afterEach(() => { act(() => root?.unmount()); container?.remove(); client?.clear(); document.body.innerHTML = ""; });

const q = (s: string) => Array.from(document.querySelectorAll(s));

describe("Skills in one app", () => {
  it("shows the count, what is on and what could be", async () => {
    apiGet.mockResolvedValue(state());
    await renderIt();
    expect(container.querySelector('[data-testid="skills-badge"]')?.textContent).toBe("1");
    expect(q('[data-testid="in-use-row"]')).toHaveLength(1);
    expect(q('[data-testid="in-use-row"]')[0].textContent).toContain("Added by Smith");
    expect(q('[data-testid="available-row"]').map((r) => r.textContent).join(" ")).not.toContain("SEO Audit");
    expect(q('[data-testid="available-row"]')).toHaveLength(2);
  });

  it("turns one on and one off", async () => {
    apiGet.mockResolvedValue(state());
    await renderIt();
    await act(async () => { (document.querySelector('button[aria-label="Use Copywriting"]') as HTMLButtonElement).click(); });
    expect(apiPut).toHaveBeenCalledWith("/api/projects/p1/skills/library/copywriting", { on: true });
    await act(async () => { (document.querySelector('button[aria-label="Turn off SEO Audit"]') as HTMLButtonElement).click(); });
    expect(apiPut).toHaveBeenCalledWith("/api/projects/p1/skills/library/seo-audit", { on: false });
  });

  it("asks Smith to apply a skill by filling its composer", async () => {
    apiGet.mockResolvedValue(state());
    await renderIt();
    await act(async () => { (document.querySelector('button[aria-label="Apply SEO Audit with Smith"]') as HTMLButtonElement).click(); });
    expect(useSmithDraftStore.getState().text).toContain("SEO Audit");
  });

  it("icon variant opens the same sheet and hands over to the chat after asking Smith", async () => {
    apiGet.mockResolvedValue(state());
    const onAsk = vi.fn();
    await renderIt({ variant: "icon", onAsk });
    expect(container.querySelector('[data-testid="skills-button"]')?.getAttribute("aria-label")).toBe("Skills");
    await act(async () => { (document.querySelector('button[aria-label="Apply SEO Audit with Smith"]') as HTMLButtonElement).click(); });
    expect(onAsk).toHaveBeenCalledTimes(1);
  });

  it("says when a skill the app used is gone", async () => {
    apiGet.mockResolvedValue(state(1));
    await renderIt();
    expect(document.body.textContent).toContain("no longer available");
    await act(async () => { (document.querySelector('button[aria-label="Clear library:old"]') as HTMLButtonElement).click(); });
    expect(apiPut).toHaveBeenCalledWith("/api/projects/p1/skills/library/old", { on: false });
  });

  it("disables adding at the limit", async () => {
    const s = state(); s.max_in_use = 1;
    apiGet.mockResolvedValue(s);
    await renderIt();
    expect((document.querySelector('button[aria-label="Use Copywriting"]') as HTMLButtonElement).disabled).toBe(true);
  });

  it("an overlapping skill says so, asks before replacing, and sends the replaced skills", async () => {
    const st = state();
    st.catalogue = st.catalogue.map((x: any) => x.slug === "copywriting"
      ? { ...x, clashes: [{ ref: "library:seo-audit", name: "SEO Audit", why: "SEO Audit covers the same ground (seo)" }] } : x);
    apiGet.mockResolvedValue(st);
    await renderIt();
    expect(q('[data-testid="overlap-hint"]')[0].textContent).toContain("Overlaps SEO Audit");
    await act(async () => { (document.querySelector('button[aria-label="Use Copywriting"]') as HTMLButtonElement).click(); });
    expect(apiPut).not.toHaveBeenCalled();                       // nothing changes until the person agrees
    expect(document.querySelector('[data-testid="replace-dialog"]')?.textContent).toContain("SEO Audit");
    await act(async () => { (document.querySelector('[data-testid="replace-cancel"]') as HTMLButtonElement).click(); });
    expect(apiPut).not.toHaveBeenCalled();
    await act(async () => { (document.querySelector('button[aria-label="Use Copywriting"]') as HTMLButtonElement).click(); });
    await act(async () => { (document.querySelector('[data-testid="replace-confirm"]') as HTMLButtonElement).click(); });
    expect(apiPut).toHaveBeenCalledWith("/api/projects/p1/skills/library/copywriting", { on: true, replace: ["library:seo-audit"] });
  });

  it("a skill held back for overlapping another is flagged with both ways out", async () => {
    const st: any = state();
    st.held = [{ skill: mk("copywriting", "Copywriting"), because: { ref: "library:seo-audit", name: "SEO Audit", why: "" } }];
    apiGet.mockResolvedValue(st);
    await renderIt();
    expect(document.querySelector('[data-testid="held"]')?.textContent).toContain("Copywriting overlaps SEO Audit");
    await act(async () => { (document.querySelector('[data-testid="held-swap"]') as HTMLButtonElement).click(); });
    expect(apiPut).toHaveBeenCalledWith("/api/projects/p1/skills/library/copywriting", { on: true, replace: ["library:seo-audit"] });
    await act(async () => { (document.querySelector('[data-testid="held-keep-winner"]') as HTMLButtonElement).click(); });
    expect(apiPut).toHaveBeenCalledWith("/api/projects/p1/skills/library/copywriting", { on: false });
  });
});
