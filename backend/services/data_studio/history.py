"""History: the apps' records as they were on a past day (plan 2026-12-27, part 3).

Every "Refresh data" keeps that day's copy (`store.keep_history`). A report can be read "as at" a kept day, or set
beside how it answered then (`query`, `as_at`). Here: which days are kept, what changed in a kind of record between
two days (added, removed, and each field changed), and one record's story across the days kept — always over only
the records the person may read, never a sensitive field.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from services.data_studio import query as Q
from services.data_studio import store
from services.data_studio.catalogue import Catalogue, RecordType

SAMPLE = 50


class HistoryProblem(ValueError):
    """What can't be looked back at, in words."""


def _record(cat: Catalogue, key: str) -> RecordType:
    r = cat.record(key)
    if r is None:
        raise HistoryProblem("There is no such record type in your data.")
    if r.live:
        raise HistoryProblem(f"{r.label} is read live from {r.app_name}, so Data Studio keeps no earlier days of it.")
    if r.union:
        raise HistoryProblem("A combined record keeps its history in each of its parts; look at one of them.")
    return r


def days(org_id: Any, cat: Catalogue, key: str) -> dict[str, Any]:
    """The days kept of one kind of record: the first, the last, how many, and each month's days."""
    r = _record(cat, key)
    kept = store.history_days(org_id, r.app, r.table)
    return {"record": r.key, "name": r.label, "days": kept, "first": kept[0] if kept else None,
            "last": kept[-1] if kept else None, "keeps": {"every_day_for": store.HISTORY_DAYS,
                                                          "monthly_for_months": store.HISTORY_MONTHS}}


def _fields(r: RecordType, have: set[str]) -> list[Any]:
    return [f for f in r.fields if not f.sensitive and not f.virtual and f.name != "id" and f.name in have]


def _side(org_id: Any, cat: Catalogue, r: RecordType, day: str | None, allowed: Any) -> tuple[Any, str, str | None]:
    """(the SQL builder, the rows to read with the person's rule applied, the kept day read) for `day` or now."""
    s = Q._Sql(org_id, cat, r, allowed, {"as_at": day} if day else None)
    src = s.source(r)
    own = s.restrict("t", r)
    kept = store.history_day(org_id, r.app, r.table, day)[0] if day else None
    return s, f"(SELECT * FROM {src} AS t{' WHERE ' + own if own else ''})", kept


def _named(org_id: Any, cat: Catalogue, r: RecordType, moves: list[list[dict[str, Any]]]) -> None:
    """A link's value said as the record it points at ("North"), not its id, in place; an id with no record stays."""
    import duckdb

    for f in r.fields:
        if f.kind != "link" or not f.links_to:
            continue
        ids = {str(v) for ms in moves for m in ms if m["field"] == f.name for v in (m.get("before"), m.get("after")) if v is not None}
        target = cat.record(f.links_to)
        lab = Q.label_field(target) if target else None
        if not ids or lab is None or not store.has_table(org_id, target.app, target.table):
            continue
        con = duckdb.connect()
        try:
            Q.register(con, {"tables": {"want_ids": sorted(ids)}, "setup": store.duck_setup(org_id)})
            names = dict(con.execute(f"SELECT CAST(\"id\" AS VARCHAR), CAST({Q._q(lab.name)} AS VARCHAR) FROM {Q._parquet(org_id, target)} "
                                     "WHERE CAST(\"id\" AS VARCHAR) IN (SELECT id FROM want_ids)").fetchall())
        except (duckdb.Error, Q.QueryProblem):
            continue
        finally:
            con.close()
        for ms in moves:
            for m in ms:
                if m["field"] == f.name:
                    for k in ("before", "after"):
                        if m.get(k) is not None and str(m[k]) in names:
                            m[k] = names[str(m[k])]


def changes(org_id: Any, cat: Catalogue, key: str, *, since: str, until: str | None = None,
            allowed: Any = None) -> dict[str, Any]:
    """What changed in one kind of record from the end of `since` to the end of `until` (or now): how many records
    were added, removed and changed, how many changed in each field, and the first of each, field by field."""
    import duckdb

    r = _record(cat, key)
    try:
        since_d = dt.date.fromisoformat(str(since)[:10])
        until_d = dt.date.fromisoformat(str(until)[:10]) if until else None
    except ValueError:
        raise HistoryProblem("Pick the days as dates, like 2026-11-30.") from None
    if until_d and until_d <= since_d:
        raise HistoryProblem("The second day has to come after the first.")
    if until_d and until_d >= dt.date.today():
        until_d = None
    try:
        s_old, old, kept_since = _side(org_id, cat, r, since_d.isoformat(), allowed)
        s_new, new, kept_until = _side(org_id, cat, r, until_d.isoformat() if until_d else None, allowed)
    except Q.QueryProblem as exc:
        raise HistoryProblem(str(exc)) from exc
    con = duckdb.connect()
    try:
        tables = {**s_old.tables, **{k: v for k, v in s_new.tables.items()}}
        # the two sides name their row-rule tables alike: give the newer side its own names
        for k in list(s_new.tables):
            if k in s_old.tables and s_old.tables[k] != s_new.tables[k]:
                tables[k + "_n"] = s_new.tables[k]
                new = new.replace(k, k + "_n")
        Q.register(con, {"tables": tables, "setup": list(dict.fromkeys(s_old.setup + s_new.setup))})
        have_old = {c[0] for c in con.execute(f"DESCRIBE SELECT * FROM {old}").fetchall()}
        have_new = {c[0] for c in con.execute(f"DESCRIBE SELECT * FROM {new}").fetchall()}
        fields = _fields(r, have_old & have_new)
        lab = Q.label_field(r)
        name = (f"coalesce(CAST(n.{Q._q(lab.name)} AS VARCHAR), CAST(o.{Q._q(lab.name)} AS VARCHAR))"
                if lab and lab.name in have_old & have_new else "NULL")
        both = f"FROM {old} AS o FULL OUTER JOIN {new} AS n ON CAST(o.\"id\" AS VARCHAR) = CAST(n.\"id\" AS VARCHAR)"
        diff = [f"(o.{Q._q(f.name)} IS DISTINCT FROM n.{Q._q(f.name)})" for f in fields]
        any_diff = " OR ".join(diff) or "FALSE"
        counts = con.execute(
            f"SELECT count(*) FILTER (WHERE o.\"id\" IS NULL), count(*) FILTER (WHERE n.\"id\" IS NULL), "
            f"count(*) FILTER (WHERE o.\"id\" IS NOT NULL AND n.\"id\" IS NOT NULL AND ({any_diff})), "
            f"count(*) FILTER (WHERE n.\"id\" IS NOT NULL)"
            + "".join(f", count(*) FILTER (WHERE o.\"id\" IS NOT NULL AND n.\"id\" IS NOT NULL AND {d})" for d in diff)
            + f" {both}").fetchone()
        added, removed, changed, now = (int(x) for x in counts[:4])
        per = [{"field": f.name, "label": f.label, "count": int(n)} for f, n in zip(fields, counts[4:]) if n]
        per.sort(key=lambda x: -x["count"])
        sel = ", ".join(f"o.{Q._q(f.name)}, n.{Q._q(f.name)}" for f in fields)
        rows = con.execute(f"SELECT CAST(coalesce(n.\"id\", o.\"id\") AS VARCHAR), {name}{', ' + sel if sel else ''} {both} "
                           f"WHERE o.\"id\" IS NOT NULL AND n.\"id\" IS NOT NULL AND ({any_diff}) ORDER BY 1 LIMIT {SAMPLE}").fetchall()
        sample = []
        for row in rows:
            moved = []
            for i, f in enumerate(fields):
                b, a = row[2 + 2 * i], row[3 + 2 * i]
                if not (b is None and a is None) and b != a:
                    moved.append({"field": f.name, "label": f.label, "before": Q._json(b), "after": Q._json(a)})
            sample.append({"id": row[0], "name": row[1], "fields": moved})
        def names(cond: str) -> list[dict[str, Any]]:
            return [{"id": i, "name": n} for i, n in con.execute(
                f"SELECT CAST(coalesce(n.\"id\", o.\"id\") AS VARCHAR), {name} {both} WHERE {cond} ORDER BY 1 LIMIT {SAMPLE}").fetchall()]
        new_ones, gone = names('o."id" IS NULL'), names('n."id" IS NULL')
        _named(org_id, cat, r, [x["fields"] for x in sample])
    except duckdb.Error as exc:
        raise HistoryProblem("Those days could not be read just now; refresh the data and try again.") from exc
    finally:
        con.close()
    return {"record": r.key, "name": r.label, "since": since_d.isoformat(), "until": until_d.isoformat() if until_d else None,
            "read_since": kept_since, "read_until": kept_until, "now": now,
            "added": added, "removed": removed, "changed": changed, "fields": per,
            "sample": sample, "added_sample": new_ones, "removed_sample": gone,
            "words": words(r, since_d, until_d, added, removed, changed, per)}


def words(r: RecordType, since: dt.date, until: dt.date | None, added: int, removed: int, changed: int,
          per: list[dict[str, Any]]) -> str:
    """"Since 30 Nov 2026: 12 customer records added, 3 removed, 40 changed (most in Tier)"."""
    when = f"From {since:%d %b %Y} to {until:%d %b %Y}" if until else f"Since {since:%d %b %Y}"
    if not (added or removed or changed):
        return f"{when}, nothing changed in {r.label.lower()} records."
    parts = [f"{n:,} {w}" for n, w in ((added, "added"), (removed, "removed"), (changed, "changed")) if n]
    leads = per and changed and len(per) > 1 and per[0]["count"] > per[1]["count"]
    most = f" (most often {per[0]['label']})" if leads else f" (all in {per[0]['label']})" if per and changed and len(per) == 1 else ""
    return f"{when}: {', '.join(parts)} {r.label.lower()} record{'s' if added + removed + changed != 1 else ''}{most}."


def story(org_id: Any, cat: Catalogue, key: str, row_id: str, *, allowed: Any = None) -> dict[str, Any]:
    """One record across every kept day: each day something about it changed, and what — first as it appeared."""
    import duckdb

    r = _record(cat, key)
    ids = allowed.for_record(r.key) if allowed is not None else None
    if ids is not None and str(row_id) not in ids:
        raise HistoryProblem("That record is not one you can see.")
    kept = (store.history(org_id).get(r.app) or {}).get(r.table, {}).get("days") or {}
    files = sorted(set(kept.values()))
    con = duckdb.connect()
    steps: list[dict[str, Any]] = []
    try:
        Q.register(con, {"tables": {}, "setup": store.duck_setup(org_id)})
        before: dict[str, Any] | None = None
        for f in files + [None]:
            src = (f"read_parquet('{store.history_ref(org_id, r.app, r.table, f)}')" if f else Q._parquet(org_id, r))
            try:
                cur = con.execute(f"SELECT * FROM {src} AS t WHERE CAST(t.\"id\" AS VARCHAR) = ? LIMIT 1", [str(row_id)])
                got = cur.fetchone()
                cols = [d[0] for d in cur.description]
            except (duckdb.Error, Q.QueryProblem):
                continue
            day = min((d for d, x in kept.items() if x == f), default=None) if f else "now"
            if got is None:
                if before is not None:
                    steps.append({"day": day, "removed": True, "fields": []})
                    before = None
                continue
            now = {c: Q._json(v) for c, v in zip(cols, got)}
            fields = _fields(r, set(now))
            if before is None:
                # on the first day kept it was already there: "as first kept", not "added"
                steps.append({"day": day, **({"first": True} if not steps and f == (files[0] if files else None) else {"added": True}),
                              "fields": [{"field": x.name, "label": x.label, "after": now.get(x.name)} for x in fields]})
            else:
                moved = [{"field": x.name, "label": x.label, "before": before.get(x.name), "after": now.get(x.name)}
                         for x in fields if before.get(x.name) != now.get(x.name)]
                if moved:
                    steps.append({"day": day, "fields": moved})
            before = now
    finally:
        con.close()
    if not steps:
        raise HistoryProblem("Data Studio has not kept this record on any day yet.")
    _named(org_id, cat, r, [x["fields"] for x in steps])
    return {"record": r.key, "id": str(row_id), "steps": steps, "first": files[0] if files else None}
