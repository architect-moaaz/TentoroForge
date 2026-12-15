"""A design built from a drawing: the design agent is told the look the drawing
decided, as fixed, so its words and its frame agree with the design. Every other
application gets the prompt exactly as before."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from services.blueprint import executors as E

DOC = {"designSources": [{"id": "FIGMA-001", "treatAs": "specification"}],
       "application": {"name": "A", "description": "d"}}
FACTS = {"derivedFromFigma": True,
         "colors": {"primary": "#0443fa", "background": "#f7fafb", "border": "#e1e8eb",
                    "gradientStart": "#0443fa", "gradientEnd": "#0a74cf"},
         "typography": {"fontFamilyBase": "Inter", "baseSize": "14px"},
         "radius": {"md": "10px"}}
ITEMS = [{"kind": "row", "label": "Home", "children": []},
         {"kind": "heading", "label": "MY CAREER", "children": []},
         {"kind": "group", "label": "My Jobs", "children": [{"label": "Find jobs"}, {"label": "Offers"}]}]


@pytest.fixture
def design(monkeypatch):
    from services.drawn import convert
    from services.figma import projection, store
    monkeypatch.setattr(store, "load", lambda sid, out: object())
    monkeypatch.setattr(projection, "design_system_from", lambda ref: FACTS)
    monkeypatch.setattr(convert, "prepare", lambda doc, out: SimpleNamespace(rails={"shell": SimpleNamespace(items=ITEMS)}))


def test_the_design_agent_is_told_the_drawn_look_as_fixed(design):
    text = E.drawn_design_hold(DOC, "design_system", "out")
    assert "BUILT FROM A DRAWN DESIGN" in text
    assert "primary #0443fa" in text and "background #f7fafb" in text
    assert "Type: Inter, body 14px" in text
    assert "Home, MY CAREER: My Jobs (Find jobs, Offers)" in text
    assert "`shell.chrome` to `wide-rail`" in text
    assert "buttons (the calls to action) are drawn in the gradient #0443fa → #0a74cf" in text


def test_it_reaches_the_design_agents_prompt(design):
    system, _user = E.build_prompt(DOC, "design_system", output_dir="out")
    assert "BUILT FROM A DRAWN DESIGN" in system


def test_an_application_with_no_design_gets_the_prompt_as_before():
    assert E.drawn_design_hold({"designSources": []}, "design_system", "out") == ""
    # A design only shown as a reference is not a drawing the app is built from.
    assert E.drawn_design_hold({"designSources": [{"id": "X", "treatAs": "reference"}]}, "design_system", "out") == ""


def test_no_other_step_is_told(design):
    assert E.drawn_design_hold(DOC, "page_details", "out") == ""
    assert E.drawn_design_hold(DOC, "design_system", None) == ""


def test_a_design_that_cannot_be_read_leaves_the_prompt_as_it_was(monkeypatch):
    from services.figma import store

    def broken(sid, out):
        raise OSError("gone")
    monkeypatch.setattr(store, "load", broken)
    assert E.drawn_design_hold(DOC, "design_system", "out") == ""


def test_two_products_drawn_side_by_side_name_no_one_menu(monkeypatch, design):
    from services.drawn import convert
    monkeypatch.setattr(convert, "prepare", lambda doc, out: SimpleNamespace(rails={"a": None, "b": None}))
    text = E.drawn_design_hold(DOC, "design_system", "out")
    assert "primary #0443fa" in text and "Navigation" not in text and "wide-rail" not in text


def test_the_model_is_told_to_leave_the_drawn_look_to_the_platform(design):
    text = E.drawn_design_hold(DOC, "design_system", "out")
    assert "Do not write the colours, type, corners or spacing listed above" in text
    assert "the status colours it does not name" in text


def test_the_normal_flow_prompt_is_unchanged():
    # No design: not one word of the drawn paragraph reaches the design agent.
    system, _user = E.build_prompt({"application": {"name": "A", "description": "d"}}, "design_system",
                                   output_dir="out")
    assert "DRAWN DESIGN" not in system and "Do not write the colours" not in system
