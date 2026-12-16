"""What a person can touch on a drawn screen, read from the Figma JSON by shape and position. No model, no cost.

Works on any design: it never depends on a design system's layer names. A name only adds a vote ("Button",
"Field", "Checkbox"...); every decision can be made from the shape alone:

  button      a box with a fill, border or background shape, button-sized, holding one short centred text
  text box    a bordered or filled box, wide, holding left-aligned text (or nothing)
  tick box    a small rounded square beside one text (a circle: a choice of one, "radio")
  chip        a pill, short, holding one short text: a label OR a choice, so it is marked unsure
  icon button a small square box with a fill or border holding only an icon
  link        short text outside any button, coloured unlike the body text, or underlined
  list        2+ sibling boxes built the same way: one item is described, "each has ..."

Flat designs (shapes and texts side by side, nothing grouped, as most hand-made files are) are read by position:
a text lying inside a sibling shape's bounds is that shape's text.

Each item says where it sits: the side bar, the top bar or the page, and how sure the rule is. The unsure ones are
what a person or the agent decides next. Figma's own prototype links (`interactions`) are read too: where a designer
drew them, they are exact and cost nothing.
"""
from __future__ import annotations

import colorsys
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterator

SKIP = {"VECTOR", "BOOLEAN_OPERATION", "STAR", "LINE", "REGULAR_POLYGON", "SLICE"}
HINTS = {
    "button": re.compile(r"\b(button|btn|cta)\b", re.I),
    "text box": re.compile(r"\b(input|field|text ?field|textarea|search ?box|select|dropdown)\b", re.I),
    "tick box": re.compile(r"\b(checkbox|check ?box|cb|radio|toggle|switch)\b", re.I),
    "chip": re.compile(r"\b(chip|tag|pill|badge)\b", re.I),
    "link": re.compile(r"\blink\b", re.I),
}


@dataclass
class Item:
    kind: str
    label: str
    node: str
    region: str = "page"
    sure: bool = True
    group: str = ""                 # tick boxes: the heading they sit under
    in_list: str = ""               # inside a list: the list's name
    why: str = ""
    links: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        out = {"kind": self.kind, "label": self.label, "node": self.node, "region": self.region, "sure": self.sure}
        for k in ("group", "in_list", "why"):
            if getattr(self, k):
                out[k] = getattr(self, k)
        if self.links:
            out["links"] = self.links
        return out


# -- reading a node -------------------------------------------------------------------------------------------------

def box(n: dict) -> tuple[float, float, float, float]:
    b = n.get("absoluteBoundingBox") or {}
    return b.get("x", 0.0), b.get("y", 0.0), b.get("width", 0.0), b.get("height", 0.0)


def visible(n: dict) -> bool:
    return n.get("visible", True) is not False and (n.get("opacity", 1) or 0) > 0.05


def kids(n: dict) -> list[dict]:
    return [c for c in n.get("children") or [] if visible(c)]


def paints(n: dict, key: str = "fills") -> list[dict]:
    return [p for p in n.get(key) or [] if p.get("visible", True) is not False and (p.get("opacity", 1) or 0) > 0.05]


def surface(n: dict) -> bool:
    """It draws something of its own: a fill (not a picture) or a border."""
    fills = [p for p in paints(n) if p.get("type") != "IMAGE"]
    return bool(fills) or (bool(paints(n, "strokes")) and (n.get("strokeWeight") or 1) > 0)


def radius(n: dict) -> float:
    r = n.get("cornerRadius")
    if r is None and n.get("rectangleCornerRadii"):
        r = max(n["rectangleCornerRadii"])
    return float(r or 0)


def texts(n: dict) -> list[dict]:
    if n["type"] == "TEXT":
        return [n] if str(n.get("characters", "")).strip() else []
    return [t for c in kids(n) for t in texts(c)]


def words(n: dict) -> str:
    return clean(" ".join(str(t.get("characters", "")) for t in texts(n)))


def clean(s: str) -> str:
    return " ".join(str(s).split())


def colour(n: dict) -> tuple[float, float, float] | None:
    for p in paints(n):
        if p.get("type") == "SOLID":
            c = p.get("color") or {}
            return c.get("r", 0), c.get("g", 0), c.get("b", 0)
    return None


def hint(n: dict, kind: str) -> bool:
    return bool(HINTS[kind].search(str(n.get("name", ""))))


def walk(n: dict) -> Iterator[dict]:
    yield n
    for c in kids(n):
        yield from walk(c)


def inside(inner: tuple, outer: tuple, slack: float = 2) -> bool:
    ix, iy, iw, ih = inner
    ox, oy, ow, oh = outer
    return ix >= ox - slack and iy >= oy - slack and ix + iw <= ox + ow + slack and iy + ih <= oy + oh + slack


def background(n: dict) -> dict | None:
    """A group drawn as a shape with things on top: the child shape covering the whole group."""
    _, _, w, h = box(n)
    for c in kids(n):
        if c["type"] in ("RECTANGLE", "ELLIPSE", "VECTOR", "FRAME", "INSTANCE") and surface(c):
            _, _, cw, ch = box(c)
            if w and h and cw >= 0.9 * w and ch >= 0.9 * h:
                return c
    return None


def short(s: str, chars: int = 32, n_words: int = 5) -> bool:
    return 0 < len(s) <= chars and len(s.split()) <= n_words


def align(t: dict) -> str:
    return str((t.get("style") or {}).get("textAlignHorizontal") or "LEFT")


def centred(t: dict, n: dict) -> bool:
    """The words sit in the middle: a centred text, or a narrow one placed in the middle."""
    tx, _, tw, _ = box(t)
    x, _, w, _ = box(n)
    if w <= 0:
        return False
    middle = abs((tx + tw / 2) - (x + w / 2)) <= max(0.2 * w, 6)
    return middle and (align(t) == "CENTER" or tw < 0.8 * w)


def content_centred(n: dict) -> bool:
    """What the box holds (icon and words together) sits in its middle: the gaps left and right match."""
    x, _, w, _ = box(n)
    parts = [box(c) for c in kids(n) if c is not background(n) and box(c)[2] < 0.95 * w]
    if w <= 0 or not parts:
        return False
    left = min(p[0] for p in parts) - x
    right = x + w - max(p[0] + p[2] for p in parts)
    return left >= 0 and right >= 0 and abs(left - right) <= max(4, 0.1 * w)


def left_aligned(t: dict, n: dict) -> bool:
    tx, _, tw, _ = box(t)
    x, _, w, _ = box(n)
    return w > 0 and (tx - x) <= 0.25 * w and align(t) != "CENTER" and not (tw < 0.8 * w and centred(t, n))


def saturated(rgb: tuple) -> bool:
    _, s, v = colorsys.rgb_to_hsv(*rgb)
    return s > 0.35 and v > 0.25


# -- the rules ------------------------------------------------------------------------------------------------------

class Reader:
    def __init__(self, frame: dict):
        self.frame = frame
        self.fx, self.fy, self.fw, self.fh = box(frame)
        self.body = self._body_colour()
        self.items: list[Item] = []
        self.links_total = 0
        self.taken: set[str] = set()          # nodes already explained (a button's text is not also a link)
        self.regions = self._regions()

    def _body_colour(self) -> tuple | None:
        count: Counter = Counter()
        for t in walk(self.frame):
            if t["type"] == "TEXT":
                c = colour(t)
                if c:
                    count[tuple(round(v, 2) for v in c)] += len(str(t.get("characters", "")))
        return count.most_common(1)[0][0] if count else None

    def _regions(self) -> list[tuple[str, tuple]]:
        """The side bar and the top bar, found by where and how big they are."""
        out = []
        for n in walk(self.frame):
            if n is self.frame or n["type"] == "TEXT":
                continue
            x, y, w, h = box(n)
            if not (w and h):
                continue
            edge = abs(x - self.fx) < 0.02 * self.fw or abs(x + w - self.fx - self.fw) < 0.02 * self.fw
            if edge and h >= 0.6 * self.fh and w <= 0.25 * self.fw and not any(r == "side bar" for r, _ in out):
                out.append(("side bar", (x, y, w, h)))
            elif (y - self.fy) < 160 and h <= 140 and w >= 0.6 * self.fw and h >= 40 and \
                    not any(r == "top bar" for r, _ in out):
                out.append(("top bar", (x, y, w, h)))
        return out

    def region(self, n: dict) -> str:
        b = box(n)
        for name, r in self.regions:
            if inside(b, r, slack=4):
                return name
        return "page"

    def add(self, kind: str, n: dict, label: str, *, sure: bool = True, why: str = "") -> Item:
        for it in self.items:                     # one item per node and label, however it was reached
            if it.node == str(n.get("id")) and it.label == (label or "(no text)"):
                return it
        item = Item(kind, label or "(no text)", str(n.get("id")), self.region(n), sure, why=why)
        if n.get("interactions"):
            item.links = links_of(n)
        self.items.append(item)
        for d in walk(n):
            self.taken.add(str(d.get("id")))
        return item

    # one node, children first only when it is not itself a thing
    def read(self, n: dict) -> None:
        if not visible(n) or n["type"] in SKIP or str(n.get("id")) in self.taken:
            return
        if n.get("interactions"):
            self.links_total += len(n["interactions"])
        if n is not self.frame and self._thing(n):
            return
        self._list(n)
        self._flat(n)
        self._icon_row(n)
        for c in kids(n):
            self.read(c)
        if n["type"] == "TEXT":
            self._link(n)

    def _thing(self, n: dict) -> bool:
        if n["type"] == "TEXT":
            return False
        x, y, w, h = box(n)
        all_ts = texts(n)
        # the words only: a "✓" or "•" beside them is decoration
        ts = [t for t in all_ts if re.search(r"[A-Za-z0-9]", str(t.get("characters", "")))]
        label = clean(" ".join(str(t.get("characters", "")) for t in ts))
        own = surface(n) or background(n) is not None
        r = max(radius(n), radius(background(n) or {}))
        named = {k for k in HINTS if hint(n, k)}

        # a labelled field: label above, box below (a "Text Field" component)
        boxes = [c for c in kids(n) if c["type"] != "TEXT" and surface(c) and box(c)[2] >= 120 and 28 <= box(c)[3] <= 220
                 and all(left_aligned(t, c) for t in texts(c))]
        if "text box" in named and boxes:
            self.add("text box", n, label, why="a box with left-aligned text, named as a field")
            self.items[-1].label = words(n)
            return True

        # tick box: a small square (or circle) beside one text
        sq = [c for c in kids(n) if c["type"] != "TEXT" and surface(c) and 10 <= box(c)[2] <= 28 and abs(box(c)[2] - box(c)[3]) <= 2]
        others = [c for c in kids(n) if c not in sq]
        if len(sq) == 1 and len(others) == 1 and texts(others[0]) and len(kids(n)) <= 3 and h <= 64:
            circle = radius(sq[0]) >= box(sq[0])[2] / 2 - 1 or sq[0]["type"] == "ELLIPSE"
            self.add("choice of one" if circle else "tick box", n, words(others[0]), sure=not circle,
                     why="a small circle beside a text: a choice, or only a status dot" if circle else "a small square beside a text")
            return True

        if self.region(n) != "page" and len(ts) == 1 and short(label) and 20 <= h <= 60 and \
                any(c["type"] != "TEXT" for c in kids(n)):
            self.add("menu item", n, label, why="a row of the bar holding an icon and a word")
            return True

        if not own:
            # a plain button: rounded, padded, button-high, one short word in the middle; no fill, no border
            if r > 0 and 20 <= h <= 64 and w <= 480 and len(ts) == 1 and short(label) and n.get("layoutMode") \
                    and (centred(ts[0], n) or content_centred(n)):
                self.add("button", n, label, sure="button" in named, why="a rounded padded box around one word (no fill)")
                return True
            return False

        # text box: wide, bordered or filled, text left-aligned (or no text at all)
        # (a box, not an oval; one with no words needs its name to say it is a field)
        if n["type"] in ("FRAME", "INSTANCE", "RECTANGLE", "COMPONENT") and w >= 160 and 28 <= h <= 220 \
                and (ts or "text box" in named) and all(left_aligned(t, n) for t in ts) \
                and len(ts) <= 2 and (paints(n, "strokes") or "text box" in named):
            self.add("text box", n, label, why="a wide bordered box with left-aligned text")
            return True

        if ts and abs(w - h) <= 4 and len(label) <= 3 and "button" not in named:
            for d in walk(n):                               # initials in a tile or an avatar: shown, not touched
                self.taken.add(str(d.get("id")))
            return True
        if ts and short(label) and len(ts) == 1 and (centred(ts[0], n) or content_centred(n)):
            # chip: a pill with short text; a label or a choice
            if h <= 48 and r >= h / 2 - 1 and "button" not in named:
                self.add("chip", n, label, sure=False, why="a pill with a word: a label, or a choice")
                return True
            # button
            if 20 <= h <= 80 and w <= 480:
                self.add("button", n, label, why="a box with one short centred text")
                return True

        # icon button: a small box holding only an icon
        if not ts and 24 <= w <= 56 and abs(w - h) <= 4 and any(c["type"] in SKIP or c["type"] in ("INSTANCE", "GROUP")
                                                                for c in kids(n)):
            self.add("icon button", n, n.get("name", ""), sure=False, why="a small box holding only an icon")
            return True
        return False

    def _link(self, t: dict) -> None:
        if str(t.get("id")) in self.taken:
            return
        s = clean(t.get("characters", ""))
        for m in re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+|https?://\S+|www\.\S+", s):
            self.add("link", t, m.rstrip(".,"), why="an email or web address")
        for run in self._runs(t):
            self.add("link", t, run, sure=False, why="a coloured run of words inside a sentence")
        if any(it.node == str(t.get("id")) for it in self.items):
            return
        c = colour(t)
        underlined = (t.get("style") or {}).get("textDecoration") == "UNDERLINE"
        arrow = bool(re.search(r"(›|»|>>|→|->)\s*$", s))
        differs = c is not None and self.body is not None and saturated(c) and \
            sum(abs(a - b) for a, b in zip(c, self.body)) > 0.5
        if re.search(r"[A-Za-z0-9]", s) and short(s, 40, 6) and (underlined or differs or arrow or hint(t, "link")):
            self.add("link", t, s, sure=arrow or (underlined and differs),
                     why="underlined" if underlined else ("ends in an arrow" if arrow else "coloured unlike the body text"))

    def _icon_row(self, n: dict) -> None:
        """2+ small same-size icons side by side, no words: social links, tool icons... touchable or only shown."""
        icons = [c for c in kids(n) if not texts(c) and str(c.get("id")) not in self.taken
                 and 12 <= box(c)[2] <= 48 and abs(box(c)[2] - box(c)[3]) <= 4]
        if len(icons) < 2 or len(icons) < 0.6 * len(kids(n)):
            return
        ys = [box(c)[1] for c in icons]
        sizes = [box(c)[2] for c in icons]
        if max(ys) - min(ys) > 6 or max(sizes) - min(sizes) > 6:
            return                                          # not one row of alike icons
        name = clean(n.get("name", "")) or "icons"
        for c in sorted(icons, key=lambda c: box(c)[0]):
            item = self.add("icon button", c, clean(c.get("name", "")) or "icon", sure=False,
                            why="one of a row of small icons with no words: a link, or only a picture")
            item.in_list = f"{name} ×{len(icons)}"

    def _runs(self, t: dict) -> list[str]:
        """Words inside a longer text drawn in their own colour: "Currently at Facebook" with Facebook in blue."""
        marks = list(t.get("characterStyleOverrides") or [])
        table = t.get("styleOverrideTable") or {}
        chars = str(t.get("characters", ""))
        if not marks or len(chars) <= 40 or self.body is None:
            return []

        def coloured(k: Any) -> bool:
            style = table.get(str(k)) or {}
            c = colour(style) if style.get("fills") else None
            return c is not None and saturated(c) and sum(abs(a - b) for a, b in zip(c, self.body)) > 0.5

        out, start = [], None
        for i, k in enumerate(marks + [0]):
            hit = coloured(k)
            if hit and start is None:
                start = i
            elif not hit and start is not None:
                word = clean(chars[start:i]).strip(",.;:")
                if re.search(r"[A-Za-z]", word):
                    out.append(word)
                start = None
        return out

    def _flat(self, n: dict) -> None:
        """Shapes and texts side by side: a text lying inside a button-sized sibling shape is a button."""
        cs = kids(n)
        shapes = [c for c in cs if c["type"] in ("RECTANGLE", "ELLIPSE", "VECTOR") and surface(c)]
        loose = [c for c in cs if c["type"] == "TEXT" and str(c.get("id")) not in self.taken]
        for s in shapes:
            sx, sy, sw, sh = box(s)
            on = [t for t in loose if inside(box(t), box(s)) and str(t.get("id")) not in self.taken]
            if len(on) == 1 and 20 <= sh <= 90 and sw <= 480 and short(clean(on[0]["characters"])):
                self.add("button", s, clean(on[0]["characters"]), sure=False,
                         why="a text sitting on a button-sized shape (not grouped in the file)")
                self.taken.add(str(on[0].get("id")))
            elif len(on) >= 2 and sw >= 0.6 * self.fw and sh <= 160:
                for t in on:
                    if short(clean(t["characters"]), 24, 3):
                        self.add("link", t, clean(t["characters"]), sure=False, why="a short word on a bar across the page")
                        self.items[-1].region = "top bar"

    def _list(self, n: dict) -> None:
        """2+ children built the same way: a list. Its first item's things are kept, the rest marked as repeats."""
        cs = [c for c in kids(n) if c["type"] not in ("TEXT",) + tuple(SKIP) and len(texts(c)) >= 2]
        if len(cs) < 2:
            return

        def shape(c: dict) -> tuple:
            x, y, w, h = box(c)
            return (round(w / 8), len(texts(c)), len(kids(c)))
        sig = Counter(shape(c) for c in cs)
        same, count = sig.most_common(1)[0]
        if count < 2:
            return
        members = [c for c in cs if shape(c) == same]
        name = clean(members[0].get("name", "")) or "item"
        before = len(self.items)
        for m in members:                               # items differ in what they offer (Open offer, Confirm...)
            self.read(m)
        found = self.items[before:]
        for it in found:
            it.in_list = f"{name} ×{count}"
        if not found:                                    # a list with nothing to touch: still worth saying
            self.items.append(Item("list", f"{count} × {words(members[0])[:60]}", str(members[0].get("id")),
                                   self.region(members[0]), True, in_list=f"{name} ×{count}",
                                   why="items built the same way"))


def links_of(n: dict) -> list[dict]:
    out = []
    for i in n.get("interactions") or []:
        for a in i.get("actions") or []:
            if a and a.get("destinationId"):
                kind = {"OVERLAY": "overlay", "SWAP": "swap", "CHANGE_TO": "state", "SCROLL_TO": "scroll"}.get(
                    str(a.get("navigation", "")), "navigate")
                out.append({"to": a["destinationId"], "kind": kind, "via": str((i.get("trigger") or {}).get("type", ""))})
    return out


def headings(items: list[Item], frame: dict, boxes: dict[str, tuple] | None = None) -> None:
    """Each tick box gets the heading it sits under: the nearest text above it in its group, not itself a tick."""
    boxes = boxes if boxes is not None else box_index(frame)
    parents: dict[str, dict] = {}
    for n in walk(frame):
        for c in kids(n):
            parents[str(c.get("id"))] = n
    ticks = {it.node: it for it in items if it.kind in ("tick box", "choice of one")}
    labels = {it.label for it in ticks.values()}
    for nid, it in ticks.items():
        p = parents.get(nid)
        y = boxes.get(nid, (0, 0, 0, 0))[1]
        for _ in range(3):
            if p is None:
                break
            above = [t for t in texts(p) if clean(t["characters"]) not in labels and box(t)[1] <= y
                     and short(clean(t["characters"]), 40, 6)]
            if above:
                it.group = clean(max(above, key=lambda t: box(t)[1])["characters"])
                break
            p = parents.get(str(p.get("id")))


def box_index(frame: dict) -> dict[str, tuple]:
    """Every node's box by its id, read in one walk (looked up per item, not walked per item)."""
    out: dict[str, tuple] = {}
    for n in walk(frame):
        out.setdefault(str(n.get("id")), box(n))
    return out


def read_frame(frame: dict) -> dict:
    """Everything touchable on one frame, as plain data."""
    r = Reader(frame)
    r.read(frame)
    boxes = box_index(frame)
    headings(r.items, frame, boxes)
    none = (0, 0, 0, 0)
    r.items.sort(key=lambda it: (["top bar", "side bar", "page"].index(it.region), boxes.get(it.node, none)[1],
                                 boxes.get(it.node, none)[0]))
    return {"frame": str(frame.get("id")), "name": clean(frame.get("name", "")), "prototypeLinks": r.links_total,
            "regions": [name for name, _ in r.regions], "items": [it.as_dict() for it in r.items]}


def summary(result: dict) -> list[str]:
    """A short readable list: the page in full, the bars in one line each."""
    items = result["items"]
    lines = [f"## {result['name']}  (frame {result['frame']})", "",
             f"- Prototype links drawn in Figma: {result['prototypeLinks']}"]
    for region in ("top bar", "side bar"):
        inside_ = [i for i in items if i["region"] == region]
        if inside_:
            lines.append(f"- {region.capitalize()} (later): {len(inside_)} things: " +
                         ", ".join(dict.fromkeys(i["label"] for i in inside_))[:160])
    page = [i for i in items if i["region"] == "page"]
    order = ["text box", "button", "icon button", "link", "tick box", "choice of one", "chip", "list"]
    for kind in order:
        group = [i for i in page if i["kind"] == kind]
        if not group:
            continue
        if kind in ("tick box", "choice of one"):
            lines.append(f"- {kind.capitalize()}es:" if kind == "tick box" else f"- {kind.capitalize()}:")
            for head in dict.fromkeys(i.get("group", "") for i in group):
                labels = [i["label"] for i in group if i.get("group", "") == head]
                lines.append(f"    - {head or '(no heading)'}: " + " | ".join(labels))
            continue
        shown = []
        for i in group:
            tag = f"{i['label']}" + (f" (each of {i['in_list']})" if i.get("in_list") else "") + ("" if i["sure"] else " ?")
            shown.append(tag)
        lines.append(f"- {kind.capitalize()}s: " + " | ".join(dict.fromkeys(shown)))
    lines.append("")
    lines.append("`?` = unsure: the agent or a person decides.")
    return lines
