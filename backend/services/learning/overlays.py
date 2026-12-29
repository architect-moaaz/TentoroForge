"""House rules for an organisation, and one person's taste (plan §5.4).

Taste is learned from the changes a person asks for after a build that are
about look and feel ("taste" in `iteration_kinds`). Taste follows a person into
every organisation they build for, so a person's overlay holds taste and
nothing else: no organisation's names, content or data.

An organisation's house rules are the rules its admins wrote
(`settings.learning.house_rules`), and taste two or more of its people asked
for alike.

Each change is a new version, so what a build read can always be told.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from services.learning.hard_rules import names_in
from services.learning.scrub import scrub_text
from services.learning.signatures import for_text

PER_PERSON = 8
PER_ORG = 12
WINDOW = timedelta(days=90)


def _rule(words: str, known_names: list[str]) -> str | None:
    text = scrub_text(" ".join(str(words or "").split()), limit=240)
    if not text or len(text) < 8 or "<" in text:
        return None
    for name in names_in(text, known_names):
        text = re.sub(re.escape(name), "", text, flags=re.I)
    text = " ".join(text.split())
    return text[0].upper() + text[1:] if len(text) >= 8 else None


async def rules_for(db, scope: str, owner_id: Any) -> list[dict[str, Any]]:
    from sqlalchemy import select

    from models.learning import LearningOverlay

    if not owner_id:
        return []
    row = (await db.execute(
        select(LearningOverlay).where(LearningOverlay.scope == scope, LearningOverlay.owner_id == owner_id)
        .order_by(LearningOverlay.version.desc()).limit(1)
    )).scalar()
    return list(row.rules or []) if row else []


async def _save(db, scope: str, owner_id: Any, rules: list[dict[str, Any]]) -> bool:
    from sqlalchemy import select

    from models.learning import LearningOverlay

    last = (await db.execute(
        select(LearningOverlay).where(LearningOverlay.scope == scope, LearningOverlay.owner_id == owner_id)
        .order_by(LearningOverlay.version.desc()).limit(1)
    )).scalar()
    if last is not None and [r.get("rule") for r in last.rules or []] == [r.get("rule") for r in rules]:
        return False
    db.add(LearningOverlay(scope=scope, owner_id=owner_id, version=(last.version + 1) if last else 1, rules=rules))
    return True


async def known_names(db) -> list[str]:
    from sqlalchemy import select

    from models.org import Organization
    from models.project import Project

    names: list[str] = []
    for name, slug in (await db.execute(select(Organization.name, Organization.slug))).all():
        names += [n for n in (name, slug) if n]
    names += [n for (n,) in (await db.execute(select(Project.name))).all() if n]
    return names


async def rebuild(db, *, now: datetime | None = None) -> dict[str, int]:
    from sqlalchemy import select

    from models.learning import LearningEvent
    from models.org import Organization

    now = now or datetime.now(timezone.utc)
    since = now - WINDOW
    taste_turns = {str((p or {}).get("turn")) for (p,) in (await db.execute(
        select(LearningEvent.payload).where(LearningEvent.kind == "iteration", LearningEvent.at >= since)
    )).all() if (p or {}).get("kind") == "taste"}
    turns = (await db.execute(
        select(LearningEvent).where(LearningEvent.kind == "smith.turn", LearningEvent.at >= since,
                                    LearningEvent.person_id.is_not(None)).order_by(LearningEvent.at.desc())
    )).scalars().all()
    names = await known_names(db)

    by_person: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    by_org: dict[Any, dict[str, dict[str, Any]]] = defaultdict(dict)
    for turn in turns:
        payload = turn.payload or {}
        if not (payload.get("kind") == "taste" or str(turn.id) in taste_turns or turn.id.hex in taste_turns):
            continue
        if payload.get("status") not in ("resolved", None, ""):
            continue  # only what was done, not what was asked and dropped
        rule = _rule(payload.get("asked") or "", names)
        if not rule:
            continue
        mine = by_person[turn.person_id]
        if len(mine) < PER_PERSON and rule not in {r["rule"] for r in mine}:
            mine.append({"rule": rule, "component": turn.component or "design", "from": str(turn.id)})
        if turn.org_id and turn.contributes is not False:
            sig = for_text(rule)
            slot = by_org[turn.org_id].setdefault(sig, {"rule": rule, "component": turn.component or "design",
                                                        "people": set()})
            slot["people"].add(str(turn.person_id))

    changed = 0
    for person_id, rules in by_person.items():
        changed += await _save(db, "person", person_id, rules)
    orgs = (await db.execute(select(Organization.id, Organization.settings))).all()
    for org_id, settings in orgs:
        written = [{"rule": str(r).strip(), "component": "any", "by": "admin"}
                   for r in (((settings or {}).get("learning") or {}).get("house_rules") or []) if str(r).strip()]
        shared = [{"rule": s["rule"], "component": s["component"], "people": len(s["people"])}
                  for s in by_org.get(org_id, {}).values() if len(s["people"]) >= 2]
        shared.sort(key=lambda s: -s["people"])
        rules = (written + shared)[:PER_ORG]
        if rules or await rules_for(db, "org", org_id):
            changed += await _save(db, "org", org_id, rules)
    await db.flush()
    return {"people": len(by_person), "changed": changed}
