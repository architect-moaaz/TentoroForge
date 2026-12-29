"""A file of people, departments, teams, roles or groups, reviewed by an admin
before any of it is saved (`services.org_import`)."""
from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from models.org import OrgMemberRole
from services import org_import as I
from services.org_access import require_org_member

router = APIRouter(prefix="/api/orgs/{org_id}/import/{kind}", tags=["organizations"])


class Rows(BaseModel):
    rows: list[dict[str, Any]] = Field(max_length=I.MAX_ROWS)


async def _admin(org_id: uuid.UUID, kind: str, user: PlatformUser, db: AsyncSession) -> None:
    await require_org_member(org_id, user, db, min_role=OrgMemberRole.admin)
    if kind not in I.KINDS:
        raise HTTPException(status_code=404, detail="That cannot be uploaded.")


@router.post("/read")
async def read_file(org_id: uuid.UUID, kind: str, file: UploadFile = File(...),
                    user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """What the file says, row by row, and what saving it would do. Saves nothing."""
    await _admin(org_id, kind, user, db)
    data = await file.read(I.MAX_BYTES + 1)
    try:
        sheet = await asyncio.to_thread(I.read, kind, file.filename or "", data)
    except I.CannotRead as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    rows = await I.review(db, org_id, kind, sheet.rows)
    return {"fields": list(I.FIELDS[kind]), "taken": sheet.taken, "unused": sheet.unused,
            "rows": [{**r, "line": n} for r, n in zip(rows, sheet.lines)]}


@router.post("/check")
async def check_rows(org_id: uuid.UUID, kind: str, body: Rows, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """The rows as edited, looked at again. Saves nothing."""
    await _admin(org_id, kind, user, db)
    return {"rows": await I.review(db, org_id, kind, body.rows)}


@router.post("/save")
async def save_rows(org_id: uuid.UUID, kind: str, body: Rows, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> Any:
    """The rows the admin approved: all of them, or none."""
    from services.audit_service import audit_log

    await _admin(org_id, kind, user, db)
    if not body.rows:
        raise HTTPException(status_code=422, detail="Choose at least one row to add.")
    try:
        made = await I.save(db, org_id, kind, body.rows)
        await audit_log(db, user.id, "org.import", kind, None, changes=made, org_id=org_id)
        await db.commit()
    except I.NotReady as exc:
        await db.rollback()
        return JSONResponse(status_code=422, content={"detail": str(exc), "rows": exc.rows})
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Somebody else changed this list at the same moment. Nothing was saved; "
                                                    "check the rows and save again.") from exc
    return made
