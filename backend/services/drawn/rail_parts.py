"""A drawn sidebar, cut into the parts a working menu is built from.

The sidebar a design draws is a picture: every row, heading and group header is
a fixed layer. A working menu needs them as TEMPLATES — one drawn look for a
heading, for a plain row, for a group header (the row with the arrow), for a
row inside a group — to be filled from the app's own menu data (its labels, its
links, its role). This only READS the drawing and says which layer is which.
It writes nothing and asks no model.

Found by SHAPE, not by the designer's layer names: a name like "Nav · Home" is
a hint at best, and a design that names nothing the same way still has rows
that look like rows.

    a heading      one text, nothing else                    ("MY CAREER")
    a sub-entry    one text and a thin guide line            ("Find jobs")
    a row          an icon and a text
    a group header a row with an arrow drawn after its text  ("My Jobs  v")
    a badge        a row that also holds a small count       ("Messages  2")

Anything that fits none of these (the logo, the signed-in person, a plan card)
is left alone: it is the sidebar's header or footer, not its menu.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from services.drawn.shell import _box, _children
from services.drawn.tsx import ICON_MAX, is_vector_only

#: A menu row is a horizontal strip this tall (px).
ROW_MIN, ROW_MAX = 20, 64
#: A guide line is a rectangle this thin.
GUIDE_MAX = 4

HEADING, ROW, GROUP, CHILD, SUBMENU = "heading", "row", "group", "child", "submenu"


@dataclass
class Entry:
    kind: str
    label: str
    node: dict
    #: A group header: the label of the group a sub-entry belongs to.
    parent: str = ""
    #: Drawn lit (the page the picture was drawn on).
    lit: bool = False
    #: A small count drawn on the row ("2"), or "".
    count: str = ""
    #: Drawn with an icon before its text.
    icon: bool = False
    #: The layers it is drawn from: its words, its own icon, the arrow after the
    #: words, the small count. None where the entry has none.
    text_node: dict | None = None
    icon_node: dict | None = None
    arrow_node: dict | None = None
    count_node: dict | None = None


@dataclass
class RailParts:
    sidebar: dict
    #: The layer whose children are the menu.
    nav: dict
    #: The layer that holds the menu (the sidebar itself when it is a direct child).
    nav_parent: dict | None = None
    #: Layers of the sidebar above and below the menu (logo, person, plan card).
    header: list[dict] = field(default_factory=list)
    footer: list[dict] = field(default_factory=list)
    entries: list[Entry] = field(default_factory=list)

    def template(self, kind: str) -> Entry | None:
        """The first entry of that kind: the look every other one is drawn with."""
        return next((e for e in self.entries if e.kind == kind), None)

    def groups(self) -> list[str]:
        return [e.label for e in self.entries if e.kind == GROUP]


def _is_icon(node: dict) -> bool:
    box = _box(node)
    return bool(box) and max(box[2], box[3]) <= ICON_MAX and is_vector_only(node)


def _text_of(node: dict) -> str:
    return " ".join(str(node.get("characters") or "").split())


def _filled(node: dict) -> bool:
    """Drawn with a visible solid fill of its own."""
    return any(isinstance(f, dict) and f.get("type") == "SOLID" and f.get("visible") is not False
               and (f.get("opacity", 1) or 0) > 0 for f in node.get("fills") or [])


def _strip(node: dict) -> bool:
    box = _box(node)
    return node.get("layoutMode") == "HORIZONTAL" and bool(box) and ROW_MIN <= box[3] <= ROW_MAX


def classify(node: dict) -> Entry | None:
    """What kind of menu layer this is, or None when it is not a menu entry."""
    if not _strip(node):
        return None
    kids = _children(node)
    texts = [k for k in kids if k.get("type") == "TEXT"]
    if len(texts) != 1:
        return None
    text = texts[0]
    at = kids.index(text)
    label = _text_of(text)
    if not label:
        return None
    rest = [k for k in kids if k is not text]
    guides = [k for k in rest if k.get("type") == "RECTANGLE" and min(_box(k)[2:] or (99,)) <= GUIDE_MAX]
    icons = [k for k in rest if k not in guides and _is_icon(k)]
    others = [k for k in rest if k not in guides and k not in icons]
    count, count_node = "", None
    for k in others:
        inner = [t for t in _walk_text(k)]
        if len(inner) == 1 and len(inner[0]) <= 4:
            count, count_node = inner[0], k
    if not rest:
        return Entry(HEADING, label, node, text_node=text)
    if guides and not icons:
        return Entry(CHILD, label, node, lit=_filled(node), text_node=text)
    if not icons:
        return None
    # An icon drawn after the text is the arrow; one before it is the row's own.
    after = [k for k in icons if kids.index(k) > at]
    before = [k for k in icons if kids.index(k) < at]
    return Entry(GROUP if after else ROW, label, node, count=count, icon=bool(before), lit=_filled(node),
                 text_node=text, icon_node=before[0] if before else None,
                 arrow_node=after[0] if after else None, count_node=count_node)


def _walk_text(node: dict) -> list[str]:
    out: list[str] = []
    for c in _children(node):
        if c.get("type") == "TEXT" and _text_of(c):
            out.append(_text_of(c))
        out.extend(_walk_text(c))
    return out


def _submenu(node: dict) -> list[Entry] | None:
    """A vertical box holding only sub-entries: what a group header opens."""
    if node.get("layoutMode") != "VERTICAL":
        return None
    found = [classify(k) for k in _children(node)]
    if found and all(e is not None and e.kind == CHILD for e in found):
        return [e for e in found if e is not None]
    return None


def _score(node: dict) -> int:
    n = 0
    for k in _children(node):
        n += 1 if classify(k) else (len(_submenu(k) or []))
    return n


def _find_nav(node: dict, depth: int = 0) -> dict | None:
    """The layer holding the most menu entries: the menu."""
    best, best_score = None, 0
    stack = [(node, 0)]
    while stack:
        n, d = stack.pop()
        s = _score(n)
        if s > best_score:
            best, best_score = n, s
        if d < 4:
            stack.extend((c, d + 1) for c in _children(n))
    return best if best_score >= 3 else None


def cut(sidebar: dict | None) -> RailParts | None:
    """The sidebar's menu and what surrounds it, or None when no menu is found."""
    if not sidebar:
        return None
    nav = _find_nav(sidebar)
    if nav is None:
        return None
    parts = RailParts(sidebar=sidebar, nav=nav)
    # What sits above and below the menu, at whatever depth the menu is nested.
    here = sidebar
    while here is not nav:
        kids = _children(here)
        hold = next((k for k in kids if k is nav or _contains(k, nav)), None)
        if hold is None:
            break
        at = kids.index(hold)
        parts.header = parts.header + kids[:at]
        parts.footer = kids[at + 1:] + parts.footer
        if hold is nav:
            parts.nav_parent = here
        here = hold
    owner = ""
    for k in _children(nav):
        entry = classify(k)
        if entry is not None:
            if entry.kind == GROUP:
                owner = entry.label
            elif entry.kind in (HEADING, ROW):
                owner = ""
            parts.entries.append(entry)
            continue
        sub = _submenu(k)
        if sub:
            parts.entries.append(Entry(SUBMENU, owner, k))
            for e in sub:
                e.parent = owner
                parts.entries.append(e)
    _mark_lit(parts)
    return parts


def _contains(node: dict, target: dict) -> bool:
    return any(c is target or _contains(c, target) for c in _children(node))


def _mark_lit(parts: RailParts) -> None:
    """A fill is "lit" only where most of its kind is not filled: when every
    row is filled alike, that is the row's look, not the page it is on."""
    for kind in (ROW, GROUP, CHILD):
        same = [e for e in parts.entries if e.kind == kind]
        if same and sum(e.lit for e in same) * 2 >= len(same):
            for e in same:
                e.lit = False


def describe(parts: RailParts) -> list[str]:
    """One line per entry, for a person to read."""
    out: list[str] = []
    for e in parts.entries:
        if e.kind == SUBMENU:
            out.append(f"    (box opened by {e.label!r})")
            continue
        bits = ["icon" if e.icon else "no icon"]
        bits += [x for x in ("lit" if e.lit else "", f"count {e.count}" if e.count else "",
                             f"in {e.parent!r}" if e.parent else "") if x]
        out.append(f"  {e.kind:8} {e.label!r:24} {', '.join(bits)}")
    return out
