"""Skills: the library, an organisation's own, and what each app follows.

  GET    /api/orgs/{org}/skills                       the catalogue, with what is on
  GET    /api/orgs/{org}/skills/{source}/{slug}       one skill, whole
  GET    /api/orgs/{org}/skills/{source}/{slug}/file  a reference file it lists
  PUT    /api/orgs/{org}/skills/{source}/{slug}/use   admin: on or off for every app
  POST   /api/orgs/{org}/skills                       any member: write a custom skill
  PUT    /api/orgs/{org}/skills/org/{slug}            its writer, or an admin: change it
  POST   /api/orgs/{org}/skills/preview               any member: what a draft would be filed under
  POST   /api/orgs/{org}/skills/import                admin: bring one in from GitHub
  DELETE /api/orgs/{org}/skills/org/{slug}            its writer, or an admin: remove a custom skill

  GET    /api/projects/{id}/skills                    what this app follows, and what it could
  PUT    /api/projects/{id}/skills/{source}/{slug}    on or off for this app

Reading, and writing a custom skill, are for any member of the organisation; a custom skill is
visible to the members of that organisation and to no one else. Changing or removing one is for
whoever wrote it and for the organisation's admins. Choosing for every app, and importing, are for
its admins. Choosing for one app is for anyone who can open
it — and it is what Smith does when asked (`services.smith.skill_tools`).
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
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from models.project import Project
from models.skills import OrgSkill, SkillUse
from services.platform_permissions import require_permission
from services import skill_import
from services import skill_overlap
from services import skill_library as lib
from services import skill_router
from services import skills as sk
from services.features import feature_gate
from services.org_access import require_org_member
from services.project_service import get_project_with_auth

logger = logging.getLogger(__name__)
router = APIRouter(tags=["skills"], dependencies=[Depends(feature_gate("skills"))])

_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


class ClashOut(BaseModel):
    ref: str
    name: str
    why: str


def _clash_out(c: skill_overlap.Clash) -> ClashOut:
    return ClashOut(ref=c.ref, name=c.name, why=c.why)


class SkillOut(BaseModel):
    ref: str
    slug: str
    #: "feature": the guidance of a feature skill this app took in (`services.feature_skills`).
    source: Literal["library", "org", "feature"]
    name: str
    summary: str
    description: str
    category: str
    category_name: str
    tags: list[str]
    author: str
    license: str
    source_url: str
    source_ref: str
    size: int
    files: list[str]
    #: GitHub stars of the source repository (0 when unknown).
    stars: int = 0
    #: The build agents that read it (the part of the app each one writes is in `applies_to`);
    #: Smith reads every skill in use, so it is not listed. Empty = only Smith applies it.
    agents: list[str] = []
    applies_to: list[str] = []
    #: Where it came from: the platform's library, a GitHub import, or written by a person here.
    origin: Literal["library", "github", "created", "feature"] = "library"
    #: The viewer may change or remove it (a skill they wrote, or any custom skill for an admin).
    can_edit: bool = False
    #: The category and agents were chosen by hand (not left to the router): the editor shows them as set.
    agents_chosen: bool = False
    updated_at: str = ""
    #: Switched on for every app of the organisation.
    on_for_org: bool = False
    #: How many of the organisation's apps follow it.
    apps_using: int | None = None
    #: Skills already in use (in this app, or for every app in the organisation's list) that cover the same ground:
    #: this one cannot be added alongside them.
    clashes: list[ClashOut] = Field(default_factory=list)


class SkillDetail(SkillOut):
    body: str


class CategoryOut(BaseModel):
    key: str
    name: str
    count: int


class CatalogueOut(BaseModel):
    skills: list[SkillOut]
    categories: list[CategoryOut]
    max_in_use: int
    can_manage: bool
    #: Any member may write a custom skill.
    can_create: bool = True


class UseBody(BaseModel):
    on: bool
    #: Skills to remove in the same step, because the one being added overlaps them (all of them must be listed).
    replace: list[str] = Field(default_factory=list, max_length=sk.MAX_IN_USE)


class ImportBody(BaseModel):
    url: str = Field(..., min_length=8, max_length=600)
    slug: str | None = Field(default=None, max_length=62)
    #: Which builders read it; blank = chosen from what the skill says.
    category: str | None = Field(default=None, max_length=40)


class SkillBody(BaseModel):
    """What a person writes to create or change a custom skill."""
    name: str = Field(..., max_length=200)
    description: str = Field(..., max_length=2000)
    body: str = Field(..., max_length=200_000)
    category: str = Field(..., max_length=40)
    #: None: the router decides which build stages read it from its category and words.
    #: A list (even empty): the writer chose; `[]` means only Smith applies it.
    agents: list[str] | None = Field(default=None, max_length=20)


class PreviewBody(BaseModel):
    name: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=2000)
    body: str = Field(default="", max_length=200_000)
    #: Blank: suggest one from what is written.
    category: str | None = Field(default=None, max_length=40)
    agents: list[str] | None = Field(default=None, max_length=20)
    #: The custom skill being edited, if any: never listed as covering the same ground as itself.
    slug: str | None = Field(default=None, max_length=64)


class PreviewOut(BaseModel):
    category: str | None
    category_name: str = ""
    #: True when the category was suggested rather than the one asked about.
    suggested: bool = False
    why: str = ""
    agents: list[str] = []
    applies_to: list[str] = []
    routed_by: str = ""
    #: Existing skills the draft covers the same ground as (one app can follow only one of each such pair).
    similar: list[ClashOut] = Field(default_factory=list)


class StageOut(BaseModel):
    key: str
    label: str


class HeldOut(BaseModel):
    skill: SkillOut
    because: ClashOut


class ActiveOut(BaseModel):
    skill: SkillOut
    via: Literal["organisation", "app", "smith", "feature"]
    by: str = ""
    at: str = ""


class OfferOut(BaseModel):
    skill: SkillOut
    by: str = ""
    note: str = ""
    at: str = ""


class ApplyBody(BaseModel):
    #: The apps to use the skill in: some, or all of the organisation's.
    project_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    all: bool = False
    #: "ask": each app asks its owner when opened (the default); "now": switched on at once.
    mode: Literal["ask", "now"] = "ask"
    note: str = Field(default="", max_length=300)


class AppStatusOut(BaseModel):
    id: uuid.UUID
    short_id: str = ""
    name: str
    status: Literal["on", "offered", "off"]
    via: str = ""


class AppsOut(BaseModel):
    apps: list[AppStatusOut]
    max_in_use: int


class ApplyResult(BaseModel):
    id: uuid.UUID
    name: str
    result: Literal["offered", "on", "already", "full", "clash", "error"]
    note: str = ""


class ApplyOut(BaseModel):
    results: list[ApplyResult]
    offered: int
    switched_on: int
    skipped: int


class AnswerBody(BaseModel):
    accept: bool
    replace: list[str] = Field(default_factory=list, max_length=sk.MAX_IN_USE)


class ProjectSkillsOut(BaseModel):
    offers: list[OfferOut] = Field(default_factory=list)
    in_use: list[ActiveOut]
    catalogue: list[SkillOut]
    categories: list[CategoryOut]
    gone: list[str]
    #: Chosen by this app but not followed: each overlaps a skill that has priority.
    held: list["HeldOut"] = Field(default_factory=list)
    max_in_use: int


class ChangeOut(BaseModel):
    changed: bool
    note: str
    in_use: list[ActiveOut]


def _out(s: lib.Skill, *, on_org: bool = False, apps: int | None = None) -> SkillOut:
    return SkillOut(ref=s.ref, slug=s.slug, source=s.source, name=s.name, summary=s.summary, description=s.description,
                    category=s.category, category_name=s.category_name, tags=list(s.tags), author=s.author,
                    license=s.license, source_url=s.source_url, source_ref=s.source_ref, size=s.size,
                    files=list(s.files), stars=s.stars, agents=list(s.build_agents),
                    origin="library" if s.source == "library" else ("feature" if s.source == "feature"
                                                                    else "github" if s.source_url else "created"),
                    applies_to=[skill_router.agent_label(a) for a in s.build_agents], on_for_org=on_org, apps_using=apps)


def _categories(skills: list[lib.Skill]) -> list[CategoryOut]:
    counts: dict[str, int] = {}
    for s in skills:
        counts[s.category] = counts.get(s.category, 0) + 1
    return [CategoryOut(key=k, name=v, count=counts[k]) for k, v in lib.CATEGORIES.items() if k in counts]


async def _org_rows(db: AsyncSession, org_id: uuid.UUID) -> list[OrgSkill]:
    return list((await db.execute(select(OrgSkill).where(OrgSkill.org_id == org_id, OrgSkill.enabled.is_(True)))).scalars().all())


def _is_admin(member: Any) -> bool:
    from models.org import OrgMemberRole
    return member.role in (OrgMemberRole.admin, OrgMemberRole.owner)


def _decorate(out: SkillOut, row: OrgSkill | None, viewer_id: uuid.UUID, admin: bool) -> SkillOut:
    """What only the organisation's own skills carry: who may change it, and whether its agents were chosen."""
    if row is None:
        return out
    # Its writer may change it until an admin switches it on for every app; from then on its text reaches
    # every app's agents, so only an admin changes or removes it (as only an admin switched it on).
    out.can_edit = bool(admin or (row.created_by is not None and row.created_by == viewer_id and not out.on_for_org))
    out.agents_chosen = row.agents is not None
    out.updated_at = row.updated_at.isoformat(timespec="seconds") if getattr(row, "updated_at", None) else ""
    return out


async def _org_state(db: AsyncSession, org_id: uuid.UUID) -> tuple[list[lib.Skill], set[str]]:
    rows = await _org_rows(db, org_id)
    uses = {r.skill_ref for r in (await db.execute(select(SkillUse).where(SkillUse.org_id == org_id))).scalars()}
    return [sk.from_row(r) for r in rows], uses


def _skill_or_404(source: str, slug: str, custom: list[lib.Skill]) -> lib.Skill:
    if source not in ("library", "org") or not _SLUG.match(slug):
        raise HTTPException(status_code=404, detail="Skill not found")
    cat = sk.catalogue(custom=custom)
    found = cat.get(f"{source}:{slug}")
    if found is None:
        raise HTTPException(status_code=404, detail="Skill not found")
    return found


async def _adopt_quietly(out_dir: Path, org_id: uuid.UUID, db: AsyncSession) -> None:
    """Read the organisation's choices into the app; a disk fault leaves the last reading."""
    try:
        await sk.adopt(out_dir, org_id, db)
    except Exception:  # noqa: BLE001
        logger.warning("[skills] could not refresh %s", out_dir, exc_info=True)


def _project_dir(project: Project) -> Path:
    from routers.blueprint_generate import _output_dir
    return Path(_output_dir(project))


def _count_apps(dirs: list[Path], org_uses: set[str]) -> dict[str, int]:
    """How many apps follow each skill: their own choices, plus the
    organisation's, less what each turned off."""
    counts: dict[str, int] = {}
    for d in dirs:
        app = sk.read_app(d)
        refs = {u["ref"] for u in app["uses"]} | (org_uses - set(app["off"]))
        for r in refs:
            counts[r] = counts.get(r, 0) + 1
    return counts


async def _app_counts(db: AsyncSession, org_id: uuid.UUID, org_uses: set[str]) -> dict[str, int]:
    projects = (await db.execute(select(Project).where(Project.org_id == org_id).limit(500))).scalars().all()
    paths = [_project_dir(p) for p in projects]
    return await asyncio.to_thread(lambda: _count_apps([d for d in paths if d.is_dir()], org_uses))


# --------------------------------------------------------------------------- #
# The organisation
# --------------------------------------------------------------------------- #

@router.get("/api/orgs/{org_id}/skills", response_model=CatalogueOut)
async def list_skills(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> CatalogueOut:
    member = await require_org_member(org_id, user, db)
    rows = await _org_rows(db, org_id)
    by_slug = {r.slug: r for r in rows}
    custom, uses = await _org_state(db, org_id)
    counts = await _app_counts(db, org_id, uses)
    skills = sorted(sk.catalogue(custom=custom).values(),
                    key=lambda s: (list(lib.CATEGORIES).index(s.category) if s.category in lib.CATEGORIES else 99, s.name.lower()))
    admin = _is_admin(member)
    on_wide = [s for s in skills if s.ref in uses]

    def shown(s: lib.Skill) -> SkillOut:
        out = _decorate(_out(s, on_org=s.ref in uses, apps=counts.get(s.ref, 0)),
                        by_slug.get(s.slug) if s.source == "org" else None, user.id, admin)
        if s.ref not in uses and on_wide:
            out.clashes = [_clash_out(c) for c in skill_overlap.clashes_with(s, on_wide)]
        return out
    return CatalogueOut(
        skills=[shown(s) for s in skills],
        categories=_categories(skills), max_in_use=sk.MAX_IN_USE, can_manage=admin, can_create=True)


@router.get("/api/orgs/{org_id}/skills/{source}/{slug}", response_model=SkillDetail)
async def get_skill(org_id: uuid.UUID, source: str, slug: str, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> SkillDetail:
    member = await require_org_member(org_id, user, db)
    custom, uses = await _org_state(db, org_id)
    skill = _skill_or_404(source, slug, custom)
    row = None
    if skill.source == "org":
        row = next((r for r in await _org_rows(db, org_id) if r.slug == skill.slug), None)
    base = _decorate(_out(skill, on_org=skill.ref in uses), row, user.id, _is_admin(member))
    return SkillDetail(**base.model_dump(), body=lib.body_of(skill))


@router.get("/api/orgs/{org_id}/skills/{source}/{slug}/file")
async def get_skill_file(org_id: uuid.UUID, source: str, slug: str, path: str = Query(..., max_length=200),
                         user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    await require_org_member(org_id, user, db)
    custom, _uses = await _org_state(db, org_id)
    skill = _skill_or_404(source, slug, custom)
    text = lib.file_of(skill, path)
    if text is None:
        raise HTTPException(status_code=404, detail="That file is not part of the skill")
    return {"path": path, "text": text}


async def _serialise_org_skills(db: AsyncSession, org_id: uuid.UUID) -> None:
    """One change to the organisation's "every app" list at a time (Postgres: a lock held until the commit), so
    two overlapping skills switched on together cannot both pass the overlap check."""
    try:
        if db.bind is not None and db.bind.dialect.name == "postgresql":
            await db.execute(select(func.pg_advisory_xact_lock(int(org_id.int % (2 ** 62)))))
    except Exception:  # a lock that cannot be taken must not stop the change; the check still runs
        logger.warning("[skills] could not lock the organisation's skill list", exc_info=True)


@router.put("/api/orgs/{org_id}/skills/{source}/{slug}/use", response_model=SkillOut)
async def use_for_every_app(org_id: uuid.UUID, source: str, slug: str, body: UseBody,
                            user: PlatformUser = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> SkillOut:
    await require_permission(user, org_id, "org.skills", db)
    await _serialise_org_skills(db, org_id)
    custom, uses = await _org_state(db, org_id)
    skill = _skill_or_404(source, slug, custom)
    if body.on and skill.ref not in uses:
        catalogue = sk.catalogue(custom=custom)
        clashes = skill_overlap.clashes_with(skill, [catalogue[r] for r in uses if r in catalogue])
        left = [c for c in clashes if c.ref not in set(body.replace)]
        if left:
            raise HTTPException(status_code=409, detail=skill_overlap.message(skill.name, left).replace("already in use", "already on for every app"))
        drop = [c.ref for c in clashes]
        if len(uses) - len(drop) >= sk.MAX_IN_USE:
            raise HTTPException(status_code=409, detail=f"At most {sk.MAX_IN_USE} skills can be on for every app. Turn one off first.")
        if drop:
            await db.execute(delete(SkillUse).where(SkillUse.org_id == org_id, SkillUse.skill_ref.in_(drop)))
            uses -= set(drop)
        db.add(SkillUse(org_id=org_id, skill_ref=skill.ref, added_by=user.id))
        uses.add(skill.ref)
        try:
            await db.flush()
        except IntegrityError:
            await db.rollback()
            _c, uses = await _org_state(db, org_id)
            return _out(skill, on_org=skill.ref in uses)
    elif not body.on and skill.ref in uses:
        await db.execute(delete(SkillUse).where(SkillUse.org_id == org_id, SkillUse.skill_ref == skill.ref))
        uses.discard(skill.ref)
    await db.commit()
    return _out(skill, on_org=skill.ref in uses)


@router.post("/api/orgs/{org_id}/skills/import", response_model=SkillOut, status_code=201)
async def import_skill(org_id: uuid.UUID, body: ImportBody, user: PlatformUser = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)) -> SkillOut:
    await require_permission(user, org_id, "org.skills", db)
    if body.category and body.category not in lib.CATEGORIES:
        raise HTTPException(status_code=422, detail="Choose one of the listed categories.")
    try:
        fields = await skill_import.fetch(body.url, slug=body.slug or "", category=body.category or "")
    except sk.SkillError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    existing = (await db.execute(select(OrgSkill).where(OrgSkill.org_id == org_id, OrgSkill.slug == fields["slug"]))).scalar_one_or_none()
    if existing is not None and not existing.source_url:
        raise HTTPException(status_code=409, detail="A custom skill written here already has that name, and an import "
                            "would overwrite it. Give the import another name, or rename that skill.")
    if existing is not None:
        for key, value in fields.items():
            setattr(existing, key, value)
        row = existing
    else:
        if ((await db.execute(select(func.count()).select_from(OrgSkill).where(OrgSkill.org_id == org_id))).scalar() or 0) >= sk.MAX_ORG_SKILLS:
            raise HTTPException(status_code=409, detail=f"An organisation can keep at most {sk.MAX_ORG_SKILLS} skills of its own.")
        row = OrgSkill(org_id=org_id, created_by=user.id, **fields)
        db.add(row)
    await db.commit()
    return _out(sk.from_row(row))


@router.delete("/api/orgs/{org_id}/skills/org/{slug}", status_code=204)
async def remove_custom(org_id: uuid.UUID, slug: str, user: PlatformUser = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)) -> None:
    member = await require_org_member(org_id, user, db)
    row = await _own_row(db, org_id, slug)
    _may_change(row, user, member, on_for_org=await _on_for_org(db, org_id, slug))
    await db.execute(delete(SkillUse).where(SkillUse.org_id == org_id, SkillUse.skill_ref == f"org:{slug}"))
    await db.delete(row)
    await db.commit()


async def _own_row(db: AsyncSession, org_id: uuid.UUID, slug: str) -> OrgSkill:
    """The organisation's own skill `slug`; 404 when there is none (or it belongs to another organisation)."""
    if not _SLUG.match(slug):
        raise HTTPException(status_code=404, detail="Skill not found")
    row = (await db.execute(select(OrgSkill).where(OrgSkill.org_id == org_id, OrgSkill.slug == slug))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Skill not found")
    return row


async def _on_for_org(db: AsyncSession, org_id: uuid.UUID, slug: str) -> bool:
    return (await db.execute(select(SkillUse.id).where(SkillUse.org_id == org_id, SkillUse.skill_ref == f"org:{slug}")
                             .limit(1))).first() is not None


def _may_change(row: OrgSkill, user: PlatformUser, member: Any, *, on_for_org: bool = False) -> None:
    if _is_admin(member):
        return
    if row.created_by is not None and row.created_by == user.id:
        if not on_for_org:
            return
        # Switching a skill on for every app is an admin's call; changing its text afterwards would change what
        # every app follows without one, and removing it would take it off every app.
        raise HTTPException(status_code=403, detail="An admin has switched this skill on for every app, so only an admin "
                            "can change or remove it now.")
    raise HTTPException(status_code=403, detail="Only the person who wrote this skill, or an admin, can change or remove it.")


def _fields_or_422(body: SkillBody, author: str) -> dict:
    try:
        return sk.skill_from_fields(name=body.name, description=body.description, body=body.body,
                                    category=body.category, agents=body.agents, author=author)
    except sk.SkillError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


def _name_conflict(name: str, rows: list[OrgSkill], *, ignore: str = "") -> None:
    clash = sk.name_clash_with_library(name)
    if clash:
        raise HTTPException(status_code=409, detail=f"A built-in skill is already called “{clash}”. "
                            "Choose a different name so “use this skill” is never ambiguous.")
    wanted = lib.collapse(name).lower()
    for r in rows:
        if r.slug != ignore and r.name.lower() == wanted:
            raise HTTPException(status_code=409, detail=f"Your organisation already has a skill called “{r.name}”. "
                                "Choose a different name, or change that one.")


def _free_slug(name: str, taken: set[str]) -> str:
    base = sk.slugify(name) or "skill"
    if len(base) < 2:
        base = f"skill-{base}"
    candidate, n = base, 1
    while candidate in taken or candidate in lib.library():
        n += 1
        candidate = f"{base[: 62 - len(str(n)) - 1]}-{n}"
    return candidate


async def _saved(db: AsyncSession, row: OrgSkill, fields: dict, viewer_id: uuid.UUID, admin: bool) -> SkillDetail:
    """The answer after a save. It is built from what was just written, so a refresh that finds the row
    gone (someone removed it in the same instant) cannot turn a saved skill into an error."""
    try:
        await db.refresh(row)
        shown = sk.from_row(row)
        decorated = _decorate(_out(shown), row, viewer_id, admin)
        body = row.body
    except Exception:  # noqa: BLE001
        shown = sk._custom(str(getattr(row, "slug", "") or ""), {**fields, "agents": fields.get("agents")})
        decorated = _out(shown)
        decorated.can_edit = True
        decorated.agents_chosen = fields.get("agents") is not None
        body = fields["body"]
    return SkillDetail(**decorated.model_dump(), body=body)


@router.post("/api/orgs/{org_id}/skills", response_model=SkillDetail, status_code=201)
async def create_skill(org_id: uuid.UUID, body: SkillBody, user: PlatformUser = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)) -> SkillDetail:
    """Write a custom skill. Any member may; it is visible to every member of this organisation and no one else."""
    member = await require_org_member(org_id, user, db)
    # Read off the session objects NOW: a rollback in the retry loop below expires them.
    uid, admin = user.id, _is_admin(member)
    fields = _fields_or_422(body, user.name or user.email or "")
    for attempt in range(4):
        rows = await _org_rows(db, org_id)
        if len(rows) >= sk.MAX_ORG_SKILLS:
            raise HTTPException(status_code=409, detail=f"An organisation can keep at most {sk.MAX_ORG_SKILLS} skills of its "
                                "own. Remove one you no longer use first.")
        _name_conflict(fields["name"], rows)
        row = OrgSkill(org_id=org_id, created_by=uid, slug=_free_slug(fields["name"], {r.slug for r in rows}), **fields)
        db.add(row)
        try:
            await db.commit()
            break
        except IntegrityError:
            # Two people saved at the same moment and took the same address: try the next free one.
            await db.rollback()
    else:
        raise HTTPException(status_code=409, detail="That skill could not be saved because of another change at the same "
                            "moment. Try again.")
    return await _saved(db, row, fields, uid, admin)


@router.put("/api/orgs/{org_id}/skills/org/{slug}", response_model=SkillDetail)
async def update_skill(org_id: uuid.UUID, slug: str, body: SkillBody, user: PlatformUser = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)) -> SkillDetail:
    """Change a custom skill. Its address (slug) stays; apps that use it follow the new text the next time they are opened."""
    member = await require_org_member(org_id, user, db)
    row = await _own_row(db, org_id, slug)
    _may_change(row, user, member, on_for_org=await _on_for_org(db, org_id, slug))
    uid, admin = user.id, _is_admin(member)
    if row.source_url:
        raise HTTPException(status_code=409, detail="This skill was imported from GitHub, so its text is the one on GitHub. "
                            "Import it again to update it, or write your own skill.")
    fields = _fields_or_422(body, row.author or user.name or "")
    _name_conflict(fields["name"], await _org_rows(db, org_id), ignore=slug)
    for key, value in fields.items():
        setattr(row, key, value)
    await db.commit()
    return await _saved(db, row, fields, uid, admin)


@router.post("/api/orgs/{org_id}/skills/preview", response_model=PreviewOut)
async def preview_skill(org_id: uuid.UUID, body: PreviewBody, user: PlatformUser = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)) -> PreviewOut:
    """What a draft would be filed under and which parts of the build would follow it. Saves nothing."""
    await require_org_member(org_id, user, db)
    custom, _uses = await _org_state(db, org_id)
    draft_slug = sk.slugify(body.name) or "draft"
    draft = lib.Skill(ref=f"org:{draft_slug}", slug=draft_slug, source="org", name=body.name.strip(),
                      description=body.description, summary=body.description[:200], category=body.category or "")
    editing = f"org:{body.slug}" if body.slug else ""
    similar = [_clash_out(c) for c in skill_overlap.clashes_with(
        draft, [x for x in sk.catalogue(custom=custom).values() if x.ref not in (draft.ref, editing)])][:4]
    category, suggested, why = body.category or None, False, ""
    if category and category not in lib.CATEGORIES:
        raise HTTPException(status_code=422, detail="Choose one of the listed categories.")
    if not category:
        category, why = skill_router.suggest_category(body.name, body.description, body.body)
        suggested = category is not None
    if category is None:
        return PreviewOut(category=None, suggested=False, why=why, agents=[], applies_to=[],
                          routed_by="Choose what kind of work it is about to see which parts of the build follow it.", similar=similar)
    try:
        routed = skill_router.route(slug=sk.slugify(body.name) or "draft", name=body.name, category=category,
                                    declared=body.agents, who="skill")
    except skill_router.RouteError as exc:
        raise HTTPException(status_code=422, detail=str(exc).replace("skill: ", "")) from None
    return PreviewOut(category=category, category_name=lib.CATEGORIES[category], suggested=suggested, why=why,
                      agents=list(routed.build_agents), applies_to=[skill_router.agent_label(a) for a in routed.build_agents],
                      routed_by=routed.why, similar=similar)


@router.get("/api/orgs/{org_id}/skills/stages", response_model=list[StageOut])
async def stages(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                 db: AsyncSession = Depends(get_db)) -> list[StageOut]:
    """The parts of the build a custom skill can be pointed at (for the editor's "choose the stages")."""
    await require_org_member(org_id, user, db)
    return [StageOut(key=k, label=v) for k, v in skill_router.AGENTS.items() if k != "smith"]


# --------------------------------------------------------------------------- #
# One app
# --------------------------------------------------------------------------- #

def _active_out(out_dir: Path, uses: set[str]) -> tuple[list[ActiveOut], list[str]]:
    active, gone = sk.effective(out_dir)
    return ([ActiveOut(skill=_out(a.skill, on_org=a.skill.ref in uses), via=a.via, by=a.by, at=a.at) for a in active], gone)


@router.get("/api/projects/{project_id}/skills", response_model=ProjectSkillsOut)
async def project_skills(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)) -> ProjectSkillsOut:
    project = await get_project_with_auth(project_id, user, db)
    out_dir = _project_dir(project)
    await _adopt_quietly(out_dir, project.org_id, db)
    custom, uses = await _org_state(db, project.org_id)
    in_use, gone = await asyncio.to_thread(_active_out, out_dir, uses)
    cat = sorted(sk.catalogue(out_dir, custom).values(),
                 key=lambda s: (list(lib.CATEGORIES).index(s.category) if s.category in lib.CATEGORIES else 99, s.name.lower()))
    catalogue_by_ref = {s.ref: s for s in cat}
    pending = [OfferOut(skill=_out(catalogue_by_ref[o["ref"]], on_org=o["ref"] in uses), by=str(o.get("by") or ""),
                        note=str(o.get("note") or ""), at=str(o.get("at") or ""))
               for o in await asyncio.to_thread(sk.offers, out_dir) if o["ref"] in catalogue_by_ref]
    running = [a.skill for a in await asyncio.to_thread(lambda: sk.effective(out_dir)[0])]
    held = await asyncio.to_thread(sk.held_back, out_dir)

    def shown(s: lib.Skill) -> SkillOut:
        out = _out(s, on_org=s.ref in uses)
        if s.ref not in {r.ref for r in running}:
            out.clashes = [_clash_out(c) for c in skill_overlap.clashes_with(s, running)]
        return out
    held_out = [HeldOut(skill=_out(a.skill, on_org=a.skill.ref in uses),
                        because=ClashOut(ref=b.ref, name=b.name, why=f"{b.name} is followed instead")) for a, b in held]
    return ProjectSkillsOut(offers=pending, in_use=in_use, catalogue=[shown(s) for s in cat],
                            categories=_categories(cat), gone=gone, held=held_out, max_in_use=sk.MAX_IN_USE)


@router.put("/api/projects/{project_id}/skills/{source}/{slug}", response_model=ChangeOut)
async def set_project_skill(project_id: uuid.UUID, source: str, slug: str, body: UseBody,
                            user: PlatformUser = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> ChangeOut:
    project = await get_project_with_auth(project_id, user, db)
    out_dir = _project_dir(project)
    await _adopt_quietly(out_dir, project.org_id, db)
    custom, uses = await _org_state(db, project.org_id)
    # A feature skill's guidance can be switched off (and back on) in the app that took the feature in.
    if source not in ("library", "org", "feature") or not _SLUG.match(slug):
        raise HTTPException(status_code=404, detail="Skill not found")
    skill = sk.catalogue(out_dir, custom).get(f"{source}:{slug}")
    if skill is None:
        # A choice left over from a skill that has since gone: let it be cleared.
        if not body.on and await asyncio.to_thread(sk.forget, out_dir, f"{source}:{slug}"):
            in_use, _ = await asyncio.to_thread(_active_out, out_dir, uses)
            return ChangeOut(changed=True, note="That skill is no longer offered; it has been cleared.", in_use=in_use)
        raise HTTPException(status_code=404, detail="Skill not found")
    try:
        if body.on:
            changed, note = await asyncio.to_thread(lambda: sk.turn_on(out_dir, skill, by=str(user.email or ""), via="app",
                                                                       replace=body.replace))
        else:
            changed, note = await asyncio.to_thread(sk.turn_off, out_dir, skill)
    except sk.SkillError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    in_use, _ = await asyncio.to_thread(_active_out, out_dir, uses)
    return ChangeOut(changed=changed, note=note, in_use=in_use)


# --------------------------------------------------------------------------- #
# Choosing a skill for apps from Settings, and the app's answer
# --------------------------------------------------------------------------- #

async def _org_projects(db: AsyncSession, org_id: uuid.UUID) -> list[Project]:
    return list((await db.execute(select(Project).where(Project.org_id == org_id).order_by(Project.name).limit(500))).scalars())


def _status_of(out_dir: Path, skill: lib.Skill) -> tuple[str, str]:
    if not out_dir.is_dir():
        return "off", ""
    for a in sk.effective(out_dir)[0]:
        if a.skill.ref == skill.ref:
            return "on", a.via
    return ("offered", "") if sk.is_offered(out_dir, skill.ref) else ("off", "")


@router.get("/api/orgs/{org_id}/skills/{source}/{slug}/apps", response_model=AppsOut)
async def skill_apps(org_id: uuid.UUID, source: str, slug: str, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> AppsOut:
    """Every app of the organisation, and whether this skill is on in it, offered to it, or neither."""
    await require_org_member(org_id, user, db)
    custom, uses = await _org_state(db, org_id)
    skill = _skill_or_404(source, slug, custom)
    projects = await _org_projects(db, org_id)
    dirs = [(p, _project_dir(p)) for p in projects]
    on_for_org = skill.ref in uses

    def read() -> list[AppStatusOut]:
        rows = []
        for p, d in dirs:
            status, via = _status_of(d, skill) if d.is_dir() else ("off", "")
            if on_for_org and status == "off" and d.is_dir() and skill.ref not in sk.read_app(d)["off"]:
                status, via = "on", "organisation"
            rows.append(AppStatusOut(id=p.id, short_id=str(getattr(p, "short_id", "") or ""), name=p.name or "Untitled",
                                     status=status, via=via))  # type: ignore[arg-type]
        return rows
    return AppsOut(apps=await asyncio.to_thread(read), max_in_use=sk.MAX_IN_USE)


@router.post("/api/orgs/{org_id}/skills/{source}/{slug}/apply", response_model=ApplyOut)
async def apply_to_apps(org_id: uuid.UUID, source: str, slug: str, body: ApplyBody,
                        user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> ApplyOut:
    """Use a skill in some apps, or all. "ask" leaves a question in each app — it asks its owner on
    opening, and Smith knows — "now" switches it on at once. Nothing already built is changed."""
    await require_org_member(org_id, user, db)
    custom, _uses = await _org_state(db, org_id)
    skill = _skill_or_404(source, slug, custom)
    projects = await _org_projects(db, org_id)
    if not body.all:
        wanted = set(body.project_ids)
        if not wanted:
            raise HTTPException(status_code=422, detail="Choose at least one app.")
        projects = [p for p in projects if p.id in wanted]
        if not projects:
            raise HTTPException(status_code=404, detail="None of those apps belong to this organisation.")
    who = str(user.email or "")

    def run() -> list[ApplyResult]:
        out = []
        for p in projects:
            d = _project_dir(p)
            name = p.name or "Untitled"
            try:
                if not d.is_dir():
                    out.append(ApplyResult(id=p.id, name=name, result="error", note="This app has nothing built yet."))
                    continue
                if body.mode == "now":
                    changed, note = sk.turn_on(d, skill, by=who, via="app")
                    out.append(ApplyResult(id=p.id, name=name, result="on" if changed else "already", note=note))
                elif sk.offer(d, skill, by=who, note=body.note):
                    out.append(ApplyResult(id=p.id, name=name, result="offered"))
                else:
                    out.append(ApplyResult(id=p.id, name=name, result="already", note="Already in use or already offered."))
            except sk.SkillClash as exc:
                out.append(ApplyResult(id=p.id, name=name, result="clash", note=str(exc)))
            except sk.SkillError as exc:
                out.append(ApplyResult(id=p.id, name=name, result="full", note=str(exc)))
            except OSError:
                logger.warning("[skills] apply failed for %s", d, exc_info=True)
                out.append(ApplyResult(id=p.id, name=name, result="error", note="Could not be saved for this app."))
        return out
    results = await asyncio.to_thread(run)
    return ApplyOut(results=results, offered=sum(r.result == "offered" for r in results),
                    switched_on=sum(r.result == "on" for r in results),
                    skipped=sum(r.result in ("already", "full", "clash", "error") for r in results))


@router.post("/api/projects/{project_id}/skills/{source}/{slug}/answer", response_model=ChangeOut)
async def answer_offer(project_id: uuid.UUID, source: str, slug: str, body: AnswerBody,
                       user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> ChangeOut:
    """The app's owner answers a skill picked for it in Settings: yes switches it on, no drops the offer."""
    project = await get_project_with_auth(project_id, user, db)
    out_dir = _project_dir(project)
    await _adopt_quietly(out_dir, project.org_id, db)
    custom, uses = await _org_state(db, project.org_id)
    skill = _skill_or_404(source, slug, custom)
    if not await asyncio.to_thread(sk.is_offered, out_dir, skill.ref):
        raise HTTPException(status_code=404, detail="That skill is not waiting for an answer in this app.")
    try:
        if body.accept:
            changed, note = await asyncio.to_thread(lambda: sk.turn_on(out_dir, skill, by=str(user.email or ""), via="app",
                                                                       replace=body.replace))
        else:
            await asyncio.to_thread(sk.clear_offer, out_dir, skill.ref)
            changed, note = True, f"{skill.name} was not added to this app."
    except sk.SkillError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    in_use, _ = await asyncio.to_thread(_active_out, out_dir, uses)
    return ChangeOut(changed=changed, note=note, in_use=in_use)
