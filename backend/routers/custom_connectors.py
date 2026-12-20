"""Add any other system: connectors made from a system's API documentation.

    POST   /api/orgs/{org_id}/connectors/propose      {docsUrl, wanted?} → a draft to review (admins)
    POST   /api/orgs/{org_id}/connectors              {draftId?, data, actions[]} → saved, offered to connect (admins)
    GET    /api/orgs/{org_id}/connectors/custom       the organisation's own and the shared ones
    DELETE /api/orgs/{org_id}/connectors/{id}         no longer offered (admins)
    POST   /api/orgs/{org_id}/connectors/{id}/share   {shared} offer to every organisation (platform super admins)

The same admin rule as Connections (`routers.connections`). A connector never carries a key.
Plan: docs/plans/2026-12-19-connections.md (phase 3).
"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from platform_admin import require_super_admin
from routers.connections import _is_admin, _member
from services.connections import connectors as C
from services.connections import custom
from services.features import feature_gate

router = APIRouter(dependencies=[Depends(feature_gate("integrations"))])


class ProposeBody(BaseModel):
    docsUrl: str = Field(..., min_length=4, max_length=2000)
    wanted: str = Field("", max_length=1000)


class SaveBody(BaseModel):
    draftId: str | None = None
    data: dict[str, Any]
    actions: list[str] = Field(default_factory=list, max_length=200)


class ShareBody(BaseModel):
    shared: bool = True


def _refused(exc: custom.CustomError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


@router.post("/api/orgs/{org_id}/connectors/propose")
async def propose(org_id: uuid.UUID, body: ProposeBody, user: PlatformUser = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)) -> dict:
    await _member(org_id, user, db, admin=True)
    try:
        out = await custom.propose(db, org_id, body.docsUrl, wanted=body.wanted, by=user.id)
    except custom.CustomError as exc:
        raise _refused(exc) from None
    await db.commit()
    return out


@router.post("/api/orgs/{org_id}/connectors")
async def save(org_id: uuid.UUID, body: SaveBody, user: PlatformUser = Depends(get_current_user),
               db: AsyncSession = Depends(get_db)) -> dict:
    await _member(org_id, user, db, admin=True)
    try:
        row = await custom.save(db, org_id, body.data, chosen_actions=body.actions, by=user.id, draft_id=body.draftId)
    except custom.CustomError as exc:
        raise _refused(exc) from None
    await db.commit()
    connector = C.get(row.connector_id)
    return {"id": str(row.id), "connectorId": row.connector_id,
            "connector": C.card(connector) if connector else None}


@router.get("/api/orgs/{org_id}/connectors/custom")
async def listed(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                 db: AsyncSession = Depends(get_db)) -> dict:
    await _member(org_id, user, db, admin=False)
    return {"connectors": await custom.listed(db, org_id, admin=await _is_admin(org_id, user, db))}


@router.delete("/api/orgs/{org_id}/connectors/{row_id}")
async def remove(org_id: uuid.UUID, row_id: str, user: PlatformUser = Depends(get_current_user),
                 db: AsyncSession = Depends(get_db)) -> dict:
    await _member(org_id, user, db, admin=True)
    try:
        await custom.remove(db, org_id, row_id)
    except custom.CustomError as exc:
        raise _refused(exc) from None
    await db.commit()
    return {"removed": True}


@router.post("/api/orgs/{org_id}/connectors/{row_id}/share")
async def share(org_id: uuid.UUID, row_id: str, body: ShareBody, _admin: PlatformUser = Depends(require_super_admin),
                db: AsyncSession = Depends(get_db)) -> dict:
    try:
        row = await custom.share(db, org_id, row_id, body.shared)
    except custom.CustomError as exc:
        raise _refused(exc) from None
    await db.commit()
    return {"id": str(row.id), "shared": row.shared}
