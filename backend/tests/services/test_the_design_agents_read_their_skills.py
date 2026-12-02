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
            assert "emilkowalski/skills" in meta["source"] or meta["source"].startswith("written for Forge")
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
    for name in ("interface-polish", "worst-case-data"):
        body = skills.skill(name)[1]
        for chat in ("Initial Response", "fix all", "Fix on request", "Say `fix"):
            assert chat not in body, (name, chat)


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
