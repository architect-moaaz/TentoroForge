// Look at, and use, every page of a running generated app — signed in. What
// the page reviewer (services/blueprint/page_review.py) judges from.
//
//   node page_shots.mjs <config.json>
//   config = { baseUrl, email, password, outDir, width?, height?, probe?,
//              states?, look?, pages: [{ id, route, entity?, cookies?, anonymous?, group? }] }
//
// `states: false` skips the empty and missing-record openings (Smith's
// `open_page` asks how ONE page behaves, not how it degrades). A page with
// `anonymous` is opened signed out.
//
// For each page:
//   * the page as it is — screenshot, HTTP status, every browser error;
//   * the page EMPTY (the reviewer's server reads no rows when the
//     `forge-review-empty` cookie is set) — does it say so, or crash;
//   * a record page on a record that does not exist — a 404, not a crash;
//   * with `probe`, every control clicked from a fresh load: what happened.
//
// A route with a `[param]` is opened on a real record: the first row of the
// page's entity, read through the app's own data API as the signed-in user —
// in the path (`/orders/[id]`) or in the query, where a screen opens a record
// in its panel (`/support?ticket=[ticket]`). Pages of one `group` are one
// screen opened at different places (a tab, a panel): a control already
// pressed in the group is not pressed again.
// Prints one JSON line: [{ id, route, url, landed, text, status, file, errors[], ms,
//                          tabs[], states: { empty?, missing? }, controls? }];
// a control that opened a dialog carries what it showed (`opened`).
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";

const cfg = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
fs.mkdirSync(cfg.outDir, { recursive: true });
// JOURNEY_HEADED=1 shows the window (slowMo lets a person follow the presses).
const headed = process.env.JOURNEY_HEADED === "1";
// --disable-dev-shm-usage: a container's /dev/shm is 64 MB and Chrome dies on a heavy page without it.
const browser = await chromium.launch({ headless: !headed, slowMo: headed ? 150 : 0, args: ["--disable-dev-shm-usage"] });
const viewport = { width: cfg.width ?? 1440, height: cfg.height ?? 900 };
// The tallest screenshot a reviewer is sent (scale factor 1): under the API's 8000.
const MAX_SHOT_PX = 7800;
const ctx = await browser.newContext({ viewport });

// NextAuth's own credentials endpoint; the session cookie lands in this context.
// TRIED AGAIN BEFORE IT IS A FAILURE. A dev server compiling its auth route
// drops the first connection ("socket hang up"), and that ended the run
// before one page was opened: three of Refund And Chargeback's Administrator
// screens were never looked at (pah7lhfz, 2026-10-21).
let session = null, signInError = "";
// THE ADDRESS THE ACCOUNT HAS NOW. The journeys ran first on this copy and an account form may have changed the administrator's
// email; `cfg.emails` lists it first and the original after, and each is tried in turn.
const signInEmails = (Array.isArray(cfg.emails) && cfg.emails.length ? cfg.emails : [cfg.email]);
let signedInAs = cfg.email;
for (const pause of [0, 5000, 15000]) {
  if (pause) await new Promise((r) => setTimeout(r, pause));
  try {
    for (const email of signInEmails) {
      const { csrfToken } = await (await ctx.request.get(`${cfg.baseUrl}/api/auth/csrf`, { timeout: 120000 })).json();
      await ctx.request.post(`${cfg.baseUrl}/api/auth/callback/credentials`, {
        form: { csrfToken, email, password: cfg.password, json: "true" }, timeout: 120000,
      });
      session = await (await ctx.request.get(`${cfg.baseUrl}/api/auth/session`, { timeout: 60000 })).json().catch(() => ({}));
      if (session?.user) { signedInAs = email; break; }
      signInError = "the app did not return a session";
    }
    if (session?.user) break;
  } catch (e) {
    signInError = String(e?.message || e).split("\n")[0].slice(0, 200);
  }
}
if (!session?.user) {
  console.log(JSON.stringify({ error: `could not sign in: ${signInError}` }));
  process.exit(2);
}
// The same session, reading an application with no rows.
const emptyCtx = await browser.newContext({ viewport });
await emptyCtx.addCookies([...(await ctx.cookies()),
  { name: "forge-review-empty", value: "1", url: cfg.baseUrl }]);

// A page restricted to a role the administrator does not hold arrives with
// the `cookies` of a session minted for that role (one per name the app
// might read); it is opened — and its controls pressed, and its record
// found — as that person. One pair of contexts per distinct session.
const byCookie = new Map();
async function contextsFor(p) {
  if (p.anonymous) {
    if (!byCookie.has("")) {
      const none = await browser.newContext({ viewport });
      byCookie.set("", { ctx: none, emptyCtx: none });
    }
    return byCookie.get("");
  }
  if (!p.cookies?.length) return { ctx, emptyCtx };
  const key = p.cookies[0].value;
  if (!byCookie.has(key)) {
    const own = await browser.newContext({ viewport });
    await own.addCookies(p.cookies);
    const ownEmpty = await browser.newContext({ viewport });
    await ownEmpty.addCookies([...p.cookies, { name: "forge-review-empty", value: "1", url: cfg.baseUrl }]);
    byCookie.set(key, { ctx: own, emptyCtx: ownEmpty });
  }
  return byCookie.get(key);
}

const MISSING_ID = "00000000-0000-4000-8000-000000000000";
const MAX_CONTROLS = 24;
// CONTROLS ARE PRESSED A FEW AT A TIME. One at a time, each from a fresh
// load on a dev server, a screen took one to three minutes and a Smith turn
// that checked Personal Finance's fifteen screens spent 56 of its 72 minutes
// pressing (u8w3uw4j, 2026-10-21). What worked in the parallel round is what
// it did; anything that looked broken is pressed again ALONE afterwards, so
// two presses meeting on the same data never make a working control read as
// broken.
const PRESS_PARALLEL = Math.max(1, Number(cfg.pressParallel ?? 3) || 1);
const WORKED = new Set(["navigated", "changed", "workflow", "refused"]);

async function inTurns(items, n, fn) {
  const results = new Array(items.length);
  let next = 0;
  await Promise.all(Array.from({ length: Math.min(n, items.length) }, async () => {
    while (next < items.length) {
      const k = next++;
      results[k] = await fn(items[k]).catch((e) => ({ outcome: "error", detail: String(e?.message || e) }));
    }
  }));
  return results;
}

async function firstRow(context, entity) {
  if (!entity) return null;
  try {
    const res = await context.request.get(`${cfg.baseUrl}/api/data/${encodeURIComponent(entity)}?limit=1`);
    const body = await res.json();
    return body?.data?.[0] ?? null;
  } catch { return null; }
}

// EACH [param] BY ITS NAME. `/shop/[slug]` opened on a product's id answered
// "not found", and every look at TCommerce's product page — the one with Add
// to Bag — was a look at the not-found screen (2026-10-06). A param the row
// carries as a field (slug, code) takes that value; any other takes the id.
function fillRoute(url, row) {
  const camel = (s) => s.replace(/[-_]([a-z])/g, (_, c) => c.toUpperCase());
  const [pathPart, query] = url.split("?");
  const filled = pathPart.replace(/\[([^\]]+)\]/g, (_, name) => {
    const v = name === "id" ? row.id : (row[name] ?? row[camel(name)] ?? row.id);
    return encodeURIComponent(String(v));
  });
  // A panel's link names the record by its id, whatever the parameter is called.
  return query === undefined ? filled
    : `${filled}?${query.replace(/\[([^\]]+)\]/g, () => encodeURIComponent(String(row.id)))}`;
}

// The shell scrolls its main column, so a full-page screenshot would stop at
// the viewport. Let every scroll container grow to its content first.
async function unclip(page) {
  // A PAGE THAT MOVES ITSELF is waited for, not crashed on: a screen that
  // redirects after it loads destroys the context this runs in, and that one
  // exception ended the run for every page after it (pah7lhfz, Finance, seven
  // screens never looked at, 2026-10-21). Tried once more on the page it
  // landed on; failing that, the picture is taken as the page stands.
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      await _unclip(page);
      return;
    } catch {
      await page.waitForLoadState("load", { timeout: 15000 }).catch(() => {});
      await page.waitForTimeout(500);
    }
  }
}

async function _unclip(page) {
  await page.evaluate(() => {
    for (const el of document.querySelectorAll("body *")) {
      const s = getComputedStyle(el);
      if ((s.overflowY === "auto" || s.overflowY === "scroll") && el.scrollHeight > el.clientHeight + 4) {
        // The container and every ancestor that pins it to the viewport
        // (`h-screen overflow-hidden` shells) grow to the content.
        for (let n = el; n && n !== document.documentElement; n = n.parentElement) {
          n.style.overflow = "visible";
          n.style.height = "auto";
          n.style.maxHeight = "none";
        }
      }
    }
    document.documentElement.style.height = "auto";
    document.body.style.height = "auto";
  });
}

function watch(page) {
  const errors = [];
  page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`.slice(0, 400)));
  page.on("console", (m) => {
    if (m.type() !== "error") return;
    const t = m.text();
    // A 404 the page asked for is not the page crashing; the status says so.
    if (/Failed to load resource: the server responded with a status of 404/.test(t)) return;
    errors.push(t.slice(0, 400));
  });
  return errors;
}

// THE FIRST PAGE OF A RUN COMPILES BEFORE IT ANSWERS. A dev server builds a
// route on its first request — Mark 8's one page took 35 s the first time and
// a quarter of a second after (2026-10-16) — and a timeout spent compiling is
// the check's, not the page's. The first navigation that times out is given
// one longer second attempt before anything is recorded against the page.
let warmed = false;

// A live picture of the check: FRAMES_DIR set (cfg.framesDir), Chrome's screencast of the page being looked at
// is written to `frame.jpg` there and `now.json` says which page. Written to a temp name and renamed, so a reader
// never sees half a file. Unset: nothing happens. A picture never fails a check.
const framesDir = cfg.framesDir || null;
function say(now) {
  if (!framesDir) return;
  try {
    const tmp = path.join(framesDir, "now.json.tmp");
    fs.writeFileSync(tmp, JSON.stringify(now));
    fs.renameSync(tmp, path.join(framesDir, "now.json"));
  } catch { /* same */ }
}
async function liveWatch(page, what, url) {
  if (!framesDir) return;
  try {
    say({ journey: "Checking the pages", step: `${what} ${url}` });
    const cdp = await page.context().newCDPSession(page);
    cdp.on("Page.screencastFrame", (f) => {
      try {
        const tmp = path.join(framesDir, "frame.jpg.tmp");
        fs.writeFileSync(tmp, Buffer.from(f.data, "base64"));
        fs.renameSync(tmp, path.join(framesDir, "frame.jpg"));
      } catch { /* same */ }
      cdp.send("Page.screencastFrameAck", { sessionId: f.sessionId }).catch(() => {});
    });
    await cdp.send("Page.startScreencast", { format: "jpeg", quality: 70, maxWidth: 1280, maxHeight: 800, everyNthFrame: 2 });
  } catch { /* the check goes on without a picture */ }
}

// A TAB THE APP OPENED IS THIS CHECK'S TO CLOSE. A control that opens a new
// tab (a document, a print view) left it open until the whole check was over,
// each a process of ~100–220 MB: 185 of them held 6.7 GB of forge-v3's sixteen
// and a backend worker was killed for it (2026-12-29). Every tab a page opens,
// and every tab those open, is in the list `tabsOf` returns.
function tabsOf(page) {
  const tabs = [];
  const took = (tab) => { tabs.push(tab); tab.on("popup", took); };
  page.on("popup", took);
  return tabs;
}
const closeAll = (pages) => Promise.all(pages.map((p) => p.close().catch(() => {})));
// Between one page of the app and the next nothing is in use, so whatever is
// still open was left behind: by a step that threw, or a tab opened late.
const closeLeft = () => closeAll(browser.contexts().flatMap((c) => c.pages()));

async function open(context, url, { shot } = {}) {
  const page = await context.newPage();
  await liveWatch(page, "Opening", url);
  const errors = watch(page);
  let status = null;
  try {
    let res;
    try {
      res = await page.goto(cfg.baseUrl + url, { waitUntil: "load", timeout: 120000 });
    } catch (e) {
      if (warmed || !/Timeout|timeout/.test(String(e.message))) throw e;
      warmed = true;
      res = await page.goto(cfg.baseUrl + url, { waitUntil: "load", timeout: 240000 });
    }
    warmed = true;
    status = res?.status() ?? null;
    await page.waitForTimeout(1000);
  } catch (e) {
    errors.push(`navigation: ${e.message}`.slice(0, 400));
  }
  if (shot) {
    await unclip(page);
    await page.waitForTimeout(250);
    // At most MAX_SHOT_PX tall: the API refuses an image with a side over
    // 8000, and a long list's full page passed it (wz7a99ir, 2026-10-04).
    const tall = await page.evaluate(() => document.documentElement.scrollHeight).catch(() => viewport.height);
    await page.screenshot({ path: shot, fullPage: true, animations: "disabled", timeout: 30000,
                            clip: { x: 0, y: 0, width: viewport.width, height: Math.min(Math.max(tall, viewport.height), MAX_SHOT_PX) } })
      .catch((e) => errors.push(`screenshot: ${e.message}`));
  }
  // What the page SAYS it is — streaming sends a not-found page as HTTP 200.
  const state = await page.locator("[data-forge-page-state]").first()
    .getAttribute("data-forge-page-state", { timeout: 1000 }).catch(() => null);
  // Where the page ended up and what it says: a sign-in that lands on the
  // wrong screen, or a list that is empty, is only visible here.
  const landed = new URL(page.url()).pathname;
  const text = (await page.locator("body").innerText({ timeout: 5000 }).catch(() => "")).slice(0, 6000);
  // The screen's tabs, by what they say — who is shown which is a fact here.
  const tabs = await page.evaluate(() => [...(document.querySelector("main") || document.body)
    .querySelectorAll("[role='tab']")].map((t) => (t.textContent || "").replace(/\s+/g, " ").trim())
    .filter(Boolean)).catch(() => []);
  return { page, status, errors, state, landed, text, tabs };
}

// ---------------------------------------------------------------------------
// Controls
// ---------------------------------------------------------------------------

// What a person can press on the page's own content — not the frame's menu,
// not a form's submit (an empty submit only proves validation), not a field.
async function controls(page) {
  return page.evaluate(() => {
    // AN OPEN PANEL OR DIALOG IS WHAT A PERSON CAN PRESS. Behind its overlay
    // the page is inert: a panel opened by its link had the screen's own
    // links pressed behind it, each a five-second timeout read as broken
    // (ToroCommerce, 2026-10-07). Its controls are the ones to try.
    const open = [...document.querySelectorAll("[role='dialog'], [role='alertdialog'], dialog[open]")]
      .filter((d) => { const r = d.getBoundingClientRect(); return r.width && r.height; });
    const modal = open.filter((d) => d.getAttribute("aria-modal") === "true" || d.tagName === "DIALOG").pop();
    const root = modal || document.querySelector("main") || document.body;
    const frame = (el) => el.closest("header, nav[aria-label='Main'], aside");
    const SEL = "button, a[href], [role='button'], [role='menuitem'], [role='tab']";
    const all = [...document.querySelectorAll(SEL)];          // what `press` counts in
    const els = [...root.querySelectorAll(SEL)];
    const out = [];
    const seen = new Set();
    for (const el of els) {
      if (!modal && frame(el) && !el.closest("main")) continue;
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height) continue;
      const style = getComputedStyle(el);
      if (style.visibility === "hidden" || style.display === "none") continue;
      if (el.disabled || el.getAttribute("aria-disabled") === "true") continue;
      if (el.tagName === "BUTTON" && (el.type === "submit" || el.closest("form"))) continue;
      const href = el.getAttribute("href") || "";
      if (href && (/^(mailto:|tel:|#)/.test(href) || /^https?:\/\//.test(href) && !href.startsWith(location.origin))) continue;
      const label = (el.getAttribute("aria-label") || el.textContent || el.getAttribute("title") || "")
        .replace(/\s+/g, " ").trim().slice(0, 60) || `(${el.tagName.toLowerCase()} with no label)`;
      // One of each: a table's twenty "Edit" buttons are one control.
      const key = `${el.tagName}|${label}|${href.replace(/[0-9a-f-]{8,}/gi, ":id")}`;
      if (seen.has(key)) continue;
      seen.add(key);
      // AN OPTION ALREADY CHOSEN. "Dine-in" was the order type a page opened
      // with; pressing it changed nothing, rightly, and read as a dead button
      // (F&B, 2026-10-03). Said by the control itself when it says it, and
      // otherwise found by pressing an option beside it first (`alt`).
      const chosen = ["aria-pressed", "aria-checked", "aria-selected"].some((a) => el.getAttribute(a) === "true")
        || (el.hasAttribute("aria-current") && el.getAttribute("aria-current") !== "false");
      const sibling = href ? null : [...(el.parentElement?.children || [])]
        .find((x) => x !== el && x.matches(SEL) && !x.disabled);
      out.push({ index: all.indexOf(el), label, kind: href ? "link" : "button", href, chosen,
                 alt: sibling ? all.indexOf(sibling) : null });
    }
    return out;
  });
}

function fingerprint(page) {
  return page.evaluate(() => {
    const main = document.querySelector("main") || document.body;
    const open = [...document.querySelectorAll("[role='dialog'], [role='alertdialog'], dialog[open]")];
    // A CHOSEN OPTION IS A CHANGE. A size or a colour pressed in a product's
    // panel says so with aria-pressed and changes no text: it read as a
    // button that does nothing (ToroCommerce, 2026-10-07).
    const chosen = [...document.querySelectorAll(
      "[aria-pressed='true'], [aria-checked='true'], [aria-selected='true'], [data-state='checked'], [data-state='on'], [data-state='active']")]
      .map((el) => (el.getAttribute("aria-label") || el.textContent || "").trim().slice(0, 40)).join("|");
    const inside = open.map((d) => d.innerText || "").join("\n");
    return {
      url: location.href,
      text: main.innerText.length + ":" + main.innerText.slice(0, 2000) + "\u0000" + inside.slice(0, 2000),
      dialogs: open.length,
      expanded: [...document.querySelectorAll("[aria-expanded='true']")].length,
      toasts: document.querySelectorAll("[data-sonner-toast]").length,
      chosen,
    };
  });
}

async function press(context, url, control, firstIndex = null) {
  const page = await context.newPage();
  await liveWatch(page, "Pressing the controls on", url);
  const errors = watch(page);
  const calls = [];
  const tabs = tabsOf(page);
  let dialog = null;
  page.on("dialog", async (d) => { dialog = d.message().slice(0, 120); await d.accept().catch(() => {}); });
  page.on("response", async (res) => {
    const u = res.url();
    if (!/\/api\/workflows\/[^/]+\/execute/.test(u)) return;
    let body = {};
    try { body = await res.json(); } catch { /* not JSON */ }
    calls.push({ status: res.status(), failed: Boolean(body?.error) || body?.status === "failed",
                 // THE APP SAID NO, ON PURPOSE: a workflow's own refusal ("not enough
                 // stock") answers 422 with `refused`. It is the app working, said
                 // in its words — not a control that is broken (ToroCommerce's plus
                 // button at the stock limit, 2026-10-08).
                 refused: body?.refused === true,
                 error: String(body?.error?.message ?? body?.error ?? "").slice(0, 200) });
  });
  try {
    await page.goto(cfg.baseUrl + url, { waitUntil: "load", timeout: 60000 });
    await page.waitForTimeout(700);
    if (firstIndex !== null) {
      // Another option first, so this one is not the one already chosen.
      await page.locator("button, a[href], [role='button'], [role='menuitem'], [role='tab']")
        .nth(firstIndex).click({ timeout: 5000 }).catch(() => {});
      await page.waitForTimeout(500);
    }
    // WHAT THE PAGE DID ON LOAD IS THE PAGE'S, NOT THE CONTROL'S. The listener
    // starts before `goto`, so a load-time error (Gather's hydration mismatch on
    // /discover) sat in `errors` when the press began and every one of the page's
    // fifteen controls read as "errors". The page's own load errors are reported
    // once, on the page; a control is blamed only for what happens after it is pressed.
    errors.splice(0, errors.length);
    await closeAll(tabs.splice(0, tabs.length));          // a tab the page opened by itself is not this press's
    const before = await fingerprint(page);
    const target = page.locator("button, a[href], [role='button'], [role='menuitem'], [role='tab']")
      .nth(control.index);
    await target.click({ timeout: 5000 });
    // Wait for SOMETHING — a route the dev server has not compiled yet takes
    // seconds to answer the first press, and reading "nothing" at 1.5s made a
    // working link look dead. Up to 8s, stopping at the first change.
    let after = before;
    for (let waited = 0; waited < 8000; waited += 400) {
      await page.waitForTimeout(400);
      after = await fingerprint(page).catch(() => before);
      if (calls.length || dialog || tabs.length || errors.length || after.url !== before.url || after.dialogs !== before.dialogs
          || after.expanded !== before.expanded || after.toasts !== before.toasts || after.text !== before.text
          || after.chosen !== before.chosen) break;
    }
    await page.waitForLoadState("load", { timeout: 15000 }).catch(() => {});
    await page.waitForTimeout(calls.length ? 800 : 0);            // let a workflow's reply land
    after = await fingerprint(page).catch(() => after);
    let outcome = "nothing", detail = "no navigation, no request, no visible change";
    // The browser logs a refused workflow's 422 as a console error; that line
    // is the refusal, not a second fault.
    if (calls.some((c) => c.refused)) {
      for (let i = errors.length - 1; i >= 0; i--) {
        if (/Failed to load resource: the server responded with a status of 422/.test(errors[i])) errors.splice(i, 1);
      }
    }
    if (errors.length) {
      outcome = "error"; detail = errors[0];
    } else if (calls.length) {
      const bad = calls.find((c) => (c.failed || c.status >= 400) && !c.refused);
      const refused = calls.find((c) => c.refused);
      outcome = bad ? "workflow-failed" : refused ? "refused" : "workflow";
      detail = bad ? `HTTP ${bad.status}${bad.error ? ": " + bad.error : ""}`
        : refused ? `the app refused: ${refused.error || "no reason given"}` : `ran (${calls.length})`;
    } else if (tabs.length) {
      ({ outcome, detail } = await openedTab(context, tabs[0]));
    } else if (after.url !== before.url) {
      const res = await context.request.get(after.url).catch(() => null);
      const status = res?.status() ?? 0;
      // Where it landed, as the page says — a streamed not-found is HTTP 200.
      const landed = await page.locator("[data-forge-page-state]").first()
        .getAttribute("data-forge-page-state", { timeout: 1000 }).catch(() => null);
      const bad = status >= 400 || (landed && landed !== "loading");
      outcome = bad ? "broken-link" : "navigated";
      detail = `${new URL(after.url).pathname} (HTTP ${status}${landed ? `, shows the ${landed} page` : ""})`;
    } else if (dialog || after.dialogs > before.dialogs || after.expanded !== before.expanded
               || after.toasts > before.toasts || after.text !== before.text || after.chosen !== before.chosen) {
      outcome = "changed";
      detail = dialog ? `asked "${dialog}"` : after.chosen !== before.chosen && after.text === before.text
        ? "it was chosen" : "the page changed";
    }
    // WHAT A DIALOG SHOWS. A dialog that opened counted as working, and what
    // was in it — an add form reading its choices, a record's panel — was
    // never looked at. Read once it has settled; a crash inside it after it
    // opened is still this press's error.
    let opened = null;
    if (outcome === "changed" && after.dialogs > before.dialogs) {
      await page.waitForTimeout(800);
      opened = await page.evaluate(() => {
        const all = document.querySelectorAll("[role='dialog'], [role='alertdialog'], dialog[open]");
        return all.length ? (all[all.length - 1].innerText || "").slice(0, 3000) : null;
      }).catch(() => null);
      if (errors.length) { outcome = "error"; detail = `inside the dialog it opened: ${errors[0]}`; }
    }
    return { label: control.label, kind: control.kind, outcome, detail, ...(opened !== null ? { opened } : {}) };
  } catch (e) {
    return { label: control.label, kind: control.kind, outcome: "error",
             detail: `could not be pressed: ${e.message.split("\n")[0].slice(0, 200)}` };
  } finally {
    await closeAll([...tabs, page]);
  }
}

// WHAT A NEW TAB SHOWS. The page itself does not change when a control opens
// one, so a working link read as "nothing", was pressed three times, and was
// reported as dead. A page of the app is judged as a link's is; somewhere
// else, or a file, is only said.
async function openedTab(context, tab) {
  await tab.waitForLoadState("load", { timeout: 15000 }).catch(() => {});
  const at = tab.url();
  if (!at.startsWith(cfg.baseUrl)) {
    return { outcome: "navigated", detail: `opened a new tab${/^https?:/.test(at) ? ` at ${new URL(at).host}` : ""}` };
  }
  const status = (await context.request.get(at).catch(() => null))?.status() ?? 0;
  const landed = await tab.locator("[data-forge-page-state]").first()
    .getAttribute("data-forge-page-state", { timeout: 1000 }).catch(() => null);
  const bad = status >= 400 || (landed && landed !== "loading");
  return { outcome: bad ? "broken-link" : "navigated",
           detail: `opened ${new URL(at).pathname} in a new tab (HTTP ${status}${landed ? `, shows the ${landed} page` : ""})` };
}

// ---------------------------------------------------------------------------
// The look (`look: true`)
// ---------------------------------------------------------------------------

// WHAT A PERSON SEES THAT THE TEXT DOES NOT SAY. A drawn screen presses with
// a `div` and its handler, not a <button>: `controls()` never counted one, so
// forty filter chips that did nothing, an arrow cursor over every drawn
// control and an account menu cut off by the bar that holds it were all
// invisible to every check (DITANS, 2026-10-31). Measured here from what
// React itself holds — the element's own props — and from the boxes the
// browser drew, never from what the code says it should be.
const MAX_OPENERS = 8;

const MEASURE = () => {
  const W = innerWidth, H = innerHeight;
  const propsOf = (el) => {
    const k = Object.keys(el).find((x) => x.startsWith("__reactProps$"));
    return k ? el[k] : null;
  };
  // A handler that only stops the press travelling further is not a control,
  // and neither is one that does nothing at all: a drawn shell's "New task"
  // was wired to `() => {}` and pressed like a button (DITANS, 2026-10-31).
  const real = (fn) => typeof fn === "function"
    && !/^\(?\s*\w*\s*\)?\s*=>\s*\{?\s*\w+\.stopPropagation\(\)\s*;?\s*\}?\s*$/.test(String(fn))
    && !/^(?:function\s*\w*\s*)?\([^)]*\)\s*(?:=>\s*)?\{\s*\}$/.test(String(fn).trim());
  const handles = (el) => {
    const p = propsOf(el);
    return !!p && ["onClick", "onMouseDown", "onPointerDown", "onMouseUp", "onPointerUp"].some((k) => real(p[k]));
  };
  const NATIVE = "button, a[href], summary, select, label, [role='button'], [role='tab'], [role='menuitem'], "
    + "[role='option'], [role='checkbox'], [role='radio'], [role='switch'], input, textarea";
  const pressable = (el) => el.matches(NATIVE) || handles(el);
  const up = (el, test) => { for (let n = el; n && n !== document.body; n = n.parentElement) if (test(n)) return n; return null; };
  const down = (el, test) => [...el.querySelectorAll("*")].some(test);
  const seen = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const s = getComputedStyle(el);
    return s.visibility !== "hidden" && s.display !== "none" && Number(s.opacity) > 0.05;
  };
  const label = (el) => (el.getAttribute("aria-label") || el.innerText || el.getAttribute("title")
    || el.getAttribute("alt") || "").replace(/\s+/g, " ").trim().slice(0, 50)
    || (el.getAttribute("data-layer") ? `(drawn "${el.getAttribute("data-layer")}")` : `(${el.tagName.toLowerCase()} with no words)`);
  // The frame is what is around the screen: outside <main> when there is one
  // (a drawn shell draws its bars as plain boxes), else a header, nav or aside.
  const hasMain = !!document.querySelector("main");
  const place = (el) => (up(el, (n) => n.matches("main")) ? "page"
    : hasMain || up(el, (n) => n.matches("header, nav, aside")) ? "frame" : "page");
  const path = (el) => {
    const parts = [];
    for (let n = el; n && n !== document.body; n = n.parentElement) {
      parts.unshift(`${n.tagName.toLowerCase()}:nth-child(${[...n.parentElement.children].indexOf(n) + 1})`);
    }
    return "body > " + parts.join(" > ");
  };
  const CONTROL = /button|btn|\bchip|\btabs?\b|toggle|select|dropdown|filter|checkbox|radio|switch|\blink\b|\bpill|trigger|menu ?item|\bcta\b/i;
  const tally = (list, item) => {
    const key = `${item.where}|${item.label}`;
    const had = list.find((x) => `${x.where}|${x.label}` === key);
    if (had) had.n += 1; else list.push({ ...item, n: 1 });
  };
  const noHand = [], dead = [], drawnDead = [], openers = [];
  for (const el of document.querySelectorAll("body *")) {
    if (!seen(el)) continue;
    const r = el.getBoundingClientRect();
    if (r.width * r.height > W * H * 0.5) continue;           // a backdrop, a whole-screen wrapper
    const s = getComputedStyle(el);
    const handled = handles(el);
    const disabled = el.disabled || el.getAttribute("aria-disabled") === "true" || s.pointerEvents === "none";
    if (disabled) continue;
    if ((handled || el.matches("button, a[href], summary, [role='button'], [role='tab'], [role='menuitem']"))
        && !el.matches("input, textarea, select, label") && !el.querySelector("input, textarea, select")
        && s.cursor !== "pointer") {
      tally(noHand, { label: label(el), where: place(el) });
    }
    const ownHand = s.cursor === "pointer" && (!el.parentElement || getComputedStyle(el.parentElement).cursor !== "pointer");
    if (ownHand && !pressable(el) && !up(el.parentElement || el, pressable) && !down(el, pressable)) {
      tally(dead, { label: label(el), where: place(el) });
    }
    const layer = el.getAttribute("data-layer") || "";
    if (CONTROL.test(layer) && !pressable(el) && !up(el, pressable) && !down(el, pressable)
        && !up(el.parentElement || el, (n) => CONTROL.test(n.getAttribute("data-layer") || ""))) {
      tally(drawnDead, { label: label(el), where: place(el), layer });
    }
    if (handled && !el.matches("a[href], input, textarea, select") && !up(el, (n) => n.matches("a[href], form"))
        && (el.hasAttribute("aria-haspopup") || el.hasAttribute("aria-expanded") || place(el) === "frame")) {
      openers.push({ label: label(el), where: place(el), path: path(el), menu: el.hasAttribute("aria-haspopup") || el.hasAttribute("aria-expanded") });
    }
  }
  // Menus first, then the frame's own presses, a few of each.
  openers.sort((a, b) => Number(b.menu) - Number(a.menu));
  const wide = document.documentElement.scrollWidth - W;
  return { noHand, dead, drawnDead, openers, wider: wide > 2 ? wide : 0 };
};

// What one press opened, and whether a person can see all of it.
const OPENED = () => {
  const W = innerWidth, H = innerHeight;
  const seen = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const s = getComputedStyle(el);
    return s.visibility !== "hidden" && s.display !== "none" && Number(s.opacity) > 0.05;
  };
  const fresh = [...document.querySelectorAll("body *")].filter((el) => !el.hasAttribute("data-forge-seen") && seen(el));
  const set = new Set(fresh);
  const tops = fresh.filter((el) => !set.has(el.parentElement))
    .filter((el) => { const r = el.getBoundingClientRect(); return r.width * r.height >= 400; });
  const say = (el) => {
    const cls = (el.getAttribute("class") || "").split(/\s+/).filter((c) => /overflow|^h-|max-h|^z-|clip/.test(c)).slice(0, 4).join(" ");
    const layer = el.getAttribute("data-layer");
    return `<${el.tagName.toLowerCase()}${layer ? ` "${layer}"` : ""}${cls ? ` class="${cls}"` : ""}>`;
  };
  const out = [];
  for (const n of tops.slice(0, 3)) {
    const R = n.getBoundingClientRect();
    let V = { l: Math.max(R.left, 0), t: Math.max(R.top, 0), r: Math.min(R.right, W), b: Math.min(R.bottom, H) };
    let by = R.left < 0 || R.top < 0 || R.right > W || R.bottom > H ? "the edge of the screen" : "";
    const pos = getComputedStyle(n).position;
    const cb = pos === "absolute" ? n.offsetParent : null;
    for (let a = n.parentElement; a && a !== document.documentElement; a = a.parentElement) {
      const s = getComputedStyle(a);
      if (pos === "fixed" && s.transform === "none" && s.filter === "none" && s.contain === "none") continue;
      if (cb && !(a === cb || a.contains(cb))) continue;
      if (s.overflowX === "visible" && s.overflowY === "visible") continue;
      const A = a.getBoundingClientRect();
      const before = (V.r - V.l) * (V.b - V.t);
      V = { l: Math.max(V.l, A.left), t: Math.max(V.t, A.top), r: Math.min(V.r, A.right), b: Math.min(V.b, A.bottom) };
      if (V.r < V.l) V.r = V.l;
      if (V.b < V.t) V.b = V.t;
      if (!by && (V.r - V.l) * (V.b - V.t) < before - 1) by = say(a);
    }
    const shown = Math.round(100 * Math.max(0, (V.r - V.l) * (V.b - V.t)) / (R.width * R.height));
    let covered = 0, coverer = null;
    if (V.r > V.l && V.b > V.t) {
      for (const fx of [0.2, 0.5, 0.8]) for (const fy of [0.2, 0.5, 0.8]) {
        const hit = document.elementFromPoint(V.l + (V.r - V.l) * fx, V.t + (V.b - V.t) * fy);
        if (hit && hit !== n && !n.contains(hit)) { covered += 1; coverer = coverer || hit; }
      }
    }
    out.push({ text: (n.innerText || "").replace(/\s+/g, " ").trim().slice(0, 80), shown,
               clippedBy: shown < 90 ? by : "", coveredBy: covered >= 3 ? say(coverer) : "" });
  }
  return out;
};

async function look(context, url) {
  const m = await open(context, url);
  let found;
  try {
    found = await m.page.evaluate(MEASURE);
  } finally {
    await m.page.close();
  }
  found.opened = [];
  for (const o of found.openers.slice(0, MAX_OPENERS)) {
    const page = await context.newPage();
    const tabs = tabsOf(page);
    try {
      await page.goto(cfg.baseUrl + url, { waitUntil: "load", timeout: 60000 });
      await page.waitForTimeout(700);
      const at = page.url();
      await page.evaluate(() => {
        for (const el of document.querySelectorAll("body *")) {
          const r = el.getBoundingClientRect();
          if (r.width >= 2 && r.height >= 2 && getComputedStyle(el).visibility !== "hidden") el.setAttribute("data-forge-seen", "");
        }
      });
      await page.locator(o.path).first().click({ timeout: 5000 });
      await page.waitForTimeout(700);
      if (page.url() !== at) continue;                         // it went somewhere: not an opener
      const shows = await page.evaluate(OPENED);
      for (const s of shows) found.opened.push({ opener: o.label, where: o.where, ...s });
    } catch { /* a press that could not be made is the press check's business */ }
    finally { await closeAll([...tabs, page]); }
  }
  delete found.openers;
  return found;
}

// ---------------------------------------------------------------------------

const out = [];
const pressedIn = new Set();          // `${group}|${control}` — a screen's control is pressed once
for (const p of cfg.pages) {
  // ONE PAGE'S FAILURE IS THAT PAGE'S. Anything this script cannot do on a
  // page is said as that page being unavailable — the check's failure, never
  // the app's — and the next page is opened as if nothing had happened.
  try {
    await visit(p);
  } catch (e) {
    out.push({ id: p.id, route: p.route, as: p.as ?? null,
               unavailable: String(e?.message || e).split("\n")[0].slice(0, 300) });
  }
  await closeLeft();
}
console.log(JSON.stringify(out));
await browser.close();

async function visit(p) {
  if (p.signIn) {
    // SIGNING IN, THROUGH THE FORM, as a person does: where it lands is the
    // app's answer to "the admin lands on the customers' menu", and only the
    // form's own redirect shows it.
    const fresh = await browser.newContext({ viewport });
    const page = await fresh.newPage();
    const errors = watch(page);
    let status = null;
    try {
      // A dev server compiling for the first time reloads the page under a
      // redirect ("Fast Refresh will perform a full reload"): the sign-in
      // succeeds and the person is left on the form. Warm it first, and
      // submit once more if a reload took the redirect away.
      await page.goto(cfg.baseUrl + p.route, { waitUntil: "networkidle", timeout: 120000 }).catch(() => {});
      await page.waitForTimeout(3000);
      for (let attempt = 0; attempt < 2; attempt++) {
        const res = await page.goto(cfg.baseUrl + p.route, { waitUntil: "load", timeout: 120000 });
        status = res?.status() ?? null;
        const before = new URL(page.url()).pathname;
        await page.locator('input[type="email"], input[name="email"]').first().fill(signedInAs, { timeout: 15000 });
        await page.locator('input[type="password"]').first().fill(cfg.password, { timeout: 15000 });
        await page.locator('button[type="submit"], form button').first().click({ timeout: 15000 });
        await page.waitForURL((u) => new URL(u.toString()).pathname !== before, { timeout: 60000 }).catch(() => {});
        await page.waitForLoadState("load").catch(() => {});
        await page.waitForTimeout(1500);
        if (new URL(page.url()).pathname !== before) break;
        await page.context().clearCookies();
      }
    } catch (e) {
      errors.push(`sign-in: ${e.message.split("\n")[0]}`.slice(0, 400));
    }
    const landed = new URL(page.url()).pathname;
    const text = (await page.locator("body").innerText({ timeout: 5000 }).catch(() => "")).slice(0, 6000);
    out.push({ id: p.id, route: p.route, url: p.route, as: p.as ?? null, status, landed, text,
               signedIn: true, errors: [...new Set(errors)].slice(0, 12), states: {} });
    await fresh.close();
    return;
  }
  let url = p.route;
  const who = await contextsFor(p);
  const isRecord = /\[[^\]]+\]/.test(url);
  if (isRecord) {
    const row = await firstRow(who.ctx, p.entity);
    if (!row?.id) { out.push({ id: p.id, route: p.route, skipped: "no record to open" }); return; }
    url = fillRoute(url, row);
  }
  // NEVER A LITERAL `[id]`. A route left holding its placeholder opens the
  // not-found screen, or one that throws, and that is a look at nothing.
  if (/\[[^\]]+\]|%5B[^/]*%5D/i.test(url)) {
    out.push({ id: p.id, route: p.route, skipped: "no record to open" });
    return;
  }
  const t0 = Date.now();
  const file = path.join(cfg.outDir, `${p.id}.png`);
  const main = await open(who.ctx, url, { shot: file });
  const result = { id: p.id, route: p.route, url, as: p.as ?? null, status: main.status, state: main.state,
                   landed: main.landed, text: main.text, tabs: main.tabs,
                   file, errors: [...new Set(main.errors)].slice(0, 12), states: {} };
  let found = [];
  if (cfg.probe) found = await controls(main.page).catch(() => []);
  await main.page.close();
  if (cfg.look) result.look = await look(who.ctx, url).catch((e) => ({ error: String(e?.message || e).slice(0, 200) }));

  if (cfg.states === false) {
    // asked about the page as it is, not about its degraded states
  } else if (!isRecord) {
    const emptyShot = path.join(cfg.outDir, `${p.id}.empty.png`);
    const e = await open(who.emptyCtx, url, { shot: emptyShot });
    result.states.empty = { status: e.status, errors: [...new Set(e.errors)].slice(0, 8), file: emptyShot };
    await e.page.close();
  } else {
    const missingUrl = p.route.replace(/\[[^\]]+\]/g, MISSING_ID);
    const m = await open(who.ctx, missingUrl);
    result.states.missing = { status: m.status, state: m.state, errors: [...new Set(m.errors)].slice(0, 8) };
    await m.page.close();
  }

  if (cfg.probe) {
    result.controls = [];
    const fresh = found.filter((c) => {
      if (!p.group) return true;
      const key = `${p.group}|${c.kind}|${c.label}|${(c.href || "").replace(/[0-9a-f-]{8,}/gi, ":id")}`;
      if (pressedIn.has(key)) return false;
      pressedIn.add(key);
      return true;
    });
    const picked = fresh.slice(0, MAX_CONTROLS);
    const first = PRESS_PARALLEL > 1 ? await inTurns(picked, PRESS_PARALLEL, (c) => press(who.ctx, url, c)) : [];
    for (const [k, c] of picked.entries()) {
      if (first[k] && WORKED.has(first[k].outcome)) {
        result.controls.push(first[k]);
        continue;
      }
      // A DEAD CONTROL IS DEAD TWICE. The first press of a link on a cold dev
      // server compiles the page it opens, and F&B's working Edit link read
      // as "does nothing when pressed" (2026-10-01) — a false finding that
      // sends Smith to fix what works. Pressed again, the page is compiled.
      // A parallel press that did nothing is the first of the two; one that
      // errored is pressed again alone, where nothing else can have caused it.
      let outcome = first[k]?.outcome === "nothing" ? first[k] : await press(who.ctx, url, c);
      if (outcome.outcome === "nothing") outcome = await press(who.ctx, url, c);
      if (outcome.outcome === "nothing" && c.chosen) {
        outcome = { ...outcome, outcome: "chosen", detail: "the option already chosen" };
      } else if (outcome.outcome === "nothing" && c.alt !== null) {
        const again = await press(who.ctx, url, c, c.alt);
        if (again.outcome !== "nothing") {
          outcome = { ...again, detail: `the option already chosen; after another is chosen it ${again.detail}` };
        }
      }
      result.controls.push(outcome);
    }
  }
  result.ms = Date.now() - t0;
  out.push(result);
}
