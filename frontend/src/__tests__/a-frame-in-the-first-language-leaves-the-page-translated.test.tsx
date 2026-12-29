/**
 * A frame that comes and goes in the first language leaves the page translated.
 *
 * Every frame, drawn frame and sign-in form mounts the word table
 * (`DrawnWords`, the app template's `src/sdk/i18n.tsx`), and they share one
 * watcher of the page. A frame that has just mounted says the app's first
 * language until its stored choice is read; it took the page from the ones
 * showing the chosen language, and when it left again nothing watched the page:
 * new text stayed in the first language until a reload. Run here on the
 * template file itself, in a real React tree, so what is tested is what every
 * app ships.
 */
import * as React from "react";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// The template is the generated app's file: its `@/lib/languages` is the app's, so it is loaded by a path
// the type check does not follow (vitest.config gives it `app-template/languages.ts`).
const TEMPLATE = ["..", "..", "..", "backend", "templates", "app-foundation", "src", "sdk", "i18n"].join("/");
type I18n = {
  DrawnWords: () => null;
  useLanguage: () => { lang: string; setLang: (tag: string) => void };
};
const template = () => import(/* @vite-ignore */ TEMPLATE) as Promise<I18n>;

const TABLE = { Welcome: "أهلا", "New message": "رسالة جديدة", Menu: "القائمة" };

async function settle() {
  for (let i = 0; i < 6; i++) {
    await act(async () => { await new Promise((r) => setTimeout(r, 40)); });
  }
}

const roots: Root[] = [];
const hosts: HTMLDivElement[] = [];
function mount(): { root: Root; host: HTMLDivElement } {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  roots.push(root);
  hosts.push(host);
  return { root, host };
}

beforeEach(() => {
  vi.resetModules();
  document.cookie = "forge-lang=ar; path=/";
  window.localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(TABLE), { status: 200 })));
});

afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount());
  for (const host of hosts.splice(0)) host.remove();
  document.cookie = "forge-lang=; path=/; max-age=0";
  vi.unstubAllGlobals();
});

describe("the page in another language", () => {
  it("is still watched after a frame came and went in the first language", async () => {
    const { DrawnWords, useLanguage } = await template();
    let switchTo: (tag: string) => void = () => {};
    function Page({ lines }: { lines: string[] }) {
      const { setLang } = useLanguage();
      switchTo = setLang;
      return (<><DrawnWords />{lines.map((l, i) => <p key={i}>{l}</p>)}</>);
    }
    const page = mount();
    act(() => page.root.render(<Page lines={["Welcome"]} />));
    await settle();
    expect(page.host.textContent).toBe("أهلا");

    // A frame mounts before its stored choice can be read, so it says the first language, and leaves.
    document.cookie = "forge-lang=; path=/; max-age=0";
    const frame = mount();
    act(() => frame.root.render(<nav><DrawnWords /><span>Menu</span></nav>));
    await settle();
    document.cookie = "forge-lang=ar; path=/";
    act(() => frame.root.unmount());
    await settle();

    // New text on the page is still shown in the chosen language.
    act(() => page.root.render(<Page lines={["Welcome", "New message"]} />));
    await settle();
    expect(Array.from(page.host.querySelectorAll("p")).map((p) => p.textContent)).toEqual(["أهلا", "رسالة جديدة"]);

    // And the person can still take the page back to the first language.
    act(() => switchTo("en"));
    await settle();
    expect(Array.from(page.host.querySelectorAll("p")).map((p) => p.textContent)).toEqual(["Welcome", "New message"]);
  });
});
