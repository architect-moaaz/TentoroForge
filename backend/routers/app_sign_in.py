"""App settings → Sign-in (`services.sign_in_settings`): how people sign in to
one application, for its organisation's admins, with no code.

GET says the ways in, each provider with its settings, which of its keys are
set (never their values) and the redirect address for every address the app
answers on. PUT turns email-and-password and the email link on or off. A
provider is added (POST …/providers), changed (PATCH …/providers/{id}: its
settings and its keys), removed (DELETE) and proven (POST …/check). Every
change to how people sign in goes through the seams Smith uses.
"""
from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from services.project_service import get_project_with_auth

router = APIRouter()


async def _project(project_id: uuid.UUID, user: PlatformUser, db: AsyncSession):
    """The project, for whoever holds "App settings" on it — an owner or
    admin unless their organisation decided otherwise (as the organisation's
    Integrations page: these are its keys and its people's way in)."""
    from services.platform_permissions import require_permission
    project = await get_project_with_auth(project_id, user, db)
    await require_permission(user, project.org_id, "app.settings", db, project=project)
    if not project.output_dir:
        raise HTTPException(409, "This app has not been built yet.")
    return project


def _refused(exc) -> HTTPException:
    return HTTPException(status_code=getattr(exc, "status", 400), detail=str(exc))


class Ways(BaseModel):
    password: bool | None = None
    magicLink: bool | None = None


class Authenticator(BaseModel):
    role: str = Field(..., max_length=120)
    level: Literal["off", "optional", "required"]


class NewProvider(BaseModel):
    provider: Literal["google", "microsoft", "linkedin", "okta", "oidc", "saml"]
    name: str = Field("", max_length=60)


class Keys(BaseModel):
    """What the owner pasted. Left out: unchanged; "": the app's own value removed."""
    clientId: str | None = Field(None, max_length=512)
    clientSecret: str | None = Field(None, max_length=4096)
    issuer: str | None = Field(None, max_length=512)
    tenant: str | None = Field(None, max_length=255)


class ProviderChange(BaseModel):
    name: str | None = Field(None, max_length=60)
    domains: list[str] | None = None
    provisioning: Literal["invite_only", "just_in_time"] | None = None
    signUpRole: str | None = None
    roleMap: dict[str, str] | None = None
    roleClaim: str | None = Field(None, max_length=80)
    roleDefault: str | None = None
    keys: Keys | None = None


class CheckAsk(BaseModel):
    metadataUrl: str = Field("", max_length=2048)
    metadataXml: str = Field("", max_length=500_000)


@router.get("/api/projects/{project_id}/sign-in")
async def read_sign_in(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)) -> dict:
    from services import sign_in_settings as S
    project = await _project(project_id, user, db)
    try:
        return await S.view(db, project)
    except S.SettingsRefused as exc:
        raise _refused(exc) from exc


@router.put("/api/projects/{project_id}/sign-in")
async def set_ways(project_id: uuid.UUID, body: Ways, user: PlatformUser = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)) -> dict:
    from services import sign_in_settings as S
    project = await _project(project_id, user, db)
    try:
        out = S.change_ways(project.output_dir, password=body.password, magic_link=body.magicLink)
        return {"said": out["said"], "view": await S.view(db, project)}
    except S.SettingsRefused as exc:
        raise _refused(exc) from exc


@router.put("/api/projects/{project_id}/sign-in/authenticator")
async def set_authenticator(project_id: uuid.UUID, body: Authenticator, user: PlatformUser = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> dict:
    """Two-step sign-in for one role's people: an authenticator app's code off, optional, or required."""
    from services import sign_in_settings as S
    project = await _project(project_id, user, db)
    try:
        out = S.change_authenticator(project.output_dir, body.role, body.level)
        return {"said": out["said"], "view": await S.view(db, project)}
    except S.SettingsRefused as exc:
        raise _refused(exc) from exc


@router.post("/api/projects/{project_id}/sign-in/providers")
async def add_provider(project_id: uuid.UUID, body: NewProvider, user: PlatformUser = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)) -> dict:
    from services import sign_in_settings as S
    project = await _project(project_id, user, db)
    try:
        out = S.add_provider(project.output_dir, body.provider, name=body.name)
        return {**out, "view": await S.view(db, project)}
    except S.SettingsRefused as exc:
        raise _refused(exc) from exc


@router.patch("/api/projects/{project_id}/sign-in/providers/{entry_id}")
async def change_provider(project_id: uuid.UUID, entry_id: str, body: ProviderChange,
                          user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    from services import sign_in_settings as S
    project = await _project(project_id, user, db)
    said: list[str] = []
    try:
        out = S.change_provider(project.output_dir, entry_id, {
            "name": body.name, "domains": body.domains, "provisioning": body.provisioning,
            "sign_up_role": body.signUpRole, "role_map": body.roleMap, "role_claim": body.roleClaim,
            "role_default": body.roleDefault})
        if out:
            said.append(out["said"])
        if body.keys is not None:
            changed = await S.save_keys(db, project, entry_id, body.keys.model_dump(), by=user.id)
            if changed:
                said.append("The keys are saved; Check connection proves them, and a publish puts them live.")
        return {"said": " ".join(said), "view": await S.view(db, project)}
    except S.SettingsRefused as exc:
        raise _refused(exc) from exc


@router.delete("/api/projects/{project_id}/sign-in/providers/{entry_id}")
async def remove_provider(project_id: uuid.UUID, entry_id: str, user: PlatformUser = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)) -> dict:
    from services import sign_in_settings as S
    project = await _project(project_id, user, db)
    try:
        out = S.remove_provider(project.output_dir, entry_id)
        await S.drop_keys(db, project, entry_id)
        return {"said": out["said"], "view": await S.view(db, project)}
    except S.SettingsRefused as exc:
        raise _refused(exc) from exc


@router.post("/api/projects/{project_id}/sign-in/providers/{entry_id}/check")
async def check_provider(project_id: uuid.UUID, entry_id: str, body: CheckAsk | None = None,
                         user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    from services import sign_in_settings as S
    project = await _project(project_id, user, db)
    ask = body or CheckAsk()
    try:
        out = await S.check(db, project, entry_id, metadata_url=ask.metadataUrl, metadata_xml=ask.metadataXml)
        return {**out, "view": await S.view(db, project)}
    except S.SettingsRefused as exc:
        raise _refused(exc) from exc
