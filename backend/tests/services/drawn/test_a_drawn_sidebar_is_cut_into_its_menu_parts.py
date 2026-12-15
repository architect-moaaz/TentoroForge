"""A drawn sidebar is cut into headings, rows, group headers and sub-entries by
SHAPE, so a working menu can be built from them (services/drawn/rail_parts.py).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from services.drawn import rail_parts as R


def _box(w=215, h=40):
    return {"x": 0, "y": 0, "width": w, "height": h}


def text(s, w=100):
    return {"type": "TEXT", "name": "Label", "characters": s, "absoluteBoundingBox": _box(w, 20)}


def icon(w=18):
    return {"type": "INSTANCE", "name": "Icon", "absoluteBoundingBox": _box(w, w),
            "children": [{"type": "VECTOR", "name": "Vector", "absoluteBoundingBox": _box(10, 10)}]}


def guide():
    return {"type": "RECTANGLE", "name": "Guide", "absoluteBoundingBox": _box(2, 32)}


def strip(name, kids, h=40, fills=None):
    node = {"type": "INSTANCE", "name": name, "layoutMode": "HORIZONTAL", "absoluteBoundingBox": _box(215, h),
            "children": kids}
    if fills:
        node["fills"] = fills
    return node


def column(name, kids):
    return {"type": "FRAME", "name": name, "layoutMode": "VERTICAL", "absoluteBoundingBox": _box(215, 400),
            "children": kids}


LIT = [{"type": "SOLID", "visible": True}]


def sidebar(*menu):
    return column("Side", [
        {"type": "FRAME", "name": "Logo", "absoluteBoundingBox": _box(100, 40),
         "children": [text("Brand")]},
        column("Menu", list(menu)),
        column("Footer", [text("Plan note")]),
    ])


def test_each_shape_is_its_own_kind():
    side = sidebar(
        strip("a", [icon(), text("Home")]),
        strip("b", [text("MY CAREER")], h=24),
        strip("c", [icon(), text("Jobs"), icon(16)]),
        column("Sub", [strip("d", [guide(), text("Find")], h=32), strip("e", [guide(), text("Saved")], h=32)]),
    )
    parts = R.cut(side)
    kinds = [(e.kind, e.label) for e in parts.entries]
    assert kinds == [("row", "Home"), ("heading", "MY CAREER"), ("group", "Jobs"), ("submenu", "Jobs"),
                     ("child", "Find"), ("child", "Saved")]


def test_the_layer_names_do_not_matter():
    side = sidebar(strip("zzz", [icon(), text("Home")]), strip("qqq", [icon(), text("Jobs"), icon(16)]),
                   strip("xxx", [text("ME")], h=24))
    assert [e.kind for e in R.cut(side).entries] == ["row", "group", "heading"]


def test_a_sub_entry_knows_the_group_it_is_in():
    side = sidebar(
        strip("a", [icon(), text("Jobs"), icon(16)]),
        column("Sub", [strip("d", [guide(), text("Find")], h=32)]),
        strip("b", [icon(), text("Readiness"), icon(16)]),
        strip("c", [icon(), text("Home")]),
    )
    parts = R.cut(side)
    assert [(e.label, e.parent) for e in parts.entries if e.kind == "child"] == [("Find", "Jobs")]
    # A group that is drawn closed has no box under it.
    assert parts.groups() == ["Jobs", "Readiness"]


def test_a_count_on_a_row_is_found():
    count = {"type": "FRAME", "name": "Count", "layoutMode": "HORIZONTAL", "absoluteBoundingBox": _box(24, 20),
             "children": [text("2", 8)]}
    side = sidebar(strip("a", [icon(), text("Messages"), count]), strip("b", [icon(), text("Home")]),
                   strip("c", [icon(), text("Jobs")]))
    parts = R.cut(side)
    assert parts.entries[0].kind == "row" and parts.entries[0].count == "2"


def test_what_is_above_and_below_the_menu_is_not_the_menu():
    side = sidebar(strip("a", [icon(), text("Home")]), strip("b", [icon(), text("Jobs")]),
                   strip("c", [icon(), text("Me")]))
    parts = R.cut(side)
    assert [n["name"] for n in parts.header] == ["Logo"]
    assert [n["name"] for n in parts.footer] == ["Footer"]
    assert parts.nav["name"] == "Menu"


def test_one_lit_entry_among_plain_ones_is_the_page_it_was_drawn_on():
    side = sidebar(strip("a", [icon(), text("Home")], fills=LIT), strip("b", [icon(), text("Jobs")]),
                   strip("c", [icon(), text("Me")]))
    assert [e.lit for e in R.cut(side).entries] == [True, False, False]


def test_when_every_row_is_filled_alike_none_is_lit():
    side = sidebar(*[strip(n, [icon(), text(n)], fills=LIT) for n in ("Home", "Jobs", "Me")])
    assert not any(e.lit for e in R.cut(side).entries)


def test_a_drawing_with_no_menu_in_it_gives_nothing():
    assert R.cut(column("Side", [text("Hello")])) is None
    assert R.cut(None) is None


def test_the_first_of_each_kind_is_the_template():
    side = sidebar(strip("a", [icon(), text("Home")]), strip("b", [icon(), text("Jobs")]),
                   strip("c", [text("ME")], h=24))
    parts = R.cut(side)
    assert parts.template("row").label == "Home"
    assert parts.template("heading").label == "ME"
    assert parts.template("group") is None


FIGMA = Path(__file__).resolve().parents[3] / "data" / "figma-test" / "ditans" / "node_2-2179.json"


@pytest.mark.skipif(not FIGMA.exists(), reason="the Ditans design is a local file, not kept in the repository")
def test_the_ditans_candidate_sidebar_is_read_as_drawn():
    from services.drawn import shell
    from services.figma_pipeline import find_frame, load_figma_json

    js = load_figma_json(FIGMA)
    parts = R.cut(shell.read_screen(find_frame(js, "2:2180")).sidebar)
    assert parts.groups() == ["My Jobs", "Readiness", "Licensing", "Growth", "Profile", "Settings"]
    assert [e.label for e in parts.entries if e.kind == "heading"] == ["MY CAREER", "ME", "ACCOUNT"]
    assert [e.label for e in parts.entries if e.kind == "child"] == [
        "Find jobs", "Saved jobs", "My applications", "Offers", "Job alerts"]
    assert [e.label for e in parts.entries if e.lit] == ["Find jobs"]
    other = R.cut(shell.read_screen(find_frame(js, "2:2480")).sidebar)
    assert [e.label for e in other.entries if e.lit] == ["My applications"]
    assert parts.template("row").label == "Home"
    assert [e.label for e in parts.entries if e.count] == ["Messages"]
