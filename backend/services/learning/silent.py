"""Failures nobody reports (plan §10.2).

Nightly, for the apps worked on lately: their expected-behaviour statements run
on a copy (`proof.CopyRunner`). One that passed last time and fails now is a
`runtime.silent` event: the app broke without a crash anyone saw. The button
and accessibility audits are read the same way, without writing the app (the
button audit's own pass wires buttons in place; here it only reports).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from services.learning import events, statements
from services.learning.signatures import for_text, generalise

logger = logging.getLogger(__name__)

APPS_A_NIGHT = 10


def buttons(output_dir: str | Path) -> list[dict[str, Any]]:
    """Buttons that do nothing, read from the app's page schemas without changing them."""
    from services.button_audit import audit_button_actions
    from services.route_slug import route_from_slug

    root = Path(output_dir) / "app" / "src" / "schemas"
    if not root.exists():
        return []
    routes = [route_from_slug(str(p.relative_to(root).with_suffix(""))) for p in root.rglob("*.json")]
    try:
        from services.crud_actions import build_workflow_index
        index = build_workflow_index(str(Path(output_dir) / "app"))
    except Exception:  # noqa: BLE001
        index = None
    found = []
    for p in root.rglob("*.json"):
        try:
            schema = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        route = route_from_slug(str(p.relative_to(root).with_suffix("")))
        _schema, findings = audit_button_actions(json.loads(json.dumps(schema)), routes, index, route=route)
        found += [{"route": route, "finding": str(f)[:200]} for f in findings]
    return found


def accessibility(output_dir: str | Path) -> list[dict[str, Any]]:
    from services.accessibility_audit import _heuristic_audit_output_dir

    try:
        return list(_heuristic_audit_output_dir(str(Path(output_dir) / "app")))
    except Exception:  # noqa: BLE001
        return []


def check_app(output_dir: str | Path, project_id: Any, *, runner_factory: Any = None) -> dict[str, int]:
    """One app: statements on a copy, then the audits. Records what it finds."""
    from services.learning import proof
    from services.learning.heal import RUNNER_FACTORY

    out = {"statements": 0, "silent": 0, "buttons": 0, "accessibility": 0}
    # An app kept by hand is still read (the audits below), but its statements are not: they are kept in its folder.
    items = [] if events.kept_by_hand(output_dir) else statements.refresh(output_dir)
    if items:
        try:
            runner = (runner_factory or RUNNER_FACTORY)(output_dir)
        except proof.ProofUnavailable as exc:
            logger.info("[learning] no copy of %s tonight: %s", Path(output_dir).name, exc)
            runner = None
        if runner is not None:
            try:
                results = runner.statements(items)
            finally:
                runner.close()
            out["statements"] = len(results)
            by_id = {i["id"]: i for i in items}
            for broken in statements.record(output_dir, results):
                item = by_id.get(broken["id"]) or {}
                says = generalise(item.get("says") or broken["id"])
                events.record("runtime.silent", output_dir=output_dir, project_id=project_id,
                              component="pages" if item.get("kind") == "page" else
                              "workflows" if item.get("kind") == "workflow" else "data_model",
                              node=item.get("route") or item.get("workflow") or item.get("path"),
                              outcome="failed", signature=for_text(f"silent {item.get('kind')}: {says}"),
                              payload={"statement": broken["id"], "says": says, "said": broken.get("said")})
                out["silent"] += 1
    dead = buttons(output_dir)
    if dead:
        events.record("audit.buttons", output_dir=output_dir, project_id=project_id, component="pages",
                      outcome="failed", payload={"dead": len(dead), "examples": dead[:5]})
    out["buttons"] = len(dead)
    issues = accessibility(output_dir)
    if issues:
        events.record("audit.accessibility", output_dir=output_dir, project_id=project_id, component="design",
                      outcome="failed", payload={"issues": len(issues), "examples": issues[:5]})
    out["accessibility"] = len(issues)
    return out


async def recent_apps(db, *, now: datetime | None = None, limit: int = APPS_A_NIGHT) -> list[tuple[Any, str]]:
    """The apps worked on in the last two weeks that are on this host, most recent first."""
    from sqlalchemy import func, select

    from models.learning import LearningEvent
    from models.project import Project

    now = now or datetime.now(timezone.utc)
    recent = (await db.execute(
        select(LearningEvent.project_id, func.max(LearningEvent.at)).where(
            LearningEvent.at >= now - timedelta(days=14), LearningEvent.project_id.is_not(None))
        .group_by(LearningEvent.project_id).order_by(func.max(LearningEvent.at).desc()).limit(limit)
    )).all()
    out = []
    for project_id, _at in recent:
        project = await db.get(Project, project_id)
        if project is not None and project.output_dir and Path(project.output_dir).is_dir():
            out.append((project_id, project.output_dir))
    return out


async def nightly(db, *, now: datetime | None = None, runner_factory: Any = None) -> dict[str, int]:
    """Up to `APPS_A_NIGHT` recent apps, each checked on a copy."""
    import asyncio

    total = {"apps": 0, "silent": 0}
    for project_id, output_dir in await recent_apps(db, now=now):
        try:
            got = await asyncio.to_thread(check_app, output_dir, project_id, runner_factory=runner_factory)
        except Exception:  # noqa: BLE001
            logger.warning("[learning] nightly check failed for %s", output_dir, exc_info=True)
            continue
        total["apps"] += 1
        total["silent"] += got["silent"]
    return total
