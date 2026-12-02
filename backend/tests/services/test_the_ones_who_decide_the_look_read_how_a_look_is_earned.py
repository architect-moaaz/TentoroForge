"""The ones who decide what a product looks like read how a look is earned (2026-12-03).

Only the kit engineer and the page writer read a design skill; they inherit
the decisions. The design system's author (faces, palette, corners, depth)
and the UI director (vision, conventions, page rhythm) read none, and every
generated application chose the same safe defaults from the description
alone. Now both read `visual-direction`, and the design system's author is
also shown what products like this one tend to look like — from the vendored
ui-ux-pro-max catalogue, as reference that never decides.
"""
from __future__ import annotations

from services.blueprint import design_references, executors, skills
from services.blueprint.ui_engineer import direction_prompts

CLAIMS = {"application": {"name": "Claimsdesk", "domain": "Insurance claims",
                          "description": "Freight claims back-office: adjusters review cargo damage claims and approve payouts"}}
HOTEL = {"application": {"name": "Stay", "domain": "Hospitality",
                         "description": "Hotel guest app: book rooms and order room service"}}


def test_the_design_systems_author_and_the_director_read_the_skill():
    assert "visual-direction" in skills.FOR_AGENT["accessibility"]
    assert "visual-direction" in skills.FOR_AGENT["ui_director"]
    assert executors.DAG["design_system"].agent == "accessibility"
    craft = executors.design_craft(CLAIMS, "design_system")
    assert "## Skill: visual-direction" in craft and "could this design be mistaken" in craft
    system, _ = direction_prompts(CLAIMS)
    assert "## Skill: visual-direction" in system


def test_no_other_node_carries_it():
    assert executors.design_craft(CLAIMS, "page_contracts") == ""


def test_products_like_this_one_are_shown_as_reference_never_as_rules():
    block = design_references.reference_block(CLAIMS)
    assert "Insurance Platform" in block
    assert "never makes it" in block and "named colours and a reference picture still come first" in block
    assert "HARD RULES" not in block and "googleapis" not in block      # reference, and no font URLs
    assert "Hotel/Hospitality" in design_references.reference_block(HOTEL)


def test_a_word_most_products_share_does_not_choose_the_type():
    """`track` alone made a freight-claims desk a reading tracker."""
    names = [t["Product Type"] for t in design_references.product_types(CLAIMS)]
    assert not any("Reading" in n for n in names)


def test_an_application_with_nothing_to_go_on_gets_nothing():
    assert design_references.reference_block({"application": {"name": "X"}}) == ""
