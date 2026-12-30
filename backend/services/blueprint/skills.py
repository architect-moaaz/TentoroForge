"""The design skills an agent reads: craft written down once, outside the code.

A skill is a folder under `backend/skills/` with a `SKILL.md`: front matter
(`name`, `description`, `source`) and a body of plain guidance. The body is
what an agent is given, word for word, in the part of its prompt that is the
same for every page of an application, so it costs one cache write per app,
not one per page.

They are general craft — how a control answers, how a page holds under real
data — never one application's examples (agents-decide-prompts-stay-neutral).
Where one is distilled from someone else's work, the original is kept
unchanged under `skills/vendor/` with its licence, and `source` says which.

`FOR_AGENT` is the only place that decides who reads what. A skill named there
that is not on disk fails loudly: an agent quietly built without its craft is
the failure this module exists to prevent.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"

#: agent -> the skills it reads, in order.
FOR_AGENT: dict[str, tuple[str, ...]] = {
    "kit_engineer": ("interface-polish", "worst-case-data", "no-slop"),
    "ui_engineer": ("interface-polish", "worst-case-data", "no-slop"),
    # THE TWO WHO DECIDE WHAT THE PRODUCT LOOKS LIKE read how a look is earned
    # (2026-12-03): the design system's author (the `accessibility` agent, whose
    # only model call is `design_system`) and the UI director. Until now only
    # the parts and the pages read a skill, and they inherit the decisions.
    "accessibility": ("visual-direction", "no-slop"),
    "ui_director": ("visual-direction", "no-slop"),
    # WHAT MAKES A SCREEN LOOK MACHINE-MADE (2026-12-30), read by everyone who
    # decides or writes how a page looks, and by Smith, who changes the look of
    # a built app in chat (its page rewrites go through the UI engineer's prompt
    # and so read it there as well).
    "smith": ("no-slop",),
}


class SkillMissing(FileNotFoundError):
    """A skill an agent is meant to read is not on disk."""


@lru_cache(maxsize=None)
def skill(name: str) -> tuple[dict[str, str], str]:
    """`(front matter, body)` of one skill."""
    path = SKILLS_DIR / name / "SKILL.md"
    if not path.is_file():
        raise SkillMissing(f"skill {name!r} is not at {path}")
    text = path.read_text(encoding="utf-8")
    meta: dict[str, str] = {}
    if text.startswith("---\n"):
        head, _, text = text[4:].partition("\n---\n")
        for line in head.splitlines():
            key, sep, value = line.partition(":")
            if sep:
                meta[key.strip()] = value.strip()
    return meta, text.strip()


def for_agent(agent: str) -> str:
    """The skills `agent` reads, as one block for its prompt; "" when none."""
    blocks = []
    for name in FOR_AGENT.get(agent, ()):
        meta, body = skill(name)
        blocks.append(f"## Skill: {meta.get('name') or name}\n\n{body}")
    if not blocks:
        return ""
    return "# Craft this product is held to\n\n" + "\n\n".join(blocks) + "\n"


__all__ = ["FOR_AGENT", "SKILLS_DIR", "SkillMissing", "for_agent", "skill"]
