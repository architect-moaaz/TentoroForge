"""Answering a saved report or board for someone — a signed-in viewer, a link,
or a schedule — with the rows that someone may see (spec §4.2, §4.3).

- **Each person sees their own slice:** the viewer's rows.
- **Everyone sees the same numbers:** the owner's rows, for everyone.
- **A link:** the owner's rows, cut to what the link was made to show.
"""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from services.data_studio import boards as B
from services.data_studio import org as O
from services.data_studio import query as Q
from services.data_studio import slices, store
from services.data_studio.catalogue import Catalogue


@dataclass
class Reader:
    """Whose rows: an email, whether they see every row, and (for datasets) who they are."""
    email: str
    sees_all: bool
    who: Any = None


@dataclass
class Context:
    cat: Catalogue
    projects: dict[str, Any]
    manifest: dict[str, Any]
    org_id: Any = None

    def sources(self) -> dict[str, str]:
        return {k: (v or {}).get("source") or "none" for k, v in (self.manifest.get("apps") or {}).items()}


async def context(db: AsyncSession, org_id: uuid.UUID) -> Context:
    cat, found = await O.catalogue_for(db, org_id)
    return Context(cat=cat, projects={p.short_id: p for p in found}, manifest=store.manifest(org_id), org_id=org_id)


async def reader_for_user(db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID) -> Reader:
    """A person as a reader: their email, and whether they are an owner or admin of the organisation."""
    from models.auth import PlatformUser
    from models.org import InviteStatus, OrgMember

    from services.data_studio import access as A

    user = await db.get(PlatformUser, user_id)
    m = (await db.execute(select(OrgMember).where(OrgMember.org_id == org_id, OrgMember.user_id == user_id,
                                                 OrgMember.invite_status == InviteStatus.accepted))).scalar_one_or_none()
    role = str(getattr(getattr(m, "role", None), "value", getattr(m, "role", "")) or "")
    who = await A.who(db, org_id, user, m) if (user is not None and m is not None) else None
    return Reader(email=str(getattr(user, "email", "") or ""), sees_all=role in ("owner", "admin"), who=who)


#: How many links away a question can read: a field two links away (`query.MAX_HOPS`), shown by its label one further.
REACH = 3


def touched(cat: Catalogue, queries: list[dict[str, Any]]) -> list[Any]:
    """Every record type the queries can read: the one asked about, every record up to `REACH` links away (a field
    through links, plan 2026-12-23 part A) and every part of a combined record. Row rules are worked out for each of
    these; a record left out here would be read whole."""
    out: dict[str, Any] = {}
    todo: list[tuple[Any, int]] = []
    for q in queries:
        r = cat.record(((q or {}).get("from") or {}).get("record") or "")
        if r is not None:
            todo.append((r, 0))
    while todo:
        r, depth = todo.pop()
        if r.key in out and depth >= out[r.key][1]:
            continue
        out[r.key] = (r, depth)
        for p in r.union or []:
            part = cat.record(str(p.get("record") or ""))
            if part is not None:
                todo.append((part, depth))            # a part is the combined record itself, not a step away
        if depth < REACH:
            for f in r.fields:
                target = cat.record(f.links_to) if f.links_to else None
                if target is not None:
                    todo.append((target, depth + 1))
    return [r for r, _ in out.values()]


async def closed_to(db: AsyncSession, ctx: Context, reader: Reader, apps: set[str]) -> dict[str, str]:
    """Which of these apps the reader may not open: short id → name."""
    from services import app_access as aa

    projects = [p for k, p in ctx.projects.items() if k in apps]
    if not projects or ctx.org_id is None:
        return {}
    who = await aa.person(db, ctx.org_id, email=reader.email)
    rules = await aa.OrgRules.load(db, ctx.org_id, [p.id for p in projects])
    return {p.short_id: p.name for p in projects if not aa.decide(rules, who, p).allowed}


async def slice_for(db: AsyncSession, ctx: Context, reader: Reader, queries: list[dict[str, Any]]) -> slices.Slice:
    records = [r for r in touched(ctx.cat, queries) if not r.union]   # a combined record is read through its parts
    apps = [r for r in records if not r.app.startswith(("src_", "feed_"))]
    # AN APP CLOSED TO SOMEBODY IS CLOSED HERE TOO: its rows, whatever account
    # they may still hold inside it (`services.app_access`).
    shut: dict[str, str] = {} if reader.sees_all else await closed_to(db, ctx, reader, {r.app for r in apps})
    out = await slices.for_person(db, email=reader.email, sees_all=reader.sees_all, records=[r for r in apps if r.app not in shut],
                                  projects=ctx.projects, sources=ctx.sources())
    for r in apps:
        if r.app in shut:
            out.ids[r.key] = frozenset()
    out.notes += [f"{name} is for another department, so none of its rows are shown." for name in shut.values()]
    for r in records:
        if r.app.startswith(("src_", "feed_")):
            out.ids[r.key] = await dataset_rows(db, ctx, reader, r)
    return out


async def dataset_rows(db: AsyncSession, ctx: Context, reader: Reader, record: Any) -> frozenset[str] | None:
    """A dataset's rows for a person: none unless its source is shared with them;
    then all, or — when the table has row rules — the rows their rules allow."""
    import duckdb

    from models.data_studio import StudioItem
    from services.data_studio import access as A
    from services.data_studio import query as Q

    if reader.sees_all:
        return None
    prefix, kind = ("feed_", "feed") if record.app.startswith("feed_") else ("src_", "source")
    item = next((i for i in (await db.execute(select(StudioItem).where(StudioItem.kind == kind, StudioItem.org_id == ctx.org_id,
                                                                     StudioItem.deleted_at.is_(None)))).scalars().all()
                 if prefix + str(i.id).replace("-", "")[:8] == record.app), None)
    if item is None or reader.who is None or await A.level(db, item, reader.who) is None:
        return frozenset()
    table = next((t for t in (item.body or {}).get("tables") or [] if t.get("slug") == record.table), {})
    rules = table.get("row_rules") or []
    if not rules:
        return None
    mine = reader.who.principals()
    wheres = [r.get("where") or [] for r in rules if (r.get("principal_kind"), str(r.get("principal_id"))) in mine]
    if not wheres:
        return frozenset()
    ids: set[str] = set()
    for where in wheres:
        q = Q.check(ctx.cat, {"from": {"record": record.key}, "where": where})
        sx = Q._Sql(ctx.org_id, ctx.cat, record)
        conds = [sx.cond(c) for c in q.conditions()]
        sql = f"SELECT CAST(t.\"id\" AS VARCHAR) FROM {sx.source(record)} AS t" + (" WHERE " + " AND ".join(conds) if conds else "")
        con = duckdb.connect()
        try:
            Q.register(con, {"tables": sx.tables, "setup": sx.setup})
            ids |= {r[0] for r in con.execute(sql, sx.params).fetchall()}
        finally:
            con.close()
    return frozenset(ids)




def fresh_text(ctx: Context, apps: set[str]) -> str:
    import time
    parts = []
    for a in sorted(apps):
        m = (ctx.manifest.get("apps") or {}).get(a) or {}
        src = {"production": "Production data", "preview": "Preview data (not published)",
               "source": "From an outside source"}.get(m.get("source"), "Not copied")
        if m.get("synced_at") and m.get("source"):
            mins = max(0, int((time.time() - float(m["synced_at"])) // 60))
            src += (", copied just now" if mins < 1 else f", copied {mins} min ago" if mins < 120
                    else f", copied {mins // 60} h ago" if mins < 2880 else f", copied {mins // 1440} days ago")
        parts.append(src)
    return "; ".join(dict.fromkeys(parts)) or "No data copied yet"


async def reports_of(db: AsyncSession, org_id: uuid.UUID, body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The saved reports a board's tiles name, by id (deleted ones are absent)."""
    from models.data_studio import StudioItem

    ids = []
    for t in body.get("tiles") or []:
        try:
            if t.get("report_id"):
                ids.append(uuid.UUID(str(t["report_id"])))
        except ValueError:
            continue
    if not ids:
        return {}
    rows = (await db.execute(select(StudioItem).where(StudioItem.id.in_(ids), StudioItem.org_id == org_id,
                                                      StudioItem.deleted_at.is_(None), StudioItem.kind == "report"))).scalars().all()
    return {str(r.id): r.body or {} for r in rows}


async def run_item(db: AsyncSession, org_id: uuid.UUID, item: Any, *, viewer: Reader | None,
                   filters: list[dict[str, Any]] | None = None, period: str | None = None,
                   cut: list[dict[str, Any]] | None = None, drill: dict[str, Any] | None = None,
                   page: str | None = None, params: dict[str, Any] | None = None,
                   switches: dict[str, Any] | None = None, most: int | None = None,
                   draft: bool = False) -> dict[str, Any]:
    """A report's or a board's answer, as a board-shaped result ({"tiles": [...]}). With `drill`, only the drilled
    tile. The records behind a number are shown only when the rows are the viewer's own: a board that shows its
    owner's numbers, or a link, shares numbers, not the owner's records."""
    ctx = await context(db, org_id)
    if not draft:
        # what a board's viewers see: its published version when it has stages (an editor asks for the draft)
        from services.data_studio import items as I
        item = await I.live(db, item)
    body = item.body or {}
    if item.kind == "report":
        board = {"tiles": [{"id": "t1", "kind": "report", "title": item.name, "query": body.get("query"), "w": 4, "h": 2}],
                 "rows": body.get("rows", "own")}
        reports: dict[str, dict[str, Any]] = {}
    else:
        board, reports = body, await reports_of(db, org_id, body)
    queries = [B.tile_query(t, reports) for t in board.get("tiles") or [] if t.get("kind") != "text"]
    queries = [q for q in queries if q]
    same = cut is not None or board.get("rows") == "same" or viewer is None
    reader = await reader_for_user(db, org_id, item.owner_id) if same else viewer
    if drill and same and any(s.get("to") == "records" for s in B.drill_steps(drill)):
        raise Q.QueryProblem("This shows its owner's numbers, so the records behind them aren't shown here. "
                             "Drill down instead, or ask the owner.")
    if drill and same and any(s.get("by") for s in B.drill_steps(drill)):
        # the owner's numbers go down only the ways the report itself goes (its groupings, its saved drill path)
        raise Q.QueryProblem("This shows its owner's numbers, so it goes down only the way its report does. "
                             "Drill down, or ask the owner.")
    allowed = await slice_for(db, ctx, reader, queries)
    result = await asyncio.to_thread(B.run, org_id, ctx.cat, board, reports, allowed=allowed,
                                     filters=filters, period=period, cut=cut, drill=drill, page=page,
                                     params=params, switches=switches, most=most)
    apps = {r.app for r in (ctx.cat.record(((q.get("from") or {}).get("record")) or "") for q in queries) if r}
    if same:
        for t in result.get("tiles") or []:
            if isinstance(t.get("drill"), dict):
                t["drill"] = {**t["drill"], "by": []}       # nothing to pick from: see above
    result["fresh"] = fresh_text(ctx, apps)
    result["notes"] = list(dict.fromkeys(allowed.notes))
    result["rows_mode"] = "link" if cut is not None else ("same" if same else "own")
    result["filter_options"] = B.filter_options(ctx.cat, board, reports)
    return result
