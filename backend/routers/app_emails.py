"""An app's emails, as its owner designs them (App settings → Emails).

GET says what the app sends (the kinds of email, and every workflow email
step with the design it uses), and the design as it stands — or the one it
would start from, the app's own brand. PUT saves the design; …/steps chooses
the design a workflow email step is laid out in; …/theme-from reads another
app's theme to copy; …/preview emails the owner a preview. Every change goes
through `services.emails.design`, the same module Smith changes it with, and
is a new version of the app's Blueprint like any other change.
"""
from __future__ import annotations

import base64
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from services.project_service import get_project_with_auth

router = APIRouter()

#: The application's own layout hook as the platform ships it: anything else
#: is code the application wrote, which a designed kind takes over from.
_HOOK = Path(__file__).resolve().parents[1] / "templates" / "app-foundation" / "src" / "lib" / "app-hooks" / "email.ts"


def _svc(project: Any):
    from services.blueprint.service import BlueprintService
    try:
        return BlueprintService.load(output_dir=str(project.output_dir))
    except FileNotFoundError as exc:
        raise HTTPException(409, "This app has no definition yet. Build it first.") from exc


def _app_root(project: Any) -> Path:
    return Path(str(project.output_dir)) / "app"


def _own_layout(project: Any) -> bool:
    hook = _app_root(project) / "src" / "lib" / "app-hooks" / "email.ts"
    try:
        return hook.is_file() and _HOOK.is_file() and hook.read_text("utf-8") != _HOOK.read_text("utf-8")
    except OSError:
        return False


def _logo_data_url(project: Any, doc: dict) -> str:
    """The app's logo for the designer's preview (the preview is drawn in
    Forge, which cannot reach the app's own files)."""
    from services.blueprint.projection import brand_mark
    src = str(brand_mark(doc).get("logoSrc") or "")
    if not src:
        return ""
    f = _app_root(project) / "public" / src.lstrip("/")
    if not f.is_file() or f.stat().st_size > 400_000:
        return ""
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
            ".webp": "image/webp"}.get(f.suffix.lower())
    return f"data:{mime};base64,{base64.b64encode(f.read_bytes()).decode()}" if mime else ""


def _view(project: Any, doc: dict) -> dict:
    from services.emails import design as D
    held = D.design_of(doc)
    return {
        "designed": held is not None,
        "design": D.normalise(held) if held is not None else D.start_design(doc),
        "kinds": D.MAIL_KINDS,
        "steps": D.email_steps(doc),
        "presets": D.PRESETS,
        "brandTheme": D.theme_from_brand(doc),
        "ownLayout": _own_layout(project),
        "app": {"name": str((doc.get("application") or {}).get("name") or project.name or ""),
                "logo": _logo_data_url(project, doc)},
    }


def _commit(svc: Any, before: dict, said: str, user: PlatformUser, affected: list[str] | None = None) -> None:
    from services.blueprint.service import BlueprintInvalid
    try:
        svc.validate()          # refused before anything is written
    except BlueprintInvalid as exc:
        raise HTTPException(422, "The design could not be saved: " + "; ".join(exc.errors[:3])) from exc
    svc.save()
    svc.commit(user_request=said, smith_interpretation=said, before=before, affected=list(affected or []))


@router.get("/api/projects/{project_id}/emails")
async def get_emails(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> dict:
    project = await get_project_with_auth(project_id, user, db)
    svc = _svc(project)
    return _view(project, svc.doc)


class DesignBody(BaseModel):
    #: The whole design; null takes the designer off (emails go out as before).
    design: dict | None = None


@router.put("/api/projects/{project_id}/emails")
async def save_emails(project_id: uuid.UUID, body: DesignBody, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict:
    from services.emails import design as D
    project = await get_project_with_auth(project_id, user, db)
    svc = _svc(project)
    before = svc.snapshot()
    svc.doc = D.set_design(svc.doc, body.design)
    said = "Emails laid out as designed in App settings → Emails" if body.design is not None \
        else "Emails go out without the designer's layout"
    _commit(svc, before, said, user)
    D.project_emails(svc.doc, _app_root(project))
    return _view(project, svc.doc)


class StepBody(BaseModel):
    workflowId: str = Field(..., max_length=80)
    step: str = Field(..., max_length=120)
    #: `workflow` (the design every workflow email shares) or a `custom_…` design.
    template: str = Field(..., max_length=60)


@router.put("/api/projects/{project_id}/emails/steps")
async def choose_step_design(project_id: uuid.UUID, body: StepBody, user: PlatformUser = Depends(get_current_user),
                             db: AsyncSession = Depends(get_db)) -> dict:
    from services.blueprint.projection import project_workflows
    from services.emails import design as D
    project = await get_project_with_auth(project_id, user, db)
    svc = _svc(project)
    before = svc.snapshot()
    try:
        svc.doc = D.choose_template(svc.doc, body.workflowId, body.step, body.template)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(404, "That workflow step is not in this app.") from exc
    _commit(svc, before, f"The email step {body.step} of {body.workflowId} uses the design {body.template}", user,
            [body.workflowId] if body.workflowId.startswith("FLOW-") else [])
    if _app_root(project).is_dir():
        project_workflows(svc.doc, _app_root(project))
    return _view(project, svc.doc)


@router.get("/api/projects/{project_id}/emails/theme-from/{other_id}")
async def theme_from(project_id: uuid.UUID, other_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> dict:
    """Another app's email theme (or its brand), to copy. Both apps must be the person's to open."""
    from services.emails import design as D
    await get_project_with_auth(project_id, user, db)
    other = await get_project_with_auth(other_id, user, db)
    doc = _svc(other).doc
    held = D.design_of(doc)
    return {"name": other.name, "theme": D.normalise(held)["theme"] if held else D.theme_from_brand(doc),
            "designed": held is not None}


@router.get("/api/projects/{project_id}/emails/apps")
async def apps_to_copy_from(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> dict:
    """The organisation's other apps, whose theme may be copied."""
    from models.project import Project
    project = await get_project_with_auth(project_id, user, db)
    rows = (await db.execute(select(Project.id, Project.name).where(
        Project.org_id == project.org_id, Project.id != project.id).order_by(Project.name))).all()
    return {"apps": [{"id": str(r[0]), "name": r[1]} for r in rows]}


class PreviewBody(BaseModel):
    subject: str = Field(..., max_length=300)
    html: str = Field(..., max_length=400_000)


@router.post("/api/projects/{project_id}/emails/preview")
async def email_me_a_preview(project_id: uuid.UUID, body: PreviewBody, user: PlatformUser = Depends(get_current_user),
                             db: AsyncSession = Depends(get_db)) -> dict:
    """The designer's preview, to the person's own address only, from Forge's
    own mail service (the app's own sender is used by the app itself)."""
    from services.email_service import send_with_files
    project = await get_project_with_auth(project_id, user, db)
    to = str(getattr(user, "email", "") or "")
    if not to:
        raise HTTPException(409, "Your account has no email address to send the preview to.")
    ok = await send_with_files(to, f"[Preview · {project.name}] {body.subject}"[:300], body.html)
    if not ok:
        raise HTTPException(502, "The preview could not be sent: Forge's mail service did not take it.")
    return {"sentTo": to}
