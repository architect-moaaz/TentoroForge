/**
 * A sentence with a value in it is translated whole (review of #98).
 *
 * The app template's `<Sentence>` (backend/templates/app-foundation/src/sdk/i18n.tsx)
 * shows "If {email} has an account here…" from the word table as ONE text, each
 * value in its place and set apart (`<bdi>`); the page-wide word table leaves its
 * pieces alone; a translation that lost a place is not shown. Run on the template
 * file itself, in a real React tree.
 */
import * as React from "react";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const TEMPLATE = ["..", "..", "..", "backend", "templates", "app-foundation", "src", "sdk", "i18n"].join("/");
type Props = { text: string } & Record<string, React.ReactNode>;
type I18n = {
  DrawnWords: () => null;
  Sentence: (p: Props) => React.ReactElement;
  useLanguage: () => { lang: string; setLang: (tag: string) => void };
  toShow: (t: string) => string;
};
const template = () => import(/* @vite-ignore */ TEMPLATE) as Promise<I18n>;

const TABLE: Record<string, string> = {
  "If {email} has an account here, a code is on its way.": "إذا كان لدى {email} حساب هنا، فالرمز في طريقه إليك.",
  "For {email} on {app}.": "لـ {email}",                 // lost {app}: not shown
  "Choose {action}.": "اختر {action}.",
  "Add to Home Screen": "إضافة إلى الشاشة الرئيسية",
  If: "إذا",                                               // a piece someone filled: never applied inside a sentence
};

async function settle() {
  for (let i = 0; i < 6; i++) await act(async () => { await new Promise((r) => setTimeout(r, 40)); });
}

let root: Root;
let host: HTMLDivElement;

beforeEach(() => {
  vi.resetModules();
  document.cookie = "forge-lang=ar; path=/";
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(TABLE), { status: 200 })));
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  document.cookie = "forge-lang=; path=/; max-age=0";
  vi.unstubAllGlobals();
});

describe("a sentence with a value", () => {
  it("is shown whole in the other language, values in their places and set apart", async () => {
    const { DrawnWords, Sentence, useLanguage, toShow } = await template();
    let switchTo: (tag: string) => void = () => {};
    function Page() {
      switchTo = useLanguage().setLang;
      return (
        <>
          <DrawnWords />
          <p id="a"><Sentence text="If {email} has an account here, a code is on its way." email="sam@example.com" /></p>
          <p id="b"><Sentence text="For {email} on {app}." email={<b>sam@example.com</b>} app="Corner Shop" /></p>
          <p id="c"><Sentence text="Choose {action}." action={<strong><Sentence text="Add to Home Screen" /></strong>} /></p>
          <p id="d">{toShow("If")}</p>
        </>
      );
    }
    act(() => root.render(<Page />));
    await settle();
    const text = (id: string) => host.querySelector(`#${id}`)!.textContent;
    expect(text("a")).toBe("إذا كان لدى sam@example.com حساب هنا، فالرمز في طريقه إليك.");
    expect(host.querySelector("#a bdi")!.textContent).toBe("sam@example.com");
    expect(text("b")).toBe("For sam@example.com on Corner Shop.");              // the translation lost {app}
    expect(host.querySelector("#b bdi b")).not.toBeNull();
    expect(text("c")).toBe("اختر إضافة إلى الشاشة الرئيسية.");                    // a fixed value translated as itself
    expect(text("d")).toBe("إذا");                                                // a kept text is translated where shown

    act(() => switchTo("en"));
    await settle();
    expect(text("a")).toBe("If sam@example.com has an account here, a code is on its way.");
    expect(text("c")).toBe("Choose Add to Home Screen.");
    expect(text("d")).toBe("If");
  });
});
