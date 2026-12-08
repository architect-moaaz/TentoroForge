"""Not a table check: build the prompts the build really sends and look for the skill's text in them."""
from __future__ import annotations

import pytest

from services import skill_library as lib
from services import skills as sk
from services.blueprint import component_kit as ck
from services.blueprint import executors
from services.blueprint import ui_engineer as ue
from services.blueprint.orchestrator import DAG

PICKS = ["frontend-design", "copywriting", "sql-queries", "stripe-integration", "expo-router", "user-stories",
         "react-expert", "animate", "shadcn", "stride-analysis-patterns", "ads"]


@pytest.fixture
def app(tmp_path):
    (tmp_path / ".forge").mkdir()
    sk.write_org_snapshot(tmp_path, [], [])
    for slug in PICKS:
        sk.turn_on(tmp_path, lib.library()[slug])
    return tmp_path


def _found(text):
    return {slug for slug in PICKS if f"## Skill: {lib.library()[slug].name}" in text}


def _expected(agent):
    return {slug for slug in PICKS if agent in lib.library()[slug].agents}


def test_every_model_node_gets_exactly_the_skills_routed_to_its_agent(app):
    seen = 0
    for node, spec in DAG.items():
        if spec.kind != "agent" or spec.agent in sk.READS_NONE:
            continue
        with sk.bound(app):
            system, user = executors.build_prompt({}, node, output_dir=str(app))
        if spec.agent in ("ui_engineer", "kit_engineer", "ui_director") and node in ("page_code", "component_kit",
                                                                                      "ui_direction"):
            continue  # these three have their own prompt builders: checked below
        assert _found(system + user) == _expected(spec.agent), f"{node} ({spec.agent})"
        seen += 1
    assert seen >= 12


def test_page_code_component_kit_and_art_direction_prompts(app):
    with sk.bound(app):
        page = ue.system_prompt({})
        kit = "".join(ck.kit_prompts({}))
        direction = "".join(ue.direction_prompts({}))
    assert _found(page) == _expected("ui_engineer")
    assert _found(kit) == _expected("kit_engineer")
    assert _found(direction) == _expected("ui_director")


def test_a_skill_for_advertising_reaches_no_build_prompt_at_all(app):
    with sk.bound(app):
        everything = [executors.build_prompt({}, n, output_dir=str(app)) for n, s in DAG.items() if s.kind == "agent"]
        everything += [ue.system_prompt({}), "".join(ck.kit_prompts({})), "".join(ue.direction_prompts({}))]
    ads = lib.library()["ads"].name
    assert not any(f"## Skill: {ads}" in "".join(p) for p in everything)
