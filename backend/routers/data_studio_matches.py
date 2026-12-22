"""Cross-app links on Data Studio's map (spec §3.3): proposals, and the Yes / No / Not sure that keeps one.

Owners and admins answer: a confirmed link lets every report group and filter by the other app's names, so it decides
what the organisation's numbers join on. The rows each person may read in the other app are still the person's own.
"""
from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from routers.data_studio import _admin, _ctx
from services.data_studio import items as I
from services.data_studio import matches as M
from services.data_studio import runner as R
from services.data_studio import slices
from services.features import feature_gate

router = APIRouter(prefix="/api/orgs/{org_id}/studio", tags=["data-studio"],
                   dependencies=[Depends(feature_gate("data_studio"))])


async def _decisions(db: AsyncSession, org_id: uuid.UUID) -> list[Any]:
    from models.data_studio import StudioItem

    return list((await db.execute(select(StudioItem).where(StudioItem.org_id == org_id, StudioItem.kind == "match",
                                                           StudioItem.deleted_at.is_(None)))).scalars().all())


def _view(item: Any, cat: Any) -> dict[str, Any]:
    b = item.body or {}
    ra, rb = cat.record(str((b.get("a") or {}).get("record"))), cat.record(str((b.get("b") or {}).get("record")))
    return {"id": str(item.id), "status": b.get("status"), "matched_on": b.get("matched_on"), "rate": b.get("rate"),
            "shared": b.get("shared"), "of": b.get("of"),
            "a": {**(b.get("a") or {}), "label": f"{ra.label} in {ra.app_name}" if ra else "(gone)"},
            "b": {**(b.get("b") or {}), "label": f"{rb.label} in {rb.app_name}" if rb else "(gone)"},
            "in_use": b.get("status") == "yes" and ra is not None and rb is not None}


@router.get("/matches")
async def listing(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """`proposals`: pairs that look like the same thing, not yet answered. `answered`: what was said."""
    await _admin(org_id, user, db)
    ctx = await R.context(db, org_id)
    answered = await _decisions(db, org_id)
    seen = {M.pair_key(i.body.get("a") or {"record": "", "field": ""}, i.body.get("b") or {"record": "", "field": ""}) for i in answered}
    found = await asyncio.to_thread(M.proposals, org_id, ctx.cat, seen)
    return {"proposals": found, "answered": [_view(i, ctx.cat) for i in answered]}


class SideIn(BaseModel):
    record: str
    field: str


class AnswerIn(BaseModel):
    a: SideIn
    b: SideIn
    answer: str


@router.post("/matches")
async def answer(org_id: uuid.UUID, body: AnswerIn, user: PlatformUser = Depends(get_current_user),
                 db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    from models.data_studio import StudioItem

    await _admin(org_id, user, db)
    c = await _ctx(org_id, user, db)
    if body.answer not in ("yes", "no", "unsure"):
        raise HTTPException(status_code=422, detail="Answer Yes, No or Not sure.")
    ctx = await R.context(db, org_id)
    ra, rb = ctx.cat.record(body.a.record), ctx.cat.record(body.b.record)
    if ra is None or rb is None:
        raise HTTPException(status_code=422, detail="One of those is not in your data.")
    if ra.app == rb.app:
        raise HTTPException(status_code=422, detail="A link joins two different apps. Inside one app, records already refer to each other.")
    fa, fb = ra.field(body.a.field), rb.field(body.b.field)
    if fa is None or fb is None or not M._candidates(fa) or not M._candidates(fb):
        raise HTTPException(status_code=422, detail="Link on a plain text value, like an email address; not on a number, a date or a sensitive field.")
    stats: dict[str, Any] = {}
    if body.answer == "yes":
        # the numbers are measured here, never taken from the page
        if not (M._usable(ra, ctx.cat, org_id) and M._usable(rb, ctx.cat, org_id)):
            raise HTTPException(status_code=409, detail="Both need to be copied into Data Studio first. Press Refresh data.")
        stats = await asyncio.to_thread(M.measure, org_id, ra, fa, rb, fb)
        why = M.fits(stats)
        if why:
            raise HTTPException(status_code=422, detail=why)
    key = M.pair_key(body.a.model_dump(), body.b.model_dump())
    item = next((i for i in await _decisions(db, org_id)
                 if M.pair_key(i.body.get("a") or {"record": "", "field": ""}, i.body.get("b") or {"record": "", "field": ""}) == key), None)
    new = {"a": {"record": ra.key, "field": fa.name}, "b": {"record": rb.key, "field": fb.name}, "status": body.answer,
           "matched_on": fa.label, **({"rate": stats["rate"], "shared": stats["shared"], "of": stats["of"]} if stats else {}),
           "decided_by": c.who.email}
    name = f"{ra.label} in {ra.app_name} ↔ {rb.label} in {rb.app_name}"
    if item is None:
        item = await I.create(db, org_id, c.who, "match", name, new)
    else:
        await I.save(db, item, c.who, name=name, body=new)
    await I.event(db, org_id, item.id, c.who.email, "match_answered", {"answer": body.answer, "a": f"{ra.key}.{fa.name}", "b": f"{rb.key}.{fb.name}"})
    await db.commit()
    slices.forget()
    return _view(item, ctx.cat)


@router.delete("/matches/{match_id}", status_code=204)
async def remove(org_id: uuid.UUID, match_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                 db: AsyncSession = Depends(get_db)) -> None:
    """Take a link away; reports that grouped by it say so in words until it is made again."""
    await _admin(org_id, user, db)
    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, match_id, c.who, "owner", kind="match")
    await I.remove(db, item, c.who)
    await I.event(db, org_id, item.id, c.who.email, "match_removed", {})
    await db.commit()
    slices.forget()
