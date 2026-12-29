"""The knowledge map the super admin reads (plan §14 "Knowledge map").

A grid of kinds of app × industries: how many apps in each cell, how many
lessons hold there, and whether later apps there took fewer rounds of
corrections than earlier ones (the learning curve). A cell opens to its
lessons by scope, its learned questions, who its apps are used by, its
reference patterns, and the curve itself.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

#: What counts as one round of the person putting Forge right.
CORRECTIONS = ("iteration", "smith.correction", "gate.answer")


async def _profiles(db) -> list[Any]:
    from sqlalchemy import select

    from models.learning import LearningAppProfile

    return (await db.execute(select(LearningAppProfile))).scalars().all()


def _values(facet: Any) -> list[str]:
    return [f.get("value") if isinstance(f, dict) else str(f) for f in facet or [] if f]


def _held_in(lesson: dict[str, Any], type_: str, domain: str) -> bool:
    scope = lesson.get("scope") or {}
    level = scope.get("level") or "platform"
    if level == "type_domain":
        return scope.get("type_domain") == f"{type_}×{domain}" or \
            (scope.get("type") == type_ and scope.get("domain") == domain)
    if level == "type":
        return scope.get("type") == type_
    if level == "domain":
        return scope.get("domain") == domain
    return False


async def grid(db) -> dict[str, Any]:
    from services.learning import events, releases

    rows = await _profiles(db)
    cells: dict[tuple[str, str], set] = defaultdict(set)
    for r in rows:
        for t in _values(r.type) or ["unknown"]:
            for d in _values(r.domain) or ["unknown"]:
                cells[(t, d)].add(str(r.project_id))
    lessons = releases.load(events.current_release()).get("lessons") or []
    out = []
    for (t, d), apps in sorted(cells.items(), key=lambda kv: -len(kv[1])):
        held = [l for l in lessons if _held_in(l, t, d)]
        out.append({"type": t, "domain": d, "apps": len(apps), "lessons": len(held)})
    types = [t for t, _ in Counter(c["type"] for c in out for _ in range(c["apps"])).most_common()]
    domains = [d for d, _ in Counter(c["domain"] for c in out for _ in range(c["apps"])).most_common()]
    return {"cells": out, "types": types, "domains": domains, "apps": len(rows),
            "platform_lessons": len([l for l in lessons if (l.get("scope") or {}).get("level", "platform") == "platform"])}


async def curve(db, project_ids: list[str]) -> list[dict[str, Any]]:
    """Apps in the order they were first read, each with its rounds of corrections."""
    from sqlalchemy import func, select

    from models.learning import LearningAppProfile, LearningEvent

    if not project_ids:
        return []
    import uuid

    ids = [uuid.UUID(p) for p in project_ids]
    firsts = {str(p): at for p, at in (await db.execute(
        select(LearningAppProfile.project_id, LearningAppProfile.created_at)
        .where(LearningAppProfile.project_id.in_(ids)))).all()}
    counts = {str(p): n for p, n in (await db.execute(
        select(LearningEvent.project_id, func.count()).where(
            LearningEvent.project_id.in_(ids), LearningEvent.kind.in_(CORRECTIONS))
        .group_by(LearningEvent.project_id))).all()}
    ordered = sorted(project_ids, key=lambda p: (firsts.get(p) is None, firsts.get(p)))
    return [{"n": i + 1, "rounds": int(counts.get(p, 0)),
             "at": firsts[p].isoformat() if firsts.get(p) else None} for i, p in enumerate(ordered)]


async def cell(db, type_: str, domain: str) -> dict[str, Any]:
    from services.learning import events, reference, releases
    from services.learning.profiles import said

    rows = [r for r in await _profiles(db)
            if type_ in (_values(r.type) or ["unknown"]) and domain in (_values(r.domain) or ["unknown"])]
    lessons = releases.load(events.current_release()).get("lessons") or []
    by_scope: dict[str, list] = defaultdict(list)
    questions = []
    for l in lessons:
        level = (l.get("scope") or {}).get("level") or "platform"
        if level == "platform" or _held_in(l, type_, domain):
            by_scope[level].append({"lesson": l.get("lesson"), "statement": l.get("statement"),
                                    "rung": l.get("rung")})
            if (l.get("carrier") or {}).get("kind") in ("gate_question", "default") and level != "platform":
                questions.append({"lesson": l.get("lesson"), "text": (l.get("carrier") or {}).get("question")
                                  or l.get("statement"), "kind": (l.get("carrier") or {}).get("kind")})
    users = Counter(u for r in rows for u in _values(r.users))
    pts = await curve(db, [str(r.project_id) for r in rows])
    half = len(pts) // 2
    early = [p["rounds"] for p in pts[:half]] if half else []
    late = [p["rounds"] for p in pts[half:]] if half else []
    profile = {"type": [type_], "domain": [domain], "type_domain": [f"{type_}×{domain}"]}
    return {
        "type": type_, "domain": domain, "said": said({"type": [type_], "domain": [domain]}),
        "apps": len(rows), "orgs": len({str(r.org_id) for r in rows if r.org_id}),
        "lessons": {k: v for k, v in by_scope.items() if k != "platform"},
        "platform_lessons": len(by_scope.get("platform") or []),
        "questions": questions,
        "users": [{"value": u, "apps": n} for u, n in users.most_common(8)],
        "references": await reference.for_profile(db, profile, limit=12),
        "curve": pts,
        "app_list": [{"project_id": str(r.project_id), "app": r.app, "confirmed": bool(r.confirmed_by_person)}
                     for r in sorted(rows, key=lambda r: r.created_at or datetime.min.replace(tzinfo=timezone.utc),
                                     reverse=True)[:40]],
        "curve_said": (f"Earlier apps took {sum(early) / len(early):.1f} rounds of corrections; later ones "
                       f"{sum(late) / len(late):.1f}.") if early and late else "Too few apps here to draw a curve.",
    }


async def taxonomy(db) -> dict[str, Any]:
    from sqlalchemy import select

    from models.learning import LearningTaxonomy
    from services.learning import profiles

    await profiles.vocabulary(db)
    rows = (await db.execute(select(LearningTaxonomy).order_by(LearningTaxonomy.kind, LearningTaxonomy.value)))\
        .scalars().all()
    return {"proposed": [{"kind": r.kind, "value": r.value, "label": r.label, "from": r.proposed_from}
                         for r in rows if r.status == "proposed"],
            "approved": Counter(r.kind for r in rows if r.status == "approved")}


async def decide_term(db, kind: str, value: str, decision: str) -> bool:
    from models.learning import LearningTaxonomy

    row = await db.get(LearningTaxonomy, (kind, value))
    if row is None or decision not in ("approved", "refused"):
        return False
    row.status = decision
    await db.flush()
    return True
