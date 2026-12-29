"""Where a lesson holds: climbing, narrowing, erasure (plan §12).

A lesson's scope is the narrowest kind of app all its evidence shares, and only
above one organisation when 3 contributing organisations stand behind it:

    app < org < type×domain < domain | type < platform

Evidence from one type and one domain is a type×domain lesson, not a platform
one, however many organisations it came from. Evidence spread across kinds of
app is a platform lesson.

Weekly, every lesson is looked at again (`recheck`):

* **climb**: an organisation's lesson whose pattern now has 3 contributing
  organisations is proposed again at the shared scope (a new version, decided
  by the reviewer like any other);
* **narrow**: a lesson above organisation scope whose pattern came back in apps
  outside its scope, or whose organisations fell below 3 (an organisation left,
  stopped contributing, or was erased), gets a narrower version at once.

`erase_org` removes an organisation's events and evidence, then rechecks.
"""
from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Iterable

logger = logging.getLogger(__name__)

ORGS_ABOVE_ONE = 3


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _contributing(examples: Iterable[dict[str, Any]]) -> set[str]:
    return {str(e["org_id"]) for e in examples if e.get("org_id") and e.get("contributes", True) is not False}


async def profiles_of(db, project_ids: Iterable[Any]) -> list[dict[str, Any]]:
    from models.learning import LearningAppProfile
    from services.learning.profiles import _facets, for_context

    out = []
    for pid in {p for p in project_ids if p}:
        row = await db.get(LearningAppProfile, pid)
        if row is not None:
            out.append(for_context(_facets(row), confirmed=row.confirmed_by_person))
    return out


def shared(profiles: list[dict[str, Any]]) -> dict[str, Any]:
    """The narrowest cell every profile is in: type×domain, a domain, a type, or nothing shared."""
    if not profiles:
        return {}
    types = set.intersection(*(set(p.get("type") or []) for p in profiles))
    domains = set.intersection(*(set(p.get("domain") or []) for p in profiles))
    if types and domains:
        return {"level": "type_domain", "type": sorted(types)[0], "domain": sorted(domains)[0]}
    if domains:
        return {"level": "domain", "domain": sorted(domains)[0]}
    if types:
        return {"level": "type", "type": sorted(types)[0]}
    return {"level": "platform"}


def choose(examples: list[dict[str, Any]], profiles: list[dict[str, Any]]) -> dict[str, Any]:
    """The scope a new lesson starts at."""
    orgs = _contributing(examples)
    if len(orgs) >= ORGS_ABOVE_ONE:
        return shared(profiles) or {"level": "platform"}
    counted = Counter(str(e["org_id"]) for e in examples if e.get("org_id"))
    if counted:
        return {"level": "org", "org_id": counted.most_common(1)[0][0]}
    return {"level": "platform"}


def holds_in(scope: dict[str, Any], profile: dict[str, Any]) -> bool:
    from services.learning.knowledge import applies

    return applies({"scope": scope}, {"profile": profile})


async def _evidence(db, signature: str) -> list[dict[str, Any]]:
    from sqlalchemy import select

    from models.learning import LearningEvent

    rows = (await db.execute(select(LearningEvent).where(LearningEvent.signature == signature)
                             .order_by(LearningEvent.at.desc()).limit(500))).scalars().all()
    return [{"org_id": str(r.org_id) if r.org_id else None, "project_id": r.project_id, "contributes": r.contributes,
             "at": r.at} for r in rows]


async def recheck(db, *, now: datetime | None = None) -> dict[str, int]:
    """Climb and narrow every lesson against its evidence as it is now."""
    from models.learning import LearningPattern
    from services.learning import lessons, releases

    now = now or datetime.now(timezone.utc)
    out = {"narrowed": 0, "climbing": 0}
    changed = False
    for lesson, version in await releases.in_force(db):
        if not lesson.pattern_id:
            continue
        pattern = await db.get(LearningPattern, lesson.pattern_id)
        if pattern is None:
            continue
        found = await _evidence(db, pattern.signature)
        profiles = await profiles_of(db, (e["project_id"] for e in found))
        scope = dict(version.scope or {})
        level = scope.get("level") or "platform"
        orgs = _contributing(found)
        if level not in ("org", "app"):
            # Narrow: below 3 organisations, or it came back after going in force.
            since = lesson.in_force_at
            failing = {e["project_id"] for e in found if since and e["at"] and _aware(e["at"]) > _aware(since)}
            recurring = bool(failing) and pattern.status == "recurring_despite_lesson"
            if len(orgs) < ORGS_ABOVE_ONE or recurring:
                held = [e for e in found if e["project_id"] not in failing]
                narrower = None
                if recurring and len(_contributing(held)) >= ORGS_ABOVE_ONE:
                    narrower = shared(await profiles_of(db, (e["project_id"] for e in held)))
                    if narrower.get("level") == "platform" or narrower == scope:
                        narrower = None
                if narrower is None:
                    top = Counter(e["org_id"] for e in (held or found) if e["org_id"]).most_common(1)
                    narrower = {"level": "org", "org_id": top[0][0]} if top else None
                if narrower and narrower != scope:
                    why = ("it came back in apps outside where it holds" if recurring
                           else "fewer than 3 organisations stand behind it now")
                    await lessons.new_version(db, lesson, version, scope=narrower, proposed_by="scopes",
                                              proof={**(version.proof or {}), "narrowed": why})
                    out["narrowed"] += 1
                    changed = True
        elif len(orgs) >= ORGS_ABOVE_ONE:
            wider = shared(profiles) or {"level": "platform"}
            if wider.get("level") not in ("org", "app"):
                # Climbing is a new decision: the pattern goes back to the daily pass at the wider scope.
                pattern.status = "candidate"
                pattern.lesson_id = None
                pattern.scope_hint = {**(pattern.scope_hint or {}), "climb_from": lesson.id, "climb_to": wider}
                out["climbing"] += 1
    if changed:
        await releases.build(db, note="Lessons narrowed to where they hold.")
    await db.flush()
    return out


async def erase_org(db, org_id: Any) -> dict[str, int]:
    """An organisation's learning goes: its events and evidence (`events.erase_org`), its overlays and
    app profiles; then counts are recomputed and lessons it held above one organisation narrow."""
    from sqlalchemy import delete

    from models.learning import LearningAppProfile, LearningOverlay
    from services.learning import events, patterns

    gone = await events.erase_org(db, org_id)
    oid = events._uuid(org_id)
    await db.execute(delete(LearningOverlay).where(LearningOverlay.scope == "org", LearningOverlay.owner_id == oid))
    await db.execute(delete(LearningAppProfile).where(LearningAppProfile.org_id == oid))
    await db.flush()
    await patterns.rebuild(db)
    out = await recheck(db)
    await db.commit()
    return {"events": int(gone), **out}
