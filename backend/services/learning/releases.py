"""Knowledge releases: the lessons in force, frozen under one number (plan §6).

A build pins the release current when it starts and reads only that release
all the way through, so a lesson that goes in mid-build never changes half a
build. Each release is written to `data/learning/releases/<id>.json` with every
lesson version it holds, so a build reads it without the database, and any
release can be rebuilt or rolled back to.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from services.learning import events

logger = logging.getLogger(__name__)


def _dir() -> Path:
    return events.home() / "releases"


def path_of(release_id: int) -> Path:
    return _dir() / f"{int(release_id)}.json"


def _forge_commit() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=Path(__file__).resolve().parents[3],
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def write(release_id: int, doc: dict[str, Any]) -> Path:
    path = path_of(release_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, path)
    _load.cache_clear()
    return path


@lru_cache(maxsize=16)
def _load(release_id: int, mtime: float) -> dict[str, Any]:
    try:
        return json.loads(path_of(release_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"id": release_id, "lessons": []}


def load(release_id: int | None) -> dict[str, Any]:
    """A release as builds read it. Release 1, and any release with no file, holds nothing."""
    if not release_id:
        return {"id": 0, "lessons": []}
    try:
        mtime = path_of(release_id).stat().st_mtime
    except OSError:
        return {"id": release_id, "lessons": []}
    return _load(int(release_id), mtime)


async def in_force(db) -> list[tuple[Any, Any]]:
    from sqlalchemy import and_, select

    from models.learning import LearningLesson, LearningLessonVersion

    rows = (await db.execute(
        select(LearningLesson, LearningLessonVersion).join(
            LearningLessonVersion, and_(LearningLessonVersion.lesson_id == LearningLesson.id,
                                        LearningLessonVersion.version == LearningLesson.current_version))
        .where(LearningLesson.status == "in_force").order_by(LearningLesson.id)
    )).all()
    return [(lesson, version) for lesson, version in rows]


#: The super admin's own test organisations (comma-separated ids): the first to get a staged release.
CANARY_ORGS = [o.strip() for o in os.environ.get("FORGE_LEARNING_CANARY_ORGS", "").split(",") if o.strip()]
#: A small share of new builds join the canary, and a tenth of organisations the next stage.
CANARY_SHARE = 0.05
ORGS_SHARE = 0.10


async def _make(db, held: list, *, rollout: str, note: str, measures: dict[str, Any] | None) -> Any:
    from sqlalchemy import func, select

    from models.learning import KnowledgeRelease
    from services.learning.lessons import version_dict

    top = (await db.execute(select(func.max(KnowledgeRelease.id)))).scalar() or 1
    previous = await db.get(KnowledgeRelease, top)
    entries = [{"lesson": lesson.id, "version": version.version} for lesson, version in held]
    before = {(e["lesson"], e["version"]) for e in (previous.entries if previous else [])}
    after = {(e["lesson"], e["version"]) for e in entries}
    release = KnowledgeRelease(
        id=top + 1, forge_commit=_forge_commit(), entries=entries, rollout=rollout,
        rollout_orgs=CANARY_ORGS if rollout == "canary" else [],
        measures_at_release={**(measures or {}),
                             **({"stages": [{"stage": "canary", "at": datetime.now(timezone.utc).isoformat()}]}
                                if rollout == "canary" else {})},
        note=note or _changes_note(before, after),
    )
    db.add(release)
    await db.flush()
    write(release.id, {
        "id": release.id, "at": datetime.now(timezone.utc).isoformat(), "forge_commit": release.forge_commit,
        "lessons": [version_dict(version) for _lesson, version in held],
    })
    return release


async def build(db, *, note: str = "", measures: dict[str, Any] | None = None) -> Any:
    """A new release of every lesson in force.

    Lessons that are new since the stable release are staged: the release goes to
    the canary first (`rollout`), and every other app keeps the stable release.
    What is only taken out or narrowed is safe, and reaches everyone at once: when a
    release does both, the safe part is released to everyone first, then the whole
    of it is staged on top."""
    held = await in_force(db)
    published = events._published()
    stable_id = int(published.get("stable") or published.get("id") or 1) if published else 1
    stable_ids = {l.get("lesson") for l in load(stable_id).get("lessons") or []}
    added = {lesson.id for lesson, _v in held} - stable_ids
    if not added:
        release = await _make(db, held, rollout="all", note=note, measures=measures)
        events.set_current_release(release.id)
        return release
    safe = [(lesson, v) for lesson, v in held if lesson.id not in added]
    safe_pairs = {(lesson.id, v.version) for lesson, v in safe}
    stable_pairs = {(l.get("lesson"), l.get("version")) for l in load(stable_id).get("lessons") or []}
    if safe_pairs != stable_pairs:
        base = await _make(db, safe, rollout="all", note="Taken out or narrowed, for everyone.", measures=measures)
        stable_id = base.id
    release = await _make(db, held, rollout="canary", note=note, measures=measures)
    events.set_current_release(release.id, rollout="canary", orgs=CANARY_ORGS, stable=stable_id,
                              share=CANARY_SHARE)
    return release


def _changes_note(before: set, after: set) -> str:
    added = sorted({l for l, _ in after} - {l for l, _ in before})
    removed = sorted({l for l, _ in before} - {l for l, _ in after})
    changed = sorted({l for l, v in after if (l, v) not in before} - set(added))
    parts = []
    if added:
        parts.append("in force: " + ", ".join(added))
    if changed:
        parts.append("new version: " + ", ".join(changed))
    if removed:
        parts.append("out: " + ", ".join(removed))
    return "; ".join(parts) or "no change"


async def roll_back(db, to: int, *, reason: str) -> Any:
    """Builds that start now pin an earlier release. Builds already running keep theirs."""
    from sqlalchemy import func, select

    from models.learning import KnowledgeRelease

    target = await db.get(KnowledgeRelease, to)
    if target is None:
        return None
    top = (await db.execute(select(func.max(KnowledgeRelease.id)))).scalar() or 1
    latest = await db.get(KnowledgeRelease, top)
    if latest is not None and latest.id != to:
        latest.rollout = "rolled_back"
        latest.stopped_reason = reason
    events.set_current_release(to)
    await db.flush()
    return target


def out(release: Any) -> dict[str, Any]:
    return {
        "id": release.id, "created_at": release.created_at.isoformat() if release.created_at else None,
        "forge_commit": release.forge_commit, "entries": release.entries or [], "rollout": release.rollout,
        "rollout_orgs": release.rollout_orgs or [], "measures_at_release": release.measures_at_release or {},
        "stopped_reason": release.stopped_reason, "note": release.note,
        "current": release.id == events.current_release(),
    }
