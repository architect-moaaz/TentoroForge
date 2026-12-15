"""Milestone 3, step 2: IR -> React. Reads ONLY the IR, never the raw Figma JSON. No model.

    figma_json_to_ir(frame)  ->  ir  ->  ir_to_react(ir)  ->  React component

One tag per IR node, written depth first:
  * kind "text"  -> <p> with the font, size, weight, line height, colour and words;
  * kind "icon"  -> <img src="/drawn/<id>.svg">   (the picture Figma renders);
  * kind "image" -> <div> with the photo as its background (/drawn/<id>.png);
  * kind "box"   -> <div> whose classes are its layout, its size and its paint.

Every value is the drawn one, as a Tailwind arbitrary value (gap-x-[8px], bg-[#0443fa]).
The rules are the same as Forge's converter (`services.drawn.tsx`), with this pipeline's
three web-page fixes built in: an "Auto" line height keeps Figma's px, boxes as tall as the
page grow instead of clipping, and a side panel stays on screen while the page scrolls.

The same IR always gives the same code: nothing here is random or depends on the clock.
"""
from __future__ import annotations

import json
from typing import Any

from services.drawn.tsx import _arb, _indent, _px, _text_literal, component_name

_JUSTIFY = {"start": "justify-start", "center": "justify-center", "end": "justify-end", "between": "justify-between"}
_ITEMS = {"start": "items-start", "center": "items-center", "end": "items-end", "baseline": "items-baseline"}

#: A side panel is at most this wide (px) and at least this share of the page's height.
SIDE_PANEL_MAX_WIDTH = 360
SIDE_PANEL_MIN_HEIGHT = 0.9


def ir_to_react(ir: dict, *, scrolls: bool = True, trace_ids: bool = True, name: str | None = None,
                slot: str | None = None, part: bool = False) -> str:
    """One React component's source.

    * a whole page (default): the frame, as tall as the screen at least;
    * ``slot="<node id>"``: a FRAME AROUND PAGES — that node keeps its own look but its
      drawn children are replaced by ``{children}`` (the app shell: sidebar + top bar,
      the page shown where the drawing had its content);
    * ``part=True``: a piece of a page (``ir`` is any node: a page's content, a dialog),
      as wide as where it is put rather than a whole screen."""
    name = name or component_name(ir.get("name") or "Frame")
    growing, pinned = (_growing(ir), _pinned(ir)) if scrolls and not part else (set(), set())
    writer = _Writer(growing=growing - _inside(ir, pinned), pinned=pinned, trace_ids=trace_ids,
                     slot=slot, part=part)
    inner = writer.element(ir, None, 0)
    if slot:
        # `nav` and `controls` are what Forge's drawn-shell wrapper hands a shell
        # (`services/drawn/project._wrapper`); accepted so the shell can be recorded
        # in the Blueprint and framed by Forge itself. Not drawn from yet.
        return ('import type { ReactNode } from "react";\n\n'
                f"export default function {name}({{ children }}: {{ children?: ReactNode; nav?: unknown; "
                "controls?: ReactNode }) {\n"
                f"  return (\n{_indent(inner, 4)}  );\n}}\n")
    return f"export default function {name}() {{\n  return (\n{_indent(inner, 4)}  );\n}}\n"


def ir_assets(ir: dict) -> dict[str, tuple[str, str]]:
    """``{file: (figma node id, "svg" | "png")}`` — the pictures the page refers to, to export."""
    out: dict[str, tuple[str, str]] = {}
    stack = [ir]
    while stack:
        n = stack.pop()
        if n.get("asset"):
            file = n["asset"].rsplit("/", 1)[-1]
            out[file] = (n["id"], file.rsplit(".", 1)[-1])
        stack.extend(n["children"])
    return dict(sorted(out.items()))


# -- the page fixes, decided from the IR --------------------------------------------

def _bottom(n: dict) -> float:
    return n["box"]["y"] + n["box"]["h"]


def _growing(ir: dict) -> set[str]:
    """Boxes as tall as the page: they grow with their content instead of clipping it."""
    edge, out, stack = _bottom(ir) - 1, set(), [ir]
    while stack:
        n = stack.pop()
        if n["kind"] == "box" and _bottom(n) >= edge:
            out.add(n["id"])
            stack.extend(n["children"])
    return out


def _pinned(ir: dict) -> set[str]:
    """Narrow, full-height columns of a page laid out as a row: they stay on screen."""
    if not ir["layout"] or ir["layout"]["direction"] != "row":
        return set()
    height = ir["box"]["h"]
    return {c["id"] for c in ir["children"] if c["kind"] == "box"
            and c["box"]["w"] <= SIDE_PANEL_MAX_WIDTH and c["box"]["h"] >= SIDE_PANEL_MIN_HEIGHT * height}


def _inside(ir: dict, ids: set[str]) -> set[str]:
    out: set[str] = set()

    def walk(n: dict, under: bool) -> None:
        under = under or n["id"] in ids
        if under:
            out.add(n["id"])
        for c in n["children"]:
            walk(c, under)
    walk(ir, False)
    return out


def _flow_child(parent: dict) -> str | None:
    """In a box without auto layout, the column that holds its content stays in the flow
    (so the page grows with it): laid out, hugging its height, drawn at the top; the tallest."""
    best = None
    for c in parent["children"]:
        if c["layout"] and c["size"]["h"] == "hug" and abs(c["box"]["y"] - parent["box"]["y"]) <= 1:
            if best is None or c["box"]["h"] > best[0]:
                best = (c["box"]["h"], c["id"])
    return best[1] if best else None


# -- writing ---------------------------------------------------------------------

class _Writer:
    def __init__(self, *, growing: set[str], pinned: set[str], trace_ids: bool,
                 slot: str | None = None, part: bool = False):
        self.growing, self.pinned, self.trace_ids = growing, pinned, trace_ids
        self.slot, self.part = slot, part

    def element(self, n: dict, parent: dict | None, depth: int) -> str:
        pad = "  " * depth
        sizing = self.size(n, parent)
        if n["kind"] == "icon":
            box = n["box"]
            classes = [c for c in sizing if not c.startswith(("w-[", "h-["))]
            classes += [_arb("w", _px(box["w"])), _arb("h", _px(box["h"])), "shrink-0"]
            node = f'data-node="{n["id"]}" ' if self.trace_ids else ""
            return f'{pad}<img src="{n["asset"]}" alt="" className="{_join(classes)}" {node}/>\n'
        if n["kind"] == "text":
            return self.text(n, sizing, pad)
        style: dict[str, str] = {}
        layout = self.layout(n)
        if "absolute" in sizing:
            layout = [c for c in layout if c != "relative"]
        classes = [*layout, *sizing, *self.paint(n, style)]
        if n["clips"] and n["id"] not in self.growing:
            classes.append("overflow-hidden")
        if n["shape"] == "ellipse":
            classes.append("rounded-full")
        if self.slot and n["id"] == self.slot:
            # the frame's content area: its own look kept, the page shown inside it
            return f"{pad}<div {self.attrs(n, classes, style)}>\n{pad}  {{children}}\n{pad}</div>\n"
        children = "".join(self.element(c, n, depth + 1) for c in n["children"])
        tag = f"{pad}<div {self.attrs(n, classes, style)}"
        return f"{tag}>\n{children}{pad}</div>\n" if children else f"{tag} />\n"

    # -- layout: auto layout becomes flexbox
    def layout(self, n: dict) -> list[str]:
        lay = n["layout"]
        if not lay:
            return ["relative"]
        row = lay["direction"] == "row"
        out = ["flex", "flex-row" if row else "flex-col"]
        if any(c["position"] == "absolute" for c in n["children"]):
            out.append("relative")       # what floats in it is placed against it
        if lay["wrap"]:
            out.append("flex-wrap")
        out += [_JUSTIFY[lay["justify"]], _ITEMS[lay["align"]]]
        if lay["justify"] != "between" and lay["gap"]:
            out.append(_arb("gap-x" if row else "gap-y", _px(lay["gap"])))
        if lay["wrap"] and lay["gap_cross"]:
            out.append(_arb("gap-y" if row else "gap-x", _px(lay["gap_cross"])))
        pads = lay["padding"]
        if len(set(pads)) == 1 and pads[0]:
            out.append(_arb("p", _px(pads[0])))
        else:
            out += [_arb(cls, _px(v)) for v, cls in zip(pads, ("pt", "pr", "pb", "pl")) if v]
        return out

    # -- size: fixed / hug / fill, or placed where drawn
    def size(self, n: dict, parent: dict | None) -> list[str]:
        if parent is None:
            # a piece of a page fills the width it is put in; a whole page fills the screen
            return ["w-full"] if self.part else ["w-full", "min-h-screen"]
        out: list[str] = []
        box, pbox = n["box"], parent["box"]
        free_parent = parent["layout"] is None
        if free_parent and n["id"] == _flow_child(parent):
            out += ["relative", _arb("left", _px(box["x"] - pbox["x"]))]
            if n["size"]["w"] != "hug":
                out.append(_arb("w", _px(box["w"])))
            return out
        if n["position"] == "absolute":
            out.append("absolute")
            pinned_in_flex = not free_parent        # an ABSOLUTE layer inside auto layout keeps its constraints
            cons = (n["constraints"] or {}) if pinned_in_flex else {}
            for axis, start, end, dim, xy, wh, translate in (
                    ("h", "left", "right", "w", "x", "w", "-translate-x-1/2"),
                    ("v", "top", "bottom", "h", "y", "h", "-translate-y-1/2")):
                offset, length, room = box[xy] - pbox[xy], box[wh], pbox[wh]
                rule = cons.get(axis, "")
                if rule in ("LEFT_RIGHT", "TOP_BOTTOM", "SCALE"):
                    out += [_arb(start, _px(offset)), _arb(end, _px(room - offset - length))]
                    continue
                if rule in ("RIGHT", "BOTTOM"):
                    out.append(_arb(end, _px(room - offset - length)))
                elif rule == "CENTER":
                    shift = round(offset + length / 2 - room / 2, 2)
                    out += [_arb(start, f"calc(50%{'+' if shift >= 0 else '-'}{_px(abs(shift))})"), translate]
                else:
                    out.append(_arb(start, _px(offset)))
                if n["size"][dim] != "hug":
                    out.append(_arb(dim, _px(length)))
            return out
        row = parent["layout"]["direction"] == "row"
        for mode, along, dim in ((n["size"]["w"], row, "w"), (n["size"]["h"], not row, "h")):
            if mode == "fill":
                if along:
                    out += ["flex-1", "basis-0", "min-w-0" if dim == "w" else "min-h-0"]
                else:
                    out.append("self-stretch")
                continue
            if mode == "fixed":
                out.append(_arb(dim, _px(box["w" if dim == "w" else "h"])))
            if along:
                out.append("shrink-0")       # a Figma child never shrinks below its content
        if n["grow"] and "flex-1" not in out:
            out.append("flex-1")
        if n["stretch"] and "self-stretch" not in out:
            out.append("self-stretch")
        # the page fixes
        if n["id"] in self.growing:
            out = [c for c in out if c != "min-h-0"]
        if n["id"] in self.pinned:
            out = [c for c in out if c != "self-stretch"] + ["sticky", "top-0", "h-screen", "self-start"]
        return out

    # -- paint: fill, border, radius, shadows, opacity
    def paint(self, n: dict, style: dict) -> list[str]:
        out: list[str] = []
        fill = n["fill"] or {}
        if "color" in fill and fill["color"]:
            out.append(_arb("bg", fill["color"]))
        elif "gradient" in fill:
            g = fill["gradient"]
            stops = ", ".join(f"{c} {round(p * 100)}%" for c, p in g["stops"])
            head = "radial-gradient(circle" if g["type"] == "radial" else f"linear-gradient({g['angle']}deg"
            if g["stops"]:
                style["backgroundImage"] = f"{head}, {stops})"
        elif "image" in fill and n["kind"] == "box":
            style["backgroundImage"] = f"url({n['asset']})"
            style["backgroundSize"] = {"fill": "cover", "fit": "contain"}.get(fill["image"], "cover")
            style["backgroundPosition"] = "center"
        if n["kind"] == "image":
            style["backgroundImage"] = f"url({n['asset']})"
            style["backgroundSize"] = {"fill": "cover", "fit": "contain"}.get(fill.get("image", "fill"), "cover")
            style["backgroundPosition"] = "center"
        border = n["border"]
        if border:
            sides = border["sides"]
            if len(set(sides)) == 1:
                out.append(_arb("border", _px(sides[0])))
            else:
                out += [_arb(cls, _px(v)) for v, cls in zip(sides, ("border-t", "border-r", "border-b", "border-l")) if v]
            if border["color"]:
                out.append(_arb("border", border["color"]))
            if border["dashed"]:
                out.append("border-dashed")
        radius = n["radius"]
        if isinstance(radius, list):
            out += [_arb(cls, _px(v)) for v, cls in zip(radius, ("rounded-tl", "rounded-tr", "rounded-br", "rounded-bl")) if v]
        elif radius:
            out.append("rounded-full" if radius >= 999 else _arb("rounded", _px(radius)))
        if n["shadows"]:
            shadows = [("inset " if s["inset"] else "")
                       + f"{_px(s['x'])} {_px(s['y'])} {_px(s['blur'])} {_px(s['spread'])} {s['color'] or 'rgba(0,0,0,0.1)'}"
                       for s in n["shadows"]]
            out.append(_arb("shadow", ",".join(shadows)))
        if n["opacity"] < 0.995:
            out.append(_arb("opacity", str(n["opacity"])))
        return out

    # -- text
    def text_classes(self, t: dict, *, run: bool = False) -> list[str]:
        out = []
        if t.get("family"):
            out.append(f"font-['{t['family'].replace(' ', '_')}']")
        if t.get("size"):
            out.append(_arb("text", _px(t["size"])))
        if t.get("weight"):
            out.append(f"font-[{int(t['weight'])}]")
        if run:
            if t.get("italic"):
                out.append("italic")
            if t.get("color"):
                out.append(_arb("text", t["color"]))
            return out
        if t.get("line_height"):
            out.append(_arb("leading", _px(t["line_height"])))      # Figma's px, "Auto" included
        if t.get("letter_spacing"):
            out.append(_arb("tracking", _px(t["letter_spacing"])))
        if t.get("italic"):
            out.append("italic")
        out += {"center": ["text-center"], "right": ["text-right"], "justified": ["text-justify"]}.get(t["align"], [])
        out += {"upper": ["uppercase"], "lower": ["lowercase"], "title": ["capitalize"]}.get(t["case"], [])
        out += {"underline": ["underline"], "strikethrough": ["line-through"]}.get(t["decoration"], [])
        if t.get("max_lines"):
            out.append("truncate" if t["max_lines"] <= 1 else f"line-clamp-{t['max_lines']}")
        if t.get("color"):
            out.append(_arb("text", t["color"]))
        if t.get("auto_resize") == "width_and_height":
            out.append("whitespace-nowrap")
        return out

    def text(self, n: dict, sizing: list[str], pad: str) -> str:
        t = n["text"]
        body = _text_literal(t["content"])
        if t["runs"]:
            parts, at = [], 0
            for r in t["runs"]:
                if r["from"] > at:
                    parts.append(_text_literal(t["content"][at:r["from"]]))
                cls = _join(self.text_classes({"size": r.get("size"), "weight": r.get("weight"),
                                               "italic": r.get("italic"), "color": r.get("color")}, run=True))
                parts.append(f'<span className="{cls}">{_text_literal(t["content"][r["from"]:r["to"]])}</span>')
                at = r["to"]
            parts.append(_text_literal(t["content"][at:]))
            body = "".join(parts)
        return f"{pad}<p {self.attrs(n, [*sizing, *self.text_classes(t)], {})}>{body}</p>\n"

    def attrs(self, n: dict, classes: list[str], style: dict) -> str:
        parts = [f'className="{_join(classes)}"']
        if style:
            parts.append("style={" + json.dumps(style, separators=(", ", ": ")) + "}")
        if self.trace_ids:
            parts.append(f'data-node="{n["id"]}"')
        name = n["name"].strip()
        if name and not name.startswith(("Frame", "Group", "Rectangle", "Vector", "Ellipse", "Line")):
            parts.append(f"data-layer={json.dumps(name[:60].replace(chr(92), '/').replace(chr(34), chr(39)), ensure_ascii=False)}")
        return " ".join(parts)


def _join(classes: list[str]) -> str:
    return " ".join(dict.fromkeys(c for c in classes if c))
