/**
 * A choice is sent as drawn, whatever language it is shown in (review of #98).
 *
 * The generated app's word table (`DrawnWords`, the app template's
 * `src/sdk/i18n.tsx`) changed the text of every node it translated. An
 * `<option>` with no `value` of its own is worth its text, so a country chosen
 * in Arabic was sent — and saved — in Arabic, and stopped equalling the English
 * name every comparison used. Run here on the template file itself, in a real
 * React tree, so what is tested is what every app ships.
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

const TABLE = { "Saudi Arabia": "السعودية", Qatar: "قطر", "Choose a country": "اختر بلدا", Oman: "عُمان", Cities: "المدن" };

async function settle() {
  for (let i = 0; i < 6; i++) {
    await act(async () => { await new Promise((r) => setTimeout(r, 40)); });
  }
}

let root: Root;
let host: HTMLDivElement;

beforeEach(() => {
  vi.resetModules();
  document.cookie = "forge-lang=ar; path=/";
  window.localStorage.clear();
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

describe("a choice in another language", () => {
  it("is shown translated and sent as drawn, by a controlled select, a form and a datalist", async () => {
    const { DrawnWords } = await template();
    const saved: string[] = [];
    function Form({ choices }: { choices: string[] }) {
      const [country, setCountry] = React.useState("Saudi Arabia");
      return (
        <form>
          <DrawnWords />
          <select name="country" value={country} onChange={(e) => { setCountry(e.target.value); saved.push(e.target.value); }}>
            {choices.map((c, i) => <option key={i}>{c}</option>)}
          </select>
          <select name="own" defaultValue="QA"><option value="QA">Qatar</option></select>
          <select name="labelled"><optgroup label="Cities"><option label="Choose a country">x</option></optgroup></select>
          <input list="countries" name="typed" />
          <datalist id="countries"><option>Oman</option></datalist>
        </form>
      );
    }
    act(() => root.render(<Form choices={["Saudi Arabia", "Qatar"]} />));
    await settle();

    const select = host.querySelector<HTMLSelectElement>("select[name=country]")!;
    const [sa, qa] = Array.from(select.options);
    expect(sa.label).toBe("السعودية");
    expect(sa.textContent).toBe("Saudi Arabia");
    expect(sa.value).toBe("Saudi Arabia");
    expect(select.value).toBe("Saudi Arabia");

    act(() => { select.value = "Qatar"; select.dispatchEvent(new Event("change", { bubbles: true })); });
    await settle();
    expect(saved).toEqual(["Qatar"]);
    expect(select.value).toBe("Qatar");
    expect(qa.label).toBe("قطر");

    const form = host.querySelector("form")!;
    expect(new FormData(form).get("country")).toBe("Qatar");
    expect(new FormData(form).get("own")).toBe("QA");
    const own = host.querySelector<HTMLSelectElement>("select[name=own]")!.options[0];
    expect(own.value).toBe("QA");
    expect(own.label).toBe("قطر");

    const labelled = host.querySelector<HTMLSelectElement>("select[name=labelled]")!;
    expect(labelled.options[0].label).toBe("اختر بلدا");                 // the page's own label, translated
    expect(labelled.querySelector("optgroup")!.label).toBe("المدن");

    const listed = host.querySelector<HTMLOptionElement>("#countries option")!;
    expect(listed.value).toBe("Oman");
    expect(listed.label).toBe("عُمان");

    // The choices change in place (keyed by position): the label follows, the value is the new text.
    act(() => root.render(<Form choices={["Qatar", "Oman"]} />));
    await settle();
    expect(Array.from(select.options).map((o) => [o.value, o.label])).toEqual([["Qatar", "قطر"], ["Oman", "عُمان"]]);
    expect(select.value).toBe("Qatar");
  });

  it("is put back as drawn when the person switches back", async () => {
    const { DrawnWords, useLanguage } = await template();
    let switchTo: (tag: string) => void = () => {};
    function Page() {
      const { setLang } = useLanguage();
      switchTo = setLang;
      return (<><DrawnWords /><select><option>Saudi Arabia</option><option label="Choose a country">x</option></select><p>Qatar</p></>);
    }
    act(() => root.render(<Page />));
    await settle();
    const [sa, own] = Array.from(host.querySelectorAll("option"));
    expect([sa.label, own.label, host.querySelector("p")!.textContent]).toEqual(["السعودية", "اختر بلدا", "قطر"]);
    act(() => switchTo("en"));
    await settle();
    expect(sa.hasAttribute("label")).toBe(false);
    expect(sa.label).toBe("Saudi Arabia");
    expect(own.getAttribute("label")).toBe("Choose a country");
    expect(host.querySelector("p")!.textContent).toBe("Qatar");
  });
});
