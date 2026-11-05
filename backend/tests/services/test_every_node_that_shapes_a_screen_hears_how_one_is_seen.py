"""Every node whose output a person looks at is told how a person sees.

Colour theory and colour psychology were the design system's alone; the
Gestalt rules and Krug's were the page writer's and the reviewer's alone. So
the kit — whose `Panel` decides the spacing inside every panel on every page,
and which the page writer cannot edit — was never told that space is how a
reader groups, the phone writer was told nothing of either, and the contracts
that decide which fact leads a screen had never heard of a focal point
(2026-11-06).

The rules are said once, in `design_theory`, and every such node reads them
from there.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from services.blueprint import design_theory

ROOT = Path(__file__).resolve().parents[2]
DOC = {"application": {"name": "x"}, "designSystem": {"colors": {}}, "composition": {},
       "pages": [], "data": {"entities": []}}

#: One phrase from each body, so a node that lost one of them is named.
PERCEIVES = "GROUP A THING ONCE"           # Gestalt
USES = "THREE QUESTIONS"                   # Krug
SPENDS = "60/30/10 ON EVERY SCREEN"        # colour theory and psychology, in use
CHOOSES = "tetradic"                       # colour theory, choosing
MEANS = "WHAT A HUE SAYS"                  # colour psychology, choosing


def _task(node):
    from services.blueprint.executors import NODE_TASKS
    return NODE_TASKS[node]


def _direction():
    from services.blueprint.ui_engineer import direction_prompts
    return direction_prompts(DOC)[0]


def _kit():
    from services.blueprint.component_kit import kit_prompts
    return kit_prompts(DOC)[0]


def _page():
    from services.blueprint.ui_engineer import system_prompt
    return system_prompt(DOC)


def _phone():
    from services.blueprint.native_engineer import system_prompt
    return system_prompt(DOC)


def _critic():
    from services.blueprint.page_review import reviewer_system
    return reviewer_system(DOC)


#: (node, its prompt, what it must carry)
NODES = [
    ("design_system", lambda: _task("design_system"), (PERCEIVES, USES, CHOOSES, MEANS)),
    ("ux_architecture", lambda: _task("ux_architecture"), (PERCEIVES, USES)),
    ("page_contracts", lambda: _task("page_contracts"), (PERCEIVES, USES)),
    ("page_details", lambda: _task("page_details"), (PERCEIVES, USES)),
    ("app_flows", lambda: _task("app_flows"), (PERCEIVES, USES)),
    ("analytics", lambda: _task("analytics"), (PERCEIVES, USES)),
    ("ui_direction", _direction, (PERCEIVES, USES, SPENDS)),
    ("component_kit", _kit, (PERCEIVES, USES, SPENDS, CHOOSES, MEANS)),
    ("page_code (and the drawn path, which extends it)", _page, (PERCEIVES, USES, SPENDS)),
    ("native_code", _phone, (PERCEIVES, USES, SPENDS)),
    ("the reviewer (in the loop and after it)", _critic, (PERCEIVES, USES, SPENDS)),
]


@pytest.mark.parametrize("node,prompt,carries", NODES, ids=[n[0].split()[0] for n in NODES])
def test_the_node_is_told(node, prompt, carries):
    text = prompt()
    missing = [c for c in carries if c not in text]
    assert not missing, f"{node} is never told: {missing}"


def test_the_drawn_path_reads_the_page_writers_rules():
    src = (ROOT / "services" / "drawn" / "binder.py").read_text()
    assert "ui_engineer.system_prompt(doc)" in src


def test_the_design_system_still_says_it_in_degrees():
    """Moving the wheel into `design_theory` must not lose the instructions
    only the chooser needs: where the palette came from, and the degrees."""
    t = _task("design_system")
    assert design_theory.COLOUR_THEORY in t and design_theory.HUE_MEANINGS in t
    assert "SAY IT IN DEGREES" in t and "visualPersonality" in t


def test_the_reviewer_judges_how_the_palette_was_spent():
    t = _critic()
    assert "JUDGE THE COLOUR AGAINST WHAT IT WAS CHOSEN TO SAY" in t
    assert "colour ALONE" in t


def test_each_rule_is_written_once():
    """Eleven prompts read these rules. Pasted into each, the first edit to
    one would leave ten others saying something else."""
    sources = [p for p in (ROOT / "services").rglob("*.py")]
    for phrase in ("GROUP A THING ONCE", "SPEND SATURATION LIKE VOLUME",
                   "EVERY CLICK IS A MINDLESS ONE", "NAME THE HARMONY you are using"):
        holders = [p.name for p in sources if phrase in p.read_text(errors="ignore")]
        assert holders == ["design_theory.py"], (phrase, holders)
