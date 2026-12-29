"""The replay library: the cases a lesson must pass, run again (plan §5.8, §9 step 4).

Cases are kept from what happened:

* **review**: a step the observer sent back, with the check and shape it found.
  The lesson's own cases must be caught. Steps of the same kind that passed
  in other apps are kept as **clean** cases, which a new check must leave alone;
  a clean case it flags is a regression.
* **incident**: a runtime error a proven fix closed. Its failing action must
  still pass on a copy of the app.
* **statement**: what an app is expected to do that held when last run.

A review case is judged by asking the observer, with the lesson's words as a
check, about the step's output now (a model call; `use_model=False` leaves it
not run). An incident or statement case runs on a copy of its app.

Results are kept on each case, per lesson; `result_for` gives a lesson's.
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

JUDGE_MODEL = os.environ.get("FORGE_LEARNING_REPLAY_MODEL", "claude-sonnet-5-5")
CLEAN_CASES = 5
STALE = timedelta(days=7)

Judge = Callable[[dict[str, Any], dict[str, Any]], "bool | None"]


async def collect(db, pattern: Any) -> int:
    """Cases for a pattern: its own events, and clean steps of the same kind elsewhere."""
    from sqlalchemy import select

    from models.learning import LearningEvent, LearningReplayCase

    have = {(c.app, c.node, c.source, bool((c.expected or {}).get("finding"))) for c in (await db.execute(
        select(LearningReplayCase).where(LearningReplayCase.signature == pattern.signature))).scalars()}
    rows = (await db.execute(select(LearningEvent).where(LearningEvent.signature == pattern.signature)
                             .order_by(LearningEvent.at.desc()).limit(20))).scalars().all()
    made = 0
    for r in rows:
        if r.kind in ("build.repair", "build.unrepaired", "review.finding"):
            source, expected = "review", {"finding": True}
            inputs = {"node": r.node, "check": (r.payload or {}).get("check"), "shape": (r.payload or {}).get("shape")}
        elif r.kind.startswith("runtime.") or r.kind == "heal.proven":
            source, expected = "incident", {"fails": False}
            inputs = {"action": (r.payload or {}).get("action"), "route": (r.payload or {}).get("route"),
                      "workflow": (r.payload or {}).get("workflow")}
        else:
            continue
        key = (r.app, r.node, source, bool(expected.get("finding")))
        if key in have:
            continue
        have.add(key)
        db.add(LearningReplayCase(source=source, signature=pattern.signature, project_id=r.project_id,
                                  org_id=r.org_id, app=r.app, component=r.component, node=r.node,
                                  inputs=inputs, expected=expected))
        made += 1
    family = (pattern.node or "").split(":", 1)[0]
    if family and pattern.kind.startswith("build."):
        bad_apps = {r.app for r in rows}
        clean = (await db.execute(select(LearningEvent).where(
            LearningEvent.kind == "build.node", LearningEvent.outcome == "ok",
            LearningEvent.node.like(f"{family}%")).order_by(LearningEvent.at.desc()).limit(50))).scalars().all()
        for r in clean:
            key = (r.app, r.node, "review", False)
            if r.app in bad_apps or key in have:
                continue
            if sum(1 for k in have if k[2] == "review" and not k[3]) >= CLEAN_CASES:
                break
            have.add(key)
            db.add(LearningReplayCase(source="review", signature=pattern.signature, project_id=r.project_id,
                                      org_id=r.org_id, app=r.app, component=r.component, node=r.node,
                                      inputs={"node": r.node, "clean": True}, expected={"finding": False}))
            made += 1
    await db.flush()
    return made


def _slice(case: dict[str, Any]) -> dict[str, Any] | None:
    """The step's output now, as the observer is shown it."""
    from services.blueprint.observer import observation_context

    output_dir = case.get("output_dir")
    if not output_dir:
        return None
    try:
        from services.blueprint.service import BlueprintService

        doc = BlueprintService.load(output_dir=str(output_dir)).doc
    except Exception:  # noqa: BLE001
        return None
    from services.blueprint.orchestrator import DAG

    node = str(case.get("node") or "")
    family, _, subject = node.partition(":")
    if family not in DAG:
        return None
    context = observation_context(doc, agent=DAG[family].agent, subject=subject)
    return context if context.get("output") else None


def model_judge(case: dict[str, Any], lesson: dict[str, Any]) -> bool | None:
    """True when the observer, told to check the lesson, finds the fault in this step."""
    from services.blueprint.observer import critic_prompt
    from services.llm_client import complete

    try:
        context = _slice(case)
    except Exception:  # noqa: BLE001
        context = None
    if context is None:
        return None
    check = (lesson.get("carrier") or {}).get("describe") or lesson.get("statement")
    system, user = critic_prompt({**context, "lessonChecks": [check]})
    try:
        raw = complete(model=JUDGE_MODEL, max_tokens=800, content=(
            f"{system}\n\n{user}\n\nReply with JSON only: "
            '{"fails_the_check": true|false, "why": "one sentence"} — about the check above only.'))
    except Exception:  # noqa: BLE001
        logger.info("[learning] replay judge could not run", exc_info=True)
        return None
    m = re.search(r"\{.*\}", str(raw or ""), re.S)
    try:
        return bool(json.loads(m.group(0)).get("fails_the_check")) if m else None
    except ValueError:
        return None


def runner_judge(case: dict[str, Any], lesson: dict[str, Any]) -> bool | None:
    """An incident's action on a copy of its app: True when it still fails."""
    from services.learning import proof
    from services.learning.heal import RUNNER_FACTORY

    action = (case.get("inputs") or {}).get("action")
    if not action or not case.get("output_dir"):
        return None
    try:
        runner = RUNNER_FACTORY(case["output_dir"])
    except proof.ProofUnavailable:
        return None
    try:
        failed, _ = runner.act(action)
        return failed
    except proof.ProofUnavailable:
        return None
    finally:
        runner.close()


async def run(db, lesson: dict[str, Any], *, use_model: bool = True, judge: Judge | None = None,
              now: datetime | None = None) -> dict[str, Any]:
    """Every case of a lesson's pattern, judged for that lesson. Returns its replay and library results."""
    from sqlalchemy import select

    from models.learning import LearningReplayCase
    from models.project import Project

    now = now or datetime.now(timezone.utc)
    signature = (lesson.get("evidence") or {}).get("signature")
    if not signature:
        return {}
    cases = (await db.execute(select(LearningReplayCase).where(LearningReplayCase.signature == signature))).scalars().all()
    own = {"cases": 0, "passed": 0, "not_run": 0}
    library = {"run": 0, "regressions": 0, "not_run": 0}
    for c in cases:
        project = await db.get(Project, c.project_id) if c.project_id else None
        shown = {"inputs": c.inputs or {}, "node": c.node, "output_dir": getattr(project, "output_dir", None)}
        if c.source == "review":
            fn = judge or (model_judge if use_model else None)
        else:
            fn = judge or runner_judge
        verdict = fn(shown, lesson) if fn else None
        clean = (c.expected or {}).get("finding") is False
        bucket = library if clean else own
        if verdict is None:
            bucket["not_run"] += 1
            continue
        if c.source == "review":
            ok = (verdict is False) if clean else (verdict is True)
        else:
            ok = verdict is False  # the action no longer fails
        if clean:
            library["run"] += 1
            library["regressions"] += 0 if ok else 1
        else:
            own["cases"] += 1
            own["passed"] += 1 if ok else 0
        c.last_run, c.passed = now, ok
        c.result = {**(c.result or {}), lesson["lesson"] if "lesson" in lesson else lesson.get("id"): {
            "passed": ok, "at": now.isoformat()}}
    await db.flush()
    out: dict[str, Any] = {"at": now.isoformat()}
    if own["cases"] or own["not_run"]:
        out["replay"] = own
    if library["run"] or library["not_run"]:
        out["library"] = library
    return out


async def run_in_force(db, *, use_model: bool = True, judge: Judge | None = None,
                       now: datetime | None = None, force: bool = False) -> dict[str, int]:
    """Every lesson in force gets a replay result; stale ones (a week old) are run again."""
    from sqlalchemy import select

    from models.learning import LearningPattern
    from services.learning import releases
    from services.learning.lessons import to_dict

    now = now or datetime.now(timezone.utc)
    done = 0
    for lesson, version in await releases.in_force(db):
        shown = to_dict(lesson, version)
        last = await result_for(db, lesson.id)
        if not force and last.get("at") and now - datetime.fromisoformat(last["at"]) < STALE:
            continue
        if lesson.pattern_id:
            pattern = await db.get(LearningPattern, lesson.pattern_id)
            if pattern is not None:
                await collect(db, pattern)
        await run(db, shown, use_model=use_model, judge=judge, now=now)
        done += 1
    return {"run": done}


async def result_for(db, lesson_id: str) -> dict[str, Any]:
    """A lesson's latest replay: its own cases caught or fixed, and clean cases left alone."""
    from sqlalchemy import select

    from models.learning import LearningReplayCase

    cases = (await db.execute(select(LearningReplayCase))).scalars().all()
    mine = [(c, (c.result or {}).get(lesson_id)) for c in cases if (c.result or {}).get(lesson_id)]
    if not mine:
        return {}
    own = [(c, r) for c, r in mine if (c.expected or {}).get("finding") is not False]
    clean = [(c, r) for c, r in mine if (c.expected or {}).get("finding") is False]
    return {
        "at": max(r["at"] for _, r in mine),
        "cases": len(own), "passed": sum(1 for _, r in own if r["passed"]),
        "library": {"run": len(clean), "regressions": sum(1 for _, r in clean if not r["passed"])},
    }


def case_out(c: Any) -> dict[str, Any]:
    return {"id": str(c.id), "source": c.source, "signature": c.signature, "app": c.app, "component": c.component,
            "node": c.node, "expected": c.expected or {}, "last_run": c.last_run.isoformat() if c.last_run else None,
            "passed": c.passed, "lessons": sorted((c.result or {}).keys()),
            "created_at": c.created_at.isoformat() if c.created_at else None}
