"""Reference patterns: parts of a Blueprint that several organisations built alike (plan §5.7, §12).

A part's **shape** is compared, not its words: a record's name and the names
and types of its fields; a process's trigger and the kinds of its steps; a
screen's pattern and the record it shows. A shape built by at least 3
organisations in apps of the same kind is no one organisation's wording, which
is what lets it be shown to anyone (names still go through the deny-list).

A shape that is in an app's first Blueprint version and still there, unchanged,
in its current one was accepted without change; `accepted_rate` is that share.
Builds see the patterns for their kind of app in `pack.json`; Smith and the
admin can search them.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping

ORGS = 3
MAX_FIELDS = 14


def _norm(name: Any) -> str:
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", str(name or "")).lower()
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


def _singular(name: str) -> str:
    return name[:-3] + "y" if name.endswith("ies") else name[:-1] if name.endswith("s") and not name.endswith("ss") \
        else name


def shapes(doc: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Each part of the Blueprint as a shape: what it is, without whose it is."""
    out = []
    entities = (doc.get("data") or {}).get("entities") or doc.get("entities") or []
    names = {}
    for e in entities:
        if not isinstance(e, Mapping) or not e.get("name"):
            continue
        name = _singular(_norm(e["name"]))
        names[str(e.get("id") or "")] = name
        fields = sorted({(_norm(f.get("name")), str(f.get("type") or "")) for f in e.get("fields") or []
                         if isinstance(f, Mapping) and f.get("name") and not f.get("primaryKey")
                         and _norm(f.get("name")) not in ("created_at", "updated_at", "id")})[:MAX_FIELDS]
        if len(fields) >= 2:
            out.append({"component": "data_model", "title": f"A {name.replace('_', ' ')} record",
                        "fragment": {"record": name}, "fields": fields})
    for w in doc.get("workflows") or []:
        if not isinstance(w, Mapping):
            continue
        trigger = w.get("trigger") or {}
        steps = [s for s in w.get("steps") or [] if isinstance(s, Mapping)]
        writes = sorted({_singular(_norm((s.get("config") or {}).get("table"))) for s in steps
                         if str((s.get("config") or {}).get("actionType") or "").startswith("db_")
                         and (s.get("config") or {}).get("table")})
        if not writes:
            continue  # a process's shape is what it changes
        started = str(trigger.get("kind") or trigger.get("type") or "manual")
        actions = sorted({str((s.get("config") or {}).get("actionType") or s.get("type") or "") for s in steps} - {""})
        out.append({"component": "workflows",
                    "title": f"A process started {started} that writes {', '.join(x.replace('_', ' ') for x in writes[:3])}",
                    "fragment": {"trigger": started, "writes": writes[:6], "does": actions[:12]}})
    for p in doc.get("pages") or []:
        if not isinstance(p, Mapping) or not p.get("pattern"):
            continue
        data = p.get("data") if isinstance(p.get("data"), Mapping) else {}
        primary = names.get(str(data.get("primaryEntity") or ""), "")
        if not primary:
            continue  # a screen's shape is what it shows; one that shows no record says nothing reusable
        support = sorted({names.get(str(x), "") for x in data.get("supportingEntities") or []} - {""})
        out.append({"component": "pages",
                    "title": f"A {str(p['pattern']).replace('_', ' ')} screen for {primary.replace('_', ' ')}"
                             + (f" with {', '.join(x.replace('_', ' ') for x in support[:3])}" if support else ""),
                    "fragment": {"pattern": str(p["pattern"]), "shows": primary, "with": support}})
    return out


def key_of(component: str, fragment: Mapping[str, Any], cell: tuple[str | None, str | None]) -> str:
    raw = json.dumps({"c": component, "f": fragment, "t": cell[0], "d": cell[1]}, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def _whole(shape: Mapping[str, Any]) -> str:
    """A shape with its details, to tell whether the person kept it as first built."""
    return json.dumps([shape["component"], shape["fragment"], shape.get("fields")], sort_keys=True, default=list)


def _first_version(output_dir: str | Path) -> dict[str, Any] | None:
    root = Path(output_dir) / ".forge" / "blueprint" / "versions"
    versions = sorted(root.glob("v*.json"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0)) if root.is_dir() else []
    for path in versions:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return None


async def rebuild(db) -> dict[str, int]:
    """Every app with a profile: its shapes, counted by kind of app and organisation."""
    from sqlalchemy import delete, select

    from models.learning import LearningAppProfile, LearningReferencePattern
    from models.project import Project
    from services.learning.hard_rules import names_in
    from services.learning.overlays import known_names
    from services.learning.profiles import _facets, for_context

    seen: dict[str, dict[str, Any]] = defaultdict(lambda: {"orgs": set(), "apps": set(), "kept": 0, "first": 0})
    for row in (await db.execute(select(LearningAppProfile))).scalars().all():
        project = await db.get(Project, row.project_id)
        if project is None or not project.output_dir or not row.org_id:
            continue
        try:
            doc = json.loads((Path(project.output_dir) / ".forge" / "blueprint" / "current.json").read_text("utf-8"))
        except (OSError, ValueError):
            continue
        prof = for_context(_facets(row))
        cells = [(t, d) for t in prof["type"][:1] for d in prof["domain"][:1]] or [(t, None) for t in prof["type"][:1]]
        first = _first_version(project.output_dir)
        first_keys = {_whole(s) for s in shapes(first)} if first else set()
        for cell in cells:
            for s in shapes(doc):
                k = key_of(s["component"], s["fragment"], cell)
                g = seen[k]
                g.update({"component": s["component"], "title": s["title"], "fragment": dict(s["fragment"]),
                          "cell": cell})
                g.setdefault("fields", defaultdict(int))
                for f in s.get("fields") or []:
                    g["fields"][f] += 1
                g["orgs"].add(str(row.org_id))
                g["apps"].add(str(row.project_id))
                if first is not None:
                    g["first"] += 1
                    g["kept"] += 1 if _whole(s) in first_keys else 0
    names = await known_names(db)
    await db.execute(delete(LearningReferencePattern))
    kept = 0
    for k, g in seen.items():
        if g.get("fields"):
            # A record's fields: the ones most of these apps gave it.
            common = sorted(f for f, n in g["fields"].items() if n * 2 >= len(g["apps"]))
            g["fragment"]["fields"] = [{"name": n, "type": t} for n, t in common][:MAX_FIELDS]
        if len(g["orgs"]) < ORGS or names_in(json.dumps(g["fragment"]) + " " + g["title"], names):
            continue
        db.add(LearningReferencePattern(
            key=k, type=g["cell"][0], domain=g["cell"][1], component=g["component"], title=g["title"][:200],
            fragment=g["fragment"], orgs=len(g["orgs"]), apps=len(g["apps"]),
            accepted_rate=round(g["kept"] / g["first"], 3) if g["first"] else None))
        kept += 1
    await db.flush()
    return {"shapes": len(seen), "patterns": kept}


def out(r: Any) -> dict[str, Any]:
    return {"key": r.key, "type": r.type, "domain": r.domain, "component": r.component, "title": r.title,
            "fragment": r.fragment or {}, "orgs": r.orgs, "apps": r.apps, "uses": r.uses,
            "accepted_rate": float(r.accepted_rate) if r.accepted_rate is not None else None}


async def for_profile(db, profile: Mapping[str, Any], *, limit: int = 8) -> list[dict[str, Any]]:
    """The patterns for an app's kind: its type×domain first, then its type."""
    from sqlalchemy import or_, select

    from models.learning import LearningReferencePattern

    types, domains = list(profile.get("type") or []), list(profile.get("domain") or [])
    if not types:
        return []
    rows = (await db.execute(select(LearningReferencePattern).where(
        LearningReferencePattern.type.in_(types),
        or_(LearningReferencePattern.domain.in_(domains), LearningReferencePattern.domain.is_(None)))
    )).scalars().all() if db is not None else []
    rows.sort(key=lambda r: (r.domain is None, -(r.orgs or 0), -float(r.accepted_rate or 0)))
    return [out(r) for r in rows[:limit]]


async def search(db, question: str, profile: Mapping[str, Any] | None = None, *, k: int = 8) -> list[dict[str, Any]]:
    """Patterns and lessons by words, the app's own kind first."""
    from sqlalchemy import select

    from models.learning import LearningReferencePattern
    from services.learning import releases
    from services.learning.lessons import to_dict

    words = {w for w in re.findall(r"[a-z]{3,}", (question or "").lower())}
    if not words:
        return []
    types = set((profile or {}).get("type") or [])

    def score(text: str, bonus: float = 0.0) -> float:
        have = set(re.findall(r"[a-z]{3,}", text.lower()))
        return len(words & have) + bonus

    found = []
    for r in (await db.execute(select(LearningReferencePattern))).scalars().all():
        s = score(r.title + " " + json.dumps(r.fragment), 0.5 if r.type in types else 0.0)
        if s >= 1:
            found.append({"kind": "pattern", "score": s, **out(r)})
    for lesson, version in await releases.in_force(db):
        s = score(version.statement or "")
        if s >= 1:
            d = to_dict(lesson, version)
            found.append({"kind": "lesson", "score": s, "id": d["id"], "statement": d.get("statement"),
                          "scope": d.get("scope")})
    return sorted(found, key=lambda x: -x["score"])[:k]
