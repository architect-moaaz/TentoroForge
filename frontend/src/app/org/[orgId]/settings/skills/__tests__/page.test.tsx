/** Settings → Skills: browse, filter, admin toggle, import errors. */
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
const apiPost = vi.fn<(url: string, body?: unknown) => Promise<any>>();
const apiPut = vi.fn<(url: string, body?: unknown) => Promise<any>>(async () => ({}));
const apiDelete = vi.fn<(url: string) => Promise<any>>(async () => undefined);
vi.mock("@/lib/api", () => ({
  api: {
    get: (u: string) => apiGet(u), post: (u: string, b?: unknown) => apiPost(u, b),
    put: (u: string, b?: unknown) => apiPut(u, b), delete: (u: string) => apiDelete(u),
  },
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

import { SkillsSettings } from "@/components/skills/SkillsSettings";

const mk = (slug: string, name: string, category: string, extra: any = {}) => ({
  ref: `library:${slug}`, slug, source: "library", name, summary: `${name} summary`, description: "",
  category, category_name: category === "seo" ? "SEO" : "Content & copy", tags: [], author: "someone", license: "MIT",
  source_url: "https://github.com/a/b", source_ref: "a".repeat(40), size: 100, files: [], on_for_org: false, ...extra,
});
const catalogue = (can_manage: boolean) => ({
  skills: [mk("seo-audit", "SEO Audit", "seo"), mk("copywriting", "Copywriting", "content", { on_for_org: true })],
  categories: [{ key: "seo", name: "SEO", count: 1 }, { key: "content", name: "Content & copy", count: 1 }],
  max_in_use: 12, can_manage,
});

let container: HTMLDivElement; let root: Root; let client: QueryClient;
async function renderPage() {
  container = document.createElement("div"); document.body.appendChild(container); root = createRoot(container);
  client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  await act(async () => { root.render(<QueryClientProvider client={client}><SkillsSettings orgId="org_x" /></QueryClientProvider>); });
  await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
}
beforeEach(() => { window.history.replaceState(null, "", "/"); apiGet.mockReset(); apiPost.mockReset(); apiPut.mockClear(); apiDelete.mockClear(); });
afterEach(() => { act(() => root?.unmount()); container?.remove(); client?.clear(); document.body.innerHTML = ""; });

const cards = () => Array.from(document.querySelectorAll('[data-testid="skill-card"]'));
const type = async (el: HTMLInputElement, v: string) => {
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
  await act(async () => { set.call(el, v); el.dispatchEvent(new Event("input", { bubbles: true })); });
};

describe("Settings → Skills", () => {
  it("lists every skill with its count", async () => {
    apiGet.mockResolvedValue(catalogue(true));
    await renderPage();
    expect(cards()).toHaveLength(2);
    expect(container.textContent).toContain("2 of 2 skills");
    expect(container.textContent).toContain("1 on for every app");
  });

  it("filters by search and by category, and says when nothing matches", async () => {
    apiGet.mockResolvedValue(catalogue(true));
    await renderPage();
    await type(container.querySelector('input[aria-label="Search skills"]') as HTMLInputElement, "seo");
    expect(cards()).toHaveLength(1);
    await type(container.querySelector('input[aria-label="Search skills"]') as HTMLInputElement, "nothing-like-it");
    expect(container.querySelector('[data-testid="skills-empty"]')).not.toBeNull();
    await type(container.querySelector('input[aria-label="Search skills"]') as HTMLInputElement, "");
    const chip = Array.from(container.querySelectorAll("button[aria-pressed]")).find((b) => b.textContent?.startsWith("Content")) as HTMLButtonElement;
    await act(async () => { chip.click(); });
    expect(cards()).toHaveLength(1);
    expect(cards()[0].textContent).toContain("Copywriting");
  });

  it("an admin can switch a skill on for every app", async () => {
    apiGet.mockResolvedValue(catalogue(true));
    await renderPage();
    const sw = container.querySelector('button[role="switch"][aria-label="Use SEO Audit in all apps"]') as HTMLButtonElement;
    await act(async () => { sw.click(); });
    expect(apiPut).toHaveBeenCalledWith("/api/orgs/org_x/skills/library/seo-audit/use", { on: true });
  });

  it("a member sees no switches and no import button", async () => {
    apiGet.mockResolvedValue(catalogue(false));
    await renderPage();
    expect(container.querySelector('button[role="switch"]')).toBeNull();
    expect(container.querySelector('[data-testid="add-skill-button"]')).toBeNull();
    expect(container.textContent).toContain("On for all apps");
  });

  it("shows the reason when an import is refused", async () => {
    apiGet.mockResolvedValue(catalogue(true));
    apiPost.mockRejectedValue(new Error("That repository was not found, or it is private."));
    await renderPage();
    await act(async () => { (container.querySelector('[data-testid="tab-custom"]') as HTMLButtonElement).click(); });
    await act(async () => { (container.querySelector('[data-testid="add-skill-button"]') as HTMLButtonElement).click(); });
    const input = document.getElementById("skill-url") as HTMLInputElement;
    await type(input, "https://github.com/a/b");
    await act(async () => { (document.querySelector('[data-testid="import-submit"]') as HTMLButtonElement).click(); });
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    expect(document.querySelector('[data-testid="import-error"]')?.textContent).toContain("private");
    expect(apiPost).toHaveBeenCalledWith("/api/orgs/org_x/skills/import", { url: "https://github.com/a/b" });
  });

  it("says so when the list cannot be loaded", async () => {
    apiGet.mockRejectedValue(new Error("boom"));
    await renderPage();
    expect(container.textContent).toContain("could not be loaded");
  });

  it("opens on Built-in, switches to Custom, and keeps the choice in the address", async () => {
    apiGet.mockResolvedValue({ ...catalogue(false), skills: [...catalogue(false).skills,
      mk("our-tone", "Our Tone", "content", { source: "org", ref: "org:our-tone", origin: "created", can_edit: true, author: "Asha" })] });
    await renderPage();
    expect(container.querySelector('[data-testid="panel-builtin"]')).not.toBeNull();
    expect(container.textContent).not.toContain("Our Tone");
    await act(async () => { (container.querySelector('[data-testid="tab-custom"]') as HTMLButtonElement).click(); });
    expect(container.querySelector('[data-testid="panel-custom"]')).not.toBeNull();
    expect(container.textContent).toContain("Our Tone");
    expect(container.textContent).not.toContain("SEO Audit");
    expect(window.location.search).toContain("tab=custom");
    await act(async () => { (container.querySelector('[data-testid="tab-builtin"]') as HTMLButtonElement).click(); });
    expect(window.location.search).not.toContain("tab=custom");
  });

  it("any member sees the create button and an empty Custom tab invites the first skill", async () => {
    apiGet.mockResolvedValue({ ...catalogue(false), can_create: true });
    await renderPage();
    await act(async () => { (container.querySelector('[data-testid="tab-custom"]') as HTMLButtonElement).click(); });
    expect(container.querySelector('[data-testid="create-skill-empty"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="add-skill-button"]')).toBeNull();
  });

  it("creates a skill: blocks Save until valid, sends the fields, then shows it under Custom", async () => {
    const created = mk("our-tone", "Our Tone", "content", { source: "org", ref: "org:our-tone", origin: "created", can_edit: true, author: "Asha" });
    let list = catalogue(false);
    apiGet.mockImplementation(async (u: string) => {
      if (u.endsWith("/skills/stages")) return { stages: [] };
      return list;
    });
    apiPost.mockImplementation(async (u: string, b?: any) => {
      if (u.endsWith("/skills/preview")) return { category: "content", category_name: "Content & copy", agents: [], applies_to: [], why: "", suggested: "content", smith_only: true };
      list = { ...list, skills: [...list.skills, created] };
      return created;
    });
    await renderPage();
    await act(async () => { (container.querySelector('[data-testid="tab-custom"]') as HTMLButtonElement).click(); });
    await act(async () => { (container.querySelector('[data-testid="create-skill-empty"]') as HTMLButtonElement).click(); });
    const save = () => document.querySelector('[data-testid="save-skill"]') as HTMLButtonElement;
    expect(document.querySelector('[data-testid="skill-editor"]')).not.toBeNull();
    await act(async () => { save().click(); });
    expect(apiPost.mock.calls.some((c) => c[0] === "/api/orgs/org_x/skills")).toBe(false);
    expect(document.querySelector('[role="alert"]')?.textContent).toMatch(/name|when|Write at least|Choose/);
    await type(document.getElementById("skill-name") as HTMLInputElement, "Our Tone");
    const area = async (id: string, v: string) => {
      const el = document.getElementById(id) as HTMLTextAreaElement;
      const set = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!;
      await act(async () => { set.call(el, v); el.dispatchEvent(new Event("input", { bubbles: true })); });
    };
    await area("skill-description", "Whenever words are written for customers.");
    await area("skill-body", "- Write headlines in sentence case.\n- Never use exclamation marks.\n- Keep sentences short and plain, and say what the button does.");
    const sel = document.getElementById("skill-category") as HTMLSelectElement;
    await act(async () => {
      const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value")!.set!;
      set.call(sel, "content"); sel.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(save().disabled).toBe(false);
    await act(async () => { save().click(); });
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    const call = apiPost.mock.calls.find((c) => c[0] === "/api/orgs/org_x/skills");
    expect(call).toBeTruthy();
    expect((call![1] as any).name).toBe("Our Tone");
    expect((call![1] as any).category).toBe("content");
    expect(container.textContent).toContain("Our Tone");
  });

  it("switching one on for every app asks first when it overlaps one already on for every app", async () => {
    const base = catalogue(true);
    base.skills[0] = { ...base.skills[0], clashes: [{ ref: "library:copywriting", name: "Copywriting", why: "Copywriting covers the same ground" }] } as any;
    apiGet.mockResolvedValue(base);
    await renderPage();
    const sw = container.querySelector('button[role="switch"][aria-label="Use SEO Audit in all apps"]') as HTMLButtonElement;
    await act(async () => { sw.click(); });
    expect(apiPut).not.toHaveBeenCalled();
    expect(document.querySelector('[data-testid="replace-dialog"]')?.textContent).toContain("Copywriting");
    expect(document.querySelector('[data-testid="replace-dialog"]')?.textContent).toContain("every app");
    await act(async () => { (document.querySelector('[data-testid="replace-confirm"]') as HTMLButtonElement).click(); });
    expect(apiPut).toHaveBeenCalledWith("/api/orgs/org_x/skills/library/seo-audit/use", { on: true, replace: ["library:copywriting"] });
  });
});
