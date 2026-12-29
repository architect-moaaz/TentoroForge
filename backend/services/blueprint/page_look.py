"""Every page looked at as it is written — by a reviewer, on a screenshot.

A page that compiles can still be a poor page, and the compiler will never
say so. Until now the only look came after the whole application was
assembled (`page_review`: boot, database, dev server), as an opt-in verb;
the pages a build shipped were the pages nobody had seen. This looks at
each page the moment it compiles, inside the writer's own loop:

1. the candidate is bundled with the editor's JIT — sample data in place of
   the database, the app's own Tailwind, no dev server (`install` precedes
   `page_code`, so esbuild is there);
2. headless Chromium renders it at a desk and a phone width and
   screenshots both, keeping every error the page threw;
3. the reviewer sees the screenshots with the page's contract and the app's
   direction (and the reference images the user attached, as the bar) and
   returns a score, what works and what to change;
4. a `revise` goes back to the writer as one more round, with the review as
   its brief; the better-scoring version is what the page keeps.

A look can only ever improve a page: what the toolchain cannot do (no
Chromium, no esbuild, a bundle that fails) is logged and the page is
accepted as the compiler accepted it. Bounded: `LOOKS` looks per page.
"""
from __future__ import annotations

import json
import logging
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from services import check_browsers
from services.blueprint.prompt_json import prompt_json

logger = logging.getLogger(__name__)

#: THE CEILING, NOT THE ALLOWANCE. This was a flat 2 — one look at the
#: compiled page, one at its rewrite — and the page shipped whatever it had.
#: Measured over two whole builds (Claimsdesk and Stay, 2026-11-04): FIFTEEN
#: OF EIGHTEEN PAGES WERE STILL `revise` WHEN THEIR LOOKS RAN OUT, at a median
#: of 5/10 and 6.5/10, and both builds reported no failures. Every one of them
#: stopped because it ran out of looks, never because it was good enough.
#:
#: So a page is looked at while it is GETTING BETTER (`worth_another_look`),
#: up to this many. The same measurement is why that is the rule and not
#: simply a bigger number: of the eighteen, seven were still climbing when
#: they were cut off (1→5, 4→7, 4→5…) and three had gone BACKWARDS (6→5,
#: 7→5, 4→2). NOT because the page is rewritten whole — it is not; a send-back
#: already comes back as find/replace edits (`editing = current is not None`,
#: recomputed every round, and the look loop sets `current` before it
#: continues). The cause of a regression is still open: edits that fix what
#: was named and break something that was not, and a reviewer whose score is
#: not perfectly repeatable. Either way the budget should not be spent on a
#: page a round just made worse, while a page that gained three points has
#: somewhere to go.
LOOKS = 5
#: Looks for a page that reproduces a drawing: closing the distance to a
#: picture takes more rounds than passing a taste bar.
EXACT_LOOKS = 6
#: A score at or above this is done. The reviewer's own scale: 8 is the lowest
#: it has ever called `pass`, and holding out for 10 would rewrite good pages.
GOOD_ENOUGH = 8


def looks_for(reference: dict | None) -> int:
    """The MOST looks a page may have; `worth_another_look` spends them."""
    return EXACT_LOOKS if (reference or {}).get("exact") and (reference or {}).get("images") else LOOKS


def faults(verdict: dict | None) -> tuple[str, ...]:
    """What the browser proved wrong in a look — broken and measured — as one
    comparable set."""
    v = verdict or {}
    return tuple(sorted({str(x) for x in list(v.get("broken") or []) + list(v.get("measured") or [])}))


def worth_another_look(verdict: dict, best_score: int | None, before: dict | None = None) -> bool:
    """Is this page still climbing?

    True while the look just taken beat every look before it — the page is
    being improved and the next round has somewhere to go. False once a
    rewrite fails to better the best score, which is the point at which more
    looks stop buying anything: the writer has shown it cannot get past this
    reading of its own page.
    """
    # A CRASH IS NOT A STALL. The rule below reads a score that has stopped
    # moving as "the writer cannot get past this reading of its own page" —
    # true of taste, false of a stack trace, which names one concrete thing to
    # fix. Stay's booking page scored 1 twice while throwing `Cannot read
    # properties of undefined (reading 'tone')` and was let go as stalled
    # (2026-11-04). What the browser proved broken keeps its looks.
    if verdict.get("broken") or verdict.get("measured"):
        # ...BUT A FAULT THAT COMES BACK UNCHANGED IS NOT BEING FIXED. The
        # customer portal was 409px wide on a 390px phone at every one of its
        # five looks, word for word; each kept the looks, and eighteen minutes
        # of rewrites ended at a lower score than the first (forge-v3,
        # 6syqqixq, 2026-12-13). A fault gets one rewrite to go; the same fault
        # after it is the writer showing it cannot reach it this way.
        if before is not None and faults(before) == faults(verdict):
            return False
        return True
    score = verdict.get("score")
    if not isinstance(score, (int, float)):
        return best_score is None          # an unscored first look still earns one
    if score >= GOOD_ENOUGH:
        return False
    return best_score is None or score > best_score


def drawing_viewports(reference: dict | None) -> dict[str, tuple[int, int]]:
    """The viewports a page is shot at: the desk at the drawing's own width
    when it reproduces one — compared at 1280 against a 1440 frame, every
    column would be "too narrow" — and the phone as always."""
    size = (reference or {}).get("size") or []
    if (reference or {}).get("exact") and len(size) == 2 and size[0]:
        # AT THE WIDTH THE PAGE HAS IN THE DRAWING: the frame less its drawn
        # sidebar, since the page is rendered without the shell.
        content = (reference or {}).get("content") or {}
        width = max(768, min(1920, int(size[0] * float(content.get("w") or 1))))
        height = max(700, min(1400, int((size[1] or 900) * float(content.get("h") or 1))))
        return {"desktop": (width, height), "mobile": VIEWPORTS["mobile"]}
    return dict(VIEWPORTS)
#: Viewports the reviewer is shown — a desk and a phone.
VIEWPORTS: dict[str, tuple[int, int]] = {"desktop": (1280, 900), "mobile": (390, 844)}
#: The tallest screenshot sent to the reviewer, in pixels (scale factor 1).
#: The API refuses an image with a side over 8000: a long admin list's full
#: page did, and the page's first attempt died on a 400 (wz7a99ir,
#: 2026-10-04). The top of a page is what a reviewer judges first.
MAX_SHOT_PX = 7800
#: THE PAGE UNDER DATA THAT IS NOT KIND TO IT, as well as the seeded kind.
#: Every page was looked at with eight tidy sample rows, so a list that
#: breaks on a long unbroken email, a one-letter name, a missing optional
#: value or forty records shipped as "good": the shapes in the worst-case
#: catalogue (skills/worst-case-data, from emilkowalski/skills `break-ui`).
#: Each is `name: (dataset, viewport)`; the datasets are bundled with the
#: page (`static/jit-samples.mjs`) and picked by the document.
STRESS_SHOTS: dict[str, tuple[str, str]] = {
    "crowded-desktop": ("crowded", "desktop"),
    "crowded-mobile": ("crowded", "mobile"),
    "empty-desktop": ("empty", "desktop"),
}
#: Pages with no empty state of their own: a form (or a wizard, a settings
#: page) asks, a record page answers "not found", a sign-in page has no data.
#: By the shape a page is drawn as (`app_sdk.skeleton_for`), so every pattern
#: that is a list or a record is covered by name.
NO_EMPTY_STATE = ("form", "record")
#: A stress shot is judged on its first screens: the long list below them adds
#: image tokens and nothing the reviewer has not already seen.
STRESS_SHOT_PX = 2400
#: What a dataset is called where a finding is reported.
_DATASET_WORDS = {"typical": "", "crowded": "with crowded data", "empty": "with no records"}

#: Two things a screenshot can hide and the browser can prove. A page wider
#: than its screen scrolls sideways (a phone's worst layout fault, and the
#: one a long unbroken value causes); "undefined", "NaN" and "[object
#: Object]" on screen are a missing value printed as text. Neither is a
#: matter of taste, so neither waits for the reviewer.
_PAGE_FACTS = """() => {
  const w = window.innerWidth, wide = document.documentElement.scrollWidth;
  const text = document.body ? document.body.innerText : "";
  const printed = Array.from(new Set(text.match(/\\b(undefined|NaN)\\b|\\[object Object\\]/g) || [])).slice(0, 3);
  return { width: w, wide: wide > w + 1 ? wide : 0, printed };
}"""


def stress_shots(page: dict) -> dict[str, tuple[str, str]]:
    """The worst-case shots this page is taken in."""
    from services.blueprint.app_sdk import skeleton_for
    if str(page.get("pattern") or "") == "auth" or skeleton_for(page) in NO_EMPTY_STATE:
        return {k: v for k, v in STRESS_SHOTS.items() if v[0] != "empty"}
    return dict(STRESS_SHOTS)


def page_facts(facts: dict, where: str) -> list[str]:
    """The browser's two proofs, as findings the writer can act on."""
    out = []
    if facts.get("wide"):
        out.append(f"{where}: the page is {facts['wide']}px wide on a {facts.get('width')}px screen, so it scrolls "
                   "sideways — something does not wrap or shrink (a long unbroken value, a fixed width, a row "
                   "without min-w-0, a table without its own horizontal scroll)")
    for word in facts.get("printed") or []:
        out.append(f"{where}: shows \u201c{word}\u201d on screen — a missing value printed as text; show a dash or "
                   "a phrase instead")
    return out


#: Renders at once per process: Chromium is ~150 MB each, and twelve pages
#: compose in parallel.
_RENDERS = threading.BoundedSemaphore(4)
#: How long a look waits for one of the machine's browser places, in seconds.
LOOK_BROWSER_WAIT_S = 120


class LookUnavailable(RuntimeError):
    """The page could not be looked at here — the reason is the message."""


def frame_html(css: str, vendor_js: str, page_js: str, samples: str = "") -> str:
    """One document of the page: the editor canvas's frame, self-contained.
    ``samples`` picks the dataset a stress build reads before the page runs."""
    pick = f'<script>window.__forgeSamples={json.dumps(samples)};</script>' if samples else ""
    return ('<!doctype html><html><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<style id="forge-page-css">{css}</style></head><body><div id="root"></div>'
            '<script>window.__forgeLookErrors=[];window.addEventListener("message",function(e){'
            'var d=e.data;if(d&&d.type==="forge-editor:error"&&d.payload)window.__forgeLookErrors.push('
            'String(d.payload.file||"")+": "+String(d.payload.message||""));});</script>'
            f'<script>{vendor_js}</script>{pick}<script>{page_js}</script></body></html>')


#: Text below this ratio against what is behind it is unreadable at any size:
#: WCAG's floor for LARGE text. Held lower than body text's 4.5 on purpose —
#: muted secondary ink sits near 4 on most palettes and is not what this is for.
#: Claimsdesk's sign-in subhead was dark blue on its dark brand band and no
#: check saw it (2026-11-06).
UNREADABLE_BELOW = 3.0
#: A headline at least this large (px) that wraps past this many lines at a
#: desk has been squeezed: Stay's sign-in statement ran to five lines in a
#: narrow centred column, set by the 75-character rule that is for prose.
HEADLINE_PX, HEADLINE_LINES = 40, 3

#: Measured in the page as it renders — what the markup cannot show. Returns
#: one plain sentence per fault, with the text, the colours and the numbers.
_MEASURE_JS = r"""(desk) => {
  const out = [], seen = new Set(), found = [], more = {};
  const rgb = (s) => { const m = /rgba?\(([^)]+)\)/.exec(s || ""); if (!m) return null;
    const p = m[1].split(/[ ,\/]+/).filter(Boolean).map(parseFloat);
    return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; };
  const lin = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
  const lum = (c) => 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b);
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const over = (f, b) => ({ r: f.r * f.a + b.r * (1 - f.a), g: f.g * f.a + b.g * (1 - f.a), b: f.b * f.a + b.b * (1 - f.a), a: 1 });
  const hex = (c) => "#" + [c.r, c.g, c.b].map((v) => Math.round(v).toString(16).padStart(2, "0")).join("");
  const behind = (el) => {
    for (let e = el; e; e = e.parentElement) {
      const cs = getComputedStyle(e), img = cs.backgroundImage || "";
      if (/url\(/.test(img)) return null;                       // a photograph: not measurable here
      if (/gradient/.test(img)) { const st = (img.match(/rgba?\([^)]+\)/g) || []).map(rgb).filter((c) => c && c.a > 0.5);
        if (st.length) return { stops: st, gradient: true }; }
      const bg = rgb(cs.backgroundColor); if (bg && bg.a > 0.5) return { stops: [bg], gradient: false };
    }
    return { stops: [{ r: 255, g: 255, b: 255, a: 1 }], gradient: false };
  };
  const els = Array.from(document.querySelectorAll("#root *")).slice(0, 4000);
  for (const el of els) {
    if (el.closest("svg,[disabled],[aria-disabled=true],[aria-hidden=true]")) continue;
    const text = Array.from(el.childNodes).filter((n) => n.nodeType === 3).map((n) => n.textContent).join("").trim();
    if (!text) continue;
    const box = el.getBoundingClientRect(), cs = getComputedStyle(el);
    if (box.width < 2 || box.height < 2 || cs.visibility === "hidden" || parseFloat(cs.opacity) < 0.1) continue;
    const said = text.length > 48 ? text.slice(0, 45) + "…" : text, px = parseFloat(cs.fontSize);
    const back = behind(el), fg = rgb(cs.color);
    if (back && fg) {
      const worst = Math.min(...back.stops.map((b) => ratio(over(fg, b), b)));
      const key = hex(fg) + back.stops.map(hex).join();
      if (worst < UNREADABLE) {
        if (seen.has(key)) { more[key] = (more[key] || 0) + 1; continue; }
        seen.add(key); more[key] = 0;
        const dark = back.gradient || lum(back.stops[0]) < 0.2;
        found.push([key, `contrast: "${said}" (${Math.round(px)}px) is ${hex(over(fg, back.stops[0]))} on ` +
          (back.gradient ? `a gradient (${back.stops.map(hex).join(" to ")})` : hex(back.stops[0])) +
          ` — ${(Math.floor(worst * 100) / 100).toFixed(2)}:1, below the ${UNREADABLE}:1 anything must reach to be read. ` +
          (dark ? "Text over a brand surface or a dark card takes that surface's own light ink, never the page's muted ink."
                : "This ink is too pale for its ground: anything a person must read takes the muted ink, not the faint one.")]);
      }
    }
    if (desk && px >= HEADLINE_PX) {
      const lh = parseFloat(cs.lineHeight) || px * 1.2, lines = Math.round(box.height / lh);
      if (lines > HEADLINE_LINES && !seen.has("h:" + said)) { seen.add("h:" + said);
        out.push(`headline: "${said}" breaks into ${lines} lines at ${window.innerWidth}px — a statement at ` +
          `${Math.round(px)}px reads in two or three. Its measure is set by the column's width, not the ` +
          `75-character rule for prose: give it the panel's width, or fewer words. If a part you compose ` +
          `sets that width, build this section from the tokens instead of it.`); }
    }
  }
  for (const [key, line] of found)
    out.unshift(more[key] ? line + ` (And ${more[key]} more text in the same colours.)` : line);
  return out.slice(0, 8);
}"""


#: HOW THE PAGE MOVES, measured in the browser (2026-12-03). A screenshot cannot
#: show motion, so the look never judged it: a control that took 700ms to
#: answer, a panel that animated its height, an `ease-in` that delays the
#: moment a person is watching — all looked fine in a still. What the
#: browser computed for every visible control is read here and said like
#: contrast, as a measured fault the next round must fix. The bounds are the
#: review standards the kit and pages already read (`interface-polish`, from
#: emilkowalski/skills `review-animations`): a control answers within 300ms; a
#: dialog, drawer or sheet within 500ms; layout properties are never animated;
#: nothing eases in.
CONTROL_MS = 300
SURFACE_MS = 500
_MOTION_JS = r"""() => {
  const out = [], seen = new Set();
  const ms = (s) => (s || "").split(",").map((v) => v.trim().endsWith("ms") ? parseFloat(v) : parseFloat(v) * 1000);
  const LAYOUT = /^(width|height|min-width|min-height|max-width|max-height|top|left|right|bottom|inset|margin.*|padding.*)$/;
  const EASE_IN = /^(ease-in|cubic-bezier\(0\.42,\s*0,\s*1,\s*1\))$/;
  const name = (el) => {
    const t = (el.innerText || el.getAttribute("aria-label") || el.getAttribute("placeholder") || "").trim().replace(/\s+/g, " ");
    return `${el.tagName.toLowerCase()}${t ? ` "${t.length > 32 ? t.slice(0, 29) + "…" : t}"` : ""}`;
  };
  const els = Array.from(document.querySelectorAll("#root *")).slice(0, 4000);
  for (const el of els) {
    const cs = getComputedStyle(el);
    const props = (cs.transitionProperty || "").split(",").map((p) => p.trim());
    const durs = ms(cs.transitionDuration), eases = (cs.transitionTimingFunction || "").split(/,(?![^(]*\))/).map((e) => e.trim());
    if (!props.length || durs.every((d) => !d)) continue;
    const box = el.getBoundingClientRect();
    if (box.width < 2 || box.height < 2) continue;
    const surface = el.closest("[role=dialog],dialog,[role=alertdialog],aside,[data-sheet],[data-drawer]");
    const control = el.matches("button,a,[role=button],[role=tab],[role=menuitem],input,select,textarea,summary,label,tr,li");
    props.forEach((p, i) => {
      const d = durs[i % durs.length] || 0, e = eases[i % eases.length] || "";
      if (!d) return;
      if (LAYOUT.test(p) && !seen.has("l:" + p)) { seen.add("l:" + p);
        out.push(`motion: ${name(el)} animates ${p} — a change of size or place animated through layout redraws the page on every frame and stutters; animate transform and opacity instead (a measured height is the only exception, for an accordion).`); }
      if (EASE_IN.test(e) && !seen.has("e:" + name(el))) { seen.add("e:" + name(el));
        out.push(`motion: ${name(el)} eases in — it starts slowly at the exact moment a person is watching; use ease-out for something entering or leaving and the design's own easing (\`ease-design\`) for a hover.`); }
      const bound = surface ? SURFACE_MS : CONTROL_MS;
      if ((control || surface) && d > bound && !seen.has("d:" + name(el))) { seen.add("d:" + name(el));
        out.push(`motion: ${name(el)} takes ${Math.round(d)}ms to answer — ${surface ? "a dialog, drawer or sheet opens within SURFACE_MSms" : "a control answers within CONTROL_MSms"}; use the design's own durations (\`duration-fast\`, \`duration-normal\`).`); }
    });
    if (out.length >= 6) break;
  }
  return out;
}"""


def _motion_script() -> str:
    return _MOTION_JS.replace("SURFACE_MS", str(SURFACE_MS)).replace("CONTROL_MS", str(CONTROL_MS))


def _measure_script() -> str:
    return (_MEASURE_JS.replace("UNREADABLE", str(UNREADABLE_BELOW))
            .replace("HEADLINE_PX", str(HEADLINE_PX)).replace("HEADLINE_LINES", str(HEADLINE_LINES)))


def render(doc: dict, page: dict, app_root: Path, load: str, view: str, out_dir: Path,
           parts: dict[str, str] | None = None,
           viewports: dict[str, tuple[int, int]] | None = None,
           stress: bool = False) -> dict[str, Any]:
    """Bundle the candidate and screenshot it at every viewport.

    ``{"shots": {name: path}, "errors": [...]}`` — the errors are what the
    page itself threw (a render error, a failed load), and what the browser
    proved about the screen (`page_facts`). With ``stress`` it is shot again
    under worst-case data (`STRESS_SHOTS`), and what breaks there is an error
    too, named for the data it broke on."""
    from services.blueprint.assembly import LOOSE_LIBS, copy_loose_libs
    from services.react_editor.jit import LOOK_DIR, bundle_source
    from services.react_editor.service import EditorError, Project

    # WHAT THE BUNDLE NEEDS THAT ASSEMBLY HAS NOT LAID DOWN YET. The vendored
    # renderer imports `@tentoroforge/feel-lite`, loose TypeScript that
    # `assemble` copies into `src/lib/` — after every page is written. So on
    # a fresh build every look failed to bundle and every page shipped
    # "accepted as compiled" (i3i950po on UAT, 24 of 24 pages, 2026-09-25);
    # it worked here only on an app that had been assembled before.
    if any(not (app_root / dst).is_dir() for dst in LOOSE_LIBS.values()):
        copy_loose_libs(app_root)
    # …FROM WHERE THE APP'S OWN COPY COMES, NOT ONLY A CHECKOUT'S. The loose
    # libraries' source is `<repo>/frontend/src/lib`, and the backend image
    # has no `frontend/`: in the container the copy above resolves to `/` and
    # copies nothing, silently — so the first fix passed every local test and
    # every UAT look still failed to bundle (SnapIT, RK_Test, 2026-09-26: 27
    # of 27 pages "not looked at"). Every assembled app gets feel-lite from
    # the runtime templates (`inject_runtime`), which the image does carry.
    from services.runtime_injector import _TEMPLATE_DIR
    for dst in LOOSE_LIBS.values():
        target = app_root / dst
        source = _TEMPLATE_DIR / Path(dst).name
        if not target.is_dir() and source.is_dir():
            shutil.copytree(source, target)
        if not target.is_dir():
            logger.warning("[page_look] %s is not in the tree and has no source here; looks will not bundle", dst)
    # …AND THE DESIGN'S OWN TOKENS. `tokens.css` is written by the `frontend`
    # projection, after every page; until then the scaffold's default theme
    # is in the tree, and a look would judge the design's colours against a
    # palette that is not the design's. The design system is decided long
    # before any page, so its tokens are projected here, idempotently.
    from services.blueprint.projection import project_design_tokens
    try:
        project_design_tokens(doc, app_root)
    except Exception as exc:  # noqa: BLE001 — the scaffold's theme is still a theme
        logger.info("[page_look] tokens not projected for the look (%s)", exc)
    project = Project(root=app_root.parent, app_root=app_root)
    try:
        bundle = bundle_source(project, doc, page, view, load, parts=parts, stress=stress)
    except EditorError as exc:
        raise LookUnavailable(f"bundle: {exc}") from exc
    finally:
        shutil.rmtree(app_root / LOOK_DIR / str(page.get("id")), ignore_errors=True)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover — depends on the machine
        raise LookUnavailable("playwright is not installed") from exc
    out_dir.mkdir(parents=True, exist_ok=True)
    sizes = dict(viewports or VIEWPORTS)
    # name -> (dataset, (w, h), tallest shot)
    plan: dict[str, tuple[str, tuple[int, int], int]] = {
        name: ("typical", size, MAX_SHOT_PX) for name, size in sizes.items()}
    if stress:
        for name, (dataset, at) in stress_shots(page).items():
            if at in sizes:
                plan[name] = (dataset, sizes[at], STRESS_SHOT_PX)
    shots: dict[str, str] = {}
    errors: list[str] = []
    measured: list[str] = []
    with _RENDERS:
        try:
            with sync_playwright() as pw:
                # A build composes many pages at once and looks at each: a look waits longer for a browser than a
                # person's request does, and past that the page goes on without it (`LookUnavailable`).
                with check_browsers.opened_sync(pw, headless=True, wait_s=LOOK_BROWSER_WAIT_S) as browser:
                    for name, (dataset, (w, h), most) in plan.items():
                        said = _DATASET_WORDS.get(dataset, dataset)
                        tag = f"{said}: " if said else ""
                        html = frame_html(bundle["css"], bundle["vendor"], bundle["js"],
                                          samples=dataset if stress else "")
                        tab = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=1)
                        tab.on("pageerror", lambda e, tag=tag: errors.append(f"{tag}view.tsx: {e}"))
                        tab.on("console", lambda m, tag=tag: errors.append(f"{tag}console: {m.text}")
                               if m.type == "error" and "favicon" not in m.text else None)
                        tab.set_content(html, wait_until="load")
                        try:
                            tab.wait_for_selector("#root > *", timeout=15000)
                        except Exception:  # noqa: BLE001 — an empty root is itself a finding
                            errors.append(f"{tag}view.tsx: nothing rendered within 15s")
                        tab.wait_for_timeout(700)
                        file = out_dir / f"{name}.png"
                        tall = int(tab.evaluate("document.documentElement.scrollHeight") or h)
                        tab.screenshot(path=str(file), full_page=True,
                                       clip={"x": 0, "y": 0, "width": w, "height": min(max(tall, h), most)})
                        shots[name] = str(file)
                        errors.extend(f"{tag}{e}" for e in (tab.evaluate("window.__forgeLookErrors") or []))
                        try:
                            facts = tab.evaluate(_PAGE_FACTS) or {}
                        except Exception:  # noqa: BLE001 — a page that cannot be measured is still shot
                            facts = {}
                        errors.extend(page_facts(facts, f"{name} ({w}px{', ' + said if said else ''})"))
                        if dataset == "typical":
                            # CONTRAST AND A SQUEEZED HEADLINE, measured on the page as
                            # data usually fills it (`_MEASURE_JS`); worst-case data has its own facts above.
                            try:
                                measured.extend(f"{name}: {m}" for m in (tab.evaluate(_measure_script(), name == "desktop") or []))
                                if name == "desktop":
                                    measured.extend(f"{name}: {m}" for m in (tab.evaluate(_motion_script()) or []))
                            except Exception as exc:  # noqa: BLE001 — a measure never costs the look
                                logger.info("[page_look] could not measure %s: %s", name, exc)
                        tab.close()
        except LookUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 — a browser that will not run is a machine fact
            raise LookUnavailable(f"browser: {type(exc).__name__}: {str(exc)[:200]}") from exc
    # The same fault under kind data and under crowded data is one fault.
    seen: list[str] = []
    bare: set[str] = set()
    for e in errors:
        core = e.split(": ", 1)[1] if e.startswith(tuple(f"{w}: " for w in _DATASET_WORDS.values() if w)) else e
        if e not in seen and core not in bare:
            seen.append(e)
            bare.add(core)
    kept: list[str] = []
    for m in measured:
        if m.split(": ", 1)[1] not in [x.split(": ", 1)[1] for x in kept]:
            kept.append(m)
    return {"shots": shots, "errors": seen[:12], "measured": kept[:8],
            "viewports": {name: size for name, (_, size, _) in plan.items()}}


def change_review_schema() -> dict[str, Any]:
    """The review's reply, with each issue saying whether the change caused it."""
    import copy

    from services.blueprint.page_review import REVIEW_SCHEMA
    schema = copy.deepcopy(REVIEW_SCHEMA)
    item = schema["properties"]["issues"]["items"]
    item["properties"]["fromChange"] = {
        "type": "boolean",
        "description": ("true when the change caused this, or the change is not done; false for "
                        "anything the page already had before it"),
    }
    item["required"] = [*item["required"], "fromChange"]
    return schema


def caused_by_change(verdict: dict) -> list[dict]:
    """The issues a change must fix before it is accepted: what it broke, or
    what it left undone — at more than low severity."""
    return [i for i in verdict.get("issues") or []
            if i.get("fromChange") and i.get("severity") in ("high", "medium")]


#: What the reviewer is told about the worst-case shots.
STRESS_RULE = (
    "\n\nTHE SAME PAGE UNDER DATA THAT IS NOT KIND TO IT ({shots}). `crowded` is forty records with the "
    "values real records bring: very long and one-letter names, names in Chinese and Arabic, emoji, an "
    "email with nowhere to break, long notes, empty and missing optional values, amounts in the millions and "
    "zero, counts of 0, 1 and a million. `empty` is no records at all (only the person signed in). The "
    "tidy screenshots show the design; these show whether it holds. Judge, as issues of their own: text that "
    "runs out of its box or under its neighbour, a value cut off with no way to read it, a badge or button "
    "squeezed onto two lines or pushed off the row, an avatar or icon squashed, a number that wraps or is "
    "truncated (numbers, money and dates are never truncated), a missing value left as a blank gap or an "
    "orphaned separator instead of a dash or a phrase, \u201c1 items\u201d plurals, and an empty state that "
    "is a bare \u201cNo records\u201d with nothing to do next. Name the dataset and the viewport in `where`."
)


#: What the reviewer is told when the page reproduces a drawing.
DRAWING_RULE = (
    "\n\nTHIS PAGE REPRODUCES A DRAWING. The FIRST image is one picture of both: the drawing on "
    "the LEFT under a black \u201cDRAWN\u201d banner, this page as built on the RIGHT under a blue "
    "\u201cBUILT\u201d banner, both cut to the page (the application's sidebar and top bar are left "
    "out of both). Then the phone screenshot, then {n} more drawn frame(s) of this page ({parts}). "
    "Measured: {pixel}% of the page's colour blocks match the drawing's. Judge one "
    "thing: how close the desk screenshot is to the drawing. List every visible difference \u2014 "
    "an element missing or added, a different order or alignment, a size, a gap or padding, a "
    "colour, a font size, weight or line height, a radius, a border, a word of copy, an icon \u2014 "
    "each with `where`, the `problem` stated as drawn vs built (\u201cdrawn 24px padding, built 16px\u201d) "
    "and the `fix` in the page's own terms. Real data in place of the drawing's examples is not a "
    "difference; its layout is. The score is the likeness: 10 is indistinguishable inside the "
    "shell, 8 is a close match with small slips, 5 is the same parts arranged differently. The "
    "phone screenshot only has to work: nothing cut off, nothing overlapping."
)


#: The share of the page's colour blocks that must match the drawing's for a
#: reproduced page to pass, whatever the reviewer says.
PIXEL_PASS = 0.85
#: The comparison grid: both pictures at this width, in blocks this big.
_GRID_WIDTH, _CELL = 200, 8


def _drawn_crop(drawing: dict) -> Any:
    """The drawing's main frame, cut to the page (the shell it draws left out)."""
    from PIL import Image

    image = Image.open(drawing["images"][0]).convert("RGB")
    box = drawing.get("content") or {}
    if box:
        image = image.crop((int(float(box.get("x") or 0) * image.width), int(float(box.get("y") or 0) * image.height),
                            image.width, image.height))
    return image


def pixel_likeness(drawn: Any, built: Any) -> float:
    """The share of 8-pixel blocks whose colour matches, over the height both
    pictures have, at one width. Not a judgement: a page painted in the wrong
    colour, laid out in other columns or missing a section scores lower
    however it is described."""
    from PIL import Image

    def grid(image: Any) -> Any:
        w = _GRID_WIDTH
        h = max(_CELL, int(image.height * w / image.width))
        return image.resize((w // _CELL, h // _CELL), Image.BOX)

    a, b = grid(drawn), grid(built)
    rows = min(a.height, b.height)
    pa, pb = a.load(), b.load()
    hit = total = 0
    for y in range(rows):
        for x in range(a.width):
            total += 1
            hit += sum(abs(c - d) for c, d in zip(pa[x, y], pb[x, y])) / 3 <= 12
    return round(hit / total, 3) if total else 0.0


def side_by_side(drawn: Any, built: Any, out: Path) -> Path:
    """One picture: the drawing on the left under a dark DRAWN banner, the
    built page on the right under a blue BUILT banner. Shown as two images,
    the reviewer named the drawing's colours as the build's and the build's
    charts as the drawing's (D3, 2026-10-28)."""
    from PIL import Image, ImageDraw, ImageFont

    width = 900
    a = drawn.resize((width, int(drawn.height * width / drawn.width)))
    b = built.resize((width, int(built.height * width / built.width)))
    height = min(max(a.height, b.height), MAX_SHOT_PX - 80)
    canvas = Image.new("RGB", (width * 2 + 24, height + 64), "#ffffff")
    canvas.paste(a.crop((0, 0, width, min(a.height, height))), (0, 64))
    canvas.paste(b.crop((0, 0, width, min(b.height, height))), (width + 24, 64))
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.load_default(size=30)
    except TypeError:                       # an older Pillow has one size
        font = ImageFont.load_default()
    draw.rectangle((0, 0, width, 56), fill="#111111")
    draw.text((16, 12), "DRAWN - the design", fill="#ffffff", font=font)
    draw.rectangle((width + 24, 0, width * 2 + 24, 56), fill="#1d4ed8")
    draw.text((width + 40, 12), "BUILT - this page", fill="#ffffff", font=font)
    canvas.save(out)
    return out


def judge(doc: dict, page: dict, look: dict, client: Any, *, references: list[Path] = (),
          change: str = "", drawing: dict | None = None) -> tuple[dict, Any]:
    """The reviewer's verdict on the screenshots. Returns the verdict and
    what the call cost, as `(usage, elapsed)`.

    ``change`` is what was just asked of a page that already existed. The
    reviewer is then judging the change: it still lists what it sees, and
    says of each issue whether the change caused it. Asked to judge the
    whole page, it sent a skill filter back for a country column and a phone
    layout that predated it (Test2, 2026-09-28) — a round and a look spent on
    problems nobody had asked about, which were still there afterwards."""
    from services.blueprint.page_review import PASS_SCORE, REVIEW_SCHEMA, reviewer_system
    from services.blueprint.references import READ_FOR
    from services.blueprint.ui_engineer import _page_brief

    proved = "\n".join(f"- {e}" for e in look.get("errors") or []) or "(none)"
    if look.get("measured"):
        proved += ("\n\nWhat the browser MEASURED (facts, not opinions — each is a high-severity "
                   "issue):\n" + "\n".join(f"- {m}" for m in look["measured"]))
    names = list(look.get("shots") or {})
    widths = look.get("viewports") or VIEWPORTS
    user = ("The page's contract:\n```json\n" + prompt_json(_page_brief(doc, page), indent=1)
            + "\n```\nIt is rendered with sample data in place of the database — judge the design, "
            "the hierarchy and the behaviour it implies, not the rows.\n\n"
            f"What the browser proved broken:\n{proved}\n\n"
            + "The screenshots, in order: " + ", ".join(f"{n} ({widths[n][0]}px wide)" for n in names)
            + ". Judge both: a page that is right at a desk and broken on a phone does not pass.")
    stressed = [n for n in names if n in STRESS_SHOTS]
    if stressed:
        user += STRESS_RULE.format(shots=", ".join(stressed))
    if change:
        user += ("\n\nTHIS PAGE ALREADY EXISTED AND WAS JUST CHANGED. What was asked:\n"
                 + change.strip()[:2000]
                 + "\n\nJudge the change: is it done, and did it break or worsen anything on the page? "
                 "List every issue you see, and mark each with `fromChange`: true when the change "
                 "caused it or is not done, false when the page already had it.\n\n"
                 "WHAT WAS ASKED OUTRANKS THE APP'S CONVENTIONS. The conventions were written before "
                 "this request; where the two disagree the request is the owner's newer decision, "
                 "and doing what was asked is not an issue. Judge how well it was done, never "
                 "whether it should have been.")
    images = [look["shots"][n] for n in names]
    drawn = [str(x) for x in (drawing or {}).get("images") or [] if x] if (drawing or {}).get("exact") else []
    pixel = None
    if drawn and not change:
        from PIL import Image

        parts = ", ".join(f"{p.get('as')} \u201c{p.get('label')}\u201d" for p in (drawing or {}).get("parts") or []
                          if isinstance(p, dict)) or "none"
        crop = _drawn_crop(drawing)
        built = Image.open(look["shots"]["desktop"]).convert("RGB")
        pixel = pixel_likeness(crop, built)
        pair = side_by_side(crop, built, Path(look["shots"]["desktop"]).with_name("side-by-side.png"))
        user += DRAWING_RULE.format(n=len(drawn) - 1, parts=parts, pixel=round(pixel * 100))
        images = [str(pair)] + [look["shots"][n] for n in names if n != "desktop"] + drawn[1:]
        references = []                     # the drawing is the bar, not the user's mood board
    if references:
        user += (f"\n\nThe last {len(references)} image(s) are what the user showed as the standard "
                 f"they want: {READ_FOR['page_look']}")
        images += [str(p) for p in references]
    t0 = time.monotonic()
    reply = client(system=reviewer_system(doc), user=user,
                   schema=change_review_schema() if change else REVIEW_SCHEMA, images=images)
    body = json.loads(getattr(reply, "text", reply))
    body["broken"] = list(look.get("errors") or [])
    if pixel is not None:
        # THE LIKENESS IS MEASURED AS WELL AS JUDGED. Ranked by both, and a
        # page whose blocks do not match does not pass however it reads.
        body["pixel"] = pixel
        body["likeness"] = round((pixel * 10 + int(body.get("score") or 0)) / 2, 1)
        if pixel < PIXEL_PASS:
            body["verdict"] = "revise"
    if body["broken"] or any(i.get("severity") == "high" for i in body.get("issues") or []) \
            or int(body.get("score") or 0) < PASS_SCORE:
        body["verdict"] = "revise"
    return body, (getattr(reply, "usage", None), time.monotonic() - t0)


def look_brief(verdict: dict, *, change_only: bool = False) -> str:
    """The review as the writer's brief for its next round. For a change,
    only what the change caused — the rest is not this round's to fix."""
    lines = [f"A reviewer looked at your page as it renders (desk and phone) and scored it "
             f"{verdict.get('score')}/10. Keep what works and fix every issue:"]
    if change_only:
        lines = ["A reviewer looked at your change as the page renders (desk and phone). Keep what "
                 "works and fix what the change broke or left undone:"]
    for s in verdict.get("strengths") or []:
        lines.append(f"  + {s}")
    if verdict.get("pixel") is not None:
        lines.append(f"MEASURED: {round(float(verdict['pixel']) * 100)}% of the page's colour blocks match the "
                     f"drawing's; {round(PIXEL_PASS * 100)}% is the bar. Close the gap where the drawing and the "
                     "page differ most — colours, the order and width of columns, missing sections.")
    if verdict.get("broken"):
        lines.append("BROKEN — proved in the browser, fix every one first:")
        lines += [f"  ! {b}" for b in verdict["broken"]]
    if verdict.get("measured"):
        lines.append("MEASURED IN THE BROWSER — fix every one:")
        lines += [f"  ! {m}" for m in verdict["measured"]]
    for i in (caused_by_change(verdict) if change_only else verdict.get("issues") or []):
        lines.append(f"  - [{i.get('severity')}] {i.get('where')}: {i.get('problem')} → {i.get('fix')}")
    return "\n".join(lines)


def rank(verdict: dict) -> tuple[int, int]:
    """Nothing proven broken first, then the score — the order `page_review`
    keeps the best version by. A reproduced page by its likeness, judged and
    measured."""
    clean = 0 if verdict.get("broken") else 2 if not verdict.get("measured") else 1
    if "likeness" in verdict:
        return (clean, int(float(verdict["likeness"]) * 10))
    return (clean, int(verdict.get("score") or 0))


def look_at(doc: dict, page: dict, app_root: Path, load: str, view: str, client: Any, *,
            attempt: int = 1, change: str = "", parts: dict[str, str] | None = None,
            drawing: dict | None = None, under: Path | None = None) -> tuple[dict, Any]:
    """Render, then judge. Raises LookUnavailable when this machine cannot.
    With ``drawing`` (a reproduced frame, `react_reference`) the page is shot
    at the drawing's width and judged on its likeness to it. ``under`` is
    where the looks are kept — the page's own, unless something else is being
    looked at for it (its picture, `page_picture`)."""
    from services.blueprint import references

    out_dir = (Path(under) if under is not None
               else Path(app_root).parent / ".forge" / "look" / str(page.get("id"))) / f"look-{attempt}"
    # Worst-case data on a new page or a rewrite. Not on a change, which is
    # judged on what was asked (a fault the page had before would hold the
    # change hostage), not on a reproduced drawing, judged on its likeness, and
    # not on a picture (`under`), whose example content has no data to crowd.
    stress = (under is None and not change
              and not ((drawing or {}).get("exact") and (drawing or {}).get("images")))
    look = render(doc, page, Path(app_root), load, view, out_dir, parts=parts,
                  viewports=drawing_viewports(drawing), stress=stress)
    shown = references.paths(app_root.parent) if getattr(client, "accepts_images", True) else []
    verdict, spent = judge(doc, page, look, client, references=shown, change=change, drawing=drawing)
    verdict["shots"] = look["shots"]
    verdict["attempt"] = attempt
    # MEASURED, NOT JUDGED: unreadable text or a squeezed headline is a fact the
    # browser proved, so a page carrying one does not pass whatever the score.
    verdict["measured"] = list(look.get("measured") or [])
    if verdict["measured"] and verdict.get("verdict") == "pass":
        verdict["verdict"] = "revise"
    # WHAT WAS LOOKED AT AND WHAT WAS SAID, KEPT BESIDE THE SCREENSHOTS. The
    # accepted version is the only code the Blueprint keeps; without these a
    # reader cannot tell what the reviewer asked for or whether the rewrite
    # did it (the first trial's rewrite of a list page changed one border).
    try:
        (out_dir / "view.tsx").write_text(view, encoding="utf-8")
        (out_dir / "load.ts").write_text(load, encoding="utf-8")
        (out_dir / "verdict.json").write_text(json.dumps(verdict, indent=1), encoding="utf-8")
    except OSError:  # a record, never a gate
        pass
    logger.info("[page_look] %s look %d: %s %s/10, %d issue(s), %d broken", page.get("id"), attempt,
                verdict.get("verdict"), verdict.get("score"), len(verdict.get("issues") or []),
                len(verdict.get("broken") or []))
    return verdict, spent
