"""Feeds: data moving from a source, through clean-up steps, to a destination
(spec §3.6, §9.2).

A feed's body:

    {"from": {"record": "<a dataset's or an app's record key>"},
     "steps": [{"kind": "split", "column": "Reported by", "separator": " ", "into": ["First", "Last"]}, ...],
     "to": {"kind": "app", "record": "<app record key>", "side": "test", "match_on": "consignmentNumber",
            "remove_missing": false}            # or {"kind": "dataset", "name": "Clean sales"}
     "mapping": {"<destination field>": "<column after the steps>"}}

Every step is a plain card with its rows before and after. Into an app, nothing
is written until the person has seen what will happen (new, changed, removed,
refused — and which of the app's workflows will fire); then each row is written
through the app's own door as the feed's owner, so the app's rules and
workflows apply as on a screen. Every run is a batch with Undo.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import time
from typing import Any, Callable

from sqlalchemy import select

from services.data_studio import catalogue as C
from services.data_studio import store

STEP_KINDS = {
    "keep_where": "Keep only rows where…", "rename": "Rename a column", "split": "Split a column",
    "join": "Join columns", "change_type": "Change a column's type", "convert_currency": "Convert a currency",
    "lookup": "Look up from another dataset", "dedupe": "Remove duplicates", "fill_empty": "Fill empty values",
    "calc": "Add a calculated column",
    # plan 2026-12-23 part D
    "replace": "Replace values", "unpivot": "Turn columns into rows", "group": "Group and add up",
    "append": "Add the rows of another dataset", "fill_down": "Fill down", "sort": "Sort the rows",
}
#: Ways a group step adds up a column.
GROUP_HOW = {"sum": "sum(TRY_CAST({c} AS DOUBLE))", "avg": "avg(TRY_CAST({c} AS DOUBLE))", "min": "min({c})", "max": "max({c})",
             "count": "count({c})", "distinct": "count(DISTINCT {c})"}
#: A step that needs the rows in the order they came: they carry their place while it runs.
ORDERED = ("fill_down",)
_ROW = "__row"
_FUNCS = {"round", "abs", "upper", "lower", "trim", "coalesce", "concat", "length", "least", "greatest",
          "date_diff", "date_trunc", "strftime", "year", "month", "day", "nullif", "cast", "as", "double",
          "varchar", "date", "integer", "and", "or", "not", "case", "when", "then", "else", "end", "is", "null",
          "true", "false"}


class FeedProblem(ValueError):
    """A step or a mapping that cannot run; the message says what to change."""


def _q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def arrow_of(result: Any) -> Any:
    """A DuckDB result as an Arrow table, on any DuckDB this server may have.
    `.arrow()` went in 2.0 (`to_arrow_table` came in 1.4), and `requirements.txt` lets either install:
    a server on 2.x failed every feed step with "no attribute 'arrow'" (2026-12-16)."""
    for name in ("to_arrow_table", "fetch_arrow_table", "arrow"):
        fn = getattr(result, name, None)
        if callable(fn):
            out = fn()
            return out.read_all() if hasattr(out, "read_all") else out
    raise RuntimeError("This DuckDB cannot hand back an Arrow table.")


def _cols(arrow: Any) -> list[str]:
    return list(arrow.column_names)


def _need_col(arrow: Any, col: str) -> None:
    if col not in arrow.column_names:
        raise FeedProblem(f"There is no column “{col}” at this step. Columns: {', '.join(arrow.column_names[:20])}.")


def check_expression(expr: str, columns: list[str]) -> str:
    """A calculated column's expression, allowed only to name columns, numbers,
    text in quotes, arithmetic and a short list of functions."""
    text = (expr or "").strip()
    if not text or len(text) > 500 or ";" in text or "--" in text or "/*" in text:
        raise FeedProblem("That calculation cannot be used.")
    stripped = re.sub(r"'(?:[^']|'')*'", "''", text)
    stripped = re.sub(r'"(?:[^"]|"")*"', lambda m: "" if m.group(0)[1:-1].replace('""', '"') in columns else "BAD", stripped)
    if "BAD" in stripped:
        raise FeedProblem("The calculation names a column that is not there.")
    for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", stripped):
        if word.lower() not in _FUNCS and word not in columns:
            raise FeedProblem(f"The calculation uses “{word}”, which is neither a column nor something it may use.")
    if re.search(r"[^A-Za-z0-9_\s+\-*/().,'<>=!%]", stripped):
        raise FeedProblem("The calculation has a character it may not use.")
    return text


def _step_sql(step: dict[str, Any], arrow: Any, lookup_ref: Callable[[str], str]) -> tuple[str, list[Any]]:
    k = step.get("kind")
    cols = _cols(arrow)
    if k == "keep_where":
        conds, params = [], []
        for c in step.get("where") or []:
            _need_col(arrow, c.get("column", ""))
            col, op, v = _q(c["column"]), c.get("op", "is"), c.get("value")
            if op == "empty":
                conds.append(f"({col} IS NULL OR CAST({col} AS VARCHAR) = '')")
            elif op == "not_empty":
                conds.append(f"({col} IS NOT NULL AND CAST({col} AS VARCHAR) <> '')")
            elif op in ("gt", "gte", "lt", "lte"):
                conds.append(f"TRY_CAST({col} AS DOUBLE) {dict(gt='>', gte='>=', lt='<', lte='<=')[op]} ?")
                params.append(float(v))
            elif op == "contains":
                conds.append(f"CAST({col} AS VARCHAR) ILIKE ?")
                params.append(f"%{v}%")
            else:
                conds.append(f"lower(CAST({col} AS VARCHAR)) {'<>' if op == 'is_not' else '='} lower(?)")
                params.append(str(v))
        return "SELECT * FROM src" + (" WHERE " + " AND ".join(conds) if conds else ""), params
    if k == "rename":
        _need_col(arrow, step.get("from", ""))
        to = str(step.get("to") or "").strip()
        if not to:
            raise FeedProblem("Say what to call the column.")
        return "SELECT " + ", ".join(f"{_q(c)} AS {_q(to)}" if c == step["from"] else _q(c) for c in cols) + " FROM src", []
    if k == "split":
        _need_col(arrow, step.get("column", ""))
        into = [str(x).strip() for x in step.get("into") or [] if str(x).strip()][:6]
        if len(into) < 2:
            raise FeedProblem("Name at least two columns to split into.")
        sep = str(step.get("separator") or " ")
        parts = [f"split_part(CAST({_q(step['column'])} AS VARCHAR), ?, {i + 1}) AS {_q(n)}" for i, n in enumerate(into)]
        if len(into) >= 2:  # the last part takes the rest ("Karin van Dijk" → Karin, van Dijk)
            parts[-1] = (f"array_to_string(list_slice(string_split(CAST({_q(step['column'])} AS VARCHAR), ?), {len(into)}, -1), ?) "
                         f"AS {_q(into[-1])}")
            return f"SELECT *, {', '.join(parts)} FROM src", [sep] * (len(into) - 1) + [sep, sep]
        return f"SELECT *, {', '.join(parts)} FROM src", [sep] * len(into)
    if k == "join":
        names = step.get("columns") or []
        for n in names:
            _need_col(arrow, n)
        into = str(step.get("into") or "").strip() or "joined"
        return (f"SELECT *, concat_ws(?, {', '.join('CAST(' + _q(n) + ' AS VARCHAR)' for n in names)}) AS {_q(into)} FROM src",
                [str(step.get("separator") if step.get("separator") is not None else " ")])
    if k == "change_type":
        _need_col(arrow, step.get("column", ""))
        to = {"number": "DOUBLE", "text": "VARCHAR", "date": "DATE", "flag": "BOOLEAN"}.get(step.get("to"))
        if not to:
            raise FeedProblem("Change to a number, text, a date or yes/no.")
        return f"SELECT * REPLACE (TRY_CAST({_q(step['column'])} AS {to}) AS {_q(step['column'])}) FROM src", []
    if k == "convert_currency":
        _need_col(arrow, step.get("column", ""))
        rate = float(step.get("rate") or 0)
        if rate <= 0:
            raise FeedProblem("Give the rate to convert at (for example 1.088 from EUR to USD).")
        return f"SELECT * REPLACE (round(TRY_CAST({_q(step['column'])} AS DOUBLE) * ?, 2) AS {_q(step['column'])}) FROM src", [rate]
    if k == "lookup":
        _need_col(arrow, step.get("column", ""))
        ref = lookup_ref(str(step.get("dataset") or ""))
        into = str(step.get("into") or step.get("take") or "").strip()
        return (f"SELECT src.*, lk.{_q(step['take'])} AS {_q(into)} FROM src LEFT JOIN "
                f"(SELECT DISTINCT ON ({_q(step['match'])}) * FROM {ref}) AS lk "
                f"ON lower(CAST(lk.{_q(step['match'])} AS VARCHAR)) = lower(CAST(src.{_q(step['column'])} AS VARCHAR))"), []
    if k == "dedupe":
        by = step.get("by") or []
        for n in by:
            _need_col(arrow, n)
        return (f"SELECT DISTINCT ON ({', '.join(_q(n) for n in by)}) * FROM src" if by else "SELECT DISTINCT * FROM src"), []
    if k == "fill_empty":
        _need_col(arrow, step.get("column", ""))
        return (f"SELECT * REPLACE (COALESCE(NULLIF(CAST({_q(step['column'])} AS VARCHAR), ''), ?) AS {_q(step['column'])}) FROM src",
                [str(step.get("value") or "")])
    if k == "calc":
        into = str(step.get("into") or "").strip()
        if not into:
            raise FeedProblem("Name the new column.")
        expr = check_expression(str(step.get("expression") or ""), cols)
        return f"SELECT *, ({expr}) AS {_q(into)} FROM src", []
    if k == "replace":
        _need_col(arrow, step.get("column", ""))
        col, find, put = _q(step["column"]), str(step.get("find") if step.get("find") is not None else ""), str(step.get("with") or "")
        if step.get("whole", True):
            # the whole value, any case: "N/A" → "" , "Untd Kingdom" → "United Kingdom"
            return (f"SELECT * REPLACE (CASE WHEN lower(trim(CAST({col} AS VARCHAR))) = lower(trim(?)) THEN ? "
                    f"ELSE CAST({col} AS VARCHAR) END AS {col}) FROM src"), [find, put]
        if not find:
            raise FeedProblem("Say what to replace.")
        return f"SELECT * REPLACE (replace(CAST({col} AS VARCHAR), ?, ?) AS {col}) FROM src", [find, put]
    if k == "unpivot":
        names = [str(n) for n in step.get("columns") or []]
        if not names:
            raise FeedProblem("Pick the columns to turn into rows, like Jan, Feb and Mar.")
        for n in names:
            _need_col(arrow, n)
        name_col = str(step.get("name") or "Attribute").strip() or "Attribute"
        value_col = str(step.get("value") or "Value").strip() or "Value"
        import pyarrow as pa
        numeric = all(pa.types.is_integer(arrow.schema.field(n).type) or pa.types.is_floating(arrow.schema.field(n).type)
                      or pa.types.is_decimal(arrow.schema.field(n).type) for n in names)
        cast = "DOUBLE" if numeric else "VARCHAR"      # one column holds them all, so one type
        inner = "SELECT * REPLACE (" + ", ".join(f"TRY_CAST({_q(n)} AS {cast}) AS {_q(n)}" for n in names) + ") FROM src"
        return (f"UNPIVOT ({inner}) ON {', '.join(_q(n) for n in names)} "
                f"INTO NAME {_q(name_col)} VALUE {_q(value_col)}"), []
    if k == "group":
        by = [str(n) for n in step.get("by") or []]
        for n in by:
            _need_col(arrow, n)
        adds = []
        for a in step.get("add") or []:
            how = str((a or {}).get("how") or "sum")
            if how not in GROUP_HOW:
                raise FeedProblem(f"“{how}” is not a way to add up; use sum, avg, min, max, count or distinct.")
            col = str(a.get("column") or "")
            if how == "count" and not col:
                expr = "count(*)"
            else:
                _need_col(arrow, col)
                expr = GROUP_HOW[how].format(c=_q(col))
            into = str(a.get("into") or (f"{how} of {col}" if col else "Count")).strip()
            adds.append(f"{expr} AS {_q(into)}")
        if not by and not adds:
            raise FeedProblem("Say what to group by and what to add up.")
        adds = adds or ["count(*) AS \"Count\""]
        select = ", ".join([_q(n) for n in by] + adds)
        return f"SELECT {select} FROM src" + (f" GROUP BY {', '.join(_q(n) for n in by)}" if by else ""), []
    if k == "append":
        ref = lookup_ref(str(step.get("dataset") or ""))
        # by name: a column the other one lacks is left empty, a column only it has is added
        return f"SELECT * FROM src UNION ALL BY NAME SELECT * FROM {ref}", []
    if k == "fill_down":
        names = [str(n) for n in (step.get("columns") or ([step["column"]] if step.get("column") else []))]
        if not names:
            raise FeedProblem("Pick the column to fill down.")
        for n in names:
            _need_col(arrow, n)
        filled = ", ".join(
            f"last_value(CASE WHEN {_q(n)} IS NULL OR CAST({_q(n)} AS VARCHAR) = '' THEN NULL ELSE {_q(n)} END IGNORE NULLS) "
            f"OVER (ORDER BY {_q(_ROW)} ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS {_q(n)}" for n in names)
        return f"SELECT * EXCLUDE ({_q(_ROW)}) REPLACE ({filled}) FROM src ORDER BY {_q(_ROW)}", []
    if k == "sort":
        by = step.get("by") or []
        parts = []
        for b in by[:6]:
            b = b if isinstance(b, dict) else {"column": b}
            _need_col(arrow, str(b.get("column") or ""))
            parts.append(f"{_q(b['column'])} {'DESC' if b.get('order') == 'desc' else 'ASC'} NULLS LAST")
        if not parts:
            raise FeedProblem("Say which column to sort by.")
        return f"SELECT * FROM src ORDER BY {', '.join(parts)}", []
    raise FeedProblem(f"“{k}” is not a step Data Studio knows.")


def _sample(arrow: Any, n: int = 3) -> list[dict[str, Any]]:
    from services.data_studio.query import _json
    return [{k: _json(v) for k, v in r.items()} for r in arrow.slice(0, n).to_pylist()]


def only_allowed(arrow: Any, ids: frozenset[str] | None, label: str = "these rows") -> Any:
    """The rows of `arrow` a person may read: all when `ids` is None, else those whose id is in `ids`. A table with
    no id column cannot be told apart row by row, so a person with row rules on it reads none of it."""
    if ids is None:
        return arrow
    if "id" not in arrow.column_names:
        raise FeedProblem(f"Row rules apply to {label}, and it has no id column to apply them by, so it can't be read here.")
    import pyarrow as pa
    import pyarrow.compute as pc
    return arrow.filter(pc.is_in(pc.cast(arrow["id"], pa.string()), value_set=pa.array(sorted(ids), type=pa.string())))


def apply_steps(org_id: Any, cat: C.Catalogue, arrow: Any, steps: list[dict[str, Any]],
                allowed: Any = None) -> tuple[Any, list[dict[str, Any]]]:
    """The table after every step, and each step's rows before and after. `allowed` (a `slices.Slice`) limits every
    dataset a lookup or an append reads to the rows its reader may see, as a report's would be."""
    import duckdb

    limits: dict[str, list[str]] = {}

    def lookup_ref(key: str) -> str:
        r = cat.record(key)
        if r is None or not store.has_table(org_id, r.app, r.table):
            raise FeedProblem("The dataset to look up from is not there (or has not been copied yet).")
        ref = "read_parquet('" + store.table_ref(org_id, r.app, r.table).replace("'", "''") + "')"
        ids = allowed.for_record(r.key) if allowed is not None else None
        if ids is None:
            return ref
        if not any(f.name == "id" for f in r.fields):
            raise FeedProblem(f"Row rules apply to {r.label}, and it has no id column to apply them by, so a feed can't read it.")
        name = f"allow_{len(limits) + 1}"
        limits[name] = sorted(ids)
        return f"(SELECT * FROM {ref} WHERE CAST(\"id\" AS VARCHAR) IN (SELECT id FROM {name}))"

    previews = []
    for i, step in enumerate(steps or []):
        sql, params = _step_sql(step, arrow, lookup_ref)
        con = duckdb.connect()
        try:
            for st in store.duck_setup(org_id):
                con.execute(st)
            if limits:
                import pyarrow as pa
                for name, ids in limits.items():
                    con.register(name, pa.table({"id": pa.array(ids, type=pa.string())}))
            if step.get("kind") in ORDERED:
                import pyarrow as pa
                con.register("src", arrow.append_column(_ROW, pa.array(range(arrow.num_rows), type=pa.int64())))
            else:
                con.register("src", arrow)
            after = arrow_of(con.execute(sql, params))
        except FeedProblem:
            raise
        except Exception as exc:  # noqa: BLE001
            raise FeedProblem(f"Step {i + 1} ({STEP_KINDS.get(step.get('kind'), step.get('kind'))}) could not run: "
                              f"{str(exc).splitlines()[0][:160]}") from exc
        finally:
            con.close()
        previews.append({"step": i + 1, "kind": step.get("kind"), "rows_before": arrow.num_rows, "rows_after": after.num_rows,
                         "before": _sample(arrow), "after": _sample(after), "columns": after.column_names})
        arrow = after
    return arrow, previews


# ── matching the source's columns to the destination's fields ──────────────

def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower()).removesuffix("id") or (s or "").lower()


def suggest_mapping(columns: list[str], dest: C.RecordType, complete: Callable[..., str] | None = None,
                    samples: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Destination field → column. Same words first; the AI only for the rest."""
    fields = [f for f in dest.fields if f.kind != "id" and not f.sensitive and not f.virtual]
    mapping: dict[str, str] = {}
    by_norm = {_norm(c): c for c in columns}
    for f in fields:
        for cand in (_norm(f.name), _norm(f.label), _norm(f.column)):
            if cand in by_norm and by_norm[cand] not in mapping.values():
                mapping[f.name] = by_norm[cand]
                break
    left_fields = [f for f in fields if f.name not in mapping]
    left_cols = [c for c in columns if c not in mapping.values()]
    if complete and left_fields and left_cols:
        brief = {"fields": [{"name": f.name, "label": f.label, "kind": f.kind, "choices": f.choices[:10]} for f in left_fields],
                 "columns": left_cols, "sample": (samples or [])[:3]}
        try:
            reply = complete(system="Match each destination field to the source column that holds the same thing. "
                                    "Reply with ONE JSON object {\"<field name>\": \"<column>\"}; leave out a field "
                                    "with no clear match. Each column at most once.",
                             messages=[{"role": "user", "content": json.dumps(brief, default=str)}], max_tokens=800)
            got = json.loads(reply[reply.index("{"): reply.rindex("}") + 1])
            for fname, col in got.items():
                if fname in {f.name for f in left_fields} and col in left_cols and col not in mapping.values():
                    mapping[fname] = col
        except Exception:  # noqa: BLE001 — the person matches the rest by hand
            pass
    need = [f.name for f in fields if f.name not in mapping and f.required]
    return {"mapping": mapping, "matched": len(mapping), "need_you": need,
            "unused_columns": [c for c in columns if c not in mapping.values()]}


# ── what will happen ───────────────────────────────────────────────────────

def same_choice(a: Any, b: Any) -> bool:
    """IN_PROGRESS, "In progress" and in-progress are one choice: Data Studio shows the first as the second."""
    norm = lambda x: re.sub(r"[\s_\-]+", "", str(x or "")).lower()  # noqa: E731
    return norm(a) == norm(b)


def _valid(f: C.Field, v: Any) -> str | None:
    """Why a value cannot go into a field, or None."""
    if v is None or v == "":
        return f"{f.label} is required." if f.required else None
    if f.kind in ("money", "number"):
        try:
            float(str(v).replace(",", ""))
        except ValueError:
            return f"{f.label} must be a number (got “{v}”)."
    if f.kind == "choice" and f.choices and str(v) not in f.choices:
        match = next((c for c in f.choices if same_choice(c, v)), None)
        if match is None:
            return f"{f.label} must be one of {', '.join(f.choices[:8])} (got “{v}”)."
    if f.kind in ("date", "time"):
        try:
            dt.date.fromisoformat(str(v)[:10])
        except ValueError:
            return f"{f.label} must be a date (got “{v}”)."
    return None


def _shape(f: C.Field, v: Any) -> Any:
    if v is None or v == "":
        return None
    if f.kind in ("money", "number"):
        return float(str(v).replace(",", ""))
    if f.kind == "choice" and f.choices:
        return next((c for c in f.choices if same_choice(c, v)), v)
    if f.kind in ("date",):
        return str(v)[:10]
    return v


def workflows_that_fire(doc: dict[str, Any] | None, dest: C.RecordType) -> dict[str, list[str]]:
    """The app's workflows a create or a change of this record type sets off (its db_change triggers)."""
    out: dict[str, list[str]] = {"created": [], "updated": [], "deleted": []}
    for w in (doc or {}).get("workflows") or []:
        t = w.get("trigger") or {}
        if t.get("kind") == "db_change" and str(t.get("entity")) == dest.entity_id:
            on = str(t.get("on") or "updated")
            out.setdefault(on, []).append(str(w.get("name") or w.get("id")))
    return out


def plan(org_id: Any, cat: C.Catalogue, body: dict[str, Any], arrow: Any) -> dict[str, Any]:
    """What a run would do, row by row, against the destination's latest copy."""
    to = body.get("to") or {}
    if to.get("kind") in ("dataset", "outside"):
        return {"new": arrow.num_rows, "changed": 0, "removed": 0, "refused": [], "rows": [], "to": to.get("kind")}
    dest = cat.record(str(to.get("record") or ""))
    if dest is None:
        raise FeedProblem("Pick where the rows go.")
    mapping = body.get("mapping") or {}
    for fname, col in mapping.items():
        if dest.field(fname) is None:
            raise FeedProblem(f"{dest.label} has no field “{fname}”.")
        _need_col(arrow, col)
    match_on = to.get("match_on")
    if not match_on or match_on not in mapping:
        raise FeedProblem("Say what makes a row the same record (for example the same consignment number), and match that field.")
    existing: dict[str, dict[str, Any]] = {}
    if store.has_table(org_id, dest.app, dest.table):
        for r in store.read_table(org_id, dest.app, dest.table).to_pylist():
            if r.get(match_on) not in (None, ""):
                existing[str(r[match_on]).lower()] = r
    from services.data_studio.query import _json as js

    rows, refused, seen = [], [], set()
    new = changed = 0
    for i, src in enumerate(arrow.to_pylist()):
        src = {k: js(v) for k, v in src.items()}
        out, why = {}, []
        for fname, col in mapping.items():
            f = dest.field(fname)
            problem = _valid(f, src.get(col))
            if problem:
                why.append(problem)
            else:
                out[fname] = _shape(f, src.get(col))
        key = str(out.get(match_on) or "").lower()
        if not key:
            why.append(f"{dest.field(match_on).label} is empty.")
        if why:
            refused.append({"row": {k: src.get(k) for k in list(src)[:12]}, "reason": " ".join(dict.fromkeys(why))})
            continue
        if key in seen:
            refused.append({"row": {k: src.get(k) for k in list(src)[:12]}, "reason": "The same record appears twice in this run."})
            continue
        seen.add(key)
        before = existing.get(key)
        if before is None:
            rows.append({"action": "create", "data": out})
            new += 1
        else:
            diff = {k: v for k, v in out.items() if str(before.get(k)) != str(v) and not (before.get(k) in (None, "") and v in (None, ""))}
            if diff:
                rows.append({"action": "update", "id": str(before.get("id")), "data": diff,
                             "before": {k: js(before.get(k)) for k in diff}})
                changed += 1
    removed = []
    if to.get("remove_missing"):
        for key, r in existing.items():
            if key not in seen:
                removed.append({"action": "delete", "id": str(r.get("id")), "before": {k: js(r.get(k)) for k in mapping}})
    # A required field nothing is matched to is the app's to decide: it may fill
    # it itself (a created-at time, a default). Said, never guessed: if the app
    # does not, it refuses those rows when they are written, in its own words.
    unmatched = [f.label for f in dest.fields if f.required and f.kind != "id" and not f.sensitive and not f.virtual and f.name not in mapping]
    warnings = [f"Nothing is matched to {', '.join(unmatched)}. {dest.app_name} may fill "
                f"{'it' if len(unmatched) == 1 else 'them'} itself; if not, it will refuse the rows when they are written."] if unmatched else []
    return {"new": new, "changed": changed, "removed": len(removed), "refused": refused, "rows": rows + removed,
            "to": dest.key, "warnings": warnings}


def sample_changes(dest: C.RecordType, p: dict[str, Any], limit: int = 25,
                   may_read: frozenset[str] | None = None) -> dict[str, Any]:
    """The first rows of a plan as a person reads them: which record, and each field from what it is now to what it
    would become. Nothing is written; this is the plan, said row by row. A record the person may not read (outside
    `may_read`, when given) is counted, never shown: its values now are not theirs to see."""
    if may_read is not None:
        p = {**p, "rows": [r for r in p.get("rows") or [] if r["action"] == "create" or str(r.get("id")) in may_read]}
    def label(name: str) -> str:
        f = dest.field(name)
        return f.label if f else name

    out = []
    for r in (p.get("rows") or [])[:limit]:
        if r["action"] == "create":
            out.append({"action": "create", "fields": [{"field": label(k), "after": v} for k, v in (r.get("data") or {}).items()]})
        elif r["action"] == "update":
            out.append({"action": "update", "fields": [{"field": label(k), "before": (r.get("before") or {}).get(k), "after": v}
                                                       for k, v in (r.get("data") or {}).items()]})
        else:
            out.append({"action": "delete", "fields": [{"field": label(k), "before": v} for k, v in (r.get("before") or {}).items()]})
    return {"changes": out, "changes_more": max(0, len(p.get("rows") or []) - limit)}


async def write(db: Any, org_id: Any, project: Any, dest: C.RecordType, side: str, email: str, plan_: dict[str, Any],
                run: Any) -> dict[str, Any]:
    """Each planned row through the app's door, as `email`; batches kept for Undo."""
    from models.data_studio import StudioBatch, StudioSetAside
    from services.data_studio import door

    done = {"new": 0, "changed": 0, "removed": 0, "refused": 0}
    for row in plan_["rows"]:
        op = {"create": "create", "update": "update", "delete": "delete"}[row["action"]]
        try:
            got = await door.call(db, project, side, op=op, email=email, entity=dest.table, id=row.get("id"), data=row.get("data"))
        except door.DoorShut as exc:
            raise FeedProblem(str(exc)) from exc
        if got.get("error") in ("no_account", "cannot_sign_in"):
            raise FeedProblem(f"The feed's owner ({email}) has no account in {project.name} that can sign in, so nothing was written.")
        status, body = int(got.get("status") or 500), got.get("body")
        if status >= 400:
            msg = (body.get("error") or {}).get("message") if isinstance(body, dict) and isinstance(body.get("error"), dict) else None
            db.add(StudioSetAside(run_id=run.id, row=row.get("data") or row.get("before") or {},
                                  reason=f"{project.name} refused it: {msg or ('answered ' + str(status))}"))
            done["refused"] += 1
            continue
        rid = str((body or {}).get("id") or row.get("id") or "") if isinstance(body, dict) else str(row.get("id") or "")
        db.add(StudioBatch(run_id=run.id, app=dest.app, record=dest.table, row_id=rid,
                           action={"create": "created", "update": "changed", "delete": "removed"}[row["action"]],
                           before=row.get("before"), after=row.get("data")))
        done[{"create": "new", "update": "changed", "delete": "removed"}[row["action"]]] += 1
    return done


async def undo(db: Any, org_id: Any, project: Any, side: str, email: str, run: Any) -> dict[str, Any]:
    """Put back what one run changed: remove what it added, restore what it
    changed, add back what it removed — but never over a row someone changed
    since; those are named instead."""
    from sqlalchemy import select

    from models.data_studio import StudioBatch
    from services.data_studio import door

    rows = (await db.execute(select(StudioBatch).where(StudioBatch.run_id == run.id))).scalars().all()
    put_back, skipped = 0, []
    for b in reversed(rows):
        if b.action in ("created", "changed"):
            now = await door.call(db, project, side, op="get", email=email, entity=b.record, id=b.row_id)
            current = now.get("body") if isinstance(now, dict) else None
            if int(now.get("status") or 0) == 200 and isinstance(current, dict) and b.after:
                if any(str(current.get(k)) != str(v) for k, v in (b.after or {}).items()):
                    skipped.append(b.row_id)
                    continue
        if b.action == "created":
            got = await door.call(db, project, side, op="delete", email=email, entity=b.record, id=b.row_id)
        elif b.action == "changed":
            got = await door.call(db, project, side, op="update", email=email, entity=b.record, id=b.row_id, data=b.before or {})
        else:
            got = await door.call(db, project, side, op="create", email=email, entity=b.record, data=b.before or {})
        if int(got.get("status") or 500) < 400:
            put_back += 1
        else:
            skipped.append(b.row_id)
    return {"put_back": put_back, "skipped": skipped}


async def run_scheduled(db: Any, sched: Any) -> str:
    """A feed's scheduled run (the clock calls this)."""
    from models.data_studio import StudioItem
    from routers.data_studio_feeds import run_feed

    item = await db.get(StudioItem, sched.item_id)
    if item is None or item.deleted_at is not None:
        sched.enabled = False
        return "Stopped: the feed was deleted."
    out = await run_feed(db, item.org_id, item, by_user_id=item.owner_id, dry_run=False)
    return out.get("message") or "Ran."


def source_digest(org_id: Any, cat: C.Catalogue, record_key: str) -> str | None:
    """What the copy of this feed's source held at the last copy, or None when it was never recorded (a source read live)."""
    from services.data_studio import store

    r = cat.record(record_key)
    if r is None or r.live:
        return None
    return (((store.manifest(org_id).get("apps") or {}).get(r.app) or {}).get("tables") or {}).get(r.table, {}).get("digest")


async def run_on_changes(org_id: Any) -> list[dict[str, Any]]:
    """After a copy of the apps' data: run each feed set to "run when the app's data changes" whose source now holds
    something other than what it held when the feed last ran. A feed seen for the first time only notes what the source
    holds (turning the choice on never writes anything by itself). One run per feed per copy, so a feed whose own output
    feeds its source cannot run away."""
    from database import async_session
    from models.data_studio import StudioItem
    from routers.data_studio_feeds import run_feed
    from services.data_studio import runner as R

    ran: list[dict[str, Any]] = []
    async with async_session() as db:
        feeds = (await db.execute(select(StudioItem).where(StudioItem.org_id == org_id, StudioItem.kind == "feed",
                                                           StudioItem.deleted_at.is_(None)))).scalars().all()
        todo = [f for f in feeds if (f.body or {}).get("on_change") and not (f.body or {}).get("paused")]
        if not todo:
            return ran
        ctx = await R.context(db, org_id)
        for f in todo:
            b = dict(f.body or {})
            now = source_digest(org_id, ctx.cat, (b.get("from") or {}).get("record") or "")
            if now is None:
                continue
            seen = (b.get("seen") or {}).get("digest")
            if seen == now:
                continue
            if seen is None:
                f.body = {**b, "seen": {"digest": now, "at": time.time()}}
                await db.commit()
                continue
            out = await run_feed(db, org_id, f, by_user_id=f.owner_id, dry_run=False)
            await db.refresh(f)
            if out.get("status") == "done":
                f.body = {**(f.body or {}), "seen": {"digest": now, "at": time.time()}}
            ran.append({"feed": str(f.id), "status": out.get("status"), "message": out.get("message")})
            await db.commit()
    return ran


# ── the AI: a step from words ──────────────────────────────────────────────

STEP_SYSTEM = """You turn what a person wants done to a table into ONE clean-up step.
Reply with ONE JSON object, one of:
{"kind":"keep_where","where":[{"column":"<col>","op":"is|is_not|contains|gt|gte|lt|lte|empty|not_empty","value":...}]}
{"kind":"rename","from":"<col>","to":"<new name>"}
{"kind":"split","column":"<col>","separator":" ","into":["<a>","<b>"]}
{"kind":"join","columns":["<col>","<col>"],"separator":" ","into":"<new>"}
{"kind":"change_type","column":"<col>","to":"number|text|date|flag"}
{"kind":"convert_currency","column":"<col>","rate":<number>,"note":"EUR to USD"}
{"kind":"dedupe","by":["<col>"]}
{"kind":"fill_empty","column":"<col>","value":"..."}
{"kind":"calc","into":"<new>","expression":"<arithmetic on \\"quoted column names\\">"}
{"kind":"replace","column":"<col>","find":"<value>","with":"<value>","whole":true}   (whole false: replace the text wherever it appears)
{"kind":"unpivot","columns":["<col>","<col>"],"name":"<column for the old column names>","value":"<column for their values>"}
{"kind":"group","by":["<col>"],"add":[{"column":"<col>","how":"sum|avg|min|max|count|distinct","into":"<new name>"}]}
{"kind":"append","dataset":"<a dataset's key from the list>"}
{"kind":"fill_down","columns":["<col>"]}
{"kind":"sort","by":[{"column":"<col>","order":"asc|desc"}]}
Use only column names given, exactly; a dataset only by a key from the list. For a currency rate you do not know, ask by replying {"ask":"<question>"}."""


def step_from_words(words: str, columns: list[str], complete: Callable[..., str] | None = None,
                    datasets: list[dict[str, str]] | None = None) -> dict[str, Any]:
    if complete is None:
        from services import llm_client
        complete = llm_client.complete
    sets = f"\nDatasets: {json.dumps(datasets[:60])}" if datasets else ""
    reply = complete(system=STEP_SYSTEM, messages=[{"role": "user", "content":
                     f"Columns: {json.dumps(columns)}{sets}\nWhat to do: {(words or '')[:400]}"}], max_tokens=600)
    try:
        got = json.loads(reply[reply.index("{"): reply.rindex("}") + 1])
    except ValueError:
        return {"ask": "I could not turn that into a step — say it another way?"}
    if got.get("ask"):
        return {"ask": str(got["ask"])[:300]}
    if got.get("kind") not in STEP_KINDS:
        return {"ask": "I could not turn that into a step — say it another way?"}
    if got["kind"] == "calc":
        try:
            check_expression(str(got.get("expression") or ""), columns)
        except FeedProblem as exc:
            return {"ask": str(exc)}
    if got["kind"] in ("append", "lookup") and got.get("dataset") not in {d.get("key") for d in datasets or []}:
        return {"ask": "Which dataset should its rows come from?"}
    return {"step": got}
