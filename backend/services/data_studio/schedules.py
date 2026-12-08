"""When a schedule is next due (spec §3.5, §10): "every Monday at 9",
"every day at 7", "on the 1st of each month at 8", "every hour".

Times are the organisation's own (an IANA zone on the schedule, UTC when
none), stored as UTC.
"""
from __future__ import annotations

import datetime as dt
from typing import Any
from zoneinfo import ZoneInfo

KINDS = ("hourly", "daily", "weekly", "monthly")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def clean(every: dict[str, Any] | None) -> dict[str, Any]:
    e = every if isinstance(every, dict) else {}
    kind = e.get("kind") if e.get("kind") in KINDS else "weekly"
    out = {"kind": kind, "hour": max(0, min(int(e.get("hour", 9)), 23)), "minute": max(0, min(int(e.get("minute", 0)), 59)),
           "tz": str(e.get("tz") or "UTC")}
    try:
        ZoneInfo(out["tz"])
    except Exception:  # noqa: BLE001
        out["tz"] = "UTC"
    if kind == "weekly":
        out["weekday"] = max(0, min(int(e.get("weekday", 0)), 6))
    if kind == "monthly":
        out["day"] = max(1, min(int(e.get("day", 1)), 28))
    return out


def words(every: dict[str, Any]) -> str:
    e = clean(every)
    at = f"{e['hour']:02d}:{e['minute']:02d}"
    tz = "" if e["tz"] == "UTC" else f" ({e['tz']})"
    return {"hourly": f"Every hour at :{e['minute']:02d}",
            "daily": f"Every day at {at}{tz}",
            "weekly": f"Every {WEEKDAYS[e.get('weekday', 0)]} at {at}{tz}",
            "monthly": f"On day {e.get('day', 1)} of each month at {at}{tz}"}[e["kind"]]


def next_after(every: dict[str, Any], after: dt.datetime) -> dt.datetime:
    """The first moment strictly after `after` (aware) when the schedule is due, in UTC."""
    e = clean(every)
    tz = ZoneInfo(e["tz"])
    local = after.astimezone(tz)
    if e["kind"] == "hourly":
        cand = local.replace(minute=e["minute"], second=0, microsecond=0)
        if cand <= local:
            cand += dt.timedelta(hours=1)
        return cand.astimezone(dt.timezone.utc)
    cand = local.replace(hour=e["hour"], minute=e["minute"], second=0, microsecond=0)
    if e["kind"] == "daily":
        if cand <= local:
            cand += dt.timedelta(days=1)
    elif e["kind"] == "weekly":
        cand += dt.timedelta(days=(e["weekday"] - cand.weekday()) % 7)
        if cand <= local:
            cand += dt.timedelta(days=7)
    else:
        cand = cand.replace(day=e["day"])
        if cand <= local:
            month = cand.month % 12 + 1
            cand = cand.replace(year=cand.year + (cand.month == 12), month=month)
    return cand.astimezone(dt.timezone.utc)
