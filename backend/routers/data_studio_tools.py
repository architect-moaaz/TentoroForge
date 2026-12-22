"""Data Studio's Tools page: the organisation's Power BI workspace, managed from Studio (plan 2026-12-22 §6.2, phase 6).

Under /api/orgs/{org_id}/studio/tools, for data owners. The connection itself (tenant, app, secret, workspace) is made
and tested in Connections; here Studio lists what is in the workspace, chooses which semantic models refresh after
each copy, refreshes one now, and puts a report on a board.
"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from pydantic import Field as PField
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from routers.data_studio import _ctx
from services.data_studio import access as A
from services.data_studio import items as I
from services.data_studio import powerbi as P
from services.data_studio import tools as T
from services.features import feature_gate

router = APIRouter(prefix="/api/orgs/{org_id}/studio/tools", tags=["data-studio-tools"],
                   dependencies=[Depends(feature_gate("data_studio"))])


def _owner(c: Any) -> None:
    if not A.is_data_owner(c.who, c.settings):
        raise HTTPException(status_code=403, detail="Outside BI tools are managed by the organisation's data owners.")


async def _conn(db: AsyncSession, org_id: uuid.UUID, connection_id: str) -> tuple[Any, dict[str, str]]:
    try:
        return await T.connection(db, org_id, connection_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("")
async def tools(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Each Power BI connection: its workspace's reports and models (or why they can't be read), which models refresh
    after a copy, and how each model's last refresh from Studio went."""
    from services.connections import store as S

    c = await _ctx(org_id, user, db)
    _owner(c)
    cfg = T.config_of(c.org)
    runs = await T.last_runs(db, org_id)
    out = []
    for row in await S.list_for_org(db, org_id):
        if row.connector != "powerbi":
            continue
        one: dict[str, Any] = {"id": str(row.id), "label": row.label,
                               "refresh_after_copy": [m["id"] for m in (cfg.get(str(row.id)) or {}).get("models") or []],
                               "runs": [r for r in runs if r["connection"] == str(row.id)]}
        try:
            _, keys = await T.connection(db, org_id, str(row.id))
            one.update(await P.listing(keys))
        except (ValueError, P.PowerBIProblem) as exc:
            one["error"] = str(exc)
        out.append(one)
    return {"powerbi": out, "untried": "Power BI is built to Microsoft's documented API and has not yet been tried "
                                       "against a real workspace."}


class RefreshIn(BaseModel):
    #: The models that refresh after each copy: [{id, name}] as the listing gave them.
    models: list[dict[str, Any]] = PField(default_factory=list, max_length=T.MAX_MODELS)


@router.put("/{connection_id}")
async def choose(org_id: uuid.UUID, connection_id: str, body: RefreshIn, user: PlatformUser = Depends(get_current_user),
                 db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _ctx(org_id, user, db)
    _owner(c)
    await _conn(db, org_id, connection_id)
    models = []
    for m in body.models:
        mid = str((m or {}).get("id") or "").strip()
        if not mid or len(mid) > 64:
            raise HTTPException(status_code=422, detail="Each model is the id Power BI gave it.")
        models.append({"id": mid, "name": str(m.get("name") or mid)[:200]})
    models = list({m["id"]: m for m in models}.values())
    old = T.config_of(c.org).get(connection_id) or {}
    from services.data_studio import store
    # From the next copy on: the copy already made is not acted on again.
    T.set_config(c.org, connection_id, {"models": models, "set_by": str(c.who.user_id),
                                        "seen_copy": old.get("seen_copy") or float(store.manifest(org_id).get("finished_at") or 0)}
                 if models else None)
    await I.event(db, org_id, None, c.who.email, "tool_changed", {"tool": "powerbi", "connection": connection_id,
                                                                  "refresh_after_copy": [m["name"] for m in models]})
    await db.commit()
    return {"refresh_after_copy": [m["id"] for m in models]}


@router.post("/{connection_id}/models/{model_id}/refresh", status_code=202)
async def refresh_now(org_id: uuid.UUID, connection_id: str, model_id: str, name: str | None = None,
                      user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _ctx(org_id, user, db)
    _owner(c)
    _, keys = await _conn(db, org_id, connection_id)
    run = await T.start_refresh(db, org_id, connection_id, {"id": model_id, "name": name or model_id}, keys,
                                by=c.who.user_id, why="by_hand")
    await db.commit()
    if run.status == "failed":
        raise HTTPException(status_code=502, detail=run.message)
    return {"run_id": str(run.id), "status": run.status, "said": run.message}


class TileIn(BaseModel):
    board_id: uuid.UUID
    report_id: str = PField(min_length=1, max_length=64)
    title: str = PField(min_length=1, max_length=160)


@router.post("/{connection_id}/to-board", status_code=201)
async def to_board(org_id: uuid.UUID, connection_id: str, body: TileIn, user: PlatformUser = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """A Power BI report as a tile at the end of a board the person may edit."""
    c = await _ctx(org_id, user, db)
    _owner(c)
    await _conn(db, org_id, connection_id)
    item, have = await I.get(db, org_id, body.board_id, c.who, "editor", kind="board")
    b = dict(item.body or {})
    tiles = list(b.get("tiles") or [])
    tid = f"pbi{len(tiles) + 1}-{uuid.uuid4().hex[:4]}"
    tiles.append({"id": tid, "kind": "powerbi", "connection": connection_id, "report": body.report_id,
                  "title": body.title, "w": 4, "h": 3})
    await I.save(db, item, c.who, name=item.name, body=I.clean("board", {**b, "tiles": tiles}))
    await db.commit()
    return {"board_id": str(item.id), "tile_id": tid}
