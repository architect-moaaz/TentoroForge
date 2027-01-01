"""App settings → Permissions (`services.app_permissions`): which of an app's
roles may do which action on its records, processes, modules and page
sections — for its organisation's admins, with no code.

GET is the matrix: the roles, and per record kind, process, module and
section who may do each of its actions, and whether that is decided or
derived from the pages. PUT saves roles (added, renamed, deleted) and cells in
one version of the Blueprint, re-projected as Smith's access change is.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from routers.app_sign_in import _project

router = APIRouter()


class RoleRow(BaseModel):
    """A role as it should be: `id` for one that exists (renamed when `name`
    differs), none for a new one. A role left out is deleted."""
    id: str | None = Field(None, max_length=40)
    name: str = Field(..., max_length=120)


class Cell(BaseModel):
    """Who may do `action` on `subject` (the key the matrix lists it by), by
    role name; `reset` hands a record or process action back to the pages."""
    subject: str = Field(..., max_length=400)
    action: str = Field(..., max_length=60)
    roles: list[str] = Field(default_factory=list, max_length=200)
    reset: bool = False


class Change(BaseModel):
    roles: list[RoleRow] | None = Field(None, max_length=200)
    cells: list[Cell] = Field(default_factory=list, max_length=5000)


def _refused(exc) -> HTTPException:
    return HTTPException(status_code=getattr(exc, "status", 400), detail=str(exc))


@router.get("/api/projects/{project_id}/permissions")
async def read_permissions(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                           db: AsyncSession = Depends(get_db)) -> dict:
    from services import app_permissions as P
    project = await _project(project_id, user, db)
    try:
        return P.view(project.output_dir)
    except P.PermissionsRefused as exc:
        raise _refused(exc) from exc


@router.put("/api/projects/{project_id}/permissions")
async def save_permissions(project_id: uuid.UUID, body: Change, user: PlatformUser = Depends(get_current_user),
                           db: AsyncSession = Depends(get_db)) -> dict:
    from services import app_permissions as P
    project = await _project(project_id, user, db)
    try:
        return P.save(project.output_dir,
                      roles=None if body.roles is None else [r.model_dump() for r in body.roles],
                      cells=[c.model_dump() for c in body.cells])
    except P.PermissionsRefused as exc:
        raise _refused(exc) from exc
