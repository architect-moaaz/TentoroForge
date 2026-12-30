"""The kit engineer and the UI engineer read the craft they are held to, from skill files.

Why (2026-12-01): how a control answers (press, hover, focus, motion) and how a page holds under
real data were nowhere in what the design agents were told, and the look never tested the second.
Both are now written down once, as skills under backend/skills, distilled from emilkowalski/skills
(MIT, kept unchanged under skills/vendor with its licence and commit), and read by the agents that
build the parts and the pages. What a skill names must exist in the application it is written for.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from services.blueprint import component_kit, skills, ui_engineer

ROOT = Path(__file__).resolve().parents[2]
DOC = {"application": {"name": "Ledgerline"}, "designSystem": {}, "composition": {}, "pages": []}


def test_every_skill_an_agent_reads_is_on_disk_and_says_where_it_came_from():
    for agent, names in skills.FOR_AGENT.items():
        for name in names:
            meta, body = skills.skill(name)
            assert meta["name"] == name and meta["description"], (agent, name)
            # every skill says where it comes from: a distilled one names its vendored source,
            # one written for Forge says so (visual-direction, 2026-12-03)
            src = meta["source"]
            assert src.startswith("written for Forge") or any(
                (ROOT / m).is_file() for m in re.findall(r"backend/(skills/vendor/\S+?\.md)", src)), (name, src)
            assert not body.startswith("---") and len(body) > 1500


def test_a_skill_that_is_not_there_is_an_error_not_an_agent_without_its_craft(monkeypatch):
    monkeypatch.setitem(skills.FOR_AGENT, "ui_engineer", ("no-such-skill",))
    with pytest.raises(skills.SkillMissing):
        skills.for_agent("ui_engineer")


def test_the_source_is_kept_with_its_licence_and_commit():
    vendor = ROOT / "skills" / "vendor" / "emil-kowalski"
    assert (vendor / "LICENSE").read_text().startswith("MIT License")
    assert re.search(r"commit\s+`[0-9a-f]{40}`", (vendor / "SOURCE.md").read_text())
    for f in ("emil-design-eng/SKILL.md", "break-ui/SKILL.md", "break-ui/CATALOG.md"):
        assert (vendor / f).is_file(), f


def test_the_page_writer_and_the_kit_engineer_read_both_skills_in_their_shared_prompt():
    page = ui_engineer.system_prompt(DOC)
    kit, _ = component_kit.kit_prompts(DOC)
    for name in ("interface-polish", "worst-case-data"):
        body = skills.skill(name)[1]
        assert body in page and body in kit, name
    assert ui_engineer.system_prompt(DOC) == page, "the same for every page: one cache write per application"


def test_a_skill_written_for_a_person_in_a_chat_is_not_handed_over_as_it_is():
    every = {n for names in skills.FOR_AGENT.values() for n in names}
    for name in every:
        body = skills.skill(name)[1]
        for chat in ("Initial Response", "fix all", "Fix on request", "Say `fix",
                     # unslop's and impeccable's steps for an agent with a browser and a person to ask
                     "wait for their answer", "take a screenshot", "snapshot.mjs", "scripts/impeccable",
                     "the report", "story video"):
            assert chat.lower() not in body.lower(), (name, chat)


def test_the_classes_the_skills_name_exist_in_the_application():
    config = (ROOT / "templates" / "standalone-app" / "tailwind.config.ts").read_text()
    polish = skills.skill("interface-polish")[1]
    for cls, key in (("duration-fast", 'fast: "var(--motion-duration-fast'),
                     ("duration-normal", 'normal: "var(--motion-duration-normal'),
                     ("ease-design", 'design: "var(--motion-easing')):
        assert cls in polish and key in config, cls
    # the plain `transition` utilities carry the design's timing, as the writer is told
    assert 'DEFAULT: "var(--motion-duration-fast' in config and 'DEFAULT: "var(--motion-easing' in config
    # "hover only exists on a real pointer here"
    assert "hoverOnlyWhenSupported: true" in config


# --------------------------------------------------------------------------- #
# What makes a screen look machine-made (no-slop, 2026-12-30)
#
# Why: heydamir/unslop and pbakaus/impeccable were looked at as skills an owner
# could switch on. Handed over as they are, neither would reach the design: the
# first is cut by the per-skill budget before half its passes and asks an agent
# with no person to wait for an answer; the second is a menu for a launcher no
# build agent can run. Their craft is written once as Forge's own skill instead,
# read by everyone who decides or writes how a page looks, and by Smith.
# --------------------------------------------------------------------------- #

DESIGNERS = ("ui_director", "accessibility", "ui_engineer", "kit_engineer", "smith")


def test_no_slop_is_read_by_everyone_who_decides_or_writes_how_a_page_looks():
    for agent in DESIGNERS:
        assert "no-slop" in skills.FOR_AGENT[agent], agent


def test_the_sources_of_no_slop_are_kept_with_their_licence_commit_and_credit():
    unslop = ROOT / "skills" / "vendor" / "unslop"
    assert "Attribution 4.0 International" in (unslop / "LICENSE").read_text()
    source = (unslop / "SOURCE.md").read_text()
    assert re.search(r"commit\s+`[0-9a-f]{40}`", source) and "Damir Sokolovsky" in source
    for f in ("SKILL.md", "references/signs.md", "references/tokens.md"):
        assert (unslop / f).is_file(), f
    impeccable = ROOT / "skills" / "vendor" / "impeccable"
    assert "Apache License" in (impeccable / "LICENSE").read_text()
    assert (impeccable / "NOTICE.md").is_file()
    assert re.search(r"commit\s+`[0-9a-f]{40}`", (impeccable / "SOURCE.md").read_text())
    assert (impeccable / "reference" / "craft-floor.md").is_file()
    # CC BY: the adaptation names its author where it is kept
    meta, _ = skills.skill("no-slop")
    assert "Damir Sokolovsky" in meta["source"] and "CC BY 4.0" in meta["source"]


def test_no_slop_reaches_the_real_prompts_whole():
    from services.blueprint import ui_engineer
    from services.blueprint.executors import design_craft
    body = skills.skill("no-slop")[1]
    kit, _ = component_kit.kit_prompts(DOC)
    director, _ = ui_engineer.direction_prompts(DOC)
    for agent, prompt in (("ui_engineer", ui_engineer.system_prompt(DOC)), ("kit_engineer", kit),
                          ("ui_director", director), ("accessibility", design_craft(DOC, "design_system"))):
        assert body in prompt, agent


def test_smith_reads_no_slop_on_its_page_whatever_the_app_chose(tmp_path):
    from services.smith4 import context
    body = skills.skill("no-slop")[1]
    page = context._with_skills("THE APP", str(tmp_path))
    assert page.startswith("THE APP") and body in page


def test_smith_without_its_craft_is_an_error(tmp_path, monkeypatch):
    from services.smith4 import context
    monkeypatch.setitem(skills.FOR_AGENT, "smith", ("no-such-skill",))
    with pytest.raises(skills.SkillMissing):
        context._with_skills("THE APP", str(tmp_path))


def test_the_classes_no_slop_names_exist_in_the_application():
    config = (ROOT / "templates" / "standalone-app" / "tailwind.config.ts").read_text()
    body = skills.skill("no-slop")[1]
    for cls, key in (("text-label", "label: ["), ("text-micro", "micro: ["), ("text-h1", "h1: [")):
        assert cls in body and key in config, cls
    # it defers to what the direction decided: the rhythm's lead is the one rich moment
    assert "`lead`" in body and "lead" in ui_engineer.RHYTHM_OPTIONS
    assert "overrule" in body


def test_no_slop_holds_no_hex_colour_for_the_design_system_to_contradict():
    # the palette is the design system's; the director is told never to rule on colours by hex
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", skills.skill("no-slop")[1])
