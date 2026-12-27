"""Changing many records at once (plan 2026-12-27, part 2).

A person picks records in Explore (or a quality problem names them), says what to set — or that they go — and sees
the plan first: how many change, each one from what to what. Nothing is written until they say so, and then each
record goes through the app's door as them, so the app's own rules and workflows decide (a refusal is set aside, in
the app's words). Every change is kept, so the whole of it can be undone for 30 days — never over a record someone
has changed since.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any

from services.data_studio import query as Q
from services.data_studio import store
from services.data_studio.catalogue import Catalogue, Field, RecordType

#: The most records one change touches.
MAX_ROWS = 5000
SAMPLE = 25


class BulkProblem(ValueError):
    """What can't be changed, in words."""


def changeable(record: RecordType) -> None:
    if record.app.startswith(("src_", "feed_")) or record.union or record.live:
        raise BulkProblem("Only an app's own records can be changed here.")


def _field(record: RecordType, name: str) -> Field:
    f = record.field(name)
    if f is None or f.virtual or f.kind in ("id", "file"):
        raise BulkProblem(f"{record.label} has no field “{name}” that can be set.")
    if f.sensitive:
        raise BulkProblem(f"“{f.label}” is sensitive in {record.app_name}; change it in the app itself.")
    return f


def _norm(v: Any) -> str:
    return re.sub(r"[\s_\-]+", "", str(v or "")).lower()


def value_for(org_id: Any, cat: Catalogue, record: RecordType, f: Field, raw: Any) -> Any:
    """The value to write, in the kind the field holds, or a BulkProblem saying why it can't be."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if f.required:
            raise BulkProblem(f"{record.app_name} needs a {f.label.lower()}, so it can't be emptied.")
        return None
    if f.kind == "choice" and f.choices:
        hit = next((c for c in f.choices if _norm(c) == _norm(raw)), None)
        if hit is None:
            raise BulkProblem(f"“{raw}” is not a {f.label.lower()}; it can be {', '.join(f.choices[:10])}.")
        return hit
    if f.kind == "flag":
        s = str(raw).strip().lower()
        if s in ("true", "yes", "1", "on"):
            return True
        if s in ("false", "no", "0", "off"):
            return False
        raise BulkProblem(f"{f.label} is yes or no.")
    if f.kind in ("number", "money"):
        try:
            n = float(str(raw).replace(",", "").strip())
        except ValueError:
            raise BulkProblem(f"{f.label} is a number; “{raw}” is not.") from None
        return int(n) if n.is_integer() and f.kind == "number" else n
    if f.kind == "date":
        try:
            return dt.date.fromisoformat(str(raw).strip()[:10]).isoformat()
        except ValueError:
            raise BulkProblem(f"{f.label} is a date, like 2026-12-31.") from None
    if f.kind == "time":
        try:
            return dt.datetime.fromisoformat(str(raw).strip()).isoformat()
        except ValueError:
            raise BulkProblem(f"{f.label} is a date and time, like 2026-12-31T09:00.") from None
    if f.kind == "link" and f.links_to:
        return _link_id(org_id, cat, record, f, raw)
    return str(raw)


def _link_id(org_id: Any, cat: Catalogue, record: RecordType, f: Field, raw: Any) -> str:
    """A link is set by the other record's id or its name, as the copy holds them; a name two records share is asked
    about, never guessed."""
    import duckdb

    target = cat.record(f.links_to)
    if target is None or not store.has_table(org_id, target.app, target.table):
        raise BulkProblem(f"The {f.label.lower()} records are not in Data Studio's copy; refresh the data first.")
    src = Q._parquet(org_id, target)
    lab = Q.label_field(target)
    con = duckdb.connect()
    try:
        hit = con.execute(f'SELECT CAST("id" AS VARCHAR) FROM {src} WHERE CAST("id" AS VARCHAR) = ? LIMIT 1', [str(raw)]).fetchone()
        if hit:
            return hit[0]
        if lab is not None:
            found = con.execute(f'SELECT CAST("id" AS VARCHAR) FROM {src} WHERE lower(trim(CAST({Q._q(lab.name)} AS VARCHAR))) = lower(trim(?)) LIMIT 2',
                                [str(raw)]).fetchall()
            if len(found) == 1:
                return found[0][0]
            if len(found) > 1:
                raise BulkProblem(f"More than one {target.label.lower()} is called “{raw}”; pick it by its id.")
    finally:
        con.close()
    raise BulkProblem(f"There is no {target.label.lower()} called “{raw}”.")


def plan(org_id: Any, cat: Catalogue, record: RecordType, *, ids: list[str] | None = None,
         where: list[dict[str, Any]] | None = None, set_: dict[str, Any] | None = None, remove: bool = False,
         allowed: Any = None, every: bool = False) -> dict[str, Any]:
    """What one change would do, record by record, over the records the person picked (or that match `where`, or
    `every` one) and may read. Nothing is written."""
    import duckdb

    changeable(record)
    if bool(set_) == bool(remove):
        raise BulkProblem("Say what to set, or that these records go — one of the two.")
    if ids is None and not where and not every:
        raise BulkProblem("Pick the records to change first.")
    changes = {}
    for name, raw in (set_ or {}).items():
        f = _field(record, name)
        changes[f.name] = value_for(org_id, cat, record, f, raw)
    checked = Q.check(cat, {"from": {"record": record.key}, "where": where or []})
    s = Q._Sql(org_id, cat, record, allowed)
    conds = [s.cond(c) for c in checked.conditions()]
    own = s.restrict("t", record)
    if own:
        conds.append(own)
    if ids is not None:
        s.tables["pick_ids"] = sorted({str(i) for i in ids})
        conds.append('CAST(t."id" AS VARCHAR) IN (SELECT id FROM pick_ids)')
    src = s.source(record)
    con = duckdb.connect()
    try:
        Q.register(con, {"tables": s.tables, "setup": s.setup})
        have = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {src} AS t").fetchall()}
        kept = [f.name for f in record.fields if f.name in have and not f.sensitive and not f.virtual and f.kind != "id"]
        read = kept if remove else [n for n in changes if n in have]
        lab = Q.label_field(record)
        cols = ['CAST(t."id" AS VARCHAR)'] + [f"t.{Q._q(n)}" for n in read] + ([f"CAST(t.{Q._q(lab.name)} AS VARCHAR)"] if lab and lab.name in have else [])
        base = f"FROM {src} AS t " + " ".join(s.joins) + (" WHERE " + " AND ".join(conds) if conds else "")
        n = con.execute(f"SELECT count(*) {base}", s.params).fetchone()[0]
        if n > MAX_ROWS:
            raise BulkProblem(f"That is {n:,} records; one change can touch {MAX_ROWS:,} at most. Narrow it with a filter.")
        found = con.execute(f"SELECT {', '.join(cols)} {base} ORDER BY 1", s.params).fetchall()
    except duckdb.Error as exc:
        raise BulkProblem(Q.said_plainly(exc, checked, cat)) from exc
    finally:
        con.close()
    rows, already = [], 0
    for r in found:
        before = {k: Q._json(v) for k, v in zip(read, r[1:1 + len(read)])}
        name = r[1 + len(read)] if len(r) > 1 + len(read) else None
        if not remove and all(_same(before.get(k), v) for k, v in changes.items()):
            already += 1
            continue
        rows.append({"id": r[0], "name": name, "before": before, **({} if remove else {"after": changes})})
    label = {f.name: f.label for f in record.fields}
    sample = [{"id": x["id"], "name": x["name"],
               "fields": [{"field": label.get(k, k), "before": x["before"].get(k), "after": v} for k, v in changes.items()]
               if not remove else [{"field": label.get(k, k), "before": v} for k, v in list(x["before"].items())[:4]]}
              for x in rows[:SAMPLE]]
    warnings = []
    if remove and rows:
        warnings.append("Undo adds them back as new records, with new ids: anything that pointed at them keeps "
                        "pointing at the old ones.")
    return {"record": record.key, "name": record.label, "app": record.app_name, "count": len(rows), "already": already,
            "changes": changes, "remove": bool(remove), "rows": rows, "sample": sample,
            "more": max(0, len(rows) - SAMPLE), "warnings": warnings, "words": words(record, changes, remove, len(rows))}


def _same(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is None and b is None
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return str(a).strip().lower() == str(b).strip().lower()


def words(record: RecordType, changes: dict[str, Any], remove: bool, n: int) -> str:
    """The change in one line, for its history: "Set Status to Settled on 12 claims"."""
    what = f"{n:,} {record.label.lower()} record{'s' if n != 1 else ''}"
    if remove:
        return f"Removed {what}"
    sets = ", ".join(f"{(record.field(k).label if record.field(k) else k)} to {'nothing' if v is None else v}" for k, v in changes.items())
    return f"Set {sets} on {what}"


async def apply(db: Any, org_id: Any, project: Any, record: RecordType, side: str, email: str, p: dict[str, Any],
                started_by: Any) -> dict[str, Any]:
    """Each planned record through the app's door, as `email`, kept for Undo; the copy shows the result at once."""
    import asyncio

    from sqlalchemy import select

    from models.data_studio import StudioBatch, StudioRun
    from services.data_studio import feeds as F

    run = StudioRun(org_id=org_id, item_id=None, kind="bulk", side=side, dry_run=False, rows_in=p["count"],
                    detail={"record": record.key, "changes": p["changes"], "remove": p["remove"], "words": p["words"]},
                    started_by=started_by)
    db.add(run)
    await db.flush()
    rows = [{"action": "delete", "id": x["id"], "before": x["before"]} if p["remove"]
            else {"action": "update", "id": x["id"], "data": p["changes"], "before": x["before"]} for x in p["rows"]]
    try:
        done = await F.write(db, org_id, project, record, side, email, {"rows": rows}, run)
    except F.FeedProblem as exc:
        said = (f"You ({email}) have no account in {project.name} that can sign in, so nothing was changed."
                if "has no account" in str(exc) else str(exc))
        run.status, run.message, run.ended_at = "failed", said, dt.datetime.now(dt.timezone.utc)
        raise BulkProblem(said) from exc
    await db.flush()
    kept = (await db.execute(select(StudioBatch.row_id).where(StudioBatch.run_id == run.id))).scalars().all()
    run.rows_changed, run.rows_removed, run.rows_set_aside = done["changed"], done["removed"], done["refused"]
    run.status, run.ended_at = "done", dt.datetime.now(dt.timezone.utc)
    run.message = p["words"].replace(f"{p['count']:,} ", f"{len(kept):,} ") if len(kept) != p["count"] else p["words"]
    shown = await asyncio.to_thread(patch_copy, org_id, record, {i: p["changes"] for i in kept} if not p["remove"] else {},
                                    set(kept) if p["remove"] else set())
    from models.data_studio import StudioSetAside
    refused = (await db.execute(select(StudioSetAside.reason).where(StudioSetAside.run_id == run.id).limit(20))).scalars().all()
    return {"run": str(run.id), "changed": done["changed"], "removed": done["removed"], "refused": done["refused"],
            "reasons": sorted(set(refused))[:5], "shown": shown, "message": run.message}


def patch_copy(org_id: Any, record: RecordType, changed: dict[str, dict[str, Any]], removed: set[str]) -> bool:
    """Show a change in the copy at once, rather than at the next refresh: changed values set, removed records gone.
    False when it could not (the next refresh shows it)."""
    import pyarrow as pa

    if (not changed and not removed) or not store.has_table(org_id, record.app, record.table):
        return False
    try:
        t = store.read_table(org_id, record.app, record.table)
        types = {f.name: f.type for f in t.schema}

        def kind_of(k: str, v: Any) -> Any:          # "2026-12-31" into a date column, 12 into a decimal one…
            return None if v is None else pa.array([v]).cast(types[k])[0].as_py()

        rows = []
        for row in t.to_pylist():
            rid = str(row.get("id"))
            if rid in removed:
                continue
            if rid in changed:
                row.update({k: kind_of(k, v) for k, v in changed[rid].items() if k in row})
            rows.append(row)
        store.write_table(org_id, record.app, record.table, pa.Table.from_pylist(rows, schema=t.schema) if rows else t.slice(0, 0))
        return True
    except (pa.ArrowException, OSError, ValueError, KeyError, TypeError):
        return False
