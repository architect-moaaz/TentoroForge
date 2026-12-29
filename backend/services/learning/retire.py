"""Lessons leave, or climb, on evidence (plan §9 "Retire", §11, §13).

Weekly:

* **unused**: in force 90 days and handed to nobody in that time → retired;
* **superseded**: another lesson for the same pattern is in force at a lower
  rung (code beats a check beats a skill) → the higher one is retired;
* **gate questions**: one asked in 10 or more apps that prevented no later ask
  → retired; one asked in 5 or more apps whose need the person took nearly
  every time → a new version as a default, decided by the reviewer;
* **a new model**: when the model the build agents run on changes, every skill
  and prompt lesson is replayed again; one that no longer passes is paused.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from services.learning import events

logger = logging.getLogger(__name__)

UNUSED_DAYS = 90
QUESTION_RETIRE_AFTER = 10
QUESTION_CLIMB_AFTER = 5
QUESTION_CLIMB_RATE = 0.8
RUNG_ORDER = {r: i for i, r in enumerate(("platform_code", "projection_rule", "check", "building_block", "skill",
                                           "prompt"))}


def _aware(at: datetime | None) -> datetime | None:
    return at if at is None or at.tzinfo else at.replace(tzinfo=timezone.utc)


def models_now() -> dict[str, str]:
    """What the build agents and Smith run on: a change here re-proves the skill lessons."""
    try:
        from services.blueprint import executors

        return {"agents": str(executors.AGENT_MODEL)}
    except Exception:  # noqa: BLE001
        return {}


def _models_file():
    return events.home() / "models.json"


def model_changed() -> dict[str, Any] | None:
    """The models now against the ones last proved with; the first look only records them."""
    now = models_now()
    path = _models_file()
    try:
        before = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        before = None
    if before == now:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(now), encoding="utf-8")
    return {"before": before, "now": now} if before is not None else None


async def _question_record(db, lesson_id: str, need: str) -> dict[str, int]:
    """Apps asked this question; how many took the need; how many asked for it later anyway."""
    from sqlalchemy import select

    from models.learning import LearningEvent

    asked = {r.project_id: r.at for r in (await db.execute(select(LearningEvent).where(
        LearningEvent.kind == "gate.question"))).scalars() if (r.payload or {}).get("lesson") == lesson_id}
    took = {r.project_id for r in (await db.execute(select(LearningEvent).where(
        LearningEvent.kind == "gate.question"))).scalars()
        if (r.payload or {}).get("lesson") == lesson_id and (r.payload or {}).get("taken")}
    later = set()
    for r in (await db.execute(select(LearningEvent).where(LearningEvent.kind == "iteration"))).scalars():
        if (r.payload or {}).get("need") == need and r.project_id in asked and _aware(r.at) > _aware(asked[r.project_id]):
            later.add(r.project_id)
    return {"asked": len(asked), "took": len(took), "asked_again": len(later),
            "prevented": len([p for p in asked if p not in later])}


async def weekly(db, *, now: datetime | None = None, use_model: bool = True, judge: Any = None) -> dict[str, int]:
    from sqlalchemy import select

    from models.learning import LearningLesson
    from services.learning import lessons, needs, pipeline, releases, replay

    now = now or datetime.now(timezone.utc)
    out = {"unused": 0, "superseded": 0, "questions_retired": 0, "questions_climbing": 0, "paused_after_model": 0}
    changed = False
    held = await releases.in_force(db)

    by_pattern: dict[Any, list] = {}
    for lesson, version in held:
        by_pattern.setdefault(lesson.pattern_id, []).append((lesson, version))

    for lesson, version in held:
        why = None
        in_force_at = _aware(lesson.in_force_at)
        last = _aware(lesson.last_used_at) or in_force_at
        if in_force_at and now - in_force_at >= timedelta(days=UNUSED_DAYS) and \
                (not last or now - last >= timedelta(days=UNUSED_DAYS)) and version.ladder == "build":
            why, key = f"handed to nobody in {UNUSED_DAYS} days", "unused"
        elif lesson.pattern_id and version.ladder == "build":
            lower = [v for other, v in by_pattern.get(lesson.pattern_id, []) if other.id != lesson.id
                     and RUNG_ORDER.get(v.rung, 9) < RUNG_ORDER.get(version.rung, 9)]
            if lower:
                why, key = f"a lower rung holds it now ({lower[0].rung.replace('_', ' ')})", "superseded"
        carrier = version.carrier or {}
        if why is None and carrier.get("kind") == "gate_question":
            rec = await _question_record(db, lesson.id, str(carrier.get("need") or ""))
            if rec["asked"] >= QUESTION_RETIRE_AFTER and rec["prevented"] == 0:
                why, key = f"asked in {rec['asked']} apps and prevented no later ask", "questions_retired"
            elif rec["asked"] >= QUESTION_CLIMB_AFTER and rec["took"] / rec["asked"] >= QUESTION_CLIMB_RATE:
                need = needs.get(str(carrier.get("need") or ""))
                if need is not None:
                    rung = "type_default" if (version.scope or {}).get("level") not in ("org", "app") else "org_default"
                    nv = await lessons.new_version(
                        db, lesson, version, rung=rung, carrier=needs.carrier(need, rung),
                        statement=f"Propose at the gate: {need.requirement}", proposed_by="retire",
                        proof={**(version.proof or {}), "question_record": rec})
                    lesson.status = "proving"
                    await pipeline._decide(db, lesson, nv, [], use_model=use_model, names=[])
                    if lesson.status != "in_force":
                        # Not taken: the question stays as it was.
                        await lessons.new_version(db, lesson, nv, rung=version.rung, carrier=version.carrier,
                                                  statement=version.statement, proposed_by="retire")
                        lesson.status = "in_force"
                    else:
                        out["questions_climbing"] += 1
                    changed = True
                continue
        if why:
            lesson.status = "retired"
            lesson.updated_at = now
            version.proof = {**(version.proof or {}), "retired": why}
            out[key] += 1
            changed = True

    moved = model_changed()
    if moved:
        for lesson, version in await releases.in_force(db):
            if version.rung not in ("skill", "prompt"):
                continue
            shown = lessons.to_dict(lesson, version)
            result = await replay.run(db, shown, use_model=use_model, judge=judge, now=now)
            own, lib = result.get("replay") or {}, result.get("library") or {}
            failed = (own.get("cases") and own.get("passed") != own.get("cases")) or lib.get("regressions")
            events.record("lesson.reproved", outcome="failed" if failed else "ok",
                          payload={"lesson": lesson.id, "models": moved, "replay": result})
            if failed:
                lesson.status = "paused"
                version.proof = {**(version.proof or {}), "paused": "it no longer passes on the new model"}
                out["paused_after_model"] += 1
                changed = True
    if changed:
        await releases.build(db, note="Weekly: retired, re-proved or climbing.")
    await db.flush()
    return out
