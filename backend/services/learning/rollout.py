"""A staged release, watched at each stage (plan §9, §9A "Watcher").

    canary (the super admin's test organisations + 5% of new builds)
      → orgs (10% of organisations) → all

Builds pinned to the staged release are compared with builds pinned to the
stable release over the same time: how many failed, and how many repairs each
needed. A clear regression rolls back at once, in code, without waiting for
anyone. Otherwise, after at least 48 hours and 20 builds at a stage, the
reviewer calls it: go on, hold for more builds, or roll back. Every call is a
review the super admin sees.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from services.learning import events

logger = logging.getLogger(__name__)

STAGES = ("canary", "orgs", "all")
MIN_HOURS = 48
MIN_BUILDS = 20
#: Builds enough to call a regression clear before the stage's minimum.
CLEAR_AFTER = 5
CLEAR_FAILED_RISE = 0.25
CLEAR_REPAIRS_TIMES = 1.5


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


async def measures(db, release_id: int, since: datetime) -> dict[str, Any]:
    """Builds pinned to one release since `since`: how many, how many failed, repairs per build."""
    from sqlalchemy import select

    from models.learning import LearningEvent

    rows = (await db.execute(select(LearningEvent.kind, LearningEvent.outcome, LearningEvent.payload).where(
        LearningEvent.release_id == release_id, LearningEvent.at >= since,
        LearningEvent.kind.in_(("build.run", "build.repair"))))).all()
    ended, failed, repairs, runs = 0, 0, 0, set()
    for kind, outcome, payload in rows:
        run = (payload or {}).get("run")
        if kind == "build.run" and (payload or {}).get("end"):
            ended += 1
            failed += 1 if outcome == "failed" else 0
            runs.add(run)
        elif kind == "build.repair":
            repairs += 1
    return {"builds": ended, "failed": failed, "failed_rate": round(failed / ended, 3) if ended else None,
            "repairs_per_build": round(repairs / ended, 2) if ended else None}


def clear_regression(new: dict[str, Any], old: dict[str, Any]) -> str | None:
    if (new.get("builds") or 0) < CLEAR_AFTER:
        return None
    nf, of = new.get("failed_rate") or 0.0, old.get("failed_rate") or 0.0
    if nf - of >= CLEAR_FAILED_RISE:
        return f"failed builds rose from {of:.0%} to {nf:.0%}"
    nr, orr = new.get("repairs_per_build") or 0.0, old.get("repairs_per_build") or 0.0
    if nr >= orr * CLEAR_REPAIRS_TIMES + 1:
        return f"repairs per build rose from {orr} to {nr}"
    return None


def stage_call(new: dict[str, Any], old: dict[str, Any]) -> tuple[str, float, str]:
    """The reviewer's call at a stage, by its rules: go on, hold or roll back."""
    nf, of = new.get("failed_rate") or 0.0, old.get("failed_rate") or 0.0
    nr, orr = new.get("repairs_per_build") or 0.0, old.get("repairs_per_build") or 0.0
    if nf > of + 0.1 or nr > orr * 1.25 + 0.5:
        return "roll_back", 0.8, f"Worse than the stable release: failed {nf:.0%} against {of:.0%}, " \
                                 f"repairs per build {nr} against {orr}."
    if nf > of or nr > orr + 0.25:
        return "hold", 0.6, "A little worse, within the noise; waiting for more builds."
    return "go_on", 0.85, f"No worse than the stable release: failed {nf:.0%} against {of:.0%}, " \
                          f"repairs per build {nr} against {orr}."


async def _record(db, release: Any, stage: str, decision: str, confidence: float, reasons: str,
                  seen: dict[str, Any], by: str) -> Any:
    from models.learning import LearningReview

    row = LearningReview(lesson_id=None, version=None, stage=stage, decision=decision, confidence=confidence,
                         relied_on={"release": release.id, "measures": seen}, checked=[
                             {"item": "builds at this stage", "passed": (seen["new"].get("builds") or 0) >= MIN_BUILDS},
                             {"item": "no clear regression", "passed": decision != "roll_back"}],
                         hard_rules=[], reasons=reasons, model=None, criteria_version=None, by=by, release_id=release.id,
                         sent_to_owner=False)
    db.add(row)
    events.record("release.stage", outcome="rolled_back" if decision == "roll_back" else "ok", release_id=release.id,
                  payload={"stage": stage, "decision": decision, "measures": seen, "by": by})
    await db.flush()
    return row


async def _pause_new(db, release: Any, stable: int, why: str) -> list[str]:
    """The lessons the stopped release added are paused, so the next release does not stage them again."""
    from models.learning import LearningLesson
    from services.learning import releases

    before = {l.get("lesson") for l in releases.load(stable).get("lessons") or []}
    paused = []
    for entry in release.entries or []:
        if entry.get("lesson") in before:
            continue
        lesson = await db.get(LearningLesson, entry.get("lesson"))
        if lesson is not None and lesson.status == "in_force":
            lesson.status = "paused"
            lesson.updated_at = datetime.now(timezone.utc)
            paused.append(lesson.id)
    if paused:
        events.record("release.stage", outcome="rolled_back", release_id=release.id,
                      payload={"paused": paused, "why": why})
    return paused


async def advance(db, *, now: datetime | None = None) -> dict[str, Any]:
    """Look at the staged release, if there is one, and move it on, hold it, or stop it."""
    from sqlalchemy import func, select

    from models.learning import KnowledgeRelease
    from services.learning import releases

    now = now or datetime.now(timezone.utc)
    published = events._published()
    if (published.get("rollout") or "all") not in ("canary", "orgs"):
        return {"staged": False}
    release = await db.get(KnowledgeRelease, int(published["id"]))
    if release is None:
        return {"staged": False}
    stable = int(published.get("stable") or 1)
    stage = published["rollout"]
    stages = list((release.measures_at_release or {}).get("stages") or [])
    started = _aware(datetime.fromisoformat(stages[-1]["at"])) if stages else _aware(release.created_at or now)
    seen = {"new": await measures(db, release.id, started), "old": await measures(db, stable, started)}

    regression = clear_regression(seen["new"], seen["old"])
    if regression:
        await releases.roll_back(db, stable, reason=f"Stopped at {stage}: {regression}.")
        paused = await _pause_new(db, release, stable, regression)
        await _record(db, release, stage, "roll_back", 1.0, f"Stopped on its own: {regression}.", seen, by="watcher")
        return {"staged": True, "stage": stage, "decision": "roll_back", "why": regression, "paused": paused}
    if now - started < timedelta(hours=MIN_HOURS) or (seen["new"].get("builds") or 0) < MIN_BUILDS:
        return {"staged": True, "stage": stage, "decision": "waiting", "measures": seen}

    decision, confidence, reasons = stage_call(seen["new"], seen["old"])
    await _record(db, release, stage, decision, confidence, reasons, seen, by="reviewer")
    if decision == "roll_back":
        await releases.roll_back(db, stable, reason=f"Rolled back at {stage}: {reasons}")
        await _pause_new(db, release, stable, reasons)
    elif decision == "go_on":
        nxt = STAGES[STAGES.index(stage) + 1]
        release.rollout = nxt
        release.measures_at_release = {**(release.measures_at_release or {}),
                                       "stages": stages + [{"stage": nxt, "at": now.isoformat(), "after": seen}]}
        if nxt == "all":
            events.set_current_release(release.id)
        else:
            events.set_current_release(release.id, rollout=nxt, orgs=published.get("orgs") or [], stable=stable,
                                      share=releases.ORGS_SHARE)
    await db.flush()
    return {"staged": True, "stage": stage, "decision": decision, "measures": seen}
