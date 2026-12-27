"""What an answer over time says beyond its points (plan 2026-12-22-data-studio-beyond.md part D): the trend, a
forecast of the next periods with a band, and points far from the usual. All worked out by code from the rows the
person may see, never by a model, and said in words the rows can back.

- Trend: least squares over the periods, with how well it fits (r²). Said only when it explains something.
- Forecast: Holt's linear smoothing (a level and a trend), its two weights picked by the smallest one-step error; the
  band is ±1.96 of that error, widening with each step ahead. Needs six periods. With two whole seasons (two years
  by month, eight quarters, two weeks by day) Holt-Winters is tried too — a level, a trend and the season's pattern —
  and used when its one-step error is at least a tenth smaller, and said (plan 2026-12-27 part 4).
- Unusual: a point far from the median of its neighbours, by the robust z-score (median absolute deviation), over
  3.5. Needs six periods.
- A period that hasn't finished (this month so far) is left out of all three, and said, so a half month never reads
  as a fall.
- Missing periods are nought for counts and sums (nothing happened), and left out for averages and the like.
"""
from __future__ import annotations

import datetime as dt
import math
from typing import Any

FORECAST_MAX = 12
MIN_FORECAST = 6
MIN_UNUSUAL = 6
UNUSUAL_Z = 3.5


def trend(ys: list[float]) -> dict[str, float] | None:
    """Slope and intercept of the least-squares line through (0, y0), (1, y1)…, and r²."""
    n = len(ys)
    if n < 3:
        return None
    mx, my = (n - 1) / 2, sum(ys) / n
    sxx = sum((i - mx) ** 2 for i in range(n))
    sxy = sum((i - mx) * (y - my) for i, y in enumerate(ys))
    slope = sxy / sxx
    icpt = my - slope * mx
    sst = sum((y - my) ** 2 for y in ys)
    sse = sum((y - (icpt + slope * i)) ** 2 for i, y in enumerate(ys))
    return {"slope": slope, "intercept": icpt, "r2": 1 - sse / sst if sst else 0.0}


def _holt(ys: list[float], a: float, b: float) -> tuple[float, float, float]:
    """Level, trend and the one-step squared error of Holt's smoothing with weights a, b."""
    level, slope = ys[0], ys[1] - ys[0]
    sse = 0.0
    for y in ys[1:]:
        guess = level + slope
        sse += (y - guess) ** 2
        last = level
        level = a * y + (1 - a) * (level + slope)
        slope = b * (level - last) + (1 - b) * slope
    return level, slope, sse


#: How many periods make a season, by bucket: a week of days, a year of months or quarters.
SEASONS = {"day": 7, "month": 12, "quarter": 4}


def _winters(ys: list[float], m: int, a: float, b: float, g: float) -> tuple[float, float, list[float], float, int]:
    """Level, trend, the season's offsets, the squared one-step error and how many steps it was over, of additive
    Holt-Winters with season length m."""
    first, second = ys[:m], ys[m:2 * m]
    level = sum(first) / m
    slope = (sum(second) / m - level) / m
    season = [y - level for y in first]
    sse, n = 0.0, 0
    for t in range(m, len(ys)):
        y, s_old = ys[t], season[t - m]
        guess = level + slope + s_old
        sse += (y - guess) ** 2
        n += 1
        last = level
        level = a * (y - s_old) + (1 - a) * (level + slope)
        slope = b * (level - last) + (1 - b) * slope
        season.append(g * (y - level) + (1 - g) * s_old)
    return level, slope, season, sse, n


def _seasonal(ys: list[float], m: int) -> tuple[float, float, list[float], float] | None:
    """The best Holt-Winters fit and its one-step error, or None with fewer than two whole seasons."""
    if m < 2 or len(ys) < 2 * m + 1:
        return None
    grid, gg = [i / 10 for i in range(1, 10)], (0.1, 0.3, 0.5, 0.7, 0.9)
    best = min(((a, b, g) for a in grid for b in (0.1, 0.3, 0.5) for g in gg), key=lambda w: _winters(ys, m, *w)[3])
    level, slope, season, sse, n = _winters(ys, m, *best)
    return level, slope, season, math.sqrt(sse / max(1, n))


def forecast(ys: list[float], steps: int, *, floor: float | None = 0.0, season: int | None = None) -> list[dict[str, float]]:
    """The next `steps` values with a band; empty when there are too few periods to say. With `season` (periods in a
    season), the season's pattern is used when it forecasts the past better; each value then says `seasonal`."""
    if len(ys) < MIN_FORECAST or steps < 1:
        return []
    grid = [i / 10 for i in range(1, 10)]
    a, b = min(((a, b) for a in grid for b in grid), key=lambda w: _holt(ys, *w)[2])
    level, slope, sse = _holt(ys, a, b)
    err = math.sqrt(sse / max(1, len(ys) - 1))
    hw = _seasonal(ys, season) if season else None
    if hw is not None:
        # Holt's error over the same steps Holt-Winters was judged on, so the two are compared fairly
        lv, sl = ys[0], ys[1] - ys[0]
        late, k = 0.0, 0
        for t, y in enumerate(ys[1:], start=1):
            if t >= season:
                late += (y - (lv + sl)) ** 2
                k += 1
            prev = lv
            lv = a * y + (1 - a) * (lv + sl)
            sl = b * (lv - prev) + (1 - b) * sl
        if hw[3] < 0.9 * math.sqrt(late / max(1, k)):
            h_level, h_slope, offsets, h_err = hw
            out = []
            for h in range(1, min(steps, FORECAST_MAX) + 1):
                v = h_level + h * h_slope + offsets[len(offsets) - season + (h - 1) % season]
                band = 1.96 * h_err * math.sqrt(h)
                lo, hi = v - band, v + band
                if floor is not None:
                    v, lo, hi = max(floor, v), max(floor, lo), max(floor, hi)
                out.append({"value": v, "lo": lo, "hi": hi, "seasonal": True})
            return out
    out = []
    for h in range(1, min(steps, FORECAST_MAX) + 1):
        v = level + h * slope
        band = 1.96 * err * math.sqrt(h)
        lo, hi = v - band, v + band
        if floor is not None:
            v, lo, hi = max(floor, v), max(floor, lo), max(floor, hi)
        out.append({"value": v, "lo": lo, "hi": hi})
    return out


def _median(xs: list[float]) -> float:
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def unusual(ys: list[float], window: int = 3) -> list[dict[str, float]]:
    """Points far from the median of their neighbours (up to `window` each side, never themselves)."""
    n = len(ys)
    if n < MIN_UNUSUAL:
        return []
    usual = [_median([ys[j] for j in range(max(0, i - window), min(n, i + window + 1)) if j != i]) for i in range(n)]
    gaps = [ys[i] - usual[i] for i in range(n)]
    mad = _median([abs(g - _median(gaps)) for g in gaps])
    scale = 1.4826 * mad
    if scale == 0:
        # most points sit right on their neighbours: one that doesn't is unusual if it is far in plain terms
        spread = (max(ys) - min(ys)) or 1.0
        return [{"i": i, "usual": usual[i], "z": float("inf")} for i in range(n) if abs(gaps[i]) > 0.5 * spread]
    return [{"i": i, "usual": usual[i], "z": gaps[i] / scale} for i in range(n) if abs(gaps[i]) / scale > UNUSUAL_Z]


# ── over the engine's answers ──────────────────────────────────────────────

_FILL = ("count", "sum", "distinct")


def _next(bucket: str, at: str) -> str | None:
    from services.data_studio import query as Q
    rng = Q.bucket_range(bucket, at)
    if rng is None:
        return None
    nxt = rng[1]
    return {"year": f"{nxt.year}", "quarter": f"{nxt.year}-Q{(nxt.month - 1) // 3 + 1}",
            "month": nxt.strftime("%Y-%m")}.get(bucket, nxt.isoformat())


def _series(bucket: str, rows: list[list[Any]], di: int, mi: int, fill: bool) -> list[tuple[str, float | None]]:
    """The periods in order, a missing one filled with nought when nothing happening is nought."""
    have = {str(r[di]): r[mi] for r in rows if r[di] is not None}
    if not have:
        return []
    keys = sorted(have)
    if not fill:
        return [(k, have[k]) for k in keys]
    out, at, n = [], keys[0], 0
    while at is not None and at <= keys[-1] and n < 2000:
        out.append((at, have.get(at, 0)))
        at, n = _next(bucket, at), n + 1
    return out


def _fig(v: float, kind: str) -> str:
    if kind == "percent":
        return f"{v:,.1f}%"
    return f"{v:,.0f}" if abs(v) >= 100 or float(v).is_integer() else f"{v:,.2f}"


def analyse(q: dict[str, Any], cols: list[dict[str, Any]], rows: list[list[Any]], *, today: dt.date | None = None,
            steps: int = 0) -> dict[str, Any] | None:
    """Trend, forecast (when `steps`) and unusual points of an answer with one date grouping and one value; None
    for any other shape."""
    from services.data_studio import query as Q
    dims = [(i, c) for i, c in enumerate(cols) if c.get("role") == "dimension"]
    meas = [(i, c) for i, c in enumerate(cols) if c.get("role") == "measure"]
    if len(dims) != 1 or len(meas) != 1 or not dims[0][1].get("bucket"):
        return None
    (di, d), (mi, m) = dims[0], meas[0]
    bucket = d["bucket"]
    agg = next((x.get("aggregation") for x in q.get("measures") or [] if x.get("key") == m["key"]), "")
    series = _series(bucket, rows, di, mi, fill=agg in _FILL and not (q.get("measures") or [{}])[0].get("as"))
    today = today or dt.date.today()
    notes: list[str] = []
    if series:
        rng = Q.bucket_range(bucket, series[-1][0])
        if rng and rng[1] > today:
            notes.append(f"{series[-1][0]} hasn't finished, so it is left out of the trend and the forecast.")
            series = series[:-1]
    pts = [(k, float(v)) for k, v in series if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if len(pts) < 3:
        return None
    ys = [v for _, v in pts]
    kind = m.get("kind") or "number"
    out: dict[str, Any] = {"periods": [k for k, _ in pts], "notes": notes, "said": []}
    t = trend(ys)
    if t:
        out["trend"] = {"start": t["intercept"], "end": t["intercept"] + t["slope"] * (len(ys) - 1),
                        "slope": t["slope"], "r2": round(t["r2"], 3)}
        if t["r2"] >= 0.3 and abs(t["slope"]) > 0:
            way = "rising" if t["slope"] > 0 else "falling"
            out["said"].append(f"{m['label']} is {way} by about {_fig(abs(t['slope']), kind)} a {bucket}.")
        elif (q.get("analyse") or {}).get("trend"):
            # said only when someone asked for the trend: on every tile it would be noise
            out["said"].append(f"{m['label']} has no steady rise or fall.")
    odd = unusual(ys)
    out["unusual"] = [{"at": pts[u["i"]][0], "value": ys[u["i"]], "usual": u["usual"],
                       "high": ys[u["i"]] > u["usual"]} for u in odd]
    for u in out["unusual"][:3]:
        out["said"].append(f"{u['at']} was unusually {'high' if u['high'] else 'low'}: "
                           f"{_fig(u['value'], kind)} against a usual {_fig(u['usual'], kind)}.")
    if steps:
        fc = forecast(ys, steps, floor=0.0 if min(ys) >= 0 else None, season=SEASONS.get(bucket))
        at, ahead = pts[-1][0], []
        for f in fc:
            at = _next(bucket, at) if at else None
            if at is None:
                break
            ahead.append({"at": at, **f})
        out["forecast"] = ahead
        if ahead:
            out["said"].append(f"The forecast for {ahead[-1]['at']} is about {_fig(ahead[-1]['value'], kind)} "
                               f"(likely between {_fig(ahead[-1]['lo'], kind)} and {_fig(ahead[-1]['hi'], kind)}).")
            if ahead[0].get("seasonal"):
                out["seasonal"] = {"day": "week", "month": "year", "quarter": "year"}[bucket]
                out["said"].append(f"It follows the pattern of each {out['seasonal']}, which forecasts the past better "
                                   "than the trend alone.")
        elif len(ys) < MIN_FORECAST:
            out["notes"].append(f"A forecast needs {MIN_FORECAST} finished periods; this has {len(ys)}.")
    return out


# ── why did it change? ─────────────────────────────────────────────────────

#: Fields an explanation splits a change by: the ones that name a kind of thing, never amounts, dates or free words.
_SPLIT_KINDS = ("choice", "link", "flag")
MAX_SPLITS = 8


def explain(org_id: Any, cat: Any, q: dict[str, Any], *, allowed: Any = None, today: dt.date | None = None) -> dict[str, Any]:
    """Why a number moved against an earlier period: the change, and the few groups that made most of it, for each
    field that splits the record into kinds of thing. Every figure is the viewer's own rows; a QueryProblem says
    what the report needs first."""
    from services.data_studio import query as Q
    checked = Q.check(cat, q)
    cq, r = checked.q, checked.record
    p = cq.get("period")
    if not p or (p.get("window") in (None, "all") and not p.get("range")):
        raise Q.QueryProblem("To say why a number changed, give it a period (for example this month), so there is an earlier one to set it beside.")
    if cq.get("columns") or not cq["measures"]:
        raise Q.QueryProblem("Only a number that adds things up can be split into what changed it.")
    m = cq["measures"][0]
    if m["aggregation"] not in ("count", "sum") or m.get("as"):
        raise Q.QueryProblem("An average, a middle value, a rate or a share can't be split into the parts that moved it; "
                             "a count or a total can.")
    mode = cq["compare"] if isinstance(cq.get("compare"), str) else "previous_period"
    lo, hi, against = Q.comparison_period(p, mode, Q.as_of(cq) or today)
    base = {"from": cq["from"], "measures": [m] if not m.get("term") else [{"key": m["key"], "term": m["term"]}],
            "where": cq["where"], "period": p, **({"calcs": cq["calcs"]} if cq.get("calcs") else {}),
            **({"as_at": cq["as_at"]} if cq.get("as_at") else {})}
    before_p = {"field": p["field"], "window": None, "range": {"from": lo.isoformat(), "to": hi.isoformat()}}

    kinds: list[str] = []

    def total(period: dict[str, Any], dims: list[dict[str, Any]] | None = None) -> dict[Any, float]:
        out = Q.run(org_id, cat, {**base, "period": period, "dimensions": dims or [], "limit": Q.MAX_LIMIT}, allowed=allowed)
        di = next((i for i, c in enumerate(out["columns"]) if c["role"] == "dimension"), None)
        mi = next(i for i, c in enumerate(out["columns"]) if c["role"] == "measure")
        kinds.append(out["columns"][mi]["kind"])
        return {(row[di] if di is not None else None): float(row[mi] or 0) for row in out["rows"]}

    now, before = sum(total(p).values()), sum(total(before_p).values())
    change = now - before
    label = Q.measure_label(r, m, cq)
    kind = kinds[0] if kinds else "number"
    out: dict[str, Any] = {"label": label, "kind": kind, "now": now, "before": before, "change": change,
                           "pct": round(100 * change / before, 1) if before else None, "against": against, "splits": []}
    if change == 0:
        out["said"] = f"{label} didn't change against {against}: {_fig(now, kind)} both times."
        return out
    fields = [f for f in r.fields if f.kind in _SPLIT_KINDS and not f.sensitive and f.name != "id"][:MAX_SPLITS]
    for f in fields:
        dims = [{"field": f.name}]
        a, b = total(p, dims), total(before_p, dims)
        groups = []
        for g in set(a) | set(b):
            d = a.get(g, 0.0) - b.get(g, 0.0)
            if d:
                groups.append({"group": g if g not in (None, "") else "(none)", "now": a.get(g, 0.0), "before": b.get(g, 0.0), "change": d})
        groups.sort(key=lambda x: -abs(x["change"]))
        same_way = [x for x in groups if (x["change"] > 0) == (change > 0)]
        top = same_way[:2]
        share = sum(x["change"] for x in top) / change if top else 0.0
        out["splits"].append({"label": f.label, "groups": groups[:6], "share": round(min(share, 9.99), 3),
                              "top": [x["group"] for x in top]})
    out["splits"].sort(key=lambda s: -s["share"])
    way = "rise" if change > 0 else "fall"
    head = (f"{label} {'rose' if change > 0 else 'fell'} by {_fig(abs(change), kind)}, from {_fig(before, kind)} to "
            f"{_fig(now, kind)}, against {against}.")
    best = next((s for s in out["splits"] if s["share"] >= 0.5 and s["top"]), None)
    if best:
        gs = [x for x in best["groups"] if x["group"] in best["top"]]
        parts = " and ".join(f"{x['group']} ({'+' if x['change'] > 0 else '−'}{_fig(abs(x['change']), kind)})" for x in gs)
        out["said"] = f"{head} Most of the {way} came from {best['label']} {parts}."
    else:
        out["said"] = f"{head} No one group made most of it; the change is spread across them."
    return out
