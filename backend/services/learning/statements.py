"""What an app is expected to do, as statements that can be run (plan §10, §10.2).

Each statement is one thing a person would try, read from the app's own
definition, with no model:

* every page opens, for a role that uses it, without an error;
* every process a person starts runs to its end, for a role allowed to start it;
* every list the app serves answers, for a role that may read it.

They are kept in `.forge/expects.json` with the result of their last run. They
run on a copy (`proof.CopyRunner`): after a fix, before it is applied, and
nightly, so a statement that passed and now fails is a silent failure the app
never reported.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

FILE = Path(".forge") / "expects.json"
MAX = 60


def _roles(item: dict) -> list[str]:
    """Who may do it: the role ids a page or process names. `access` is a mode word ("role_restricted"), not a role."""
    for key in ("users", "roles", "allowedRoles", "who"):
        value = item.get(key)
        if isinstance(value, list) and value:
            return [str(v.get("id") if isinstance(v, dict) else v) for v in value if v]
        if isinstance(value, str) and value:
            return [value]
    return []


def derive(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """The statements an app's definition implies."""
    out: list[dict[str, Any]] = []
    for page in doc.get("pages") or []:
        if not isinstance(page, dict) or not page.get("route") or "[" in str(page.get("route")):
            continue
        roles = _roles(page)
        out.append({"id": f"page:{page['route']}", "kind": "page", "route": page["route"],
                    "as": roles[0] if roles else "", "says": f"{page['route']} opens without an error"})
    for flow in doc.get("workflows") or []:
        if not isinstance(flow, dict) or not flow.get("id"):
            continue
        trigger = flow.get("trigger") or {}
        started_by = (trigger.get("kind") or trigger.get("type")) if isinstance(trigger, dict) else None
        if started_by not in (None, "manual", "form", "button", "action"):
            continue  # schedules and events start on their own; a person does not try them
        roles = _roles(flow)
        out.append({"id": f"workflow:{flow['id']}", "kind": "workflow", "workflow": flow["id"],
                    "as": roles[0] if roles else "", "input": {},
                    "says": f"{flow.get('name') or flow['id']} runs to its end"})
    for entity in (doc.get("data") or {}).get("entities") or doc.get("entities") or []:
        name = entity.get("apiName") or entity.get("table") or entity.get("name") if isinstance(entity, dict) else None
        if not name:
            continue
        slug = str(name).strip().lower().replace(" ", "_")
        out.append({"id": f"list:{slug}", "kind": "request", "method": "GET", "path": f"/api/data/{slug}",
                    "as": "", "says": f"the {slug} list answers"})
    return out[:MAX]


def read(output_dir: str | Path) -> dict[str, Any]:
    try:
        return json.loads((Path(output_dir) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"statements": [], "results": {}}


def write(output_dir: str | Path, doc: dict[str, Any]) -> None:
    path = Path(output_dir) / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def refresh(output_dir: str | Path) -> list[dict[str, Any]]:
    """The statements for the app's current definition, keeping the last results."""
    from services.blueprint.service import BlueprintService

    try:
        doc = BlueprintService.load(output_dir=str(output_dir)).doc
    except Exception:  # noqa: BLE001 — no definition, no statements
        return read(output_dir).get("statements") or []
    held = read(output_dir)
    statements = derive(doc)
    # What every feature skill the app took in says must happen: its proofs, checked with the rest.
    try:
        from services.feature_skills import proof_statements
        have = {s["id"] for s in statements}
        statements += [p for p in proof_statements(output_dir) if p.get("id") not in have]
    except Exception:  # noqa: BLE001 — the app's own statements stand without them
        pass
    write(output_dir, {"statements": statements, "results": held.get("results") or {}})
    return statements


def record(output_dir: str | Path, results: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the results of a run; return the statements that passed last time and fail now."""
    held = read(output_dir)
    before = held.get("results") or {}
    now = datetime.now(timezone.utc).isoformat()
    newly = [{"id": sid, **r} for sid, r in results.items()
             if not r.get("passed") and (before.get(sid) or {}).get("passed")]
    held["results"] = {**before, **{sid: {**r, "at": now} for sid, r in results.items()}}
    write(output_dir, held)
    return newly
