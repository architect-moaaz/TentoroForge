"""The platform's side of an app's `/api/forge/studio` door.

Data Studio acts in an app as one of its people only through this door, so
the app's own access table, rules and workflows decide every read and write
(the app-side file says how). Which copy of the app: its Production
deployment, its Test deployment, or the preview running here.
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

SIDES = ("production", "test", "preview")


class DoorShut(RuntimeError):
    """The app cannot be reached as a person yet; the message says what to do."""


async def base_url(db: AsyncSession, project: Any, side: str) -> str:
    if side == "preview":
        if getattr(project, "preview_port", None):
            # The preview is started under a base path (`routers.projects.preview_serve_path`): every route of
            # the app, this door included, lives beneath it. Called without it, the app answered its own
            # 404 page and Studio said "no door" for an app whose door was there (2026-12-16).
            return f"http://localhost:{project.preview_port}/api/projects/{project.short_id}/preview/serve"
        raise DoorShut(f"{project.name} is not running here — open its preview first.")
    from models.deployment import Deployment

    dep = (await db.execute(
        select(Deployment).where(Deployment.project_id == project.id, Deployment.environment == side,
                                 Deployment.status == "succeeded")
        .order_by(Deployment.created_at.desc()).limit(1))).scalar_one_or_none()
    url = (dep.url or dep.deployment_url) if dep is not None else None
    if not url:
        raise DoorShut(f"{project.name} has no {side.capitalize()} version yet — publish it first.")
    return url if url.startswith("http") else f"https://{url}"


async def call(db: AsyncSession, project: Any, side: str, *, op: str, email: str, entity: str,
               id: str | None = None, data: dict | None = None, timeout: float = 120.0) -> dict[str, Any]:
    """One call through the door, as the person with `email`."""
    import httpx

    from services.app_settings import studio_key

    key = studio_key(project.output_dir, make=False)
    if not key:
        raise DoorShut(f"{project.name} does not have Data Studio's key yet — publish it again (or restart its preview).")
    url = (await base_url(db, project, side)).rstrip("/") + "/api/forge/studio"
    body: dict[str, Any] = {"as": email, "op": op, "entity": entity}
    if id is not None:
        body["id"] = id
    if data is not None:
        body["data"] = data
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            res = await client.post(url, json=body, headers={"x-forge-studio-key": key})
    except httpx.HTTPError as exc:
        raise DoorShut(f"Could not reach {project.name}: {type(exc).__name__}.") from exc
    if res.status_code == 404:
        raise DoorShut(f"{project.name} does not have Data Studio's door yet — publish it again "
                       "(or open it in Forge once, which brings its platform files up to date).")
    try:
        out = res.json()
    except ValueError:
        out = {"error": "unreadable", "message": res.text[:200]}
    if res.status_code == 403 and isinstance(out, dict) and out.get("error") in ("no_account", "cannot_sign_in"):
        out["status"] = 403
        return out
    if res.status_code >= 400:
        raise DoorShut(f"{project.name} answered {res.status_code}: {str(out)[:200]}")
    return out
