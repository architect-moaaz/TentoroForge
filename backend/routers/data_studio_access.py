"""Asking for access to a Data Studio item (spec §4.1).

Opening something you cannot see offers "Ask for access"; its owner (or an organisation owner or admin) gets a
one-tap Approve or Decline. Approving adds the person to the item's share list at the level they asked for,
through the same share list the Share box edits, so nothing here opens a second way in.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field as PField
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from routers.data_studio import _ctx
from services.data_studio import access as A
from services.data_studio import items as I
from services.features import feature_gate

router = APIRouter(prefix="/api/orgs/{org_id}/studio", tags=["data-studio"],
                   dependencies=[Depends(feature_gate("data_studio"))])


def _row(r: Any, item: Any) -> dict[str, Any]:
    return {"id": str(r.id), "item_id": str(r.item_id), "item_name": item.name if item else "(deleted)",
            "item_kind": item.kind if item else "", "who": r.requester_email, "level": r.level, "note": r.note,
            "status": r.status, "asked_at": r.created_at.isoformat() if r.created_at else None,
            "decided_by": r.decided_by, "decided_at": r.decided_at.isoformat() if r.decided_at else None}


class AskIn(BaseModel):
    level: str = "viewer"
    note: str = PField(default="", max_length=500)


@router.post("/items/{item_id}/access-requests", status_code=201)
async def ask(org_id: uuid.UUID, item_id: uuid.UUID, body: AskIn, user: PlatformUser = Depends(get_current_user),
              db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    from models.data_studio import StudioAccessRequest, StudioItem

    c = await _ctx(org_id, user, db)
    item = await db.get(StudioItem, item_id)
    if item is None or item.org_id != org_id or item.deleted_at is not None:
        raise HTTPException(status_code=404, detail="That is not here, or it was deleted.")
    if body.level not in ("viewer", "editor"):
        raise HTTPException(status_code=422, detail="Ask to view it or to edit it.")
    have = await A.level(db, item, c.who)
    if A.at_least(have, body.level):
        raise HTTPException(status_code=409, detail="You can already do that with this.")
    open_one = (await db.execute(select(StudioAccessRequest).where(
        StudioAccessRequest.item_id == item.id, StudioAccessRequest.requester_id == c.who.user_id,
        StudioAccessRequest.status == "pending"))).scalar_one_or_none()
    if open_one is not None:
        # asking twice is not a second ask; asking for more than before changes the ask
        if A.LEVELS[body.level] > A.LEVELS[open_one.level]:
            open_one.level = body.level
        if body.note.strip():
            open_one.note = body.note.strip()
        await db.commit()
        return _row(open_one, item)
    r = StudioAccessRequest(org_id=org_id, item_id=item.id, requester_id=c.who.user_id, requester_email=c.who.email,
                            level=body.level, note=body.note.strip())
    db.add(r)
    await I.event(db, org_id, item.id, c.who.email, "access_asked", {"level": body.level})
    await db.commit()
    await db.refresh(r)
    return _row(r, item)


@router.get("/access-requests")
async def requests(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """`waiting`: asks I may answer (an item I own; an organisation owner or admin sees all). `mine`: what I asked."""
    from models.data_studio import StudioAccessRequest, StudioItem

    c = await _ctx(org_id, user, db)
    q = select(StudioAccessRequest).where(StudioAccessRequest.org_id == org_id).order_by(StudioAccessRequest.created_at.desc())
    rows = (await db.execute(q.limit(300))).scalars().all()
    ids = {r.item_id for r in rows}
    found = {i.id: i for i in (await db.execute(select(StudioItem).where(StudioItem.id.in_(ids)))).scalars().all()} if ids else {}
    waiting, mine = [], []
    for r in rows:
        item = found.get(r.item_id)
        if r.requester_id == c.who.user_id:
            mine.append(_row(r, item))
        if r.status == "pending" and item is not None and item.deleted_at is None and (c.who.is_admin or item.owner_id == c.who.user_id):
            waiting.append(_row(r, item))
    return {"waiting": waiting, "mine": mine[:50]}


class DecideIn(BaseModel):
    approve: bool


@router.post("/access-requests/{request_id}/decision")
async def decide(org_id: uuid.UUID, request_id: uuid.UUID, body: DecideIn, user: PlatformUser = Depends(get_current_user),
                 db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    from models.data_studio import StudioAccessRequest, StudioItem, StudioShare
    from models.org import InviteStatus, OrgMember

    c = await _ctx(org_id, user, db)
    r = await db.get(StudioAccessRequest, request_id)
    item = await db.get(StudioItem, r.item_id) if r is not None else None
    if r is None or r.org_id != org_id or item is None or item.deleted_at is not None:
        raise HTTPException(status_code=404, detail="That request is not here any more.")
    if not (c.who.is_admin or item.owner_id == c.who.user_id):
        raise HTTPException(status_code=403, detail="Only the owner of this can answer.")
    if r.status != "pending":
        raise HTTPException(status_code=409, detail=f"This was already {r.status}.")
    if body.approve:
        still_in = (await db.execute(select(OrgMember).where(
            OrgMember.org_id == org_id, OrgMember.user_id == r.requester_id,
            OrgMember.invite_status == InviteStatus.accepted))).scalar_one_or_none()
        if still_in is None:
            raise HTTPException(status_code=409, detail="That person is not in the organisation any more.")
        mine = (await db.execute(select(StudioShare).where(
            StudioShare.item_id == item.id, StudioShare.principal_kind == "user",
            StudioShare.principal_id == str(r.requester_id)))).scalars().all()
        if mine:
            for sh in mine:  # never lower what someone already has
                if A.LEVELS.get(sh.level, 0) < A.LEVELS[r.level]:
                    sh.level = r.level
        else:
            db.add(StudioShare(item_id=item.id, principal_kind="user", principal_id=str(r.requester_id), level=r.level))
    r.status = "approved" if body.approve else "declined"
    r.decided_by = c.who.email
    r.decided_at = dt.datetime.now(dt.timezone.utc)
    await I.event(db, org_id, item.id, c.who.email, "access_approved" if body.approve else "access_declined",
                  {"who": r.requester_email, "level": r.level})
    await db.commit()
    return _row(r, item)
