/**
 * App settings → Embeds: a public page becomes an iframe snippet for the side
 * chosen, with a live preview; a feed becomes a WordPress plugin download,
 * asked for without any key.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

let state: any;
let failures: unknown[] = [];
const fetches: [string, any][] = [];

vi.mock("@/lib/api", () => ({
  api: { get: async () => { if (failures.length) throw failures.shift(); return state; } },
  authFetch: async (url: string, init: any) => {
    fetches.push([url, init]);
    return new Response(new Blob(["zip"]), {
      status: 200, headers: { "content-disposition": 'attachment; filename="ditans-health-jobs-test.zip"' },
    });
  },
}));

import { EmbedsSection, iframeSnippet, pageUrl, readFailure } from "../EmbedsSection";

let root: Root;
let host: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 10; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };

beforeEach(() => {
  fetches.length = 0;
  failures = [];
  state = {
    app: "DITANS Health",
    sides: {
      test: { published: true, address: "https://wzml1sa6-test.vercel.app" },
      production: { published: true, address: "https://ditans-health.apps.tentoro.ai" },
    },
    pages: [
      { id: "PAGE-020", name: "Public Job Board", route: "/jobs", params: [] },
      { id: "PAGE-021", name: "Public Job Detail", route: "/jobs/[id]", params: ["id"] },
    ],
    feeds: [{
      name: "jobs", path: "/api/feeds/jobs", summary: "Open jobs.", params: ["q", "city", "page", "limit"],
      filters: ["city"], search: true, paging: true,
      layout: { title: "{title}", subtitle: "", facts: "", description: "description", tags: "", link: "url", footer: "" },
    }],
  };
  (URL as any).createObjectURL = vi.fn(() => "blob:x");
  (URL as any).revokeObjectURL = vi.fn();
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); });

const render = async () => {
  await act(async () => {
    root.render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><EmbedsSection projectId="p1" /></QueryClientProvider>);
  });
  await flush();
};
const snippet = () => host.querySelector("[data-embed-snippet]")!.textContent!;
const choose = async (el: HTMLSelectElement | HTMLInputElement, value: string) => {
  await act(async () => {
    const proto = el instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value")!.set!.call(el, value);
    el.dispatchEvent(new Event(el instanceof HTMLSelectElement ? "change" : "input", { bubbles: true }));
  });
};

describe("Embeds in App settings", () => {
  it("makes an iframe of a public page on the chosen side, and previews it", async () => {
    await render();
    expect(snippet()).toBe(iframeSnippet("https://wzml1sa6-test.vercel.app/jobs", "Public Job Board", "100%", 800));
    expect(host.querySelector("[data-embed-preview]")!.getAttribute("src")).toBe("https://wzml1sa6-test.vercel.app/jobs");
    const production = [...host.querySelectorAll('[role="radio"]')].find((b) => b.textContent === "Production") as HTMLButtonElement;
    await act(async () => { production.click(); });
    expect(snippet()).toContain('src="https://ditans-health.apps.tentoro.ai/jobs"');
  });

  it("fills a page's address parts and takes a height and a fixed width", async () => {
    await render();
    const [pageSelect] = [...host.querySelectorAll("select")] as HTMLSelectElement[];
    await choose(pageSelect, "/jobs/[id]");
    expect(host.textContent).toContain("Fill in id");
    const idInput = [...host.querySelectorAll("label")].find((l) => l.textContent?.startsWith("Which id"))!.querySelector("input")!;
    await choose(idInput, "job 7");
    await choose(host.querySelector('select[aria-label="Width"]') as HTMLSelectElement, "fixed");
    await choose(host.querySelector('input[aria-label="Width in pixels"]') as HTMLInputElement, "640");
    await choose(host.querySelector('input[aria-label="Height in pixels"]') as HTMLInputElement, "1200");
    expect(snippet()).toBe(iframeSnippet("https://wzml1sa6-test.vercel.app/jobs/job%207", "Public Job Detail", "640", 1200));
  });

  it("asks for the WordPress plugin for the side and layout chosen, with no key", async () => {
    const saved = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    await render();
    const download = [...host.querySelectorAll("button")].find((b) => b.textContent?.includes("Download the WordPress plugin"))!;
    expect(download.textContent).toContain("(Test)");
    await act(async () => { download.click(); });
    await flush();
    expect(fetches).toHaveLength(1);
    const [url, init] = fetches[0];
    expect(url).toMatch(/\/api\/projects\/p1\/embeds\/wordpress$/);
    const body = JSON.parse(init.body);
    expect(body).toEqual({ feed: "jobs", environment: "test", layout: state.feeds[0].layout, menus: ["city"], button: "" });
    expect(init.body).not.toMatch(/fk_|key/i);
    expect(saved).toHaveBeenCalledTimes(1);
    saved.mockRestore();
  });

  it("says what to do when a side is not published or the app has no feed", async () => {
    state.sides.production = { published: false, address: null };
    state.feeds = [];
    await render();
    expect(host.textContent).toContain("This app has no data feed yet.");
    const production = [...host.querySelectorAll('[role="radio"]')].find((b) => b.textContent?.startsWith("Production")) as HTMLButtonElement;
    await act(async () => { production.click(); });
    expect(host.textContent).toContain("Publish the app to Production first");
    expect(host.querySelector("[data-embed-snippet]")).toBeNull();
  });

  it("escapes what goes into the snippet", () => {
    expect(iframeSnippet('https://x.test/a?b="c"', "A <b> & C", "100%", 600))
      .toBe('<iframe src="https://x.test/a?b=&quot;c&quot;" title="A &lt;b> &amp; C" width="100%" height="600" style="border:0;max-width:100%" loading="lazy"></iframe>');
    expect(pageUrl("https://x.test/", "/r/[token]", { token: "a/b" })).toBe("https://x.test/r/a%2Fb");
  });

  it("says why it could not read the embeds, and tries again", async () => {
    failures = [new TypeError("Failed to fetch")];
    await render();
    const box = host.querySelector("[data-embeds-error]")!;
    expect(box.textContent).toContain("Forge could not be reached.");
    const again = [...box.querySelectorAll("button")].find((b) => b.textContent === "Try again")!;
    await act(async () => { again.click(); });
    await flush();
    expect(host.querySelector("[data-embeds-error]")).toBeNull();
    expect(host.querySelector("[data-embed-snippet]")).not.toBeNull();
  });

  it("names a rate limit and an ended sign-in", () => {
    expect(readFailure({ status: 429, message: "Too Many Requests" })).toContain("too many requests");
    expect(readFailure({ status: 401, message: "x" })).toContain("sign-in has ended");
    expect(readFailure({ status: 500, message: "x", detail: "The app's folder is missing." })).toBe("The app's folder is missing.");
  });
});
