"""Forge's status page (missing-features list, 2026-12-23): is Forge working now, how has it been, and what is
being done about it.

ONCE A MINUTE the leading worker checks each part a person relies on and writes one line:

  - Forge (the API): the line being written at all. A minute with no line is a minute it was not running, so a
    restart or an outage shows as the gap it was.
  - Database: `SELECT 1`.
  - AI model service: the model provider's list of models, which costs nothing; every five minutes, the latest
    answer kept for the minutes between.
  - Single sign-on bridge: its health address, only where the platform hosts one.

The lines are kept in a file a day beside the usage ledger (`build_usage._ledger_path`), never in the database,
so a database outage still has its record. Ninety days are kept.

NOTICES are what a super admin says while something is wrong: a title, a few words, and a state that moves from
investigating to resolved. They are kept in the same place.

WHAT THE PAGE SHOWS IS FOR ANYONE: each part's state and its uptime by day, and the notices. Never an error's
text, an address, a host or a key.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

INTERVAL_S = 60
MODEL_EVERY = 5
KEEP_DAYS = 90
TIMEOUT_S = 5.0

#: The parts shown, in order: (id, name).
COMPONENTS: tuple[tuple[str, str], ...] = (
    ("api", "Forge"),
    ("database", "Database"),
    ("model", "AI model service"),
    ("sso", "Single sign-on"),
)
STATES = ("investigating", "identified", "monitoring", "resolved")


def _dir() -> Path:
    override = os.environ.get("FORGE_STATUS_DIR")
    if override:
        return Path(override)
    from services.build_usage import _ledger_path
    return _ledger_path().parent / "status"


def _day_file(day: str) -> Path:
    return _dir() / f"checks-{day}.jsonl"


def _today(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


# --------------------------------------------------------------------------- #
# The checks
# --------------------------------------------------------------------------- #

async def _database() -> bool:
    from sqlalchemy import text
    from database import async_session
    try:
        async with async_session() as s:
            await asyncio.wait_for(s.execute(text("SELECT 1")), TIMEOUT_S)
        return True
    except Exception:  # noqa: BLE001
        return False


async def _model(http: httpx.AsyncClient) -> bool | None:
    from config import ANTHROPIC_API_KEY
    if not ANTHROPIC_API_KEY:
        return None
    try:
        r = await http.get("https://api.anthropic.com/v1/models", params={"limit": 1},
                           headers={"x-api-key": ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01"})
        return r.status_code == 200
    except httpx.HTTPError:
        return False


async def _sso(http: httpx.AsyncClient) -> bool | None:
    from services.sso import jackson_client
    if not jackson_client.configured():
        return None
    try:
        return (await http.get(jackson_client.bridge_url() + "/api/health")).status_code == 200
    except httpx.HTTPError:
        return False


_last_model: dict[str, Any] = {"n": 0, "ok": None}


async def check_once(http: httpx.AsyncClient | None = None, *, now: float | None = None) -> dict[str, Any]:
    """One minute's line, written. A part the platform does not have is left out of the line."""
    own = http is None
    http = http or httpx.AsyncClient(timeout=TIMEOUT_S)
    try:
        if _last_model["n"] % MODEL_EVERY == 0:
            _last_model["ok"] = await _model(http)
        _last_model["n"] += 1
        line: dict[str, Any] = {"ts": round(now if now is not None else time.time(), 1), "api": True,
                                "database": await _database()}
        if _last_model["ok"] is not None:
            line["model"] = _last_model["ok"]
        sso = await _sso(http)
        if sso is not None:
            line["sso"] = sso
    finally:
        if own:
            await http.aclose()
    write(line)
    return line


def write(line: dict[str, Any]) -> None:
    d = _dir()
    d.mkdir(parents=True, exist_ok=True)
    with open(_day_file(_today(float(line["ts"]))), "a") as f:
        f.write(json.dumps(line) + "\n")


def prune(now: float | None = None) -> None:
    cut = _today((now or time.time()) - KEEP_DAYS * 86400)
    for p in _dir().glob("checks-*.jsonl"):
        if p.stem.removeprefix("checks-") < cut:
            p.unlink(missing_ok=True)


async def watch_forever() -> None:
    pruned = ""
    async with httpx.AsyncClient(timeout=TIMEOUT_S) as http:
        while True:
            try:
                await check_once(http)
                if pruned != _today(time.time()):            # once a day, the first minute of it
                    prune()
                    pruned = _today(time.time())
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 — the watch never dies
                logger.warning("[status] the check could not run", exc_info=True)
            await asyncio.sleep(INTERVAL_S)


# --------------------------------------------------------------------------- #
# What the page shows
# --------------------------------------------------------------------------- #

def _lines(day: str) -> list[dict[str, Any]]:
    p = _day_file(day)
    if not p.exists():
        return []
    out = []
    for raw in p.read_text().splitlines():
        try:
            out.append(json.loads(raw))
        except ValueError:
            continue
    return out


def _first_ts() -> float | None:
    files = sorted(_dir().glob("checks-*.jsonl")) if _dir().exists() else []
    for p in files:
        ls = _lines(p.stem.removeprefix("checks-"))
        if ls:
            return float(ls[0]["ts"])
    return None


def view(*, days: int = KEEP_DAYS, now: float | None = None) -> dict[str, Any]:
    """The page: each part's state now and its uptime per day (None for a day before checks began or a part the
    platform does not have), the notices, and Forge's overall state."""
    now = now or time.time()
    first = _first_ts()
    today = datetime.fromtimestamp(now, timezone.utc).date()
    per: dict[str, list[dict[str, Any]]] = {c: [] for c, _n in COMPONENTS}
    seen_any = {c: False for c, _n in COMPONENTS}
    latest: dict[str, Any] = {}
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        key = d.isoformat()
        lines = _lines(key)
        if lines:
            latest = lines[-1]
        start = datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()
        # the minutes the day had while checks were running: from the first check, up to now
        lo, hi = max(start, first or now), min(start + 86400, now)
        minutes = max(0, int((hi - lo) // INTERVAL_S)) if first is not None and hi > lo else 0
        for c, _n in COMPONENTS:
            if c == "api":
                up = min(len({int(float(x["ts"]) // INTERVAL_S) for x in lines}), minutes) if minutes else 0
                pct = round(100 * up / minutes, 2) if minutes else None
            else:
                said = [x[c] for x in lines if c in x]
                seen_any[c] = seen_any[c] or bool(said)
                # a minute Forge itself was not running says nothing about the database or the model
                pct = round(100 * sum(1 for v in said if v) / len(said), 2) if said else None
            per[c].append({"date": key, "uptime": pct})
    stale = not latest or now - float(latest.get("ts") or 0) > 3 * INTERVAL_S
    components = []
    for c, name in COMPONENTS:
        if c != "api" and not seen_any[c]:
            continue
        if c == "api":
            state = "unknown" if first is None else ("down" if stale else "operational")
        elif stale or c not in latest:
            state = "unknown"
        else:
            state = "operational" if latest[c] else "down"
        known = [x["uptime"] for x in per[c] if x["uptime"] is not None]
        components.append({"id": c, "name": name, "state": state, "days": per[c],
                           "uptime": round(sum(known) / len(known), 2) if known else None})
    # notices still open, and those resolved in the last week
    notices = [public_notice(n) for n in read_notices() if n["state"] != "resolved"
               or now - _parse(n.get("resolved_at")) < 7 * 86400]
    open_ = [n for n in notices if n["state"] != "resolved"]
    state_of = {x["id"]: x["state"] for x in components}
    if state_of.get("api") == "down":
        overall = "down"
    elif "down" in state_of.values() or open_:
        overall = "degraded"
    elif state_of and all(s == "operational" for s in state_of.values()):
        overall = "operational"
    else:
        overall = "unknown"
    return {"overall": overall, "components": components, "notices": notices,
            "checked_at": latest.get("ts") if latest else None, "since": first}


def _parse(at: Any) -> float:
    try:
        return datetime.fromisoformat(str(at)).timestamp()
    except (TypeError, ValueError):
        return 0.0


# --------------------------------------------------------------------------- #
# Notices
# --------------------------------------------------------------------------- #

def _notices_file() -> Path:
    return _dir() / "notices.json"


def read_notices() -> list[dict[str, Any]]:
    p = _notices_file()
    try:
        rows = json.loads(p.read_text()) if p.exists() else []
    except ValueError:
        rows = []
    return sorted([r for r in rows if isinstance(r, dict)], key=lambda r: str(r.get("at") or ""), reverse=True)


def _save(rows: list[dict[str, Any]]) -> None:
    d = _dir()
    d.mkdir(parents=True, exist_ok=True)
    tmp = _notices_file().with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, indent=1))
    tmp.replace(_notices_file())


def post_notice(*, title: str, body: str, state: str = "investigating", by: str = "") -> dict[str, Any]:
    if state not in STATES:
        raise ValueError(f"state is one of {', '.join(STATES)}")
    at = datetime.now(timezone.utc).isoformat()
    n = {"id": uuid.uuid4().hex[:12], "title": title.strip()[:120], "state": state, "at": at,
         "updates": [{"at": at, "state": state, "body": body.strip()[:2000]}], "by": by,
         "resolved_at": at if state == "resolved" else None}
    _save([n, *read_notices()])
    return n


def update_notice(notice_id: str, *, state: str, body: str = "", by: str = "") -> dict[str, Any] | None:
    if state not in STATES:
        raise ValueError(f"state is one of {', '.join(STATES)}")
    rows = read_notices()
    hit = next((r for r in rows if r.get("id") == notice_id), None)
    if hit is None:
        return None
    at = datetime.now(timezone.utc).isoformat()
    hit["state"] = state
    hit.setdefault("updates", []).append({"at": at, "state": state, "body": body.strip()[:2000]})
    hit["resolved_at"] = at if state == "resolved" else None
    _save(rows)
    return hit


def public_notice(n: dict[str, Any]) -> dict[str, Any]:
    """A notice as anyone sees it: without who posted it."""
    return {k: v for k, v in n.items() if k != "by"}
