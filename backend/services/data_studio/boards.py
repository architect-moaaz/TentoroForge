"""A board: reports on one page under one filter bar (spec §3.5).

Each report tile runs its report object with the board's filters laid over it
and the viewer's rows (or the owner's, when the board shows everyone the same
numbers). A filter names a field by the words people see ("Status"), so one
filter applies to every tile whose record type has a field called that; a
tile that has none is shown as it is and says so.
"""
from __future__ import annotations

import copy
from typing import Any

from services.data_studio import query as Q
from services.data_studio.catalogue import Catalogue, RecordType


def _date_field(r: RecordType, q: dict[str, Any]) -> str | None:
    if q.get("period") and q["period"].get("field"):
        return q["period"]["field"]
    for kind in ("date", "time"):
        f = next((x for x in r.fields if x.kind == kind and not x.sensitive), None)
        if f:
            return f.name
    return None


#: How a board's filter compares (plan 2026-12-22-data-studio-beyond.md part C).
FILTER_OPS = ("is", "in", "between", "gte", "lte", "contains")


def filter_kind(f: Any) -> str | None:
    """What sort of filter a field takes: a pick from its choices, yes/no, a range of numbers or dates, or a search."""
    k = getattr(f, "kind", "")
    if k == "choice":
        return "choice"
    if k == "flag":
        return "flag"
    if k in ("money", "number"):
        return "number"
    if k in ("date", "time"):
        return "date"
    if k in ("text", "link"):
        return "text"
    return None


def _range_value(kind: str, v: Any) -> Any:
    """A range end as the engine takes it, or None when it is not one."""
    if v in (None, ""):
        return None
    if kind == "number":
        try:
            x = float(v)
        except (TypeError, ValueError):
            return None
        return x if x == x and abs(x) != float("inf") else None
    s = str(v)[:10]
    try:
        import datetime as dt
        dt.date.fromisoformat(s)
    except ValueError:
        return None
    return s


def _filter_conditions(field: Any, op: str, value: Any) -> list[dict[str, Any]] | None:
    """The conditions one filter stands for, or None when it doesn't fit the field (said as not filtered)."""
    kind = filter_kind(field)
    if op in ("is", "in"):
        return [{"field": field.name, "op": "in" if isinstance(value, list) else "is", "value": value}]
    if op == "contains":
        if kind not in ("text", "choice") or not isinstance(value, str) or not value.strip():
            return None
        return [{"field": field.name, "op": "contains", "value": value.strip()[:100]}]
    if kind not in ("number", "date"):
        return None
    if op == "between":
        if not isinstance(value, list) or len(value) != 2:
            return None
        lo, hi = _range_value(kind, value[0]), _range_value(kind, value[1])
    else:
        lo, hi = (_range_value(kind, value), None) if op == "gte" else (None, _range_value(kind, value))
    out = ([{"field": field.name, "op": "gte", "value": lo}] if lo is not None else []) + \
          ([{"field": field.name, "op": "lte", "value": hi}] if hi is not None else [])
    return out or None


def _plain(v: Any) -> bool:
    """A text, number, yes/no, nothing, or a short list of those — never an object."""
    one = (str, int, float, bool, type(None))
    return isinstance(v, one) or (isinstance(v, list) and len(v) <= 200 and all(isinstance(x, one) for x in v))


def with_filters(cat: Catalogue, q: dict[str, Any], filters: list[dict[str, Any]], period: str | None,
                 cut: list[dict[str, Any]] | None = None) -> tuple[dict[str, Any], list[str]]:
    """The tile's object with the board's filters (and a link's cut) laid over it,
    and the filters it could not take."""
    q = copy.deepcopy(q)
    r = cat.record(((q.get("from") or {}).get("record")) or "")
    skipped: list[str] = []
    if r is None:
        return q, skipped
    where = list(q.get("where") or [])
    for f in filters or []:
        # Filters can come from a stranger on an editable link: anything that is not a label and a plain value is
        # not a filter, and is passed over rather than trusted or thrown on.
        if not isinstance(f, dict) or not isinstance(f.get("label"), str) or not _plain(f.get("value")):
            continue
        if f.get("value") in (None, "", []):
            continue
        op = f.get("op") or ("in" if isinstance(f["value"], list) else "is")
        if op not in FILTER_OPS:
            continue
        field = next((x for x in r.fields if x.label.lower() == f["label"].lower() and not x.sensitive), None)
        conds = _filter_conditions(field, op, f["value"]) if field is not None else None
        if conds is None:
            skipped.append(f["label"][:80])
            continue
        if op in ("is", "in"):
            # picking a value stands in for the tile's own pick on that field; a range or a search narrows it further
            where = [w for w in where if w.get("field") != field.name]
        where.extend(conds)
    for c in cut or []:
        field = next((x for x in r.fields if x.label.lower() == str(c.get("label", "")).lower()
                      or x.name == c.get("field")), None)
        if field is None:
            # A cut the tile cannot apply hides the tile's rows: a link never shows more than it was cut to.
            where.append({"field": r.fields[0].name if r.fields else "id", "op": "empty"})
            where.append({"field": r.fields[0].name if r.fields else "id", "op": "not_empty"})
            continue
        where.append({"field": field.name, "op": c.get("op") or ("in" if isinstance(c.get("value"), list) else "is"),
                      "value": c.get("value")})
    q["where"] = where
    if period and period != "all":
        df = _date_field(r, q)
        if df:
            q["period"] = {"field": df, "window": period}
        else:
            skipped.append("period")
    return q, skipped


MAX_DRILLS = 6


def with_choices(cat: Catalogue, q: dict[str, Any], body: dict[str, Any], params: dict[str, Any] | None,
                 switches: dict[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
    """The tile's object with the board's what-if values and switches (plan 2026-12-23 part F) as the viewer set them:
    each what-if value, kept inside its range, is there for a formula to name; a switch puts the field it is set to
    in place of the tile's first value or first grouping, on every tile that reads that kind of record."""
    q = copy.deepcopy(q)
    said: list[str] = []
    chosen = {}
    for p in body.get("params") or []:
        v = (params or {}).get(p["id"], p.get("value"))
        try:
            v = float(v)
        except (TypeError, ValueError):
            v = float(p.get("value") or 0)
        if v != v:
            v = float(p.get("value") or 0)
        chosen[p["name"]] = max(float(p["min"]), min(float(p["max"]), v))
    if chosen:
        q["params"] = {**(q.get("params") or {}), **chosen}
    r = cat.record(((q.get("from") or {}).get("record")) or "")
    for s in body.get("switches") or []:
        if r is None or s.get("record") != r.key:
            continue
        opts = s.get("options") or []
        try:
            pick = int((switches or {}).get(s["id"], s.get("value") or 0))
        except (TypeError, ValueError):
            pick = 0
        opt = opts[pick] if 0 <= pick < len(opts) else (opts[0] if opts else None)
        if not opt:
            continue
        try:
            f = Q.lookup(r, q, opt["field"]) if opt.get("field") else None
        except Q.QueryProblem:
            f = None
        if opt.get("field") and f is None:
            said.append(f"“{s['name']}” is set to {opt['label']}, which this report cannot use")
            continue
        if s.get("slot") == "grouping" and q.get("dimensions"):
            q["dimensions"] = [{"field": opt["field"], "bucket": None}] + list(q["dimensions"][1:])
        elif s.get("slot") == "value" and q.get("measures"):
            first = q["measures"][0]
            agg = opt.get("aggregation") or ("count" if not opt.get("field") else
                                             "sum" if f is not None and f.kind in ("money", "number") else "distinct")
            q["measures"] = [{"key": first.get("key") or "m1", "aggregation": agg, "field": opt.get("field")}] + list(q["measures"][1:])
    return q, said


def drill_steps(drill: dict[str, Any]) -> list[dict[str, Any]]:
    """A drill's steps, in order: one (`at`, `to`), or several to drill again from a drill."""
    steps = drill.get("steps") if isinstance(drill.get("steps"), list) else [{"at": drill.get("at"), "to": drill.get("to")}]
    if not steps or len(steps) > MAX_DRILLS:
        raise Q.QueryProblem(f"A drill goes at most {MAX_DRILLS} levels deep.")
    return [s if isinstance(s, dict) else {} for s in steps]


def tile_query(tile: dict[str, Any], reports: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    if tile.get("query"):
        return tile["query"]
    rep = reports.get(str(tile.get("report_id") or ""))
    return (rep or {}).get("query")


def run(org_id: Any, cat: Catalogue, body: dict[str, Any], reports: dict[str, dict[str, Any]], *,
        allowed: Any = None, filters: list[dict[str, Any]] | None = None, period: str | None = None,
        cut: list[dict[str, Any]] | None = None, drill: dict[str, Any] | None = None,
        page: str | None = None, params: dict[str, Any] | None = None,
        switches: dict[str, Any] | None = None, most: int | None = None) -> dict[str, Any]:
    """Every tile's answer. `filters`/`period` override the board's own (the
    viewer's choices in the filter bar); `cut` is a link's fixed cut. `drill`
    ({"tile", "at", "to"}, or {"tile", "steps": [{"at", "to"}, ...]} to drill
    again from a drill) answers that one tile drilled, after the filters and the
    cut are laid over it, so a drill never shows more than the tile did.
    `page` answers only that page's tiles (a board with pages); None, all of them."""
    use_filters = filters if filters is not None else body.get("filters") or []
    use_period = period if period is not None else body.get("period")
    tiles = []
    pages = [p["id"] for p in body.get("pages") or [] if isinstance(p, dict)]
    on = page if page in pages else None
    for t in body.get("tiles") or []:
        if drill and t.get("id") != drill.get("tile"):
            continue
        if on and not drill and (t.get("page") or pages[0]) != on:
            continue
        place = {k: t[k] for k in ("page", "pos", "phone") if k in t}      # where it sits; never what it reads
        if t.get("kind") == "text":
            tiles.append({"id": t["id"], "kind": "text", "title": t.get("title"), "text": t.get("text"),
                          "w": t.get("w", 2), "h": t.get("h", 1), **place})
            continue
        q = tile_query(t, reports)
        out: dict[str, Any] = {"id": t["id"], "kind": "report", "title": t.get("title"), "w": t.get("w", 2),
                               "h": t.get("h", 1), "report_id": t.get("report_id"), **place}
        if not q:
            tiles.append({**out, "error": "This report was deleted or you cannot open it."})
            continue
        q2, skipped = with_filters(cat, q, use_filters, use_period, cut)
        q2, unswitched = with_choices(cat, q2, body, params, switches)
        try:
            if drill:
                said = []
                for step in drill_steps(drill):
                    d = Q.drill(cat, q2, step.get("at"), str(step.get("to") or ""), step.get("by"))
                    q2 = d["query"]
                    said.append(d["said"])
                out["drilled"] = "; then ".join(said)
            res = Q.run(org_id, cat, q2, allowed=allowed, most=most)
            if res.get("cut"):
                out["cut"] = True
            out.update({"columns": res["columns"], "rows": res["rows"], "chart": res["chart"], "how": res["how"],
                        "fits": res["fits"],
                        **({"map": res["map"]} if res.get("map") else {}),
                        **({"matrix": res["matrix"]} if res.get("matrix") else {}),
                        **({"visual": res["visual"]} if res.get("visual") else {}),
                        **({"drill": res["drill"]} if res.get("drill") else {}),
                        "title": t.get("title") or res["columns"][-1]["label"] if res["columns"] else t.get("title")})
            if res["query"].get("rules"):
                out["rules"] = res["query"]["rules"]
            if res.get("analysis"):
                out["analysis"] = res["analysis"]
                out["analyse"] = res["query"].get("analyse")
            notes = ([res["note"]] if res.get("note") else []) + \
                (["Not filtered by " + ", ".join(skipped) + " — this report has no such field."] if skipped else []) + \
                ([s + "." for s in unswitched])
            if notes:
                out["note"] = " ".join(notes)
        except Q.QueryProblem as exc:
            if drill:
                raise                   # a drill that can't be made is said to the person who clicked, not drawn as a tile
            out["error"] = str(exc)
        tiles.append(out)
    if drill and not tiles:
        raise Q.QueryProblem("That tile is not on this board.")
    return {"tiles": tiles, "filters": use_filters, "period": use_period, **({"page": on} if on else {}),
            **({"params": {p["id"]: with_choices(cat, {}, {"params": [p]}, params, None)[0]["params"][p["name"]]
                           for p in body.get("params") or []}} if body.get("params") else {}),
            **({"switches": {s["id"]: _pick(s, switches) for s in body.get("switches") or []}} if body.get("switches") else {})}


def _pick(s: dict[str, Any], switches: dict[str, Any] | None) -> int:
    try:
        n = int((switches or {}).get(s["id"], s.get("value") or 0))
    except (TypeError, ValueError):
        n = 0
    return n if 0 <= n < len(s.get("options") or []) else 0


def filter_options(cat: Catalogue, body: dict[str, Any], reports: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The fields a board's filter bar can offer, by the label people see: each with the kind of filter it takes
    (choice, flag, number, date, text), its choices, and how many tiles it reaches. Choice fields and yes/no are
    shown at once (`shown`); the rest a viewer adds from "More filters". A label two record types use differently
    (a date in one, words in the other) is offered as the kind most tiles have."""
    seen: dict[str, dict[str, Any]] = {}
    for t in body.get("tiles") or []:
        q = tile_query(t, reports) if t.get("kind") != "text" else None
        r = cat.record(((q or {}).get("from") or {}).get("record") or "") if q else None
        if r is None:
            continue
        for f in r.fields:
            kind = filter_kind(f)
            if f.sensitive or kind is None or f.name == "id" or (kind == "choice" and not f.choices):
                continue
            o = seen.setdefault(f.label, {"label": f.label, "kinds": {}, "choices": set(), "tiles": set()})
            o["kinds"][kind] = o["kinds"].get(kind, 0) + 1
            o["choices"].update(f.choices or ())
            o["tiles"].add(t.get("id"))
    out = []
    for label, o in sorted(seen.items()):
        kind = max(o["kinds"].items(), key=lambda kv: kv[1])[0]
        out.append({"label": label, "kind": kind, "choices": sorted(o["choices"]) if kind == "choice" else [],
                    "shown": kind in ("choice", "flag"), "tiles": len(o["tiles"])})
    return out
