"""Opening a Data Studio board or report by its link (spec §4.3) — no sign-in.

The link's token is the only key. A link shows the owner's rows cut to what
it was made to show; it may ask for a password, or for a one-time code sent
to an address at one email domain; every open and export is in the trail and
counted on the link.
"""
from __future__ import annotations

import asyncio
import html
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
from services.data_studio import query as Q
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
    to = body.email.strip()[:254]
    for tries, key in ((L.CODES_TO_ADDRESS, f"{link.id}|{to.lower()}"), (L.CODES_BY_LINK, str(link.id))):
        if tries.spent(key):
            raise HTTPException(status_code=429, detail=f"A code was sent just now. Wait about {tries.wait(key)} minute(s) and ask again.")
    for tries, key in ((L.CODES_TO_ADDRESS, f"{link.id}|{to.lower()}"), (L.CODES_BY_LINK, str(link.id))):
        tries.add(key)
    code = L.code_for(link.id, to)
    # the item's name was typed by a person: it is text in this email, never markup
    name = html.escape(item.name)
    await send_with_files(to, f"Your code to open {item.name}"[:150],
                          f"<p>Your code to open <b>{name}</b> is</p><h2>{code}</h2><p>It works for about ten minutes.</p>")
    return {"sent": True}


class OpenIn(BaseModel):
    password: str | None = None
    email: str | None = None
    code: str | None = None
    filters: list[dict[str, Any]] | None = None
    period: str | None = None
    #: an editable link may drill down a tile (never into the owner's records: runner.run_item refuses)
    drill: dict[str, Any] | None = None
    page: str | None = None
    #: what-if values and switches: a viewer's own view of the same rows, so any link may set them
    params: dict[str, float] | None = None
    switches: dict[str, int] | None = None


def _layout(body: dict[str, Any]) -> dict[str, Any]:
    """How a board is laid out and looks, never its reports' definitions."""
    keep = ("id", "kind", "title", "text", "w", "h", "page", "pos", "phone")
    return {"tiles": [{k: t[k] for k in keep if k in t} for t in body.get("tiles") or []],
            **{k: body[k] for k in ("pages", "layout", "theme", "density", "params") if body.get(k)},
            # a switch's options by their words: which field each is stays with the board
            **({"switches": [{"id": s["id"], "name": s["name"], "options": [{"label": o["label"]} for o in s["options"]],
                              "value": s.get("value", 0)} for s in body["switches"]]} if body.get("switches") else {})}


def _too_many(tries: Any, key: str) -> HTTPException:
    return HTTPException(status_code=429, detail=f"Too many wrong tries on this link. Wait about {tries.wait(key)} minute(s) and try again.")


async def _check(link: Any, body: OpenIn) -> None:
    """The link's password and code, with wrong tries counted (see `links.Tries`). The password's hash is
    slow on purpose, so it runs off the event loop: a flood of tries must not stop everyone else's requests."""
    me = str(link.id)
    if link.password_hash:
        if L.WRONG_PASSWORDS.spent(me):
            raise _too_many(L.WRONG_PASSWORDS, me)
        # COUNTED BEFORE THE HASH: the check and the count run together on the event loop, so a burst of
        # tries sent at once cannot all pass `spent` while the slow hashes run. A right password gives it back.
        L.WRONG_PASSWORDS.add(me)
        if not await asyncio.to_thread(L.password_ok, link.password_hash, (body.password or "")[:200]):
            raise HTTPException(status_code=401, detail="That password is not right.")
        L.WRONG_PASSWORDS.give_back(me)
    if link.email_domain:
        address = f"{me}|{(body.email or '').strip().lower()[:254]}"
        for tries, key in ((L.WRONG_CODES_ADDRESS, address), (L.WRONG_CODES_LINK, me)):
            if tries.spent(key):
                raise _too_many(tries, key)
        if not (L.email_fits(link.email_domain, body.email) and L.code_ok(link.id, body.email or "", body.code or "")):
            L.WRONG_CODES_ADDRESS.add(address)
            L.WRONG_CODES_LINK.add(me)
            raise HTTPException(status_code=401, detail="Enter the code sent to your address.")


@router.post("/{token}/open")
async def open_link(token: str, body: OpenIn, request: Request, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    link, item = await _link(db, token)
    await _check(link, body)
    if body.drill and link.mode != "edit":
        raise HTTPException(status_code=403, detail="This link shows a fixed view, so it can't be drilled into.")
    try:
        result = await R.run_item(db, item.org_id, item, viewer=None, filters=body.filters if link.mode == "edit" else None,
                                  period=body.period if link.mode == "edit" else None, cut=link.cut or [], drill=body.drill,
                                  page=body.page, params=body.params, switches=body.switches)
    except Q.QueryProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    # an open is counted and logged once; a filter, period, page or drill on the opened link is reading the same
    # link further, not opening it again
    if not (body.drill or body.filters or body.period or body.page):
        link.opens = (link.opens or 0) + 1
        await I.event(db, item.org_id, item.id, f"link …{link.last4}", "link_opened",
                      {"from": request.client.host if request.client else None, "email": (body.email or "")[:254] or None})
        await db.commit()
    shown = await I.live(db, item)          # a staged board's published version, as every viewer sees it
    body_ = shown.body or {}
    return {"name": shown.name, "kind": item.kind, "mode": link.mode, "allow_export": link.allow_export,
            "cut_label": link.cut_label, "layout": _layout(body_) if item.kind == "board" else None,
            **result}


class LinkExportIn(OpenIn):
    format: str
    tile_id: str | None = None


@router.post("/{token}/export")
async def export_link(token: str, body: LinkExportIn, db: AsyncSession = Depends(get_db)) -> Response:
    from routers.data_studio import _file

    link, item = await _link(db, token)
    await _check(link, body)
    if not link.allow_export:
        raise HTTPException(status_code=403, detail="Exporting is turned off for this link.")
    from services.data_studio import export as X
    result = await R.run_item(db, item.org_id, item, viewer=None, cut=link.cut or [],
                              filters=body.filters if link.mode == "edit" else None,
                              period=body.period if link.mode == "edit" else None, most=X.most_rows(body.format))
    await I.event(db, item.org_id, item.id, f"link …{link.last4}", "link_exported", {"format": body.format})
    await db.commit()
    return await _file(body.format, item.name, result, f"a link (…{link.last4})", body.tile_id)
