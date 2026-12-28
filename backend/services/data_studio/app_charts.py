"""The apps' own charts, run from Data Studio (plan 2026-12-22-data-studio-bi.md, part 2).

A chart inside an app is a Blueprint `widgets` row over a `query` source; the app runs it itself, under its own rules,
with no Studio in the way. Data Studio:

- **lists** every live chart across the organisation's apps, drawn from the Studio copy, with where it is live;
- **converts** a chart to a Studio report object and back, so the Studio builder edits it; anything the app cannot
  run is refused in words (another app's records, calculations, a comparison, a rate, a number's own conditions
  beside other numbers);
- **writes** through the React editor's own widget service (`react_editor.widgets`), so the checks, the stable key
  and the regenerated SDK are exactly the editor's;
- **places** a report on an app page: the widget, then the page's `load.ts`/`view.tsx` with the editor's ops.

An agreed Term used by a chart is written into it as its conditions — the app runs without Studio — with
`studio: {query, terms: [{name, version}]}` beside it (the Studio report it was written from), so a later change to the
Term shows as "uses an older …" and is brought in only when someone presses Update: it changes what the app's users see.
"""
from __future__ import annotations

from typing import Any

from services.data_studio import query as Q

#: Studio's ways of adding up → the app's (`QueryAggregation`).
AGG_TO_APP = {"count": "count", "distinct": "count_distinct", "sum": "sum", "avg": "avg", "median": "median",
              "min": "min", "max": "max"}
AGG_FROM_APP = {v: k for k, v in AGG_TO_APP.items()}
#: Studio's windows the app runs under the same name; the app's own older names, read as Studio's.
APP_WINDOWS = ("today", "yesterday", "this_week", "last_week", "this_month", "last_month", "last_7_days",
               "last_30_days", "last_90_days", "this_quarter", "this_year", "last_year")
WINDOW_FROM_APP = {"week": "this_week", "month": "this_month", "year": "this_year"}
#: Conditions the app's `where` takes (the same words as Studio's).
APP_OPS = Q.OPS
#: Studio's chart choices → the app's marks; the app's marks → Studio's.
SHOW_TO_MARK = {"bar": "bar", "line": "line", "donut": "donut", "auto": "bar", "table": "bar", "area": "area",
                "stacked": "bar", "combo": "bar", "waterfall": "bar", "funnel": "funnel", "treemap": "treemap",
                "heatmap": "heatmap", "scatter": "scatter",
                # the nearest mark the app draws for Studio's other ways
                "sunburst": "treemap", "breakdown": "bar", "tree": "bar", "sankey": "bar", "graph": "bar",
                "calendar": "line", "regions": "bar", "wordcloud": "bar", "bullet": "bar", "boxplot": "bar"}
MARK_TO_SHOW = {"bar": "bar", "line": "line", "area": "area", "pie": "donut", "donut": "donut", "funnel": "funnel",
                "treemap": "treemap", "heatmap": "heatmap", "scatter": "scatter"}


class NotForAnApp(Exception):
    """A report the app cannot run as one of its charts — with the reason and what to do instead."""


def _live(rows: Any) -> list[dict]:
    return [r for r in rows or [] if isinstance(r, dict) and str(r.get("status") or "").upper() not in ("DEPRECATED", "REJECTED")]


def _entity_of(doc: dict, ref: Any) -> dict | None:
    for e in _live((doc.get("data") or {}).get("entities")):
        if str(e.get("id")) == str(ref) or str(e.get("name")) == str(ref):
            return e
    return None


def record_key_of(cat: Any, short_id: str, entity: dict) -> str | None:
    """The Studio record key (`<short id>.<table>`) of an app's entity."""
    for r in cat.records():
        if r.app == short_id and r.entity_id == str(entity.get("id")):
            return r.key
    return None


# ── app chart → Studio report ──────────────────────────────────────────────

def to_report(cat: Any, short_id: str, doc: dict, widget: dict) -> dict[str, Any]:
    """A widget's query as a Studio report object (checked by Studio). Raises NotForAnApp when it can't be read.
    A chart written from Studio reads as the report it was written from, Terms and all."""
    src = widget.get("dataSource") or {}
    kept = (widget.get("studio") or {}).get("query")
    if isinstance(kept, dict):
        try:
            return Q.check(cat, kept).q
        except Q.QueryProblem:
            pass            # a Term it named is gone: read what the app runs instead
    if src.get("op") not in ("query", "aggregate", "series"):
        raise NotForAnApp("This widget lists records rather than working out numbers.")
    from services.blueprint.app_sdk import widget_query
    q = widget_query(doc, widget) or {}
    ent = _entity_of(doc, src.get("entity"))
    key = record_key_of(cat, short_id, ent) if ent else None
    if not key:
        raise NotForAnApp("Its kind of record is not in Data Studio's copy yet — refresh the data.")
    measures = []
    for i, m in enumerate(q.get("measures") or []):
        agg = AGG_FROM_APP.get(str(m.get("aggregation")))
        if not agg:
            raise NotForAnApp(f"Data Studio doesn't add up “{m.get('aggregation')}” yet.")
        measures.append({"key": _key(m.get("key"), i), "aggregation": agg, **({"field": m["field"]} if m.get("field") else {})})
    dims = []
    for d in q.get("dimensions") or []:
        if d.get("ranges"):
            raise NotForAnApp("It groups a number into bands, which the Studio builder doesn't draw yet.")
        dims.append({"field": d["field"], **({"bucket": d["bucket"]} if d.get("bucket") else {})})
    where: list[dict[str, Any]] = []
    for k, v in (q.get("filter") or {}).items():
        if isinstance(v, str) and v.startswith("$user."):
            raise NotForAnApp("It shows each person their own records ($user), which only the app knows.")
        where.append({"field": k, "op": "in", "value": list(v)} if isinstance(v, list) else {"field": k, "op": "is", "value": v})
    where += [dict(c) for c in src.get("where") or [] if isinstance(c, dict)]
    for c in where:
        _same_meaning(cat.record(key), c, "It keeps only the records linked to one particular")
    out: dict[str, Any] = {"from": {"record": key}, "measures": measures, "dimensions": dims, "where": where}
    window = WINDOW_FROM_APP.get(str(src.get("window") or ""), src.get("window"))
    time_field = src.get("timeField") or next((d["field"] for d in dims if d.get("bucket")), None)
    if window and time_field:
        out["period"] = {"field": time_field, "window": window}
    if src.get("sort"):
        out["sort"] = dict(src["sort"])
    if src.get("limit"):
        out["limit"] = int(src["limit"])
    mark = ((widget.get("chart") or {}).get("mark"))
    out["show"] = "number" if widget.get("kind") in ("metric", "gauge") else MARK_TO_SHOW.get(str(mark), "auto")
    return Q.check(cat, out).q


def _key(k: Any, i: int) -> str:
    k = str(k or "")
    return k if Q._KEY.match(k) else f"m{i + 1}"


# ── Studio report → app chart ──────────────────────────────────────────────

def to_spec(cat: Any, doc: dict, report: dict[str, Any], *, label: str, versions: dict[str, int] | None = None) -> dict[str, Any]:
    """A Studio report object as the React editor's widget spec, with the agreed Terms it uses written in.
    `versions`: each agreed term's current version by lower-case name, recorded beside the chart."""
    checked = Q.check(cat, report)
    q, record = checked.q, checked.record
    if q.get("columns"):
        raise NotForAnApp("A list of records is a table on the page, not a chart.")
    if q.get("calcs"):
        raise NotForAnApp("It uses a calculation, which an app's chart can't work out. "
                          "Make a board and put it on the page instead.")
    if q.get("compare"):
        raise NotForAnApp("It compares with an earlier period, which an app's chart doesn't do yet. "
                          "Make a board and put it on the page instead.")
    if q.get("as_at"):
        raise NotForAnApp("It reads the records as they were on a past day, and an app's chart reads them as they are. "
                          "Make a board and put it on the page instead.")
    if q.get("show") in Q.SPREADS:
        raise NotForAnApp("It spreads each record's value out (a histogram or a box plot), which an app's chart doesn't "
                          "work out yet. Make a board and put it on the page instead.")
    if len(q["dimensions"]) > 2:
        raise NotForAnApp("It groups by three things, and an app's chart groups by two at most. "
                          "Make a board and put it on the page instead.")
    used: list[dict[str, Any]] = []
    where: list[dict[str, Any]] = []
    for c in q["where"]:
        if c.get("term"):
            where += [_cond(x) for x in checked.terms[c["term"]]]
            used.append({"name": c["term"]})
        else:
            where.append(_cond(c))
    for c in where:
        _same_meaning(record, c, "It keeps only some records by their")
    measures = []
    for i, m in enumerate(q["measures"]):
        if m.get("as") == "share":
            raise NotForAnApp("It shows a share of the total, which an app's chart doesn't work out yet.")
        if m["aggregation"] == "rate":
            raise NotForAnApp(f"“{m['term']}” is a rate (one number over another), which an app's chart can't divide. "
                              "Make a board and put it on the page instead.")
        own = checked.measure_where.get(m["key"])
        if own:
            if len(q["measures"]) > 1:
                raise NotForAnApp(f"“{m['term']}” counts only some records, and an app's chart applies one set of "
                                  "conditions to all its numbers. Show it on its own, or make a board.")
            where += [_cond(x) for x in own]
        if m.get("term"):
            used.append({"name": m["term"]})
        measures.append({"key": m["key"], "aggregation": AGG_TO_APP[m["aggregation"]],
                         **({"field": m["field"]} if m.get("field") else {}),
                         "label": Q.measure_label(record, m, q)})
    for d in q["dimensions"]:
        f = record.field(d["field"])
        if f is None:
            raise NotForAnApp("It groups by something that is not a field of this record.")
    spec: dict[str, Any] = {
        "label": label, "entity": record.entity_id, "measures": measures,
        "dimensions": [{"field": d["field"], **({"bucket": d["bucket"]} if d.get("bucket") else {})} for d in q["dimensions"]],
        "filter": {}, "where": where,
    }
    p = q.get("period")
    if p:
        if p.get("range"):
            lo, hi = (p["range"] or {}).get("from"), (p["range"] or {}).get("to")
            spec["where"] += ([{"field": p["field"], "op": "gte", "value": lo}] if lo else []) + \
                             ([{"field": p["field"], "op": "lt", "value": hi}] if hi else [])
        elif p.get("window") and p["window"] != "all":
            spec["window"], spec["timeField"] = p["window"], p["field"]
    if q.get("sort"):
        spec["sort"] = {"by": q["sort"]["by"], "order": q["sort"].get("order") or "desc"}
    if q["dimensions"] and q.get("limit") and q["limit"] < Q.MAX_LIMIT:
        spec["limit"] = q["limit"]
    if q["dimensions"]:
        spec["kind"], spec["mark"] = "chart", SHOW_TO_MARK.get(q.get("show") or "auto", "bar")
        if spec["mark"] == "donut" and (len(q["dimensions"]) > 1 or len(measures) > 1):
            spec["mark"] = "bar"
    else:
        spec["kind"] = "metric"
    seen, terms = set(), []
    for u in used:
        k = u["name"].lower()
        if k not in seen:
            seen.add(k)
            terms.append({"name": u["name"], "version": int((versions or {}).get(k) or 1)})
    spec["studio"] = {"query": q, "terms": terms}
    return spec


def _same_meaning(record: Any, c: dict[str, Any], says: str) -> None:
    """A condition on a link means something different on each side: Studio compares the linked record's name (what a
    person reads), the app the record itself (its id). Only "is empty" / "is not empty" mean the same, so any other is
    refused rather than turned into a chart that quietly shows other numbers."""
    f = record.field(c.get("field")) if record is not None else None
    if f is not None and f.kind == "link" and c.get("op") not in ("empty", "not_empty"):
        raise NotForAnApp(f"{says} {f.label.lower()}, and Data Studio and the app name that differently (by its name, "
                          "by the record itself). Group by it instead, or make a board and put it on the page.")


def _cond(c: dict[str, Any]) -> dict[str, Any]:
    return {"field": c["field"], "op": c["op"], **({"value": c["value"]} if c.get("value") is not None else {})}


# ── the list ───────────────────────────────────────────────────────────────

def older_terms(widget: dict, versions: dict[str, int]) -> list[dict[str, Any]]:
    """The agreed Terms a chart was written with that have changed since (or are gone)."""
    out = []
    for t in (widget.get("studio") or {}).get("terms") or []:
        now = versions.get(str(t.get("name") or "").lower())
        if now is None:
            out.append({"name": t.get("name"), "gone": True})
        elif int(t.get("version") or 0) < now:
            out.append({"name": t.get("name"), "was": t.get("version"), "now": now})
    return out


def charts_of(cat: Any, short_id: str, app_name: str, doc: dict, versions: dict[str, int]) -> list[dict[str, Any]]:
    """Every live chart of one app, as Studio lists it."""
    from services.blueprint.app_sdk import widget_keys
    keys = widget_keys(doc)
    pages = {str(p.get("id")): p for p in _live(doc.get("pages"))}
    out = []
    for w in _live(doc.get("widgets")):
        page = pages.get(str(w.get("page")))
        row: dict[str, Any] = {
            "app": short_id, "app_name": app_name, "id": str(w.get("id")), "key": keys.get(str(w.get("id"))),
            "label": w.get("label") or "", "kind": w.get("kind") or "metric",
            "mark": (w.get("chart") or {}).get("mark"), "description": w.get("description") or "",
            "page": {"id": str(w.get("page") or ""), "name": (page or {}).get("name") or "",
                     "route": (page or {}).get("route") or "", "access": (page or {}).get("access") or "authenticated"},
            "terms": [t.get("name") for t in (w.get("studio") or {}).get("terms") or []],
            "older_terms": older_terms(w, versions),
            "by_studio": isinstance(w.get("studio"), dict),
        }
        try:
            row["report"] = to_report(cat, short_id, doc, w)
        except (NotForAnApp, Q.QueryProblem) as exc:
            row["report"], row["cannot"] = None, str(exc)
        out.append(row)
    out.sort(key=lambda r: (r["page"]["name"].lower(), r["label"].lower()))
    return out


def pages_of(doc: dict) -> list[dict[str, Any]]:
    """The pages a chart can be put on: each with whether its code is designed (so the chart is placed in it) or the
    page is laid out automatically (so its widgets are drawn by the layout)."""
    from services.react_editor import service
    out = []
    for p in _live(doc.get("pages")):
        row = service._row(doc, str(p.get("id")))
        out.append({"id": str(p.get("id")), "name": p.get("name") or "", "route": p.get("route") or "",
                    "access": p.get("access") or "authenticated", "coded": bool(row and row.get("view"))})
    return sorted(out, key=lambda p: p["name"].lower())


# ── placing on a page ──────────────────────────────────────────────────────

def widget_ops(model: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """The editor's `widgetOps` (react-editor/lib/templates.ts), written once more here: the handle read in load, the
    view's access to it, the card — appended inside the page's first element."""
    p = model.get("viewParam") or {}
    if p.get("kind") == "identifier":
        expr, access = f"{p['name']}.{key}", []
    else:
        expr, access = key, [{"op": "ensureProp", "name": key}]
    roots = model.get("roots") or []
    if not roots:
        raise NotForAnApp("This page draws nothing yet, so there is nowhere to put the chart.")
    return [
        {"op": "addImport", "file": "load", "source": "@/sdk/server", "names": ["runWidget"]},
        {"op": "addImport", "file": "load", "source": "@/sdk", "names": ["widgets"]},
        {"op": "addReturnKey", "file": "load", "key": key, "expr": f"await runWidget(widgets.{key})",
         "type": "WidgetData", "typeSource": "@/sdk/server", "fallback": "{ rows: [], value: null }"},
        {"op": "addImport", "source": "@/sdk/client", "names": ["WidgetView"]},
        {"op": "addImport", "source": "@/sdk", "names": ["widgets"]},
        *access,
        {"op": "insert", "parentId": roots[0]["id"], "index": None,
         "jsx": f"<WidgetView widget={{widgets.{key}}} data={{{expr}}} />"},
    ]


