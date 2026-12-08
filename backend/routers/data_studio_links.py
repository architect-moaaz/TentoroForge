"""Opening a Data Studio board or report by its link (spec §4.3) — no sign-in.

The link's token is the only key. A link shows the owner's rows cut to what
it was made to show; it may ask for a password, or for a one-time code sent
to an address at one email domain; every open and export is in the trail and
counted on the link.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from services.data_studio import items as I
from services.data_studio import links as L
from services.data_studio import runner as R

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/studio-links", tags=["data-studio-links"])


async def _link(db: AsyncSession, token: str) -> tuple[Any, Any]:
    from models.data_studio import StudioItem, StudioLink
    from services.features import require_enabled

    link = (await db.execute(select(StudioLink).where(StudioLink.token_hash == L.digest(token)))).scalar_one_or_none()
    why = L.usable(link)
    if why:
        raise HTTPException(status_code=404 if link is None else 410, detail=why if link else "This link does not open anything.")
    item = await db.get(StudioItem, link.item_id)
    if item is None or item.deleted_at is not None or item.kind not in L.LINKABLE:
        raise HTTPException(status_code=410, detail="What this link opened was deleted.")
    try:
        await require_enabled(db, item.org_id, "data_studio")
    except HTTPException:
        raise HTTPException(status_code=410, detail="This link is not available any more.")
    from models.org import Organization
    org = await db.get(Organization, item.org_id)
    if org is None or org.is_removed or org.is_blocked or not ((org.settings or {}).get("studio") or {}).get("links", True):
        raise HTTPException(status_code=410, detail="This link is not available any more.")
    return link, item


@router.get("/{token}")
async def about(token: str, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """What the link opens and what it asks for — no data."""
    link, item = await _link(db, token)
    return {"name": item.name, "kind": item.kind, "mode": link.mode, "allow_export": link.allow_export,
            "needs": {"password": bool(link.password_hash), "email_domain": link.email_domain},
            "cut_label": link.cut_label}


class CodeIn(BaseModel):
    email: str


@router.post("/{token}/code", status_code=202)
async def send_code(token: str, body: CodeIn, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Send a one-time code to an address at the link's email domain."""
    from services.email_service import send_with_files

    link, item = await _link(db, token)
    if not link.email_domain:
        raise HTTPException(status_code=422, detail="This link does not ask for a code.")
    if not L.email_fits(link.email_domain, body.email):
        raise HTTPException(status_code=403, detail=f"This link opens only for @{link.email_domain} addresses.")
    code = L.code_for(link.id, body.email)
    await send_with_files(body.email.strip(), f"Your code to open {item.name}",
                          f"<p>Your code to open <b>{item.name}</b> is</p><h2>{code}</h2><p>It works for about ten minutes.</p>")
    return {"sent": True}


class OpenIn(BaseModel):
    password: str | None = None
    email: str | None = None
    code: str | None = None
    filters: list[dict[str, Any]] | None = None
    period: str | None = None


def _check(link: Any, body: OpenIn) -> None:
    if link.password_hash and not L.password_ok(link.password_hash, body.password):
        raise HTTPException(status_code=401, detail="That password is not right.")
    if link.email_domain:
        if not (L.email_fits(link.email_domain, body.email) and L.code_ok(link.id, body.email or "", body.code or "")):
            raise HTTPException(status_code=401, detail="Enter the code sent to your address.")


@router.post("/{token}/open")
async def open_link(token: str, body: OpenIn, request: Request, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    link, item = await _link(db, token)
    _check(link, body)
    result = await R.run_item(db, item.org_id, item, viewer=None, filters=body.filters if link.mode == "edit" else None,
                              period=body.period if link.mode == "edit" else None, cut=link.cut or [])
    link.opens = (link.opens or 0) + 1
    await I.event(db, item.org_id, item.id, f"link …{link.last4}", "link_opened",
                  {"from": request.client.host if request.client else None, "email": body.email})
    await db.commit()
    body_ = item.body or {}
    return {"name": item.name, "kind": item.kind, "mode": link.mode, "allow_export": link.allow_export,
            "cut_label": link.cut_label, "layout": {"tiles": body_.get("tiles") or []} if item.kind == "board" else None,
            **result}


class LinkExportIn(OpenIn):
    format: str
    tile_id: str | None = None


@router.post("/{token}/export")
async def export_link(token: str, body: LinkExportIn, db: AsyncSession = Depends(get_db)) -> Response:
    from routers.data_studio import _file

    link, item = await _link(db, token)
    _check(link, body)
    if not link.allow_export:
        raise HTTPException(status_code=403, detail="Exporting is turned off for this link.")
    result = await R.run_item(db, item.org_id, item, viewer=None, cut=link.cut or [],
                              filters=body.filters if link.mode == "edit" else None,
                              period=body.period if link.mode == "edit" else None)
    await I.event(db, item.org_id, item.id, f"link …{link.last4}", "link_exported", {"format": body.format})
    await db.commit()
    return await _file(body.format, item.name, result, f"a link (…{link.last4})", body.tile_id)
