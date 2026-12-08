"""An outside source's tables as datasets on the map (spec §5, §8.3, §8.4).

A source is a studio item: its kind, the settings safe to show, its secrets
sealed, and the tables a person ticked — each "bring in a copy" or "read live".
A copied table lands in the organisation store under the source's own folder;
a live one is read in place at question time. Either way it joins the
catalogue like an app's record type, with fields inferred from its columns.

Files that arrive with problems keep the run going: bad rows go to "Needs a
look"; a column that was not there before waits to be added ("This week's file
has a new column 'Region' — add it?"); a file already read is not read again.
"""
from __future__ import annotations

import time
from typing import Any

from services.data_studio import catalogue as C
from services.data_studio import sealed, sources, store


def app_id(item_id: Any) -> str:
    return "src_" + str(item_id).replace("-", "")[:8]


def config(item: Any) -> dict[str, Any]:
    body = item.body or {}
    return {**(body.get("settings") or {}), **(sealed.unseal(item.sealed) or {}),
            **({"uploaded": body.get("uploaded")} if body.get("uploaded") else {})}


def kind_of(arrow_type: Any) -> str:
    import pyarrow.types as T
    if T.is_boolean(arrow_type):
        return "flag"
    if T.is_integer(arrow_type) or T.is_floating(arrow_type) or T.is_decimal(arrow_type):
        return "number"
    if T.is_date(arrow_type):
        return "date"
    if T.is_timestamp(arrow_type):
        return "time"
    return "text"


def fields_of(arrow: Any) -> list[dict[str, Any]]:
    out = []
    for f in arrow.schema:
        if f.name == "id":
            continue
        out.append({"name": sources.slug(f.name), "column": f.name, "label": C.words(f.name), "kind": kind_of(f.type)})
    return out


def normalise(arrow: Any, fields: list[dict[str, Any]]) -> tuple[Any, list[str]]:
    """The table with the dataset's own columns (by field name), an `id` per
    row, and the columns that are new since the fields were chosen."""
    import pyarrow as pa

    by_col = {f.name: f for f in arrow.schema}
    known = {f["column"] for f in fields}
    new = [c for c in by_col if c not in known and c != "id"]
    cols: dict[str, Any] = {}
    ids = arrow.column("id").cast(pa.string()) if "id" in by_col else pa.array([str(i + 1) for i in range(arrow.num_rows)])
    cols["id"] = ids
    for f in fields:
        if f["column"] in by_col:
            cols[f["name"]] = arrow.column(f["column"])
        else:
            cols[f["name"]] = pa.nulls(arrow.num_rows)
    return pa.table(cols), new


def records_of(item: Any) -> tuple[C.App | None, list[C.Link]]:
    """The source's used tables as catalogue record types."""
    body = item.body or {}
    sid = app_id(item.id)
    records = []
    cfg = None
    for t in body.get("tables") or []:
        if not t.get("use"):
            continue
        live = None
        if t.get("mode") == "live":
            cfg = cfg if cfg is not None else config(item)
            live = {"kind": body.get("kind"), "cfg": cfg, "table": t["name"]}
        records.append(C.RecordType(
            key=f"{sid}.{t['slug']}", app=sid, app_name=item.name, entity_id=t["slug"], name=t.get("label") or C.words(t["name"]),
            table=t["slug"], description=t.get("description") or "", label_field="",
            fields=[C.Field(name=f["name"], column=f["name"], label=f.get("label") or C.words(f["name"]), kind=f.get("kind", "text"))
                    for f in t.get("fields") or []],
            live=live))
    if not records:
        return None, []
    return C.App(short_id=sid, name=item.name, output_dir="", records=records, kind="source"), []


def copy(org_id: Any, item: Any) -> dict[str, Any]:
    """Bring in a copy of every ticked "copy" table. Returns what the run did:
    per table rows, set-aside rows, new columns waiting, files seen."""
    body = item.body or {}
    kind = body.get("kind")
    a = sources.adapter(kind)
    cfg = config(item)
    sid = app_id(item.id)
    report: dict[str, Any] = {"tables": {}, "set_aside": [], "pending": {}, "seen": list(body.get("seen") or [])}
    for t in body.get("tables") or []:
        if not t.get("use") or t.get("mode") == "live":
            continue
        try:
            if kind == "sftp":
                import pyarrow as pa
                arrow, aside = a.read(cfg, t["name"], seen=set(report["seen"]))
                report["seen"] += sorted(getattr(a, "last_seen", set()))
                report["set_aside"] += [{**x, "table": t["slug"]} for x in aside]
                if arrow is None:
                    report["tables"][t["slug"]] = {"rows": t.get("rows") or 0, "note": "No new files."}
                    continue
                fields = t.get("fields") or fields_of(arrow)
                part, new_cols = normalise(arrow, fields)
                if store.has_table(org_id, sid, t["slug"]):
                    before = store.read_table(org_id, sid, t["slug"])
                    part = part.set_column(0, "id", pa.array([str(before.num_rows + i + 1) for i in range(part.num_rows)]))
                    part = pa.concat_tables([before, part], promote_options="default")
                store.write_table(org_id, sid, t["slug"], part)
                report["tables"][t["slug"]] = {"rows": part.num_rows, "fields": [f["name"] for f in fields]}
                if new_cols:
                    report["pending"][t["slug"]] = new_cols
                continue
            if kind == "file":
                arrow, aside = store.read_table(org_id, sid, "_upload_" + t["slug"]), []
            else:
                arrow, aside = a.read(cfg, t["name"])
            table, new_cols = normalise(arrow, t.get("fields") or fields_of(arrow))
            store.write_table(org_id, sid, t["slug"], table)
            report["tables"][t["slug"]] = {"rows": table.num_rows, "fields": [f["name"] for f in t.get("fields") or []]}
            report["set_aside"] += [{**x, "table": t["slug"]} for x in aside]
            if new_cols:
                report["pending"][t["slug"]] = new_cols
        except sources.SourceProblem as exc:
            report["tables"][t["slug"]] = {"rows": 0, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001 — one table failing is said, the rest still copy
            report["tables"][t["slug"]] = {"rows": 0, "error": f"Could not read it: {type(exc).__name__}"}
    m = store.manifest(org_id)
    apps = dict(m.get("apps") or {})
    apps[sid] = {"source": "source", "synced_at": time.time(), "tables": report["tables"]}
    store.update_manifest(org_id, apps=apps)
    return report


def upload(org_id: Any, item: Any, filename: str, data: bytes) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """An uploaded file's tables, kept as the source's raw copy; returns the
    tables found (for the person to tick) and the rows set aside."""
    tables, aside = sources.parse_file(filename, data)
    sid = app_id(item.id)
    found = {}
    for name, arrow in tables.items():
        store.write_table(org_id, sid, "_upload_" + name, arrow)
        found[name] = {"name": name, "rows": arrow.num_rows, "columns": sources.columns_of(arrow),
                       "fields": fields_of(arrow), "fingerprint": sources.fingerprint(data)}
    return found, aside
