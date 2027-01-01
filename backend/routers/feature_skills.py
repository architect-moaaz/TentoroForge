"""Feature skills: the organisation's library of whole features, and adding one to an app.

  GET    /api/orgs/{org}/feature-skills                    the library: each skill, its versions and parameters
  GET    /api/orgs/{org}/feature-skills/{slug}             one skill whole (?version= pins one; default the newest)
  POST   /api/orgs/{org}/feature-skills                    any member: a new skill, version 1.0.0
  PUT    /api/orgs/{org}/feature-skills/{slug}             its writer, or an admin: a NEW version (never a rewrite)
  DELETE /api/orgs/{org}/feature-skills/{slug}             its writer, or an admin: remove it from the library
  GET    /api/orgs/{org}/feature-skills/{slug}/apps        the organisation's apps, and which version each took in

  GET    /api/projects/{id}/feature-skills                 what this app took in, and its parts to choose from
  POST   /api/projects/{id}/feature-skills/extract         a package draft from the parts a person chose
  POST   /api/projects/{id}/feature-skills/{slug}/preview  a dry run: what it would add, the diff; nothing changes
  POST   /api/projects/{id}/feature-skills/{slug}/apply    add it: one Blueprint version, re-projected, recorded

A package is the organisation's: visible to its members and no one else, and only ever applied to the
organisation's own apps (the library a project reads is its own organisation's). Removing a skill from the
library changes no app: each keeps what it took in (`services.feature_skills`).
"""
from __future__ import annotations

import asyncio
import logging
import re
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from models.project import Project
from models.skills import FeatureSkill
from services import feature_skills as fs
from services import skill_library as lib
from services import skill_router
from services.features import feature_gate
from services.org_access import require_org_member
from services.project_service import get_project_with_auth

logger = logging.getLogger(__name__)
router = APIRouter(tags=["feature-skills"], dependencies=[Depends(feature_gate("skills"))])

_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
#: Feature skills one organisation may keep (each with its versions).
MAX_FEATURE_SKILLS = 100
#: Versions one feature skill may keep.
MAX_VERSIONS = 50


class ParamOut(BaseModel):
    name: str
    label: str
    kind: str
    default: str | int | float | None = None
    required: bool = True
    help: str = ""
    options: list[str] = Field(default_factory=list)
    of: str = ""


class VersionOut(BaseModel):
    version: str
    notes: str = ""
    author: str = ""
    created_at: str = ""


class FeatureSkillOut(BaseModel):
    slug: str
    name: str
    description: str
    category: str
    category_name: str
    version: str
    versions: list[VersionOut]
    author: str
    parameters: list[ParamOut]
    #: The build stages that read its guidance, in words.
    applies_to: list[str] = Field(default_factory=list)
    agents: list[str] = Field(default_factory=list)
    agents_chosen: bool = False
    #: What the fragment holds, counted: {"entities": 2, "pages": 1, …}.
    holds: dict[str, int] = Field(default_factory=dict)
    can_edit: bool = False
    apps_using: int = 0


class FeatureSkillDetail(FeatureSkillOut):
    guidance: str
    fragment: dict[str, Any]
    components: list[dict[str, Any]]
    proofs: list[dict[str, Any]]
    notes: str = ""


class LibraryOut(BaseModel):
    skills: list[FeatureSkillOut]
    categories: list[dict[str, str]]
    can_manage: bool


class FeatureSkillBody(BaseModel):
    name: str = Field(..., max_length=200)
    description: str = Field(..., max_length=1000)
    category: str = Field(default="product", max_length=32)
    guidance: str = Field(default="", max_length=fs.MAX_GUIDANCE + 1000)
    agents: list[str] | None = None
    fragment: dict[str, Any] = Field(default_factory=dict)
    parameters: list[dict[str, Any]] = Field(default_factory=list, max_length=fs.MAX_PARAMS + 5)
    components: list[dict[str, Any]] = Field(default_factory=list, max_length=fs.MAX_COMPONENTS + 5)
    proofs: list[dict[str, Any]] = Field(default_factory=list, max_length=fs.MAX_PROOFS + 5)
    notes: str = Field(default="", max_length=2000)
    #: A new version: which number moves (`minor` by default), or the version itself.
    bump: Literal["major", "minor", "patch"] = "minor"
    version: str | None = Field(default=None, max_length=32)


class AppliedOut(BaseModel):
    skill: str
    name: str
    version: str
    params: dict[str, Any]
    appliedAt: str
    by: str = ""
    added: list[str] = Field(default_factory=list)
    reused: list[str] = Field(default_factory=list)
    #: The newest version in the library, when it is newer than the one applied.
    newer: str = ""


class ProjectFeatureSkillsOut(BaseModel):
    applied: list[AppliedOut]
    parts: dict[str, Any]


class ExtractBody(BaseModel):
    entities: list[str] = Field(default_factory=list, max_length=60)
    pages: list[str] = Field(default_factory=list, max_length=60)
    workflows: list[str] = Field(default_factory=list, max_length=60)
    name: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=1000)


class ApplyBody(BaseModel):
    version: str | None = Field(default=None, max_length=32)
    params: dict[str, Any] = Field(default_factory=dict)


class ApplyOut(BaseModel):
    skill: str
    name: str
    version: str
    dry_run: bool
    params: dict[str, Any]
    added: list[dict[str, Any]]
    reused: list[dict[str, Any]]
    proofs: list[dict[str, Any]]
    summary: str
    diff: list[dict[str, Any]] = Field(default_factory=list)
    blueprint_version: int | None = None
    files: list[str] = Field(default_factory=list)


class AppOut(BaseModel):
    id: uuid.UUID
    short_id: str = ""
    name: str
    #: The versions of this skill the app took in ([] = none).
    versions: list[str] = Field(default_factory=list)


class AppsOut(BaseModel):
    apps: list[AppOut]


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _is_admin(member: Any) -> bool:
    from models.org import OrgMemberRole
    return member.role in (OrgMemberRole.admin, OrgMemberRole.owner)


async def _rows(db: AsyncSession, org_id: uuid.UUID, slug: str | None = None) -> list[FeatureSkill]:
    q = select(FeatureSkill).where(FeatureSkill.org_id == org_id)
    if slug is not None:
        q = q.where(FeatureSkill.slug == slug)
    return list((await db.execute(q)).scalars().all())


def _by_slug(rows: list[FeatureSkill]) -> dict[str, list[FeatureSkill]]:
    out: dict[str, list[FeatureSkill]] = {}
    for r in rows:
        out.setdefault(r.slug, []).append(r)
    for versions in out.values():
        versions.sort(key=lambda r: fs.parse_version(r.version), reverse=True)
    return out


def _holds(fragment: dict, components: list) -> dict[str, int]:
    out = {k: len(v) for k, v in (fragment or {}).items() if isinstance(v, list) and v}
    if components:
        out["components"] = len(components)
    return out


def _can_edit(versions: list[FeatureSkill], user: PlatformUser, admin: bool) -> bool:
    first = versions[-1]
    return admin or (first.created_by is not None and first.created_by == user.id)


def _out(versions: list[FeatureSkill], user: PlatformUser, admin: bool, apps: int = 0,
         pinned: FeatureSkill | None = None) -> FeatureSkillOut:
    row = pinned or versions[0]
    agents = list(row.agents) if row.agents is not None else list(fs.agents_for(row.fragment or {}, row.components or []))
    return FeatureSkillOut(
        slug=row.slug, name=row.name, description=row.description or "", category=row.category,
        category_name=lib.CATEGORIES.get(row.category, row.category), version=row.version,
        versions=[VersionOut(version=v.version, notes=v.notes or "", author=v.author or "",
                             created_at=v.created_at.isoformat(timespec="seconds") if v.created_at else "")
                  for v in versions],
        author=versions[-1].author or "", parameters=[ParamOut(**{k: v for k, v in p.items() if k in ParamOut.model_fields})
                                                       for p in row.parameters or []],
        applies_to=[skill_router.agent_label(a) for a in agents], agents=agents, agents_chosen=row.agents is not None,
        holds=_holds(row.fragment or {}, row.components or []), can_edit=_can_edit(versions, user, admin), apps_using=apps)


def _detail(versions: list[FeatureSkill], user: PlatformUser, admin: bool, pinned: FeatureSkill | None = None,
            apps: int = 0) -> FeatureSkillDetail:
    row = pinned or versions[0]
    return FeatureSkillDetail(**_out(versions, user, admin, apps, pinned=row).model_dump(), guidance=row.guidance or "",
                              fragment=dict(row.fragment or {}), components=list(row.components or []),
                              proofs=list(row.proofs or []), notes=row.notes or "")


def _checked_or_422(body: FeatureSkillBody, *, version: str, author: str) -> dict:
    try:
        pkg = fs.check_package({**body.model_dump(exclude={"bump"}), "version": version, "author": author})
    except fs.FeatureSkillError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    pkg.pop("unused", None)
    return pkg


def _fields(pkg: dict) -> dict:
    return {k: pkg[k] for k in ("name", "description", "category", "agents", "guidance", "fragment", "parameters",
                                "components", "proofs", "notes", "version")}


def _free_slug(name: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:56] or "feature"
    if len(base) < 2:
        base = f"feature-{base}"
    candidate, n = base, 1
    while candidate in taken:
        n += 1
        candidate = f"{base}-{n}"
    return candidate


def _project_dir(project: Any) -> Path:
    from routers.blueprint_generate import _output_dir
    return Path(_output_dir(project))


async def _org_projects(db: AsyncSession, org_id: uuid.UUID) -> list[Project]:
    return list((await db.execute(select(Project).where(Project.org_id == org_id).order_by(Project.name).limit(500))).scalars())


def _applied_versions(out_dir: Path, slug: str) -> list[str]:
    if not out_dir.is_dir():
        return []
    try:
        return [str(a.get("version")) for a in fs.applied_in(out_dir) if a.get("skill") == slug]
    except Exception:  # noqa: BLE001 — an unreadable app counts as one that took nothing in
        return []


async def _apps_using(db: AsyncSession, org_id: uuid.UUID) -> dict[str, int]:
    dirs = [_project_dir(p) for p in await _org_projects(db, org_id)]

    def count() -> dict[str, int]:
        counts: dict[str, int] = {}
        for d in dirs:
            if not (d / fs.APPLIED_FILE).is_file():
                continue
            for slug in {str(a.get("skill")) for a in fs.applied_in(d)}:
                counts[slug] = counts.get(slug, 0) + 1
        return counts
    return await asyncio.to_thread(count)


def _slug_or_404(slug: str) -> None:
    if not _SLUG.match(slug or ""):
        raise HTTPException(status_code=404, detail="Feature skill not found")


# --------------------------------------------------------------------------- #
# The library
# --------------------------------------------------------------------------- #

@router.get("/api/orgs/{org_id}/feature-skills", response_model=LibraryOut)
async def list_feature_skills(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                              db: AsyncSession = Depends(get_db)) -> LibraryOut:
    member = await require_org_member(org_id, user, db)
    admin = _is_admin(member)
    grouped = _by_slug(await _rows(db, org_id))
    counts = await _apps_using(db, org_id)
    skills = sorted((_out(v, user, admin, counts.get(s, 0)) for s, v in grouped.items()), key=lambda o: o.name.lower())
    return LibraryOut(skills=skills, categories=[{"key": k, "name": v} for k, v in lib.CATEGORIES.items()],
                      can_manage=admin)


@router.get("/api/orgs/{org_id}/feature-skills/{slug}", response_model=FeatureSkillDetail)
async def get_feature_skill(org_id: uuid.UUID, slug: str, version: str | None = Query(default=None, max_length=32),
                            user: PlatformUser = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> FeatureSkillDetail:
    member = await require_org_member(org_id, user, db)
    _slug_or_404(slug)
    versions = _by_slug(await _rows(db, org_id, slug)).get(slug)
    if not versions:
        raise HTTPException(status_code=404, detail="Feature skill not found")
    pinned = next((v for v in versions if v.version == version), None) if version else versions[0]
    if pinned is None:
        raise HTTPException(status_code=404, detail=f"{versions[0].name} has no version {version}.")
    return _detail(versions, user, _is_admin(member), pinned)


@router.post("/api/orgs/{org_id}/feature-skills", response_model=FeatureSkillDetail, status_code=201)
async def create_feature_skill(org_id: uuid.UUID, body: FeatureSkillBody, user: PlatformUser = Depends(get_current_user),
                               db: AsyncSession = Depends(get_db)) -> FeatureSkillDetail:
    """A new feature skill, at 1.0.0 (or the version given). Any member may write one; the organisation sees it."""
    member = await require_org_member(org_id, user, db)
    uid, admin = user.id, _is_admin(member)
    version = body.version or "1.0.0"
    pkg = _checked_or_422(body, version=version, author=user.name or user.email or "")
    for _attempt in range(4):
        grouped = _by_slug(await _rows(db, org_id))
        if len(grouped) >= MAX_FEATURE_SKILLS:
            raise HTTPException(status_code=409, detail=f"An organisation keeps at most {MAX_FEATURE_SKILLS} feature skills. "
                                "Remove one you no longer use first.")
        same = next((v for v in grouped.values() if v[0].name.casefold() == pkg["name"].casefold()), None)
        if same is not None:
            raise HTTPException(status_code=409, detail=f"Your organisation already has a feature skill called “{same[0].name}”. "
                                "Save this as its next version, or choose another name.")
        row = FeatureSkill(org_id=org_id, created_by=uid, slug=_free_slug(pkg["name"], set(grouped)),
                           author=pkg["author"], **_fields(pkg))
        db.add(row)
        try:
            await db.commit()
            break
        except IntegrityError:
            await db.rollback()      # two saves took one address at the same moment: the next one is free
    else:
        raise HTTPException(status_code=409, detail="That feature skill could not be saved because of another change at "
                            "the same moment. Try again.")
    await db.refresh(row)
    return _detail([row], user, admin)


@router.put("/api/orgs/{org_id}/feature-skills/{slug}", response_model=FeatureSkillDetail)
async def new_version(org_id: uuid.UUID, slug: str, body: FeatureSkillBody, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> FeatureSkillDetail:
    """Save a NEW version. Nothing already saved is rewritten, so an app that applied an older one keeps it."""
    member = await require_org_member(org_id, user, db)
    _slug_or_404(slug)
    uid, admin = user.id, _is_admin(member)
    versions = _by_slug(await _rows(db, org_id, slug)).get(slug)
    if not versions:
        raise HTTPException(status_code=404, detail="Feature skill not found")
    if not _can_edit(versions, user, admin):
        raise HTTPException(status_code=403, detail="Only the person who wrote this feature skill, or an admin, can "
                            "save a new version of it.")
    if len(versions) >= MAX_VERSIONS:
        raise HTTPException(status_code=409, detail=f"This feature skill already has {MAX_VERSIONS} versions.")
    latest = versions[0].version
    version = body.version or fs.next_version(latest, body.bump)
    try:
        if fs.parse_version(version) <= fs.parse_version(latest):
            raise HTTPException(status_code=409, detail=f"A new version must come after {latest}; {version} does not.")
    except fs.FeatureSkillError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    pkg = _checked_or_422(body, version=version, author=user.name or user.email or "")
    others = [v for s, v in _by_slug(await _rows(db, org_id)).items() if s != slug]
    if any(v[0].name.casefold() == pkg["name"].casefold() for v in others):
        raise HTTPException(status_code=409, detail="Another feature skill in your organisation already has that name.")
    row = FeatureSkill(org_id=org_id, created_by=uid, slug=slug, author=pkg["author"], **_fields(pkg))
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail=f"Version {version} was saved by someone else a moment ago. "
                            "Open the skill again and save the next one.") from None
    await db.refresh(row)
    return _detail([row, *versions], user, admin)


@router.delete("/api/orgs/{org_id}/feature-skills/{slug}", status_code=204)
async def delete_feature_skill(org_id: uuid.UUID, slug: str, user: PlatformUser = Depends(get_current_user),
                               db: AsyncSession = Depends(get_db)) -> None:
    """Remove it from the library, every version. The apps that applied it keep what they took in."""
    member = await require_org_member(org_id, user, db)
    _slug_or_404(slug)
    versions = _by_slug(await _rows(db, org_id, slug)).get(slug)
    if not versions:
        raise HTTPException(status_code=404, detail="Feature skill not found")
    if not _can_edit(versions, user, _is_admin(member)):
        raise HTTPException(status_code=403, detail="Only the person who wrote this feature skill, or an admin, can remove it.")
    await db.execute(delete(FeatureSkill).where(FeatureSkill.org_id == org_id, FeatureSkill.slug == slug))
    await db.commit()


@router.get("/api/orgs/{org_id}/feature-skills/{slug}/apps", response_model=AppsOut)
async def feature_skill_apps(org_id: uuid.UUID, slug: str, user: PlatformUser = Depends(get_current_user),
                             db: AsyncSession = Depends(get_db)) -> AppsOut:
    await require_org_member(org_id, user, db)
    _slug_or_404(slug)
    if not await _rows(db, org_id, slug):
        raise HTTPException(status_code=404, detail="Feature skill not found")
    dirs = [(p, _project_dir(p)) for p in await _org_projects(db, org_id)]

    def read() -> list[AppOut]:
        return [AppOut(id=p.id, short_id=str(getattr(p, "short_id", "") or ""), name=p.name or "Untitled",
                       versions=_applied_versions(d, slug)) for p, d in dirs]
    return AppsOut(apps=await asyncio.to_thread(read))


# --------------------------------------------------------------------------- #
# One app
# --------------------------------------------------------------------------- #

def _doc_or_409(out_dir: Path) -> dict:
    from services.blueprint.service import BlueprintService
    try:
        return BlueprintService.load(output_dir=str(out_dir)).doc
    except FileNotFoundError:
        raise HTTPException(status_code=409, detail="This app has no Blueprint yet: build it first.") from None


@router.get("/api/projects/{project_id}/feature-skills", response_model=ProjectFeatureSkillsOut)
async def project_feature_skills(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                                 db: AsyncSession = Depends(get_db)) -> ProjectFeatureSkillsOut:
    project = await get_project_with_auth(project_id, user, db)
    out_dir = _project_dir(project)
    doc = await asyncio.to_thread(_doc_or_409, out_dir)
    latest = {s: v[0].version for s, v in _by_slug(await _rows(db, project.org_id)).items()}
    applied = []
    for a in doc.get("appliedSkills") or []:
        newer = latest.get(str(a.get("skill")), "")
        try:
            newer = newer if newer and fs.parse_version(newer) > fs.parse_version(str(a.get("version"))) else ""
        except fs.FeatureSkillError:
            newer = ""
        applied.append(AppliedOut(**{k: a.get(k) for k in ("skill", "name", "version", "appliedAt")},
                                  params=dict(a.get("params") or {}), by=str(a.get("by") or ""),
                                  added=list(a.get("added") or []), reused=list(a.get("reused") or []), newer=newer))
    return ProjectFeatureSkillsOut(applied=applied, parts=fs.parts_of(doc))


@router.post("/api/projects/{project_id}/feature-skills/extract", response_model=FeatureSkillDetail)
async def extract(project_id: uuid.UUID, body: ExtractBody, user: PlatformUser = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)) -> FeatureSkillDetail:
    """A draft from the parts chosen. Not saved: the person reads it, edits it, and keeps it in the library."""
    project = await get_project_with_auth(project_id, user, db)
    out_dir = _project_dir(project)
    try:
        draft = await asyncio.to_thread(fs.extract_feature_skill, out_dir, body.model_dump())
    except fs.FeatureSkillError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    agents = list(fs.agents_for(draft["fragment"], draft["components"]))
    return FeatureSkillDetail(
        slug=draft["slug"], name=draft["name"], description=draft["description"], category=draft["category"],
        category_name=lib.CATEGORIES.get(draft["category"], draft["category"]), version=draft["version"], versions=[],
        author=user.name or user.email or "", parameters=[ParamOut(**{k: v for k, v in p.items() if k in ParamOut.model_fields})
                                                          for p in draft["parameters"]],
        applies_to=[skill_router.agent_label(a) for a in agents], agents=agents,
        holds=_holds(draft["fragment"], draft["components"]), can_edit=True, guidance=draft["guidance"],
        fragment=draft["fragment"], components=draft["components"], proofs=draft["proofs"])


async def _package(db: AsyncSession, org_id: uuid.UUID, slug: str, version: str | None) -> dict:
    """The version to apply, from the app's OWN organisation's library."""
    _slug_or_404(slug)
    versions = _by_slug(await _rows(db, org_id, slug)).get(slug)
    if not versions:
        raise HTTPException(status_code=404, detail="Feature skill not found")
    row = next((v for v in versions if v.version == version), None) if version else versions[0]
    if row is None:
        raise HTTPException(status_code=404, detail=f"{versions[0].name} has no version {version}.")
    return fs.package_of(row)


async def _apply(project_id: uuid.UUID, slug: str, body: ApplyBody, user: PlatformUser, db: AsyncSession,
                 *, dry_run: bool) -> ApplyOut:
    project = await get_project_with_auth(project_id, user, db)
    out_dir = _project_dir(project)
    package = await _package(db, project.org_id, slug, body.version)
    who = str(user.email or "")
    try:
        out = await asyncio.to_thread(lambda: fs.apply_feature_skill(out_dir, slug, package["version"], body.params,
                                                                     package=package, dry_run=dry_run, by=who))
    except fs.FeatureSkillError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return ApplyOut(**{k: v for k, v in out.items() if k in ApplyOut.model_fields})


@router.post("/api/projects/{project_id}/feature-skills/{slug}/preview", response_model=ApplyOut)
async def preview(project_id: uuid.UUID, slug: str, body: ApplyBody, user: PlatformUser = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)) -> ApplyOut:
    """What it would add, and the diff. Nothing changes."""
    return await _apply(project_id, slug, body, user, db, dry_run=True)


@router.post("/api/projects/{project_id}/feature-skills/{slug}/apply", response_model=ApplyOut)
async def apply(project_id: uuid.UUID, slug: str, body: ApplyBody, user: PlatformUser = Depends(get_current_user),
                db: AsyncSession = Depends(get_db)) -> ApplyOut:
    """Add it to the app: one Blueprint version, written out, and its proofs among the app's statements."""
    return await _apply(project_id, slug, body, user, db, dry_run=False)
