"""App settings → Languages (`services.app_languages`): the languages one
application is shown in and its words in each, for its organisation's admins,
with no code.

GET says the languages, primary first, and how many words each lacks. PUT
sets them. …/{tag}/words lists every word the app shows with its translation
(GET) and saves what was typed (PATCH). …/sheet is the spreadsheet, one
column per language (GET downloads it, POST reads one back). …/translate has
the AI fill the words with no translation (POST), and says how that is going
(GET). Every change is a Blueprint version, written into the preview at once
and into the published app with its next publish.
"""
from __future__ import annotations

import asyncio
import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from routers.app_sign_in import _project

router = APIRouter()


def _refused(exc) -> HTTPException:
    return HTTPException(status_code=getattr(exc, "status", 400), detail=str(exc))


async def _trail(db: AsyncSession, user: PlatformUser, project, action: str, details: dict | None = None) -> None:
    from services.audit_service import audit_log
    try:
        await audit_log(db, user_id=user.id, action=action, resource_type="project", resource_id=str(project.id),
                        org_id=project.org_id, changes=details or {})
        await db.commit()
    except Exception:  # noqa: BLE001 — the change stands without its trail line
        await db.rollback()


class LanguagesAsk(BaseModel):
    primary: str = Field(..., max_length=35)
    others: list[str] = Field(default_factory=list, max_length=40)


class WordsAsk(BaseModel):
    #: `{text as the app shows it: translation}`; "" removes a translation.
    changes: dict[str, str]


class SheetAsk(BaseModel):
    text: str = Field(..., max_length=8_000_000)


class TranslateAsk(BaseModel):
    language: str = Field("", max_length=35)


@router.get("/api/projects/{project_id}/languages")
async def read_languages(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)) -> dict:
    from services import app_languages as L
    project = await _project(project_id, user, db)
    try:
        return await asyncio.to_thread(L.view, project.output_dir)
    except L.LanguagesRefused as exc:
        raise _refused(exc) from exc


@router.put("/api/projects/{project_id}/languages")
async def set_languages(project_id: uuid.UUID, body: LanguagesAsk, user: PlatformUser = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)) -> dict:
    from services import app_languages as L
    project = await _project(project_id, user, db)
    try:
        out = await asyncio.to_thread(L.set_languages, project.output_dir, body.primary, body.others)
    except L.LanguagesRefused as exc:
        raise _refused(exc) from exc
    if out.get("edited_paths"):
        await _trail(db, user, project, "app_languages.set",
                     {"primary": out["primary"]["tag"], "others": [r["tag"] for r in out["languages"]]})
    return out


@router.get("/api/projects/{project_id}/languages/{tag}/words")
async def read_words(project_id: uuid.UUID, tag: str, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> dict:
    from services import app_languages as L
    project = await _project(project_id, user, db)
    try:
        return await asyncio.to_thread(L.words, project.output_dir, tag)
    except L.LanguagesRefused as exc:
        raise _refused(exc) from exc


@router.patch("/api/projects/{project_id}/languages/{tag}/words")
async def save_words(project_id: uuid.UUID, tag: str, body: WordsAsk, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> dict:
    from services import app_languages as L
    project = await _project(project_id, user, db)
    try:
        out = await asyncio.to_thread(L.set_words, project.output_dir, tag, body.changes)
    except L.LanguagesRefused as exc:
        raise _refused(exc) from exc
    if out.get("version"):
        await _trail(db, user, project, "app_languages.words",
                     {"language": tag, "saved": out["saved"], "removed": out["removed"]})
    return out


@router.get("/api/projects/{project_id}/languages/sheet")
async def download_sheet(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)) -> Response:
    from services import app_languages as L
    project = await _project(project_id, user, db)
    try:
        name, text = await asyncio.to_thread(L.sheet, project.output_dir)
    except L.LanguagesRefused as exc:
        raise _refused(exc) from exc
    return Response(content=text.encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/api/projects/{project_id}/languages/sheet")
async def upload_sheet(project_id: uuid.UUID, body: SheetAsk, user: PlatformUser = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)) -> dict:
    from services import app_languages as L
    project = await _project(project_id, user, db)
    try:
        out = await asyncio.to_thread(L.read_sheet, project.output_dir, body.text)
    except L.LanguagesRefused as exc:
        raise _refused(exc) from exc
    if out.get("saved"):
        await _trail(db, user, project, "app_languages.sheet", {"saved": out["saved"], "languages": out["languages"]})
    return out


@router.get("/api/projects/{project_id}/languages/translate")
async def translation_state(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> dict:
    from services import app_languages as L
    project = await _project(project_id, user, db)
    return {"job": L.job(project.output_dir)}


@router.post("/api/projects/{project_id}/languages/translate", status_code=202)
async def translate(project_id: uuid.UUID, body: TranslateAsk, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> dict:
    """The words with no translation, by the AI, in the background — within
    the organisation's spending limits, as every other AI work is."""
    from services import app_languages as L
    from services import credits
    project = await _project(project_id, user, db)
    try:
        why = await credits.refusal(db, org_id=project.org_id, user_email=str(user.email or ""),
                                    project_short_id=str(project.short_id or ""), turn=True)
    except Exception:  # noqa: BLE001 — the check never breaks the work it guards
        why = []
    if why:
        raise HTTPException(402, "Not started: " + "; ".join(why) + ".")
    try:
        job = await asyncio.to_thread(L.start_translation, project.output_dir, body.language,
                                      by=str(user.email or user.id))
    except L.LanguagesRefused as exc:
        raise _refused(exc) from exc
    await _trail(db, user, project, "app_languages.translate", {"languages": job.get("languages"), "words": job.get("words")})
    return {"job": job}
