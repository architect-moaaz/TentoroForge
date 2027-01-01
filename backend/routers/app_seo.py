"""App settings → SEO (`services.app_seo`): how one application appears in
search and when a link to it is shared, for its organisation's admins.

GET says the settings and, per page, the title it will show and whether search
may list it. PUT sets them: one Blueprint version, written into the preview at
once and into the published app with its next publish. Head tags put code on
every page, so the whole section is the organisation's admins' alone (as every
App settings section is).
"""
from __future__ import annotations

import asyncio
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from routers.app_sign_in import _project

router = APIRouter()


class HeadTagAsk(BaseModel):
    id: str = Field("", max_length=60)
    kind: Literal["script", "meta", "link"]
    src: str = Field("", max_length=2000)
    code: str = Field("", max_length=20000)
    attrs: dict[str, str] = Field(default_factory=dict)
    environments: list[Literal["production", "test"]] = Field(default_factory=lambda: ["production"])
    enabled: bool = True


class PageAsk(BaseModel):
    page: str = Field(..., max_length=40)
    title: str = Field("", max_length=200)
    description: str = Field("", max_length=600)
    keywords: list[str] = Field(default_factory=list, max_length=30)
    image: str = Field("", max_length=2000)
    canonical: str = Field("", max_length=2000)
    index: bool = True
    schemaType: str = Field("", max_length=40)
    recordTitle: str = Field("", max_length=80)
    recordDescription: str = Field("", max_length=80)
    recordImage: str = Field("", max_length=80)


class SeoAsk(BaseModel):
    titleTemplate: str = Field("", max_length=200)
    description: str = Field("", max_length=600)
    keywords: list[str] = Field(default_factory=list, max_length=30)
    image: str = Field("", max_length=2000)
    favicon: str = Field("", max_length=2000)
    siteUrl: str = Field("", max_length=300)
    index: bool = True
    verification: dict[str, Any] = Field(default_factory=dict)
    headTags: list[HeadTagAsk] = Field(default_factory=list, max_length=30)
    pages: list[PageAsk] = Field(default_factory=list, max_length=500)


@router.get("/api/projects/{project_id}/seo")
async def read_seo(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)) -> dict:
    from services import app_seo as S
    project = await _project(project_id, user, db)
    try:
        return await asyncio.to_thread(S.view, project.output_dir)
    except S.SeoRefused as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.put("/api/projects/{project_id}/seo")
async def set_seo(project_id: uuid.UUID, body: SeoAsk, user: PlatformUser = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)) -> dict:
    from services import app_seo as S
    project = await _project(project_id, user, db)
    try:
        out = await asyncio.to_thread(S.save, project.output_dir, body.model_dump())
    except S.SeoRefused as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    if out.get("edited_paths"):
        from services.audit_service import audit_log
        try:
            await audit_log(db, user_id=user.id, action="app_seo.set", resource_type="project",
                            resource_id=str(project.id), org_id=project.org_id,
                            changes={"index": out["settings"]["index"],
                                     "headTags": [t.get("id") for t in out["settings"]["headTags"]]})
            await db.commit()
        except Exception:  # noqa: BLE001 — the change stands without its trail line
            await db.rollback()
    return out
