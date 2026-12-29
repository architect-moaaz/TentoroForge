"""From a pattern to a lesson in force: propose, prove, review, release (plan §8).

Once a day, the candidate patterns with no lesson yet, most apps first, are
taken in turn:

1. the cause is found, walking upstream (`causes`);
2. the lesson is placed, on a ladder rung at a scope, in general words (`placement`);
3. it is proven (`placement.prove_static` now; the replay library in Phase 4);
4. the reviewer decides (`reviewer`), and its decision is carried out:
   in force, narrower, a rung lower and reviewed again, rejected, or waiting
   for the owner;
5. if anything went in, a new knowledge release is made.

A lesson for the platform's own code is drafted as a pull request
(`data/learning/prs/<lesson>.md`), scanned first so it names no organisation or
app; the owner merges it.
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from services.learning import causes, events, hard_rules, lessons, placement, releases, replay, reviewer
from services.learning.overlays import known_names

logger = logging.getLogger(__name__)

PER_DAY = 5
MAX_RE_REVIEWS = 2


async def _examples(db, pattern: Any, limit: int = 20) -> list[dict[str, Any]]:
    from sqlalchemy import select

    from models.learning import LearningEvent

    rows = (await db.execute(
        select(LearningEvent).where(LearningEvent.signature == pattern.signature)
        .order_by(LearningEvent.at.desc()).limit(limit)
    )).scalars().all()
    return [{"id": str(r.id), "at": r.at.isoformat() if r.at else None, "kind": r.kind, "node": r.node,
             "component": r.component, "org_id": str(r.org_id) if r.org_id else None,
             "project_id": r.project_id, "contributes": r.contributes, "payload": r.payload or {}} for r in rows]


async def evidence_kept(db) -> set[str]:
    """The evidence behind every lesson that is in force, or left it under 90 days ago: kept past 13 months."""
    from datetime import timedelta

    from sqlalchemy import select

    from models.learning import LearningEvent, LearningLesson, LearningLessonVersion

    since = datetime.now(timezone.utc) - timedelta(days=90)
    rows = (await db.execute(
        select(LearningLessonVersion.evidence).join(LearningLesson, LearningLesson.id == LearningLessonVersion.lesson_id)
        .where((LearningLesson.status.in_(("in_force", "approved", "paused"))) | (LearningLesson.updated_at >= since))
    )).all()
    ids = []
    for (evidence,) in rows:
        for raw in (evidence or {}).get("examples") or []:
            try:
                ids.append(uuid.UUID(str(raw)))
            except ValueError:
                continue
    if not ids:
        return set()
    keys = (await db.execute(select(LearningEvent.evidence_key).where(LearningEvent.id.in_(ids)))).all()
    return {k for (k,) in keys if k}


def prs_dir() -> Path:
    return events.home() / "prs"


def draft_pr(version: Any, names: list[str]) -> dict[str, Any]:
    """A pull request description for a platform-code lesson, refused if it names anyone."""
    carrier = version.carrier or {}
    title = str(carrier.get("title") or version.statement[:70])
    body = "\n".join([
        f"## {title}", "", str(carrier.get("body") or version.statement), "",
        "### Why", "", f"Seen in {(version.evidence or {}).get('apps', 0)} apps, "
        f"{(version.evidence or {}).get('events', 0)} times.", "",
        f"Lesson {version.lesson_id} v{version.version}.",
    ])
    leaks = hard_rules.names_in(title + "\n" + body, names)
    if leaks:
        return {"ok": False, "why": f"names {len(leaks)} organisation or app name(s)"}
    path = prs_dir() / f"{version.lesson_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# {title}\n\n{body}\n", encoding="utf-8")
    return {"ok": True, "path": str(path), "title": title, "areas": reviewer.owner_areas_touched(body)}


async def _decide(db, lesson: Any, version: Any, examples: list[dict[str, Any]], *, use_model: bool,
                  names: list[str]) -> tuple[Any, Any]:
    """Review, and carry out the decision; a lower rung is reviewed again."""
    review = None
    for _ in range(MAX_RE_REVIEWS + 1):
        review = await reviewer.review(db, lesson, version, examples=examples, use_model=use_model,
                                       known_names=names)
        now = datetime.now(timezone.utc)
        if review.decision in ("accept", "accept_narrower"):
            if review.decision == "accept_narrower":
                orgs = [e.get("org_id") for e in examples if e.get("org_id")]
                if orgs:
                    version = await lessons.new_version(
                        db, lesson, version, scope={"level": "org", "org_id": max(set(orgs), key=orgs.count)})
            version.approved_by = "reviewer"
            version.approved_at = now
            if (version.carrier or {}).get("kind") == "pr":
                drafted = draft_pr(version, names)
                version.proof = {**(version.proof or {}), "pr": drafted}
                lesson.status = "approved"  # in force once the owner merges it
            else:
                lesson.status = "in_force"
                lesson.in_force_at = now
            break
        if review.decision == "lower_rung":
            rung = lessons.lower_rung(version.ladder, version.rung)
            if rung is None:
                lesson.status = "rejected"
                break
            carrier = dict(version.carrier or {})
            if rung in ("skill", "prompt") and carrier.get("kind") != "skill":
                from services.learning.placement import AGENTS_FOR
                carrier = {"kind": "skill", "agents": sorted({a for c in version.components or []
                                                              for a in AGENTS_FOR.get(c, [])}),
                           "body": version.statement}
            elif rung == "gate_question":
                carrier = {"kind": "gate_question", "question": version.statement}
            version = await lessons.new_version(db, lesson, version, rung=rung, carrier=carrier)
            continue
        lesson.status = "rejected" if review.decision == "reject" else "proving"
        break
    lesson.updated_at = datetime.now(timezone.utc)
    return version, review


async def propose(db, *, limit: int = PER_DAY, use_model: bool = True,
                  judge: Any = None) -> dict[str, Any]:
    """One pass: lessons for the patterns that need one, decided, and a release if any went in."""
    from sqlalchemy import select

    from models.learning import LearningPattern

    patterns = (await db.execute(
        select(LearningPattern).where(LearningPattern.status == "candidate", LearningPattern.lesson_id.is_(None))
        .order_by(LearningPattern.apps.desc(), LearningPattern.events.desc()).limit(limit)
    )).scalars().all()
    names = await known_names(db)
    done: list[dict[str, Any]] = []
    went_in = False
    for pattern in patterns:
        examples = await _examples(db, pattern)
        cause = causes.find(pattern, examples, use_model=use_model)
        from services.learning import scopes

        draft = placement.place(pattern, cause, examples,
                                profiles=await scopes.profiles_of(db, (e["project_id"] for e in examples)))
        draft.proof = placement.prove_static(draft)
        lesson, version = await lessons.create(db, draft, pattern_id=pattern.id, proposed_by="proposer")
        lesson.status = "proving"
        # Its cases, run before anyone decides: caught where it was seen, quiet where it was not.
        await replay.collect(db, pattern)
        replayed = await replay.run(db, lessons.to_dict(lesson, version), use_model=use_model, judge=judge)
        if replayed:
            version.proof = {**(version.proof or {}), **replayed}
        version, review = await _decide(db, lesson, version, examples, use_model=use_model, names=names)
        pattern.lesson_id = lesson.id
        if lesson.status == "in_force":
            pattern.status = "in_force"
            pattern.lesson_in_force_at = lesson.in_force_at
            went_in = True
        done.append({"pattern": str(pattern.id), "lesson": lesson.id, "status": lesson.status,
                     "decision": review.decision if review else None})
    release = None
    if went_in:
        release = await releases.build(db)
    await db.commit()
    return {"proposed": len(done), "lessons": done, "release": release.id if release else None}


async def owner_decides(db, review_id: Any, *, accept: bool, by: str) -> dict[str, Any]:
    """A call the reviewer sent to the owner, decided."""
    from models.learning import LearningPattern, LearningReview

    review = await db.get(LearningReview, review_id)
    if review is None or not review.sent_to_owner:
        return {"ok": False}
    review.owner_decision = "accept" if accept else "reject"
    review.owner_at = datetime.now(timezone.utc)
    review.by = by
    lesson, version = await lessons.current(db, review.lesson_id)
    release = None
    if lesson is not None:
        if accept:
            version.approved_by = by
            version.approved_at = review.owner_at
            lesson.status = "approved" if (version.carrier or {}).get("kind") == "pr" else "in_force"
            lesson.in_force_at = review.owner_at if lesson.status == "in_force" else None
            if lesson.status == "approved":
                version.proof = {**(version.proof or {}), "pr": draft_pr(version, await known_names(db))}
        else:
            lesson.status = "rejected"
        if lesson.pattern_id and lesson.status == "in_force":
            pattern = await db.get(LearningPattern, lesson.pattern_id)
            if pattern is not None:
                pattern.status = "in_force"
                pattern.lesson_in_force_at = lesson.in_force_at
        if lesson.status == "in_force":
            release = await releases.build(db)
    await db.commit()
    return {"ok": True, "lesson": review.lesson_id, "status": lesson.status if lesson else None,
            "release": release.id if release else None}


async def set_status(db, lesson_id: str, status: str, *, by: str, why: str = "") -> dict[str, Any]:
    """The super admin pauses, resumes or retires a lesson; the release follows at once."""
    lesson, _version = await lessons.current(db, lesson_id)
    if lesson is None:
        return {"ok": False}
    allowed = {"paused": ("in_force",), "in_force": ("paused", "approved"), "retired": ("in_force", "paused")}
    if lesson.status not in allowed.get(status, ()):
        return {"ok": False, "why": f"a lesson {lesson.status.replace('_', ' ')} cannot be {status}"}
    was = lesson.status
    lesson.status = status
    lesson.updated_at = datetime.now(timezone.utc)
    if status == "in_force" and not lesson.in_force_at:
        lesson.in_force_at = lesson.updated_at
    from models.learning import LearningReview

    db.add(LearningReview(lesson_id=lesson.id, version=lesson.current_version, stage="overrule",
                          decision={"paused": "hold", "in_force": "go_on", "retired": "retire"}[status],
                          confidence=1.0, by=by, reasons=why or f"{was.replace('_', ' ')} → {status.replace('_', ' ')}"))
    release = await releases.build(db, note=f"{lesson.id} {status.replace('_', ' ')}")
    await db.commit()
    return {"ok": True, "status": status, "release": release.id}


def pr_text(lesson_id: str) -> str | None:
    if not re.match(r"^L-\d+$", lesson_id or ""):
        return None
    path = prs_dir() / f"{lesson_id}.md"
    return path.read_text(encoding="utf-8") if path.is_file() else None
