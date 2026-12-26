"""Forge's status page (`services.status_page`): open to anyone, and its notices posted by a super admin."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from models.auth import PlatformUser
from platform_admin import require_super_admin
from services import status_page as SP

router = APIRouter(tags=["status"])

State = Literal["investigating", "identified", "monitoring", "resolved"]


class NewNotice(BaseModel):
    title: str = Field(..., min_length=3, max_length=120)
    body: str = Field("", max_length=2000)
    state: State = "investigating"


class NoticeUpdate(BaseModel):
    state: State
    body: str = Field("", max_length=2000)


@router.get("/api/status")
async def status():
    """Is Forge working, how has it been for ninety days, and what is being done. No sign-in."""
    return SP.view()


@router.get("/api/admin/status/notices")
async def list_notices(admin: PlatformUser = Depends(require_super_admin)):
    return {"notices": SP.read_notices()}


@router.post("/api/admin/status/notices", status_code=201)
async def post_notice(body: NewNotice, admin: PlatformUser = Depends(require_super_admin)):
    return SP.post_notice(title=body.title, body=body.body, state=body.state, by=admin.email)


@router.patch("/api/admin/status/notices/{notice_id}")
async def update_notice(notice_id: str, body: NoticeUpdate, admin: PlatformUser = Depends(require_super_admin)):
    hit = SP.update_notice(notice_id, state=body.state, body=body.body, by=admin.email)
    if hit is None:
        raise HTTPException(status_code=404, detail="No such notice.")
    return hit
