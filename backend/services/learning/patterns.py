"""Patterns: the same fault, seen again, counted across apps and organisations.

Every event with a signature belongs to the pattern of that signature. The
hourly job (`rebuild`) recounts the last 90 days and keeps one row per pattern:
how many events, apps and organisations, how many of those organisations
contribute, first and last seen, the week against the week before, a title in
generalised words, and a few example events.

A pattern becomes a **candidate** for a lesson once it is seen in three apps, or
in one app when it is a runtime error with a stack trace to read (plan §9). The
statuses a person or a later step sets (`in_force`, `not_a_fault`,
`recurring_despite_lesson`) are kept; the job only moves `no_lesson` and
`candidate` between themselves, and flags a pattern whose lesson is in force but
which is still happening.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from services.learning import signatures

logger = logging.getLogger(__name__)

WINDOW_DAYS = 90
APPS_FOR_A_LESSON = 3
GROUPED_KINDS = ("build.repair", "build.unrepaired", "build.failed", "review.finding", "build.run",
                 "runtime.error", "runtime.silent", "runtime.slow", "iteration", "forge.post_merge_bug")
RUNTIME_KINDS = ("runtime.error", "runtime.silent", "runtime.slow")
SET_BY_HAND = ("in_force", "not_a_fault", "recurring_despite_lesson")


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def trend_of(last_week: int, week_before: int, first_seen: datetime, now: datetime) -> str:
    if now - first_seen < timedelta(days=7):
        return "new"
    if last_week == 0 and week_before == 0:
        return "quiet"
    if last_week >= 3 and last_week > week_before * 1.5:
        return "rising"
    if last_week < week_before * 0.5:
        return "falling"
    return "steady"


async def rebuild(db, *, now: datetime | None = None) -> dict[str, int]:
    """Recount every pattern from the stream. Returns how many were written and how many are candidates."""
    from sqlalchemy import select

    from models.learning import LearningEvent, LearningPattern

    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=WINDOW_DAYS)
    week, fortnight = now - timedelta(days=7), now - timedelta(days=14)

    rows = (await db.execute(
        select(LearningEvent.id, LearningEvent.at, LearningEvent.kind, LearningEvent.signature,
               LearningEvent.component, LearningEvent.node, LearningEvent.app, LearningEvent.org_id,
               LearningEvent.contributes, LearningEvent.evidence_key, LearningEvent.payload)
        .where(LearningEvent.at >= since, LearningEvent.signature.isnot(None),
               LearningEvent.kind.in_(GROUPED_KINDS))
        .order_by(LearningEvent.at)
    )).all()

    groups: dict[str, dict[str, Any]] = {}
    for eid, at, kind, sig, component, node, app, org_id, contributes, evidence_key, payload in rows:
        at = _aware(at)
        g = groups.setdefault(sig, {"kinds": {}, "components": {}, "nodes": {}, "apps": set(), "orgs": set(),
                                    "contributing": set(), "events": 0, "week": 0, "before": 0,
                                    "first": at, "last": at, "stack": False, "latest": None, "examples": []})
        g["events"] += 1
        g["kinds"][kind] = g["kinds"].get(kind, 0) + 1
        if component:
            g["components"][component] = g["components"].get(component, 0) + 1
        if node:
            family = str(node).split(":", 1)[0]
            g["nodes"][family] = g["nodes"].get(family, 0) + 1
        if app:
            g["apps"].add(app)
        if org_id:
            g["orgs"].add(org_id)
            if contributes:
                g["contributing"].add(org_id)
        if at >= week:
            g["week"] += 1
        elif at >= fortnight:
            g["before"] += 1
        g["first"], g["last"] = min(g["first"], at), max(g["last"], at)
        if evidence_key or (payload or {}).get("evidence"):
            g["stack"] = True
        g["latest"] = (kind, payload or {}, node)
        g["examples"] = (g["examples"] + [str(eid)])[-5:]

    existing = {p.signature: p for p in (await db.execute(select(LearningPattern))).scalars()}
    candidates = 0
    for sig, g in groups.items():
        kind = max(g["kinds"], key=g["kinds"].get)
        component = max(g["components"], key=g["components"].get) if g["components"] else None
        node = max(g["nodes"], key=g["nodes"].get) if g["nodes"] else None
        k, payload, latest_node = g["latest"]
        title = signatures.title_for(k, payload, latest_node)
        ready = len(g["apps"]) >= APPS_FOR_A_LESSON or (kind in RUNTIME_KINDS and g["stack"] and g["apps"])
        p = existing.get(sig)
        if p is None:
            p = LearningPattern(signature=sig, status="no_lesson")
            db.add(p)
        p.kind, p.component, p.node, p.title = kind, component, node, title
        p.events, p.apps, p.orgs, p.contributing_orgs = g["events"], len(g["apps"]), len(g["orgs"]), len(g["contributing"])
        p.first_seen, p.last_seen = g["first"], g["last"]
        p.events_week, p.events_week_before = g["week"], g["before"]
        p.trend = trend_of(g["week"], g["before"], g["first"], now)
        p.has_stack = bool(g["stack"])
        p.examples = g["examples"]
        p.updated_at = now
        if p.status == "in_force" and p.lesson_in_force_at and g["last"] > _aware(p.lesson_in_force_at):
            p.status = "recurring_despite_lesson"
        elif p.status not in SET_BY_HAND:
            p.status = "candidate" if ready else "no_lesson"
        if p.status == "candidate":
            candidates += 1
    # Patterns with nothing left in the window go quiet, not away: their counts are history.
    for sig, p in existing.items():
        if sig not in groups and p.trend != "quiet":
            p.trend, p.events_week, p.events_week_before, p.updated_at = "quiet", 0, 0, now
    await db.commit()
    return {"patterns": len(groups), "candidates": candidates}


async def upstream_causes(db, *, since: datetime) -> list[dict[str, Any]]:
    """Runtime errors by the component that wrote the failing file (from provenance)
    against the component where the error showed. A page error in a file the data
    model's step wrote is a data-model cause."""
    from sqlalchemy import select

    from models.learning import LearningEvent

    rows = (await db.execute(
        select(LearningEvent.component, LearningEvent.payload)
        .where(LearningEvent.at >= since, LearningEvent.kind.in_(RUNTIME_KINDS))
    )).all()
    counts: dict[tuple[str, str], int] = {}
    for component, payload in rows:
        shown = str((payload or {}).get("kind") or "runtime")
        wrote = ((payload or {}).get("written_by") or {}).get("component") or component or "unknown"
        counts[(wrote, shown)] = counts.get((wrote, shown), 0) + 1
    return [{"written_by": w, "showed_as": s, "errors": n}
            for (w, s), n in sorted(counts.items(), key=lambda kv: -kv[1])]
