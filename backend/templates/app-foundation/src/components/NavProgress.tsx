"use client";
// THE PAGE IS COMING: a loading bar across the top of the window, in the root layout of every app.
// A menu click in a drawn shell showed nothing for ~1.4 s and then the whole page at once (DITANS, 2026-12-16): the
// shell navigates with router.push, nothing is prefetched, so the page's loading.tsx never had a chance to show.
// The bar starts the moment a person clicks a link to another page, a shell's menu moves (), or a button
// sends a process run or a save, and ends when the new page is on screen or the answer has come back. A run longer
// than a quarter of a second also shows the wait cursor. Nothing here changes what any page or button does.
// One bar per window: an app that mounts its own copy as well gets one bar, not two.
import * as React from "react";
import { usePathname, useSearchParams } from "next/navigation";

const BASE = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "");
const SAFETY_MS = 20000;
const WORK_EVENT = "forge:work";
const NAV_EVENT = "forge:nav";

/** For a shell whose menu moves with router.push (no link to click): say a page is on its way. */
export function startNav(href?: string | null) {
  if (typeof window === "undefined" || !href) return;
  let url: URL;
  try { url = new URL(href, location.href); } catch { return; }
  if (url.origin !== location.origin || (url.pathname === location.pathname && url.search === location.search)) return;
  window.dispatchEvent(new CustomEvent(NAV_EVENT, { detail: url.pathname + url.search }));
}

/** Once per window: a request the person waits for says so with a "forge:work" event (+1 on its way, −1 when back). */
function installFetchWatch() {
  const w = window as unknown as { __forgeWorkWatch?: boolean };
  if (w.__forgeWorkWatch) return;
  w.__forgeWorkWatch = true;
  const original = window.fetch.bind(window);
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    if (!isWork(input, init)) return original(input, init);
    window.dispatchEvent(new CustomEvent(WORK_EVENT, { detail: 1 }));
    try { return await original(input, init); }
    finally { window.dispatchEvent(new CustomEvent(WORK_EVENT, { detail: -1 })); }
  };
}

/** A same-site link to a different page, opened in this tab. */
function navTarget(e: MouseEvent): string | null {
  if (e.defaultPrevented && !(e.target as Element | null)?.closest?.("a[href]")) return null;
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return null;
  const a = (e.target as Element | null)?.closest?.("a[href]") as HTMLAnchorElement | null;
  if (!a || a.target === "_blank" || a.hasAttribute("download")) return null;
  let url: URL;
  try { url = new URL(a.href, location.href); } catch { return null; }
  if (url.origin !== location.origin) return null;
  if (url.pathname === location.pathname && url.search === location.search) return null; // same page or a #section
  return url.pathname + url.search;
}

/** A request whose answer the person is waiting for: a process run, a save, an upload. */
function isWork(input: RequestInfo | URL, init?: RequestInit): boolean {
  const method = (init?.method ?? (typeof input === "object" && "method" in input ? (input as Request).method : "GET")).toUpperCase();
  const url = typeof input === "string" ? input : input instanceof URL ? input.href : (input as Request).url;
  let path = url;
  try { path = new URL(url, location.href).pathname; } catch { /* relative */ }
  if (BASE && path.startsWith(BASE)) path = path.slice(BASE.length);
  if (path.startsWith("/api/workflows/")) return true;
  return method !== "GET" && method !== "HEAD" && (path.startsWith("/api/data/") || path.startsWith("/api/files") || path.startsWith("/api/documents"));
}

export function NavProgress() {
  // one bar per window, whichever copy mounted first
  const [mine, setMine] = React.useState(false);
  React.useEffect(() => {
    const w = window as unknown as { __forgeNavBar?: boolean };
    if (w.__forgeNavBar) return;
    w.__forgeNavBar = true; setMine(true);
    return () => { w.__forgeNavBar = false; };
  }, []);
  const pathname = usePathname();
  const search = useSearchParams();
  const [shown, setShown] = React.useState(false);
  const [width, setWidth] = React.useState(0);
  const nav = React.useRef(false);
  const work = React.useRef(0);
  const timers = React.useRef<number[]>([]);

  const clear = () => { timers.current.forEach((t) => window.clearTimeout(t)); timers.current = []; };
  const start = React.useCallback(() => {
    clear();
    setShown(true); setWidth(8);
    // creep towards 90 % — it never claims to be done before the page is
    timers.current.push(window.setTimeout(() => setWidth(35), 120));
    timers.current.push(window.setTimeout(() => setWidth(60), 700));
    timers.current.push(window.setTimeout(() => setWidth(80), 2000));
    timers.current.push(window.setTimeout(() => setWidth(90), 5000));
    timers.current.push(window.setTimeout(() => { nav.current = false; work.current = 0; finish(); }, SAFETY_MS));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const finish = React.useCallback(() => {
    if (nav.current || work.current > 0) return;
    clear();
    setWidth(100);
    timers.current.push(window.setTimeout(() => { setShown(false); setWidth(0); }, 220));
    document.documentElement.style.removeProperty("cursor");
  }, []);

  // a click on a link to another page
  React.useEffect(() => {
    const onClick = (e: MouseEvent) => { if (navTarget(e)) { nav.current = true; start(); } };
    const onPop = () => { nav.current = true; start(); };
    const onNav = () => { nav.current = true; start(); };
    document.addEventListener("click", onClick, true);
    window.addEventListener("popstate", onPop);
    window.addEventListener(NAV_EVENT, onNav);
    return () => { document.removeEventListener("click", onClick, true); window.removeEventListener("popstate", onPop); window.removeEventListener(NAV_EVENT, onNav); };
  }, [start]);

  // the new page is on screen
  React.useEffect(() => { if (nav.current) { nav.current = false; finish(); } }, [pathname, search, finish]);

  // a process run or a save the person is waiting for (the window's fetch tells every bar on the page, see below)
  React.useEffect(() => {
    installFetchWatch();
    let late: number | undefined;
    const onWork = (e: Event) => {
      work.current = Math.max(0, work.current + ((e as CustomEvent<number>).detail ?? 0));
      if (work.current > 0) {
        if (late === undefined) late = window.setTimeout(() => { late = undefined; if (work.current > 0) { start(); document.documentElement.style.cursor = "progress"; } }, 250);
      } else {
        if (late !== undefined) { window.clearTimeout(late); late = undefined; }
        finish();
      }
    };
    window.addEventListener(WORK_EVENT, onWork);
    return () => { window.removeEventListener(WORK_EVENT, onWork); if (late !== undefined) window.clearTimeout(late); };
  }, [start, finish]);

  if (!mine) return null;
  return (
    <div aria-hidden="true" data-forge-nav-progress="" className="pointer-events-none fixed inset-x-0 top-0 z-[100] h-[3px]">
      <div className="h-full bg-primary"
        style={{ width: `${width}%`, opacity: shown ? 1 : 0, transition: `width ${width === 100 ? 180 : 600}ms ease-out, opacity 200ms ease` }} />
    </div>
  );
}

/** For the root layout (or a shell) to place once; useSearchParams needs a Suspense boundary in the App Router. */
export default function NavProgressBar() {
  return <React.Suspense fallback={null}><NavProgress /></React.Suspense>;
}
