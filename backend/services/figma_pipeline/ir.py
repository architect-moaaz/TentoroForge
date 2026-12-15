"""Milestone 3, step 1: Figma JSON -> IR (our own clean, fixed shape). No model.

Figma says the same thing many ways: a box may be a FRAME, GROUP, INSTANCE or
COMPONENT; a colour is {r, g, b} from 0 to 1; a corner radius is one number,
four numbers or a variable; a button is 600 lines of plugin data. The IR says
each thing ONE way, in plain values:

    {
      "id": "2:2451",                      # the Figma node it came from (tracing)
      "name": "DH / Button",               # the designer's layer name
      "kind": "box" | "text" | "icon" | "image",
      "component": "DH / Button" | None,   # set when it is an instance of a component
      "box": {"x", "y", "w", "h"},         # where it is drawn, from the page's top-left
      "position": "flow" | "absolute",     # laid out by its parent, or placed where drawn
      "size": {"w": "fixed"|"hug"|"fill", "h": ...},
      "layout": None | {"direction": "row"|"column", "gap", "padding": [t, r, b, l],
                        "justify": "start"|"center"|"end"|"between",
                        "align": "start"|"center"|"end"|"baseline", "wrap": bool},
      "fill": None | {"color": "#0443fa"} | {"gradient": {"type", "angle", "stops": [[colour, 0..1]]}}
                   | {"image": "fill"|"fit"|...},
      "border": None | {"color", "width", "sides": [t, r, b, l], "dashed": bool},
      "radius": None | 12 | [tl, tr, br, bl],
      "shadows": [{"x", "y", "blur", "spread", "color", "inset"}],
      "opacity": 1.0,
      "clips": bool,
      "asset": None | "/drawn/<file>.svg" | "/drawn/<file>.png",   # the picture Figma must render
      "constraints": None | {"h": "LEFT"|"RIGHT"|"CENTER"|"LEFT_RIGHT"|"SCALE", "v": ...},
      "grow": bool, "stretch": bool,       # Figma's layoutGrow / layoutAlign STRETCH
      "shape": None | "ellipse",
      "text": None | {"content", "family", "size", "weight", "italic", "line_height",
                      "letter_spacing", "color", "align", "case", "decoration", "runs"},
      "unsupported": ["what this node uses that the IR cannot say yet"],
      "children": [...],
    }

Every key is always present (None when it does not apply), lists keep Figma's
order and numbers are rounded the same way, so the same frame always gives the
same IR. Hidden layers are left out. What the IR cannot express yet is
RECORDED in `unsupported`, never dropped silently.
"""
from __future__ import annotations

import json
import math
from typing import Any

from services.drawn.tsx import Assets, _hex, _visible_paints, is_vector_only

#: 2: + asset, constraints, grow, stretch, shape; layout.gap_cross; text.auto_resize, text.max_lines
IR_VERSION = 2

_JUSTIFY = {"MIN": "start", "CENTER": "center", "MAX": "end", "SPACE_BETWEEN": "between"}
_ALIGN = {"MIN": "start", "CENTER": "center", "MAX": "end", "BASELINE": "baseline"}
_SIZING = {"FIXED": "fixed", "HUG": "hug", "FILL": "fill"}
_CONTAINERS = {"FRAME", "GROUP", "INSTANCE", "COMPONENT", "COMPONENT_SET", "SECTION",
               "RECTANGLE", "ELLIPSE"}
_NORMAL_BLENDS = {None, "", "NORMAL", "PASS_THROUGH"}


def figma_json_to_ir(frame: dict) -> dict:
    """The whole frame as IR: the page's own node plus everything visible inside it."""
    if not isinstance(frame, dict) or not frame.get("id"):
        raise ValueError("figma_json_to_ir needs a Figma node with an id")
    box = frame.get("absoluteBoundingBox") or {}
    origin = (_num(box.get("x")), _num(box.get("y")))
    root = _node(frame, None, origin)
    root["ir_version"] = IR_VERSION
    return root


def ir_to_json(ir: dict) -> str:
    """The IR as text, the same bytes every time (for saving, diffing and fingerprints)."""
    return json.dumps(ir, ensure_ascii=False, indent=1, sort_keys=True)


def ir_stats(ir: dict) -> dict[str, Any]:
    """How many nodes of each kind, and every unsupported feature with how often it occurs."""
    kinds: dict[str, int] = {}
    unsupported: dict[str, int] = {}
    stack = [ir]
    while stack:
        n = stack.pop()
        kinds[n["kind"]] = kinds.get(n["kind"], 0) + 1
        for u in n["unsupported"]:
            unsupported[u] = unsupported.get(u, 0) + 1
        stack.extend(n["children"])
    return {"nodes": sum(kinds.values()), "kinds": dict(sorted(kinds.items())),
            "unsupported": dict(sorted(unsupported.items()))}


# -- one node ----------------------------------------------------------------------

def _node(node: dict, parent: dict | None, origin: tuple[float, float]) -> dict:
    kind = _kind(node, parent)
    unsupported: list[str] = []
    out: dict[str, Any] = {
        "id": str(node.get("id")),
        "name": str(node.get("name") or ""),
        "kind": kind,
        "component": str(node.get("name") or "") if node.get("type") == "INSTANCE" else None,
        "box": _box(node, origin),
        "position": _position(node, parent),
        "size": {"w": _SIZING.get(str(node.get("layoutSizingHorizontal") or "FIXED"), "fixed"),
                 "h": _SIZING.get(str(node.get("layoutSizingVertical") or "FIXED"), "fixed")},
        "layout": _layout(node) if kind == "box" else None,
        "fill": _fill(node, unsupported) if kind in ("box", "image") else None,
        "border": _border(node) if kind in ("box", "image") else None,
        "radius": _radius(node),
        "shadows": _shadows(node, unsupported),
        "opacity": round(_num(node.get("opacity"), 1.0), 3),
        "clips": bool(node.get("clipsContent")),
        # The same file name Forge's converter uses, so pictures exported for one are found by the other.
        "asset": (Assets().svg(node) if kind == "icon"
                  else Assets().png(node) if kind == "image" or _has_image_fill(node) else None),
        "constraints": ({"h": str((node.get("constraints") or {}).get("horizontal") or "LEFT"),
                         "v": str((node.get("constraints") or {}).get("vertical") or "TOP")}
                        if node.get("constraints") else None),
        "grow": bool(node.get("layoutGrow")),
        "stretch": node.get("layoutAlign") == "STRETCH",
        "shape": "ellipse" if node.get("type") == "ELLIPSE" else None,
        "text": _text(node, unsupported) if kind == "text" else None,
        "unsupported": unsupported,
        "children": [],
    }
    if node.get("blendMode") not in _NORMAL_BLENDS:
        unsupported.append(f"blend mode {node.get('blendMode')}")
    if node.get("isMask"):
        unsupported.append("mask")
    if kind == "box":
        out["children"] = [_node(c, node, origin) for c in node.get("children") or []
                           if isinstance(c, dict) and c.get("visible") is not False]
    return out


def _kind(node: dict, parent: dict | None) -> str:
    if node.get("type") == "TEXT":
        return "text"
    if parent is not None and is_vector_only(node):
        return "icon"            # drawn in shapes only: exported from Figma as an SVG
    if node.get("type") not in _CONTAINERS and not node.get("children"):
        return "icon"            # a lone vector, line or star
    paints = _visible_paints(node.get("fills"))
    if paints and all(p.get("type") == "IMAGE" for p in paints) and not node.get("children"):
        return "image"           # a photo: exported from Figma as a PNG
    return "box"


def _has_image_fill(node: dict) -> bool:
    paints = _visible_paints(node.get("fills"))
    return bool(paints) and str(paints[-1].get("type")) == "IMAGE"


def _box(node: dict, origin: tuple[float, float]) -> dict:
    b = node.get("absoluteBoundingBox") or {}
    return {"x": _r(_num(b.get("x")) - origin[0]), "y": _r(_num(b.get("y")) - origin[1]),
            "w": _r(_num(b.get("width"))), "h": _r(_num(b.get("height")))}


def _position(node: dict, parent: dict | None) -> str:
    if parent is None:
        return "flow"
    if node.get("layoutPositioning") == "ABSOLUTE":
        return "absolute"
    return "flow" if parent.get("layoutMode") in ("HORIZONTAL", "VERTICAL") else "absolute"


def _layout(node: dict) -> dict | None:
    mode = node.get("layoutMode")
    if mode not in ("HORIZONTAL", "VERTICAL"):
        return None
    return {
        "direction": "row" if mode == "HORIZONTAL" else "column",
        "gap": _r(_num(node.get("itemSpacing"))),
        "gap_cross": _r(_num(node.get("counterAxisSpacing"))),   # between wrapped lines
        "padding": [_r(_num(node.get(k))) for k in ("paddingTop", "paddingRight", "paddingBottom", "paddingLeft")],
        "justify": _JUSTIFY.get(str(node.get("primaryAxisAlignItems") or "MIN"), "start"),
        "align": _ALIGN.get(str(node.get("counterAxisAlignItems") or "MIN"), "start"),
        "wrap": node.get("layoutWrap") == "WRAP",
    }


def _fill(node: dict, unsupported: list[str]) -> dict | None:
    paints = _visible_paints(node.get("fills"))
    if not paints:
        return None
    if len(paints) > 1:
        unsupported.append(f"{len(paints)} stacked fills (top one kept)")
    top = paints[-1]                       # Figma lists the bottom paint first
    kind = str(top.get("type") or "")
    if kind == "SOLID":
        return {"color": _hex(top.get("color"), _num(top.get("opacity"), 1.0))}
    if kind == "GRADIENT_LINEAR":
        return {"gradient": {"type": "linear", "angle": _angle(top), "stops": _stops(top)}}
    if kind.startswith("GRADIENT_"):
        if kind != "GRADIENT_RADIAL":      # angular and diamond have no CSS twin here
            unsupported.append(f"{kind.lower()} (drawn as radial)")
        return {"gradient": {"type": "radial", "angle": None, "stops": _stops(top)}}
    if kind == "IMAGE":
        return {"image": str(top.get("scaleMode") or "FILL").lower()}
    unsupported.append(f"fill {kind}")
    return None


def _angle(paint: dict) -> int:
    handles = paint.get("gradientHandlePositions") or []
    if len(handles) < 2:
        return 180
    dx = _num(handles[1].get("x")) - _num(handles[0].get("x"))
    dy = _num(handles[1].get("y")) - _num(handles[0].get("y"))
    return round((math.degrees(math.atan2(dy, dx)) + 90) % 360)


def _stops(paint: dict) -> list[list]:
    return [[_hex(s.get("color")), round(_num(s.get("position")), 3)] for s in paint.get("gradientStops") or []]


def _border(node: dict) -> dict | None:
    strokes = [p for p in _visible_paints(node.get("strokes")) if p.get("type") == "SOLID"]
    if not strokes:
        return None
    weight = _num(node.get("strokeWeight"))
    sides = node.get("individualStrokeWeights")
    widths = ([_r(_num(sides.get(k))) for k in ("top", "right", "bottom", "left")]
              if isinstance(sides, dict) else [_r(weight)] * 4)
    if not any(widths):
        return None
    return {"color": _hex(strokes[0].get("color"), _num(strokes[0].get("opacity"), 1.0)),
            "width": max(widths), "sides": widths, "dashed": bool(node.get("strokeDashes"))}


def _radius(node: dict) -> Any:
    radii = node.get("rectangleCornerRadii")
    if isinstance(radii, list) and len(radii) == 4 and len(set(radii)) > 1:
        return [_r(_num(v)) for v in radii]
    value = _num(node.get("cornerRadius"))
    return _r(value) if value else None


def _shadows(node: dict, unsupported: list[str]) -> list[dict]:
    out = []
    for effect in node.get("effects") or []:
        if not isinstance(effect, dict) or effect.get("visible") is False:
            continue
        kind = str(effect.get("type") or "")
        if kind in ("DROP_SHADOW", "INNER_SHADOW"):
            off = effect.get("offset") or {}
            out.append({"x": _r(_num(off.get("x"))), "y": _r(_num(off.get("y"))),
                        "blur": _r(_num(effect.get("radius"))), "spread": _r(_num(effect.get("spread"))),
                        "color": _hex(effect.get("color")), "inset": kind == "INNER_SHADOW"})
        else:
            unsupported.append(f"effect {kind.lower()}")
    return out


def _text(node: dict, unsupported: list[str]) -> dict:
    style = node.get("style") if isinstance(node.get("style"), dict) else {}
    paints = [p for p in _visible_paints(node.get("fills")) if p.get("type") == "SOLID"]
    line = style.get("lineHeightPx")
    overrides = node.get("characterStyleOverrides") or []
    table = node.get("styleOverrideTable") or {}
    runs = []
    if overrides and table:
        chars = str(node.get("characters") or "")
        start = 0
        for i in range(1, len(chars) + 1):
            key = overrides[i - 1] if i - 1 < len(overrides) else 0
            nxt = overrides[i] if i < len(overrides) else 0
            if i == len(chars) or nxt != key:
                if key and str(key) in table:
                    run = table[str(key)] or {}
                    runs.append({"from": start, "to": i, "weight": run.get("fontWeight"),
                                 "italic": run.get("italic"), "size": run.get("fontSize"),
                                 "color": _hex(((run.get("fills") or [{}])[0] or {}).get("color"))})
                start = i
    return {
        "content": str(node.get("characters") or ""),
        "family": style.get("fontFamily"),
        "size": _r(_num(style.get("fontSize"))) or None,
        "weight": int(style["fontWeight"]) if style.get("fontWeight") else None,
        "italic": bool(style.get("italic")),
        # "Auto" line height still has a px value in Figma; it is kept (the browser's own is bigger)
        "line_height": _r(_num(line)) if line else None,
        "letter_spacing": _r(_num(style.get("letterSpacing"))) or None,
        "color": _hex(paints[0].get("color"), _num(paints[0].get("opacity"), 1.0)) if paints else None,
        "align": str(style.get("textAlignHorizontal") or "LEFT").lower(),
        "case": str(style.get("textCase") or "ORIGINAL").lower(),
        "decoration": str(style.get("textDecoration") or "NONE").lower(),
        # width_and_height: one line, as wide as its words; height: wraps at its width
        "auto_resize": str(style.get("textAutoResize") or "NONE").lower(),
        "max_lines": int(style.get("maxLines") or 1) if style.get("textTruncation") == "ENDING" else None,
        "runs": runs,
    }


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _r(value: float) -> float | int:
    """Round to 2 places; a whole number stays an int (12, not 12.0)."""
    v = round(value, 2)
    return int(v) if v == int(v) else v
