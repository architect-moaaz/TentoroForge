"""The app template has a place for a sidebar drawn in the design and worked as a
menu (`drawn-rail`), and it is safe while nothing has filled that place.
"""
from __future__ import annotations

from pathlib import Path

from services.blueprint import assembly, projection

TEMPLATE = Path(__file__).resolve().parents[3] / "templates" / "app-foundation" / "src"
LAYOUT = (TEMPLATE / "app" / "(dashboard)" / "layout.tsx").read_text(encoding="utf-8")
STUB = (TEMPLATE / "components" / "DrawnRail.tsx").read_text(encoding="utf-8")


def test_the_template_ships_no_drawn_rail():
    assert "export const DRAWN_RAIL = false;" in STUB


def test_the_layout_draws_the_drawn_rail_only_when_there_is_one():
    # Named by a stale design-dna with nothing drawn, it must fall through to the
    # standard rail, not to an empty frame.
    assert 'chrome === "drawn-rail" && DRAWN_RAIL' in LAYOUT
    assert LAYOUT.index('chrome === "drawn-rail" && DRAWN_RAIL') < LAYOUT.index("standard-rail: the classic")


def test_the_controls_are_not_drawn_twice():
    # In the rail's foot when it is drawn; in a row above the page when it is not.
    assert 'chromeName === "drawn-rail" && DRAWN_RAIL' in LAYOUT


def test_a_tree_built_before_the_stub_existed_is_given_it():
    assert "src/components/DrawnRail.tsx" in assembly.SCAFFOLD_DEFAULTS


def test_the_chrome_is_a_known_one_but_words_never_pick_it():
    assert "drawn-rail" in projection.CHROMES
    # No wording of a navigation approach is read as the drawn rail.
    for approach in ("persistent left sidebar", "drawn rail", "the design's own sidebar", "icon rail"):
        doc = {"designSystem": {"navigationApproach": approach}, "pages": []}
        assert projection.derive_shell(doc)["chrome"] != "drawn-rail"


def test_a_design_that_states_it_keeps_it():
    doc = {"designSystem": {"shell": {"chrome": "drawn-rail"}}, "pages": []}
    assert projection.derive_shell(doc)["chrome"] == "drawn-rail"
