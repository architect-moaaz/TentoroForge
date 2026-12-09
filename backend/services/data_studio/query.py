"""The report object and the engine that answers it (spec §6).

Every answer, report and board tile is one small object. The AI writes it, the
sentence builder shows and edits it, and this module checks it against the
catalogue and turns it into SQL over the organisation store. The AI never
writes SQL that runs.

    {"from": {"record": "ab12cd34.claims"},
     "measures": [{"key": "paid", "aggregation": "sum", "field": "approvedPayoutAmount"}],
     "dimensions": [{"field": "carrierId"}],            # ≤ 2; dates take a bucket
     "where": [{"field": "status", "op": "is", "value": "Settled"}],
     "period": {"field": "settledDate", "window": "this_year"},
     "sort": {"by": "paid", "order": "desc"}, "limit": 20, "show": "auto"}

It extends `QuerySource` in `templates/runtime/data-engine.ts` — measures by up
to two dimensions — with conditions, periods and links, and keeps its rule
that a question can be answered only from fields that exist.

"How I got this" is written here, by code, from the same object, so it is
always true to what ran.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
from dataclasses import dataclass
from typing import Any

from services.data_studio import store
from services.data_studio.catalogue import Catalogue, Field, RecordType

AGGREGATIONS = ("count", "sum", "avg", "min", "max", "distinct")
BUCKETS = ("day", "week", "month", "quarter", "year")
OPS = ("is", "is_not", "in", "gt", "gte", "lt", "lte", "between", "contains", "empty", "not_empty")
WINDOWS = ("today", "yesterday", "this_week", "last_week", "this_month", "last_month", "last_7_days",
           "last_30_days", "last_90_days", "this_quarter", "this_year", "last_year", "all")
SHOWS = ("auto", "number", "bar", "line", "table")
MAX_LIMIT = 1000
_NUMERIC = ("money", "number")
_DATES = ("date", "time")
_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,40}$")


class QueryProblem(ValueError):
    """The object asks for something that is not there; the message says what
    is, in words a person can act on."""


@dataclass
class Checked:
    record: RecordType
    q: dict[str, Any]


# ── checking ───────────────────────────────────────────────────────────────

def _nearest(name: str, record: RecordType) -> str:
    names = [f.name for f in record.fields if not f.sensitive]
    labels = {f.label.lower(): f.name for f in record.fields if not f.sensitive}
    close = difflib.get_close_matches(name, names, n=2, cutoff=0.5) or \
        [labels[x] for x in difflib.get_close_matches(str(name).lower(), list(labels), n=2, cutoff=0.5)]
    shown = ", ".join(record.field(c).label for c in close if record.field(c)) if close else ""
    return f" — did you mean {shown}?" if shown else ""


def _field(record: RecordType, name: Any, *, purpose: str) -> Field:
    f = record.field(str(name or ""))
    if f is None:
        raise QueryProblem(f"{record.label} has no field “{name}” to {purpose}{_nearest(str(name), record)}")
    if f.sensitive:
        raise QueryProblem(f"“{f.label}” is sensitive in {record.app_name}, so Data Studio does not use it.")
    return f


def check(cat: Catalogue, q: dict[str, Any]) -> Checked:
    """The object, made safe and complete, or a QueryProblem saying why not."""
    if not isinstance(q, dict):
        raise QueryProblem("A report needs to say what to show.")
    src = q.get("from") or {}
    key = src.get("record") if isinstance(src, dict) else src
    record = cat.record(str(key or ""))
    if record is None:
        names = ", ".join(r.label for r in cat.records()[:12])
        raise QueryProblem(f"There is no “{key}” in your data. You have: {names}.")

    measures = []
    for i, m in enumerate(q.get("measures") or [{"aggregation": "count"}]):
        agg = str((m or {}).get("aggregation") or "count")
        if agg not in AGGREGATIONS:
            raise QueryProblem(f"“{agg}” is not a way to add things up.")
        mkey = str(m.get("key") or f"m{i + 1}")
        if not _KEY.match(mkey):
            mkey = f"m{i + 1}"
        f = None
        if agg != "count":
            f = _field(record, m.get("field"), purpose="add up")
            if agg in ("sum", "avg") and f.kind not in _NUMERIC:
                raise QueryProblem(f"“{f.label}” is not a number, so it cannot be "
                                   f"{'added up' if agg == 'sum' else 'averaged'}.")
            if agg in ("min", "max") and f.kind not in _NUMERIC + _DATES:
                raise QueryProblem(f"“{f.label}” has no smallest or largest.")
        measures.append({"key": mkey, "aggregation": agg, "field": f.name if f else None})
    if len(measures) > 4:
        raise QueryProblem("A report shows at most four numbers at once.")

    dims = []
    for d in (q.get("dimensions") or [])[:2]:
        f = _field(record, (d or {}).get("field"), purpose="group by")
        bucket = d.get("bucket")
        if f.kind in _DATES:
            bucket = bucket if bucket in BUCKETS else "month"
        elif bucket:
            bucket = None
        if f.kind in _NUMERIC + ("file",):
            raise QueryProblem(f"Grouping by “{f.label}” would make one group per amount; "
                               "group by something like a status, a name or a date instead.")
        dims.append({"field": f.name, "bucket": bucket})

    where = []
    for c in q.get("where") or []:
        f = _field(record, (c or {}).get("field"), purpose="filter on")
        op = str(c.get("op") or "is")
        if op not in OPS:
            raise QueryProblem(f"“{op}” is not a condition Data Studio knows.")
        value = c.get("value")
        if op in ("gt", "gte", "lt", "lte", "between") and f.kind not in _NUMERIC + _DATES:
            raise QueryProblem(f"“{f.label}” cannot be more or less than something.")
        if op == "in" and not isinstance(value, list):
            value = [value]
        if op == "between" and not (isinstance(value, list) and len(value) == 2):
            raise QueryProblem("“between” needs two values.")
        if f.kind == "choice" and op in ("is", "is_not", "in") and f.choices:
            wanted = value if isinstance(value, list) else [value]
            fixed = []
            for v in wanted:
                norm = lambda x: re.sub(r"[\s_\-]+", "", str(x or "")).lower()  # noqa: E731
                match = next((ch for ch in f.choices if norm(ch) == norm(v)), None)
                if match is None:
                    raise QueryProblem(f"“{v}” is not a {f.label.lower()}; it can be {', '.join(f.choices[:10])}.")
                fixed.append(match)
            value = fixed if isinstance(value, list) else fixed[0]
        where.append({"field": f.name, "op": op, "value": value})

    period = None
    p = q.get("period")
    if isinstance(p, dict) and p.get("field"):
        f = _field(record, p.get("field"), purpose="pick a period by")
        if f.kind not in _DATES:
            raise QueryProblem(f"“{f.label}” is not a date, so it cannot set a period.")
        window = p.get("window") if p.get("window") in WINDOWS else None
        rng = p.get("range") if isinstance(p.get("range"), dict) else None
        if not window and not rng:
            window = "all"
        period = {"field": f.name, "window": window, "range": rng}

    sort = q.get("sort") if isinstance(q.get("sort"), dict) else None
    keys = {m["key"] for m in measures} | {d["field"] for d in dims}
    if sort and sort.get("by") not in keys:
        sort = None
    limit = max(1, min(int(q.get("limit") or (MAX_LIMIT if dims else 1)), MAX_LIMIT))
    show = q.get("show") if q.get("show") in SHOWS else "auto"
    return Checked(record, {"from": {"record": record.key}, "measures": measures, "dimensions": dims,
                            "where": where, "period": period, "sort": sort, "limit": limit, "show": show})


# ── periods ────────────────────────────────────────────────────────────────

def window_range(window: str, today: dt.date | None = None) -> tuple[dt.date | None, dt.date | None]:
    """[from, to) for a named window."""
    t = today or dt.date.today()
    month0 = t.replace(day=1)
    if window == "today":
        return t, t + dt.timedelta(days=1)
    if window == "yesterday":
        return t - dt.timedelta(days=1), t
    if window == "this_week":
        s = t - dt.timedelta(days=t.weekday())
        return s, s + dt.timedelta(days=7)
    if window == "last_week":
        s = t - dt.timedelta(days=t.weekday() + 7)
        return s, s + dt.timedelta(days=7)
    if window == "this_month":
        return month0, (month0 + dt.timedelta(days=32)).replace(day=1)
    if window == "last_month":
        prev = (month0 - dt.timedelta(days=1)).replace(day=1)
        return prev, month0
    if window in ("last_7_days", "last_30_days", "last_90_days"):
        n = int(window.split("_")[1])
        return t - dt.timedelta(days=n - 1), t + dt.timedelta(days=1)
    if window == "this_quarter":
        s = dt.date(t.year, 3 * ((t.month - 1) // 3) + 1, 1)
        e = dt.date(t.year + (s.month == 10), (s.month + 3 - 1) % 12 + 1, 1)
        return s, e
    if window == "this_year":
        return dt.date(t.year, 1, 1), dt.date(t.year + 1, 1, 1)
    if window == "last_year":
        return dt.date(t.year - 1, 1, 1), dt.date(t.year, 1, 1)
    return None, None


# ── SQL ────────────────────────────────────────────────────────────────────

def _q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _parquet(org_id: Any, record: RecordType) -> str:
    if not store.has_table(org_id, record.app, record.table):
        raise QueryProblem(f"{record.label} from {record.app_name} has not been copied yet — "
                           "press “Refresh data” and try again.")
    return "read_parquet('" + store.table_ref(org_id, record.app, record.table).replace("'", "''") + "')"


def label_field(record: RecordType) -> Field | None:
    """What names one row of a record type to a person: its label field, else a name or title."""
    f = record.field(record.label_field) if record.label_field else None
    if f is None:
        f = next((x for x in record.fields if x.kind == "text" and not x.sensitive
                  and x.name.lower() in ("name", "title", "fullname", "label", "number", "code")), None)
    if f is None:
        f = next((x for x in record.fields if x.kind == "text" and not x.sensitive), None)
    return None if f is None or f.sensitive else f


class _Sql:
    def __init__(self, org_id: Any, cat: Catalogue, record: RecordType, allowed: Any = None):
        self.org_id, self.cat, self.record = org_id, cat, record
        self.joins: list[str] = []
        self.params: list[Any] = []
        #: `slices.Slice` (record key → ids it may read, or None for all); None reads every row.
        self.allowed = allowed
        #: id tables to register on the connection before the SQL runs.
        self.tables: dict[str, list[str]] = {}
        #: statements the connection runs first: a bucket store's secret, a live source's attach.
        self.setup: list[str] = list(store.duck_setup(org_id))

    def source(self, record: RecordType) -> str:
        """Where a record type's rows are read: the copy, or the source itself when read live."""
        if record.live:
            from services.data_studio import sources
            alias = "live_" + "".join(c for c in record.app if c.isalnum())
            stmts, ref = sources.adapter(record.live["kind"]).duck(record.live["cfg"], record.live["table"], alias)
            for st in stmts:
                if st not in self.setup:
                    self.setup.append(st)
            return f"(SELECT * FROM {ref})"
        return _parquet(self.org_id, record)

    def restrict(self, alias: str, record: RecordType) -> str | None:
        """`alias.id IN (the ids this person may read)`, or None when they may read all."""
        if self.allowed is None:
            return None
        ids = self.allowed.for_record(record.key)
        if ids is None:
            return None
        name = f"allow_{len(self.tables) + 1}"
        self.tables[name] = sorted(ids)
        return f"CAST({alias}.\"id\" AS VARCHAR) IN (SELECT id FROM {name})"

    def col(self, f: Field) -> str:
        return "t." + _q(f.name)

    def shown(self, f: Field) -> str:
        """The field as a person reads it: a link shows the linked row's label."""
        if f.kind == "link" and f.links_to:
            target = self.cat.record(f.links_to)
            lab = label_field(target) if target else None
            if target and lab:
                alias = f"j{len(self.joins) + 1}"
                limit = self.restrict(alias, target)
                self.joins.append(f"LEFT JOIN {self.source(target)} AS {alias} "
                                  f"ON CAST({alias}.\"id\" AS VARCHAR) = CAST({self.col(f)} AS VARCHAR)"
                                  + (f" AND {limit}" if limit else ""))
                return f"COALESCE(CAST({alias}.{_q(lab.name)} AS VARCHAR), '(none)')"
        return self.col(f)

    def bucket(self, f: Field, bucket: str) -> str:
        c = f"CAST({self.col(f)} AS DATE)"
        if bucket == "quarter":
            return f"CAST(year({c}) AS VARCHAR) || '-Q' || CAST(quarter({c}) AS VARCHAR)"
        fmt = {"day": "%Y-%m-%d", "week": "%Y-%m-%d", "month": "%Y-%m", "year": "%Y"}[bucket]
        return f"strftime(date_trunc('{bucket}', {c}), '{fmt}')"

    def cond(self, c: dict[str, Any]) -> str:
        f = self.record.field(c["field"])
        op, v = c["op"], c["value"]
        col = self.shown(f) if f.kind == "link" else self.col(f)
        if op == "empty":
            return f"({col} IS NULL OR CAST({col} AS VARCHAR) = '')"
        if op == "not_empty":
            return f"({col} IS NOT NULL AND CAST({col} AS VARCHAR) <> '')"
        if op == "contains":
            self.params.append(f"%{v}%")
            return f"CAST({col} AS VARCHAR) ILIKE ?"
        if op in ("is", "is_not") and f.kind not in _NUMERIC + _DATES:
            self.params.append(str(v))
            return f"lower(CAST({col} AS VARCHAR)) {'=' if op == 'is' else '<>'} lower(?)"
        if op == "in":
            self.params.extend(str(x).lower() for x in v)
            return f"lower(CAST({col} AS VARCHAR)) IN ({', '.join('?' for _ in v)})"
        cast = "DOUBLE" if f.kind in _NUMERIC else "DATE"
        if op == "between":
            self.params.extend(v)
            return f"CAST({col} AS {cast}) BETWEEN CAST(? AS {cast}) AND CAST(? AS {cast})"
        sym = {"is": "=", "is_not": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[op]
        self.params.append(v)
        return f"CAST({col} AS {cast}) {sym} CAST(? AS {cast})"

    def period(self, p: dict[str, Any]) -> list[str]:
        f = self.record.field(p["field"])
        lo, hi = window_range(p["window"]) if p.get("window") else (None, None)
        rng = p.get("range") or {}
        lo = rng.get("from") or lo
        hi = rng.get("to") or hi
        out = []
        if lo:
            self.params.append(str(lo))
            out.append(f"CAST({self.col(f)} AS DATE) >= CAST(? AS DATE)")
        if hi:
            self.params.append(str(hi))
            out.append(f"CAST({self.col(f)} AS DATE) < CAST(? AS DATE)")
        return out


def compile_sql(org_id: Any, cat: Catalogue, checked: Checked, allowed: Any = None) -> tuple[str, list[Any], list[dict[str, Any]], dict[str, list[str]]]:
    """SQL, its parameters, the columns it returns, and the id tables it reads."""
    r, q = checked.record, checked.q
    s = _Sql(org_id, cat, r, allowed)
    select, cols, group = [], [], []
    for i, d in enumerate(q["dimensions"]):
        f = r.field(d["field"])
        expr = s.bucket(f, d["bucket"]) if d["bucket"] else s.shown(f)
        select.append(f"{expr} AS d{i}")
        group.append(f"d{i}")
        cols.append({"key": d["field"], "label": f.label, "kind": "date" if d["bucket"] else f.kind,
                     "bucket": d["bucket"], "role": "dimension"})
    for m in q["measures"]:
        f = r.field(m["field"]) if m["field"] else None
        expr = {"count": "count(*)", "distinct": f"count(DISTINCT {s.col(f)})" if f else "count(*)"}.get(m["aggregation"])
        if expr is None:
            cast = "DOUBLE" if f.kind in _NUMERIC else "DATE"
            expr = f"{m['aggregation']}(CAST({s.col(f)} AS {cast}))"
        select.append(f"{expr} AS {_q(m['key'])}")
        cols.append({"key": m["key"], "label": measure_label(r, m), "kind": f.kind if f and m["aggregation"] in
                     ("sum", "avg", "min", "max") else "number", "role": "measure"})
    conds = [s.cond(c) for c in q["where"]]
    if q["period"]:
        conds += s.period(q["period"])
    own = s.restrict("t", r)
    if own:
        conds.append(own)
    sql = f"SELECT {', '.join(select)} FROM {s.source(r)} AS t " + " ".join(s.joins)
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    if group:
        sql += " GROUP BY " + ", ".join(group)
    sort = q.get("sort")
    if sort:
        by = sort["by"]
        target = next((f"d{i}" for i, d in enumerate(q["dimensions"]) if d["field"] == by), _q(by))
        sql += f" ORDER BY {target} {'ASC' if sort.get('order') == 'asc' else 'DESC'} NULLS LAST"
    elif group:
        sql += (" ORDER BY d0 ASC" if q["dimensions"][0]["bucket"]
                else f" ORDER BY {_q(q['measures'][0]['key'])} DESC NULLS LAST")
    sql += f" LIMIT {int(q['limit'])}"
    return sql, s.params, cols, {"tables": s.tables, "setup": s.setup}


def register(con: Any, prep: dict[str, Any]) -> None:
    """Run the connection's setup, then put each id table on it."""
    import pyarrow as pa
    for st in prep.get("setup") or []:
        try:
            con.execute(st)
        except Exception as exc:  # noqa: BLE001 — the statement holds a secret; its error may quote it
            import logging
            logging.getLogger(__name__).warning("[studio] a live source or bucket could not be opened (%s)", type(exc).__name__)
            raise QueryProblem("A live source or your data's bucket could not be opened just now. "
                               "Try again, or bring in a copy instead.") from None
    for name, ids in (prep.get("tables") or {}).items():
        con.register(name, pa.table({"id": pa.array(ids, type=pa.string())}))


def run(org_id: Any, cat: Catalogue, q: dict[str, Any], *, allowed: Any = None) -> dict[str, Any]:
    """Answer a report object: columns, rows, the chart to draw, and how.
    `allowed` (a `slices.Slice`) limits every record read to the ids it names."""
    import duckdb

    checked = check(cat, q)
    sql, params, cols, tables = compile_sql(org_id, cat, checked, allowed)
    con = duckdb.connect()
    try:
        register(con, tables)
        raw = con.execute(sql, params).fetchall()
    except duckdb.Error as exc:
        raise QueryProblem(said_plainly(exc, checked, cat)) from exc
    finally:
        con.close()
    rows = [[_json(v) for v in row] for row in raw]
    return {"query": checked.q, "columns": cols, "rows": rows,
            "chart": pick_chart(checked.q, cols, rows), "how": how(checked)}


_MISSING_COLUMN = re.compile(r'column (?:named )?"([^"]+)"|Referenced column "?([^"\s]+)"? not found', re.I)


def said_plainly(exc: Exception, checked: Checked, cat: Catalogue | None = None) -> str:
    """A database error as something a person can act on. "Press Refresh" only
    when a refresh can help: a column the copy lacks is a field the app's
    database never had, and refreshing cannot add it (forge-v3, 2026-12-09)."""
    text = str(exc)
    m = _MISSING_COLUMN.search(text)
    if m:
        name = m.group(1) or m.group(2)
        records = [checked.record] + [cat.record(f.links_to) for f in checked.record.fields if f.links_to and cat] \
            if cat else [checked.record]
        hit = next(((r, x) for r in records if r for x in r.fields if x.name == name), None)
        what = f"“{hit[1].label}” of {hit[0].label}" if hit else "a field"
        return (f"This report needs {what}, which the app’s design lists but its database doesn’t have, "
                "so there is nothing to read for it. Use another field.")
    if "catalog" in text.lower() or "no files found" in text.lower() or "does not exist" in text.lower():
        return "Something this report reads has not been copied yet — press “Refresh data”."
    if "conversion" in text.lower() or "could not convert" in text.lower():
        return "Some values in a field this report uses aren’t the kind it expects (text where a number or date should be)."
    return "This report could not be worked out from the copy. Try changing what it groups or adds up."


def _json(v: Any) -> Any:
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, float):
        return round(v, 2)
    return v


def pick_chart(q: dict[str, Any], cols: list[dict[str, Any]], rows: list[list[Any]]) -> str:
    """The chart for the shape (spec §3.4), unless the object asks for one."""
    if q.get("show") and q["show"] != "auto":
        return q["show"]
    dims = [c for c in cols if c["role"] == "dimension"]
    if not dims:
        return "number" if len(rows) == 1 and len(cols) == 1 else "table"
    if dims[0].get("bucket"):
        return "line"
    if len(dims) == 1 and len(rows) <= 25:
        return "bar"
    return "table"


# ── words ──────────────────────────────────────────────────────────────────

def measure_label(r: RecordType, m: dict[str, Any]) -> str:
    f = r.field(m["field"]) if m.get("field") else None
    return {"count": f"Number of {r.label.lower()} records",
            "sum": f"Total {f.label.lower() if f else ''}",
            "avg": f"Average {f.label.lower() if f else ''}",
            "min": f"Smallest {f.label.lower() if f else ''}",
            "max": f"Largest {f.label.lower() if f else ''}",
            "distinct": f"Different {f.label.lower() if f else ''}"}[m["aggregation"]].strip()


def _value(v: Any) -> str:
    if isinstance(v, list):
        return ", ".join(str(x) for x in v[:-1]) + (" or " if len(v) > 1 else "") + str(v[-1]) if v else "nothing"
    return f"“{v}”" if isinstance(v, str) else str(v)


def how(checked: Checked) -> str:
    """What ran, in a sentence a person can check (spec §3.2)."""
    r, q = checked.record, checked.q
    verbs = []
    for m in q["measures"]:
        f = r.field(m["field"]) if m.get("field") else None
        label = f.label.lower() if f else ""
        verbs.append({"count": "counted the records", "sum": f"added up {label}", "avg": f"averaged {label}",
                      "min": f"took the smallest {label}", "max": f"took the largest {label}",
                      "distinct": f"counted the different values of {label}"}[m["aggregation"]])
    text = "I " + " and ".join(verbs) + f" in {r.label} ({r.app_name})"
    conds = []
    for c in q["where"]:
        f = r.field(c["field"])
        name = f.label.lower()
        conds.append({"is": f"{name} is {_value(c['value'])}", "is_not": f"{name} is not {_value(c['value'])}",
                      "in": f"{name} is {_value(c['value'])}", "gt": f"{name} is over {c['value']}",
                      "gte": f"{name} is at least {c['value']}", "lt": f"{name} is under {c['value']}",
                      "lte": f"{name} is at most {c['value']}",
                      "between": f"{name} is between {c['value'][0]} and {c['value'][1]}" if isinstance(c['value'], list) else name,
                      "contains": f"{name} contains {_value(c['value'])}", "empty": f"{name} is empty",
                      "not_empty": f"{name} is filled in"}[c["op"]])
    if conds:
        text += ", where " + " and ".join(conds)
    p = q.get("period")
    if p:
        f = r.field(p["field"])
        if p.get("window") and p["window"] != "all":
            text += f", with {f.label.lower()} in {p['window'].replace('_', ' ')}"
        elif p.get("range"):
            rng = p["range"]
            text += f", with {f.label.lower()} from {rng.get('from') or 'the start'} to {rng.get('to') or 'today'}"
    if q["dimensions"]:
        parts = []
        for d in q["dimensions"]:
            f = r.field(d["field"])
            parts.append(f"{d['bucket']} of {f.label.lower()}" if d["bucket"] else f.label.lower())
        text += ", grouped by " + " and ".join(parts)
    return text + "."
