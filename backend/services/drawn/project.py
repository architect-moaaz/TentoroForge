"""The drawn pieces the app needs beyond its pages: the shell and the pictures.

The pages carry their drawn views as parts (`binder`). What every page shares
is written here: the icons and pictures Figma rendered (`assets.copy_into`),
and the drawn shell — the converted sidebar and top bar, as
`src/components/drawn/DrawnShell.tsx`, with the wrapper the app's layout
renders it through (`src/components/DrawnShell.tsx`). The wrapper is the
binding of the shell: the menu entries the drawing shows, each led to the page
its prototype link reaches, the one you are on lit, and the application's own
notifications and account menu where the drawing puts its bell.

Without a drawn shell the wrapper is the template's: it says `DRAWN_SHELL =
false`, and the layout draws its own frame as before.

WHO IS SIGNED IN is the shell's own read (`DrawnView.load`, written beside it
as `<Shell>.load.ts`): the layout runs every shell's read on the server
(`DrawnShellLoad.ts`) and the frame shows what it returned for a slot — the
person's card, their organisation — and the drawing's sample for any slot it
left out.

A DESIGN OF SEVERAL PRODUCTS HAS A FRAME FOR EACH (`convert.portals`): the
candidate's, the recruiter's, the administrator's. The wrapper draws the one
the page you are on was drawn in; a page no portal drew (signing in, a page
the design left out) gets the frame of the portal the signed-in role's pages
are drawn in. On a phone, a page drawn for the phone too is shown bare: the
phone drawing is the whole screen, and a desktop sidebar around it is not.

EVERY FRAME IS SHOWN IN `DrawnFrame` (a platform file, written with the shell):
below 1024px the drawn sidebar is a drawer behind a menu button and the page
gives way by its auto-layout classes (`DrawnFrame.css`); and the drawn words
are shown in the language the person chose, from `product.words` (`words`).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
import logging
from typing import Any

logger = logging.getLogger(__name__)

WRAPPER = Path("src/components/DrawnShell.tsx")
SHELL_LOAD = Path("src/components/DrawnShellLoad.ts")
#: The design's sidebar written as a working menu (`drawn.rail`); the template's is a stub.
RAIL = Path("src/components/DrawnRail.tsx")
DRAWN_DIR = Path("src/components/drawn")
#: The drawer and the narrow-screen rules every drawn frame is shown in, and
#: the words in the chosen language (`DrawnFrame.tsx`). Platform files: written
#: with the shell, so an app built before them has them too.
FRAME_FILES = (Path("src/components/DrawnFrame.tsx"), Path("src/components/DrawnFrame.css"))
_FOUNDATION = Path(__file__).resolve().parents[2] / "templates" / "app-foundation"

# A SERVER MODULE, NOT A CLIENT ONE. The layout is a server component and reads
# `DRAWN_SHELL` from here; across a "use client" boundary it is handed a client
# reference — a function, truthy whatever the value — so `if (DRAWN_SHELL)`
# took the drawn-frame branch in every app without a drawing, and every page
# showed with no menu at all (kkb5mzo3, 2026-11-03). The drawn wrapper below
# stays a client module: it uses hooks, and its flag is true either way.
DEFAULT_WRAPPER = '''// The design draws no frame of its own: the application draws its own.
// A server module: the layout reads DRAWN_SHELL as the value it is.
import * as React from "react";

export const DRAWN_SHELL = false;

export default function DrawnShell(props: { children?: React.ReactNode; controls?: React.ReactNode; role?: string;
                                           data?: Record<string, Record<string, unknown>> }) {
  return <>{props.children}</>;
}
'''

# WHAT THE SHELLS SHOW OF THE SIGNED-IN PERSON, read on the server by the
# layout and handed to the wrapper: `{shell key: {slot: value}}`.
DEFAULT_SHELL_LOAD = '''// No drawn shell reads anything: each shows its drawing as drawn.
export async function loadShell(): Promise<Record<string, Record<string, unknown>>> {
  return {};
}
'''


def _shells(doc: dict) -> list[dict]:
    return [v for v in doc.get("drawnViews") or [] if isinstance(v, dict) and v.get("kind") == "shell"
            and v.get("status") != "DEPRECATED" and v.get("code")]


def _shell(doc: dict) -> dict | None:
    shells = _shells(doc)
    return shells[0] if shells else None


def _live_pages(doc: dict) -> list[dict]:
    return [p for p in doc.get("pages") or [] if isinstance(p, dict) and p.get("status") != "DEPRECATED"
            and p.get("route")]


def _route_of(href: str) -> str:
    """The page an address opens: the address without its query or fragment."""
    return href.split("#", 1)[0].split("?", 1)[0]


def portal_routes(doc: dict, shells: list[dict]) -> list[list[str]]:
    """``[[route, shell key]]`` — the frame each drawn page was drawn in."""
    from services.drawn.convert import _spec_frames
    from services.figma.store import frame_ref

    by_portal = {str(s.get("portal") or ""): str(s["key"]) for s in shells}
    portal_of = {frame_ref(str(src.get("id") or ""), str(f["nodeId"])): str(f.get("portal") or "")
                 for src, f in _spec_frames(doc)}
    out = []
    for page in _live_pages(doc):
        key = by_portal.get(portal_of.get(str(page.get("figmaFrame") or ""), ""))
        if key:
            out.append([str(page["route"]), key])
    return out


def role_portals(doc: dict, routes: list[list[str]]) -> dict[str, str]:
    """``{role name: shell key}`` — the frame a role's pages are drawn in, so
    a page no portal drew is framed as that person's other pages are."""
    from collections import Counter

    names = {str(r.get("id")): str(r.get("name") or "") for r in doc.get("roles") or []
             if isinstance(r, dict) and r.get("id")}
    key_of = dict((route, key) for route, key in routes)
    counts: dict[str, Counter] = {}
    for page in _live_pages(doc):
        key = key_of.get(str(page["route"]))
        if not key:
            continue
        for user in page.get("users") or []:
            name = names.get(str(user), str(user))
            if name:
                counts.setdefault(name, Counter())[key] += 1
    return {name: c.most_common(1)[0][0] for name, c in counts.items()}


def phone_routes(doc: dict) -> list[str]:
    """The pages drawn for the phone: too (`drawn.pairs`), or only — a push
    notification drawn at phone size is the whole phone screen as well."""
    from services.blueprint.page_planner import page_frames
    from services.drawn.convert import _spec_frames
    from services.drawn.pairs import PHONE_MAX, phone_of
    from services.figma.store import frame_ref

    twins = set(phone_of(doc))
    narrow = {frame_ref(str(s.get("id") or ""), str(f["nodeId"])) for s, f in _spec_frames(doc)
              if 0 < float(f.get("width") or 0) < PHONE_MAX}
    return sorted({str(p["route"]) for p in _live_pages(doc)
                   if page_frames(p) & twins or str(p.get("figmaFrame") or "") in narrow})


def bare_routes(doc: dict, output_dir: str | Path) -> list[str]:
    """The pages whose drawing has no shell around it — onboarding with its own
    brand panel, a step drawn full screen. Framed in the portal's sidebar and
    top bar, DITANS's profile builder came out squeezed beside a menu its
    drawing never had (D2, 2026-11-03)."""
    from services.drawn.convert import _spec_frames, framing

    framed = {ref.split("/")[-1]: f for ref, f in framing(doc, output_dir).items()}
    # Only where the portal HAS a shell is a frame without it drawn bare; a
    # portal drawn with none (a phone app) keeps the frame its people get.
    shelled = {str(v.get("portal") or "") for v in doc.get("drawnViews") or []
               if isinstance(v, dict) and v.get("kind") == "shell"}
    portal_of = {str(f["nodeId"]): str(f.get("portal") or "") for _s, f in _spec_frames(doc)}
    out = set()
    for p in _live_pages(doc):
        ref = str(p.get("figmaFrame") or "").split("/")[-1]
        if framed.get(ref) is False and portal_of.get(ref, "") in shelled:
            out.add(str(p["route"]))
    return sorted(out)


def _by_frame(doc: dict) -> dict[str, str]:
    """Each drawn frame -> the route of the page it became."""
    from services.blueprint.page_planner import page_frames

    by_frame: dict[str, str] = {}
    for page in doc.get("pages") or []:
        if isinstance(page, dict) and page.get("status") != "DEPRECATED" and page.get("route"):
            for f in page_frames(page):
                by_frame.setdefault(f, str(page["route"]))
                by_frame.setdefault(f.split("/")[-1], str(page["route"]))
    return by_frame


def action_routes(doc: dict, shell: dict) -> dict[str, str]:
    """Each of a shell's own actions that leads somewhere -> its route: the
    screen bound by hand (`href`), else the page its prototype target became."""
    live = {str(p["route"]) for p in _live_pages(doc)}
    from services.drawn.actions import menu_entries

    by_frame = _by_frame(doc)
    menu_to = {str(e["label"]).strip().lower(): str(e["to"]) for e in menu_entries(doc, str(shell.get("portal") or ""))
               if e.get("kind") == "navigate" and e.get("to")}
    out: dict[str, str] = {}
    for action in (shell.get("contract") or {}).get("actions") or []:
        if not isinstance(action, dict) or str(action.get("on") or "") == "nav" or not action.get("name"):
            continue
        href = str(action.get("href") or "")
        target = str(action.get("target") or "")
        route = (href if href in live else "") or by_frame.get(target, "") or by_frame.get(target.split("/")[-1], "")
        # A SIDEBAR ENTRY NAMED BY ITS WORDS goes where the design's decisions say it goes (`drawn.actions`): the
        # labeller is not asked to know the app's routes, which are decided after it.
        route = route or by_frame.get(menu_to.get(str(action.get("label") or "").strip().lower(), ""), "")
        # A MENU CANNOT NAME A RECORD. "Offers" drawn on the offer screen led to `/offers/[id]` — an address
        # with a hole in it, pushed as it was (Ditans by-hand build, 2026-12-11). No route is better.
        if route and "[" not in route:
            out[str(action["name"])] = route
    return out


def label_resolver(doc: dict, shell: dict, output_dir: str | Path | None = None):
    """``resolve(label, bound="")`` -> the route of the page a sidebar entry so
    named leads to, or "": by the page it was bound to by hand, else the prototype's
    own link from that entry, else what the design's decisions say it does, else the
    page whose screen lights it (with ``output_dir``), else the page whose name it
    is — among this frame's own pages."""
    by_frame = _by_frame(doc)
    links: dict[str, str] = {}
    frame = str(shell.get("frame") or "")
    for source in doc.get("designSources") or []:
        for f in source.get("frames") or []:
            if str(f.get("nodeId")) == frame.split("/")[-1]:
                for link in f.get("links") or []:
                    if link.get("via") and link.get("to"):
                        links.setdefault(str(link["via"]).strip().lower(), str(link["to"]))
    # …and what the design's decisions say each entry does (`drawn.actions`), where the prototype says nothing.
    from services.drawn.actions import menu_entries
    for entry in menu_entries(doc, str(shell.get("portal") or "")):
        if entry.get("kind") == "navigate" and entry.get("to"):
            links.setdefault(str(entry["label"]).strip().lower(), str(entry["to"]))
    # A NAME IS MATCHED AMONG THIS FRAME'S OWN PAGES. Matched across the app,
    # the agency's, the enterprise's and the recruiter's "Home" and "Messages"
    # all opened the candidate's (wzml1sa6, 2026-10-30).
    own = {route for route, _key in portal_routes(doc, [shell])}
    by_name = {str(p.get("name") or "").strip().lower(): str(p.get("route")) for p in _live_pages(doc)
               if not own or str(p.get("route")) in own}
    live = {str(p["route"]) for p in _live_pages(doc)}
    lit = _lit_routes(doc, by_frame, own, output_dir) if output_dir is not None else {}

    def resolve(label: str, bound: str = "") -> str:
        # An entry bound to a page by hand (`href`, a live route) keeps it — WITH
        # ITS QUERY: "…/interviews-feedback?tab=feedback-due" is a tab of a live
        # page, and was written "#", a menu entry that opened nothing (wzml1sa6,
        # 2026-11-25).
        key = label.strip().lower()
        target = links.get(key)
        route = (bound if _route_of(bound) in live else "") or by_frame.get(target or "", "") \
            or lit.get(key, "") or by_name.get(key, "")
        # A MENU CANNOT NAME A RECORD (as `action_routes`): `/offers/[id]` is no place to send anyone.
        return "" if "[" in _route_of(route) else route

    return resolve


def _lit_routes(doc: dict, by_frame: dict[str, str], own: set[str], output_dir: str | Path) -> dict[str, str]:
    """``{entry label: route}`` from what each screen lights: a drawn screen lights the
    sidebar entry it is, so that entry leads to that screen's page. Ditans' Jobs screen
    lights "Find jobs", which no name matched ("Find jobs" is not "Jobs") and which went
    nowhere (2026-12-11). A page that needs a record (`/jobs/[id]`) is never the target:
    a menu cannot say which record. Empty when the screens cannot be read."""
    from services.drawn import rail_parts, shell as _shell
    from services.figma import store

    found: dict[str, str] = {}
    for source in doc.get("designSources") or []:
        if str(source.get("treatAs") or "") != "specification":
            continue
        for frame in source.get("frames") or []:
            route = by_frame.get(str(frame.get("nodeId") or ""), "")
            if not route or "[" in route or (own and route not in own):
                continue
            try:
                screen = store.load_screen(str(source.get("id") or ""), str(frame["nodeId"]), output_dir)
                document = ((getattr(screen, "structure", None) or {}).get("document")) if screen else None
                side = _shell.read_screen(document).sidebar if isinstance(document, dict) else None
                parts = rail_parts.cut(side) if side else None
            except Exception:  # noqa: BLE001 — a screen that cannot be read lights nothing
                continue
            for entry in (parts.entries if parts else []):
                if entry.lit:
                    found.setdefault(entry.label.strip().lower(), route)
    return found


def nav_routes(doc: dict, shell: dict) -> list[dict]:
    """The drawn menu, each entry with the route of the page it leads to: by
    the prototype's own link from that entry, else the page whose name it is."""
    resolve = label_resolver(doc, shell)
    # WHO MAY OPEN IT, as the app's own menu says: DITANS Operations was shown
    # Taxonomy, Identity and Moderation, whose pages are other staff roles', and
    # each sent it away (wzml1sa6, 2026-10-30).
    from services.blueprint.projection import restricted_roles
    live_pages = _live_pages(doc)
    roles_of = {str(p["route"]): restricted_roles(doc, p) for p in live_pages
                if str(p.get("access") or "") == "role_restricted"}
    out = []
    for row in (shell.get("sample") or {}).get("nav") or []:
        if not isinstance(row, dict):
            continue
        label = str(row.get("label") or "")
        href = resolve(label, str(row.get("href") or ""))
        entry = {**{k: v for k, v in row.items() if k not in ("id", "active", "roles")}, "href": href or "#"}
        if roles_of.get(_route_of(href)):
            entry["roles"] = roles_of[_route_of(href)]
        out.append(entry)
    return out


def _props(shell: dict, routes: dict[str, str] | None = None) -> str:
    """The drawn view's props besides `nav`, `controls` and the page."""
    from services.drawn.contract import change_handler

    contract = shell.get("contract") or {}
    handlers = []
    for action in contract.get("actions") or []:
        name = str(action.get("name") or "")
        if not name:
            continue
        if str(action.get("on") or "") == "nav":
            handlers.append(f"{name}={{(row) => router.push(row.href)}}")
        elif (routes or {}).get(name):
            # WHERE THE DRAWING SENDS IT, IT GOES: "New job" led to its frame's
            # page in the prototype and did nothing in the app (DITANS QA D-68).
            handlers.append(f"{name}={{() => router.push({json.dumps(routes[name])})}}")
        else:
            handlers.append(f"{name}={{() => {{}}}}")
    forms = []
    for slot in contract.get("data") or []:
        if slot.get("kind") == "form":
            fields = {str(f.get("name")): "" for f in slot.get("fields") or [] if f.get("name")}
            forms.append(f"{slot['name']}={{{json.dumps(fields)}}} {change_handler(slot['name'])}={{() => {{}}}}")
    others = [s for s in contract.get("data") or [] if s.get("kind") not in ("form",) and s.get("name") != "nav"]
    sample = shell.get("sample") or {}
    # WHAT THE SHELL'S OWN READ RETURNS, else the drawing's sample: the
    # candidate's sidebar said "Sara Ahmed" to every candidate (wzml1sa6).
    def fed(slot: dict) -> str:
        name, drawn = slot["name"], sample.get(slot["name"])
        # WHERE YOU ARE IS NOT THE DRAWING'S PAGE. A trail drawn "My Jobs › Find jobs" read so on every page
        # (Ditans by-hand build, 2026-12-11): it is the page's own place in the menu, the drawing's words
        # only where the menu does not hold the page.
        if _is_trail(drawn):
            return f"{name}={{live(props.data, {json.dumps(name)}, railTrail(path) || {json.dumps(drawn)})}}"
        return f"{name}={{live(props.data, {json.dumps(name)}, {json.dumps(drawn)})}}"
    rest = " ".join(fed(s) for s in others if sample.get(s["name"]) is not None)
    return " ".join(x for x in (" ".join(handlers), " ".join(forms), rest) if x)


#: The marks a drawn "you are here" trail is set with.
_TRAIL = re.compile(r"\s[›>/»]\s")


def _is_trail(value: Any) -> bool:
    """A drawn breadcrumb: short words joined by "›" — "My Jobs › Find jobs"."""
    return isinstance(value, str) and bool(_TRAIL.search(value)) and len(value) <= 120


def _takes_nav(shell: dict) -> bool:
    """Whether the drawn frame's own props have a `nav` (its menu as a list), so it may be given one."""
    return any(str(s.get("name")) == "nav" for s in (shell.get("contract") or {}).get("data") or [])


def frame_findings(wrapper: str) -> list[str]:
    """What the written frame does wrong, found in its own text: a link to an address with a hole in it,
    and a trail held to the drawing's words. Projected frames are checked with it (`project_drawn`)."""
    found = []
    for m in re.finditer(r'router\.push\("([^"]*\[[^"]*)"\)', wrapper):
        found.append(f"a frame link goes to {m.group(1)}, an address that needs a record")
    for m in re.finditer(r'live\(props\.data, "(\w+)", ("[^"]*")\)', wrapper):
        if _is_trail(json.loads(m.group(2))):
            found.append(f"the frame's {m.group(1)} is the drawing's words ({json.loads(m.group(2))}) on every page")
    return found


def _wrapper(shells: list[tuple[dict, list[dict]]], routes: list[list[str]], roles: dict[str, str],
             phone: list[str], app_name: str = "", actions: list[dict[str, str]] | None = None,
             bare: list[str] | None = None) -> str:
    """The wrapper the layout renders: the frame for this page, bound, inside
    `DrawnFrame` — the drawer the sidebar becomes on a narrow screen, and the
    design's words in the chosen language."""
    imports, frames, table = [], [], []
    for i, (shell, nav) in enumerate(shells):
        imports.append(f'import ShellView{i} from "./drawn/{shell["name"]}";')
        frames.append(
            f"function Frame{i}(props: FrameProps) {{\n"
            "  const router = useRouter();\n"
            "  const path = usePathname() || \"/\";\n"
            f"  const nav = useNav(NAV{i}, props.role);\n"
            f"  return <ShellView{i}{' nav={nav as any}' if _takes_nav(shell) else ''} controls={{props.controls}}"
            + (" role={props.role}" if shell.get("railed") else "")
            + f" {_props(shell, (actions or [])[i] if i < len(actions or []) else None)}>"
            "{props.children}</ShellView" + str(i) + ">;\n"
            "}\n")
        table.append(f"  {json.dumps(str(shell['key']))}: Frame{i},")
        frames.insert(0, f"const NAV{i}: Entry[] = {json.dumps(nav, indent=2, ensure_ascii=False)};\n")
    return (
        '"use client";\n'
        "// The design's own frame, bound: its menu led to the pages, the page you are on lit —\n"
        "// the frame of the product the page was drawn in, when the design draws several.\n"
        'import * as React from "react";\n'
        'import { usePathname, useRouter, useSearchParams } from "next/navigation";\n'
        'import { useIsPhone } from "@/components/DrawnResponsive";\n'
        'import { DrawnFrame } from "@/components/DrawnFrame";\n'
        'import { DrawnWords } from "@/sdk/i18n";\n'
        'import { railTrail } from "@/components/DrawnRail";\n'
        + "\n".join(imports) + "\n\n"
        "export const DRAWN_SHELL = true;\n\n"
        "type Entry = { href: string; roles?: string[]; [key: string]: unknown };\n"
        "type FrameProps = { children?: React.ReactNode; controls?: React.ReactNode; role?: string; data?: Record<string, unknown> };\n\n"
        "// What the shell's own read returned for this slot, else the drawing's sample.\n"
        "function live<T>(data: Record<string, unknown> | undefined, slot: string, drawn: T): T {\n"
        "  return data && slot in data ? (data[slot] as T) : drawn;\n"
        "}\n\n"
        "// The address's query, for entries that open a tab of a page (\"…?tab=x\"). Read through a\n"
        "// store the watcher below fills after mount, so the server and the first client render agree.\n"
        "const SEARCH = { value: \"\", subs: new Set<() => void>() };\n"
        "function SearchWatch() {\n"
        "  const now = useSearchParams()?.toString() ?? \"\";\n"
        "  React.useEffect(() => { SEARCH.value = now; SEARCH.subs.forEach((f) => f()); }, [now]);\n"
        "  return null;\n"
        "}\n"
        "function useSearch(): URLSearchParams {\n"
        "  const value = React.useSyncExternalStore((f) => { SEARCH.subs.add(f); return () => { SEARCH.subs.delete(f); }; },\n"
        "    () => SEARCH.value, () => \"\");\n"
        "  return React.useMemo(() => new URLSearchParams(value), [value]);\n"
        "}\n\n"
        "// An entry whose page the signed-in role may not open is not offered. The page you are on is lit:\n"
        "// the longest route holding the address, and an entry for one of its tabs only on that tab.\n"
        "function useNav(all: Entry[], role?: string) {\n"
        "  const path = usePathname() || \"/\";\n"
        "  const search = useSearch();\n"
        "  const entries = all.filter((n) => !role || !n.roles?.length || n.roles.includes(role));\n"
        "  const fit = (h: string): number => {\n"
        "    if (h === \"#\") return -1;\n"
        "    const [route, query] = h.split(\"#\")[0].split(\"?\");\n"
        "    if (!(path === route || path.startsWith(route + \"/\"))) return -1;\n"
        "    if (!query) return route.length;\n"
        "    for (const [k, v] of new URLSearchParams(query)) if (search.get(k) !== v) return -1;\n"
        "    return route.length + 0.5;\n"
        "  };\n"
        "  const best = entries.map((n) => [n.href, fit(n.href)] as const).filter(([, s]) => s >= 0)\n"
        "    .sort((a, b) => b[1] - a[1])[0]?.[0];\n"
        "  return entries.map((n, i) => ({ ...n, id: String(i), active: n.href === best }));\n"
        "}\n\n"
        + "\n".join(frames) + "\n"
        "const FRAMES: Record<string, (props: FrameProps) => React.ReactElement> = {\n"
        + "\n".join(table) + "\n};\n"
        f"const FIRST = {json.dumps(str(shells[0][0]['key']))};\n"
        f"const ROUTES: [string, string][] = {json.dumps(routes, indent=2)};\n"
        f"const ROLES: Record<string, string> = {json.dumps(roles, indent=2, ensure_ascii=False)};\n"
        f"const PHONE: string[] = {json.dumps(phone, indent=2)};\n"
        "// Drawn without the shell: shown as drawn, nothing around them.\n"
        f"const BARE: string[] = {json.dumps(bare or [], indent=2)};\n\n"
        "function matches(route: string, path: string): boolean {\n"
        "  const pattern = \"^\" + route.replace(/\\[\\.\\.\\.[^\\]]+\\]/g, \".+\").replace(/\\[[^\\]]+\\]/g, \"[^/]+\") + \"/?$\";\n"
        "  return new RegExp(pattern).test(path);\n"
        "}\n\n"
        "export default function DrawnShell(props: { children?: React.ReactNode; controls?: React.ReactNode; role?: string;\n"
        "                                            data?: Record<string, Record<string, unknown>> }) {\n"
        "  const path = usePathname() || \"/\";\n"
        "  const phone = useIsPhone();\n"
        "  if ((phone && PHONE.some((r) => matches(r, path))) || BARE.some((r) => matches(r, path))) return <><DrawnWords />{props.children}</>;\n"
        "  const drawn = ROUTES.find(([r]) => matches(r, path));\n"
        "  const wanted = drawn ? drawn[1] : ROLES[props.role ?? \"\"] ?? FIRST;\n"
        "  const key = FRAMES[wanted] ? wanted : FIRST;\n"
        "  const Frame = FRAMES[key];\n"
        f"  return <DrawnFrame appName={{{json.dumps(app_name, ensure_ascii=False)}}}>\n"
        "    <React.Suspense fallback={null}><SearchWatch /></React.Suspense>\n"
        "    <Frame controls={props.controls} role={props.role} data={props.data?.[key]}>{props.children}</Frame>\n"
        "  </DrawnFrame>;\n"
        "}\n"
    )


def settle_default_wrapper(app_root: str | Path) -> bool:
    """With no drawn shell, the wrapper is :data:`DEFAULT_WRAPPER`: written when
    it is missing, when it was a drawn shell's, and when it is the old client
    stub whose flag the layout read as true. A wrapper someone wrote otherwise is
    left alone. Whether it was written."""
    wrapper = Path(app_root) / WRAPPER
    current = wrapper.read_text("utf-8") if wrapper.is_file() else ""
    stale = (not current or "DRAWN_SHELL = true" in current
             or (current.lstrip().startswith('"use client"') and "DRAWN_SHELL = false" in current))
    if not stale or current == DEFAULT_WRAPPER:
        return False
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    wrapper.write_text(DEFAULT_WRAPPER, encoding="utf-8")
    return True


def project_rail(doc: dict, output_dir: str | Path, root: Path, shells: list[dict]) -> dict[str, Any]:
    """Write the design's sidebar as a working menu (`DrawnRail.tsx`), or the template's stub.

    Only a design of ONE product has one: with several, which frame a page is shown in is the wrapper's
    to say. Nothing here makes the layout use it — that is the "drawn-rail" chrome, which a design
    states (`derive_shell`); until then the file is written and unused, so an application's frame is
    what it was. Whether a rail was written, and what of the drawing was left out."""
    target = root / RAIL
    stub = (_FOUNDATION / RAIL).read_text("utf-8")

    def put(text: str) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file() or target.read_text("utf-8") != text:
            target.write_text(text, encoding="utf-8")

    if len(shells) > 1:
        put(stub)
        return {"rail": False}
    try:
        from services.drawn import rail as _rail
        from services.drawn.convert import prepare

        prepared = prepare(doc, output_dir)
        if shells:
            shell = shells[0]
        else:
            # A DRAWN SIDEBAR IN AN APP WHOSE FRAME IS FORGE'S OWN. Ditans' screens were converted
            # without their drawn frame (no "shell" view), so this wrote the stub while the
            # Blueprint — told by the same drawing (`orchestrator._project_drawn_rail`) — said
            # "drawn-rail", and the layout fell back to the standard rail. The one frame the
            # drawing was read in stands in for the view.
            if len(prepared.rails) != 1:
                put(stub)
                return {"rail": False}
            key = next(iter(prepared.rails))
            read = prepared.shells.get(key) or {}
            shell = {"key": key, "frame": read.get("frame", ""), "portal": read.get("portal", "")}
        built = prepared.rails.get(str(shell.get("key") or ""))
        if built is None:
            put(stub)
            return {"rail": False}
        # WHO MAY OPEN EACH PAGE, as the application's own menu says (`nav_routes`).
        from services.blueprint.projection import restricted_roles
        roles = {str(p["route"]): restricted_roles(doc, p) for p in _live_pages(doc)
                 if str(p.get("access") or "") == "role_restricted"}
        put(_rail.source(built, label_resolver(doc, shell, output_dir),
                         roles_of=lambda route: roles.get(_route_of(route), [])))
    except Exception as exc:  # noqa: BLE001 — a rail that cannot be written leaves the app's own frame
        put(stub)
        return {"rail": False, "why": f"{type(exc).__name__}: {exc}"}
    return {"rail": True, "left_out": built.left_out}


def project_drawn(doc: dict, output_dir: str | Path, app_root: str | Path) -> dict[str, Any]:
    """Write the drawn shell and copy the drawn pictures. Idempotent."""
    from services.drawn.assets import copy_into

    root = Path(app_root)
    copied = copy_into(output_dir, root)
    shells = _shells(doc)
    wrapper = root / WRAPPER
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    rail = project_rail(doc, output_dir, root, shells)
    if not shells:
        settle_default_wrapper(root)
        (root / SHELL_LOAD).write_text(DEFAULT_SHELL_LOAD, encoding="utf-8")
        return {"assets": copied, "shell": False, **rail}
    drawn = root / DRAWN_DIR
    drawn.mkdir(parents=True, exist_ok=True)
    components = {str(v.get("name")): str(v.get("code")) for v in doc.get("drawnViews") or []
                  if isinstance(v, dict) and v.get("kind") == "component"}
    bound = []
    # THE WORKING MENU IN THE DRAWN FRAME. A design converted with its frame draws its sidebar as a
    # picture with a few links; when the same sidebar was also written as a working menu (`project_rail`),
    # that menu takes the sidebar's place and the drawn top bar stays (Ditans, 2026-12-11: groups did not
    # open, "Find jobs" was lit on every page).
    labels = _rail_labels(doc, output_dir) if rail.get("rail") and len(shells) == 1 else []
    for i, shell in enumerate(shells):
        code = str(shell["code"])
        railed = rail_in_shell(code, labels) if labels else None
        if railed is not None:
            code, shells[i] = railed, {**shell, "railed": True}
            shell = shells[i]
        (drawn / f"{shell['name']}.tsx").write_text(code, encoding="utf-8")
        for name, code in components.items():
            if re.search(r'from "\./' + re.escape(name) + r'"', str(shell["code"])):
                (drawn / f"{name}.tsx").write_text(code, encoding="utf-8")
        bound.append((shell, nav_routes(doc, shell)))
    for rel in FRAME_FILES:
        (root / rel).write_text((_FOUNDATION / rel).read_text("utf-8"), encoding="utf-8")
    routes = portal_routes(doc, shells)
    roles = role_portals(doc, routes)
    text = _wrapper(bound, routes, roles, phone_routes(doc), str((doc.get("application") or {}).get("name") or ""),
                    [action_routes(doc, shell) for shell, _nav in bound], bare_routes(doc, output_dir))
    wrapper.write_text(text, encoding="utf-8")
    findings = frame_findings(text)
    if findings:
        logger.warning("[drawn] the frame has faults: %s", "; ".join(findings))
    reads = _shell_loads(shells, drawn)
    (root / SHELL_LOAD).write_text(_shell_loader(reads), encoding="utf-8")
    return {"assets": copied, "shell": True, "shells": len(shells), "nav": sum(len(n) for _s, n in bound),
            "frame_findings": findings,
            "phone": len(phone_routes(doc)), "reads": len(reads), **rail}


def _rail_labels(doc: dict, output_dir: str | Path) -> list[str]:
    """The drawn menu's entry labels, as the working menu was cut from it; [] when there is none."""
    try:
        from services.drawn.convert import single_rail
        rail = single_rail(doc, output_dir)
        return [str(i["label"]) for i in rail.items if i.get("label")] if rail is not None else []
    except Exception:  # noqa: BLE001 — no menu read leaves the frame as drawn
        return []


def rail_in_shell(code: str, labels: list[str]) -> str | None:
    """The drawn frame with the working menu (`DrawnRail`) where its sidebar is drawn, or None when the
    sidebar cannot be found for certain. The sidebar is the frame's first element (`shell_markup` draws
    it first) and must hold the menu's own entries — anything else is left exactly as drawn."""
    lines = code.split("\n")
    root = next((i for i, l in enumerate(lines) if l.startswith("    <div ")), None)
    if root is None or root + 1 >= len(lines) or not lines[root + 1].startswith("      <div "):
        return None
    start = root + 1
    if lines[start].rstrip().endswith("/>"):
        return None
    end = next((j for j in range(start + 1, len(lines)) if lines[j] == "      </div>"), None)
    if end is None:
        return None
    block = "\n".join(lines[start:end + 1])
    if len(labels) < 2 or not all(f">{label}<" in block for label in labels[:3]):
        return None
    lines[start:end + 1] = ["      <DrawnRail role={props.role} footer={props.controls} />"]
    first_import = next((i for i, l in enumerate(lines) if l.startswith("import ")), None)
    if first_import is None:
        return None
    lines.insert(first_import + 1, 'import DrawnRail from "@/components/DrawnRail";')
    out = "\n".join(lines)
    # Its props say who is signed in, so the menu offers what that role may open.
    out, n = re.subn(r"(export type \w+Props = \{\n)", r"\1  role?: string;\n", out, count=1)
    return out if n == 1 else None


def _shell_loads(shells: list[dict], drawn: Path) -> list[tuple[str, str]]:
    """Write each shell's own read beside it: ``[(shell key, module name)]``."""
    out = []
    for shell in shells:
        name = f"{shell['name']}.load"
        path = drawn / f"{name}.ts"
        if str(shell.get("load") or "").strip():
            path.write_text(str(shell["load"]), encoding="utf-8")
            out.append((str(shell["key"]), name))
        elif path.is_file():
            path.unlink()
    return out


def _shell_loader(reads: list[tuple[str, str]]) -> str:
    """The layout's one call: every shell's read for the signed-in person,
    run on the server. A read that fails leaves its shell as drawn."""
    if not reads:
        return DEFAULT_SHELL_LOAD
    imports = "\n".join(f'import {{ load as read{i} }} from "./drawn/{name}";' for i, (_k, name) in enumerate(reads))
    table = "\n".join(f"  [{json.dumps(key, ensure_ascii=False)}, read{i}]," for i, (key, _n) in enumerate(reads))
    return (
        "// What each drawn shell shows of the signed-in person: its own read (the shell's `load`).\n"
        'import { currentUser, type PageContext } from "@/sdk/server";\n'
        + imports + "\n\n"
        "const READS: [string, (ctx: PageContext) => Promise<unknown>][] = [\n" + table + "\n];\n\n"
        "export async function loadShell(): Promise<Record<string, Record<string, unknown>>> {\n"
        "  const user = await currentUser();\n"
        "  if (!user) return {};\n"
        "  const ctx: PageContext = { params: {}, searchParams: {}, user };\n"
        "  const out: Record<string, Record<string, unknown>> = {};\n"
        "  await Promise.all(READS.map(async ([key, read]) => {\n"
        "    try {\n"
        "      const value = await read(ctx);\n"
        "      if (value && typeof value === \"object\") out[key] = value as Record<string, unknown>;\n"
        "    } catch (err) {\n"
        "      console.warn(`[shell] ${key} could not be read:`, err);\n"
        "    }\n"
        "  }));\n"
        "  return out;\n"
        "}\n"
    )
