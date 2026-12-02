"""How the code says things move, read before anything is built.

The look measures what the browser computed for the controls it can see
(`page_look._MOTION_JS`); this reads the classes and props a page or a kit
part writes, so the one who wrote them is told while the code is theirs to
change. Only what is wrong wherever it appears is said here — the bounds that
depend on what moves (a control within 300ms, a dialog within 500ms, a
landing page's entrance longer) are the browser's to measure, because only
the rendered page knows which element is which.

The standards are the ones the kit and the pages already read
(`backend/skills/interface-polish`, distilled from emilkowalski/skills
`review-animations`, MIT)."""
from __future__ import annotations

import re

#: Nothing in an interface takes a second to move.
LONGEST_MS = 1000

_EASE_IN = re.compile(r"(?<![\w-])ease-in(?![\w-])")
_DURATION = re.compile(r"(?<![\w-])duration-(\d+)(?![\w-])")
_DURATION_ARBITRARY = re.compile(r"(?<![\w-])duration-\[(\d*\.?\d+)(ms|s)\]")
_LAYOUT_TRANSITION = re.compile(
    r"(?<![\w-])transition-\[[^\]]*\b(width|height|top|left|right|bottom|inset|margin|padding)[^\]]*\]")
_SCALE_ZERO_CLASS = re.compile(r"(?<![\w-])scale-0(?![\w.-])")
_SCALE_ZERO_PROP = re.compile(r"\bscale\s*:\s*0(?![.\d])")


def motion_faults(code: str) -> list[str]:
    """What this code's motion gets wrong anywhere it appears, each said once."""
    out: list[str] = []
    if _EASE_IN.search(code):
        out.append("eases in (`ease-in`): it starts slowly at the exact moment a person is watching. "
                   "Use `ease-out` for something entering or leaving, and the design's own easing "
                   "(`ease-design`) for a hover or a change of colour.")
    slow = [int(m) for m in _DURATION.findall(code) if int(m) > LONGEST_MS]
    slow += [int(float(v) * (1 if unit == "ms" else 1000)) for v, unit in _DURATION_ARBITRARY.findall(code)
             if float(v) * (1 if unit == "ms" else 1000) > LONGEST_MS]
    if slow:
        out.append(f"moves for {max(slow)}ms: nothing in an interface takes a second. A control answers "
                   "within 300ms and a dialog or drawer within 500ms — use the design's own durations "
                   "(`duration-fast`, `duration-normal`).")
    layout = sorted({m for m in _LAYOUT_TRANSITION.findall(code)})
    if layout:
        out.append(f"animates {', '.join(layout)}: a change of size or place animated through layout redraws "
                   "the page on every frame and stutters. Animate `transform` and `opacity` instead.")
    if _SCALE_ZERO_CLASS.search(code) or _SCALE_ZERO_PROP.search(code):
        out.append("grows from nothing (`scale-0` / `scale: 0`): nothing in the world appears from a point. "
                   "Start from `scale-95` with `opacity-0`.")
    return out


__all__ = ["LONGEST_MS", "motion_faults"]
