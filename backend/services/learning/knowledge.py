"""How a build and Smith read what Forge has learned (plan §7).

Every agent that reads skills reads its lessons in the same place
(`skills.block_for`), and the observer reads the lessons that are checks for
the step it judges. A build reads the release it pinned when it started; Smith
reads the current one.

What applies is chosen in code, not by a model: the lesson's carrier must
reach this agent (or this step, for a check), and its scope must hold for this
app: everywhere, this organisation, or this app. The most specific come first,
then those seen in the most apps, up to `BUDGET`.

Where two things disagree, the order is:
the person's own words > the organisation's house rules > this person's taste
> the more specific lesson > the more general lesson.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from services.learning import events, releases

logger = logging.getLogger(__name__)

BUDGET = 12
CONTEXT = Path(".forge") / "knowledge" / "context.json"
USED = Path(".forge") / "knowledge" / "used.json"
PACK = Path(".forge") / "knowledge" / "pack.json"
#: Lessons the super admin turned off for this app's builds.
OFF = Path(".forge") / "knowledge" / "off.json"

#: Agents that make what a person sees, so taste and house rules reach them.
TASTE_AGENTS = frozenset({"ui_director", "accessibility", "ui_engineer", "kit_engineer", "page_design",
                          "solution_architecture", "smith"})
_SPECIFIC = {"app": 0, "org": 1, "traits": 2, "users": 2, "type_domain": 2, "domain": 3, "type": 3, "platform": 4}


# ── the app's context, read into its folder on every turn ──────────────────


def _write(path: Path, doc: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, path)


def context(output_dir: str | Path | None) -> dict[str, Any]:
    if not output_dir:
        return {}
    try:
        return json.loads((Path(output_dir) / CONTEXT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


async def adopt(output_dir: str | Path, project: Any, db: Any, *, person_id: Any = None) -> dict[str, Any]:
    """Who the app belongs to and who is asking, with their house rules and taste,
    written where agents read it without a database. Never stops a turn."""
    try:
        from services.learning import overlays

        from services.learning import profiles

        org_id = getattr(project, "org_id", None)
        person_id = person_id or getattr(project, "owner_id", None)
        before = context(output_dir).get("profile") or {}
        try:
            profile = await profiles.refresh(db, project, output_dir, known_mtime=before.get("_mtime")) or before
        except Exception:  # noqa: BLE001
            logger.warning("[learning] profile not read for %s", output_dir, exc_info=True)
            profile = before
        doc = {
            "org_id": str(org_id) if org_id else None,
            "project_id": str(getattr(project, "id", "") or "") or None,
            "person_id": str(person_id) if person_id else None,
            "house_rules": await overlays.rules_for(db, "org", org_id) if org_id else [],
            "taste": await overlays.rules_for(db, "person", person_id) if person_id else [],
            "profile": profile,
            "at": datetime.now(timezone.utc).isoformat(),
        }
        _write(Path(output_dir) / CONTEXT, doc)
        try:
            await resolve(db, output_dir, doc)
        except Exception:  # noqa: BLE001
            logger.warning("[learning] knowledge pack not written for %s", output_dir, exc_info=True)
        return doc
    except Exception:  # noqa: BLE001
        logger.warning("[learning] knowledge context not read for %s", output_dir, exc_info=True)
        return {}


# ── choosing ───────────────────────────────────────────────────────────────


def applies(lesson: dict[str, Any], ctx: dict[str, Any]) -> bool:
    scope = lesson.get("scope") or {}
    level = scope.get("level") or "platform"
    if level == "platform":
        return True
    if level == "org":
        return bool(scope.get("org_id")) and str(scope.get("org_id")) == str(ctx.get("org_id") or "")
    if level == "app":
        return bool(scope.get("project_id")) and str(scope.get("project_id")) == str(ctx.get("project_id") or "")
    profile = ctx.get("profile") or {}
    if profile.get("low_confidence") and not profile.get("confirmed"):
        return False  # not sure what kind of app this is: only lessons for every app, its org, or itself
    wanted = {k: v for k, v in scope.items() if k not in ("level",) and v}
    return bool(wanted) and all(
        (v in (profile.get(k) or []) if isinstance(profile.get(k), list) else profile.get(k) == v)
        for k, v in wanted.items())


def reaches(lesson: dict[str, Any], *, agent: str | None = None, node: str | None = None) -> bool:
    carrier = lesson.get("carrier") or {}
    kind = carrier.get("kind")
    if agent:
        if kind == "skill":
            return agent in (carrier.get("agents") or [])
        if kind == "note":
            return agent == "smith" or agent in (carrier.get("agents") or [])
        return False
    if node:
        target = str(carrier.get("node") or "")
        return kind == "check" and bool(target) and (node == target or node.split(":", 1)[0] == target)
    return False


def turned_off(output_dir: str | Path | None) -> set[str]:
    if not output_dir:
        return set()
    try:
        return set(json.loads((Path(output_dir) / OFF).read_text(encoding="utf-8")).get("lessons") or [])
    except (OSError, ValueError):
        return set()


def turn_off(output_dir: str | Path, lesson_id: str, off: bool = True) -> list[str]:
    held = turned_off(output_dir)
    (held.add if off else held.discard)(lesson_id)
    _write(Path(output_dir) / OFF, {"lessons": sorted(held), "at": datetime.now(timezone.utc).isoformat()})
    return sorted(held)


def choose(release: dict[str, Any], ctx: dict[str, Any], *, agent: str | None = None, node: str | None = None,
           budget: int = BUDGET, off: set[str] | None = None) -> list[dict[str, Any]]:
    held = [l for l in release.get("lessons") or [] if applies(l, ctx) and reaches(l, agent=agent, node=node)
            and l.get("lesson") not in (off or set())]
    held.sort(key=lambda l: (_SPECIFIC.get((l.get("scope") or {}).get("level") or "platform", 4),
                             -int((l.get("evidence") or {}).get("apps") or 0), l.get("lesson") or ""))
    return held[:budget]


def _now_for(output_dir: str | Path | None) -> int:
    """The release this app would get if it started now (rollout-aware)."""
    ctx = context(output_dir)
    return events.release_for(ctx.get("org_id"), ctx.get("project_id"))


def _release_for(output_dir: str | Path | None, agent: str | None) -> dict[str, Any]:
    pinned = events.pinned_release(output_dir) if agent != "smith" else None
    return releases.load(pinned or _now_for(output_dir))


def _note_used(output_dir: str | Path, key: str, release_id: int, lessons: list[str]) -> None:
    path = Path(output_dir) / USED
    if not lessons and not path.exists():
        return  # nothing handed, nothing to say: an app with no lessons gets no file
    try:
        doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        doc = {}
    entry = {"release": release_id, "lessons": lessons}
    if {k: v for k, v in (doc.get(key) or {}).items() if k != "at"} == entry:
        return
    doc[key] = {**entry, "at": datetime.now(timezone.utc).isoformat()}
    try:
        _write(path, doc)
    except OSError:
        return
    if lessons:
        events.record("lesson.used", output_dir=output_dir, node=key, outcome="ok", release_id=release_id,
                      payload={"lessons": lessons, "for": key})


# ── what agents read ───────────────────────────────────────────────────────


def _lines(items: Iterable[Any], key: str = "rule") -> list[str]:
    out = []
    for item in items:
        text = item.get(key) if isinstance(item, dict) else item
        if text and str(text).strip():
            out.append(f"- {str(text).strip()}")
    return out


def block_for(agent: str, output_dir: str | Path | None) -> str:
    """The lessons, house rules and taste `agent` reads, as one block for its prompt; "" when none."""
    if not output_dir:
        return ""
    try:
        ctx = context(output_dir)
        release = _release_for(output_dir, agent)
        chosen = choose(release, ctx, agent=agent, off=turned_off(output_dir))
        parts: list[str] = []
        if chosen:
            parts.append("## What Forge has learned\n\nLessons from earlier builds, for this part of the work. "
                         "Follow them unless what the person asked says otherwise.\n\n"
                         + "\n".join(f"- {l['statement']}" for l in chosen))
        if agent in TASTE_AGENTS:
            house = _lines(ctx.get("house_rules") or [])
            taste = _lines(ctx.get("taste") or [])
            if house:
                parts.append("## This organisation's house rules\n\n" + "\n".join(house))
            if taste:
                parts.append("## What this person tends to want\n\n" + "\n".join(taste))
        _note_used(output_dir, agent, int(release.get("id") or 0), [l["lesson"] for l in chosen])
        if not parts:
            return ""
        order = ("\n\nWhere these disagree: what the person asked wins, then the house rules, then the "
                 "person's taste, then the lessons (the more specific first)." if len(parts) > 1 else "")
        return "\n\n".join(parts) + order + "\n"
    except Exception:  # noqa: BLE001 — knowledge never stops the work
        logger.warning("[learning] no knowledge block for %s", agent, exc_info=True)
        return ""


def checks_for(node: str, output_dir: str | Path | None) -> list[str]:
    """What the observer also checks for this step, from lessons that are checks."""
    if not output_dir or not node:
        return []
    try:
        ctx = context(output_dir)
        release = _release_for(output_dir, None)
        chosen = choose(release, ctx, node=node, off=turned_off(output_dir))
        _note_used(output_dir, f"observer:{node.split(':', 1)[0]}", int(release.get("id") or 0),
                   [l["lesson"] for l in chosen])
        return [str((l.get("carrier") or {}).get("describe") or l["statement"]) for l in chosen]
    except Exception:  # noqa: BLE001
        logger.warning("[learning] no lesson checks for %s", node, exc_info=True)
        return []


def used(output_dir: str | Path) -> dict[str, Any]:
    """Which lessons each agent and check was handed in this app: the lessons-used panel."""
    try:
        return json.loads((Path(output_dir) / USED).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# ── the build's pack, the gate, and what Smith offers ───────────────────────


def _requirement_texts(output_dir: str | Path) -> list[str]:
    try:
        doc = json.loads((Path(output_dir) / ".forge" / "blueprint" / "current.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    from services.learning.profiles import texts

    parts = texts(doc)
    return [parts.get("requirements") or "", parts.get("capabilities") or ""]


def asks_for(output_dir: str | Path | None, ctx: dict[str, Any] | None = None,
             release: dict[str, Any] | None = None) -> dict[str, list[dict[str, Any]]]:
    """Learned gate questions and proposed defaults for this app. A need the person's own
    requirements already cover is settled by their words and not asked."""
    from services.learning import needs

    if not output_dir:
        return {"questions": [], "defaults": [], "settled": []}
    ctx = ctx if ctx is not None else context(output_dir)
    release = release or _release_for(output_dir, None)
    off = turned_off(output_dir)
    said = needs.said_in(_requirement_texts(output_dir))
    out: dict[str, list[dict[str, Any]]] = {"questions": [], "defaults": [], "settled": []}
    for l in release.get("lessons") or []:
        carrier = l.get("carrier") or {}
        if carrier.get("kind") not in ("gate_question", "default") or l.get("lesson") in off or not applies(l, ctx):
            continue
        row = {"lesson": l.get("lesson"), "need": carrier.get("need"), "scope": l.get("scope") or {},
               "text": carrier.get("question") or carrier.get("requirement") or l.get("statement")}
        if carrier.get("need") in said:
            out["settled"].append({**row, "why": "the requirements already say this"})
        else:
            out["questions" if carrier["kind"] == "gate_question" else "defaults"].append(row)
    return out


async def resolve(db, output_dir: str | Path, ctx: dict[str, Any] | None = None) -> dict[str, Any]:
    """What this build is given, written once to `.forge/knowledge/pack.json` for every agent and the panel."""
    from collections import Counter

    from services.learning import reference
    from services.learning.profiles import said

    ctx = ctx if ctx is not None else context(output_dir)
    release = _release_for(output_dir, None)
    off = turned_off(output_dir)
    profile = ctx.get("profile") or {}
    held = [l for l in release.get("lessons") or [] if applies(l, ctx)]
    pack = {
        "release": int(release.get("id") or 0),
        "profile": {k: profile.get(k) for k in ("type", "domain", "users", "traits", "region", "confidence",
                                                 "low_confidence", "confirmed")},
        "profile_said": said(profile) if profile else "",
        "by_scope": dict(Counter((l.get("scope") or {}).get("level") or "platform" for l in held)),
        "lessons": [{"lesson": l.get("lesson"), "statement": l.get("statement"), "scope": l.get("scope") or {},
                     "rung": l.get("rung"), "carrier": (l.get("carrier") or {}).get("kind"),
                     "for": (l.get("carrier") or {}).get("agents") or (l.get("carrier") or {}).get("node"),
                     "off": l.get("lesson") in off} for l in held],
        "asks": asks_for(output_dir, ctx, release),
        "references": await reference.for_profile(db, profile, limit=8),
        "low_confidence": bool(profile.get("low_confidence", True)),
        "at": datetime.now(timezone.utc).isoformat(),
    }
    _write(Path(output_dir) / PACK, pack)
    return pack


def pack(output_dir: str | Path) -> dict[str, Any]:
    try:
        return json.loads((Path(output_dir) / PACK).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def new_since(output_dir: str | Path | None) -> list[dict[str, Any]]:
    """Lessons in force now that apply to this app but are newer than the release it was built with."""
    if not output_dir:
        return []
    pinned = events.pinned_release(output_dir)
    if not pinned:
        return []
    ctx = context(output_dir)
    then = {l.get("lesson"): l.get("version") for l in releases.load(pinned).get("lessons") or []}
    now = releases.load(_now_for(output_dir))
    return [l for l in now.get("lessons") or []
            if applies(l, ctx) and then.get(l.get("lesson")) != l.get("version")
            and (l.get("carrier") or {}).get("kind") in ("skill", "check", "default", "note")]


def why(output_dir: str | Path, path: str) -> dict[str, Any]:
    """Why a file is as it is: who wrote it, the lessons they were given, from which release."""
    from services.learning import provenance

    who = provenance.of_file(output_dir, path) or {}
    given = used(output_dir)
    keys = [k for k in (who.get("agent"), f"observer:{str(who.get('node') or '').split(':', 1)[0]}") if k]
    by_id = {l.get("lesson"): l for l in releases.load(int(who.get("release") or events.pinned_release(output_dir)
                                                          or _now_for(output_dir))).get("lessons") or []}
    lessons = []
    for k in keys:
        for lid in (given.get(k) or {}).get("lessons") or []:
            l = by_id.get(lid) or {}
            lessons.append({"lesson": lid, "statement": l.get("statement"),
                            "seen_in_apps": (l.get("evidence") or {}).get("apps"),
                            "organisations": (l.get("evidence") or {}).get("orgs")})
    return {"path": path, "written_by": who, "lessons": lessons}


def smith_block(output_dir: str | Path | None) -> str:
    """What Smith can offer from learning: improvements newer than the app, and its own lessons."""
    newer = new_since(output_dir)
    if not newer:
        return ""
    lines = "\n".join(f"- {l['statement']}" for l in newer[:6])
    return ("## Learned since this app was built\n\n"
            f"{len(newer)} improvement{'s' if len(newer) != 1 else ''} Forge learned after this app was built "
            "would apply to it. Offer them when they bear on what the person is asking; never apply one "
            "without their yes.\n\n" + lines + "\n")


def gate_view(output_dir: str | Path | None, *, super_admin: bool = False) -> dict[str, Any]:
    """What the review before a build shows from learning: what Forge took the app to be, the
    questions and defaults learned from apps like it, and which the person's words already settle.
    The lessons themselves are for the super admin only."""
    from services.learning import needs as _needs
    from services.learning.profiles import said

    if not output_dir:
        return {}
    ctx = context(output_dir)
    profile = ctx.get("profile") or {}
    got = pack(output_dir)
    asks = asks_for(output_dir, ctx)
    for kind in ("questions", "defaults"):
        for row in asks[kind]:
            need = _needs.get(str(row.get("need") or ""))
            row["add"] = need.requirement if need else row.get("text")
    out = {
        "profile": {k: profile.get(k) or [] for k in ("type", "domain", "users", "traits")},
        "profile_said": said(profile) if profile else "",
        "confirmed": bool(profile.get("confirmed")),
        "low_confidence": bool(profile.get("low_confidence", True)) if profile else True,
        **asks,
        "release": got.get("release"),
        "without_guidance": not profile or not got,
    }
    if super_admin:
        out["lessons_used"] = {"by_scope": got.get("by_scope") or {}, "count": len(got.get("lessons") or []),
                               "references": len(got.get("references") or [])}
    return out


def note_shown(output_dir: str | Path, view: dict[str, Any], *, project_id: Any = None, org_id: Any = None) -> None:
    """Each learned question is counted once per app, when first shown; retire reads whether it was taken."""
    path = Path(output_dir) / ".forge" / "knowledge" / "asked.json"
    try:
        shown = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        shown = {}
    changed = False
    for row in view.get("questions") or []:
        if row.get("lesson") and row["lesson"] not in shown:
            shown[row["lesson"]] = {"need": row.get("need"), "taken": False}
            events.record("gate.question", output_dir=output_dir, project_id=project_id, org_id=org_id,
                          outcome="ok", payload={"lesson": row["lesson"], "need": row.get("need"), "taken": False})
            changed = True
    said = {r.get("need") for r in view.get("settled") or []}
    for lesson, row in shown.items():
        if not row.get("taken") and row.get("need") in said:
            row["taken"] = True
            events.record("gate.question", output_dir=output_dir, project_id=project_id, org_id=org_id,
                          outcome="accepted", payload={"lesson": lesson, "need": row.get("need"), "taken": True})
            changed = True
    if changed:
        _write(path, shown)
