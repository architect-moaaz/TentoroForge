"""Explore: one record type's rows as a friendly spreadsheet (spec §3.3).

Filters are the same conditions a report uses, so a filter chip and a report's
"where" mean one thing. A field that points at another record shows that
record's name, not its id. Sensitive fields appear as a masked column, with
the reason, and their values were never copied.
"""
from __future__ import annotations

from typing import Any

from services.data_studio import query as Q
from services.data_studio.catalogue import Catalogue

MASK = "••••"
PAGE = 100


def rows(org_id: Any, cat: Catalogue, record_key: str, *, where: list[dict[str, Any]] | None = None,
         sort: dict[str, Any] | None = None, limit: int = PAGE, offset: int = 0,
         copied: list[str] | None = None, allowed: Any = None, ids: list[str] | None = None,
         as_at: str | None = None) -> dict[str, Any]:
    import duckdb

    record = cat.record(record_key)
    if record is None:
        raise Q.QueryProblem(f"There is no “{record_key}” in your data.")
    checked = Q.check(cat, {"from": {"record": record_key}, "where": where or [], "as_at": as_at})
    s = Q._Sql(org_id, cat, record, allowed, {"as_at": checked.q.get("as_at")} if checked.q.get("as_at") else None)
    have = set(copied) if copied is not None else None
    if checked.q.get("as_at"):
        # a past day holds the fields it held then: one added since is left out, not an error
        con = duckdb.connect()
        try:
            Q.register(con, {"tables": {}, "setup": s.setup})
            have = {c[0] for c in con.execute(f"DESCRIBE SELECT * FROM {s.source(record)}").fetchall()}
        finally:
            con.close()
    shown = [f for f in record.fields if f.kind != "id" and (f.sensitive or f.virtual or have is None or f.name in have)]
    select, cols = [], []
    for i, f in enumerate(shown):
        if f.sensitive:
            select.append(f"'{MASK}' AS c{i}")
        else:
            select.append(f"{s.shown(f)} AS c{i}")
        cols.append({"key": f.name, "label": f.label, "kind": f.kind, "sensitive": f.sensitive,
                     "why": f"Sensitive in {record.app_name} — not copied into Data Studio." if f.sensitive else ""})
    if not select:
        select = ["t.\"id\" AS c0"]
        cols = [{"key": "id", "label": "Id", "kind": "id", "sensitive": False, "why": ""}]
    conds = [s.cond(c) for c in checked.conditions()]
    own = s.restrict("t", record)
    if own:
        conds.append(own)
    if ids is not None:
        # only these records (a quality problem's, or the ones a person picked): still only those they may read
        s.tables["pick_ids"] = sorted({str(i) for i in ids})
        conds.append('CAST(t."id" AS VARCHAR) IN (SELECT id FROM pick_ids)')
    base = f"FROM {s.source(record)} AS t " + " ".join(s.joins)
    if conds:
        base += " WHERE " + " AND ".join(conds)
    order = ""
    if sort and record.field(str(sort.get("by"))) and not record.field(str(sort["by"])).sensitive:
        idx = next((i for i, f in enumerate(shown) if f.name == sort["by"]), None)
        if idx is not None:
            order = f" ORDER BY c{idx} {'ASC' if sort.get('order') == 'asc' else 'DESC'} NULLS LAST"
    limit = max(1, min(int(limit or PAGE), 500))
    con = duckdb.connect()
    try:
        Q.register(con, {"tables": s.tables, "setup": s.setup})
        total = con.execute(f"SELECT count(*) {base}", s.params).fetchone()[0]
        data = con.execute(f"SELECT {', '.join(select)}, CAST(t.\"id\" AS VARCHAR) AS __id {base}{order} "
                           f"LIMIT {limit} OFFSET {max(0, int(offset))}", s.params).fetchall()
    except duckdb.Error as exc:   # said in words, never a 500
        raise Q.QueryProblem(Q.said_plainly(exc, checked, cat)) from exc
    finally:
        con.close()
    return {"record": record_key, "name": record.label, "app": record.app_name, "columns": cols,
            "rows": [[Q._json(v) for v in r[:-1]] for r in data], "ids": [r[-1] for r in data],
            "total": int(total), "offset": int(offset), "as_at": checked.q.get("as_at")}
