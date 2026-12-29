"""Lessons: what Forge does differently now, one immutable version at a time.

A lesson starts as a **candidate** drafted from a pattern, is **proving** while
its proof runs, and is then decided by the reviewer: **in force** (in the
current knowledge release), **rejected**, or sent back as a new version on a
lower rung. In force it can be **paused** or **retired**. Every change of
substance is a new version; the old ones stay, so any release can be rebuilt.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

BUILD_LADDER = ("platform_code", "projection_rule", "check", "building_block", "skill", "prompt")
REQUIREMENT_LADDER = ("platform_default", "type_default", "org_default", "gate_question", "agent_note")


@dataclass
class Draft:
    statement: str
    cause: str
    components: list[str]
    rung: str
    ladder: str = "build"
    scope: dict[str, Any] = field(default_factory=dict)
    applies_when: dict[str, Any] = field(default_factory=dict)
    carrier: dict[str, Any] = field(default_factory=dict)
    evidence: dict[str, Any] = field(default_factory=dict)
    proof: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def lower_rung(ladder: str, rung: str) -> str | None:
    """The next rung down: lighter, and easier to undo. None at the bottom."""
    steps = BUILD_LADDER if ladder == "build" else REQUIREMENT_LADDER
    if rung not in steps:
        return None
    i = steps.index(rung)
    return steps[i + 1] if i + 1 < len(steps) else None


async def next_id(db) -> str:
    from sqlalchemy import select

    from models.learning import LearningLesson

    ids = (await db.execute(select(LearningLesson.id))).scalars().all()
    numbers = [int(m.group(1)) for i in ids if (m := re.match(r"L-(\d+)$", i or ""))]
    return f"L-{(max(numbers) + 1 if numbers else 1):04d}"


async def create(db, draft: Draft, *, pattern_id: Any = None, proposed_by: str = "") -> tuple[Any, Any]:
    from models.learning import LearningLesson, LearningLessonVersion

    lesson = LearningLesson(id=await next_id(db), status="candidate", current_version=1, ladder=draft.ladder,
                            pattern_id=pattern_id, updated_at=datetime.now(timezone.utc))
    version = LearningLessonVersion(lesson_id=lesson.id, version=1, proposed_by=proposed_by or None,
                                    **draft.as_dict())
    db.add(lesson)
    db.add(version)
    await db.flush()
    return lesson, version


async def current(db, lesson_id: str) -> tuple[Any, Any]:
    from sqlalchemy import select

    from models.learning import LearningLesson, LearningLessonVersion

    lesson = await db.get(LearningLesson, lesson_id)
    if lesson is None:
        return None, None
    version = (await db.execute(
        select(LearningLessonVersion).where(LearningLessonVersion.lesson_id == lesson_id,
                                            LearningLessonVersion.version == lesson.current_version)
    )).scalar()
    return lesson, version


async def versions(db, lesson_id: str) -> list[Any]:
    from sqlalchemy import select

    from models.learning import LearningLessonVersion

    return list((await db.execute(
        select(LearningLessonVersion).where(LearningLessonVersion.lesson_id == lesson_id)
        .order_by(LearningLessonVersion.version)
    )).scalars())


_FIELDS = ("statement", "cause", "components", "rung", "ladder", "scope", "applies_when", "carrier",
           "evidence", "proof", "replaces", "proposed_by", "approved_by", "approved_at")


async def new_version(db, lesson: Any, base: Any, **changes: Any) -> Any:
    """A new version from `base` with `changes`. The old version is left as it was."""
    from models.learning import LearningLessonVersion

    values = {f: getattr(base, f) for f in _FIELDS}
    values.update(changes)
    version = LearningLessonVersion(lesson_id=lesson.id, version=lesson.current_version + 1, **values)
    db.add(version)
    lesson.current_version = version.version
    lesson.updated_at = datetime.now(timezone.utc)
    await db.flush()
    return version


def to_dict(lesson: Any, version: Any) -> dict[str, Any]:
    return {
        "id": lesson.id, "status": lesson.status, "version": lesson.current_version, "ladder": lesson.ladder,
        "pattern_id": str(lesson.pattern_id) if lesson.pattern_id else None,
        "created_at": lesson.created_at.isoformat() if lesson.created_at else None,
        "in_force_at": lesson.in_force_at.isoformat() if lesson.in_force_at else None,
        "uses": lesson.uses, "last_used_at": lesson.last_used_at.isoformat() if lesson.last_used_at else None,
        **({
            "statement": version.statement, "cause": version.cause, "components": version.components or [],
            "rung": version.rung, "scope": version.scope or {}, "applies_when": version.applies_when or {},
            "carrier": version.carrier or {}, "evidence": version.evidence or {}, "proof": version.proof or {},
            "replaces": version.replaces, "proposed_by": version.proposed_by,
            "approved_by": version.approved_by,
            "approved_at": version.approved_at.isoformat() if version.approved_at else None,
        } if version is not None else {}),
    }


def version_dict(version: Any) -> dict[str, Any]:
    """What a release keeps of a version: enough to hand to agents without the database."""
    return {
        "lesson": version.lesson_id, "version": version.version, "statement": version.statement,
        "components": version.components or [], "rung": version.rung, "ladder": version.ladder,
        "scope": version.scope or {}, "applies_when": version.applies_when or {}, "carrier": version.carrier or {},
        "evidence": {k: v for k, v in (version.evidence or {}).items() if k in ("apps", "orgs", "events")},
    }
