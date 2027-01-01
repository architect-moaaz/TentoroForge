/**
 * App settings → SEO: the chosen page is previewed as a search result and a
 * shared link in the app's title shape; a page behind sign-in says why it is
 * not listed; a save sends the settings and every page's own.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

let state: any;
const puts: [string, any][] = [];

vi.mock("@/lib/api", () => ({
  api: {
    get: async () => state,
    put: async (url: string, body: any) => { puts.push([url, body]); return { ...state, said: "Search and sharing settings saved." }; },
  },
}));

import { SeoSection, clip, shownTitle } from "../SeoSection";

let root: Root;
let host: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 10; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };

const setValue = (el: HTMLInputElement | HTMLTextAreaElement, value: string) => {
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, "value")!.set!.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
};

beforeEach(() => {
  puts.length = 0;
  state = {
    settings: {
      titleTemplate: "", description: "", keywords: [], image: "", favicon: "", siteUrl: "https://shop.example.com",
      index: true, verification: { google: "", bing: "", yandex: "", other: [] }, headTags: [],
    },
    pages: [
      { page: "PAGE-002", name: "Products", route: "/products", public: true, shownTitle: "Products · Corner Shop",
        listed: true, whyNot: "", settings: {} },
      { page: "PAGE-004", name: "Orders", route: "/orders", public: false, shownTitle: "Orders · Corner Shop",
        listed: false, whyNot: "Behind sign-in: search engines cannot open it.", settings: {} },
    ],
    defaults: { name: "Corner Shop", description: "Fresh food, delivered.", titleTemplate: "%s · Corner Shop" },
    schemaTypes: ["WebPage", "CollectionPage"],
  };
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); });

const mount = async () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  await act(async () => { root.render(<QueryClientProvider client={qc}><SeoSection projectId="p1" /></QueryClientProvider>); });
  await flush();
};

describe("SEO settings", () => {
  it("puts a page's title in the app's shape", () => {
    expect(shownTitle("", "Products", "Corner Shop")).toBe("Products · Corner Shop");
    expect(shownTitle("%s | Shop", "Products", "Corner Shop")).toBe("Products | Shop");
    expect(shownTitle("%s | Shop", "Corner Shop", "Corner Shop")).toBe("Corner Shop");
    expect(clip("abcdef", 4)).toBe("abc…");
  });

  it("previews the first public page as a search result and a shared link", async () => {
    await mount();
    const result = host.querySelector('[aria-label="Search result preview"]')!;
    expect(result.textContent).toContain("Products · Corner Shop");
    expect(result.textContent).toContain("shop.example.com/products");
    expect(result.textContent).toContain("Fresh food, delivered.");
    expect(host.querySelector('[aria-label="Shared link preview"]')!.textContent).toContain("No picture");
  });

  it("says why a page behind sign-in is not listed", async () => {
    await mount();
    const pick = host.querySelector('select[aria-label="Page to preview"]') as HTMLSelectElement;
    await act(async () => { pick.value = "PAGE-004"; pick.dispatchEvent(new Event("change", { bubbles: true })); });
    expect(host.textContent).toContain("Not listed: Behind sign-in");
    expect(host.textContent).toContain("Behind sign-in");
  });

  it("saves the settings and a page's own title", async () => {
    await mount();
    const shape = host.querySelector('input[placeholder="%s · Corner Shop"]') as HTMLInputElement;
    await act(async () => { setValue(shape, "%s | Corner Shop"); });
    const products = Array.from(host.querySelectorAll("button[aria-expanded]")).find((b) => b.textContent?.includes("Products"))!;
    await act(async () => { (products as HTMLButtonElement).click(); });
    const title = host.querySelector('input[placeholder="Products"]') as HTMLInputElement;
    await act(async () => { setValue(title, "All products"); });
    expect(host.querySelector('[aria-label="Search result preview"]')!.textContent).toContain("All products | Corner Shop");
    const save = Array.from(host.querySelectorAll("button")).find((b) => b.textContent === "Save")!;
    await act(async () => { save.click(); });
    await flush();
    expect(puts).toHaveLength(1);
    const [url, body] = puts[0];
    expect(url).toBe("/api/projects/p1/seo");
    expect(body.titleTemplate).toBe("%s | Corner Shop");
    expect(body.pages.find((p: any) => p.page === "PAGE-002").title).toBe("All products");
    expect(body.pages.find((p: any) => p.page === "PAGE-004").index).toBe(true);
    expect(host.textContent).toContain("Search and sharing settings saved.");
  });
});
