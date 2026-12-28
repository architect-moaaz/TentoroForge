"""A Data Studio board on an app page (plan 2026-12-22-data-studio-bi.md §4.4, phase 5).

Placing — /api/orgs/{org_id}/studio/… — needs edit rights on the board and being allowed to create in Studio (the
same as putting a report on an app page). The frame — /api/studio-embeds/{id}/… — takes no sign-in: the app the board
was placed on says who is signed in, signed with its own Data Studio key (`services.data_studio.embeds`), and that
person sees their own rows.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import html
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from routers.data_studio import _ctx
from routers import data_studio_app_charts as RA
from routers.data_studio_app_charts import _editor, _may_change
from services.data_studio import embeds as E
from services.data_studio import items as I
from services.data_studio import query as Q
from services.data_studio import runner as R
from services.features import feature_gate

manage = APIRouter(prefix="/api/orgs/{org_id}/studio", tags=["data-studio-embeds"],
                   dependencies=[Depends(feature_gate("data_studio"))])
frame = APIRouter(prefix="/api/studio-embeds", tags=["data-studio-embed-frame"])


class EmbedIn(BaseModel):
    app: str
    #: The page to put it on. Left out: only made, with the line to put in a page by hand.
    page_id: str | None = None


def _place(project: Any, page_id: str, embed: str, title: str) -> dict[str, Any]:
    from services.react_editor import service
    from services.react_editor.service import EditorError

    try:
        page = service.open_page(project, page_id, annotate=False)
        if not page.get("coded"):
            return {"in_code": False, "says": "This page is laid out automatically, so the board can't be added to it. "
                                              "Put it on a page with its own code, or add the line below to one."}
        res = service.apply(project, page_id, base_revision=page["revision"], ops=E.page_ops(page["model"], embed, title),
                            label=f"Data Studio: add the board “{title}”", kind="edit")
    except EditorError as exc:
        return {"in_code": False, "says": str(exc)}
    return {"in_code": True, "revision": res.get("revision")}


def _frame_files(output_dir: str) -> list[str]:
    """The frame's platform files in the app, now (a publish or a sync keeps them current after)."""
    import shutil
    from pathlib import Path

    from services.data_studio import doorway
    from services.smith import sync_app

    root = doorway._app_root(output_dir)
    foundation = Path(sync_app.__file__).resolve().parents[2] / "templates" / "app-foundation"
    wrote = []
    for rel in ("src/lib/studio-embed.ts", "src/app/api/forge/studio/embed/[id]/route.ts", "src/components/StudioBoard.tsx"):
        src, dst = foundation / rel, root / rel
        if src.is_file() and (root / "package.json").is_file() and (not dst.is_file() or dst.read_bytes() != src.read_bytes()):
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            wrote.append(rel)
    return wrote


@manage.post("/items/{item_id}/embeds", status_code=201)
async def place(org_id: uuid.UUID, item_id: uuid.UUID, body: EmbedIn, user: PlatformUser = Depends(get_current_user),
                db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Put a board on one of the organisation's app pages. Each person signed in to the app sees their own rows."""
    from models.data_studio import StudioEmbed
    from services.data_studio import doorway

    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, item_id, c.who, "editor")
    if item.kind != "board":
        raise HTTPException(status_code=422, detail="Only a board goes on an app page this way. A report about one "
                                                    "app's records becomes one of that app's own charts instead.")
    _may_change(c)
    p = await RA._project(db, org_id, body.app)
    door = doorway.state(p.output_dir)
    e = StudioEmbed(org_id=org_id, item_id=item.id, app=p.short_id, page_id=body.page_id, created_by=c.who.user_id)
    db.add(e)
    await db.flush()
    out = E.view(e, item.name)
    wrote = await asyncio.to_thread(_frame_files, p.output_dir)
    if body.page_id:
        out["placed"] = await asyncio.to_thread(_place, _editor(p.output_dir), body.page_id, str(e.id), item.name)
    out["files"] = wrote
    out["door"] = door
    if not door["ready"]:
        out["note"] = (f"{p.name} can't say who is signed in until it has Data Studio's key: prepare it on the Apps "
                       "tab, or publish it again.")
    else:
        out["note"] = (f"In {p.name}'s Preview now. Test and Production show it after {p.name} is published again — "
                       "on the app's own page.")
    await I.event(db, org_id, item.id, c.who.email, "embed_made", {"app": p.short_id, "page": body.page_id, "embed": str(e.id)})
    await db.commit()
    return out


@manage.get("/items/{item_id}/embeds")
async def list_embeds(org_id: uuid.UUID, item_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    from models.data_studio import StudioEmbed
    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, item_id, c.who)
    rows = (await db.execute(select(StudioEmbed).where(StudioEmbed.item_id == item.id)
                             .order_by(StudioEmbed.created_at.desc()))).scalars().all()
    return [E.view(e, item.name) for e in rows]


@manage.delete("/embeds/{embed_id}", status_code=204)
async def turn_off(org_id: uuid.UUID, embed_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)) -> Response:
    """The frame shows nothing from now on; the line stays in the page until someone takes it out."""
    from models.data_studio import StudioEmbed
    c = await _ctx(org_id, user, db)
    e = await db.get(StudioEmbed, embed_id)
    if e is None or e.org_id != org_id:
        raise HTTPException(status_code=404, detail="No such board on an app page.")
    await I.get(db, org_id, e.item_id, c.who, "editor")
    if e.revoked_at is None:
        e.revoked_at = dt.datetime.now(dt.timezone.utc)
        await I.event(db, org_id, e.item_id, c.who.email, "embed_off", {"app": e.app, "embed": str(e.id)})
        await db.commit()
    return Response(status_code=204)


# ── the frame ──────────────────────────────────────────────────────────────

def _words(text: str, status: int) -> HTMLResponse:
    return HTMLResponse(f"<!doctype html><meta charset='utf-8'><meta name='robots' content='noindex'>"
                        f"<body style='margin:0;font:14px/1.5 system-ui,sans-serif;color:#555;padding:24px'>"
                        f"{html.escape(text)}</body>", status_code=status, headers={"Cache-Control": "no-store"})


async def _embed(db: AsyncSession, embed_id: uuid.UUID) -> tuple[Any, Any]:
    from models.data_studio import StudioEmbed, StudioItem
    from services.features import require_enabled

    e = await db.get(StudioEmbed, embed_id)
    if e is None:
        raise E.Refused("This board is not here.")
    if e.revoked_at is not None:
        raise E.Refused("This board was taken off this page in Data Studio.")
    item = await db.get(StudioItem, e.item_id)
    if item is None or item.deleted_at is not None:
        raise E.Refused("This board was deleted in Data Studio.")
    try:
        await require_enabled(db, e.org_id, "data_studio")
    except HTTPException:
        raise E.Refused("Data Studio is turned off for this organisation.") from None
    return e, item


@frame.get("/{embed_id}/open")
async def open_frame(embed_id: uuid.UUID, t: str, db: AsyncSession = Depends(get_db)) -> Response:
    """Where the app's frame lands: the app's signature is checked once, then the frame is sent on to the board's page
    with a grant of Studio's own (in the address's #, which no server sees)."""
    from services.app_settings import studio_key

    try:
        e, item = await _embed(db, embed_id)
        try:
            p = await RA._project(db, e.org_id, e.app)
        except HTTPException:
            raise E.Refused("The app this board was put on is no longer in the organisation.") from None
        key = studio_key(p.output_dir, make=False)
        if not key:
            raise E.Refused("The app this board is on can't say who is signed in yet. Publish it again.")
        email = E.read_app_signature(key, str(e.id), t)
        g = E.grant(str(e.id), email)
    except E.Refused as exc:
        return _words(str(exc), 403)
    from config import FORGE_PUBLIC_URL
    return RedirectResponse(f"{FORGE_PUBLIC_URL}/e/{e.id}#g={g}", status_code=303,
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


class RunIn(BaseModel):
    grant: str
    filters: list[dict[str, Any]] | None = None
    period: str | None = None
    drill: dict[str, Any] | None = None
    page: str | None = None
    params: dict[str, float] | None = None
    switches: dict[str, int] | None = None


@frame.post("/{embed_id}/run")
async def run_frame(embed_id: uuid.UUID, body: RunIn, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    try:
        e, item = await _embed(db, embed_id)
        email = E.read_grant(str(e.id), body.grant)
    except E.Refused as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    who = await E.reader(db, e.org_id, email)
    try:
        result = await R.run_item(db, e.org_id, item, viewer=who, filters=body.filters, period=body.period, drill=body.drill,
                                  page=body.page, params=body.params, switches=body.switches)
    except Q.QueryProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not (body.drill or body.filters or body.period or body.page or body.params or body.switches):     # a click on the open board is not another open
        e.opens = (e.opens or 0) + 1
        e.last_opened_at = dt.datetime.now(dt.timezone.utc)
        await db.commit()
    from routers.data_studio_links import _layout
    shown = await I.live(db, item)
    return {"name": shown.name, "kind": item.kind, "who": email, "layout": _layout(shown.body or {}),
            **result}

