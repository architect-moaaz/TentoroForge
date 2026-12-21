"""A bar drawn across the bottom of a phone screen stays on the screen (DITANS CM-15/17, 2026-12-21).

A phone screen drawn 1000px tall with its "Sticky CTA" at the bottom was
converted as the bar placed at `top-[920px]` inside a page that clips. On a
phone shorter than the drawing the bar stood below the screen, cut off, and
"Book this time" and "Start assessment kit" could not be reached. In 99 of
193 DITANS phone screens the bar was drawn like that, either placed freely
or as the last item of the column. The bar is now fixed to the bottom of the
screen, and the page leaves room under its last line for it.
"""
from __future__ import annotations

from services.drawn.tsx import Emitter, pinned_bar


def _box(x, y, w, h):
    return {"x": x, "y": y, "width": w, "height": h}


def _text(nid, y, words):
    return {"id": nid, "type": "TEXT", "name": words, "characters": words,
            "absoluteBoundingBox": _box(16, y, 200, 20), "style": {"fontSize": 14}}


def _bar(name="Sticky CTA", y=920, h=80, w=393, **extra):
    return {"id": "9:1", "type": "FRAME", "name": name, "absoluteBoundingBox": _box(0, y, w, h),
            "layoutMode": "HORIZONTAL", "paddingBottom": 34, "children": [_text("9:2", y + 16, "Book this time")],
            **extra}


def _screen(bar, layout="NONE", width=393, height=1000, **extra):
    column = {"id": "1:1", "type": "FRAME", "name": "Content", "absoluteBoundingBox": _box(0, 0, width, 700),
              "layoutMode": "VERTICAL", "layoutSizingVertical": "HUG", "children": [_text("1:2", 24, "Pick a time")]}
    return {"id": "0:1", "type": "FRAME", "name": "Interview time", "absoluteBoundingBox": _box(0, 0, width, height),
            "layoutMode": layout, "clipsContent": True, "children": [column, bar], **extra}


def _bar_tag(out: str) -> str:
    return next(line for line in out.splitlines() if 'data-layer="Sticky' in line or 'data-layer="Tab' in line)


def test_a_bar_placed_at_the_bottom_is_fixed_to_the_screen():
    out = Emitter().frame(_screen(_bar()), "X")
    tag = _bar_tag(out)
    assert "fixed inset-x-0 bottom-0 z-40" in tag
    assert "top-[" not in tag and "absolute" not in tag and "relative" not in tag
    assert "min-h-[80px]" in tag and "h-[80px]" not in tag.replace("min-h-[80px]", ""), "grows with larger text"


def test_a_bar_at_the_end_of_the_column_is_fixed_too_and_the_page_leaves_room():
    out = Emitter().frame(_screen(_bar(), layout="VERTICAL", paddingBottom=24), "X")
    assert "fixed inset-x-0 bottom-0" in _bar_tag(out)
    root = out.splitlines()[2]
    assert "pb-[128px]" in root and "pb-[24px]" not in root, "its own padding, the bar's height and a line more"


def test_a_free_frame_leaves_room_for_the_bar():
    root = Emitter().frame(_screen(_bar()), "X").splitlines()[2]
    assert "pb-[104px]" in root


def test_only_a_bar_named_or_set_to_stay_is_pinned():
    assert pinned_bar(_bar("Tab bar (fixed to viewport)"), _screen(_bar()))
    assert pinned_bar(_bar("DH / Tab Bar · Candidate"), _screen(_bar()))
    assert pinned_bar(_bar("Frame 12", scrollBehavior="FIXED"), _screen(_bar()))
    assert not pinned_bar(_bar("Footer"), _screen(_bar())), "a footer scrolls with the page"
    assert not pinned_bar(_bar("Frame 12"), _screen(_bar()))


def test_a_bar_not_at_the_bottom_or_not_across_the_screen_stays_where_drawn():
    screen = _screen(_bar())
    assert not pinned_bar(_bar(y=400), screen), "in the middle of the page"
    assert not pinned_bar(_bar(w=300), screen), "not the whole width"
    assert not pinned_bar(_bar(y=800, h=200), screen), "taller than a bar"


def test_a_wide_screen_keeps_its_bars_where_drawn():
    wide = _screen(_bar(w=1440), width=1440, height=1000)
    assert not pinned_bar(wide["children"][1], wide), "a desktop page has a sidebar beside its bottom bar"
    assert "fixed inset-x-0" not in Emitter().frame(wide, "X")
