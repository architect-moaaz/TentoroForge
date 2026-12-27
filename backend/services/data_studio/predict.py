"""What goes with an outcome, and which records are likely to have it (plan 2026-12-27, parts 6 and 4).

A person names an outcome on a kind of record — a value a field can have ("Status is Cancelled", "Paid late is
yes"), or a number ("Spend") — and Data Studio, by code over the records they may read (never a model of words):

- drivers:  for each field, the values that go with the outcome far more or less than usual ("When Tier is Bronze,
            45% are cancelled: 2.3× the usual 20%"), and the few groups of records where it is most common (a small
            decision tree, its branches said as conditions). Each names its records, to open them.
- predict:  learns from records whose outcome is known and scores the ones still open, each with the fields that
            raise it most; first it says how good that is on records it did not learn from, against a plain guess,
            and leaves out a field that gives the answer away (one filled in only after the outcome).

Only the copy is read; the app is not changed. A sensitive field is never used.
"""
from __future__ import annotations

import datetime as dt
import math
from typing import Any

from services.data_studio import query as Q
from services.data_studio.catalogue import Catalogue, Field, RecordType

MAX_ROWS = 50_000
MAX_VALUES = 30          # the most values a field is split into; the rest are "another value"
MIN_KNOWN = 30
MIN_EACH = 8
MAX_IDS = 2000
OTHER = "(another value)"
EMPTY = "(empty)"


class PredictProblem(ValueError):
    """What can't be worked out, in words."""


# ── reading the records ───────────────────────────────────────────────────

def _record(cat: Catalogue, key: str) -> RecordType:
    r = cat.record(key)
    if r is None:
        raise PredictProblem("There is no such record type in your data.")
    return r


def outcome_of(r: RecordType, raw: Any) -> dict[str, Any]:
    """`{"field", "kind": "yes_no" | "number", "is"?, "open", "label", "words"}` from what the person named. `open`:
    the values that mean not decided yet ("Open"), so a record with one is not learned from but predicted for."""
    raw = raw if isinstance(raw, dict) else {}
    f = r.field(str(raw.get("field") or ""))
    if f is None or f.sensitive or f.virtual or f.kind in ("id", "file"):
        raise PredictProblem(f"Pick a field of {r.label} to understand.")
    if f.kind in ("number", "money", "percent") and raw.get("is") in (None, ""):
        return {"field": f.name, "kind": "number", "label": f.label, "words": f.label}
    if f.kind == "flag":
        want = raw.get("is", True)
        want = want if isinstance(want, bool) else str(want).strip().lower() in ("true", "yes", "1")
        return {"field": f.name, "kind": "yes_no", "is": want, "label": f.label,
                "words": f"{f.label} is {'yes' if want else 'no'}"}
    if raw.get("is") in (None, ""):
        raise PredictProblem(f"Say which {f.label.lower()} to understand, like “{(f.choices or ['…'])[0]}”.")
    value = str(raw["is"])
    if f.kind == "choice" and f.choices:
        norm = lambda x: "".join(str(x).lower().split()).replace("_", "").replace("-", "")  # noqa: E731
        hit = next((c for c in f.choices if norm(c) == norm(value)), None)
        if hit is None:
            raise PredictProblem(f"“{value}” is not a {f.label.lower()}; it can be {', '.join(f.choices[:10])}.")
        value = hit
    still = []
    for v in raw.get("open") or []:
        hit = next((c for c in (f.choices or []) if norm(c) == norm(v)), None) if f.kind == "choice" and f.choices else str(v)
        if hit is None:
            raise PredictProblem(f"“{v}” is not a {f.label.lower()}.")
        if hit == value:
            raise PredictProblem(f"{value} can't be both the outcome and not decided yet.")
        still.append(hit)
    return {"field": f.name, "kind": "yes_no", "is": value, "open": still, "label": f.label,
            "words": f"{f.label} is {value}"}


def _usable(r: RecordType, f: Field, out: dict[str, Any], skip: set[str]) -> bool:
    return (not f.sensitive and not f.virtual and f.kind not in ("id", "file") and f.name != "id"
            and f.name != out["field"] and f.name not in skip)


def _read(org_id: Any, cat: Catalogue, r: RecordType, out: dict[str, Any], where: list[dict[str, Any]] | None,
          allowed: Any, skip: set[str], using: list[str] | None = None) -> tuple[list[Field], list[list[Any]], list[str]]:
    """(the fields read, a row per record — the outcome first, then each field as shown, links by name — and their
    ids), over only the person's rows that meet `where`, at most MAX_ROWS of them in a steady order."""
    import duckdb

    try:
        checked = Q.check(cat, {"from": {"record": r.key}, "where": where or []})
    except Q.QueryProblem as exc:
        raise PredictProblem(str(exc)) from exc
    s = Q._Sql(org_id, cat, r, allowed)
    con = duckdb.connect()
    try:
        Q.register(con, {"tables": {}, "setup": s.setup})
        have = {c[0] for c in con.execute(f"DESCRIBE SELECT * FROM {s.source(r)}").fetchall()}
    except (duckdb.Error, Q.QueryProblem) as exc:
        raise PredictProblem(f"{r.label} has not been copied yet; refresh the data.") from exc
    finally:
        con.close()
    if out["field"] not in have:
        raise PredictProblem(f"{out['label']} has not been copied yet; refresh the data.")
    fields = [f for f in r.fields if f.name in have and _usable(r, f, out, skip)
              and (using is None or f.name in using)]
    o = r.field(out["field"])
    select = [s.shown(o) if o.kind == "link" else f"t.{Q._q(o.name)}"] + [s.shown(f) for f in fields]
    conds = [s.cond(c) for c in checked.conditions()]
    own = s.restrict("t", r)
    if own:
        conds.append(own)
    sql = (f"SELECT {', '.join(select)}, CAST(t.\"id\" AS VARCHAR) FROM {s.source(r)} AS t " + " ".join(s.joins)
           + (" WHERE " + " AND ".join(conds) if conds else "")
           + f" ORDER BY hash(CAST(t.\"id\" AS VARCHAR)) LIMIT {MAX_ROWS}")
    con = duckdb.connect()
    try:
        Q.register(con, {"tables": s.tables, "setup": s.setup})
        got = con.execute(sql, s.params).fetchall()
    except duckdb.Error as exc:
        raise PredictProblem("Those records could not be read just now; refresh the data and try again.") from exc
    finally:
        con.close()
    return fields, [list(x[:-1]) for x in got], [x[-1] for x in got]


def _target(out: dict[str, Any], v: Any) -> float | None:
    """The outcome of one record: 1 or 0, or the number; None when not known."""
    if out["kind"] == "number":
        try:
            return None if v is None else float(v)
        except (TypeError, ValueError):
            return None
    if v is None or (isinstance(v, str) and not v.strip()):
        return None if out["is"] is not True and out["is"] is not False else 0.0
    if any(str(v).strip().lower() == str(o).lower() for o in out.get("open") or []):
        return None
    if isinstance(out["is"], bool):
        return 1.0 if (str(v).lower() in ("true", "1", "yes")) == out["is"] else 0.0
    return 1.0 if str(v).strip().lower() == str(out["is"]).strip().lower() else 0.0


# ── turning fields into columns ───────────────────────────────────────────

class _Col:
    """One field as the model reads it: a number (a date as days before today), or one of its common values."""

    def __init__(self, f: Field, values: list[Any], today: dt.date):
        self.f, self.today = f, today
        self.numeric = f.kind in ("number", "money", "percent", "date", "time")
        if self.numeric:
            self.levels: list[str] = []
            return
        counts: dict[str, int] = {}
        for v in values:
            k = self._key(v)
            counts[k] = counts.get(k, 0) + 1
        self.levels = [k for k, _ in sorted(counts.items(), key=lambda kv: -kv[1])][:MAX_VALUES]

    @staticmethod
    def _key(v: Any) -> str:
        if v is None or (isinstance(v, str) and not v.strip()):
            return EMPTY
        if isinstance(v, bool):
            return "yes" if v else "no"
        return str(v)

    def number(self, v: Any) -> float:
        if v is None:
            return math.nan
        if self.f.kind in ("date", "time"):
            try:
                d = v if isinstance(v, dt.date) else dt.date.fromisoformat(str(v)[:10])
                d = d.date() if isinstance(d, dt.datetime) else d
                return float((self.today - d).days)
            except ValueError:
                return math.nan
        try:
            return float(v)
        except (TypeError, ValueError):
            return math.nan

    def value(self, v: Any) -> str:
        k = self._key(v)
        return k if k in self.levels else OTHER

    def code(self, v: Any) -> float:
        k = self.value(v)
        return float(self.levels.index(k)) if k in self.levels else float(len(self.levels))

    def encode(self, v: Any) -> float:
        return self.number(v) if self.numeric else self.code(v)

    def words(self, v: Any) -> str:
        """"Tier is Bronze", "Spend is 40", "Joined 300 days ago"."""
        if self.numeric:
            n = self.number(v)
            if math.isnan(n):
                return f"{self.f.label} is empty"
            if self.f.kind in ("date", "time"):
                return f"{self.f.label} {int(n):,} days ago" if n >= 0 else f"{self.f.label} in {int(-n):,} days"
            return f"{self.f.label} is {_fig(n)}"
        k = self.value(v)
        return f"{self.f.label} is {'empty' if k == EMPTY else 'not one of the usual' if k == OTHER else k}"


def _fig(v: float) -> str:
    return f"{v:,.0f}" if abs(v) >= 100 or float(v).is_integer() else f"{v:,.2f}"


def _columns(fields: list[Field], rows: list[list[Any]], today: dt.date) -> list[_Col]:
    """The fields worth reading: a text field only when it repeats like a choice (not a name or an email)."""
    out = []
    n = max(1, len(rows))
    for j, f in enumerate(fields, start=1):
        values = [r[j] for r in rows]
        if f.kind == "text":
            distinct = len({str(v) for v in values if v is not None})
            if distinct > MAX_VALUES or distinct > 0.5 * n:
                continue
        col = _Col(f, values, today)
        if not col.numeric and len(col.levels) < 2:
            continue                     # one value only: nothing to tell records apart by
        if col.numeric and len({v for v in values if v is not None}) < 2:
            continue
        out.append((j, col))
    return out


def _gives_away(out: dict[str, Any], cols: list[tuple[int, "_Col"]], rows: list[list[Any]], ys: list[float]) -> list["_Col"]:
    """The fields that on their own tell the outcome almost exactly on records held back: filled in only once it
    happened (a cancelled date, a refund reason), so they explain nothing and would predict nothing ahead of it."""
    import numpy as np
    from sklearn.tree import DecisionTreeClassifier, DecisionTreeRegressor

    y = np.array(ys)
    order = np.random.default_rng(7).permutation(len(rows))
    held, learn = order[: max(MIN_EACH, len(rows) // 4)], order[max(MIN_EACH, len(rows) // 4):]
    if out["kind"] == "yes_no" and (len(set(y[held])) < 2 or len(set(y[learn])) < 2):
        return []
    found = []
    for j, c in cols:
        x = np.array([[c.encode(r[j])] for r in rows], dtype=float)
        x = np.where(np.isnan(x), -1e12, x)
        if out["kind"] == "yes_no":
            m = DecisionTreeClassifier(max_depth=4, min_samples_leaf=3, random_state=7).fit(x[learn], y[learn])
            p = m.predict_proba(x[held])[:, 1]
            if float(((p >= 0.5) == (y[held] >= 0.5)).mean()) >= 0.98:
                found.append(c)
        else:
            m = DecisionTreeRegressor(max_depth=6, min_samples_leaf=3, random_state=7).fit(x[learn], y[learn])
            ss = float(((y[held] - y[held].mean()) ** 2).sum()) or 1e-9
            if 1 - float(((y[held] - m.predict(x[held])) ** 2).sum()) / ss >= 0.98:
                found.append(c)
    return found


def _left_out_words(gone: list["_Col"]) -> list[str]:
    return [f"Left out {c.f.label}: on its own it tells the outcome almost exactly, so it is most likely filled in "
            "only once the outcome has happened." for c in gone]


# ── part 6: what goes with it ─────────────────────────────────────────────

def _quartiles(xs: list[float]) -> list[float]:
    s = sorted(x for x in xs if not math.isnan(x))
    if len(s) < 8:
        return []
    cuts = sorted({s[int(len(s) * q)] for q in (0.25, 0.5, 0.75)})
    return [c for c in cuts if s[0] < c <= s[-1]]


def _band(col: _Col, cuts: list[float], v: Any) -> tuple[int, str]:
    n = col.number(v)
    if math.isnan(n):
        return -1, f"{col.f.label} is empty"
    i = sum(1 for c in cuts if n >= c)
    unit = (lambda x: f"{int(x):,} days ago") if col.f.kind in ("date", "time") else _fig
    is_ = "" if col.f.kind in ("date", "time") else " is"
    if i == 0:
        said = f"{col.f.label}{is_} under {unit(cuts[0])}" if is_ else f"{col.f.label} less than {unit(cuts[0])}"
    elif i == len(cuts):
        said = f"{col.f.label}{is_} {unit(cuts[-1])} or more" if is_ else f"{col.f.label} {unit(cuts[-1])} or longer"
    else:
        said = f"{col.f.label}{is_} {unit(cuts[i - 1])} to {unit(cuts[i])}"
    return i, said


def drivers(org_id: Any, cat: Catalogue, key: str, outcome: Any, *, where: list[dict[str, Any]] | None = None,
            allowed: Any = None, today: dt.date | None = None) -> dict[str, Any]:
    """What goes with an outcome: per field, the values with it far more (or less) than usual, and the groups of
    records where it is most common — each with its records."""
    today = today or dt.date.today()
    r = _record(cat, key)
    out = outcome_of(r, outcome)
    skip = {c.get("field") for c in where or [] if isinstance(c, dict)}
    fields, rows, ids = _read(org_id, cat, r, out, where, allowed, skip)
    ys = [_target(out, x[0]) for x in rows]
    keep = [i for i, y in enumerate(ys) if y is not None]
    if len(keep) < MIN_KNOWN:
        raise PredictProblem(f"There are {len(keep)} {r.label.lower()} records with {out['label'].lower()} known; "
                             f"it takes {MIN_KNOWN} to say what goes with it.")
    rows, ids, ys = [rows[i] for i in keep], [ids[i] for i in keep], [ys[i] for i in keep]
    n = len(rows)
    usual = sum(ys) / n
    if out["kind"] == "yes_no" and (sum(ys) < MIN_EACH or n - sum(ys) < MIN_EACH):
        raise PredictProblem((f"Only {int(sum(ys))} of {n} have {_ow(out)}" if sum(ys) < MIN_EACH else
                              f"Almost all {n} have {_ow(out)}") + "; there is too little to compare.")
    cols = _columns(fields, rows, today)
    gone = _gives_away(out, cols, rows, ys)
    cols = [(j, c) for j, c in cols if c not in gone]
    least = max(5, math.ceil(0.03 * n))
    found: list[dict[str, Any]] = []
    for j, col in cols:
        groups: dict[str, list[int]] = {}
        if col.numeric:
            cuts = _quartiles([col.number(x[j]) for x in rows])
            if not cuts:
                continue
            for i, x in enumerate(rows):
                groups.setdefault(_band(col, cuts, x[j])[1], []).append(i)
        else:
            for i, x in enumerate(rows):
                k = col.value(x[j])
                if k != OTHER:
                    groups.setdefault(col.words(x[j]), []).append(i)
        for said, members in groups.items():
            if len(members) < least or len(members) == n:
                continue
            here = sum(ys[i] for i in members) / len(members)
            rest = (sum(ys) - sum(ys[i] for i in members)) / max(1, n - len(members))
            if out["kind"] == "yes_no":
                spread = math.sqrt(max(usual * (1 - usual), 1e-9) / len(members))
            else:
                sd = math.sqrt(sum((y - usual) ** 2 for y in ys) / max(1, n - 1)) or 1e-9
                spread = sd / math.sqrt(len(members))
            z = (here - usual) / spread
            if abs(z) < 2:
                continue                  # no more than chance would give
            found.append({"field": col.f.name, "label": col.f.label, "when": said, "count": len(members),
                          "value": here, "rest": rest, "times": (here / usual) if usual else None, "z": z,
                          "ids": [ids[i] for i in members][:MAX_IDS]})
    found.sort(key=lambda d: -abs(d["z"]))
    per: dict[str, int] = {}
    top = []
    for d in found:
        if per.get(d["field"], 0) < 3 and len(top) < 12:
            per[d["field"]] = per.get(d["field"], 0) + 1
            d["said"] = _driver_words(r, out, d, usual)
            top.append(d)
    fields_rank = []
    for f_name in dict.fromkeys(d["field"] for d in found):
        best = max((d for d in found if d["field"] == f_name), key=lambda d: abs(d["z"]))
        fields_rank.append({"field": f_name, "label": best["label"], "strength": round(min(1.0, abs(best["z"]) / 10), 3)})
    segs = _segments(r, out, cols, rows, ids, ys, usual, least)
    return {"record": r.key, "name": r.label, "outcome": out, "records": n, "usual": usual,
            "usual_said": _usual_words(r, out, usual, n), "drivers": top, "fields": fields_rank[:10], "segments": segs,
            "left_out": _left_out_words(gone), "none": not top and not segs}


def _ow(out: dict[str, Any]) -> str:
    """The outcome inside "…% have it": "status Cancelled", "paid late", "not paid late"."""
    if out.get("is") is True:
        return out["label"].lower()
    if out.get("is") is False:
        return f"not {out['label'].lower()}"
    return f"{out['label'].lower()} {out.get('is')}"


def _records(n: int, r: RecordType) -> str:
    return f"{n:,} {r.label.lower()} record{'s' if n != 1 else ''}"


def _usual_words(r: RecordType, out: dict[str, Any], usual: float, n: int) -> str:
    if out["kind"] == "yes_no":
        return f"Of {_records(n, r)}, {round(usual * 100)}% have {_ow(out)}."
    return f"Across {_records(n, r)}, {out['label'].lower()} is {_fig(usual)} on average."


def _driver_words(r: RecordType, out: dict[str, Any], d: dict[str, Any], usual: float) -> str:
    if out["kind"] == "yes_no":
        times = d["value"] / usual if usual else 0.0
        how = f"{times:.1f}× the usual {round(usual * 100)}%" if times >= 1 else f"against the usual {round(usual * 100)}%"
        return f"When {d['when']}, {round(d['value'] * 100)}% have {_ow(out)}: {how} ({_records(d['count'], r)})."
    way = "higher" if d["value"] > usual else "lower"
    return (f"When {d['when']}, {out['label'].lower()} is {_fig(d['value'])} on average, {way} than the usual "
            f"{_fig(usual)} ({_records(d['count'], r)}).")


def _conditions(path: list[tuple[Any, ...]]) -> list[str]:
    """A branch's steps said once per field: "Amount is 604 to 737", not "over 604 and over 737"; "Tier is Gold";
    "Channel is not Phone or Shop"."""
    said: list[str] = []
    by: dict[str, dict[str, Any]] = {}
    for col, lv, thr, right in path:
        b = by.setdefault(col.f.name, {"col": col, "lo": None, "hi": None, "is": None, "not": [], "empty": None})
        if lv is not None:
            if right:
                b["is"] = lv
            else:
                b["not"].append(lv)
        elif thr < -1e11:
            b["empty"] = not right
        elif right:
            b["lo"] = thr if b["lo"] is None else max(b["lo"], thr)
        else:
            b["hi"] = thr if b["hi"] is None else min(b["hi"], thr)
    for b in by.values():
        col, label = b["col"], b["col"].f.label
        name = lambda v: "empty" if v == EMPTY else v  # noqa: E731
        if b["is"] is not None:
            said.append(f"{label} is {name(b['is'])}")
        elif b["not"]:
            said.append(f"{label} is not {' or '.join(name(v) for v in b['not'])}")
        if b["empty"] is True:
            said.append(f"{label} is empty")
            continue
        lo, hi = b["lo"], b["hi"]
        if lo is None and hi is None:
            if b["empty"] is False:
                said.append(f"{label} is filled in")
            continue
        if col.f.kind in ("date", "time"):
            # a date is read as days before today: over means longer ago
            if lo is not None and hi is not None:
                said.append(f"{label} {int(lo):,} to {int(hi):,} days ago")
            elif lo is not None:
                said.append(f"{label} more than {int(lo):,} days ago")
            else:
                said.append(f"{label} at most {int(hi):,} days ago")
        elif lo is not None and hi is not None:
            said.append(f"{label} is {_fig(lo)} to {_fig(hi)}")
        elif lo is not None:
            said.append(f"{label} is over {_fig(lo)}")
        else:
            said.append(f"{label} is at most {_fig(hi)}")
    return said


def _segments(r: RecordType, out: dict[str, Any], cols: list[tuple[int, _Col]], rows: list[list[Any]], ids: list[str],
              ys: list[float], usual: float, least: int) -> list[dict[str, Any]]:
    """The few groups where the outcome is most common (or a number highest), from a decision tree three deep: each
    branch said as its conditions, with its records."""
    import numpy as np
    from sklearn.tree import DecisionTreeClassifier, DecisionTreeRegressor

    feats: list[tuple[_Col, str | None, int]] = []      # (column, the value it is, its place in the row)
    for j, col in cols:
        if col.numeric:
            feats.append((col, None, j))
        else:
            for lv in col.levels[:10]:
                feats.append((col, lv, j))
    if not feats:
        return []
    X = np.array([[(col.number(x[j]) if lv is None else float(col.value(x[j]) == lv)) for col, lv, j in feats] for x in rows])
    X = np.where(np.isnan(X), -1e12, X)                  # empty sorts below every value
    y = np.array(ys)
    model = (DecisionTreeClassifier if out["kind"] == "yes_no" else DecisionTreeRegressor)(
        max_depth=3, min_samples_leaf=least, random_state=7)
    model.fit(X, y)
    t = model.tree_
    leaves = model.apply(X)
    out_segs = []

    def walk(node: int, path: list[tuple[Any, ...]]) -> None:
        if t.children_left[node] == -1:
            members = [i for i, lf in enumerate(leaves) if lf == node]
            if not members or not path:
                return
            here = float(sum(ys[i] for i in members) / len(members))
            if (here >= usual * 1.3 if out["kind"] == "yes_no" else here > usual) and len(members) < len(rows):
                out_segs.append({"when": _conditions(path), "count": len(members), "value": here,
                                 "times": here / usual if usual else None, "ids": [ids[i] for i in members][:MAX_IDS]})
            return
        col, lv, _ = feats[t.feature[node]]
        thr = float(t.threshold[node])
        walk(t.children_left[node], path + [(col, lv, thr, False)])
        walk(t.children_right[node], path + [(col, lv, thr, True)])

    walk(0, [])
    out_segs.sort(key=lambda s: -s["value"])
    for s in out_segs[:3]:
        cond = " and ".join(s["when"])
        s["said"] = (f"When {cond}: {round(s['value'] * 100)}% have {_ow(out)}, {s['times']:.1f}× the usual "
                     f"({_records(s['count'], r)})." if out["kind"] == "yes_no" else
                     f"When {cond}: {out['label'].lower()} is {_fig(s['value'])} on average ({_records(s['count'], r)}).")
    return out_segs[:3]


# ── part 4: which records are likely to ──────────────────────────────────

def predict(org_id: Any, cat: Catalogue, key: str, outcome: Any, *, learn_from: list[dict[str, Any]] | None = None,
            predict_for: list[dict[str, Any]] | None = None, using: list[str] | None = None, allowed: Any = None,
            today: dt.date | None = None, top: int = 200) -> dict[str, Any]:
    """Learn the outcome from records where it is known (`learn_from`, or every record with it filled in), say how
    good that is on records held back, then score the records `predict_for` (or every record without the outcome),
    each with the fields that raise it most."""
    import numpy as np
    from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
    from sklearn.inspection import permutation_importance
    from sklearn.metrics import mean_absolute_error, roc_auc_score

    today = today or dt.date.today()
    r = _record(cat, key)
    out = outcome_of(r, outcome)
    skip = {c.get("field") for c in (learn_from or []) + (predict_for or []) if isinstance(c, dict)}
    fields, rows, ids = _read(org_id, cat, r, out, learn_from, allowed, skip, using)
    known = [(x, i, y) for x, i in zip(rows, ids) if (y := _target(out, x[0])) is not None]
    if len(known) < MIN_KNOWN:
        raise PredictProblem(f"There are {len(known)} {r.label.lower()} records to learn from; it takes {MIN_KNOWN}.")
    ys = np.array([y for _, _, y in known])
    if out["kind"] == "yes_no" and (ys.sum() < MIN_EACH or len(ys) - ys.sum() < MIN_EACH):
        raise PredictProblem(f"It takes at least {MIN_EACH} records with {_ow(out)} and {MIN_EACH} without to "
                             f"learn from; there are {int(ys.sum())} with and {int(len(ys) - ys.sum())} without.")
    krows = [x for x, _, _ in known]
    cols = _columns(fields, krows, today)
    if not cols:
        raise PredictProblem(f"{r.label} has no other fields to learn {out['label'].lower()} from.")

    def matrix(rs: list[list[Any]], cs: list[tuple[int, _Col]]) -> Any:
        return np.array([[c.encode(x[j]) for j, c in cs] for x in rs], dtype=float)

    def model(cs: list[tuple[int, _Col]]) -> Any:
        cat_mask = [not c.numeric for _, c in cs]
        kw = {"max_iter": 200, "learning_rate": 0.06, "max_depth": 3, "l2_regularization": 1.0,
              "min_samples_leaf": max(10, len(krows) // 40), "random_state": 7, "early_stopping": len(krows) >= 200,
              "validation_fraction": 0.15, "n_iter_no_change": 15,
              "categorical_features": cat_mask if any(cat_mask) else None}
        return HistGradientBoostingClassifier(**kw) if out["kind"] == "yes_no" else HistGradientBoostingRegressor(**kw)

    gone = _gives_away(out, cols, krows, list(ys))
    cols = [(j, c) for j, c in cols if c not in gone]
    left_out = _left_out_words(gone)
    order = np.random.default_rng(7).permutation(len(krows))
    held = order[: max(MIN_EACH, len(krows) // 4)]
    learn = order[len(held):]
    if not cols:
        raise PredictProblem("Every other field tells the outcome only once it has happened, so there is nothing to "
                             "learn from.")
    X = matrix(krows, cols)
    m = model(cols).fit(X[learn], ys[learn])
    # keep only the fields that help on records it did not learn from: one that tells nothing is noise it fitted
    scoring = "roc_auc" if out["kind"] == "yes_no" else "neg_mean_absolute_error"
    pi = permutation_importance(m, X[held], ys[held], scoring=scoring, n_repeats=8, random_state=7)
    helps = [k for k in range(len(cols)) if pi.importances_mean[k] > max(0.0, pi.importances_std[k] / 2)]
    if helps and len(helps) < len(cols):
        cols = [cols[k] for k in helps]
        X = matrix(krows, cols)
        m = model(cols).fit(X[learn], ys[learn])
        pi = permutation_importance(m, X[held], ys[held], scoring=scoring, n_repeats=8, random_state=7)
    help_by = np.clip(pi.importances_mean, 0, None)
    quality = _quality(out, r, m, X[held], ys[held], ys[learn], roc_auc_score, mean_absolute_error)
    m = model(cols).fit(X, ys)                          # then learn from every known record
    # the records to score
    if predict_for is not None:
        again, prow_f, pids = _read(org_id, cat, r, out, predict_for, allowed, skip, using)
        if [f.name for f in again] != [f.name for f in fields]:
            raise PredictProblem("The records changed while this was worked out; try again.")
    else:
        # the records not decided yet: an open value, or the outcome not filled in
        undecided = [(x, i) for x, i in zip(rows, ids) if _target(out, x[0]) is None]
        prow_f, pids = [x for x, _ in undecided], [i for _, i in undecided]
    if not prow_f:
        return {"record": r.key, "name": r.label, "outcome": out, "quality": quality, "left_out": left_out,
                "learned_from": len(krows), "scored": 0, "rows": [],
                "note": ("There are no records to predict for: every one already has its outcome. Say which values "
                         "mean it isn't decided yet, or pick the records to predict for.")}
    P = matrix(prow_f, cols)
    score = m.predict_proba(P)[:, 1] if out["kind"] == "yes_no" else m.predict(P)
    # why: each field set to its usual value, and how far the score moves
    typical = []
    for k, (j, c) in enumerate(cols):
        col = X[:, k]
        if c.numeric:
            ok = col[~np.isnan(col)]
            typical.append(float(np.median(ok)) if len(ok) else math.nan)
        else:
            vals, counts = np.unique(col, return_counts=True)
            typical.append(float(vals[counts.argmax()]))
    moves = np.zeros((len(prow_f), len(cols)))
    for k in range(len(cols)):
        Pk = P.copy()
        Pk[:, k] = typical[k]
        alt = m.predict_proba(Pk)[:, 1] if out["kind"] == "yes_no" else m.predict(Pk)
        moves[:, k] = score - alt
    lab = Q.label_field(r)
    name_at = next((k for k, f in enumerate(fields, start=1) if lab and f.name == lab.name), None)
    order_ = np.argsort(-score)
    out_rows = []
    for i in order_[:top]:
        best = [k for k in np.argsort(-np.abs(moves[i]) if out["kind"] == "number" else -moves[i])[:3]
                if (moves[i][k] > 0.02 if out["kind"] == "yes_no" else abs(moves[i][k]) > 0)]
        out_rows.append({"id": pids[i], "name": str(prow_f[i][name_at]) if name_at is not None and prow_f[i][name_at] is not None else pids[i],
                         "score": float(score[i]),
                         "why": [{"said": cols[k][1].words(prow_f[i][cols[k][0]]), "up": bool(moves[i][k] > 0),
                                  "by": float(moves[i][k])} for k in best]})
    imp = help_by if help_by.sum() > 0 else np.abs(moves).mean(axis=0)
    weights = [{"field": c.f.name, "label": c.f.label, "weight": float(imp[k] / (imp.sum() or 1))}
               for k, (_, c) in sorted(enumerate(cols), key=lambda kc: -imp[kc[0]])][:10]
    likely = int((score >= 0.5).sum()) if out["kind"] == "yes_no" else None
    return {"record": r.key, "name": r.label, "outcome": out, "quality": quality, "left_out": left_out,
            "learned_from": len(krows), "scored": len(prow_f), "likely": likely, "rows": out_rows, "weights": weights,
            "ids": [pids[i] for i in order_[:MAX_IDS]],
            "said": (f"{likely:,} of {len(prow_f):,} are more likely than not to end with {_ow(out)}."
                     if likely is not None else f"Estimated {out['label'].lower()} for {len(prow_f):,} records.")}


def _quality(out: dict[str, Any], r: RecordType, m: Any, Xh: Any, yh: Any, yl: Any, auc: Any, mae: Any) -> dict[str, Any]:
    """How good the learning is on records it was not shown, against a plain guess, in words."""
    import numpy as np

    if out["kind"] == "yes_no":
        p = m.predict_proba(Xh)[:, 1]
        a = float(auc(yh, p)) if len(set(yh)) > 1 else 0.5
        k = max(1, len(p) // 5)
        top = np.argsort(-p)[:k]
        rate, base = float(yh[top].mean()), float(yh.mean()) or 1e-9
        grade = "good" if a >= 0.8 else "fair" if a >= 0.7 else "weak"
        said = (f"Tried on {len(yh):,} records it did not learn from: of the fifth it called most likely, "
                f"{round(rate * 100)}% had {_ow(out)}, against {round(base * 100)}% of all of them "
                f"({rate / base:.1f}× as often).")
        if grade == "weak":
            said += " That is weak: these fields don't tell the records apart well, so treat the scores as a hint."
        return {"grade": grade, "auc": round(a, 3), "lift": round(rate / base, 2), "held_back": int(len(yh)), "said": said}
    pred = m.predict(Xh)
    err = float(mae(yh, pred))
    guess = float(np.abs(yh - float(np.mean(yl))).mean()) or 1e-9
    better = 1 - err / guess
    grade = "good" if better >= 0.4 else "fair" if better >= 0.2 else "weak"
    said = (f"On {len(yh):,} records it did not learn from, it was {_fig(err)} off on average, against {_fig(guess)} by "
            f"guessing the usual {out['label'].lower()}.")
    if grade == "weak":
        said += " That is little better than the guess, so treat the estimates as a hint."
    return {"grade": grade, "error": err, "guess_error": guess, "held_back": int(len(yh)), "said": said}
