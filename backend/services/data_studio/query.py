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

A report may add calculations — `"calcs": [{"key": "c1", "label": "Payout with tax",
"expression": "[Payout] * 1.2"}]` — read by `formula` (never run as written) and
used anywhere a field is: grouped by, added up, filtered on. A value can be shown
`"as": "share"` (its % of the total). With `"columns": [...]` and no measures the
report is a list of records — those columns, in that order — not a summary.

It extends `QuerySource` in `templates/runtime/data-engine.ts` — measures by up
to two dimensions — with conditions, periods and links, and keeps its rule
that a question can be answered only from fields that exist.

"How I got this" is written here, by code, from the same object, so it is
always true to what ran.
"""
from __future__ import annotations

import copy
import datetime as dt
import difflib
import re
from dataclasses import dataclass, field
from typing import Any

from services.data_studio import store
from services.data_studio.catalogue import Catalogue, Field, RecordType

AGGREGATIONS = ("count", "sum", "avg", "median", "min", "max", "distinct")
BUCKETS = ("day", "week", "month", "quarter", "year")
OPS = ("is", "is_not", "in", "gt", "gte", "lt", "lte", "between", "contains", "empty", "not_empty")
WINDOWS = ("today", "yesterday", "this_week", "last_week", "this_month", "last_month", "last_7_days",
           "last_30_days", "last_90_days", "this_quarter", "this_year", "last_year",
           # plan 2026-12-23 part C: so far this month, quarter or year, the quarter before, the twelve months to today
           "month_to_date", "quarter_to_date", "year_to_date", "last_quarter", "last_12_months", "all")
SHOWS = ("auto", "number", "bar", "line", "donut", "table",
         # plan 2026-12-22-data-studio-beyond.md part A: offered only where they fit the answer (`fits`)
         "kpi", "area", "stacked", "combo", "scatter", "funnel", "treemap", "waterfall", "heatmap", "map",
         # plan 2026-12-23 part B: rows grouped up to three deep, one grouping across, subtotals and a grand total
         "matrix",
         # plan 2026-12-23 part I: an ECharts option written as JSON (`visual`), bound to the answer's columns
         "custom",
         # plan 2026-12-27 part 7: a dial, a progress ring, a bullet against its target, number cards; how one value is
         # spread (a histogram, a box plot); groupings as flows, rings within rings, a tree, a breakdown, a network;
         # days on a calendar, spans on a timeline, countries filled in, words sized by their value
         "gauge", "ring", "bullet", "cards", "histogram", "boxplot", "sankey", "sunburst", "tree", "breakdown",
         "graph", "calendar", "gantt", "regions", "wordcloud")
#: Ways that nest groupings, so they take up to three (as a matrix does).
DEEP = ("sankey", "sunburst", "tree", "breakdown")
#: Ways that spread one value out over its records instead of adding it up: they are answered by their own SQL.
SPREADS = ("histogram", "boxplot")
#: The most bars a histogram is cut into, and the most boxes a box plot draws.
MAX_BINS = 30
MAX_BOXES = 30
#: How a value can be shown instead of as it is. A share is worked out in SQL; the rest (plan 2026-12-23 part C) along
#: the first grouping, in the order shown, separately for each value of the second.
SHOWN_AS = ("share", "running_total", "moving_average", "rank", "change", "pct_change")
#: A matrix: row groupings, distinct values across, and the most lines read before saying it was cut.
MATRIX_ROWS = 3
MATRIX_HEADS = 50
MATRIX_LINES = 5000
#: What-if values a formula may name as `[Name]` (plan 2026-12-23 part F): a board's sliders, set by the viewer.
MAX_PARAMS = 6
_PARAM_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9 _%-]{0,39}$")


def check_params(raw: Any) -> dict[str, float]:
    """`{"Discount": 12}`: what-if values by name, each a finite number; anything else is a QueryProblem."""
    if not raw:
        return {}
    if not isinstance(raw, dict) or len(raw) > MAX_PARAMS:
        raise QueryProblem(f"A report takes at most {MAX_PARAMS} what-if values, each a name and a number.")
    out = {}
    for k, v in raw.items():
        name = str(k).strip()
        if not _PARAM_NAME.match(name):
            raise QueryProblem(f"“{name[:40]}” can't be the name of a what-if value; use letters, numbers and spaces.")
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise QueryProblem(f"The what-if value “{name}” has to be a number.") from None
        if f != f or abs(f) == float("inf"):
            raise QueryProblem(f"The what-if value “{name}” has to be a number.")
        out[name] = f
    return out


def _param_out(params: dict[str, float], name: str) -> Any:
    """A what-if value as a formula reads it: a number written by Python from a float, never text a person typed."""
    from services.data_studio import formula as FX
    for k, v in (params or {}).items():
        if k.lower() == name.lower():
            return FX.Out(f"CAST({float(v)!r} AS DOUBLE)", FX.NUMBER)
    return None
#: A colour rule on a value: above or below a figure is good, a warning or bad.
RULE_OPS = ("gt", "gte", "lt", "lte")
TONES = ("good", "warn", "bad")
MAX_RULES = 6
_LAT = re.compile(r"^(lat|latitude)$|(^|[ _])lat(itude)?$", re.I)
_LNG = re.compile(r"^(lng|lon|long|longitude)$|(^|[ _])(lng|lon|long|longitude)$", re.I)
COMPARES = ("previous_period", "last_year")
MAX_LIMIT = 1000
_NUMERIC = ("money", "number")
_DATES = ("date", "time")
_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,40}$")
MAX_CALCS, MAX_COLUMNS, LIST_LIMIT = 12, 25, 200
_CALC_KIND = {"number": "number", "text": "text", "date": "date", "flag": "flag"}


@dataclass(frozen=True)
class CalcField:
    """A calculation, standing where a field would: grouped by, added up, filtered on."""
    name: str            # its key, e.g. "c1"
    label: str
    kind: str            # number | text | date | flag
    expression: str
    sensitive: bool = False
    choices: tuple = ()
    links_to: str = ""


class QueryProblem(ValueError):
    """The object asks for something that is not there; the message says what
    is, in words a person can act on."""


#: How far a report may reach through links: `carrierId.region` is one step, `claimId.carrierId.region` two.
MAX_HOPS = 2


@dataclass(frozen=True, eq=False)
class PathField:
    """A field of a record this one points at (plan 2026-12-23 part A): `carrierId.region` reads the claim's carrier's
    region; `match_ab12cd34.country` reads the country the same customer has in another app, through a confirmed
    cross-app link. It stands wherever a field does: grouped by, filtered on, added up, listed."""
    name: str                     # the path as the report writes it
    label: str
    kind: str
    hops: tuple                   # (link Field, the RecordType it points at), in order
    final: Field
    choices: tuple = ()
    links_to: str = ""
    sensitive: bool = False

    @property
    def virtual(self) -> bool:
        return False


def resolve_path(cat: Catalogue | None, record: RecordType, path: str) -> PathField:
    """`link.field` (or `link.link.field`) from `record`, or a QueryProblem saying which step is not there."""
    parts = [p for p in str(path or "").split(".")]
    if cat is None or len(parts) < 2 or any(not p for p in parts):
        raise QueryProblem(f"{record.label} has no field “{path}”{_nearest(str(path), record)}")
    if len(parts) - 1 > MAX_HOPS:
        raise QueryProblem(f"“{path}” reaches too far: a report can go through at most {MAX_HOPS} links.")
    cur, hops = record, []
    for step in parts[:-1]:
        f = cur.field(step)
        if f is None:
            raise QueryProblem(f"{cur.label} has no field “{step}”{_nearest(step, cur)}")
        if f.kind != "link" or not f.links_to:
            raise QueryProblem(f"“{f.label}” in {cur.label} does not point at another record, so there is nothing to reach "
                               f"through it.")
        if f.sensitive:
            raise QueryProblem(f"“{f.label}” is sensitive in {cur.app_name}, so Data Studio does not use it.")
        target = cat.record(f.links_to)
        if target is None:
            raise QueryProblem(f"What “{f.label}” points at is not in Data Studio any more.")
        hops.append((f, target))
        cur = target
    final = cur.field(parts[-1])
    if final is None:
        raise QueryProblem(f"{cur.label} has no field “{parts[-1]}”{_nearest(parts[-1], cur)}")
    if final.sensitive:
        raise QueryProblem(f"“{final.label}” is sensitive in {cur.app_name}, so Data Studio does not use it.")
    if final.kind == "file":
        raise QueryProblem(f"“{final.label}” holds files, which a report cannot add up or group by.")
    through = " › ".join(h[0].label for h in hops)
    return PathField(name=str(path), label=f"{final.label} ({through})", kind=final.kind, hops=tuple(hops), final=final,
                     choices=tuple(final.choices), links_to=final.links_to)


def reachable(cat: Catalogue, record: RecordType) -> list[PathField]:
    """Every field one link away from `record`, as paths: what a person picks from under "Through …"."""
    out = []
    for f in record.fields:
        if f.kind != "link" or not f.links_to or f.sensitive:
            continue
        target = cat.record(f.links_to)
        for g in target.fields if target else []:
            if g.sensitive or g.kind in ("file", "id") or g.virtual or g.name == "id":
                continue
            try:
                out.append(resolve_path(cat, record, f"{f.name}.{g.name}"))
            except QueryProblem:
                continue
    return out


@dataclass
class Checked:
    record: RecordType
    q: dict[str, Any]
    #: A term named in `where`, by its stored name, as the conditions it stands for now.
    #: The saved object keeps the name, so a term changed later changes every report that uses it.
    terms: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    #: What each of those terms means, in the words its author gave.
    said: dict[str, str] = field(default_factory=dict)
    #: A measure that is a number term ("Revenue"), by its key: the term's own conditions, applied to that number only.
    measure_where: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    #: A measure that is a rate term ("Conversion rate"), by its key: the two numbers it divides, each with its conditions.
    rates: dict[str, tuple[dict[str, Any], dict[str, Any]]] = field(default_factory=dict)

    def conditions(self) -> list[dict[str, Any]]:
        """`where` with each term replaced by its conditions: what the SQL is built from."""
        out: list[dict[str, Any]] = []
        for c in self.q["where"]:
            out.extend(self.terms[c["term"]] if c.get("term") else [c])
        return out


# ── checking ───────────────────────────────────────────────────────────────

def _nearest(name: str, record: RecordType) -> str:
    names = [f.name for f in record.fields if not f.sensitive]
    labels = {f.label.lower(): f.name for f in record.fields if not f.sensitive}
    close = difflib.get_close_matches(name, names, n=2, cutoff=0.5) or \
        [labels[x] for x in difflib.get_close_matches(str(name).lower(), list(labels), n=2, cutoff=0.5)]
    shown = ", ".join(record.field(c).label for c in close if record.field(c)) if close else ""
    return f" — did you mean {shown}?" if shown else ""


def _field(record: RecordType, name: Any, *, purpose: str, calcs: dict[str, CalcField] | None = None) -> Any:
    if calcs and str(name or "") in calcs:
        return calcs[str(name)]
    f = record.field(str(name or ""))
    if f is None and "." in str(name or ""):
        return resolve_path(getattr(record, "_cat", None), record, str(name))
    if f is None:
        raise QueryProblem(f"{record.label} has no field “{name}” to {purpose}{_nearest(str(name), record)}")
    if f.sensitive:
        raise QueryProblem(f"“{f.label}” is sensitive in {record.app_name}, so Data Studio does not use it.")
    return f


def lookup(record: RecordType, q: dict[str, Any], name: str) -> Any:
    """A field of the record, or one of the report's calculations, by name."""
    for c in q.get("calcs") or []:
        if c["key"] == name:
            return CalcField(c["key"], c["label"], c["kind"], c["expression"])
    f = record.field(name)
    if f is None and "." in str(name or ""):
        try:
            return resolve_path(getattr(record, "_cat", None), record, str(name))
        except QueryProblem:
            return None
    return f


def _formula_names(record: RecordType) -> dict[str, Field]:
    """What a formula may call a field: its label or its name, any case. Sensitive
    fields are named too, so using one is refused as sensitive, not as unknown."""
    out: dict[str, Field] = {}
    for f in record.fields:
        out[f.name.lower()] = f
        out[f.label.lower()] = f
    return out


def check_calcs(record: RecordType, raw: Any, params: dict[str, float] | None = None) -> list[dict[str, Any]]:
    """The report's calculations, each read and given a kind; a QueryProblem
    names the one that cannot be worked out, and why."""
    from services.data_studio import formula as FX

    if not raw:
        return []
    if not isinstance(raw, list):
        raise QueryProblem("Calculations come as a list.")
    if len(raw) > MAX_CALCS:
        raise QueryProblem(f"A report can have at most {MAX_CALCS} calculations.")
    names = _formula_names(record)
    done: list[dict[str, Any]] = []
    for i, c in enumerate(raw):
        c = c if isinstance(c, dict) else {}
        key = str(c.get("key") or f"c{i + 1}")
        if not _KEY.match(key) or record.field(key) or any(d["key"] == key for d in done):
            key = f"calc{i + 1}"
        label = str(c.get("label") or "").strip()[:60] or f"Calculation {i + 1}"
        earlier = {d["label"].lower(): d for d in done}

        def resolve(name: str, earlier=earlier):
            n = name.lower()
            if n in earlier:
                return FX.Out('"calc"', earlier[n]["kind"])
            f = names.get(n)
            if f is None:
                return _param_out(params or {}, name)
            if f.sensitive:
                raise FX.FormulaProblem(f"“{f.label}” is sensitive in {record.app_name}, so Data Studio does not use it.")
            return FX.Out(_q(f.name), _formula_kind(f))
        try:
            out, _ = FX.compile(str(c.get("expression") or ""), resolve,
                                known=sorted({f.label for f in record.fields if not f.sensitive} | set(earlier) | set(params or {})))
        except FX.FormulaProblem as exc:
            raise QueryProblem(f"“{label}”: {exc}") from None
        done.append({"key": key, "label": label, "expression": str(c.get("expression")).strip(), "kind": out.kind})
    return done


def _formula_kind(f: Any) -> str:
    return {"money": "number", "number": "number", "date": "date", "time": "date", "flag": "flag"}.get(f.kind, "text")



def _term(cat: Catalogue, record: RecordType, name: Any) -> dict[str, Any]:
    """An agreed term by name, if it can stand in this report: the words, or a plain refusal."""
    terms = getattr(cat, "terms", None) or {}
    t = terms.get(str(name or "").strip().lower())
    if t is None:
        have = ", ".join(v["name"] for v in terms.values()) or "none yet"
        near = difflib.get_close_matches(str(name or "").lower(), list(terms), n=1, cutoff=0.6)
        raise QueryProblem(f"There is no agreed term “{name}”" + (f" — did you mean {terms[near[0]]['name']}?" if near
                                                                else f". Terms you have: {have}."))
    if t.get("record") and t["record"] != record.key:
        home = next((r for r in (cat.records() if hasattr(cat, "records") else []) if r.key == t["record"]), None)
        raise QueryProblem(f"“{t['name']}” is defined on {home.label if home else t['record']}"
                           + (f" ({home.app_name})" if home else "") + f", not on {record.label}.")
    return t


def term_kind(t: dict[str, Any]) -> str:
    """records (picks records) | number (works out a value) | rate (one number over another) | words (only a meaning)."""
    if isinstance(t.get("rate"), dict):
        return "rate"
    if isinstance(t.get("measure"), dict):
        return "number"
    if t.get("where"):
        return "records"
    return "words"


def _number_spec(cat: Catalogue, record: RecordType, t: dict[str, Any], cf: dict[str, "CalcField"]) -> dict[str, Any]:
    """A number term as what the SQL needs: how to add up, which field, and its own conditions."""
    agg = str(t["measure"].get("aggregation") or "count")
    if agg not in AGGREGATIONS:
        raise QueryProblem(f"“{t['name']}” adds up in a way Data Studio doesn’t know (“{agg}”).")
    f = None
    if agg != "count":
        f = _field(record, t["measure"].get("field"), purpose=f"work out “{t['name']}”", calcs=cf)
        if agg in ("sum", "avg", "median") and f.kind not in _NUMERIC:
            raise QueryProblem(f"“{t['name']}” adds up “{f.label}”, which is not a number.")
    return {"aggregation": agg, "field": f.name if f else None,
            "where": [_condition(record, x, cf) for x in t.get("where") or []]}


def _condition(record: RecordType, c: Any, cf: dict[str, CalcField]) -> dict[str, Any]:
    """One condition, made safe and complete, or a QueryProblem."""
    if isinstance(c, dict) and c.get("term"):
        raise QueryProblem("A term cannot be built from another term.")
    c = c if isinstance(c, dict) else {}
    f = _field(record, c.get("field"), purpose="filter on", calcs=cf)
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
    if op in ("is", "is_not") and f.kind == "flag":
        value = str(value).strip().lower() in ("true", "yes", "1")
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
    return {"field": f.name, "op": op, "value": value}


def _dimension(record: RecordType, d: Any, cf: dict[str, CalcField]) -> dict[str, Any]:
    """One grouping, checked: a date is grouped by a step (a month unless said), an amount is never grouped."""
    d = d if isinstance(d, dict) else {}
    f = _field(record, d.get("field"), purpose="group by", calcs=cf)
    bucket = d.get("bucket")
    if f.kind in _DATES:
        bucket = bucket if bucket in BUCKETS else "month"
    elif bucket:
        bucket = None
    if f.kind in _NUMERIC + ("file",) and not isinstance(f, CalcField):
        raise QueryProblem(f"Grouping by “{f.label}” would make one group per amount; "
                           "group by something like a status, a name or a date instead.")
    return {"field": f.name, "bucket": bucket}


#: The most levels a saved drill path goes through.
MAX_PATH = 4


def drill_path_of(record: RecordType, raw: Any, cf: dict[str, CalcField]) -> list[dict[str, Any]]:
    """A report's saved drill path, checked: the groupings a click goes down through, in order, each one a grouping
    this record can make. The same grouping twice is kept once; a date may come back finer (a year, then its months)."""
    if raw in (None, [], ""):
        return []
    if not isinstance(raw, list):
        raise QueryProblem("A drill path is a list of groupings, widest first.")
    out: list[dict[str, Any]] = []
    for d in raw[:MAX_PATH]:
        g = _dimension(record, d, cf)
        if g not in out:
            out.append(g)
    return out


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
    record._cat = cat          # so a field through a link (`carrierId.region`) can be read wherever a field is

    params = check_params(q.get("params"))
    calcs = check_calcs(record, q.get("calcs"), params)
    cf = {c["key"]: CalcField(c["key"], c["label"], c["kind"], c["expression"]) for c in calcs}

    # a list of records: these columns, in this order — no adding up
    columns = []
    if q.get("columns") and not q.get("measures") and not q.get("dimensions"):
        for name in list(q["columns"])[:MAX_COLUMNS]:
            f = _field(record, name, purpose="show", calcs=cf)
            if f.name not in columns:
                columns.append(f.name)

    measures, measure_where, rates = [], {}, {}
    for i, m in enumerate([] if columns else (q.get("measures") or [{"aggregation": "count"}])):
        m = m if isinstance(m, dict) else {}
        mkey = str(m.get("key") or f"m{i + 1}")
        if not _KEY.match(mkey):
            mkey = f"m{i + 1}"
        agg_term = None
        if m.get("term"):
            # a measure the organisation agreed ("Net revenue"): its definition is read now, never copied into the report
            t = _term(cat, record, m["term"])
            kind = term_kind(t)
            if kind == "rate":
                rates[mkey] = _rate_specs(cat, record, t, cf)
                measures.append({"key": mkey, "aggregation": "rate", "field": None, "term": t["name"]})
                continue
            if kind != "number":
                raise QueryProblem(f"“{t['name']}” is a way to pick records, not a number to work out." if kind == "records"
                                   else f"“{t['name']}” is words for people and the AI; it has no rule a report can apply. "
                                        "Ask a data owner to give it one.")
            agg_term = t["name"]
            m = {**m, "aggregation": t["measure"].get("aggregation"), "field": t["measure"].get("field"),
                 "as": m.get("as")}
            spec = _number_spec(cat, record, t, cf)
            if spec["where"]:
                measure_where[mkey] = spec["where"]
        agg = str((m or {}).get("aggregation") or "count")
        if agg not in AGGREGATIONS:
            raise QueryProblem(f"“{agg}” is not a way to add things up.")
        f = None
        if agg != "count":
            f = _field(record, m.get("field"), purpose="add up", calcs=cf)
            if agg in ("sum", "avg", "median") and f.kind not in _NUMERIC:
                raise QueryProblem(f"“{f.label}” is not a number, so it cannot be "
                                   f"{ {'sum': 'added up', 'avg': 'averaged', 'median': 'given a middle value'}[agg] }.")
            if agg in ("min", "max") and f.kind not in _NUMERIC + _DATES:
                raise QueryProblem(f"“{f.label}” has no smallest or largest.")
        shown_as = m.get("as") if m.get("as") in SHOWN_AS else None
        if shown_as == "share" and agg not in ("count", "sum", "distinct"):
            shown_as = None                 # a share of an average adds up to nothing
        over = None
        if shown_as == "moving_average":
            try:
                over = max(2, min(int(m.get("over") or 3), 12))
            except (TypeError, ValueError):
                raise QueryProblem("A moving average is over a number of steps, like 3.") from None
        measures.append({"key": mkey, "aggregation": agg, "field": f.name if f else None,
                         **({"as": shown_as} if shown_as else {}), **({"over": over} if over else {}),
                         **({"term": agg_term} if agg_term else {})})
    if len(measures) > 6:
        raise QueryProblem("A report shows at most six values at once.")

    matrix = not columns and q.get("show") == "matrix"
    deep = matrix or q.get("show") in DEEP
    dims = [_dimension(record, d, cf) for d in ([] if columns else (q.get("dimensions") or [])[:MATRIX_ROWS if deep else 2])]
    across = None
    if matrix and isinstance(q.get("across"), dict) and q["across"].get("field"):
        across = _dimension(record, q["across"], cf)
        if any(d["field"] == across["field"] and d["bucket"] == across["bucket"] for d in dims):
            raise QueryProblem("The grouping across is already one of the rows; pick another.")
    if matrix:
        if not dims:
            raise QueryProblem("A matrix needs a grouping for its rows, like the region or the month.")
        if any(m.get("as") for m in measures):
            raise QueryProblem("A matrix shows each value as it is, with its subtotals; take out the share or the running total.")
    if not dims and any(m.get("as") in SHOWN_AS[1:] for m in measures):
        raise QueryProblem("A running total, a moving average, a rank or a change runs along a grouping; "
                           "group by something first, like the month.")

    where, used_terms, said = [], {}, {}
    for c in q.get("where") or []:
        if isinstance(c, dict) and c.get("term"):
            t = _term(cat, record, c["term"])
            kind = term_kind(t)
            if kind != "records":
                raise QueryProblem(f"“{t['name']}” is a number, not a way to pick records." if kind in ("number", "rate")
                                   else f"“{t['name']}” is words for people and the AI; it has no rule a report can apply. "
                                        "Ask a data owner to give it one.")
            used_terms[t["name"]] = [_condition(record, x, cf) for x in t.get("where") or []]
            said[t["name"]] = str(t.get("definition") or "").strip()
            where.append({"term": t["name"]})
        else:
            where.append(_condition(record, c, cf))

    period = None
    p = q.get("period")
    if isinstance(p, dict) and p.get("field"):
        f = _field(record, p.get("field"), purpose="pick a period by", calcs=cf)
        if f.kind not in _DATES:
            raise QueryProblem(f"“{f.label}” is not a date, so it cannot set a period.")
        window = p.get("window") if p.get("window") in WINDOWS else None
        rng = p.get("range") if isinstance(p.get("range"), dict) else None
        if not window and not rng:
            window = "all"
        period = {"field": f.name, "window": window, "range": rng}

    as_at = _check_as_at(q.get("as_at"))
    compare = _check_compare(q.get("compare"), period, measures, dims, columns)
    if isinstance(compare, dict) and compare.get("as_at") and as_at and compare["as_at"] >= as_at:
        raise QueryProblem("Compare with a day before the one this report is as at.")
    if matrix and compare:
        raise QueryProblem("A matrix is not set beside an earlier period; take out the comparison, or show it as a table.")

    sort = q.get("sort") if isinstance(q.get("sort"), dict) else None
    keys = {m["key"] for m in measures} | {d["field"] for d in dims} | set(columns)
    if sort and sort.get("by") not in keys:
        sort = None
    limit = max(1, min(int(q.get("limit") or (LIST_LIMIT if columns else MAX_LIMIT if dims else 1)), MAX_LIMIT))
    show = "table" if columns and q.get("show") not in ("map", "custom", "gantt") else q.get("show") if q.get("show") in SHOWS else "auto"
    out = {"from": {"record": record.key}, "measures": measures, "dimensions": dims,
           "where": where, "period": period, "sort": sort, "limit": limit, "show": show}
    if across:
        out["across"] = across
    if show == "custom":
        from services.data_studio import visuals as V
        try:
            out["visual"] = V.clean(q.get("visual"))
        except V.VisualProblem as exc:
            raise QueryProblem(str(exc)) from exc
    rules = _check_rules(q.get("rules"), measures)
    if rules:
        out["rules"] = rules
    an = q.get("analyse")
    if isinstance(an, dict) and (an.get("trend") or an.get("forecast")) and not matrix:
        try:
            steps = max(0, min(int(an.get("forecast") or 0), 12))
        except (TypeError, ValueError):
            raise QueryProblem("A forecast is for a number of periods ahead, like 3.") from None
        out["analyse"] = {"trend": bool(an.get("trend")), "forecast": steps}
    path = drill_path_of(record, q.get("drill_path"), cf) if not columns else []
    if path:
        out["drill_path"] = path
    if calcs:
        out["calcs"] = calcs
    if params:
        out["params"] = params
    if columns:
        out["columns"] = columns
    if compare:
        out["compare"] = compare
    if as_at:
        out["as_at"] = as_at
    return Checked(record, out, used_terms, said, measure_where, rates)


def _rate_specs(cat: Catalogue, record: RecordType, t: dict[str, Any], cf: dict[str, "CalcField"]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The two number terms a rate divides, each as what the SQL needs. Both must be numbers on this record."""
    out = []
    for side in ("top", "bottom"):
        name = (t.get("rate") or {}).get(side)
        part = _term(cat, record, name)
        if term_kind(part) != "number":
            raise QueryProblem(f"“{t['name']}” divides “{part['name']}”, which is not a number.")
        out.append(_number_spec(cat, record, part, cf))
    return out[0], out[1]


def _figure(raw: Any) -> float | None:
    """A plain figure a person typed, or None; anything else is a QueryProblem."""
    if raw in (None, ""):
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        raise QueryProblem("A colour rule's figure is a number, like 50000.")
    try:
        v = float(raw)
    except ValueError:
        raise QueryProblem(f"“{raw}” is not a figure.") from None
    if v != v or v in (float("inf"), float("-inf")):
        raise QueryProblem("A colour rule's figure is a number, like 50000.")
    return v


def _check_rules(raw: Any, measures: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Colour rules: a value above or below a figure is shown good, as a warning, or bad."""
    if not raw:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_RULES:
        raise QueryProblem(f"A report has at most {MAX_RULES} colour rules.")
    keys = [m["key"] for m in measures]
    out = []
    for r in raw:
        r = r if isinstance(r, dict) else {}
        m = r.get("measure") or (keys[0] if keys else None)
        if m not in keys:
            raise QueryProblem("A colour rule colours one of the report's values.")
        if r.get("op") not in RULE_OPS:
            raise QueryProblem("A colour rule says above or below a figure.")
        if r.get("tone") not in TONES:
            raise QueryProblem("A colour rule shows a value as good, a warning or bad.")
        v = _figure(r.get("value"))
        if v is None:
            raise QueryProblem("A colour rule needs a figure.")
        out.append({"measure": m, "op": r["op"], "value": v, "tone": r["tone"]})
    return out


def tone_of(rules: list[dict[str, Any]], measure: str, v: Any) -> str | None:
    """The first rule a value meets: its tone."""
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return None
    for r in rules or []:
        if r["measure"] != measure:
            continue
        x = r["value"]
        if (r["op"] == "gt" and v > x) or (r["op"] == "gte" and v >= x) or (r["op"] == "lt" and v < x) \
                or (r["op"] == "lte" and v <= x):
            return r["tone"]
    return None


def _check_as_at(raw: Any) -> str | None:
    """A past day the records are read as at (plan 2026-12-27 part 3), as YYYY-MM-DD, or None for now."""
    if raw in (None, "", False):
        return None
    d = _date(raw)
    if d is None:
        raise QueryProblem("“As at” needs a day, like 2026-11-30.")
    if d >= dt.date.today():
        return None                      # today or later is now
    return d.isoformat()


def _check_compare(raw: Any, period: dict[str, Any] | None, measures: list[dict[str, Any]],
                   dims: list[dict[str, Any]], columns: list[str]) -> Any:
    """`"previous_period"`, `"last_year"`, `{"target": n}` or `{"as_at": day}`, or a QueryProblem saying what it
    needs."""
    if raw in (None, "", False):
        return None
    if columns or not measures:
        raise QueryProblem("Only a report that adds things up can be compared; a list of records cannot.")
    if isinstance(raw, dict) and "as_at" in raw:
        day = _check_as_at(raw.get("as_at"))
        if day is None:
            raise QueryProblem("Compare with how it was on a day before today, like 2026-11-30.")
        return {"as_at": day}
    if isinstance(raw, dict) and "target" in raw:
        try:
            target = float(raw["target"])
        except (TypeError, ValueError):
            raise QueryProblem("A target has to be a number.") from None
        if len(dims) > 1:
            # each group is measured against the same figure: with two groupings there is no one line to draw it as
            raise QueryProblem("A target is drawn against one grouping at most; take out the second grouping.")
        if len(measures) != 1:
            raise QueryProblem("A target is compared with one value; keep one value.")
        if target != target or abs(target) == float("inf"):
            raise QueryProblem("A target has to be a number.")
        return {"target": target}
    if raw not in COMPARES:
        raise QueryProblem("Compare with the previous period, the same period last year, or a target.")
    if not period or (period.get("window") in (None, "all") and not period.get("range")):
        raise QueryProblem("To compare with an earlier period, say which period this report is for "
                           "(for example last month).")
    return raw


def _add_months(d: dt.date, n: int) -> dt.date:
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    last = (dt.date(y + (m == 11), (m + 1) % 12 + 1, 1) - dt.timedelta(days=1)).day
    return dt.date(y, m + 1, min(d.day, last))


def _date(v: Any) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def current_period(p: dict[str, Any], today: dt.date | None = None) -> tuple[dt.date, dt.date]:
    """[from, to) a period object stands for; a QueryProblem when it has no start or no end."""
    lo, hi = window_range(p["window"], today) if p.get("window") else (None, None)
    rng = p.get("range") or {}
    lo, hi = _date(rng.get("from")) or lo, _date(rng.get("to")) or hi
    if lo is None or hi is None or hi <= lo:
        raise QueryProblem("To compare with an earlier period, the period needs a start and an end.")
    return lo, hi


def comparison_period(p: dict[str, Any], mode: str, today: dt.date | None = None) -> tuple[dt.date, dt.date, str]:
    """The earlier period to compare with — [from, to) and its name in words — cut to the same number
    of days when this one is still running, so a half-finished month is not set beside a whole one."""
    t = today or dt.date.today()
    lo, hi = current_period(p, t)
    window = p.get("window") if not (p.get("range") or {}).get("from") and not (p.get("range") or {}).get("to") else None
    def so_far(months: int) -> tuple[dt.date, dt.date]:
        # the same stretch so many months before: up to and with the day that matches the last day passed, never past
        # the start of this one (30 March is set beside all of February, not 1 to 28 February)
        return _add_months(lo, -months), min(_add_months(hi - dt.timedelta(days=1), -months) + dt.timedelta(days=1), lo)

    if window and window.endswith("_to_date") and (mode == "last_year" or window == "year_to_date"):
        (plo, phi), said = so_far(12), "the same stretch last year"
    elif mode == "last_year":
        plo, phi = _add_months(lo, -12), _add_months(hi, -12)
        said = "the same period last year"
    elif window == "month_to_date":
        (plo, phi), said = so_far(1), "the same days of the month before"
    elif window == "quarter_to_date":
        (plo, phi), said = so_far(3), "the same days of the quarter before"
    elif window == "last_quarter":
        plo, phi, said = _add_months(lo, -3), lo, "the quarter before"
    elif window == "last_12_months":
        plo, phi, said = _add_months(lo, -12), lo, "the twelve months before"
    elif window in ("this_month", "last_month"):
        plo, phi, said = _add_months(lo, -1), lo, "the month before"
    elif window == "this_quarter":
        plo, phi, said = _add_months(lo, -3), lo, "the quarter before"
    elif window in ("this_year", "last_year"):
        plo, phi, said = _add_months(lo, -12), lo, "the year before"
    elif window in ("this_week", "last_week"):
        plo, phi, said = lo - dt.timedelta(days=7), lo, "the week before"
    else:
        span = hi - lo
        plo, phi, said = lo - span, lo, "the period just before"
    if hi > t + dt.timedelta(days=1) and lo <= t:      # still running: only as many days as have passed
        elapsed = (t + dt.timedelta(days=1)) - lo
        phi = min(phi, plo + elapsed)
        said += f" ({elapsed.days} day{'s' if elapsed.days != 1 else ''} so far)"
    return plo, phi, said


def _pct(now: Any, before: Any) -> float | None:
    try:
        if now is None or before is None or float(before) == 0:
            return None
        return round((float(now) - float(before)) / abs(float(before)) * 100, 1)
    except (TypeError, ValueError):
        return None


def _with_comparison(org_id: Any, cat: Catalogue, checked: "Checked", allowed: Any, cols: list[dict[str, Any]],
                     rows: list[list[Any]], today: dt.date | None = None) -> tuple[list[dict[str, Any]], list[list[Any]], str]:
    """The report's columns and rows with the earlier period (or the target) beside each value, and what it was in words."""
    import duckdb

    cmp_ = checked.q["compare"]
    measures = [c for c in cols if c["role"] == "measure"]
    first_m = next(i for i, c in enumerate(cols) if c["role"] == "measure")
    if isinstance(cmp_, dict) and "target" in cmp_:
        target = cmp_["target"]
        extra = [{"key": f"{measures[0]['key']}__target", "label": "Target", "kind": measures[0]["kind"], "role": "compare"},
                 {"key": f"{measures[0]['key']}__change", "label": "Against the target", "kind": "percent", "role": "compare"}]
        out = [r + [target, _pct(r[first_m], target)] for r in rows]
        return cols + extra, out, f"compared with a target of {target:,.2f}".rstrip("0").rstrip(".")
    q2 = copy.deepcopy(checked.q)
    q2.pop("compare", None)
    if isinstance(cmp_, dict):
        # the same report, read as the copy held it at the end of an earlier day; the same dates, not moved with it
        day = dt.date.fromisoformat(cmp_["as_at"])
        p = checked.q.get("period")
        if p and p.get("window") not in (None, "all"):
            lo, hi = window_range(p["window"], as_of(checked.q) or today)
            q2["period"] = {"field": p["field"], "window": None, "range": {"from": lo and lo.isoformat(), "to": hi and hi.isoformat()}}
        q2["as_at"] = cmp_["as_at"]
        said = f"as it was on {day:%d %b %Y}"
        plo = phi = None
    else:
        plo, phi, said = comparison_period(checked.q["period"], cmp_, as_of(checked.q) or today)
        q2["period"] = {"field": checked.q["period"]["field"], "window": None, "range": {"from": plo.isoformat(), "to": phi.isoformat()}}
    c2 = Checked(checked.record, q2, checked.terms, checked.said, checked.measure_where, checked.rates)
    sql, params, _cols2, prep = compile_sql(org_id, cat, c2, allowed)
    con = duckdb.connect()
    try:
        register(con, prep)
        before = shown_as(checked.q, cols, [[_json(v) for v in r] for r in con.execute(sql, params).fetchall()])
    except duckdb.Error as exc:
        raise QueryProblem(said_plainly(exc, checked, cat)) from exc
    finally:
        con.close()
    dim_idx = [i for i, c in enumerate(cols) if c["role"] == "dimension"]
    stepped = any(cols[i].get("bucket") for i in dim_idx)
    m_idx = [i for i, c in enumerate(cols) if c["role"] == "measure"]

    def group(r: list[Any]) -> tuple:
        return tuple(r[i] for i in dim_idx if not cols[i].get("bucket"))

    if stepped:   # a series by day or month: the Nth step of this period beside the Nth step of the earlier one
        seen: dict[tuple, int] = {}
        prior: dict[tuple, list[list[Any]]] = {}
        for r in before:
            prior.setdefault(group(r), []).append(r)
        match = []
        for r in rows:
            g = group(r)
            n = seen.get(g, 0)
            seen[g] = n + 1
            match.append((prior.get(g) or [])[n] if n < len(prior.get(g) or []) else None)
    else:
        by_key = {tuple(r[i] for i in dim_idx): r for r in before}
        match = [by_key.get(tuple(r[i] for i in dim_idx)) for r in rows]
    extra = []
    for i in m_idx:
        extra.append({"key": f"{cols[i]['key']}__prev", "label": f"{cols[i]['label']} ({said})", "kind": cols[i]["kind"], "role": "compare"})
        extra.append({"key": f"{cols[i]['key']}__change", "label": f"{cols[i]['label']}: change", "kind": "percent", "role": "compare"})
    out = []
    for r, m in zip(rows, match):
        add: list[Any] = []
        for n, i in enumerate(m_idx):
            # nothing before: no records, no money, nobody — a count or a total is zero there, an average or a largest is not known
            prev = m[i] if m else (0 if checked.q["measures"][n]["aggregation"] in ("count", "sum", "distinct") else None)
            add += [prev, _pct(r[i], prev)]
        out.append(r + add)
    if plo is None:
        return cols + extra, out, f"compared with {said}"
    return cols + extra, out, f"compared with {said}: {plo:%d %b %Y} to {(phi - dt.timedelta(days=1)):%d %b %Y}"


# ── periods ────────────────────────────────────────────────────────────────

def as_of(q: dict[str, Any]) -> dt.date | None:
    """The day a report's "this month" or "last 7 days" counts from: its as-at day, or None for today."""
    return _date(q.get("as_at")) if q.get("as_at") else None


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
    if window == "last_quarter":
        e = dt.date(t.year, 3 * ((t.month - 1) // 3) + 1, 1)
        return _add_months(e, -3), e
    if window == "month_to_date":
        return month0, t + dt.timedelta(days=1)
    if window == "quarter_to_date":
        return dt.date(t.year, 3 * ((t.month - 1) // 3) + 1, 1), t + dt.timedelta(days=1)
    if window == "year_to_date":
        return dt.date(t.year, 1, 1), t + dt.timedelta(days=1)
    if window == "last_12_months":
        return _add_months(t, -12) + dt.timedelta(days=1), t + dt.timedelta(days=1)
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


def _kept(org_id: Any, record: RecordType, as_at: str) -> str:
    """One record type as Data Studio's copy held it at the end of `as_at` (the last day kept on or before it)."""
    day, file_day = store.history_day(org_id, record.app, record.table, as_at)
    if day is None:
        if file_day is None:
            raise QueryProblem(f"Data Studio has not kept any earlier days of {record.label} yet: it keeps one each "
                               "day from the first “Refresh data”.")
        raise QueryProblem(f"Data Studio has kept {record.label} since {dt.date.fromisoformat(file_day):%d %b %Y}; "
                           "pick that day or later.")
    return "read_parquet('" + store.history_ref(org_id, record.app, record.table, file_day).replace("'", "''") + "')"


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
    def __init__(self, org_id: Any, cat: Catalogue, record: RecordType, allowed: Any = None, q: dict[str, Any] | None = None):
        self.org_id, self.cat, self.record = org_id, cat, record
        self.q = q or {}
        self._calc_sql: dict[str, str] = {}
        self.joins: list[str] = []
        #: (alias of the row, link field) → alias of the row it points at, so each step is joined once
        self._linked: dict[tuple[str, str], str] = {}
        self.params: list[Any] = []
        #: `slices.Slice` (record key → ids it may read, or None for all); None reads every row.
        self.allowed = allowed
        #: id tables to register on the connection before the SQL runs.
        self.tables: dict[str, list[str]] = {}
        #: statements the connection runs first: a bucket store's secret, a live source's attach.
        self.setup: list[str] = list(store.duck_setup(org_id))

    def source(self, record: RecordType) -> str:
        """Where a record type's rows are read: the copy, the source itself when read live, or each part of a combined record."""
        if record.union:
            from services.data_studio import combined
            return combined.sql(self, record)
        if record.live:
            if self.q.get("as_at"):
                raise QueryProblem(f"{record.label} is read live from {record.app_name}, so Data Studio keeps no "
                                   "earlier days of it.")
            from services.data_studio import sources
            alias = "live_" + "".join(c for c in record.app if c.isalnum())
            stmts, ref = sources.adapter(record.live["kind"]).duck(record.live["cfg"], record.live["table"], alias)
            for st in stmts:
                if st not in self.setup:
                    self.setup.append(st)
            return f"(SELECT * FROM {ref})"
        if self.q.get("as_at"):
            try:
                return _kept(self.org_id, record, self.q["as_at"])
            except QueryProblem:
                if record.key == self.record.key:
                    raise
                # a record this one links to, kept only since later: its names as they are now, not no answer
                return _parquet(self.org_id, record)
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

    def field(self, name: str) -> Any:
        """A field of the record or one of the report's calculations."""
        return lookup(self.record, self.q, name)

    def col(self, f: Any) -> str:
        if isinstance(f, CalcField):
            return f"({self.calc(f)})"
        if isinstance(f, PathField):
            return self.through(f)
        if getattr(f, "virtual", False):
            return "t." + _q(f.via_mine)           # the value this record keeps that the link matches on
        return "t." + _q(f.name)

    def link(self, at: str, f: Field, target: RecordType) -> str:
        """The alias of `target`'s row that `f` (a field of the row at `at`) points at, joined once per step.

        One row per step, never more, so a count or a sum cannot grow by joining: a plain link reads the row whose id
        it holds; a confirmed cross-app link reads one row of the other app per shared value. Each joined record is
        read with the person's own row rules there: a row they may not see joins as nothing ("(none)")."""
        key = (at, f.name)
        if key in self._linked:
            return self._linked[key]
        alias = f"j{len(self.joins) + 1}"
        if f.virtual:
            theirs = f"lower(trim(CAST(s.{_q(f.via_theirs)} AS VARCHAR)))"
            limit = self.restrict("s", target)
            inner = (f"SELECT * FROM {self.source(target)} AS s WHERE {theirs} IS NOT NULL AND {theirs} <> ''"
                     + (f" AND {limit}" if limit else "")
                     + f" QUALIFY row_number() OVER (PARTITION BY {theirs} ORDER BY s.\"id\") = 1")
            self.joins.append(f"LEFT JOIN ({inner}) AS {alias} ON lower(trim(CAST({alias}.{_q(f.via_theirs)} AS VARCHAR))) "
                              f"= lower(trim(CAST({at}.{_q(f.via_mine)} AS VARCHAR)))")
        else:
            limit = self.restrict(alias, target)
            self.joins.append(f"LEFT JOIN {self.source(target)} AS {alias} "
                              f"ON CAST({alias}.\"id\" AS VARCHAR) = CAST({at}.{_q(f.name)} AS VARCHAR)"
                              + (f" AND {limit}" if limit else ""))
        self._linked[key] = alias
        return alias

    def through(self, p: "PathField") -> str:
        """A field reached through links, as SQL: the steps joined in order, then the field of the last row."""
        at = "t"
        for f, target in p.hops:
            at = self.link(at, f, target)
        return f"{at}.{_q(p.final.name)}"

    def calc(self, c: CalcField) -> str:
        """A calculation as SQL over this report's rows — read by `formula`, never run as written."""
        from services.data_studio import formula as FX

        if c.name in self._calc_sql:
            return self._calc_sql[c.name]
        names = _formula_names(self.record)
        earlier = {}
        for x in self.q.get("calcs") or []:
            if x["key"] == c.name:
                break
            earlier[x["label"].lower()] = CalcField(x["key"], x["label"], x["kind"], x["expression"])

        def resolve(name: str):
            n = name.lower()
            if n in earlier:
                return FX.Out(f"({self.calc(earlier[n])})", earlier[n].kind)
            f = names.get(n)
            if f is None:
                return _param_out(self.q.get("params") or {}, name)
            return FX.Out(self.shown(f) if f.kind == "link" else self.col(f), _formula_kind(f))
        out, _ = FX.compile(c.expression, resolve)
        self._calc_sql[c.name] = out.sql
        return out.sql

    def shown(self, f: Any) -> str:
        """The field as a person reads it: a link shows the linked row's label."""
        if f.kind == "link" and f.links_to:
            target = self.cat.record(f.links_to)
            lab = label_field(target) if target else None
            if target and lab:
                if isinstance(f, PathField):          # reached through links, and itself a link: one step further
                    at = "t"
                    for h, t in f.hops:
                        at = self.link(at, h, t)
                    alias = self.link(at, f.final, target)
                else:
                    alias = self.link("t", f, target)
                return f"COALESCE(CAST({alias}.{_q(lab.name)} AS VARCHAR), '(none)')"
        return self.col(f)

    def bucket(self, f: Any, bucket: str) -> str:
        c = f"CAST({self.col(f)} AS DATE)"
        if bucket == "quarter":
            return f"CAST(year({c}) AS VARCHAR) || '-Q' || CAST(quarter({c}) AS VARCHAR)"
        fmt = {"day": "%Y-%m-%d", "week": "%Y-%m-%d", "month": "%Y-%m", "year": "%Y"}[bucket]
        return f"strftime(date_trunc('{bucket}', {c}), '{fmt}')"

    def cond(self, c: dict[str, Any]) -> str:
        f = self.field(c["field"])
        op, v = c["op"], c["value"]
        col = self.shown(f) if f.kind == "link" else self.col(f)
        if op == "empty":
            return f"({col} IS NULL OR CAST({col} AS VARCHAR) = '')"
        if op == "not_empty":
            return f"({col} IS NOT NULL AND CAST({col} AS VARCHAR) <> '')"
        if op == "contains":
            self.params.append(f"%{v}%")
            return f"CAST({col} AS VARCHAR) ILIKE ?"
        if op in ("is", "is_not") and f.kind == "flag" and isinstance(v, bool):
            return f"COALESCE(CAST({col} AS BOOLEAN), FALSE) {'=' if op == 'is' else '<>'} {'TRUE' if v else 'FALSE'}"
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
        f = self.field(p["field"])
        lo, hi = window_range(p["window"], as_of(self.q)) if p.get("window") else (None, None)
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


def spread_of(checked: Checked) -> dict[str, Any] | None:
    """The value a histogram or a box plot spreads out — the first one worked out from a number field — or None when
    this report can't be drawn that way (it is then drawn the nearest way it can, and said). A histogram spreads one
    value over all the records; a box plot, over each group of one grouping. Neither is set beside an earlier period."""
    q = checked.q
    if q.get("show") not in SPREADS or q.get("columns") or q.get("compare"):
        return None
    if len(q["dimensions"]) > (0 if q["show"] == "histogram" else 1):
        return None
    for m in q["measures"]:
        if m.get("field") and m["aggregation"] in ("sum", "avg", "median", "min", "max") and not m.get("as") \
                and not checked.measure_where.get(m["key"]):
            f = lookup(checked.record, q, m["field"])
            if f is not None and f.kind in _NUMERIC:
                return m
    return None


def _spread_sql(s: "_Sql", checked: Checked, m: dict[str, Any]) -> tuple[str, list[Any], list[dict[str, Any]], dict[str, list[str]]]:
    """A histogram: each record's value put in one of a few equal bands of a round width (1, 2 or 5 of a power of
    ten), counted. A box plot: each group's smallest, lower quarter, middle, upper quarter and largest value. Both
    read every record the person may see, through the report's own conditions and period."""
    r, q = checked.record, checked.q
    f = s.field(m["field"])
    x = f"TRY_CAST({s.col(f)} AS DOUBLE)"
    name = f.label.lower()
    sel, cols = [f"{x} AS x"], []
    for d in q["dimensions"][:1]:
        fd = s.field(d["field"])
        sel.append(f"{s.bucket(fd, d['bucket']) if d['bucket'] else s.shown(fd)} AS d0")
        cols.append({"key": d["field"], "label": fd.label, "kind": "date" if d["bucket"] else fd.kind,
                     "bucket": d["bucket"], "role": "dimension"})
    conds = [s.cond(c) for c in checked.conditions()]
    if q["period"]:
        conds += s.period(q["period"])
    own = s.restrict("t", r)
    if own:
        conds.append(own)
    conds.append(f"{x} IS NOT NULL")
    inner = f"SELECT {', '.join(sel)} FROM {s.source(r)} AS t " + " ".join(s.joins) + " WHERE " + " AND ".join(conds)
    counted = {"key": "n", "label": measure_label(r, {"aggregation": "count"}), "kind": "number", "role": "measure",
               "aggregation": "count"}
    if q["show"] == "histogram":
        # the band width: the range over about log2(n)+1 bands (Sturges), rounded up to 1, 2 or 5 of a power of ten
        sql = (f"WITH v AS ({inner}), b AS (SELECT min(x) AS lo, max(x) AS hi, count(*) AS n FROM v), "
               f"k AS (SELECT lo, hi, CASE WHEN hi > lo THEN (hi - lo) / least({MAX_BINS}, greatest(5, ceil(log2(n) + 1))) END AS raw FROM b), "
               "w AS (SELECT lo, hi, CASE WHEN raw IS NULL THEN NULL ELSE pow(10, floor(log10(raw))) * CASE "
               "WHEN raw / pow(10, floor(log10(raw))) <= 1 THEN 1 WHEN raw / pow(10, floor(log10(raw))) <= 2 THEN 2 "
               "WHEN raw / pow(10, floor(log10(raw))) <= 5 THEN 5 ELSE 10 END END AS step FROM k), "
               "z AS (SELECT lo, hi, step, floor(lo / step) * step AS start FROM w) "
               "SELECT CASE WHEN z.step IS NULL THEN 0 ELSE least(CAST(floor((v.x - z.start) / z.step) AS BIGINT), "
               "greatest(CAST(ceil((z.hi - z.start) / z.step) AS BIGINT) - 1, 0)) END AS i, "
               "any_value(z.step) AS step, any_value(z.start) AS start, any_value(z.lo) AS lo, count(*) AS n "
               "FROM v, z GROUP BY i ORDER BY i")
        band = {"key": f.name, "label": f.label, "kind": "range", "of": f.kind, "role": "dimension", "bucket": None}
        return sql, s.params, [band, counted], {"tables": s.tables, "setup": s.setup}
    parts = (("min", "min(x)", f"Smallest {name}", "min"), ("q1", "quantile_cont(x, 0.25)", f"Lower quarter of {name}", "p25"),
             ("median", "median(x)", f"Middle {name}", "median"), ("q3", "quantile_cont(x, 0.75)", f"Upper quarter of {name}", "p75"),
             ("max", "max(x)", f"Largest {name}", "max"))
    out = ["d0"] if cols else []
    for part, expr, label, agg in parts:
        out.append(f"{expr} AS {_q(m['key'] + '__' + part)}")
        cols.append({"key": f"{m['key']}__{part}", "label": label, "kind": f.kind, "role": "measure", "aggregation": agg,
                     "spread": part})
    out.append("count(*) AS n")
    cols.append({**counted, "spread": "n"})
    sql = f"WITH v AS ({inner}) SELECT {', '.join(out)} FROM v"
    if q["dimensions"]:
        sql += " GROUP BY d0" + (" ORDER BY d0 ASC" if q["dimensions"][0]["bucket"] else f" ORDER BY {_q(m['key'] + '__median')} DESC NULLS LAST")
        sql += f" LIMIT {MAX_BOXES}"
    return sql, s.params, cols, {"tables": s.tables, "setup": s.setup}


def _short(v: float) -> str:
    """A band's edge as people write it: 1,500 or 0.25, never 0.30000000000000004."""
    v = round(v, 9)
    return f"{int(v):,}" if v == int(v) else f"{v:,.6f}".rstrip("0").rstrip(".")


def bins(cols: list[dict[str, Any]], raw: list[list[Any]]) -> list[list[Any]]:
    """A histogram's rows — one per band, empty ones kept, so the bars stand side by side — and each band's edges on
    its column, so a screen can say them in the field's own way (money, a number)."""
    if not raw:
        cols[0]["edges"] = []
        return []
    step, start, lo = raw[0][1], raw[0][2], raw[0][3]
    counts = {int(r[0]): int(r[4]) for r in raw}
    if step is None:                       # every value the same: one band, at that value
        cols[0]["edges"] = [[lo, lo]]
        return [[_short(lo), counts.get(0, 0)]]
    edges, rows = [], []
    for i in range(max(counts) + 1):
        a, b = round(start + i * step, 9), round(start + (i + 1) * step, 9)
        edges.append([a, b])
        rows.append([f"{_short(a)} to {_short(b)}", counts.get(i, 0)])
    cols[0]["edges"] = edges
    return rows


def compile_sql(org_id: Any, cat: Catalogue, checked: Checked, allowed: Any = None) -> tuple[str, list[Any], list[dict[str, Any]], dict[str, list[str]]]:
    """SQL, its parameters, the columns it returns, and the id tables it reads."""
    r, q = checked.record, checked.q
    s = _Sql(org_id, cat, r, allowed, q)
    spread = spread_of(checked)
    if spread is not None:
        return _spread_sql(s, checked, spread)
    select, cols, group = [], [], []
    for i, name in enumerate(q.get("columns") or []):
        f = s.field(name)
        select.append(f"{s.shown(f)} AS c{i}")
        cols.append({"key": name, "label": f.label, "kind": f.kind, "role": "column"})
    groupings = list(q["dimensions"]) + ([q["across"]] if q.get("across") else [])
    for i, d in enumerate(groupings):
        f = s.field(d["field"])
        expr = s.bucket(f, d["bucket"]) if d["bucket"] else s.shown(f)
        select.append(f"{expr} AS d{i}")
        group.append(f"d{i}")
        cols.append({"key": d["field"], "label": f.label, "kind": "date" if d["bucket"] else f.kind,
                     "bucket": d["bucket"], "role": "dimension", **({"across": True} if d is q.get("across") else {})})
    def added_up(agg: str, fname: str | None, where: list[dict[str, Any]]) -> str:
        f = s.field(fname) if fname else None
        expr = {"count": "count(*)", "distinct": f"count(DISTINCT {s.col(f)})" if f else "count(*)"}.get(agg)
        if expr is None:
            cast = "DOUBLE" if f.kind in _NUMERIC else "DATE"
            expr = f"{agg}(TRY_CAST({s.col(f)} AS {cast}))"
        if where:      # a number term's own conditions apply to that number only (the report's apply to every row)
            expr += " FILTER (WHERE " + " AND ".join(s.cond(c) for c in where) + ")"
        return expr

    for m in q["measures"]:
        f = s.field(m["field"]) if m["field"] else None
        bound = len(s.params)
        if m["aggregation"] == "rate":
            top, bottom = checked.rates[m["key"]]
            t_sql = added_up(top["aggregation"], top["field"], top["where"])
            b_sql = added_up(bottom["aggregation"], bottom["field"], bottom["where"])
            expr = f"round(100.0 * CAST({t_sql} AS DOUBLE) / NULLIF(CAST({b_sql} AS DOUBLE), 0), 1)"
        else:
            expr = added_up(m["aggregation"], m["field"], checked.measure_where.get(m["key"]) or [])
        if m.get("as") == "share":
            s.params.extend(s.params[bound:])      # the number is written twice below, so its conditions' values are bound twice
            expr = f"round(100.0 * {expr} / NULLIF(sum({expr}) OVER (), 0), 1)"
        select.append(f"{expr} AS {_q(m['key'])}")
        kind = "percent" if m.get("as") in ("share", "pct_change") or m["aggregation"] == "rate" else \
            "number" if m.get("as") == "rank" else \
            f.kind if f and m["aggregation"] in ("sum", "avg", "median", "min", "max") else "number"
        cols.append({"key": m["key"], "label": measure_label(r, m, q), "kind": kind, "role": "measure",
                     # how it was added up, so a printed total adds what can be added and leaves the rest
                     "aggregation": m["aggregation"], **({"as": m["as"]} if m.get("as") else {})})
    conds = [s.cond(c) for c in checked.conditions()]
    if q["period"]:
        conds += s.period(q["period"])
    own = s.restrict("t", r)
    if own:
        conds.append(own)
    matrix = q.get("show") == "matrix" and bool(group)
    if matrix:
        # which groupings a line was added up over: a bit per grouping, the first the highest (GROUPING in DuckDB)
        select.append(f"grouping({', '.join(group)}) AS _g")
    sql = f"SELECT {', '.join(select)} FROM {s.source(r)} AS t " + " ".join(s.joins)
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    if matrix:
        rows_g, across_g = group[:len(q["dimensions"])], group[len(q["dimensions"]):]
        sets = []
        for n in range(len(rows_g), -1, -1):        # every depth of the rows, each with and without the grouping across
            sets += [rows_g[:n] + across_g] + ([rows_g[:n]] if across_g else [])
        sql += " GROUP BY GROUPING SETS (" + ", ".join("(" + ", ".join(g) + ")" for g in sets) + ")"
        # the most added-up lines first, so a cut drops detail and never a total
        return sql + f" ORDER BY _g DESC LIMIT {MATRIX_LINES + 1}", s.params, cols, {"tables": s.tables, "setup": s.setup}
    if group:
        sql += " GROUP BY " + ", ".join(group)
    sort = q.get("sort")
    if sort:
        by = sort["by"]
        target = next((f"d{i}" for i, d in enumerate(q["dimensions"]) if d["field"] == by),
                      next((f"c{i}" for i, c in enumerate(q.get("columns") or []) if c == by), _q(by)))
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
    if not prep.get("setup"):
        lock_to_the_copy(con)


def lock_to_the_copy(con: Any) -> None:
    """A second wall behind the bound parameters: an answering connection may read the studio folder and nothing
    else. No file on this server (`read_text('/etc/…')`), no write (`COPY … TO`), no `ATTACH`, no extension — and it
    cannot be switched back on. (A connection that must reach a bucket or a live source has `setup`, and is not
    locked: it needs the network. Nothing a person types is ever put in SQL text either way.)"""
    from pathlib import Path

    here = store.root()
    allowed = sorted({str(here), str(Path(here).resolve())})
    con.execute("SET allowed_directories=[" + ", ".join("'" + a.replace("'", "''") + "'" for a in allowed) + "]")
    con.execute("SET enable_external_access=false")
    con.execute("SET lock_configuration=true")


#: The most rows a paged report prints (plan 2026-12-23 part G); a screen answer stops at MAX_LIMIT.
PAGED_MAX = 20_000


def run(org_id: Any, cat: Catalogue, q: dict[str, Any], *, allowed: Any = None, most: int | None = None) -> dict[str, Any]:
    """Answer a report object: columns, rows, the chart to draw, and how.
    `allowed` (a `slices.Slice`) limits every record read to the ids it names. `most` reads past the screen's limit,
    up to PAGED_MAX rows, for a paged report; the answer says when there were more (`cut`)."""
    import duckdb

    checked = check(cat, q)
    if most and checked.q.get("show") != "matrix":
        most = max(1, min(int(most), PAGED_MAX))
        checked.q["limit"] = most + 1           # one more than printed, to know whether there were more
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
    spread = spread_of(checked)
    if spread is not None and checked.q["show"] == "histogram":
        rows = bins(cols, rows)
    cut = bool(most) and checked.q.get("show") != "matrix" and len(rows) > int(most)
    if cut:
        rows = rows[:int(most)]
        checked.q["limit"] = int(most)
    grid = None
    if checked.q.get("show") == "matrix" and rows and len(rows[0]) > len(cols):
        grid = matrix_of(checked.q, cols, rows)
        rows = [r[:-1] for r in rows[:MATRIX_LINES] if r[-1] == 0]      # the detail, for a table and the exports
    rows = shown_as(checked.q, cols, rows)
    said = ""
    if checked.q.get("compare"):
        cols, rows, said = _with_comparison(org_id, cat, checked, allowed, cols, rows)
    can = fits(checked.q, cols, rows)
    if spread is not None:
        # a histogram or a box plot is offered beside every way the same report fits when it adds its value up
        import dataclasses
        added = dataclasses.replace(checked, q={**checked.q, "show": "auto"})
        plain = compile_sql(org_id, cat, added, allowed)[2]
        can = [checked.q["show"], *[k for k in fits(added.q, plain, [[None]] * (len(rows) if checked.q["dimensions"] else 1))
                                    if k != checked.q["show"]]]
    if checked.q.get("show") == "custom":
        can = ["custom", *can]           # a chart its author wrote fits what its author bound it to
    chart = pick_chart(checked.q, cols, rows)
    note = None
    if chart not in can:
        if checked.q.get("show") not in (None, "auto"):
            # asked for a way of drawing this answer can't be drawn in (its shape changed since): the one it fits, said
            note = f"It can't be drawn as {SHOW_WORDS.get(chart, chart)} now, so it is shown as {SHOW_WORDS.get(can[0], can[0])}."
        chart = can[0]
    out = {"query": checked.q, "columns": cols, "rows": rows, "chart": chart, "fits": can,
           "how": how(checked)[:-1] + (f", {said}" if said else "") + "."}
    if not checked.q.get("columns"):
        out["drill"] = drill_choices(checked.record, checked.q)
    if cut:
        out["cut"] = True
    if chart == "custom":
        from services.data_studio import visuals as V
        try:
            out["visual"] = V.bind(checked.q["visual"], cols)
        except V.VisualProblem as exc:
            raise QueryProblem(str(exc)) from exc
    from services.data_studio import analysis as AN
    seen = None if grid is not None or spread is not None else AN.analyse(checked.q, cols, rows, steps=(checked.q.get("analyse") or {}).get("forecast") or 0)
    if seen:
        out["analysis"] = seen
    if note:
        out["note"] = note
    if grid is not None:
        out["matrix"] = grid
        if grid["cut"] or grid["heads_cut"]:
            out["note"] = ("Only part of it is shown: " + ("the first " + f"{MATRIX_LINES:,}" + " lines" if grid["cut"] else "")
                           + (" and " if grid["cut"] and grid["heads_cut"] else "")
                           + (f"the {MATRIX_HEADS} largest columns" if grid["heads_cut"] else "")
                           + ". Filter it, or group by fewer things.")
    if chart in ("map", "regions") and not checked.q.get("columns") and not lat_lng(cols):
        # one place per group (a country): a bubble at its middle; nothing placed is said as a bar, never an empty map
        from services.data_studio import places

        out["map"] = places.locate(cols, rows)
        if not out["map"]["points"]:
            out["chart"] = next((c for c in can if c not in ("map", "regions")), "table")
    return out


def _num(v: Any) -> float | None:
    try:
        return None if v is None or isinstance(v, bool) else float(v)
    except (TypeError, ValueError):
        return None


def _along(how: str, vals: list[float | None], over: int) -> list[Any]:
    """One value shown another way, along the rows of one series in the order they are shown."""
    out: list[Any] = []
    if how == "running_total":
        run_ = 0.0
        for v in vals:
            run_ += v or 0.0
            out.append(round(run_, 6))
    elif how == "moving_average":
        for n in range(len(vals)):
            seen = [v for v in vals[max(0, n - over + 1):n + 1] if v is not None]
            out.append(round(sum(seen) / len(seen), 6) if seen else None)
    elif how == "rank":
        known = sorted((v for v in vals if v is not None), reverse=True)
        out = [None if v is None else known.index(v) + 1 for v in vals]
    elif how in ("change", "pct_change"):
        prev: float | None = None
        for n, v in enumerate(vals):
            if n == 0 or v is None or prev is None:
                out.append(None)
            else:
                out.append(round(v - prev, 6) if how == "change" else _pct(v, prev))
            prev = v
    return out


def shown_as(q: dict[str, Any], cols: list[dict[str, Any]], rows: list[list[Any]]) -> list[list[Any]]:
    """Each value asked to be shown as a running total, a moving average, a rank or a change, worked out along the
    first grouping in the order shown, separately for each value of the second (plan 2026-12-23 part C)."""
    m_idx = [i for i, c in enumerate(cols) if c.get("role") == "measure"]
    todo = [(i, m) for i, m in zip(m_idx, q.get("measures") or []) if m.get("as") in SHOWN_AS[1:]]
    if not todo or not rows:
        return rows
    rest = [i for i, c in enumerate(cols) if c.get("role") == "dimension"][1:]
    series: dict[tuple, list[int]] = {}
    for n, r in enumerate(rows):
        series.setdefault(tuple(r[i] for i in rest), []).append(n)
    out = [list(r) for r in rows]
    for i, m in todo:
        for members in series.values():
            for n, v in zip(members, _along(m["as"], [_num(rows[n][i]) for n in members], m.get("over") or 3)):
                out[n][i] = v
    return out


def matrix_of(q: dict[str, Any], cols: list[dict[str, Any]], raw: list[list[Any]]) -> dict[str, Any]:
    """A matrix from GROUPING SETS lines: the row groupings nested, a column per value across, a subtotal for every
    group above the deepest, a total per column and a grand total (plan 2026-12-23 part B)."""
    nd = len(q["dimensions"])
    has_across = bool(q.get("across"))
    k = nd + (1 if has_across else 0)
    meas = [c for c in cols if c.get("role") == "measure"]
    cut = len(raw) > MATRIX_LINES
    at: dict[tuple, dict[str, Any]] = {}
    for r in raw[:MATRIX_LINES]:
        g, vals = int(r[-1]), r[:-1]
        depth = next((j for j in range(nd) if g & (1 << (k - 1 - j))), nd)     # how many row groupings this line keeps
        whole = not has_across or bool(g & 1)
        line = at.setdefault((depth, tuple(vals[:depth])), {"cells": {}, "all": None})
        if whole:
            line["all"] = vals[k:]
        else:
            line["cells"][vals[nd]] = vals[k:]
    first = 0
    sort = q.get("sort") or {}
    m_keys = [c["key"] for c in meas]
    if sort.get("by") in m_keys:
        first = m_keys.index(sort["by"])

    def size(line: dict[str, Any] | None) -> float:
        v = _num(((line or {}).get("all") or [None] * len(meas))[first])
        return v if v is not None else float("-inf")

    grand = at.get((0, ()), {"cells": {}, "all": None})
    heads = list(grand["cells"])
    if has_across:
        a = q["across"]
        heads.sort(key=lambda h: (h is None, str(h)) if a.get("bucket") else (-(_num(grand["cells"][h][first]) or 0.0)))
    heads_cut = len(heads) > MATRIX_HEADS
    heads = heads[:MATRIX_HEADS]

    def children(depth: int, prefix: tuple) -> list[tuple]:
        kids = [key for (d, key) in at if d == depth + 1 and key[:depth] == prefix]
        dim = q["dimensions"][depth]
        if dim.get("bucket"):
            kids.sort(key=lambda key: (key[-1] is None, str(key[-1])))
        elif sort.get("by") == dim["field"]:
            kids.sort(key=lambda key: (key[-1] is None, str(key[-1])), reverse=sort.get("order") != "asc")
        else:
            kids.sort(key=lambda key: size(at.get((depth + 1, key))), reverse=sort.get("order") != "asc")
        return kids

    lines: list[dict[str, Any]] = []

    def walk(depth: int, prefix: tuple) -> None:
        for key in children(depth, prefix):
            line = at[(depth + 1, key)]
            lines.append({"at": list(key), "level": depth + 1, "total": depth + 1 < nd,
                          "cells": [line["cells"].get(h) for h in heads], "all": line["all"]})
            if depth + 1 < nd:
                walk(depth + 1, key)

    walk(0, ())
    return {"rows": cols[:nd], "across": cols[nd] if has_across else None, "values": meas, "heads": heads,
            "lines": lines, "grand": {"cells": [grand["cells"].get(h) for h in heads], "all": grand["all"]},
            "cut": cut, "heads_cut": heads_cut}


# ── drilling (plan 2026-12-22-data-studio-beyond.md part B) ────────────────

#: A date grouping drills to the next finer one. A week drills to its days.
FINER = {"year": "quarter", "quarter": "month", "month": "day", "week": "day"}
DRILLS = ("down", "records")
#: Drill-through shows the record's name, what the report grouped and added up, then a few more, at most this many.
RECORD_COLUMNS = 10


def bucket_range(bucket: str, value: Any) -> tuple[dt.date, dt.date] | None:
    """[from, to) of one date group as the engine writes it ("2026", "2026-Q1", "2026-03", "2026-03-09")."""
    v = str(value or "")
    try:
        if bucket == "year" and re.fullmatch(r"\d{4}", v):
            y = int(v)
            return dt.date(y, 1, 1), dt.date(y + 1, 1, 1)
        if bucket == "quarter":
            m = re.fullmatch(r"(\d{4})-Q([1-4])", v)
            if m:
                lo = dt.date(int(m[1]), 3 * (int(m[2]) - 1) + 1, 1)
                return lo, _add_months(lo, 3)
        if bucket == "month" and re.fullmatch(r"\d{4}-\d{2}", v):
            lo = dt.date.fromisoformat(v + "-01")
            return lo, _add_months(lo, 1)
        if bucket in ("week", "day"):
            lo = dt.date.fromisoformat(v[:10])
            return lo, lo + dt.timedelta(days=7 if bucket == "week" else 1)
    except ValueError:
        return None
    return None


#: The most groups one click names: a matrix cell's row groups and the column it sits in.
MAX_PICKED = MATRIX_ROWS + 1
_PLAIN = (str, int, float, bool)


def _picked(record: RecordType, q: dict[str, Any], at: Any, spread: dict[str, Any] | None = None) -> list[tuple[dict[str, Any], Any]]:
    """The groups a person clicked, each matched to the report's own grouping, or a QueryProblem. A group is one
    value; `values`, several that stand for the same thing (`US` and `United States` on a map); `range`, a band of a
    histogram ([from, to)) of the number it spreads (`spread`, its measure)."""
    if not isinstance(at, list) or not at or len(at) > MAX_PICKED:
        raise QueryProblem("Click a bar, a slice or a cell to drill into it.")
    groups = list(q["dimensions"]) + ([q["across"]] if q.get("across") else [])
    out = []
    for a in at:
        a = a if isinstance(a, dict) else {}
        if "range" in a:
            rng = a.get("range")
            if spread is None or a.get("field") != spread["field"] or not isinstance(rng, list) or len(rng) != 2 \
                    or not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in rng) or rng[0] > rng[1]:
                raise QueryProblem("That band is not one of this histogram's.")
            out.append(({"field": a["field"], "bucket": None, "range": True}, (rng[0], rng[1])))
            continue
        d = next((x for x in groups if x["field"] == a.get("field")), None)
        if d is None:
            raise QueryProblem("That point is not one of this report's groups.")
        if "values" in a:
            vs = a.get("values")
            if not isinstance(vs, list) or not vs or len(vs) > 20 or not all(v is None or isinstance(v, _PLAIN) for v in vs):
                raise QueryProblem("That point is not one of this report's groups.")
            out.append((d, vs if len(vs) > 1 else vs[0]))
            continue
        v = a.get("value")
        if v is not None and not isinstance(v, _PLAIN):
            raise QueryProblem("That point is not one of this report's groups.")
        out.append((d, v))
    if len({d["field"] for d, _ in out}) != len(out):
        raise QueryProblem("That point is not one of this report's groups.")
    return out


def _next_level(q: dict[str, Any], picked: list[tuple[dict[str, Any], Any]]) -> dict[str, Any] | None:
    """Where a plain click goes down to: the report's saved drill path, past the deepest level clicked; else the
    report's own next grouping when the clicked ones lead its groupings; else a date one step finer."""
    clicked = [d for d, _ in picked]
    path = q.get("drill_path") or []

    def reached(p: dict[str, Any]) -> bool:
        # a level is clicked when its grouping is, a date at that step or a finer one
        return any(d["field"] == p["field"] and not (p.get("bucket") and d.get("bucket") and _finer(d["bucket"], p["bucket"]))
                   for d in clicked)
    if path:
        at = max((i for i, p in enumerate(path) if reached(p)), default=-1)
        for p in path[at + 1:]:
            if not reached(p):
                return p
    dims = q["dimensions"]
    if len(clicked) < len(dims) and [d["field"] for d in dims[:len(clicked)]] == [d["field"] for d in clicked]:
        return dims[len(clicked)]                       # the clicked first groups, broken down by the next
    across = q.get("across")
    if across and across.get("bucket") in FINER and any(d is across for d in clicked):
        return {"field": across["field"], "bucket": FINER[across["bucket"]]}      # a matrix cell under a date: its finer steps
    dated = [d for d in clicked if d.get("bucket") in FINER]
    if dated and len(clicked) == len(dims) and dims and dims[0].get("bucket") in FINER:
        return {"field": dims[0]["field"], "bucket": FINER[dims[0]["bucket"]]}
    return None


_STEPS = ("year", "quarter", "month", "week", "day")
#: The most groupings offered to drill down by.
MAX_DRILL_BY = 40


def drill_choices(record: RecordType, q: dict[str, Any]) -> dict[str, Any]:
    """What a click on this report can be broken down by — every field of its record a report can group by, the
    sensitive ones never — and its saved drill path, each level with its label, so a screen can name them."""
    by = [{"field": f.name, "label": f.label, "kind": f.kind} for f in record.fields
          if not f.sensitive and f.kind in ("date", "time", "flag", "choice", "link", "text") and f.name != "id"]
    path = []
    for p in q.get("drill_path") or []:
        f = lookup(record, q, p["field"])
        path.append({**p, "label": f.label if f else p["field"]})
    return {"by": by[:MAX_DRILL_BY], "path": path}


def _finer(a: str, b: str) -> bool:
    """Whether date step `b` is finer than `a` (a month is finer than a year)."""
    return a in _STEPS and b in _STEPS and _STEPS.index(b) > _STEPS.index(a)


def drill(cat: Catalogue, q: dict[str, Any], at: Any, to: str, by: Any = None) -> dict[str, Any]:
    """The report a click drills to: `down` into the clicked group, broken down by `by` when the person picked a
    grouping, else by the report's saved drill path, its own next grouping or a date's finer step; or `records`, the
    records behind it. Conditions are only ever added, so a drill never shows more than the report it came from (a
    link's cut and a board's filters hold). Returns the checked report and its words."""
    if to not in DRILLS:
        raise QueryProblem("Drill down, or see the records behind it.")
    checked = check(cat, q)
    cq, r = checked.q, checked.record
    if cq.get("columns"):
        raise QueryProblem("This is already a list of records.")
    picked = _picked(r, cq, at, spread_of(checked) if cq.get("show") == "histogram" else None)
    adds: list[dict[str, Any]] = []
    words: list[str] = []
    for d, v in picked:
        f = lookup(r, cq, d["field"])
        if d.get("range"):
            lo, hi = v
            adds += [{"field": d["field"], "op": "is", "value": lo}] if lo == hi else \
                [{"field": d["field"], "op": "gte", "value": lo}, {"field": d["field"], "op": "lt", "value": hi}]
            words.append(f"{f.label if f else d['field']} {_short(lo)} to {_short(hi)}")
            continue
        if isinstance(v, list):
            adds.append({"field": d["field"], "op": "in", "value": v})
            words.append(f"{f.label if f else d['field']} {v[0]}")
            continue
        if d.get("bucket"):
            rng = bucket_range(d["bucket"], v)
            if rng is None:
                raise QueryProblem("That date group can't be read, so it can't be drilled into.")
            adds += [{"field": d["field"], "op": "gte", "value": rng[0].isoformat()},
                     {"field": d["field"], "op": "lt", "value": rng[1].isoformat()}]
        elif v is None or v == "" or (getattr(f, "kind", "") == "link" and v == "(none)"):
            adds.append({"field": d["field"], "op": "empty"})
        else:
            adds.append({"field": d["field"], "op": "is", "value": v})
        words.append(f"{f.label if f else d['field']} {v if v not in (None, '') else '(none)'}")
    where = list(cq["where"]) + adds
    said = ", ".join(words)
    base = {"from": cq["from"], "where": where, "period": cq["period"]}
    if cq.get("calcs"):
        base["calcs"] = cq["calcs"]
    if cq.get("as_at"):
        base["as_at"] = cq["as_at"]                 # a past day's number opens that day's records
    if to == "down":
        cf = {c["key"]: CalcField(c["key"], c["label"], c["kind"], c["expression"]) for c in cq.get("calcs") or []}
        if by not in (None, {}, ""):
            nd = _dimension(r, by, cf)
            for d, _ in picked:
                if d["field"] == nd["field"] and not (d.get("bucket") and nd.get("bucket") and _finer(d["bucket"], nd["bucket"])):
                    raise QueryProblem("That is the group you clicked; pick another way to break it down"
                                       + (", or a finer step of its dates." if d.get("bucket") else "."))
        else:
            nd = _next_level(cq, picked)
            if nd is None:
                raise QueryProblem("There is nothing finer to break this into. Pick what to break it down by, "
                                   "or see the records behind it.")
        new_dims = [{"field": nd["field"], "bucket": nd.get("bucket")}]
        keys = {m["key"] for m in cq["measures"]} | {d["field"] for d in new_dims}
        out = {**base, "measures": cq["measures"], "dimensions": new_dims,
               "sort": cq["sort"] if cq.get("sort") and cq["sort"].get("by") in keys else None,
               "limit": MAX_LIMIT, "show": "auto"}
        if cq.get("compare") and not (isinstance(cq["compare"], dict) and "target" in cq["compare"] and len(new_dims) > 1):
            out["compare"] = cq["compare"]
        if cq.get("rules"):
            out["rules"] = cq["rules"]
        if cq.get("drill_path"):
            out["drill_path"] = cq["drill_path"]            # the next click goes on down the same path
        new = check(cat, out).q
        d = new["dimensions"][0]
        nf = lookup(r, cq, d["field"])
        return {"query": new, "said": f"{said}, by {d['bucket'] if d.get('bucket') else (nf.label.lower() if nf else d['field'])}"}
    # the records behind it: the conditions of a number term stand too (its "Revenue" counts only paid orders)
    for m in cq["measures"][:1]:
        where += checked.measure_where.get(m["key"]) or []
    names: list[str] = []
    lab = label_field(r)
    for n in ([lab.name] if lab else []) + [d["field"] for d in cq["dimensions"]] + \
             [d["field"] for d, _ in picked if d.get("range") or d is cq.get("across")] + \
             [m["field"] for m in cq["measures"] if m.get("field")]:
        if n and n not in names:
            names.append(n)
    for f in r.fields:
        if len(names) >= RECORD_COLUMNS:
            break
        if not f.sensitive and f.kind not in ("id", "file") and f.name not in names and f.name != "id":
            names.append(f.name)
    date = next((n for n in names if getattr(lookup(r, cq, n), "kind", "") in _DATES), None)
    out = {**base, "where": where, "columns": names[:RECORD_COLUMNS], "show": "table",
           "sort": {"by": date, "order": "desc"} if date else None}
    return {"query": check(cat, out).q, "said": f"The records behind {said}"}


def records(org_id: Any, cat: Catalogue, record_key: str, *, allowed: Any = None, skip: int = 0,
            top: int = 1000) -> dict[str, Any]:
    """One record type's rows as an outside tool reads them (Studio keys, plan 2026-12-22 part 4): every field but the
    sensitive ones, a page at a time in a steady order, only the rows `allowed` lets the reader see."""
    import duckdb

    r = cat.record(record_key)
    if r is None:
        raise QueryProblem("That kind of record is not in Data Studio any more.")
    s = _Sql(org_id, cat, r, allowed)
    fields = [f for f in r.fields if not f.sensitive]
    if not fields:
        raise QueryProblem(f"{r.label} has no fields an outside tool may read.")
    top = max(1, min(int(top), 5000))
    sql = f"SELECT {', '.join('t.' + _q(f.name) for f in fields)} FROM {s.source(r)} AS t"
    own = s.restrict("t", r)
    if own:
        sql += " WHERE " + own
    order = "t.\"id\"" if any(f.name == "id" for f in r.fields) else "1"
    sql += f" ORDER BY {order} LIMIT {top + 1} OFFSET {max(0, int(skip))}"
    con = duckdb.connect()
    try:
        register(con, {"tables": s.tables, "setup": s.setup})
        raw = con.execute(sql).fetchall()
    except duckdb.Error as exc:
        raise QueryProblem("Something this reads has not been copied yet — press “Refresh data”.") from exc
    finally:
        con.close()
    return {"record": r, "fields": [{"name": f.name, "label": f.label, "kind": f.kind} for f in fields],
            "rows": [{f.name: _json(v) for f, v in zip(fields, row)} for row in raw[:top]], "more": len(raw) > top}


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


SHOW_WORDS = {"number": "one number", "kpi": "a number against its target", "bar": "bars", "line": "a line",
              "area": "an area", "donut": "a ring", "table": "a table", "stacked": "stacked bars",
              "combo": "bars with a line", "scatter": "dots", "funnel": "a funnel", "treemap": "blocks",
              "waterfall": "a waterfall", "heatmap": "a heat map", "map": "a map", "matrix": "a matrix",
              "custom": "a custom chart", "gauge": "a dial", "ring": "a progress ring",
              "bullet": "a bullet against its target", "cards": "number cards", "histogram": "a histogram",
              "boxplot": "a box plot", "sankey": "flows", "sunburst": "rings within rings", "tree": "a tree",
              "breakdown": "a breakdown tree", "graph": "a network", "calendar": "a calendar", "gantt": "a timeline",
              "regions": "a filled map", "wordcloud": "a word cloud"}


def lat_lng(cols: list[dict[str, Any]]) -> tuple[int, int] | None:
    """Which two columns are a latitude and a longitude, by their names."""
    def find(rx: re.Pattern) -> int | None:
        for i, c in enumerate(cols):
            if c.get("kind") in ("number", "money") or c.get("role") == "measure":
                if rx.search(str(c.get("field") or c.get("key") or "")) or rx.search(str(c.get("label") or "").split(" (")[0]) \
                        or rx.search(re.sub(r"^(Average|Middle|Smallest|Largest) ", "", str(c.get("label") or ""))):
                    return i
        return None
    a, b = find(_LAT), find(_LNG)
    return (a, b) if a is not None and b is not None and a != b else None


def fits(q: dict[str, Any], cols: list[dict[str, Any]], rows: list[list[Any]]) -> list[str]:
    """Every way this answer can be drawn so that the picture says something, the best first. A person is offered only
    these, so no one picks a ring of forty slices or a line through names."""
    dims = [c for c in cols if c.get("role") == "dimension"]
    meas = [c for c in cols if c.get("role") == "measure"]
    n = len(rows)
    out: list[str] = []
    target = any(c.get("role") == "compare" and str(c.get("key") or "").endswith("__target") for c in cols)
    dated = [m for m in meas if m.get("kind") in _DATES]
    counted = [m for m in meas if m.get("kind") not in _DATES]
    # a value worked out from a number field can be spread over its records instead (a histogram, a box plot)
    spreadable = any(m.get("aggregation") in ("sum", "avg", "median", "min", "max") and m.get("kind") in _NUMERIC
                     and not m.get("as") for m in meas) and not any(c.get("role") == "compare" for c in cols)
    if q.get("columns"):
        if lat_lng(cols):
            out.append("map")
        if len([c for c in cols if c.get("kind") in _DATES]) >= 2:
            out.append("gantt")         # a bar from the first date to the second, a line per record
        return out + ["table"]
    if not dims:
        if n == 1 and meas:
            if len(meas) == 1:
                out += ["number", "kpi", "gauge"]
                if target or meas[0].get("kind") == "percent":
                    out.append("ring")
            else:
                out += ["kpi", "cards"]
            if target:
                out.append("bullet")
            if spreadable:
                out += ["histogram", "boxplot"]
        return out + ["table"]
    timed = bool(dims[0].get("bucket"))
    if len(dims) == 1:
        if len(meas) == 1:
            if timed:
                out += ["line", "area", "bar", "waterfall"]
                if dims[0].get("bucket") == "day":
                    out.append("calendar")      # a square per day, coloured by its value
            else:
                out += ["bar"]
                if dims[0].get("kind") == "place" and n >= 1:
                    out += ["map", "regions"]   # a bubble per country (places.locate), or each country filled in
                if 2 <= n <= 6:
                    out.append("donut")
                if 2 <= n <= 12:
                    out.append("funnel")
                if n >= 2:
                    out += ["treemap", "waterfall", "breakdown", "tree"]
                if n >= 5 and dims[0].get("kind") in ("text", "choice", "link"):
                    out.append("wordcloud")
            if target and n <= MAX_BOXES:
                out.append("bullet")
            if spreadable and n <= MAX_BOXES:
                out.append("boxplot")
        elif len(meas) >= 2:
            if len(dated) >= 2:
                out.append("gantt")             # from the first date to the second, a bar per group
            if len(counted) >= 2:
                out += ["combo"] + (["scatter"] if n >= 3 else [])
            if lat_lng(cols):
                out.append("map")
    elif len(meas) == 1 and len(dims) >= 2:
        if len(dims) == 2:
            # the second grouping is the series: a line (or a band) each over time, else a stack per bar
            out += ["line", "area", "stacked", "heatmap"] if timed else ["stacked", "heatmap"]
        out += ["sankey", "sunburst", "breakdown", "tree"]
        if len(dims) == 2 and not timed and 2 <= n <= 400:
            out.append("graph")                 # each value a dot, each row a line between its two
    if not any(c.get("role") == "compare" for c in cols) and not any(m.get("as") for m in q.get("measures") or []):
        out.append("matrix")          # rows nested with subtotals: any grouping that adds up as it is
    out.append("table")
    return list(dict.fromkeys(out))


def pick_chart(q: dict[str, Any], cols: list[dict[str, Any]], rows: list[list[Any]]) -> str:
    """The chart for the shape (spec §3.4), unless the object asks for one."""
    if q.get("columns"):
        return q["show"] if q.get("show") in ("map", "custom") else "table"
    if q.get("show") and q["show"] != "auto":
        return q["show"]
    dims = [c for c in cols if c["role"] == "dimension"]
    shown = [c for c in cols if c["role"] != "compare"]
    if len([c for c in cols if c["role"] == "measure"]) > 1:
        return "table"
    if not dims:
        return "number" if len(rows) == 1 and len(shown) == 1 else "table"
    if dims[0].get("bucket"):
        return "line"
    if len(dims) == 1 and dims[0].get("kind") == "place" and len(rows) >= 2:
        return "map"            # places → map (spec §3.4)
    if len(dims) == 1 and not dims[0].get("bucket") and 2 <= len(rows) <= 6 \
            and any(c["role"] == "measure" and c["kind"] == "percent" for c in cols):
        return "donut"          # parts of a whole (spec §3.4): a share, a few categories
    if len(dims) == 1 and len(rows) <= 25:
        return "bar"
    return "table"


# ── words ──────────────────────────────────────────────────────────────────

def _as_label(m: dict[str, Any]) -> str:
    return {"share": " (% of all)", "running_total": " (running total)", "rank": " (rank)", "change": " (change)",
            "pct_change": " (% change)", "moving_average": f" ({m.get('over') or 3}-step average)"}.get(m.get("as") or "", "")


def measure_label(r: RecordType, m: dict[str, Any], q: dict[str, Any] | None = None) -> str:
    if m.get("term"):
        return f"{m['term']}{_as_label(m)}"
    f = lookup(r, q or {}, m["field"]) if m.get("field") else None
    name = f.label.lower() if f else ""
    text = {"count": f"Number of {r.label.lower()} records",
            "sum": f"Total {name}", "avg": f"Average {name}", "median": f"Middle {name}",
            "min": f"Smallest {name}", "max": f"Largest {name}",
            "distinct": f"Different {name}"}[m["aggregation"]].strip()
    return text + _as_label(m)


def _value(v: Any) -> str:
    if isinstance(v, list):
        return ", ".join(str(x) for x in v[:-1]) + (" or " if len(v) > 1 else "") + str(v[-1]) if v else "nothing"
    return f"“{v}”" if isinstance(v, str) else str(v)


def _as_words(m: dict[str, Any]) -> str:
    return {"share": " as a share of the whole", "running_total": " as a running total", "rank": " ranked from the largest",
            "change": " as the change from the one before", "pct_change": " as the % change from the one before",
            "moving_average": f" as an average of up to {m.get('over') or 3} steps"}.get(m.get("as") or "", "")


def how(checked: Checked) -> str:
    """What ran, in a sentence a person can check (spec §3.2)."""
    r, q = checked.record, checked.q
    verbs = []
    for m in q["measures"]:
        f = lookup(r, q, m["field"]) if m.get("field") else None
        label = f.label.lower() if f else ""
        if m.get("term"):
            verbs.append(f"worked out {m['term']} as your organisation agreed" + _as_words(m))
            continue
        verbs.append({"count": "counted the records", "sum": f"added up {label}", "avg": f"averaged {label}",
                      "median": f"took the middle value of {label}",
                      "min": f"took the smallest {label}", "max": f"took the largest {label}",
                      "distinct": f"counted the different values of {label}"}[m["aggregation"]]
                     + _as_words(m))
    if q.get("columns"):
        shown = [lookup(r, q, c).label for c in q["columns"]]
        text = f"I listed {', '.join(shown[:-1]) + ' and ' if len(shown) > 1 else ''}{shown[-1]} from {r.label} ({r.app_name})"
    else:
        text = "I " + " and ".join(verbs) + f" in {r.label} ({r.app_name})"
    conds = []
    for c in q["where"]:
        if c.get("term"):
            meaning = checked.said.get(c["term"])
            conds.append(f"it is “{c['term']}”" + (f" ({meaning.rstrip('.')})" if meaning else ""))
            continue
        f = lookup(r, q, c["field"])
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
        f = lookup(r, q, p["field"])
        if p.get("window") and p["window"] != "all":
            text += f", with {f.label.lower()} in {p['window'].replace('_', ' ')}"
        elif p.get("range"):
            rng = p["range"]
            text += f", with {f.label.lower()} from {rng.get('from') or 'the start'} to {rng.get('to') or 'today'}"
    if q["dimensions"]:
        parts = []
        for d in q["dimensions"]:
            f = lookup(r, q, d["field"])
            parts.append(f"{d['bucket']} of {f.label.lower()}" if d["bucket"] else f.label.lower())
        text += ", grouped by " + " and ".join(parts)
    if q.get("across"):
        a = q["across"]
        f = lookup(r, q, a["field"])
        text += f", with a column for each {a['bucket'] + ' of ' if a['bucket'] else ''}{f.label.lower()}"
    if q.get("show") == "matrix" and q["dimensions"]:
        text += ", with subtotals and a grand total"
    if q.get("as_at"):
        text += f", as the records were at the end of {dt.date.fromisoformat(q['as_at']):%d %b %Y}"
    for c in q.get("calcs") or []:
        text += f"; {c['label']} is {c['expression']}"
    used = [k for k in (q.get("params") or {}) if any(f"[{k.lower()}]" in c["expression"].lower() for c in q.get("calcs") or [])]
    if used:
        text += "; with " + " and ".join(f"{k} at {q['params'][k]:g}" for k in used)
    return text + "."
