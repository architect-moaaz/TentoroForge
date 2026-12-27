"""This week in your data (plan 2026-12-27, part 5): what moved in the last seven days across every app, by code
over only the rows the person may read, the most surprising first.

For each kind of record with a date that says when it happened (placed, created, filed…):

- how many came in the last 7 days, against the 7 days before and the eight weeks before that — said when it is far
  from the usual, or the most or fewest in nine weeks; with the groups that made most of the change;
- each money amount added up the same way;
- a choice whose mix moved ("Cancelled was 31% of orders, against 20% in the eight weeks before");
- and, where Data Studio has kept the copy from a week ago, how many records were added, removed and changed since.

Each insight carries the report that shows it, to open as a report. Nothing is said that the rows don't back: a
small number never reads as a trend.
"""
from __future__ import annotations

import datetime as dt
import logging
import math
from typing import Any

from services.data_studio import query as Q
from services.data_studio import store
from services.data_studio.catalogue import Catalogue, Field, RecordType

log = logging.getLogger(__name__)

WEEKS = 9                  # the last 7 days and the eight weeks before them
MIN_WEEKLY = 5             # a week with fewer than this many records says nothing about a trend
MAX_CHOICES = 4
MAX_AMOUNTS = 2
MAX_INSIGHTS = 15
WHEN_WORDS = ("placed", "created", "ordered", "booked", "filed", "opened", "submitted", "joined", "started", "date",
              "at", "on")


def when_field(r: RecordType) -> Field | None:
    """The date that says when a record happened: one named like it ("placedAt", "dateFiled"), else the first date."""
    dates = [f for f in r.fields if f.kind in ("date", "time") and not f.sensitive and not f.virtual]
    if not dates:
        return None
    low = lambda f: f.name.lower()  # noqa: E731
    for w in WHEN_WORDS[:9]:
        hit = next((f for f in dates if w in low(f)), None)
        if hit:
            return hit
    return dates[0]


def _fig(v: float) -> str:
    return f"{v:,.0f}" if abs(v) >= 100 or float(v).is_integer() else f"{v:,.2f}"


def _median(xs: list[float]) -> float:
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2 if n else 0.0


def _weeks(rows: list[list[Any]], today: dt.date, cols: int) -> list[list[float]]:
    """Per measure, the nine 7-day sums ending today, oldest first, from rows of (day, m1, m2…)."""
    out = [[0.0] * WEEKS for _ in range(cols)]
    for r in rows:
        try:
            d = dt.date.fromisoformat(str(r[0])[:10])
        except ValueError:
            continue
        back = (today - d).days
        if back < 0 or back >= 7 * WEEKS:
            continue
        w = WEEKS - 1 - back // 7
        for k in range(cols):
            v = r[k + 1]
            out[k][w] += float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0
    return out


def _range(today: dt.date, weeks_back: int, weeks: int = 1) -> dict[str, str]:
    """[from, to) of `weeks` 7-day spans, the last ending `weeks_back` spans before the one ending today."""
    hi = today + dt.timedelta(days=1 - 7 * weeks_back)
    return {"from": (hi - dt.timedelta(days=7 * weeks)).isoformat(), "to": hi.isoformat()}


def _movement(series: list[float]) -> dict[str, Any]:
    """How far the last 7 days are from the eight weeks before: the change on the week before, a robust z against
    the eight, and whether it is the most or fewest in nine weeks."""
    now, before, usual = series[-1], series[-2], series[:-1]
    med = _median(usual)
    mad = _median([abs(x - med) for x in usual]) * 1.4826
    scale = mad or max(1.0, med * 0.1)
    z = (now - med) / scale
    return {"now": now, "before": before, "usual": med, "z": z,
            "pct": round(100 * (now - before) / before, 1) if before else None,
            "most": now > max(usual), "fewest": now < min(usual)}


def _said_moves(head: str, m: dict[str, Any], fewer: str = "fewer") -> str:
    """"312 new orders in the last 7 days: 18% more than the 7 days before (264), the most in nine weeks."."""
    if m["pct"] is None:
        way = "none in the 7 days before"
    elif m["pct"] == 0:
        way = "the same as the 7 days before"
    else:
        way = f"{abs(m['pct']):.0f}% {'more' if m['pct'] > 0 else fewer} than the 7 days before ({_fig(m['before'])})"
    tail = (", the most in nine weeks" if m["most"] else ", the fewest in nine weeks" if m["fewest"] and fewer == "fewer"
            else ", the least in nine weeks" if m["fewest"] else
            f"; a usual week has about {_fig(m['usual'])}" if abs(m["z"]) >= 2 else "")
    return f"{head}: {way}{tail}."


def _query(r: RecordType, when: Field, measures: list[dict[str, Any]], dims: list[dict[str, Any]] | None = None,
           compare: bool = True) -> dict[str, Any]:
    """The report that shows an insight: the last 7 days, set beside the 7 before."""
    q: dict[str, Any] = {"from": {"record": r.key}, "measures": measures, "period": {"field": when.name, "window": "last_7_days"}}
    if dims:
        q["dimensions"] = dims
    if compare:
        q["compare"] = "previous_period"
    return q


def record_insights(org_id: Any, cat: Catalogue, r: RecordType, *, allowed: Any = None,
                    today: dt.date) -> list[dict[str, Any]]:
    """What moved in one kind of record."""
    from services.data_studio import analysis as AN

    when = when_field(r)
    if when is None:
        return []
    noun = r.label.lower() + (" records" if not r.label.lower().endswith("s") else "")
    amounts = [f for f in r.fields if f.kind == "money" and not f.sensitive and not f.virtual][:MAX_AMOUNTS]
    measures = [{"key": "n", "aggregation": "count"}] + [{"key": f"s{i}", "aggregation": "sum", "field": f.name}
                                                         for i, f in enumerate(amounts)]
    daily = {"from": {"record": r.key}, "measures": measures, "dimensions": [{"field": when.name, "bucket": "day"}],
             "period": {"field": when.name, "range": _range(today, 0, WEEKS)}, "limit": 7 * WEEKS + 5}
    got = Q.run(org_id, cat, daily, allowed=allowed)
    series = _weeks(got["rows"], today, len(measures))
    out: list[dict[str, Any]] = []
    base = {"record": r.key, "name": r.label, "app": r.app_name, "when": when.label}
    count = series[0]
    if sum(count) == 0:
        return []
    m = _movement(count)
    busy = max(m["now"], m["before"], m["usual"]) >= MIN_WEEKLY
    if busy and (abs(m["z"]) >= 2 or m["most"] or m["fewest"]) and (m["pct"] is None or abs(m["pct"]) >= 10):
        item = {**base, "kind": "count", "up": m["now"] >= m["usual"], "score": min(abs(m["z"]), 12) + (1 if m["most"] or m["fewest"] else 0),
                "said": _said_moves(f"{_fig(m['now'])} new {noun if m['now'] != 1 else r.label.lower() + ' record'} in the last 7 days", m),
                "numbers": m, "series": count, "query": _query(r, when, [measures[0]])}
        try:
            why = AN.explain(org_id, cat, item["query"], allowed=allowed, today=today)
            if why.get("splits") and why["splits"][0].get("share", 0) >= 0.5:
                item["why"] = why.get("said")
        except Q.QueryProblem:
            pass
        out.append(item)
    for i, f in enumerate(amounts, start=1):
        s = _movement(series[i])
        if max(s["now"], s["before"]) <= 0 or not busy:
            continue
        if out and out[0]["kind"] == "count" and s["pct"] is not None and m["pct"] is not None and abs(s["pct"] - m["pct"]) < 5:
            continue                   # it moved with the count: the count already says it
        if (abs(s["z"]) >= 2.5 or s["most"] or s["fewest"]) and s["pct"] is not None and abs(s["pct"]) >= 15:
            out.append({**base, "kind": "amount", "field": f.name, "up": s["now"] >= s["usual"],
                        "score": min(abs(s["z"]), 12) * 0.9 + (1 if s["most"] or s["fewest"] else 0),
                        "said": _said_moves(f"{f.label} on {noun} came to {_fig(s['now'])} in the last 7 days", s, "less"),
                        "numbers": s, "series": series[i], "query": _query(r, when, [measures[i]])})
    if busy:
        out += _mix(org_id, cat, r, when, allowed=allowed, today=today, base=base, noun=noun)
    return out


def _mix(org_id: Any, cat: Catalogue, r: RecordType, when: Field, *, allowed: Any, today: dt.date,
         base: dict[str, Any], noun: str) -> list[dict[str, Any]]:
    """A choice whose share moved: this week's mix against the eight weeks before."""
    out = []
    choices = [f for f in r.fields if f.kind in ("choice", "flag") and not f.sensitive and not f.virtual][:MAX_CHOICES]
    for f in choices:
        def counts(rng: dict[str, str]) -> dict[str, float]:
            q = {"from": {"record": r.key}, "measures": [{"key": "n", "aggregation": "count"}],
                 "dimensions": [{"field": f.name}], "period": {"field": when.name, "range": rng}}
            return {str(row[0]): float(row[1] or 0) for row in Q.run(org_id, cat, q, allowed=allowed)["rows"]}
        now, before = counts(_range(today, 0)), counts(_range(today, 1, WEEKS - 1))
        n_now, n_before = sum(now.values()), sum(before.values())
        if n_now < 10 or n_before < 20:
            continue
        best = None
        for v in set(now) | set(before):
            if v in ("None", "(none)", ""):
                continue
            p_now, p_before = now.get(v, 0) / n_now, before.get(v, 0) / n_before
            sd = math.sqrt(max(p_before * (1 - p_before), 0.25 / n_before) / n_now)
            z = (p_now - p_before) / sd
            # a value that rose says it better than its mirror that fell ("Phone was 69%", not "Web was 31%")
            if abs(z) >= 2.5 and abs(p_now - p_before) >= 0.05 and (best is None or (z > 0, abs(z)) > (best[3] > 0, abs(best[3]))):
                best = (v, p_now, p_before, z)
        if best:
            v, p_now, p_before, z = best
            shown = ("yes" if v.lower() in ("true", "1") else "no" if v.lower() in ("false", "0") else v)
            what = f"{f.label} {shown}" if f.kind == "flag" else shown
            out.append({**base, "kind": "mix", "field": f.name, "value": v, "up": p_now > p_before,
                        "score": min(abs(z), 12) * 0.8,
                        "said": f"{what} was {round(p_now * 100)}% of {noun} in the last 7 days, against "
                                f"{round(p_before * 100)}% in the eight weeks before.",
                        "numbers": {"now": p_now, "before": p_before, "z": z, "count": now.get(v, 0)},
                        "query": _query(r, when, [{"key": "n", "aggregation": "count"}], [{"field": f.name}])})
    return out


def _changes(org_id: Any, cat: Catalogue, r: RecordType, *, allowed: Any, today: dt.date) -> dict[str, Any] | None:
    """Added, removed and changed since the copy kept a week ago, when there is one."""
    from services.data_studio import history as H

    if r.live or r.union:
        return None
    since = (today - dt.timedelta(days=7)).isoformat()
    day, first = store.history_day(org_id, r.app, r.table, since)
    if day is None:
        return None
    try:
        got = H.changes(org_id, cat, r.key, since=since, allowed=allowed)
    except (H.HistoryProblem, Q.QueryProblem):
        return None
    moved = got.get("added", 0) + got.get("removed", 0) + got.get("changed", 0)
    if not got.get("removed") and not got.get("changed"):
        return None                    # only new ones: the count of new records says it
    return {"record": r.key, "name": r.label, "app": r.app_name, "kind": "changes", "up": True,
            "score": min(4.0, 1 + math.log10(moved)), "said": got["words"], "since": since,
            "numbers": {k: got.get(k, 0) for k in ("added", "removed", "changed")}}


def week(org_id: Any, cat: Catalogue, *, allowed: Any = None, today: dt.date | None = None) -> dict[str, Any]:
    """Every kind of record the person may read, what moved in each, the most surprising first."""
    today = today or dt.date.today()
    found: list[dict[str, Any]] = []
    quiet, looked, problems = [], 0, []
    for r in cat.records():
        if r.live or not (r.union or store.has_table(org_id, r.app, r.table)):
            continue
        looked += 1
        try:
            mine = record_insights(org_id, cat, r, allowed=allowed, today=today)
        except Q.QueryProblem as exc:
            log.info("[studio] insights skipped %s: %s", r.key, exc)
            problems.append(r.label)
            continue
        ch = _changes(org_id, cat, r, allowed=allowed, today=today)
        if ch:
            mine.append(ch)
        if mine:
            found += mine
        elif when_field(r) is not None:
            quiet.append(r.label)
    found.sort(key=lambda x: -x["score"])
    start = today - dt.timedelta(days=6)
    return {"from": start.isoformat(), "to": today.isoformat(),
            "said": f"The 7 days from {start:%d %b} to {today:%d %b %Y}, against the weeks before.",
            "insights": found[:MAX_INSIGHTS], "looked": looked, "quiet": quiet, "not_read": problems}
