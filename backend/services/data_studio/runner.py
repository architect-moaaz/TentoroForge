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
    """Whose rows: an email and whether they see every row."""
    email: str
    sees_all: bool


@dataclass
class Context:
    cat: Catalogue
    projects: dict[str, Any]
    manifest: dict[str, Any]

    def sources(self) -> dict[str, str]:
        return {k: (v or {}).get("source") or "none" for k, v in (self.manifest.get("apps") or {}).items()}


async def context(db: AsyncSession, org_id: uuid.UUID) -> Context:
    cat, found = await O.catalogue_for(db, org_id)
    return Context(cat=cat, projects={p.short_id: p for p in found}, manifest=store.manifest(org_id))


async def reader_for_user(db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID) -> Reader:
    """A person as a reader: their email, and whether they are an owner or admin of the organisation."""
    from models.auth import PlatformUser
    from models.org import InviteStatus, OrgMember

    user = await db.get(PlatformUser, user_id)
    m = (await db.execute(select(OrgMember).where(OrgMember.org_id == org_id, OrgMember.user_id == user_id,
                                                 OrgMember.invite_status == InviteStatus.accepted))).scalar_one_or_none()
    role = str(getattr(getattr(m, "role", None), "value", getattr(m, "role", "")) or "")
    return Reader(email=str(getattr(user, "email", "") or ""), sees_all=role in ("owner", "admin"))


def touched(cat: Catalogue, queries: list[dict[str, Any]]) -> list[Any]:
    """Every record type the queries read, linked ones included."""
    out: dict[str, Any] = {}
    for q in queries:
        r = cat.record(((q or {}).get("from") or {}).get("record") or "")
        if r is None:
            continue
        out[r.key] = r
        for f in r.fields:
            if f.links_to and cat.record(f.links_to):
                out[f.links_to] = cat.record(f.links_to)
    return list(out.values())


async def slice_for(db: AsyncSession, ctx: Context, reader: Reader, queries: list[dict[str, Any]]) -> slices.Slice:
    return await slices.for_person(db, email=reader.email, sees_all=reader.sees_all,
                                   records=touched(ctx.cat, queries), projects=ctx.projects, sources=ctx.sources())


def fresh_text(ctx: Context, apps: set[str]) -> str:
    import time
    parts = []
    for a in sorted(apps):
        m = (ctx.manifest.get("apps") or {}).get(a) or {}
        src = {"production": "Production data", "preview": "Preview data (not published)"}.get(m.get("source"), "Not copied")
        if m.get("synced_at"):
            mins = max(0, int((time.time() - float(m["synced_at"])) // 60))
            src += f", copied {mins} min ago" if mins < 120 else f", copied {mins // 60} h ago"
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
                   cut: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """A report's or a board's answer, as a board-shaped result ({"tiles": [...]})."""
    ctx = await context(db, org_id)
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
    allowed = await slice_for(db, ctx, reader, queries)
    result = await asyncio.to_thread(B.run, org_id, ctx.cat, board, reports, allowed=allowed,
                                     filters=filters, period=period, cut=cut)
    apps = {r.app for r in (ctx.cat.record(((q.get("from") or {}).get("record")) or "") for q in queries) if r}
    result["fresh"] = fresh_text(ctx, apps)
    result["notes"] = list(dict.fromkeys(allowed.notes))
    result["rows_mode"] = "link" if cut is not None else ("same" if same else "own")
    result["filter_options"] = B.filter_options(ctx.cat, board, reports)
    return result
