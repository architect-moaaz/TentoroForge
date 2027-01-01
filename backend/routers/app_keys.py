"""An app's API keys: the platform issues them for systems that call the app's
data APIs without a person signed in (`services.deploy.app_keys`).

GET lists them (any member of the organisation); POST makes one and answers the
key once; DELETE revokes one. Making and revoking are for the organisation's
admins.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from services.project_service import get_project_with_auth

router = APIRouter()


class NewKey(BaseModel):
    environment: str
    role: str
    label: str = ""


async def _admin(project, user: PlatformUser, db: AsyncSession) -> None:
    """An app's data API keys are App settings: an owner or admin unless the
    organisation gave somebody a role that says otherwise."""
    from services.platform_permissions import require_permission
    await require_permission(user, project.org_id, "app.settings", db, project=project)


def _refused(exc) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


@router.get("/api/projects/{project_id}/api-keys")
async def list_api_keys(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)) -> dict:
    from services.deploy import app_keys
    project = await get_project_with_auth(project_id, user, db)
    return {"keys": await app_keys.list_keys(db, project), "roles": app_keys.app_roles(project.output_dir),
            "environments": await app_keys.published_sides(db, project.id),
            "header": "Authorization: Bearer <key>", "paths": ["/api/data", "/api/read", "/api/workflows", "/api/feeds"]}


@router.post("/api/projects/{project_id}/api-keys")
async def create_api_key(project_id: uuid.UUID, body: NewKey, user: PlatformUser = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)) -> dict:
    from services.audit_service import audit_log
    from services.deploy import app_keys
    project = await get_project_with_auth(project_id, user, db)
    await _admin(project, user, db)
    try:
        key, row = await app_keys.create_key(db, project, environment=body.environment, role=body.role,
                                             label=body.label, by=user.id)
    except app_keys.KeyRefused as exc:
        raise _refused(exc) from exc
    try:
        await audit_log(db, user_id=user.id, action="app_api_key.create", resource_type="project",
                        resource_id=str(project.id), org_id=project.org_id,
                        changes={"key": row["id"], "environment": row["environment"], "role": row["role"]})
        await db.commit()
    except Exception:  # noqa: BLE001 — the key stands without its trail line
        await db.rollback()
    return {"key": key, "row": row}


@router.delete("/api/projects/{project_id}/api-keys/{key_id}")
async def revoke_api_key(project_id: uuid.UUID, key_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)) -> dict:
    from services.audit_service import audit_log
    from services.deploy import app_keys
    project = await get_project_with_auth(project_id, user, db)
    await _admin(project, user, db)
    try:
        row = await app_keys.revoke_key(db, project, key_id)
    except app_keys.KeyRefused as exc:
        raise _refused(exc) from exc
    try:
        await audit_log(db, user_id=user.id, action="app_api_key.revoke", resource_type="project",
                        resource_id=str(project.id), org_id=project.org_id, changes={"key": row["id"]})
        await db.commit()
    except Exception:  # noqa: BLE001
        await db.rollback()
    return {"row": row}
