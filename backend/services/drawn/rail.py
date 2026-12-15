"""A drawn sidebar, written as a working menu: the app's `DrawnRail`.

`rail_parts` says which layer of the drawing is a heading, a row, a group
header or a sub-entry. This draws ONE of each — with its words and its icon left
open — and fills them from the menu the drawing shows, each entry led to the page
it goes to. The look is the designer's; the words, the icons and the links are
data. No model is asked: the drawing and the design's decisions say it all.

Two halves, because the pages' routes are decided after the drawing is read:

    `build`   at conversion: the drawn templates as markup (needs the drawing)
    `source`  at projection: the file the app renders (needs the routes)

WHAT IS NOT DRAWN. The drawing's person card, plan card and utilities hold the
design's EXAMPLE data ("Sara Ahmed", "Trial · 7 days"): drawn as they are they
would show it to everyone who signs in. The rail's foot is the application's own
controls (the real person, their organisation, notifications) instead, and what
was left out is reported (`Built.left_out`), so it is seen rather than missing.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Callable

from services.drawn import rail_parts as R
from services.drawn.shell import _box
from services.drawn.tsx import Emitter, _indent, _px

#: A drawn layer with more words than this is not a brand mark.
BRAND_WORDS = 4


@dataclass
class Built:
    """The rail's drawn pieces as markup, with the links still to be found."""
    #: Classes of the rail itself, of the menu's box, of the box a group opens.
    root: str = ""
    nav: str = ""
    submenu: str = ""
    dark: bool = False
    #: The layers drawn above the menu, as markup (the brand mark).
    header: str = ""
    #: Component name -> its source. `Heading`, `Row`, `RowCount`, `Group`, `Child`.
    templates: dict[str, str] = field(default_factory=dict)
    #: The menu as drawn, in order: ``{kind, label, icon, count, children}``.
    items: list[dict] = field(default_factory=list)
    #: Layers of the sidebar not drawn (example people and plans), by name.
    left_out: list[str] = field(default_factory=list)
    #: The look of the page you are on, drawn lit: classes for the box (fill, corners)
    #: of an entry whose kind has no lit drawing of its own.
    lit_fill: str = ""


def _words(node: dict) -> list[str]:
    return R._walk_text(node)


def _luminance(node: dict) -> float | None:
    for fill in node.get("fills") or []:
        if isinstance(fill, dict) and fill.get("type") == "SOLID" and fill.get("visible") is not False:
            c = fill.get("color") or {}
            return 0.299 * float(c.get("r", 0)) + 0.587 * float(c.get("g", 0)) + 0.114 * float(c.get("b", 0))
    return None


def _classes(emitter: Emitter, node: dict, parent: dict | None) -> tuple[str, dict]:
    style: dict[str, str] = {}
    classes = [*emitter._layout_classes(node), *emitter._size_classes(node, parent), *emitter._paint_classes(node, style)]
    if node.get("clipsContent"):
        classes.append("overflow-hidden")
    return " ".join(dict.fromkeys(c for c in classes if c)), style


def _slotted(emitter: Emitter, entry: R.Entry, parent: dict | None, icon_key: str) -> str:
    """The entry's own markup with its words (and count) as props and its icon as a prop."""
    counts = set()
    if entry.count_node is not None:
        counts = {id(t) for t in _text_nodes(entry.count_node)}

    def slot(text: dict) -> str | None:
        if text is entry.text_node:
            return "label"
        return "count" if id(text) in counts else None

    emitter.text_slot = slot
    try:
        jsx = emitter.element(entry.node, parent, 2)
    finally:
        emitter.text_slot = None
    if entry.icon_node is not None:
        src = emitter.assets.svg(entry.icon_node)
        jsx = jsx.replace(f'src="{src}"', f"src={{props.{icon_key}}}", 1)
    if entry.arrow_node is not None:
        # The arrow is marked, so the open/close switch can turn it.
        arrow = emitter.assets.svg(entry.arrow_node)
        jsx = jsx.replace(f'src="{arrow}"', f'data-arrow="" src="{arrow}"', 1)
    return jsx


def _text_nodes(node: dict) -> list[dict]:
    out = [node] if node.get("type") == "TEXT" else []
    for child in node.get("children") or []:
        if isinstance(child, dict):
            out.extend(_text_nodes(child))
    return out


def _component(name: str, props: str, jsx: str) -> str:
    return f"function {name}(props: {{ {props} }}) {{\n  return (\n{_indent(jsx, 4)}  );\n}}\n"


def _plain(parts: R.RailParts, kind: str, *, counted: bool | None = None) -> R.Entry | None:
    """The entry whose look is the template: not the lit one, which is that page's."""
    same = [e for e in parts.entries if e.kind == kind and (counted is None or bool(e.count) == counted)]
    return next((e for e in same if not e.lit), same[0] if same else None)


def build(parts: R.RailParts, emitter: Emitter, parent: dict | None = None) -> Built:
    """The drawn templates and what surrounds the menu, as markup."""
    built = Built()
    built.root, _ = _classes(emitter, parts.sidebar, parent)
    # A rail is for a desktop; a phone has the frame's own menu button. It scrolls
    # with the page's height, and so does the menu in it.
    # The screen's height, held while the page scrolls: inside the drawn frame nothing else gives it one, and its
    # menu box (flex-1, basis 0) squashed to nothing (Ditans by-hand build, 2026-12-11).
    built.root = re.sub(r"(^| )flex( |$)", r"\1hidden md:flex\2", built.root, count=1) + " h-screen sticky top-0"
    # THE RAIL ITSELF NEVER CLIPS: the menu box scrolls (below), and the controls at its foot open
    # their menus over the page — clipped by the rail, the account menu ran off the screen.
    built.root = " ".join(c for c in built.root.split() if not c.startswith("overflow-"))
    built.nav, _ = _classes(emitter, parts.nav, parts.nav_parent or parts.sidebar)
    built.nav = built.nav.replace("overflow-hidden", "overflow-y-auto")
    lum = _luminance(parts.sidebar)
    built.dark = lum is not None and lum < 0.4
    sub = next((e for e in parts.entries if e.kind == R.SUBMENU), None)
    if sub is not None:
        built.submenu, _ = _classes(emitter, sub.node, parts.nav)
    # Above the menu: the brand mark only. Below: nothing drawn — the foot is the app's own.
    for i, layer in enumerate(parts.header):
        if i == 0 and len(" ".join(_words(layer)).split()) <= BRAND_WORDS:
            built.header += emitter.element(layer, parts.sidebar, 3)
        else:
            built.left_out.append(str(layer.get("name") or ""))
    built.left_out += [str(layer.get("name") or "") for layer in parts.footer if _words(layer)]
    for name, kind, counted, props in (("Heading", R.HEADING, None, "label: string"),
                                       ("Row", R.ROW, False, "label: string; icon: string"),
                                       ("RowCount", R.ROW, True, "label: string; icon: string; count: string"),
                                       ("Group", R.GROUP, None, "label: string; icon: string"),
                                       ("Child", R.CHILD, None, "label: string")):
        entry = _plain(parts, kind, counted=counted)
        if entry is None and name == "Row":
            entry = _plain(parts, kind)      # every row carries a count: the plain one is without it
        if entry is not None:
            built.templates[name] = _component(name, props, _slotted(emitter, entry, parts.nav, "icon"))
    # The page you are on, as drawn: one lit look per kind the drawing lit.
    for name, kind, props in (("RowLit", R.ROW, "label: string; icon: string; count?: string"),
                              ("GroupLit", R.GROUP, "label: string; icon: string"),
                              ("ChildLit", R.CHILD, "label: string")):
        lit = next((e for e in parts.entries if e.kind == kind and e.lit), None)
        if lit is None:
            continue
        built.templates[name] = _component(name, props, _slotted(emitter, lit, parts.nav, "icon"))
        if not built.lit_fill:
            classes, _ = _classes(emitter, lit.node, parts.nav)
            built.lit_fill = " ".join(c for c in classes.split() if c.startswith(("bg-", "rounded", "border")))
    owner: dict | None = None
    for e in parts.entries:
        if e.kind == R.SUBMENU:
            continue
        item = {"kind": e.kind if e.kind != R.CHILD else R.CHILD, "label": e.label, "icon": "", "count": e.count,
                "children": []}
        if e.icon_node is not None:
            item["icon"] = emitter.assets.svg(e.icon_node)
        if e.kind == R.CHILD:
            if owner is not None:
                owner["children"].append({"label": e.label})
            continue
        owner = item if e.kind == R.GROUP else None
        built.items.append(item)
    return built


def source(built: Built, resolve: Callable[[str], str], *, app_name: str = "",
           roles_of: Callable[[str], list[str]] | None = None) -> str:
    """The file the app renders. ``resolve(label)`` is the page an entry named so
    leads to, or "" where it leads nowhere (it is then drawn, but not a link).
    ``roles_of(route)`` is who may open that page — [] for everyone signed in; an
    entry is shown only to them, as the application's own rails do."""
    def who(route: str) -> list[str]:
        return list((roles_of(route) if roles_of and route else None) or [])
    items = []
    for it in built.items:
        href = "" if it["kind"] in (R.HEADING, R.GROUP) else resolve(it["label"])
        children = []
        for c in it["children"]:
            to = resolve(c["label"]) or ""
            children.append({"label": c["label"], "href": to, "roles": who(to)})
        items.append({**it, "href": href or "", "roles": who(href or ""), "children": children})
    templates = "\n".join(built.templates.values())
    has = lambda name: name in built.templates  # noqa: E731
    tone = "dark" if built.dark else "light"
    # What shows where you are: the lit look as drawn when the drawing lit this kind of
    # entry, else the fill of the one it did light; failing both, the mark alone.
    fill = json.dumps(built.lit_fill)
    body = [
        '"use client";',
        'import * as React from "react";',
        'import { usePathname } from "next/navigation";',
        "",
        "// The design's own sidebar, written as the menu it shows: its look as drawn, its words, its icons",
        "// and its links as data. Groups open and close; the page you are on is lit as the drawing lights one.",
        "// Written by the drawing projector (services/drawn/rail.py).",
        "export const DRAWN_RAIL = true;",
        "",
        "type Child = { label: string; href: string; roles: string[] };",
        "type Item = { kind: string; label: string; icon: string; count: string; href: string; roles: string[]; "
        "children: Child[] };",
        f"const RAIL: Item[] = {json.dumps(items, indent=2, ensure_ascii=False)};",
        "",
        "// WHO SEES WHAT: an entry is shown to the roles that may open its page ([] = everyone signed in),",
        "// as the application's own rails do. A group none of whose entries are left is not shown, and",
        "// nor is a heading with nothing under it.",
        "function mayOpen(roles: string[], role: string) {",
        "  return !roles.length || roles.includes(role);",
        "}",
        "function forRole(rail: Item[], role: string): Item[] {",
        "  const kept: Item[] = [];",
        "  for (const item of rail) {",
        "    if (!mayOpen(item.roles, role)) continue;",
        "    const children = item.children.filter((c) => mayOpen(c.roles, role));",
        "    if (item.children.length > 0 && children.length === 0) continue;",
        "    kept.push({ ...item, children });",
        "  }",
        "  return kept.filter((item, i) => item.kind !== \"heading\" || (i + 1 < kept.length && kept[i + 1].kind !== \"heading\"));",
        "}",
        f"const LIT_FILL = {fill};",
        "",
        "// Where you are, in the menu's own words: \"My Jobs › My applications\" — the group an entry sits in,",
        "// then the entry. \"\" where the menu does not hold the page. The drawn frame's trail reads it.",
        "export function railTrail(path: string): string {",
        "  const at = (href: string) => !!href && (path === href.split(\"?\")[0] || path.startsWith(href.split(\"?\")[0] + \"/\"));",
        "  for (const item of RAIL) {",
        "    const child = item.children.find((c) => at(c.href));",
        "    if (child) return `${item.label} › ${child.label}`;",
        "    if (at(item.href)) return item.label;",
        "  }",
        "  return \"\";",
        "}",
        "",
        "// The page you are on: the entry whose address (its query left aside) is the longest start of the path —",
        "// so a record under an entry (\"/offers/123\" under \"/offers\") lights that entry, as the trail names it.",
        "function lit(path: string): string {",
        "  let best = \"\";",
        "  for (const h of RAIL.flatMap((i) => [i.href, ...i.children.map((c) => c.href)])) {",
        "    const bare = h.split(\"?\")[0];",
        "    if (bare && (path === bare || (bare !== \"/\" && path.startsWith(bare + \"/\"))) && bare.length > best.length) best = bare;",
        "  }",
        "  return best;",
        "}",
        "function here(href: string, path: string) {",
        '  return !!href && href.split("?")[0] === lit(path);',
        "}",
        "",
        "// An entry that leads somewhere is a link; one that goes nowhere yet is drawn, and left as it is.",
        "function Link(props: { href: string; lit?: React.ReactNode; children: React.ReactNode }) {",
        "  const on = here(props.href, usePathname());",
        "  return props.href ? (",
        '    <a href={props.href} data-nav-item="" suppressHydrationWarning aria-current={on ? "page" : undefined}',
        '       className={"block no-underline" + (on && !props.lit ? " " + LIT_FILL : "")}>'
        "{on && props.lit ? props.lit : props.children}</a>",
        "  ) : (",
        '    <div data-nav-soon="" title="Not part of this demo yet" className="block cursor-default">'
        "{props.children}</div>",
        "  );",
        "}",
        "",
        templates,
    ]
    if has("Group"):
        sub = f'<div className="{built.submenu}">' if built.submenu else "<div>"
        child = ("<Link key={c.label} href={c.href}" + (" lit={<ChildLit label={c.label} />}" if has("ChildLit") else "")
                 + "><Child label={c.label} /></Link>" if has("Child")
                 else "<Link key={c.label} href={c.href}><p>{c.label}</p></Link>")
        head = ("inside ? <GroupLit label={item.label} icon={item.icon} /> : <Group label={item.label} icon={item.icon} />"
                if has("GroupLit") else "<Group label={item.label} icon={item.icon} />")
        body += [
            "// A group header: a click opens or closes what is under it. It starts open when the page",
            "// you are on is one of its entries, and opens when you arrive at one.",
            "function Section(props: { item: Item }) {",
            "  const { item } = props;",
            "  const path = usePathname();",
            "  const inside = item.children.some((c) => here(c.href, path));",
            "  const [open, setOpen] = React.useState(inside);",
            "  React.useEffect(() => { if (inside) setOpen(true); }, [inside]);",
            "  const has = item.children.length > 0;",
            "  const toggle = () => setOpen((o) => !o);",
            "  return (",
            "    <>",
            "      {has ? (",
            '        <div data-group="" role="button" tabIndex={0} aria-expanded={open} onClick={toggle}',
            '             onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } }}',
            '             className="cursor-pointer">{' + head + "}</div>",
            "      ) : (",
            "        <div>{" + head + "}</div>",
            "      )}",
            f"      {{has && open && {sub}{{item.children.map((c) => ({child}))}}</div>}}",
            "    </>",
            "  );",
            "}",
            "",
        ]
    # The tracker the layout runs paints the page you are on its own way; here the
    # drawing's look is used instead, so that paint is put back.
    css = ('[data-shell-nav][data-drawn-rail][data-tone] [data-nav-item][data-active="true"]'
           "{background:none!important;color:inherit!important;font-weight:inherit!important}"
           "[data-drawn-rail] [data-arrow]{transition:transform .15s}"
           '[data-drawn-rail] [data-group][aria-expanded="false"] [data-arrow]{transform:rotate(-90deg)}'
           # The bell's and the account's menus open UP and to the right: at the foot of a rail
           # there is no room below them (they opened down, off the screen).
           "[data-drawn-rail] [data-rail-footer] .absolute.z-50{top:auto;bottom:100%;margin-top:0;"
           "margin-bottom:.5rem;left:0;right:auto}")
    body += [
        "export default function DrawnRail(props: { groups?: unknown; appName?: string; caption?: string; role?: string; "
        "footer?: React.ReactNode }) {",
        "  return (",
        f'    <nav data-shell-nav="" data-drawn-rail="" data-tone="{tone}" className="{built.root}">',
        f"      <style>{{{json.dumps(css)}}}</style>",
        built.header.rstrip("\n") if built.header else "",
        f'      <div className="{built.nav}">',
        '        {forRole(RAIL, props.role ?? "").map((item, i) => {',
    ]
    if has("Heading"):
        body.append('          if (item.kind === "heading") return <Heading key={i} label={item.label} />;')
    if has("Group"):
        body.append('          if (item.kind === "group") return <Section key={i} item={item} />;')
    plain = "<Row label={item.label} icon={item.icon} />"
    counted = "<RowCount label={item.label} icon={item.icon} count={item.count} />"
    if has("Row") and has("RowCount"):
        row_jsx = "{item.count ? " + counted + " : " + plain + "}"
    elif has("RowCount"):
        row_jsx = counted
    else:
        row_jsx = plain
    lit = ' lit={<RowLit label={item.label} icon={item.icon} count={item.count} />}' if has("RowLit") else ""
    if has("Row") or has("RowCount"):
        body.append("          return (\n            <Link key={i} href={item.href}" + lit + ">" + row_jsx + "</Link>\n          );")
    else:
        body.append("          return null;")
    body += [
        "        })}",
        "      </div>",
        '      {props.footer ? <div data-rail-footer="" className="mx-3 mb-4 flex items-center justify-between gap-2 px-2 py-2">'
        "{props.footer}</div> : null}",
        "    </nav>",
        "  );",
        "}",
        "",
    ]
    return "\n".join(line for line in body if line is not None)
