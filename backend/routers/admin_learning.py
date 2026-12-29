"""The super admin's Learning view: how Forge and Smith are learning.

Only the platform's super admin sees it (`require_super_admin`); there is no
organisation view. Everything here is counts and short scrubbed text from the
learning stream: no app's data and no person's name.

The overview (the measures, the stream by kind and by component, patterns,
upstream causes, how changes sort, the release in force), the recent events
behind it, and the patterns.
"""
from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from models.auth import PlatformUser
from platform_admin import require_super_admin

router = APIRouter(prefix="/api/admin/learning", tags=["admin-learning"])
logger = logging.getLogger(__name__)

#: The measures read every app folder; worth a few minutes' cache.
_MEASURES_TTL_S = 300
_measures_cache: dict[int, tuple[float, dict[str, Any]]] = {}

#: The measures, in the order the overview shows them; `better` says which way is good.
MEASURES = [
    {"key": "iterations_to_yes", "label": "Iterations to yes", "better": "lower",
     "about": "Changes per app after its first build because it misread or missed what was asked."},
    {"key": "smith_fix_rate", "label": "Smith fix rate", "better": "higher", "unit": "%",
     "about": "Changes asked of Smith that changed the app and were not complained about next."},
    {"key": "runtime_errors_per_app_week", "label": "Runtime errors per app-week", "better": "lower",
     "about": "Errors reported by running apps, per app built, per week."},
    {"key": "repairs_per_build", "label": "Repairs per build", "better": "lower",
     "about": "Times the observer sent a build step back to be redone."},
    {"key": "cost_per_app_usd", "label": "Cost per app", "better": "lower", "unit": "$",
     "about": "Model spend per app: building and Smith together."},
]


async def _measures(db: AsyncSession, days: int) -> dict[str, Any]:
    hit = _measures_cache.get(days)
    if hit and time.monotonic() - hit[0] < _MEASURES_TTL_S:
        return hit[1]
    from dataclasses import asdict

    from services.learning.baseline_sources import load_apps, load_usage
    from services.learning.measures import baseline

    until = datetime.now(timezone.utc)
    since = until - timedelta(days=days)
    prev_since = since - timedelta(days=days)
    apps = await load_apps(db, since=prev_since)
    usage = load_usage()
    now_b = asdict(baseline(apps, usage, since=since, until=until))
    before_b = asdict(baseline(apps, usage, since=prev_since, until=since))
    out = {
        "window": {"since": since.isoformat(), "until": until.isoformat(), "days": days},
        "now": now_b,
        "before": before_b,
        "measures": [{**m, "value": now_b.get(m["key"]), "previous": before_b.get(m["key"])} for m in MEASURES],
    }
    _measures_cache[days] = (time.monotonic(), out)
    return out


@router.get("/overview")
async def overview(
    days: int = Query(30, ge=1, le=365),
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    from models.learning import KnowledgeRelease, LearningEvent
    from models.org import Organization
    from services.learning import events

    await events.flush_quietly(db)
    since = datetime.now(timezone.utc) - timedelta(days=days)

    by_kind = {k: {"events": n, "cost_usd": float(c or 0)} for k, n, c in (await db.execute(
        select(LearningEvent.kind, func.count(), func.sum(LearningEvent.cost_usd))
        .where(LearningEvent.at >= since).group_by(LearningEvent.kind)
    )).all()}

    component_rows = (await db.execute(
        select(LearningEvent.component, LearningEvent.kind, LearningEvent.outcome, func.count(),
               func.sum(LearningEvent.cost_usd))
        .where(LearningEvent.at >= since, LearningEvent.component.isnot(None))
        .group_by(LearningEvent.component, LearningEvent.kind, LearningEvent.outcome)
    )).all()
    per_component: dict[str, dict[str, Any]] = {}
    for component, kind, outcome, n, cost in component_rows:
        row = per_component.setdefault(component, {"component": component, "steps": 0, "repairs": 0,
                                                   "failures": 0, "review_findings": 0, "runtime_errors": 0,
                                                   "smith_turns": 0, "commits": 0, "model_calls": 0,
                                                   "cost_usd": 0.0, "recurring": 0})
        row["cost_usd"] += float(cost or 0)
        if kind == "build.node":
            row["steps"] += n
        elif kind == "build.repair":
            row["repairs"] += n
        elif kind in ("build.failed", "build.unrepaired"):
            row["failures"] += n
        elif kind == "review.finding":
            row["review_findings"] += n
        elif kind in ("runtime.error", "runtime.silent"):
            row["runtime_errors"] += n
        elif kind == "smith.turn":
            row["smith_turns"] += n
        elif kind == "blueprint.commit":
            row["commits"] += n
        elif kind == "model.call":
            row["model_calls"] += n
    for row in per_component.values():
        row["repairs_per_step"] = round(row["repairs"] / row["steps"], 2) if row["steps"] else None
        row["cost_usd"] = round(row["cost_usd"], 2)

    totals = (await db.execute(
        select(func.count(), func.count(func.distinct(LearningEvent.project_id)),
               func.count(func.distinct(LearningEvent.org_id)), func.max(LearningEvent.at))
        .where(LearningEvent.at >= since)
    )).one()
    orgs = (await db.execute(select(Organization.settings))).scalars().all()
    contributing = sum(1 for s in orgs if ((s or {}).get("learning") or {}).get("contributes", True))

    # Phase 2: patterns, where errors come from, and how changes after the build sort.
    from models.learning import LearningPattern
    from services.learning import patterns as patterns_mod

    pattern_rows = (await db.execute(
        select(LearningPattern.component, LearningPattern.status, LearningPattern.apps, func.count())
        .group_by(LearningPattern.component, LearningPattern.status, LearningPattern.apps)
    )).all()
    by_status: dict[str, int] = {}
    for component, status, apps, n in pattern_rows:
        by_status[status] = by_status.get(status, 0) + n
        if component in per_component and apps >= 2 and status != "not_a_fault":
            per_component[component]["recurring"] = per_component[component].get("recurring", 0) + n
    top = (await db.execute(
        select(LearningPattern).where(LearningPattern.status.in_(("candidate", "recurring_despite_lesson")))
        .order_by(LearningPattern.apps.desc(), LearningPattern.events.desc()).limit(5)
    )).scalars().all()
    iteration_rows = (await db.execute(
        select(LearningEvent.payload).where(LearningEvent.kind == "iteration", LearningEvent.at >= since)
    )).scalars().all()
    sorted_kinds: dict[str, int] = {}
    sorted_by: dict[str, int] = {}
    for payload in iteration_rows:
        k, by = str((payload or {}).get("kind") or "unsorted"), str((payload or {}).get("by") or "rules")
        sorted_kinds[k] = sorted_kinds.get(k, 0) + 1
        sorted_by[by] = sorted_by.get(by, 0) + 1
    phase2 = {
        "patterns": {"by_status": by_status, "top": [
            {"id": str(p.id), "title": p.title, "kind": p.kind, "component": p.component, "apps": p.apps,
             "events": p.events, "trend": p.trend, "status": p.status} for p in top]},
        "upstream": await patterns_mod.upstream_causes(db, since=since),
        "iterations": {"by_kind": sorted_kinds, "by": sorted_by},
    }

    from models.learning import LearningLesson, LearningReview

    lesson_counts = dict((await db.execute(
        select(LearningLesson.status, func.count()).group_by(LearningLesson.status))).all())
    waiting = (await db.execute(select(func.count()).select_from(LearningReview).where(
        LearningReview.sent_to_owner.is_(True), LearningReview.owner_decision.is_(None)))).scalar() or 0
    calls = (await db.execute(select(func.count()).select_from(LearningReview).where(
        LearningReview.at >= since))).scalar() or 0
    phase2["lessons"] = {"by_status": lesson_counts, "waiting_for_you": waiting, "reviewer_calls": calls}

    release = (await db.execute(select(KnowledgeRelease).order_by(KnowledgeRelease.id.desc()).limit(1))).scalar()
    return {
        "measures": await _measures(db, days),
        "stream": {
            "events": totals[0], "apps": totals[1], "orgs": totals[2],
            "last_at": totals[3].isoformat() if totals[3] else None,
            "waiting": len(events.spooled()),
            "by_kind": by_kind,
        },
        "components": sorted(per_component.values(), key=lambda r: -(r["repairs"] + r["failures"]
                                                                      + r["runtime_errors"])),
        "orgs": {"total": len(orgs), "contributing": contributing},
        "release": {
            "current": events.current_release(),
            "latest": {"id": release.id, "at": release.created_at.isoformat() if release.created_at else None,
                       "lessons": len(release.entries or []), "rollout": release.rollout,
                       "note": release.note} if release else None,
        },
        **phase2,
    }


@router.get("/events")
async def recent_events(
    kind: str | None = Query(None),
    component: str | None = Query(None),
    limit: int = Query(50, ge=1, le=500),
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """The newest events, for the overview's feed and for reading what a count stands for."""
    from models.learning import LearningEvent
    from services.learning import events

    await events.flush_quietly(db)
    q = select(LearningEvent).order_by(LearningEvent.at.desc()).limit(limit)
    if kind:
        q = q.where(LearningEvent.kind == kind)
    if component:
        q = q.where(LearningEvent.component == component)
    rows = (await db.execute(q)).scalars().all()
    return {"events": [_event_out(r) for r in rows]}


def _pattern_out(p: Any) -> dict[str, Any]:
    return {
        "id": str(p.id), "signature": p.signature, "kind": p.kind, "component": p.component, "node": p.node,
        "title": p.title, "events": p.events, "apps": p.apps, "orgs": p.orgs,
        "contributing_orgs": p.contributing_orgs, "events_week": p.events_week,
        "events_week_before": p.events_week_before, "trend": p.trend, "status": p.status,
        "has_stack": p.has_stack, "lesson_id": p.lesson_id, "note": p.note,
        "first_seen": p.first_seen.isoformat() if p.first_seen else None,
        "last_seen": p.last_seen.isoformat() if p.last_seen else None,
    }


def _event_out(r: Any) -> dict[str, Any]:
    return {
        "id": str(r.id), "at": r.at.isoformat() if r.at else None, "kind": r.kind, "app": r.app,
        "component": r.component, "node": r.node, "outcome": r.outcome, "release": r.release_id,
        "model": r.model, "cost_usd": float(r.cost_usd) if r.cost_usd is not None else None,
        "signature": r.signature, "contributes": r.contributes, "payload": r.payload or {},
        "has_evidence": bool(r.evidence_key),
    }


@router.get("/patterns")
async def list_patterns(
    component: str | None = Query(None),
    status: str | None = Query(None),
    kind: str | None = Query(None),
    sort: str = Query("apps", pattern="^(apps|events|recent)$"),
    limit: int = Query(100, ge=1, le=500),
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    from models.learning import LearningPattern

    q = select(LearningPattern)
    if component:
        q = q.where(LearningPattern.component == component)
    if status:
        q = q.where(LearningPattern.status == status)
    if kind:
        q = q.where(LearningPattern.kind == kind)
    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
    order = {"apps": (LearningPattern.apps.desc(), LearningPattern.events.desc()),
             "events": (LearningPattern.events.desc(),),
             "recent": (LearningPattern.last_seen.desc(),)}[sort]
    rows = (await db.execute(q.order_by(*order).limit(limit))).scalars().all()
    return {"patterns": [_pattern_out(p) for p in rows], "total": total}


@router.post("/patterns/rebuild")
async def rebuild_patterns(
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, int]:
    from services.learning import events, patterns

    await events.flush_quietly(db)
    return await patterns.rebuild(db)


@router.get("/patterns/{pattern_id}")
async def pattern_detail(
    pattern_id: uuid.UUID,
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    from models.learning import LearningEvent, LearningPattern

    p = await db.get(LearningPattern, pattern_id)
    if p is None:
        raise HTTPException(status_code=404, detail="No such pattern")
    rows = (await db.execute(
        select(LearningEvent).where(LearningEvent.signature == p.signature)
        .order_by(LearningEvent.at.desc()).limit(20)
    )).scalars().all()
    return {"pattern": _pattern_out(p), "events": [_event_out(r) for r in rows]}


class _PatternStatus(BaseModel):
    status: str = Field(pattern="^(no_lesson|not_a_fault)$")
    note: str | None = Field(None, max_length=1000)


@router.post("/patterns/{pattern_id}/status")
async def set_pattern_status(
    pattern_id: uuid.UUID,
    body: _PatternStatus,
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """The super admin says a pattern is not a fault (an app's own choice, a test), or that it is after all."""
    from models.learning import LearningPattern

    p = await db.get(LearningPattern, pattern_id)
    if p is None:
        raise HTTPException(status_code=404, detail="No such pattern")
    p.status = body.status
    if body.note is not None:
        p.note = body.note
    await db.commit()
    return _pattern_out(p)


# ── Lessons, the reviewer, releases (Phase 3) ──────────────────────────────


def _review_out(r: Any) -> dict[str, Any]:
    return {
        "id": str(r.id), "at": r.at.isoformat() if r.at else None, "lesson_id": r.lesson_id, "version": r.version,
        "stage": r.stage, "decision": r.decision, "confidence": float(r.confidence) if r.confidence is not None else None,
        "relied_on": r.relied_on or {}, "checked": r.checked or [], "hard_rules": r.hard_rules or [],
        "reasons": r.reasons, "model": r.model, "criteria_version": r.criteria_version,
        "sent_to_owner": r.sent_to_owner, "why_sent": r.why_sent, "owner_decision": r.owner_decision,
        "owner_at": r.owner_at.isoformat() if r.owner_at else None, "outcome": r.outcome,
        "overrules": str(r.overrules) if r.overrules else None, "by": "super admin" if r.by and r.stage == "overrule" else r.by,
    }


async def _lesson_rows(db: AsyncSession, *, status: str | None = None) -> list[dict[str, Any]]:
    from sqlalchemy import and_

    from models.learning import LearningLesson, LearningLessonVersion
    from services.learning.lessons import to_dict

    q = select(LearningLesson, LearningLessonVersion).join(
        LearningLessonVersion, and_(LearningLessonVersion.lesson_id == LearningLesson.id,
                                    LearningLessonVersion.version == LearningLesson.current_version))
    if status:
        q = q.where(LearningLesson.status == status)
    rows = (await db.execute(q.order_by(LearningLesson.id.desc()).limit(500))).all()
    return [to_dict(lesson, version) for lesson, version in rows]


@router.get("/lessons")
async def list_lessons(
    status: str | None = Query(None, max_length=16),
    component: str | None = Query(None, max_length=32),
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Every lesson, newest first, with its counts by status."""
    from models.learning import LearningLesson

    rows = await _lesson_rows(db, status=status)
    if component:
        rows = [r for r in rows if component in (r.get("components") or [])]
    by_status = dict((await db.execute(
        select(LearningLesson.status, func.count()).group_by(LearningLesson.status))).all())
    return {"lessons": rows, "by_status": by_status}


async def _uses_of(db: AsyncSession, lesson_id: str, days: int = 90) -> dict[str, Any]:
    from models.learning import LearningEvent

    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = (await db.execute(
        select(LearningEvent.app, LearningEvent.node, LearningEvent.payload).where(
            LearningEvent.kind == "lesson.used", LearningEvent.at >= since).limit(20000)
    )).all()
    apps, agents = set(), {}
    for app, node, payload in rows:
        if lesson_id in ((payload or {}).get("lessons") or []):
            apps.add(app)
            agents[node] = agents.get(node, 0) + 1
    return {"apps": len(apps), "by_agent": agents}


@router.get("/lessons/{lesson_id}")
async def lesson_detail(
    lesson_id: str,
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """A lesson: every version, every call the reviewer made on it, its pattern, its uses."""
    from models.learning import LearningPattern, LearningReview
    from services.learning import lessons as _lessons
    from services.learning import pipeline

    lesson, version = await _lessons.current(db, lesson_id)
    if lesson is None:
        raise HTTPException(status_code=404, detail="No such lesson")
    versions = await _lessons.versions(db, lesson_id)
    reviews = (await db.execute(
        select(LearningReview).where(LearningReview.lesson_id == lesson_id).order_by(LearningReview.at.desc())
    )).scalars().all()
    pattern = await db.get(LearningPattern, lesson.pattern_id) if lesson.pattern_id else None
    return {
        "lesson": _lessons.to_dict(lesson, version),
        "versions": [{**_lessons.to_dict(lesson, v), "version": v.version,
                      "created_at": v.created_at.isoformat() if v.created_at else None} for v in versions],
        "reviews": [_review_out(r) for r in reviews],
        "pattern": _pattern_out(pattern) if pattern else None,
        "pr": pipeline.pr_text(lesson_id),
        "uses": await _uses_of(db, lesson_id),
    }


class _LessonStatus(BaseModel):
    status: str = Field(pattern="^(paused|in_force|retired)$")
    why: str | None = Field(None, max_length=1000)


@router.post("/lessons/{lesson_id}/status")
async def set_lesson_status(
    lesson_id: str,
    body: _LessonStatus,
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Pause, resume or retire a lesson. A new release follows at once; builds already running keep theirs."""
    from services.learning import pipeline

    out = await pipeline.set_status(db, lesson_id, body.status, by=str(admin.id), why=body.why or "")
    if not out.get("ok"):
        raise HTTPException(status_code=409, detail=out.get("why") or "No such lesson")
    return out


class _Propose(BaseModel):
    limit: int = Field(5, ge=1, le=20)
    use_model: bool = True


@router.post("/propose")
async def propose_now(
    body: _Propose,
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Run the daily pass now: lessons for the candidate patterns, reviewed, and released."""
    from services.learning import events, patterns, pipeline

    await events.flush_quietly(db)
    await patterns.rebuild(db)
    await db.commit()
    return await pipeline.propose(db, limit=body.limit, use_model=body.use_model)


@router.get("/reviewer")
async def reviewer_view(
    days: int = Query(30, ge=1, le=365),
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """The reviewer's work, in full: its record, its bar, what waits for you, every recent call."""
    from models.learning import LearningReview, LearningReviewerCriteria
    from services.learning import reviewer

    version, criteria = await reviewer.criteria(db)
    await db.commit()
    since = datetime.now(timezone.utc) - timedelta(days=days)
    calls = (await db.execute(
        select(LearningReview).where(LearningReview.at >= since).order_by(LearningReview.at.desc()).limit(200)
    )).scalars().all()
    waiting = (await db.execute(
        select(LearningReview).where(LearningReview.sent_to_owner.is_(True), LearningReview.owner_decision.is_(None))
        .order_by(LearningReview.at)
    )).scalars().all()
    bars = (await db.execute(
        select(LearningReviewerCriteria).order_by(LearningReviewerCriteria.version.desc()))).scalars().all()
    return {
        "record": await reviewer.record(db),
        "criteria": {"version": version, "criteria": criteria},
        "criteria_versions": [{"version": b.version, "created_at": b.created_at.isoformat() if b.created_at else None,
                               "criteria": b.criteria, "change": b.change, "status": b.status, "note": b.note}
                              for b in bars],
        "waiting": [_review_out(r) for r in waiting],
        "calls": [_review_out(r) for r in calls],
        "models": {"reviewer": reviewer.REVIEWER_MODEL},
    }


class _OwnerDecision(BaseModel):
    accept: bool


@router.post("/reviews/{review_id}/owner")
async def owner_decision(
    review_id: uuid.UUID,
    body: _OwnerDecision,
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Decide a call the reviewer sent to you."""
    from services.learning import pipeline

    out = await pipeline.owner_decides(db, review_id, accept=body.accept, by=str(admin.id))
    if not out.get("ok"):
        raise HTTPException(status_code=404, detail="No call waiting for you with that id")
    return out


class _Overrule(BaseModel):
    reasons: str | None = Field(None, max_length=2000)


@router.post("/reviews/{review_id}/overrule")
async def overrule(
    review_id: uuid.UUID,
    body: _Overrule,
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Reverse a call: an accepted lesson is retired; a rejected one goes in force, if the hard rules allow it."""
    from models.learning import LearningReview
    from services.learning import hard_rules, lessons as _lessons, releases, reviewer

    original = await db.get(LearningReview, review_id)
    if original is None or not original.lesson_id:
        raise HTTPException(status_code=404, detail="No such call")
    lesson, version = await _lessons.current(db, original.lesson_id)
    if lesson is None:
        raise HTTPException(status_code=404, detail="No such lesson")
    if original.decision in ("accept", "accept_narrower"):
        lesson.status = "retired"
        decision = "retire"
    else:
        shown = _lessons.to_dict(lesson, version)
        results = hard_rules.check(shown, contributing_orgs=int((shown.get("evidence") or {}).get("contributing_orgs") or 0))
        if not hard_rules.passed(results):
            raise HTTPException(status_code=409, detail="It breaks a hard rule: " + "; ".join(
                f"{r.rule} ({r.detail})" for r in results if not r.passed))
        lesson.status = "in_force"
        lesson.in_force_at = datetime.now(timezone.utc)
        version.approved_by = str(admin.id)
        version.approved_at = lesson.in_force_at
        decision = "accept"
    row = await reviewer.overrule(db, review_id, decision=decision, by=str(admin.id), reasons=body.reasons or "")
    release = await releases.build(db, note=f"{lesson.id} overruled: {decision}")
    await db.commit()
    return {"review": _review_out(row), "status": lesson.status, "release": release.id}


class _Criteria(BaseModel):
    criteria: dict[str, Any]
    note: str | None = Field(None, max_length=1000)


@router.post("/criteria")
async def change_criteria(
    body: _Criteria,
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """A new bar for the reviewer. Stricter goes in at once; looser waits for your yes."""
    from services.learning import reviewer

    allowed = {k: v for k, v in body.criteria.items() if k in reviewer.CRITERIA_V1}
    if not allowed:
        raise HTTPException(status_code=422, detail="Nothing the reviewer's bar holds")
    row = await reviewer.propose_criteria(db, allowed, by=str(admin.id), note=body.note or "")
    await db.commit()
    return {"version": row.version, "change": row.change, "status": row.status, "criteria": row.criteria}


@router.post("/criteria/{version}/decide")
async def decide_criteria(
    version: int,
    body: _OwnerDecision,
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    from services.learning import reviewer

    row = await reviewer.owner_decides_criteria(db, version, accept=body.accept, by=str(admin.id))
    if row is None:
        raise HTTPException(status_code=404, detail="No such bar")
    await db.commit()
    return {"version": row.version, "status": row.status}


@router.get("/releases")
async def list_releases(
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """The changelog: every knowledge release, what changed in it, and which is current."""
    from models.learning import KnowledgeRelease
    from services.learning import events, releases

    rows = (await db.execute(select(KnowledgeRelease).order_by(KnowledgeRelease.id.desc()).limit(200))).scalars().all()
    return {"current": events.current_release(), "releases": [releases.out(r) for r in rows]}


class _Rollback(BaseModel):
    reason: str = Field(..., min_length=3, max_length=1000)


@router.post("/releases/{release_id}/rollback")
async def roll_back_release(
    release_id: int,
    body: _Rollback,
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Builds that start from now pin this earlier release. Running builds keep theirs."""
    from services.learning import releases

    target = await releases.roll_back(db, release_id, reason=body.reason)
    if target is None:
        raise HTTPException(status_code=404, detail="No such release")
    await db.commit()
    return releases.out(target)


@router.get("/recent")
async def recent_changes(
    days: int = Query(14, ge=1, le=365),
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """What changed in how Forge builds: lessons that went in, out or changed, newest first."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = [r for r in await _lesson_rows(db) if r.get("status") not in ("candidate",)]

    def _at(r: dict[str, Any]) -> str:
        return r.get("in_force_at") or r.get("approved_at") or r.get("created_at") or ""

    recent = [r for r in rows if _at(r) >= since.isoformat()]
    recent.sort(key=_at, reverse=True)
    return {"since": since.isoformat(), "changes": recent}


@router.get("/smith")
async def smith_view(
    days: int = Query(30, ge=1, le=365),
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """How Smith is doing: its turns by outcome and part of the app, and the lessons it reads."""
    from models.learning import LearningEvent

    since = datetime.now(timezone.utc) - timedelta(days=days)
    turns = (await db.execute(
        select(LearningEvent.outcome, LearningEvent.component, LearningEvent.payload).where(
            LearningEvent.kind == "smith.turn", LearningEvent.at >= since)
    )).all()
    corrections = (await db.execute(select(func.count()).select_from(LearningEvent).where(
        LearningEvent.kind == "smith.correction", LearningEvent.at >= since))).scalar() or 0
    by_outcome: dict[str, int] = {}
    by_component: dict[str, dict[str, int]] = {}
    by_kind: dict[str, int] = {}
    for outcome, component, payload in turns:
        by_outcome[outcome or "open"] = by_outcome.get(outcome or "open", 0) + 1
        c = by_component.setdefault(component or "unknown", {"turns": 0, "accepted": 0, "failed": 0})
        c["turns"] += 1
        c["accepted"] += 1 if outcome == "accepted" else 0
        c["failed"] += 1 if outcome == "failed" else 0
        kind = (payload or {}).get("kind") or "unsorted"
        by_kind[kind] = by_kind.get(kind, 0) + 1
    accepted = by_outcome.get("accepted", 0)
    lessons_for_smith = [l for l in await _lesson_rows(db, status="in_force")
                         if (l.get("carrier") or {}).get("kind") == "note"
                         or "smith" in ((l.get("carrier") or {}).get("agents") or [])]
    return {
        "turns": len(turns), "by_outcome": by_outcome, "by_component": by_component, "by_kind": by_kind,
        "corrections": corrections,
        "fix_rate": round(100 * max(0, accepted - corrections) / accepted, 1) if accepted else None,
        "lessons": lessons_for_smith,
    }


@router.get("/requirements")
async def requirements_view(
    days: int = Query(90, ge=1, le=365),
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """How well Forge hears what is asked: changes after the build by kind and part, questions answered,
    and the lessons on the requirement ladder."""
    from models.learning import LearningEvent

    since = datetime.now(timezone.utc) - timedelta(days=days)
    sorted_rows = (await db.execute(
        select(LearningEvent.component, LearningEvent.payload).where(
            LearningEvent.kind == "iteration", LearningEvent.at >= since)
    )).all()
    by_kind: dict[str, int] = {}
    by_component: dict[str, dict[str, int]] = {}
    for component, payload in sorted_rows:
        kind = (payload or {}).get("kind") or "unsorted"
        by_kind[kind] = by_kind.get(kind, 0) + 1
        c = by_component.setdefault(component or "unknown", {})
        c[kind] = c.get(kind, 0) + 1
    answers = (await db.execute(select(func.count()).select_from(LearningEvent).where(
        LearningEvent.kind == "gate.answer", LearningEvent.at >= since))).scalar() or 0
    commits = (await db.execute(select(func.count()).select_from(LearningEvent).where(
        LearningEvent.kind == "blueprint.commit", LearningEvent.at >= since))).scalar() or 0
    ladder = [l for l in await _lesson_rows(db) if l.get("ladder") == "requirement"
              or "requirements" in (l.get("components") or [])]
    return {"by_kind": by_kind, "by_component": by_component, "gate_answers": answers, "commits": commits,
            "lessons": ladder}


@router.get("/apps/{project_id}/lessons-used")
async def lessons_used(
    project_id: uuid.UUID,
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """One app's build as learning shaped it: what Forge took the app to be, the lessons it was given
    by scope, the reference patterns, the questions added and the needs its own words settled, and
    which lessons each agent and check was handed."""
    from pathlib import Path

    from models.project import Project
    from services.learning import events, knowledge, releases

    project = await db.get(Project, project_id)
    if project is None or not project.output_dir:
        raise HTTPException(status_code=404, detail="No such app")
    used = knowledge.used(project.output_dir)
    got = knowledge.pack(project.output_dir)
    release = releases.load(got.get("release") or events.pinned_release(project.output_dir)
                            or events.current_release())
    said = {l["lesson"]: l for l in release.get("lessons") or []}
    off = knowledge.turned_off(project.output_dir)
    handed: dict[str, list[str]] = {}
    for agent, u in used.items():
        for i in u.get("lessons") or []:
            handed.setdefault(i, []).append(agent)
    view = knowledge.gate_view(project.output_dir, super_admin=True)
    return {
        "release": release.get("id"),
        "app": Path(project.output_dir).name,
        "name": project.name,
        "profile": view.get("profile"), "profile_said": view.get("profile_said"),
        "confirmed": view.get("confirmed"), "low_confidence": view.get("low_confidence"),
        "by_scope": got.get("by_scope") or {},
        "references": got.get("references") or [],
        "questions": view.get("questions") or [], "defaults": view.get("defaults") or [],
        "settled": view.get("settled") or [],
        "lessons": [{**l, "off": l.get("lesson") in off, "handed_to": sorted(handed.get(l.get("lesson"), []))}
                    for l in got.get("lessons") or []],
        "agents": [{"agent": agent, "release": u.get("release"), "at": u.get("at"),
                    "lessons": [{"id": i, "statement": (said.get(i) or {}).get("statement")} for i in u.get("lessons") or []]}
                   for agent, u in sorted(used.items())],
        "without_guidance": not got,
    }


class _Off(BaseModel):
    off: bool = True


@router.post("/apps/{project_id}/lessons/{lesson_id}/off")
async def turn_lesson_off(
    project_id: uuid.UUID,
    lesson_id: str,
    body: _Off,
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """One lesson off (or back on) for one app's next build; every other app keeps it."""
    from models.project import Project
    from services.learning import knowledge

    project = await db.get(Project, project_id)
    if project is None or not project.output_dir:
        raise HTTPException(status_code=404, detail="No such app")
    off = knowledge.turn_off(project.output_dir, lesson_id, body.off)
    try:
        await knowledge.resolve(db, project.output_dir)
    except Exception:  # noqa: BLE001
        logger.warning("[learning] pack not rewritten for %s", project_id, exc_info=True)
    return {"off": off}


# ── Knowledge map, rollout, code merges, experiments (Phase 5) ─────────────


@router.get("/map")
async def knowledge_map(
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Kinds of app × industries: apps and lessons in each cell, and terms waiting for a yes."""
    from services.learning import knowledge_map

    return {**await knowledge_map.grid(db), "taxonomy": await knowledge_map.taxonomy(db)}


@router.get("/map/cell")
async def knowledge_map_cell(
    type: str = Query(..., min_length=1, max_length=64),
    domain: str = Query(..., min_length=1, max_length=64),
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    from services.learning import knowledge_map

    return await knowledge_map.cell(db, type, domain)


class _Term(BaseModel):
    kind: str = Field(..., max_length=16)
    value: str = Field(..., max_length=64)
    decision: str = Field(..., pattern="^(approved|refused)$")


@router.post("/taxonomy")
async def decide_term(
    body: _Term,
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """A kind of app or industry Forge met and proposed: kept in the vocabulary, or refused."""
    from services.learning import knowledge_map

    if not await knowledge_map.decide_term(db, body.kind, body.value, body.decision):
        raise HTTPException(status_code=404, detail="No such term")
    await db.commit()
    return {"ok": True}


@router.get("/rollout")
async def rollout_view(
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """The release being staged, if any; each stage call; and the reviewer's code merges."""
    from models.learning import KnowledgeRelease, LearningReview
    from services.learning import events, releases

    published = events._published()
    staged = None
    if (published.get("rollout") or "all") in ("canary", "orgs"):
        row = await db.get(KnowledgeRelease, int(published["id"]))
        staged = {**releases.out(row), "stable": published.get("stable"), "share": published.get("share"),
                  "orgs": len(published.get("orgs") or [])} if row else None
    rows = (await db.execute(select(LearningReview).where(LearningReview.lesson_id.is_(None))
                             .order_by(LearningReview.at.desc()).limit(200))).scalars().all()

    def said(r: Any) -> dict[str, Any]:
        return {"id": str(r.id), "at": r.at.isoformat() if r.at else None, "stage": r.stage,
                "decision": r.decision, "reasons": r.reasons, "checked": r.checked or [],
                "relied_on": r.relied_on or {}, "release": r.release_id, "by": r.by,
                "sent_to_owner": r.sent_to_owner, "why_sent": r.why_sent}

    return {"staged": staged, "stable": published.get("stable") or published.get("id"),
            "stages": [said(r) for r in rows if r.stage in ("canary", "orgs")],
            "code": [said(r) for r in rows if r.stage in ("code_merge", "deploy_canary", "deploy_all",
                                                         "rolled_back")]}


@router.post("/rollout/advance")
async def rollout_advance(
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Look at the staged release now rather than at the next hour."""
    from services.learning import rollout

    out = await rollout.advance(db)
    await db.commit()
    return out


@router.get("/experiments")
async def list_experiments(
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    from models.learning import LearningExperiment
    from services.learning import experiments

    rows = (await db.execute(select(LearningExperiment).order_by(LearningExperiment.started_at.desc())))\
        .scalars().all()
    return {"experiments": [experiments.out(r) for r in rows]}


class _Arm(BaseModel):
    name: str | None = Field(None, max_length=32)
    value: str = Field(..., min_length=1, max_length=64)


class _Experiment(BaseModel):
    setting: str = Field(..., pattern=r"^(node|agent):[a-z0-9_\-]+\.(model|effort)$")
    arms: list[_Arm] = Field(..., min_length=2, max_length=4)
    share: float = Field(0.1, gt=0, le=0.5)
    measure: str = Field("repairs", pattern="^(repairs|failed|cost)$")
    budget_usd: float = Field(20.0, gt=0, le=1000)
    min_runs: int = Field(10, ge=3, le=500)


@router.post("/experiments")
async def start_experiment(
    body: _Experiment,
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Try a setting on a share of builds. The first arm is today's setting."""
    from models.learning import LearningExperiment
    from services.learning import experiments

    running = (await db.execute(select(LearningExperiment).where(
        LearningExperiment.setting == body.setting, LearningExperiment.status == "running"))).scalar()
    if running is not None:
        raise HTTPException(status_code=409, detail=f"{running.id} is already trying this setting")
    row = await experiments.start(db, body.setting, [a.model_dump() for a in body.arms], share=body.share,
                                  measure=body.measure, budget_usd=body.budget_usd, min_runs=body.min_runs)
    await db.commit()
    return experiments.out(row)


@router.post("/experiments/{experiment_id}/stop")
async def stop_experiment(
    experiment_id: str,
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    from models.learning import LearningExperiment
    from services.learning import experiments

    row = await db.get(LearningExperiment, experiment_id)
    if row is None:
        raise HTTPException(status_code=404, detail="No such experiment")
    if row.status in ("running", "won"):
        row.status, row.ended_at = "stopped", datetime.now(timezone.utc)
        row.result = {**(row.result or {}), "why": "stopped by the super admin"}
    await db.flush()
    experiments.publish((await db.execute(select(LearningExperiment))).scalars().all())
    await db.commit()
    return experiments.out(row)


# ── Replay library and watched fixes (Phase 4) ─────────────────────────────


@router.get("/replay")
async def replay_view(
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """The replay library, each lesson in force with its latest replay, the fixes being watched, and the
    heals drafted for other apps."""
    from models.learning import LearningReplayCase, LearningWatch
    from services.learning import fixes, releases, replay, watch

    cases = (await db.execute(select(LearningReplayCase).order_by(LearningReplayCase.created_at.desc())
                              .limit(300))).scalars().all()
    by_source: dict[str, int] = {}
    for c in cases:
        by_source[c.source] = by_source.get(c.source, 0) + 1
    in_force = []
    for lesson, version in await releases.in_force(db):
        in_force.append({"id": lesson.id, "statement": version.statement, "rung": version.rung,
                         "replay": await replay.result_for(db, lesson.id),
                         "at_proposal": {k: (version.proof or {}).get(k) for k in ("replay", "library")}})
    watches = (await db.execute(select(LearningWatch).order_by(LearningWatch.started_at.desc()).limit(100))).scalars().all()
    return {
        "cases": [replay.case_out(c) for c in cases], "by_source": by_source, "lessons": in_force,
        "watches": [watch.out(w) for w in watches], "heals": fixes.heals(),
    }


class _Replay(BaseModel):
    use_model: bool = True


@router.post("/replay/run")
async def replay_now(
    body: _Replay,
    admin: PlatformUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Run every lesson in force against its cases now."""
    from services.learning import replay

    out = await replay.run_in_force(db, use_model=body.use_model, force=True)
    await db.commit()
    return out
