/**
 * App settings → Languages: a language is added and saved; the words table
 * shows each word with its translation, marks the missing ones, filters and
 * saves what was typed; the AI translation says how many words it will send
 * before it starts.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

let view: any;
let words: any;
const calls: [string, string, unknown][] = [];

vi.mock("@/lib/api", () => ({
  authFetch: async () => new Response("en,ar\n", { headers: { "content-disposition": 'attachment; filename="x.csv"' } }),
  api: {
    get: async (u: string) => (u.endsWith("/words") ? words : view),
    put: async (u: string, b: any) => {
      calls.push(["PUT", u, b]);
      view = { ...view, primary: { tag: b.primary, dir: "ltr" },
               languages: b.others.map((t: string) => ({ tag: t, dir: t === "ar" ? "rtl" : "ltr" })),
               words: { total: 3, missing: Object.fromEntries(b.others.map((t: string) => [t, 3])) } };
      return { ...view, said: "Written in en; can also be shown in ar." };
    },
    patch: async (u: string, b: any) => {
      calls.push(["PATCH", u, b]);
      words = { ...words, rows: words.rows.map((r: any) => (b.changes[r.source] !== undefined ? { ...r, text: b.changes[r.source] } : r)) };
      return { said: "1 ar translation saved." };
    },
    post: async (u: string, b: any) => {
      calls.push(["POST", u, b]);
      view = { ...view, job: { state: "running", languages: ["ar"], words: 1, counts: { ar: 1 }, said: "", started: 1 } };
      return { job: view.job };
    },
  },
}));

import { LanguagesSection } from "../LanguagesSection";

let root: Root;
let host: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 10; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const render = async () => {
  await act(async () => {
    root.render(<QueryClientProvider client={new QueryClient()}><LanguagesSection projectId="p1" /></QueryClientProvider>);
  });
  await flush();
};
const buttonNamed = (text: string) =>
  [...host.querySelectorAll("button")].find((b) => b.textContent?.trim().startsWith(text)) as HTMLButtonElement;
const click = async (el: Element) => { await act(async () => { (el as HTMLElement).click(); }); await flush(); };
const setValue = async (el: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement, value: string) => {
  await act(async () => {
    const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype
      : el instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value")!.set!.call(el, value);
    el.dispatchEvent(new Event(el instanceof HTMLSelectElement ? "change" : "input", { bubbles: true }));
  });
  await flush();
};

beforeEach(() => {
  calls.length = 0;
  view = { primary: { tag: "en", dir: "ltr" }, languages: [], max: 12, words: { total: 3, missing: {} }, problem: "", job: null };
  words = {
    tag: "ar", primary: "en", total: 3, missing: 1,
    rows: [
      { source: "Orders", where: ["/orders"], text: "", page: "الطلبات" },
      { source: "No orders yet", where: ["/orders"], text: "", page: "" },
      { source: "Customers", where: ["Menu and frame"], text: "العملاء", page: "" },
      { source: "Save", where: ["/orders", "Built-in parts"], text: "", page: "حفظ", shared: true },
    ],
  };
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); });

describe("LanguagesSection", () => {
  it("adds a language and saves it as the app's", async () => {
    await render();
    expect(host.textContent).toContain("No other language");
    expect(buttonNamed("Save languages").disabled).toBe(true);
    await setValue(host.querySelector('select[aria-label="Add a language"]') as HTMLSelectElement, "ar");
    expect(host.textContent).toContain("right to left");
    await click(buttonNamed("Save languages"));
    expect(calls).toContainEqual(["PUT", "/api/projects/p1/languages", { primary: "en", others: ["ar"] }]);
    // Saved: the words appear for the new language.
    expect(host.textContent).toContain("Every word the app shows");
    expect(host.querySelector('textarea[aria-label="ar for No orders yet"]')).not.toBeNull();
  });

  it("shows each word, marks the missing, filters and saves what was typed", async () => {
    view = { ...view, languages: [{ tag: "ar", dir: "rtl" }], words: { total: 3, missing: { ar: 1 } } };
    await render();
    expect(host.textContent).toContain("1 of 3 missing");
    // A word the page translates itself: shown, read-only — the page's own wins.
    expect(host.querySelector('textarea[aria-label="ar for Orders"]')).toBeNull();
    const orders = host.querySelector('[aria-label="ar for Orders"]') as HTMLElement;
    expect(orders.textContent).toBe("الطلبات");
    expect(orders.getAttribute("dir")).toBe("rtl");
    expect(host.textContent).toContain("The page translates this itself. To change it, ask Smith to edit the page.");
    // A word one page translates and another shows as it is: still edited here, and said so.
    const save = host.querySelector('textarea[aria-label="ar for Save"]') as HTMLTextAreaElement;
    expect(save).not.toBeNull();
    expect(save.value).toBe("");
    expect(host.textContent).toContain("Some pages translate this themselves (“حفظ”)");

    await click(host.querySelector('input[type="checkbox"]')!);      // missing only: the plain word and the shared one
    expect(host.querySelectorAll("tbody tr").length).toBe(2);
    await click(host.querySelector('input[type="checkbox"]')!);
    await setValue(host.querySelector('input[aria-label="Search words"]') as HTMLInputElement, "cust");
    expect(host.querySelectorAll("tbody tr").length).toBe(1);
    await setValue(host.querySelector('input[aria-label="Search words"]') as HTMLInputElement, "");

    await setValue(host.querySelector('textarea[aria-label="ar for No orders yet"]') as HTMLTextAreaElement, "لا طلبات بعد");
    await click(buttonNamed("Save 1 change"));
    expect(calls).toContainEqual(["PATCH", "/api/projects/p1/languages/ar/words", { changes: { "No orders yet": "لا طلبات بعد" } }]);
  });

  it("says how many words the AI will translate before it starts", async () => {
    view = { ...view, languages: [{ tag: "ar", dir: "rtl" }], words: { total: 3, missing: { ar: 1 } } };
    await render();
    await click(buttonNamed("Translate 1 missing word with AI"));
    expect(host.textContent).toContain("Words that already have one are not sent and not changed");
    expect(calls.length).toBe(0);
    await click(buttonNamed("Translate"));
    expect(calls).toContainEqual(["POST", "/api/projects/p1/languages/translate", { language: "ar" }]);
    expect(host.textContent).toContain("Translating 1 word into ar");
  });
});
