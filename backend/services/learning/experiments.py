"""One setting tried on a share of builds, the winner kept (plan §13).

A setting is a node's or an agent's model or effort:
`node:<node>.model`, `node:<node>.effort`, `agent:<agent>.model`, `agent:<agent>.effort`.
The first arm is today's setting. A build falls into an arm by its run id, so
every step of one build is in the same arm; `share` of builds are in the
experiment at all, split evenly between the arms.

Measured per arm from the stream: repairs per build for the steps it governs,
failed steps, and cost. Once each arm has `min_runs` builds the best one on the
experiment's measure wins, and is used for every build after (the setting
stays until someone changes it). It stops when its spend reaches its budget.
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from services.learning import events

logger = logging.getLogger(__name__)

FILE = "experiments.json"


def _bucket(key: str) -> float:
    return int(hashlib.sha256(key.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def _published() -> list[dict[str, Any]]:
    try:
        return json.loads((events.home() / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def publish(rows: list[Any]) -> None:
    """What builds read without the database: running experiments and kept winners."""
    doc = [{"id": r.id, "setting": r.setting, "arms": r.arms, "share": float(r.share), "status": r.status,
            "winner": (r.result or {}).get("winner")} for r in rows if r.status in ("running", "won")]
    path = events.home() / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")


def arm_for(setting: str, run: str | None) -> dict[str, Any] | None:
    """The arm this build is in for `setting`, or the kept winner; None for today's setting."""
    for e in _published():
        if e["setting"] != setting:
            continue
        if e["status"] == "won" and e.get("winner"):
            return next((a for a in e["arms"] if a["name"] == e["winner"]), None)
        if not run:
            return None
        b = _bucket(f"{e['id']}:{run}")
        share = float(e["share"] or 0)
        if b >= share:
            return None
        arm = e["arms"][int(b / share * len(e["arms"])) % len(e["arms"])]
        return arm
    return None


def _run_of(output_dir: str | Path | None) -> str | None:
    if not output_dir:
        return None
    try:
        return json.loads((Path(output_dir) / ".forge" / "knowledge" / "release.json").read_text("utf-8")).get("run")
    except (OSError, ValueError):
        return None


def tune(client: Any, node: str, agent: str, output_dir: str | Path | None = None) -> Any:
    """The model client a step runs on, with its experiment's arm applied. Today's client when none."""
    if not _published():
        return client
    run = _run_of(output_dir)
    changes = {}
    for setting, attr in ((f"node:{node}.model", "model"), (f"agent:{agent}.model", "model"),
                          (f"node:{node}.effort", "effort"), (f"agent:{agent}.effort", "effort")):
        arm = arm_for(setting, run)
        if arm and attr not in changes and hasattr(client, attr) and arm.get("value"):
            changes[attr] = arm["value"]
            if run:
                events.record("experiment.arm", output_dir=output_dir, node=node, outcome="ok",
                              payload={"run": run, "setting": setting, "arm": arm.get("name")})
    if not changes:
        return client
    try:
        return replace(client, **changes)
    except TypeError:
        return client


async def start(db, setting: str, arms: list[dict[str, Any]], *, share: float = 0.1, measure: str = "repairs",
                budget_usd: float = 20.0, min_runs: int = 10) -> Any:
    from sqlalchemy import func, select

    from models.learning import LearningExperiment

    n = (await db.execute(select(func.count()).select_from(LearningExperiment))).scalar() or 0
    named = [{"name": a.get("name") or chr(97 + i), "value": a.get("value")} for i, a in enumerate(arms)]
    row = LearningExperiment(id=f"E-{n + 1:04d}", setting=setting, arms=named, share=share, measure=measure,
                             budget_usd=budget_usd, min_runs=min_runs, status="running",
                             started_at=datetime.now(timezone.utc))
    db.add(row)
    await db.flush()
    publish((await db.execute(select(LearningExperiment))).scalars().all())
    return row


async def measure(db, row: Any) -> dict[str, dict[str, Any]]:
    """Per arm: builds, repairs and failures on the steps the setting governs, and what they cost.

    A model call carries no run, so it is the arm's when it was made in that app while that build ran."""
    from sqlalchemy import select

    from models.learning import LearningEvent

    def aware(at: datetime) -> datetime:
        return at if at.tzinfo else at.replace(tzinfo=timezone.utc)

    arms_of_run: dict[str, str] = {}
    window: dict[str, list] = {}  # run -> [app, first, last]
    for r in (await db.execute(select(LearningEvent).where(LearningEvent.kind == "experiment.arm",
                                                           LearningEvent.at >= row.started_at))).scalars():
        p = r.payload or {}
        if p.get("setting") == row.setting:
            run = str(p.get("run"))
            arms_of_run[run] = str(p.get("arm"))
            w = window.setdefault(run, [r.app, aware(r.at), aware(r.at)])
            w[1] = min(w[1], aware(r.at))
    target = row.setting.split(":", 1)[1].rsplit(".", 1)[0]
    by_node = row.setting.startswith("node:")
    out = {a["name"]: {"builds": 0, "repairs": 0, "failed": 0, "cost": 0.0} for a in row.arms}
    seen: dict[str, set] = {a["name"]: set() for a in row.arms}
    rows = (await db.execute(select(LearningEvent).where(
        LearningEvent.at >= row.started_at,
        LearningEvent.kind.in_(("build.repair", "build.failed", "build.node", "build.run", "model.call"))
    ).order_by(LearningEvent.at))).scalars().all()
    calls = []
    for r in rows:
        if r.kind == "model.call":
            calls.append(r)
            continue
        run = str((r.payload or {}).get("run") or "")
        arm = arms_of_run.get(run)
        if arm is None:
            continue
        window[run][2] = max(window[run][2], aware(r.at))
        node = str(r.node or "").split(":", 1)[0]
        if by_node and r.kind != "build.run" and node != target:
            continue
        seen[arm].add(run)
        if r.kind == "build.repair":
            out[arm]["repairs"] += 1
        elif r.kind == "build.failed":
            out[arm]["failed"] += 1
    for c in calls:
        at = aware(c.at)
        for run, (app, first, last) in window.items():
            if c.app and c.app == app and first <= at <= last:
                out[arms_of_run[run]]["cost"] += float(c.cost_usd or 0)
                break
    for name, runs in seen.items():
        out[name]["builds"] = len(runs)
        out[name]["cost"] = round(out[name]["cost"], 4)
    return out


def _score(m: dict[str, Any], measure: str) -> float:
    builds = max(1, m["builds"])
    if measure == "failed":
        return m["failed"] / builds
    if measure == "cost":
        return m["cost"] / builds
    return m["repairs"] / builds


async def conclude(db, *, now: datetime | None = None) -> dict[str, int]:
    """Each running experiment: a winner once every arm has its builds; stopped at its budget."""
    from sqlalchemy import select

    from models.learning import LearningExperiment

    now = now or datetime.now(timezone.utc)
    out = {"won": 0, "no_winner": 0, "stopped": 0}
    rows = (await db.execute(select(LearningExperiment))).scalars().all()
    for row in rows:
        if row.status != "running":
            continue
        got = await measure(db, row)
        spent = sum(m["cost"] for m in got.values())
        row.spent_usd = spent
        row.result = {**(row.result or {}), "arms": got, "at": now.isoformat()}
        if float(row.budget_usd or 0) and spent >= float(row.budget_usd):
            row.status, row.ended_at = "stopped", now
            row.result = {**row.result, "why": "its budget is spent"}
            out["stopped"] += 1
            continue
        if any(m["builds"] < int(row.min_runs or 10) for m in got.values()):
            continue
        ranked = sorted(got.items(), key=lambda kv: _score(kv[1], row.measure))
        best, base = ranked[0], got[row.arms[0]["name"]]
        if best[0] != row.arms[0]["name"] and _score(best[1], row.measure) < _score(base, row.measure) * 0.9:
            row.status, row.result = "won", {**row.result, "winner": best[0]}
            out["won"] += 1
        else:
            row.status, row.result = "no_winner", {**row.result, "winner": None,
                                                   "why": "no arm did clearly better than today's setting"}
            out["no_winner"] += 1
        row.ended_at = now
    await db.flush()
    publish(rows)
    return out


def out(row: Any) -> dict[str, Any]:
    return {"id": row.id, "setting": row.setting, "arms": row.arms, "share": float(row.share),
            "measure": row.measure, "budget_usd": float(row.budget_usd), "spent_usd": float(row.spent_usd or 0),
            "min_runs": row.min_runs, "status": row.status, "result": row.result or {},
            "started_at": row.started_at.isoformat() if row.started_at else None,
            "ended_at": row.ended_at.isoformat() if row.ended_at else None}
