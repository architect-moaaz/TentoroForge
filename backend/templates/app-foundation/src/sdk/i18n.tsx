"use client";
/**
 * The interface's language — one choice for the whole application.
 *
 * `@/lib/languages` is projected from the Blueprint (`product.locale` and
 * `product.languages`). The frame holds the one switch (`LanguageSwitch`);
 * every page reads the choice through `useT()` and writes each string in
 * every language: `t({ en: "Orders", hi: "ऑर्डर" })`. Before this, a page
 * that was asked for two languages rolled its own toggle, and no two pages
 * agreed (Test2, 2026-09-28).
 *
 * The choice is kept in a cookie (and browser storage, where it is allowed),
 * set on <html lang dir> so the script's font and the text direction follow,
 * and announced to every mounted page at once.
 */
import * as React from "react";
import { LANGUAGES, PRIMARY } from "@/lib/languages";
// A text shown later, marked where it is written (`@/sdk/words`); here too, for a client page.
export { toShow } from "./words";

const COOKIE = "forge-lang";
const EVENT = "forge-lang-change";

export type Text = string | Record<string, string>;

function base(tag: string): string {
  return String(tag || "").replace("_", "-").split("-")[0].toLowerCase();
}

function known(tag: string | null | undefined): string | null {
  if (!tag) return null;
  const hit = LANGUAGES.find((l) => l.tag === tag) ?? LANGUAGES.find((l) => base(l.tag) === base(tag));
  return hit ? hit.tag : null;
}

function stored(): string | null {
  try {
    const m = document.cookie.match(new RegExp(`(?:^|; )${COOKIE}=([^;]*)`));
    if (m) return decodeURIComponent(m[1]);
  } catch { /* cookies refused */ }
  try {
    return window.localStorage.getItem(COOKIE);
  } catch {
    return null;
  }
}

function apply(tag: string): void {
  const lang = LANGUAGES.find((l) => l.tag === tag);
  document.documentElement.lang = tag;
  document.documentElement.dir = lang?.dir ?? "ltr";
}

/** The language a string is shown in: the chosen one, else the primary, else any. */
export function pick(text: Text, lang: string): string {
  if (typeof text === "string") return text;
  return text[lang] ?? text[base(lang)] ?? text[PRIMARY] ?? text[base(PRIMARY)] ?? Object.values(text)[0] ?? "";
}

export function useLanguage(): { lang: string; setLang: (tag: string) => void; languages: typeof LANGUAGES } {
  // The server and the first render agree on the primary language; the stored
  // choice is read after mount, so hydration never sees two texts.
  const [lang, setState] = React.useState<string>(PRIMARY);
  React.useEffect(() => {
    const chosen = known(stored());
    if (chosen && chosen !== PRIMARY) {
      setState(chosen);
      apply(chosen);
    }
    const on = (e: Event) => setState(String((e as CustomEvent).detail || PRIMARY));
    window.addEventListener(EVENT, on);
    return () => window.removeEventListener(EVENT, on);
  }, []);
  const setLang = React.useCallback((tag: string) => {
    const next = known(tag) ?? PRIMARY;
    try {
      document.cookie = `${COOKIE}=${encodeURIComponent(next)}; path=/; max-age=31536000; samesite=lax`;
    } catch { /* cookies refused: this visit only */ }
    try {
      window.localStorage.setItem(COOKIE, next);
    } catch { /* storage refused */ }
    apply(next);
    window.dispatchEvent(new CustomEvent(EVENT, { detail: next }));
  }, []);
  return { lang, setLang, languages: LANGUAGES };
}

// THE APP'S WORDS. A drawn screen (`services/drawn`) shows its words as
// they were drawn, in the language they were drawn in: the DITANS sidebar,
// headings and labels stayed English when the person chose Arabic
// (wzml1sa6, 2026-10-31). `product.words` holds them in each other language,
// projected to `public/words/<tag>.json`; `DrawnWords` shows every text of the
// page in the chosen language — each text, and each attribute read aloud or
// shown as a hint, is looked up as it is and again whenever the page changes
// it, and put back as drawn when the person switches back. A text the table
// does not hold (a name, a number, what a record says) is left as it is, and
// so is anything marked `translate="no"`.
const SPOKEN = ["placeholder", "title", "alt", "aria-label", "label"];
const SKIP = "script,style,textarea,code,pre,[translate='no'],[contenteditable='true'],[data-forge-sentence]";
const BASE_PATH = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/+$/, "");
const tables: Record<string, Promise<Record<string, string>>> = {};

function wordTable(tag: string): Promise<Record<string, string>> {
  // A table that could not be read is asked for again next time, not kept empty.
  const failed = () => { delete tables[tag]; return {}; };
  return (tables[tag] ??= fetch(`${BASE_PATH}/words/${encodeURIComponent(tag)}.json`)
    .then((r) => (r.ok ? r.json() : r.status === 404 ? {} : failed()))
    .catch(failed));
}

const squeeze = (s: string) => s.replace(/\s+/g, " ").trim();
// What a node said before it was given another language, and what it was given.
const drawnText = new WeakMap<Node, [string, string]>();
const drawnAttr = new WeakMap<Element, Record<string, [string, string]>>();

function said(drawn: string, words: Record<string, string> | null): string | null {
  const hit = words?.[squeeze(drawn)];
  if (!hit) return null;
  return (drawn.match(/^\s*/)?.[0] ?? "") + hit + (drawn.match(/\s*$/)?.[0] ?? "");
}

// React has not hydrated a streamed part yet: changing its text now would make
// it disagree with what the server sent. It is looked at again once it has.
function hydrated(el: Element | null): boolean {
  return !!el && Object.keys(el).some((k) => k.startsWith("__reactFiber$"));
}

// A CHOICE IS SENT AS DRAWN, WHATEVER IT SHOWS. An `<option>` with no `value`
// of its own is worth its text, so changing its text changed what the form
// sent: chosen in Arabic, a country was saved as "السعودية" and no longer
// equalled "Saudi Arabia" anywhere it was compared (review of #98). So a
// choice's text is never changed: its translation is shown as its `label`,
// which the browser shows in its place, and `option.value` — what a `<select>`,
// a `<datalist>` and React's controlled `<select value>` read — stays the text
// it was drawn with. A `label` the page set itself is translated as an attribute.
const givenLabel = new WeakMap<Element, string>();

function sayChoice(option: Element, words: Record<string, string> | null): void {
  const has = option.getAttribute("label");
  const mine = givenLabel.get(option);
  if (has !== null && has !== mine) return;                       // the page's own label (`sayAttrs`)
  const next = words?.[squeeze(option.textContent ?? "")];
  if (next) {
    givenLabel.set(option, next);
    if (has !== next) option.setAttribute("label", next);
  } else if (mine !== undefined) {
    givenLabel.delete(option);
    option.removeAttribute("label");
  }
}

function sayText(node: Node, words: Record<string, string> | null): void {
  const choice = node.parentElement?.closest("option");
  if (choice) return sayChoice(choice, words);
  const now = node.nodeValue ?? "";
  const kept = drawnText.get(node);
  const drawn = kept && now === kept[1] ? kept[0] : now;
  const next = said(drawn, words);
  if (next !== null) {
    drawnText.set(node, [drawn, next]);
    if (now !== next) node.nodeValue = next;
  } else if (kept && now === kept[1]) {
    drawnText.delete(node);
    node.nodeValue = drawn;
  }
}

function sayAttrs(el: Element, words: Record<string, string> | null): void {
  for (const name of SPOKEN) {
    const now = el.getAttribute(name);
    if (now === null || (name === "label" && givenLabel.get(el) === now)) continue;   // a choice's, given here
    const kept = drawnAttr.get(el)?.[name];
    const drawn = kept && now === kept[1] ? kept[0] : now;
    const next = said(drawn, words);
    const all = drawnAttr.get(el) ?? {};
    if (next !== null) {
      all[name] = [drawn, next];
      drawnAttr.set(el, all);
      if (now !== next) el.setAttribute(name, next);
    } else if (kept && now === kept[1]) {
      delete all[name];
      el.setAttribute(name, drawn);
    }
  }
}

/** True when part of the page was not hydrated yet and is to be looked at again. */
function sayAll(root: Element, words: Record<string, string> | null): boolean {
  let waiting = false;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
    acceptNode: (n) => n.nodeType === Node.ELEMENT_NODE && (n as Element).matches(SKIP)
      ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT,
  });
  for (let n: Node | null = walker.currentNode; n; n = walker.nextNode()) {
    if (n.nodeType === Node.TEXT_NODE) {
      if (hydrated(n.parentElement)) sayText(n, words);
      else if (n.nodeValue?.trim()) waiting = true;
    } else if (hydrated(n as Element)) {
      sayAttrs(n as Element, words);
    }
  }
  return waiting;
}

// ONE WATCHER FOR THE PAGE. The table is every app's now, not a drawn one's
// alone (App settings → Languages, 2026-12-28): the frame's switch, the public
// frame, the drawn frame and the sign-in forms each mount `DrawnWords`, and a
// page may show several of them at once. They share one watcher for the
// chosen language; the last to go stops it.
let watcher: { lang: string; stop: () => void } | null = null;
// The language each mounted `DrawnWords` asks for.
const holders = new Map<symbol, string>();
// Nothing was ever shown in another language: in the primary one there is nothing to put back.
let translated = false;

function startWatching(lang: string): () => void {
  let words: Record<string, string> | null = null;
  let live = true;
  let queued = 0;
  let waits = 0;   // half-second looks at a page still hydrating: 30s at most
  const again = (ms = 30) => {
    if (queued) return;
    queued = window.setTimeout(() => {
      queued = 0;
      // A part streamed in is hydrated without changing the page, so nothing
      // says when it is ready: while some is not, look again.
      if (live && sayAll(document.body, words) && ++waits < 60) again(500);
    }, ms);
  };
  const watch = new MutationObserver(() => again());
  (lang === PRIMARY ? Promise.resolve(null) : wordTable(lang)).then((table) => {
    if (!live) return;
    words = table && Object.keys(table).length ? table : null;
    if (!words && !translated) return;   // nothing to show, nothing to put back
    if (words) translated = true;
    if (sayAll(document.body, words)) again(500);
    watch.observe(document.body, { subtree: true, childList: true, characterData: true,
                                   attributes: true, attributeFilter: SPOKEN });
  });
  return () => {
    live = false;
    watch.disconnect();
    if (queued) window.clearTimeout(queued);
  };
}

// A frame that has just mounted still says the primary language, until its stored
// choice is read. It must not take the page from the ones already showing the
// chosen one: it did, and when it left again nothing watched the page, which
// stayed in the primary language until it was reloaded.
function settleWatcher(): void {
  const asked = [...holders.values()];
  const lang = asked.find((l) => l !== PRIMARY) ?? asked[0];
  if (watcher?.lang === lang) return;
  watcher?.stop();
  watcher = lang === undefined ? null : { lang, stop: startWatching(lang) };
}

function holdWatcher(lang: string): () => void {
  const me = Symbol("words");
  holders.set(me, lang);
  settleWatcher();
  return () => {
    holders.delete(me);
    settleWatcher();
  };
}

/** Every text of the page in the chosen language, from the app's word table. */
export function DrawnWords() {
  const { lang } = useLanguage();
  React.useEffect(() => holdWatcher(lang), [lang]);
  return null;
}

// A SENTENCE WITH A NAME OR A VALUE IN IT. "If {email} has an account here, …"
// was written as text around `{sentTo}`, so the table saw pieces — "If", "has an
// account here, …" — that no translation can put in another language's order,
// and the pieces stayed English in a right-to-left page. `<Sentence>` keeps the
// whole sentence as one text with a place for each value, listed as it is
// written (`words.mjs`), translated as a whole, and the values put in their
// places; each value is set apart (`<bdi>`) so a name or an address keeps its
// own direction inside the other language. A translation that lost a place is
// not shown: the sentence stays in the app's own language (and the Languages
// page does not save one, `app_languages.set_words`).
const PLACE = /\{(\w+)\}/g;

function placesOf(text: string): string[] {
  return [...text.matchAll(PLACE)].map((m) => m[1]).sort();
}

export function Sentence({ text, ...values }: { text: string } & Record<string, React.ReactNode>) {
  const { lang } = useLanguage();
  const [table, setTable] = React.useState<Record<string, string> | null>(null);
  React.useEffect(() => {
    if (lang === PRIMARY) { setTable(null); return; }
    let live = true;
    wordTable(lang).then((t) => { if (live) setTable(t); });
    return () => { live = false; };
  }, [lang]);
  const own = squeeze(text);
  const theirs = table?.[own];
  const said = theirs && placesOf(theirs).join() === placesOf(own).join() ? theirs : own;
  const parts: React.ReactNode[] = [];
  let at = 0;
  for (const m of said.matchAll(PLACE)) {
    parts.push(said.slice(at, m.index));
    parts.push(<bdi key={parts.length}>{values[m[1]] ?? m[0]}</bdi>);
    at = (m.index ?? 0) + m[0].length;
  }
  parts.push(said.slice(at));
  return <span data-forge-sentence="">{parts}</span>;
}

/** `const t = useT(); t({ en: "Save", hi: "सहेजें" })` — what the page says in
 *  the chosen language. The page's own wins: the app's word table
 *  (`DrawnWords`) fills only the text a page shows untranslated, so a page's
 *  words never change under it (review of #98). */
export function useT(): (text: Text) => string {
  const { lang } = useLanguage();
  return React.useCallback((text: Text) => pick(text, lang), [lang]);
}

function nameOf(tag: string): string {
  try {
    const own = new Intl.DisplayNames([tag], { type: "language" }).of(tag);
    if (own) return own.charAt(0).toLocaleUpperCase(tag) + own.slice(1);
  } catch { /* an engine without DisplayNames */ }
  return tag.toUpperCase();
}

/** The application's one language switch. Nothing when there is one language. */
export function LanguageSwitch({ className }: { className?: string }) {
  const { lang, setLang, languages } = useLanguage();
  if (languages.length < 2) return null;
  // Wherever a person can switch, the page's words follow: the menu, the
  // headings and buttons the app's word table holds (`DrawnWords`).
  return (
    <>
    <DrawnWords />
    <div role="group" aria-label="Language" className={["inline-flex items-center gap-0.5 rounded-md border border-border p-0.5", className].filter(Boolean).join(" ")}>
      {languages.map((l) => (
        <button
          key={l.tag}
          type="button"
          lang={l.tag}
          dir={l.dir}
          // Each language says its own name in its own script ("English",
          // "العربية"): the page's word table translates every other text,
          // and "English" read in Arabic left the person no way to find their
          // own language (DITANS QA 4F70).
          translate="no"
          aria-pressed={l.tag === lang}
          onClick={() => setLang(l.tag)}
          className={
            "rounded px-2 py-1 text-xs font-medium transition-colors "
            + (l.tag === lang ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:bg-muted")
          }
        >
          {nameOf(l.tag)}
        </button>
      ))}
    </div>
    </>
  );
}
