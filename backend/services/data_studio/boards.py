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
        field = next((x for x in r.fields if x.label.lower() == f["label"].lower() and not x.sensitive), None)
        if field is None:
            skipped.append(f["label"][:80])
            continue
        where = [w for w in where if w.get("field") != field.name]
        where.append({"field": field.name, "op": "in" if isinstance(f["value"], list) else "is", "value": f["value"]})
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


def tile_query(tile: dict[str, Any], reports: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    if tile.get("query"):
        return tile["query"]
    rep = reports.get(str(tile.get("report_id") or ""))
    return (rep or {}).get("query")


def run(org_id: Any, cat: Catalogue, body: dict[str, Any], reports: dict[str, dict[str, Any]], *,
        allowed: Any = None, filters: list[dict[str, Any]] | None = None, period: str | None = None,
        cut: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Every tile's answer. `filters`/`period` override the board's own (the
    viewer's choices in the filter bar); `cut` is a link's fixed cut."""
    use_filters = filters if filters is not None else body.get("filters") or []
    use_period = period if period is not None else body.get("period")
    tiles = []
    for t in body.get("tiles") or []:
        if t.get("kind") == "text":
            tiles.append({"id": t["id"], "kind": "text", "title": t.get("title"), "text": t.get("text"),
                          "w": t.get("w", 2), "h": t.get("h", 1)})
            continue
        if t.get("kind") == "powerbi":
            # Its address is filled in by the runner, which can read the connection (`runner.run_item`).
            tiles.append({"id": t["id"], "kind": "powerbi", "title": t.get("title"), "w": t.get("w", 2), "h": t.get("h", 1),
                          "connection": t.get("connection"), "report": t.get("report")})
            continue
        q = tile_query(t, reports)
        out: dict[str, Any] = {"id": t["id"], "kind": "report", "title": t.get("title"), "w": t.get("w", 2),
                               "h": t.get("h", 1), "report_id": t.get("report_id")}
        if not q:
            tiles.append({**out, "error": "This report was deleted or you cannot open it."})
            continue
        q2, skipped = with_filters(cat, q, use_filters, use_period, cut)
        try:
            res = Q.run(org_id, cat, q2, allowed=allowed)
            out.update({"columns": res["columns"], "rows": res["rows"], "chart": res["chart"], "how": res["how"],
                        "title": t.get("title") or res["columns"][-1]["label"] if res["columns"] else t.get("title")})
            if skipped:
                out["note"] = "Not filtered by " + ", ".join(skipped) + " — this report has no such field."
        except Q.QueryProblem as exc:
            out["error"] = str(exc)
        tiles.append(out)
    return {"tiles": tiles, "filters": use_filters, "period": use_period}


def filter_options(cat: Catalogue, body: dict[str, Any], reports: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The fields a board's filter bar can offer: choice fields the tiles' record types share, by label."""
    seen: dict[str, set[str]] = {}
    for t in body.get("tiles") or []:
        q = tile_query(t, reports) if t.get("kind") == "report" else None
        r = cat.record(((q or {}).get("from") or {}).get("record") or "") if q else None
        if r is None:
            continue
        for f in r.fields:
            if f.kind == "choice" and not f.sensitive and f.choices:
                seen.setdefault(f.label, set()).update(f.choices)
    return [{"label": k, "choices": sorted(v)} for k, v in sorted(seen.items())]
