"""An app's embeds: its public pages and data feeds, taken onto another website
(`services.deploy.embeds`).

GET says what can be embedded and where each side of the app answers; POST
…/wordpress answers a WordPress plugin (.zip) for one feed on one side. Neither
takes or answers an API key: the plugin's owner pastes one into WordPress.
"""
from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from services.project_service import get_project_with_auth

router = APIRouter()


async def _sides(project_id: uuid.UUID, user: PlatformUser, db: AsyncSession) -> dict:
    """Where each side answers, the way App settings → Publishing says it."""
    from routers.deployments import publish_status
    status = await publish_status(project_id, user, db)
    return {side: {"published": status.get(side) is not None,
                   "address": (status.get(f"{side}_address") or "").rstrip("/") or None}
            for side in ("test", "production")}


@router.get("/api/projects/{project_id}/embeds")
async def list_embeds(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict:
    from services.deploy import embeds
    project = await get_project_with_auth(project_id, user, db)
    return {"sides": await _sides(project.id, user, db), "pages": embeds.public_pages(project.output_dir),
            "feeds": embeds.feeds(project.output_dir), "app": project.name}


class Layout(BaseModel):
    title: str = ""
    subtitle: str = ""
    facts: str = ""
    description: str = ""
    tags: str = ""
    link: str = ""
    footer: str = ""


class PluginAsk(BaseModel):
    feed: str
    environment: Literal["test", "production"]
    layout: Layout | None = None
    menus: list[str] | None = None
    button: str = Field("", max_length=40)


@router.post("/api/projects/{project_id}/embeds/wordpress")
async def wordpress_plugin(project_id: uuid.UUID, body: PluginAsk, user: PlatformUser = Depends(get_current_user),
                           db: AsyncSession = Depends(get_db)) -> Response:
    from services.deploy import embeds
    project = await get_project_with_auth(project_id, user, db)
    feed = next((f for f in embeds.feeds(project.output_dir) if f["name"] == body.feed), None)
    if feed is None:
        raise HTTPException(404, "This app has no such feed.")
    side = (await _sides(project.id, user, db))[body.environment]
    if not side["published"] or not side["address"]:
        name = "Test" if body.environment == "test" else "Production"
        raise HTTPException(409, f"The app is not published to {name} yet. Publish it there first.")
    try:
        filename, data = embeds.wordpress_plugin(
            app_name=project.name, short_id=project.short_id, feed=feed, environment=body.environment,
            site=side["address"], layout=body.layout.model_dump() if body.layout else None, menus=body.menus,
            button=body.button, accent_color=embeds.accent(project.output_dir))
    except embeds.EmbedRefused as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    return Response(content=data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store",
                             # Read by the download button when Forge's pages and API are on two origins.
                             "Access-Control-Expose-Headers": "Content-Disposition"})
