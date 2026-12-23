"""Copy each app's records into the organisation store (spec §7.2).

Questions never touch an app's own database: this copies what the catalogue
names into Parquet, and every question reads the copy.

Which database: a published app's **Production** database (its Neon project,
reached the same way publishing reaches it); an app that was never published
has only the database it runs on here, which is copied and labelled
"preview" so nobody mistakes demo rows for real ones.

Phase 1 copies whole tables each time. Keeping the copy fresh from the apps'
record events (spec §7.2) replaces this loop, not its output.

Sensitive fields are never copied: phase 1 has no per-viewer access, so a
sensitive value has nowhere it may safely be shown.
"""
from __future__ import annotations

import datetime as dt
import decimal
import logging
import time
import uuid
from typing import Any, Callable, Iterable

from services.data_studio import store
from services.data_studio.catalogue import App, Catalogue, RecordType

logger = logging.getLogger(__name__)

#: Columns every Forge table may carry that a question can use: when a row was
#: made or changed. Copied when the table has them.
_ALWAYS = ("id", "created_at", "updated_at")
#: A table larger than this is copied up to it and says so; a later phase reads
#: such tables live instead.
MAX_ROWS = 2_000_000
_BATCH = 5000


def plain(v: Any) -> Any:
    """A database value as Parquet stores it."""
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return None
    if isinstance(v, (dict, list)):
        return None
    if isinstance(v, dt.time):
        return v.isoformat()
    return v


def columns_to_copy(record: RecordType, present: Iterable[str]) -> list[tuple[str, str]]:
    """`(column, name)` pairs to copy: every non-sensitive catalogue field the
    table really has, plus its id and timestamps. Never a sensitive one.

    A design field stored in one of those columns is copied under its own name
    as well. An app can name one `createdAt`, kept in `created_at`: the copy held only
    `created_at`, so the catalogue dropped `createdAt` and every tile counting
    "this month" by it said "has no field createdAt" (forge-v3, 2026-12-23).
    Pairs are told apart by the name they are copied as, not by the column."""
    have = set(present)
    out: list[tuple[str, str]] = []
    for c in _ALWAYS:
        if c in have:
            out.append((c, c))
    named = {n for _, n in out}
    for f in record.fields:
        if f.sensitive or f.virtual or f.column not in have or f.name in named:
            continue
        out.append((f.column, f.name))
        named.add(f.name)
    return out


def copy_table(rows: Iterable[tuple], names: list[str]) -> tuple[Any, bool]:
    """Rows → an Arrow table with the catalogue's field names; True when cut at MAX_ROWS."""
    import pyarrow as pa

    data: list[dict[str, Any]] = []
    cut = False
    for i, row in enumerate(rows):
        if i >= MAX_ROWS:
            cut = True
            break
        data.append({n: plain(v) for n, v in zip(names, row)})
    if not data:
        return pa.table({n: pa.array([], type=pa.string()) for n in names}), False
    return pa.Table.from_pylist(data), cut


def _pg_reader(url: str):
    """Read-only access to one app database: the columns a table has, and its rows."""
    import psycopg2

    con = psycopg2.connect(url, connect_timeout=15, options="-c default_transaction_read_only=on")

    def columns(table: str) -> list[str]:
        with con.cursor() as cur:
            cur.execute("SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = %s", (table,))
            return [r[0] for r in cur.fetchall()]

    def rows(table: str, cols: list[str]):
        from psycopg2 import sql
        with con.cursor(name=f"studio_{uuid.uuid4().hex[:8]}") as cur:
            cur.itersize = _BATCH
            cur.execute(sql.SQL("SELECT {} FROM {}").format(
                sql.SQL(", ").join(sql.Identifier(c) for c in cols), sql.Identifier(table)))
            yield from cur

    return con, columns, rows


def digest_of(arrow: Any) -> str:
    """What this table holds, as one short string: the same rows in any order give the same string, and any row
    added, removed or changed gives another. A feed that runs "when the app's data changes" compares these."""
    import duckdb

    con = duckdb.connect()
    try:
        con.register("t_", arrow)
        n, h = con.execute("SELECT count(*), coalesce(sum(CAST(hash(t) AS HUGEINT)), 0) FROM t_ AS t").fetchone()
    finally:
        con.close()
    return f"{n}:{h:x}"


def copy_app(org_id: uuid.UUID, app: App, url: str, source: str,
             reader: Callable[[str], tuple[Any, Callable, Callable]] = _pg_reader) -> dict[str, Any]:
    """Copy one app's record types. Returns what the manifest records for it."""
    started = time.time()
    tables: dict[str, Any] = {}
    con, columns, rows = reader(url)
    try:
        for record in app.records:
            try:
                pairs = columns_to_copy(record, columns(record.table))
                if not pairs:
                    tables[record.table] = {"rows": 0, "error": "This record type has no table yet."}
                    continue
                arrow, cut = copy_table(rows(record.table, [c for c, _ in pairs]), [n for _, n in pairs])
                store.write_table(org_id, app.short_id, record.table, arrow)
                digest = digest_of(arrow)
                tables[record.table] = {"rows": arrow.num_rows, "cut": cut, "fields": [n for _, n in pairs], "digest": digest}
                try:                     # the day's copy, for "as at" (plan 2026-12-27 part 3); never fails the copy
                    store.keep_history(org_id, app.short_id, record.table, arrow, digest)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[studio] %s.%s: today's copy not kept for history: %s", app.short_id, record.table, exc)
            except Exception as exc:  # noqa: BLE001 — one table failing is said, the rest still copy
                logger.warning("[studio] %s.%s not copied: %s", app.short_id, record.table, exc)
                tables[record.table] = {"rows": 0, "error": _plain_error(exc)}
                try:
                    con.rollback()
                except Exception:  # noqa: BLE001
                    pass
    finally:
        try:
            con.close()
        except Exception:  # noqa: BLE001
            pass
    return {"source": source, "synced_at": time.time(), "seconds": round(time.time() - started, 1),
            "tables": tables}


def _plain_error(exc: Exception) -> str:
    text = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
    if "database" in text and "does not exist" in text:
        return "The app's database is not there yet — open the app's preview once to make it."
    if "does not exist" in text:
        return "The app's database does not have this table yet."
    if "could not connect" in text.lower() or "timeout" in text.lower():
        return "Could not reach the app's database."
    return text[:200]


def copy_all(org_id: uuid.UUID, cat: Catalogue, where: dict[str, tuple[str, str]],
             reader: Callable[[str], tuple[Any, Callable, Callable]] = _pg_reader) -> dict[str, Any]:
    """Copy every app the catalogue holds. `where` maps app short id →
    (database url, "production" | "preview"); an app missing from it is said."""
    store.update_manifest(org_id, state="copying", started_at=time.time())
    known = {a.short_id for a in cat.apps}
    # an app that left the organisation (or lost its Blueprint) leaves the manifest too
    apps: dict[str, Any] = {k: v for k, v in (store.manifest(org_id).get("apps") or {}).items() if k in known}
    for app in cat.apps:
        if getattr(app, "kind", "app") != "app":
            continue                     # an outside source is copied by its own run (`datasets.copy`)
        target = where.get(app.short_id)
        if not target or not target[0]:
            apps[app.short_id] = {"source": "none", "synced_at": time.time(), "tables": {},
                                  "error": "This app has no database to read yet — publish it or open its preview once."}
            continue
        try:
            apps[app.short_id] = copy_app(org_id, app, target[0], target[1], reader)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[studio] %s not copied: %s", app.short_id, exc)
            apps[app.short_id] = {"source": target[1], "synced_at": time.time(), "tables": {},
                                  "error": _plain_error(exc)}
        store.update_manifest(org_id, apps=apps)
    return store.update_manifest(org_id, apps=apps, state="ready", finished_at=time.time())
