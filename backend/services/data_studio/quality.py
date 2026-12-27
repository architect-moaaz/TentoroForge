"""Data quality: what is wrong with the apps' data, and where (plan 2026-12-27, part 1).

Each kind of record is checked over the rows the person may see, from the copy, by code (never a model):

- missing      a field the app needs is empty (a note, not a fault, when a field it doesn't need is mostly empty)
- not_allowed  a choice holds a value that is not one of its choices
- broken_link  a link points at a record that is not there
- duplicate    two or more records with the same name, email, phone or reference
- bad_format   an email, a phone number or a web address that cannot be one
- odd_date     a date before 1900 or more than two years ahead
- unusual      a number far outside the usual for its field (a robust z-score over 8: most likely a typing slip)

A fault names its records, so they can be shown in Explore and fixed there through the app's own rules
(`bulk`); a note is only said. The score is the share of records with no fault.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any

from services.data_studio import query as Q
from services.data_studio import store
from services.data_studio.catalogue import Catalogue, Field, RecordType

#: The most records a problem names (the count is always the whole count).
MAX_IDS = 2000
#: The most records read to find duplicates and work out the score.
MAX_READ = 200_000
CHECKS = ("missing", "not_allowed", "broken_link", "duplicate", "bad_format", "odd_date", "unusual")

_EMAIL = re.compile(r"e-?mail", re.I)
_PHONE = re.compile(r"phone|mobile|telephone|\btel\b|whatsapp", re.I)
_WEB = re.compile(r"website|\burl\b|web ?site|homepage|link ?url", re.I)
_KEYISH = re.compile(r"e-?mail|phone|mobile|reference|\bref\b|code|number|\bno\b|sku|iban|passport|licen[cs]e", re.I)


def _norm_sql(col: str) -> str:
    """A choice as Data Studio matches it: case, spaces, dashes and underscores aside (query._condition)."""
    return f"regexp_replace(lower(CAST({col} AS VARCHAR)), '[\\s_\\-]+', '', 'g')"


def _norm(v: Any) -> str:
    return re.sub(r"[\s_\-]+", "", str(v or "")).lower()


def _blank(col: str) -> str:
    return f"({col} IS NULL OR trim(CAST({col} AS VARCHAR)) = '')"


def _plural(n: int, record: RecordType) -> str:
    return f"{n:,} {record.label.lower()} record" + ("" if n == 1 else "s")


def _say(said: str, n: int, record: RecordType) -> str:
    """A sentence about n records, its verbs agreeing ("1 customer record has", "3 customer records have"). Replaced,
    not formatted: a field's label may hold a brace."""
    one = n == 1
    return (said.replace("{n}", _plural(n, record)).replace("{have}", "has" if one else "have")
            .replace("{point}", "points" if one else "point").replace("{repeat}", "repeats" if one else "repeat"))


class _Reader:
    """One record type's copy, read through the person's rows."""

    def __init__(self, org_id: Any, cat: Catalogue, record: RecordType, allowed: Any) -> None:
        import duckdb

        self.s = Q._Sql(org_id, cat, record, allowed)
        self.src = self.s.source(record)
        own = self.s.restrict("t", record)
        self.where = f" WHERE {own}" if own else ""
        self.con = duckdb.connect()
        Q.register(self.con, {"tables": self.s.tables, "setup": self.s.setup})
        self.columns = {r[0] for r in self.con.execute(f"DESCRIBE SELECT * FROM {self.src} AS t").fetchall()}

    def rows(self, cond: str, params: list[Any] | None = None) -> tuple[int, list[str]]:
        """How many of the person's rows meet `cond`, and the first MAX_IDS of their ids."""
        glue = " AND " if self.where else " WHERE "
        n = self.con.execute(f"SELECT count(*) FROM {self.src} AS t{self.where}{glue}({cond})", params or []).fetchone()[0]
        if not n:
            return 0, []
        ids = self.con.execute(f"SELECT CAST(t.\"id\" AS VARCHAR) FROM {self.src} AS t{self.where}{glue}({cond}) "
                               f"ORDER BY 1 LIMIT {MAX_IDS}", params or []).fetchall()
        return int(n), [r[0] for r in ids]

    def all_ids(self, cond: str, params: list[Any] | None = None) -> set[str]:
        glue = " AND " if self.where else " WHERE "
        return {r[0] for r in self.con.execute(f"SELECT CAST(t.\"id\" AS VARCHAR) FROM {self.src} AS t{self.where}{glue}({cond}) "
                                               f"LIMIT {MAX_READ}", params or []).fetchall()}

    def one(self, sql: str, params: list[Any] | None = None) -> Any:
        return self.con.execute(sql.replace("{src}", f"{self.src} AS t{self.where}"), params or []).fetchone()

    def all(self, sql: str, params: list[Any] | None = None) -> list[Any]:
        return self.con.execute(sql.replace("{src}", f"{self.src} AS t{self.where}"), params or []).fetchall()

    def close(self) -> None:
        self.con.close()


def _checked_fields(record: RecordType, have: set[str]) -> list[Field]:
    return [f for f in record.fields if not f.sensitive and not f.virtual and f.kind != "id" and f.name in have]


def check_record(org_id: Any, cat: Catalogue, record: RecordType, *, allowed: Any = None,
                 today: dt.date | None = None) -> dict[str, Any]:
    """Every problem with one kind of record, over the person's rows: a fault names its records (up to MAX_IDS) and
    how to fix it; a note only says what it saw."""
    import duckdb

    today = today or dt.date.today()
    rd = _Reader(org_id, cat, record, allowed)
    try:
        total = int(rd.one("SELECT count(*) FROM {src}")[0])
        problems: list[dict[str, Any]] = []
        faulty: set[str] = set()

        def fault(check: str, f: Field | None, cond: str, said: str, params: list[Any] | None = None, **more: Any) -> None:
            n, ids = rd.rows(cond, params)
            if not n:
                return
            faulty.update(rd.all_ids(cond, params))
            problems.append({"check": check, "field": f.name if f else None, "label": f.label if f else None,
                             "severity": "fault", "count": n, "said": _say(said, n, record), "ids": ids,
                             "fix": more.pop("fix", {"kind": "set", "field": f.name} if f else None), **more})

        if not total:
            return {"record": record.key, "name": record.label, "app": record.app_name, "rows": 0, "clean": 0,
                    "score": None, "problems": []}
        fields = _checked_fields(record, rd.columns)
        for f in fields:
            col = f"t.{Q._q(f.name)}"
            # a field the app needs, empty
            if f.required:
                fault("missing", f, _blank(col), f"{{n}} {{have}} no {f.label.lower()}, which {record.app_name} needs.")
            else:
                empty = int(rd.one(f"SELECT count(*) FROM {{src}} {'AND' if rd.where else 'WHERE'} {_blank(col)}")[0])
                if total >= 10 and empty / total >= 0.5:
                    problems.append({"check": "missing", "field": f.name, "label": f.label, "severity": "note", "count": empty,
                                     "said": f"{f.label} is empty in {round(100 * empty / total)}% of {record.label.lower()} records.",
                                     "ids": [], "fix": None})
            # a choice that is not one of its choices
            if f.kind == "choice" and f.choices:
                allowed_ = sorted({_norm(c) for c in f.choices})
                cond = f"NOT {_blank(col)} AND {_norm_sql(col)} NOT IN ({', '.join('?' for _ in allowed_)})"
                top = rd.all(f"SELECT CAST({col} AS VARCHAR) AS v, count(*) AS n FROM {{src}} "
                             f"{'AND' if rd.where else 'WHERE'} {cond} GROUP BY 1 ORDER BY 2 DESC LIMIT 8", allowed_)
                fault("not_allowed", f, cond, f"{f.label} is not one of its choices ({', '.join(f.choices[:6])}"
                      f"{'…' if len(f.choices) > 6 else ''}) on {{n}}.", allowed_,
                      values=[[v, int(n)] for v, n in top], choices=list(f.choices))
            # a link to a record that is not there
            if f.kind == "link" and f.links_to:
                target = cat.record(f.links_to)
                if target is not None and not target.union and (target.live or store.has_table(org_id, target.app, target.table)):
                    there = f"(SELECT CAST(x.\"id\" AS VARCHAR) FROM {rd.s.source(target)} AS x)"
                    try:
                        fault("broken_link", f, f"NOT {_blank(col)} AND CAST({col} AS VARCHAR) NOT IN {there}",
                              f"{f.label} points at a {target.label.lower()} that is not there any more, on {{n}}.")
                    except duckdb.Error:      # the target's copy can't be read: nothing to check against
                        pass
            # an email, a phone number or a web address that cannot be one
            if f.kind == "text":
                words = f"{f.name} {f.label}"
                if _EMAIL.search(words):
                    fault("bad_format", f, f"NOT {_blank(col)} AND NOT regexp_matches(trim(CAST({col} AS VARCHAR)), '^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$')",
                          f"{f.label} is not an email address on {{n}}.")
                elif _PHONE.search(words):
                    fault("bad_format", f, f"NOT {_blank(col)} AND (regexp_matches(CAST({col} AS VARCHAR), '[A-Za-z]') "
                          f"OR length(regexp_replace(CAST({col} AS VARCHAR), '[^0-9]', '', 'g')) < 6)",
                          f"{f.label} is not a phone number on {{n}}.")
                elif _WEB.search(words):
                    fault("bad_format", f, f"NOT {_blank(col)} AND NOT regexp_matches(lower(trim(CAST({col} AS VARCHAR))), "
                          "'^(https?://)?[a-z0-9-]+(\\.[a-z0-9-]+)+(/.*)?$')",
                          f"{f.label} is not a web address on {{n}}.")
            # a date no one means
            if f.kind in ("date", "time"):
                later = (today + dt.timedelta(days=730)).isoformat()
                fault("odd_date", f, f"TRY_CAST({col} AS DATE) < DATE '1900-01-01' OR TRY_CAST({col} AS DATE) > CAST(? AS DATE)",
                      f"{f.label} is before 1900 or more than two years ahead on {{n}}.", [later])
            # a number far outside the usual: most likely a slip of the keys
            if f.kind in ("number", "money"):
                med, mad, n = rd.one(f"SELECT median(TRY_CAST({col} AS DOUBLE)), mad(TRY_CAST({col} AS DOUBLE)), "
                                     f"count(TRY_CAST({col} AS DOUBLE)) FROM {{src}}")
                if n and n >= 20 and mad:
                    fault("unusual", f, f"abs(TRY_CAST({col} AS DOUBLE) - ?) / (1.4826 * ?) > 8",
                          f"{f.label} is far from the usual on {{n}} (most are near {med:,.2f}).".replace(".00)", ")"),
                          [med, mad], typical=med)
        # the same thing twice: by its name (the app's label field) or a field that should be one of a kind
        keyish = [f for f in fields if f.kind == "text" and (f.name == record.label_field or _KEYISH.search(f"{f.name} {f.label}"))]
        for f in keyish:
            col = f"t.{Q._q(f.name)}"
            key = f"lower(trim(CAST({col} AS VARCHAR)))"
            groups = rd.all(f"SELECT {key} AS k, count(*) AS n, list(CAST(t.\"id\" AS VARCHAR) ORDER BY CAST(t.\"id\" AS VARCHAR)) AS ids, "
                            f"any_value(CAST({col} AS VARCHAR)) AS shown FROM {{src}} {'AND' if rd.where else 'WHERE'} NOT {_blank(col)} "
                            f"GROUP BY 1 HAVING count(*) > 1 ORDER BY 2 DESC LIMIT {MAX_IDS}")
            if not groups:
                continue
            extra = [i for g in groups for i in list(g[2])[1:]]
            n = sum(int(g[1]) - 1 for g in groups)
            faulty.update(extra)
            problems.append({
                "check": "duplicate", "field": f.name, "label": f.label, "severity": "fault", "count": n,
                "said": _say("{n} {repeat} ", n, record) + f"another's {f.label.lower()} ({len(groups):,} "
                        f"{'value' if len(groups) == 1 else 'values'} used more than once).",
                "ids": extra[:MAX_IDS], "fix": {"kind": "remove", "keeps": "the first of each"},
                "groups": [{"value": g[3], "count": int(g[1]), "ids": list(g[2])[:20]} for g in groups[:20]],
            })
        order = {c: i for i, c in enumerate(CHECKS)}
        problems.sort(key=lambda p: (p["severity"] != "fault", -p["count"], order.get(p["check"], 9)))
        clean = total - min(total, len(faulty))
        return {"record": record.key, "name": record.label, "app": record.app_name, "rows": total, "clean": clean,
                "score": round(100 * clean / total), "problems": problems}
    finally:
        rd.close()


def summary(report: dict[str, Any]) -> dict[str, Any]:
    """A record's check without the records each problem names: for the overview."""
    return {**report, "problems": [{k: v for k, v in p.items() if k not in ("ids", "groups")} for p in report["problems"]]}


def check_org(org_id: Any, cat: Catalogue, *, allowed: Any = None, today: dt.date | None = None,
              have: set[str] | None = None) -> dict[str, Any]:
    """Every app's kinds of record, checked; `have` (record keys with a copy) leaves out what was never copied."""
    apps: dict[str, dict[str, Any]] = {}
    for r in cat.records():
        if r.union or (have is not None and r.key not in have):
            continue
        try:
            rep = summary(check_record(org_id, cat, r, allowed=allowed, today=today))
        except Exception as exc:  # noqa: BLE001 — one unreadable copy never hides the rest
            rep = {"record": r.key, "name": r.label, "app": r.app_name, "rows": None, "score": None, "problems": [],
                   "error": "Its copy could not be read; refresh the data." if "No files found" in str(exc) or "does not exist" in str(exc)
                   else "It could not be checked just now."}
        a = apps.setdefault(r.app, {"app": r.app, "name": r.app_name, "source": r.app.startswith(("src_", "feed_")),
                                    "records": []})
        a["records"].append(rep)
    out = []
    for a in apps.values():
        counted = [x for x in a["records"] if x.get("rows")]
        rows = sum(x["rows"] for x in counted)
        clean = sum(x["clean"] for x in counted)
        a["rows"], a["score"] = rows, (round(100 * clean / rows) if rows else None)
        a["faults"] = sum(p["count"] for x in a["records"] for p in x["problems"] if p["severity"] == "fault")
        a["records"].sort(key=lambda x: (x.get("score") is None, x.get("score") if x.get("score") is not None else 101))
        out.append(a)
    out.sort(key=lambda a: (a["score"] is None, a["score"] if a["score"] is not None else 101))
    rows = sum(a["rows"] for a in out)
    clean = sum(x["clean"] for a in out for x in a["records"] if x.get("rows"))
    return {"apps": out, "rows": rows, "score": round(100 * clean / rows) if rows else None,
            "checks": list(CHECKS)}
