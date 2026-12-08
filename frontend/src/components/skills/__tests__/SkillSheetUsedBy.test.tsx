/** The skill sheet says which build stages read a skill, or that only Smith applies it. */
import { describe, it, expect, afterEach, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
if (typeof window !== "undefined" && !window.matchMedia) {
  window.matchMedia = ((q: string) => ({ matches: false, media: q, onchange: null, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; } })) as unknown as typeof window.matchMedia;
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

vi.mock("@/lib/api", () => ({ api: { get: async () => ({ body: "text" }) } }));

import { SkillSheet } from "@/components/skills/SkillSheet";

const skill = (extra: any = {}) => ({
  ref: "library:x", slug: "x", source: "library", name: "X", summary: "s", description: "", category: "design",
  category_name: "Design & UI", tags: [], author: "a", license: "MIT", source_url: "", source_ref: "", size: 1, files: [],
  on_for_org: false, ...extra,
});

let root: Root | null = null;
afterEach(() => { act(() => root?.unmount()); root = null; document.body.innerHTML = ""; });

function show(s: any) {
  const el = document.createElement("div");
  document.body.appendChild(el);
  root = createRoot(el);
  act(() => {
    root!.render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <SkillSheet orgId="o" skill={s} open onOpenChange={() => {}} />
      </QueryClientProvider>,
    );
  });
  return document.querySelector('[data-testid="skill-used-by"]')?.textContent ?? "";
}

describe("SkillSheet: used by", () => {
  it("names the stages that read the skill", () => {
    const t = show(skill({ applies_to: ["Art direction: the look", "Page code: the React"] }));
    expect(t).toContain("Art direction");
    expect(t).toContain("Page code");
  });
  it("says Smith only when no build stage reads it", () => {
    expect(show(skill({ applies_to: [] }))).toMatch(/Smith only/);
    expect(show(skill())).toMatch(/Smith only/);
  });
});
