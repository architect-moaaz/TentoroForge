"""The design system a file's frames are drawn with, when it publishes none.

`projection.design_system_from` takes a file's published variables as its
design system (§47), and `palette.from_screens` counts the colours and faces
the frames use when there are none. Neither said what the corners, the
spacing, the body text or the file's own named styles are, so a page held to
a drawing was written against the scaffold's radius and the Tailwind scale.

This reads them off the same frames: Figma's named styles (`Primary/600`, a
text style called `Body/Regular`) by the name the designer gave them, and the
radius, spacing and body size by how often each value is used. Counting, not
judging: a value used once is a one-off, and the scale is what recurs.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Iterable

from services.figma.react_reference import _fill, _hex, _walk

#: A value must recur this often to be part of a scale rather than a one-off.
MIN_USES = 3
#: A corner radius this large rounds any control into a pill.
PILL = 100


def _documents(screens: Iterable[Any]) -> list[dict]:
    out = []
    for screen in screens:
        structure = getattr(screen, "structure", None) or {}
        document = structure.get("document")
        if isinstance(document, dict):
            out.append(document)
    return out


def named_styles(documents: list[dict]) -> dict[str, dict[str, str]]:
    """``{"colors": {style name: hex}, "text": {style name: "family size/weight/line"}}``
    for every named style a frame applies."""
    names: dict[str, str] = {}
    for document in documents:
        for style_id, meta in (document.get("_styles") or {}).items():
            if isinstance(meta, dict) and meta.get("name"):
                names[str(style_id)] = str(meta["name"])
    colors: dict[str, str] = {}
    text: dict[str, str] = {}
    for document in documents:
        for node in _walk(document):
            refs = node.get("styles") if isinstance(node.get("styles"), dict) else {}
            fill = names.get(str(refs.get("fill") or refs.get("fills") or ""))
            if fill and fill not in colors:
                value = _fill(node)
                if value.startswith("#"):
                    colors[fill] = value.split("/", 1)[0]
            face = names.get(str(refs.get("text") or ""))
            style = node.get("style") if isinstance(node.get("style"), dict) else {}
            if face and face not in text and style.get("fontSize"):
                text[face] = " ".join(x for x in (
                    str(style.get("fontFamily") or ""), f"{int(round(float(style['fontSize'])))}px",
                    str(int(style["fontWeight"])) if style.get("fontWeight") else "",
                    f"/{int(round(float(style['lineHeightPx'])))}px" if style.get("lineHeightPx") else "") if x)
    return {"colors": colors, "text": text}


def _scale(counter: Counter, names: tuple[str, ...]) -> dict[str, str]:
    """The recurring values, smallest first, under ``names`` — as many names
    as there are values, spread across the range."""
    values = sorted(v for v, n in counter.items() if n >= MIN_USES and v > 0)
    if not values:
        return {}
    if len(values) > len(names):
        step = (len(values) - 1) / (len(names) - 1)
        values = [values[round(i * step)] for i in range(len(names))]
    picked = names if len(values) == len(names) else names[:len(values)]
    return {name: f"{value}px" for name, value in zip(picked, values)}


def scales(documents: list[dict]) -> dict[str, dict[str, str]]:
    """The radius and spacing scales and the body text the frames recur to."""
    radii: Counter = Counter()
    spacing: Counter = Counter()
    body: Counter = Counter()
    lines: Counter = Counter()
    families: Counter = Counter()
    for document in documents:
        for node in _walk(document):
            if node.get("cornerRadius"):
                radii[int(round(float(node["cornerRadius"])))] += 1
            if node.get("layoutMode") in ("HORIZONTAL", "VERTICAL"):
                for key in ("itemSpacing", "paddingTop", "paddingLeft"):
                    if node.get(key):
                        spacing[int(round(float(node[key])))] += 1
            if str(node.get("type") or "") == "TEXT":
                style = node.get("style") if isinstance(node.get("style"), dict) else {}
                if style.get("fontFamily"):
                    families[str(style["fontFamily"])] += len(str(node.get("characters") or "")) or 1
                if style.get("fontSize"):
                    size = int(round(float(style["fontSize"])))
                    body[size] += len(str(node.get("characters") or "")) or 1
                    if style.get("lineHeightPx"):
                        lines[(size, int(round(float(style["lineHeightPx"]))))] += 1
    out: dict[str, dict[str, str]] = {}
    # A PILL IS NOT A CORNER. A radius past half of any control's height draws
    # a fully rounded shape, and pills are what a design draws most often —
    # one real file's commonest radius was 999, which as `--radius` made every
    # card and input a capsule. They are `full`; the scale is the rest.
    pills = sum(n for v, n in radii.items() if v >= PILL)
    corners = Counter({v: n for v, n in radii.items() if v < PILL})
    radius = _scale(corners, ("sm", "md", "lg", "xl"))
    if radius:
        # `--radius` is the one components ask for: the corner drawn most.
        radius["md"] = f"{corners.most_common(1)[0][0]}px"
    if pills >= MIN_USES:
        radius["full"] = "9999px"
    if radius:
        out["radius"] = radius
    space = _scale(spacing, ("xs", "sm", "md", "lg", "xl", "2xl"))
    if space:
        out["spacing"] = space
    if body:
        # THE BODY IS THE SIZE MOST WORDS ARE SET IN, and its line height the
        # one that size is drawn with most.
        size = body.most_common(1)[0][0]
        line = max((n, h) for (sz, h), n in lines.items() if sz == size)[1] if any(
            sz == size for sz, _h in lines) else 0
        out["typography"] = {"baseSize": f"{size}px", **({"lineHeightBase": f"{line}px"} if line else {})}
    if families:
        # THE FACE MOST WORDS ARE SET IN — loaded by the app, or a drawn page
        # written in `font-['Inter']` renders in the browser's serif.
        out.setdefault("typography", {})["fontFamilyBase"] = families.most_common(1)[0][0]
    return out


def drawn_system(screens: Iterable[Any]) -> dict[str, dict[str, str]]:
    """The design-system buckets the frames state: named colours and text
    styles, and the radius, spacing and body-text scales."""
    documents = _documents(screens)
    if not documents:
        return {}
    named = named_styles(documents)
    out = scales(documents)
    if named["colors"]:
        out["namedColors"] = named["colors"]
    if named["text"]:
        out["textStyles"] = named["text"]
    return out


_PRESSABLE = re.compile(r"\b(button|btn|cta)\b", re.I)


def _saturated(hex_colour: str) -> bool:
    from services.figma.palette import _luminance, _saturation
    return _saturation(hex_colour) >= 0.35 and 0.03 <= _luminance(hex_colour) <= 0.85


def _action_coloured(hex_colour: str) -> bool:
    """A colour a button can be painted in: not grey and not near white. A
    DARK ONE COUNTS. Criterion's buttons are deep indigo (#191359, luminance
    0.012); `_saturated`'s floor dropped every one of them, and the app's
    primary came out the red of the bell's unread dot (kkb5mzo3, 2026-11-03)."""
    from services.figma.palette import _luminance, _saturation
    return _saturation(hex_colour) >= 0.35 and _luminance(hex_colour) <= 0.85


def _area(node: dict) -> float:
    box = node.get("absoluteBoundingBox") or {}
    return float(box.get("width") or 0) * float(box.get("height") or 0)


#: How much of a button a child must cover to be the button's paint.
_COVERS = 0.5


def action_colours(documents: list[dict]) -> Counter:
    """The saturated fills of what a person presses: a node the prototype
    links from, or one the designer named a button. The primary colour is
    the one actions are painted in, not the one drawn most — on one real file
    the count badges outnumbered the single blue button on every screen, and
    the app's primary came out coral.

    A button with no fill of its own is painted by a child that covers it, not
    by any child: the notification bell's unread dot is its child too."""
    seen: Counter = Counter()
    for document in documents:
        for node in _walk(document):
            if not (node.get("interactions") or _PRESSABLE.search(str(node.get("name") or ""))):
                continue
            colour = _fill(node)
            if colour == "gradient":
                # A BUTTON PAINTED IN A GRADIENT is painted in its first stop: Ditans' "Apply now",
                # "Accept offer" and "Send request" are blue-to-blue gradients, and counting solid
                # fills alone never saw them (2026-12-11).
                colour = (gradient_stops(node) or ("",))[0]
            if not colour.startswith("#") or "/" in colour:
                whole = _area(node)
                child = next((c for c in node.get("children") or []
                              if isinstance(c, dict) and str(c.get("type") or "") != "TEXT"
                              and _fill(c).startswith("#") and "/" not in _fill(c)
                              and (not whole or _area(c) >= _COVERS * whole)), None)
                colour = _fill(child) if child else ""
            if colour.startswith("#") and "/" not in colour and _action_coloured(colour):
                seen[colour] += 1
    return seen


def gradient_stops(node: dict) -> tuple[str, str] | None:
    """The first and last stop of ``node``'s first visible gradient fill, as `#rrggbb`."""
    for fill in node.get("fills") or []:
        if not isinstance(fill, dict) or fill.get("visible") is False:
            continue
        if not str(fill.get("type") or "").startswith("GRADIENT"):
            return None
        stops = [_hex(s.get("color")) for s in fill.get("gradientStops") or [] if isinstance(s, dict)]
        stops = [s for s in stops if s]
        return (stops[0], stops[-1]) if stops else None
    return None


def action_gradient(documents: list[dict]) -> tuple[str, str] | None:
    """The gradient the design's buttons are painted in, when they agree on one
    (used at least `MIN_USES` times): the brand gradient, as drawn."""
    seen: Counter = Counter()
    for document in documents:
        for node in _walk(document):
            if not (node.get("interactions") or _PRESSABLE.search(str(node.get("name") or ""))):
                continue
            stops = gradient_stops(node) if _fill(node) == "gradient" else None
            if stops and stops[0] != stops[1]:
                seen[stops] += 1
    if not seen:
        return None
    stops, n = seen.most_common(1)[0]
    return stops if n >= MIN_USES else None


#: A divider is a line: this thin (px) across, at least this long.
_LINE_THIN, _LINE_LONG = 2, 16


def divider_colour(documents: list[dict]) -> str:
    """The colour of the lines drawn INSIDE things — a table's row rules, a card's
    divider — when they agree on one: thin, long shapes and line strokes, not
    saturated (a thin blue bar is a progress bar, not a rule). "" when they do not."""
    from services.figma.palette import _saturation
    seen: Counter = Counter()
    for document in documents:
        for node in _walk(document):
            kind = str(node.get("type") or "")
            if kind == "TEXT":
                continue
            if kind == "LINE":
                for stroke in node.get("strokes") or []:
                    if isinstance(stroke, dict) and stroke.get("type") == "SOLID" and stroke.get("visible") is not False:
                        seen[_hex(stroke.get("color"))] += 1
                        break
                continue
            box = node.get("absoluteBoundingBox") or {}
            w, h = float(box.get("width") or 0), float(box.get("height") or 0)
            if not (w and h and min(w, h) <= _LINE_THIN and max(w, h) >= _LINE_LONG):
                continue
            colour = _fill(node)
            if colour.startswith("#") and "/" not in colour:
                seen[colour] += 1
    for colour, n in seen.most_common():
        if colour and n >= MIN_USES and _saturation(colour) < 0.35:
            return colour
    return ""


#: What a chip, a badge or a tag is called; and how tall one can be (px).
_CHIPPISH = re.compile(r"(chip|badge|tag|pill|status)", re.I)
_CHIP_MAX_H = 40
#: A status is named by its hue, as people read it: red is wrong, amber needs
#: you, green is done, blue tells you something. Hue ranges, degrees.
_STATUS_HUES = (("danger", 345, 15), ("warning", 20, 55), ("success", 90, 170), ("info", 185, 235))


def status_colours(documents: list[dict]) -> dict[str, str]:
    """The status colours the drawing's chips are painted in: `success`, `warning`,
    `danger`, `info` (the chip's words) and `<status>Subtle` (its light fill), by
    the hue of the words. A status no chip is drawn in is left out — the design
    did not say it. A grey chip is no status; a hue outside the four (Ditans'
    purple "Approve") is a category, not a status."""
    from services.figma.palette import _hue, _luminance, _saturation
    seen: dict[str, Counter] = {}
    for document in documents:
        for node in _walk(document):
            if str(node.get("type") or "") == "TEXT" or not _CHIPPISH.search(str(node.get("name") or "")):
                continue
            box = node.get("absoluteBoundingBox") or {}
            if float(box.get("height") or 0) > _CHIP_MAX_H:
                continue
            fill = _fill(node)
            words = next((n for n in _walk(node) if str(n.get("type") or "") == "TEXT"), None)
            ink = _fill(words) if words else ""
            if not (fill.startswith("#") and "/" not in fill and ink.startswith("#") and "/" not in ink):
                continue
            if _luminance(fill) < 0.75 or _saturation(ink) < 0.35:
                continue
            hue = _hue(ink)
            for role, lo, hi in _STATUS_HUES:
                if (lo <= hue <= hi) if lo < hi else (hue >= lo or hue <= hi):
                    seen.setdefault(role, Counter())[(ink, fill)] += 1
                    break
    out: dict[str, str] = {}
    for role, pairs in seen.items():
        (ink, fill), n = pairs.most_common(1)[0]
        if sum(pairs.values()) >= MIN_USES:
            out[role], out[role + "Subtle"] = ink, fill
    return out
