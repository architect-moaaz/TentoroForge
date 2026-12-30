"""Who may open each app of an organisation: the admins' rules, the requests to
be let in, and the published app's own question at its sign-in.

The rules are `services.app_access`; nothing here decides.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.app_access import AppAccessRequest, AppAccessSetting
from models.auth import PlatformUser
from models.org import Department, InviteStatus, OrgGroup, OrgMember, OrgMemberRole, OrgPerson, OrgRole
from models.project import Project, ProjectStatus
from models.rules import AppAccessPolicy
from schemas.app_access import (AnswerIn, AppRule, AppRules, AppRuleSet, AskIn, GrantIn, MyPlace, Named, RequestRow,
                                SignInAsk, SignInCheck)
from services import app_access as aa
from services.app_reporting import public_url
from services.org_access import require_org_member
from services.project_access import app_report

router = APIRouter(tags=["app-access"])


async def _admin(org_id: uuid.UUID, user: PlatformUser, db: AsyncSession) -> None:
    await require_org_member(org_id, user, db, min_role=OrgMemberRole.admin)


async def _waiting(db: AsyncSession, org_id: uuid.UUID) -> int:
    return int((await db.execute(select(func.count(AppAccessRequest.id)).join(Project, Project.id == AppAccessRequest.project_id).where(
        AppAccessRequest.org_id == org_id, AppAccessRequest.status == "pending",
        Project.status != ProjectStatus.archived))).scalar() or 0)


@router.get("/api/orgs/{org_id}/my-place", response_model=MyPlace)
async def my_place(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    member = await require_org_member(org_id, user, db)
    is_admin = member.role in aa.ADMIN_ROLES
    return MyPlace(role=member.role.value, is_admin=is_admin, waiting=await _waiting(db, org_id) if is_admin else 0)


# ── The rules, for admins ──────────────────────────────────────────────────

async def _names(db: AsyncSession, table, org_id: uuid.UUID) -> dict[uuid.UUID, str]:
    return {i: n for i, n in (await db.execute(select(table.id, table.name).where(table.org_id == org_id))).all()}


async def _rows(db: AsyncSession, org_id: uuid.UUID, projects: list[Project]) -> list[AppRule]:
    ids = [p.id for p in projects]
    rules = await aa.OrgRules.load(db, org_id, ids)
    depts = {d.id: d.name for d in rules.departments}
    groups, roles = await _names(db, OrgGroup, org_id), await _names(db, OrgRole, org_id)
    people = {i: f"{f} {l}" for i, f, l in (await db.execute(
        select(OrgPerson.id, OrgPerson.first_name, OrgPerson.last_name).where(OrgPerson.org_id == org_id))).all()}
    let_in = dict((await db.execute(select(AppAccessRequest.project_id, func.count()).where(
        AppAccessRequest.org_id == org_id, AppAccessRequest.status == "approved").group_by(AppAccessRequest.project_id))).all())
    parent = {d.id: d.parent_id for d in rules.departments}

    def named(ids_, names):
        return sorted((Named(id=i, name=names[i]) for i in ids_ if i in names), key=lambda n: n.name.lower())

    out = []
    for p in projects:
        pol = rules.policy(p)
        # HR and not each team under it: a department whose parent is there already goes without saying.
        tops = {d for d in pol.department_ids if parent.get(d) not in pol.department_ids}
        out.append(AppRule(
            project_id=p.id, name=p.name, description=p.description, status=getattr(p.status, "value", str(p.status)),
            mode=pol.mode, open_to_all=pol.open_to_all, allow_outsiders=pol.allow_outsiders,
            departments=named(tops, depts), groups=named(pol.group_ids, groups), roles=named(pol.role_ids, roles),
            people=named(pol.person_ids, people), guess=pol.genre.label, because=list(pol.genre.because), for_public=pol.genre.public,
            no_match=pol.mode == "auto" and not pol.open_to_all and not pol.department_ids, let_in=int(let_in.get(p.id, 0))))
    return out


@router.get("/api/orgs/{org_id}/app-access/apps", response_model=AppRules)
async def app_rules(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await _admin(org_id, user, db)
    projects = list((await db.execute(select(Project).where(
        Project.org_id == org_id, Project.status != ProjectStatus.archived).order_by(func.lower(Project.name)))).scalars())
    return AppRules(apps=await _rows(db, org_id, projects), live_checks=bool(public_url()))


async def _app(db: AsyncSession, org_id: uuid.UUID, project_id: uuid.UUID) -> Project:
    p = await db.get(Project, project_id)
    if p is None or p.org_id != org_id or p.status == ProjectStatus.archived:
        raise HTTPException(status_code=404, detail="That app is not in this organisation.")
    return p


@router.put("/api/orgs/{org_id}/app-access/apps/{project_id}", response_model=AppRule)
async def set_app_rule(org_id: uuid.UUID, project_id: uuid.UUID, body: AppRuleSet,
                       user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from services.audit_service import audit_log

    await _admin(org_id, user, db)
    project = await _app(db, org_id, project_id)
    wanted: dict[str, set[uuid.UUID]] = {}
    for kind, table, ids in (("department", Department, body.department_ids), ("group", OrgGroup, body.group_ids),
                             ("role", OrgRole, body.role_ids)):
        wanted[kind] = set(ids)
        if set(ids) - set(await _names(db, table, org_id)):
            raise HTTPException(status_code=404, detail=f"A {kind} you chose is not in this organisation any more. Refresh and choose again.")
    setting = await db.get(AppAccessSetting, project_id)
    if setting is None:
        setting = AppAccessSetting(project_id=project_id)
        db.add(setting)
    setting.mode, setting.allow_outsiders, setting.updated_by = body.mode, body.allow_outsiders, user.id
    # What was chosen is the whole list; blocks and people let in one by one stay.
    if body.mode == "restricted":
        await db.execute(delete(AppAccessPolicy).where(
            AppAccessPolicy.project_id == project_id, AppAccessPolicy.target_type.in_(tuple(wanted)),
            AppAccessPolicy.access_level != "none"))
        # A department blocked before and chosen now is chosen.
        for kind, ids in wanted.items():
            if ids:
                await db.execute(delete(AppAccessPolicy).where(
                    AppAccessPolicy.project_id == project_id, AppAccessPolicy.target_type == kind, AppAccessPolicy.target_id.in_(ids)))
            for i in ids:
                db.add(AppAccessPolicy(project_id=project_id, target_type=kind, target_id=i, access_level="user"))
    await audit_log(db, user.id, "app_access.rule", "project", str(project_id), org_id=org_id, changes={
        "mode": body.mode, "allow_outsiders": body.allow_outsiders, **{k: sorted(map(str, v)) for k, v in wanted.items()}})
    await db.commit()
    return (await _rows(db, org_id, [project]))[0]


# ── Asking, and answering ──────────────────────────────────────────────────

async def _out(db: AsyncSession, org_id: uuid.UUID, rows: list[tuple[AppAccessRequest, Project]], *, ids: bool) -> list[RequestRow]:
    emails = {r.email for r, _ in rows}
    entries = {aa.norm(p.email): (p, d) for p, d in (await db.execute(
        select(OrgPerson, Department.name).outerjoin(Department, Department.id == OrgPerson.department_id)
        .where(OrgPerson.org_id == org_id, func.lower(OrgPerson.email).in_(emails)))).all()} if emails else {}
    members = {aa.norm(e) for e in (await db.execute(
        select(PlatformUser.email).join(OrgMember, OrgMember.user_id == PlatformUser.id).where(
            OrgMember.org_id == org_id, OrgMember.invite_status == InviteStatus.accepted,
            func.lower(PlatformUser.email).in_(emails)))).scalars()} if emails else set()
    deciders = {r.decided_by for r, _ in rows if r.decided_by}
    by = {i: n or e for i, n, e in (await db.execute(
        select(PlatformUser.id, PlatformUser.name, PlatformUser.email).where(PlatformUser.id.in_(deciders)))).all()} if deciders else {}
    out = []
    for r, p in rows:
        entry, dept = entries.get(r.email, (None, None))
        out.append(RequestRow(
            id=r.id, app_name=p.name, project_id=p.id if ids or r.status == "approved" else None, email=r.email,
            name=f"{entry.first_name} {entry.last_name}" if entry else r.name, department=dept, title=entry.title if entry else None,
            known=entry is not None or r.email in members, source=r.source, email_proved=r.email_proved, note=r.note, status=r.status,
            asked_at=r.asked_at, decided_at=r.decided_at, decided_by=by.get(r.decided_by), decision_note=r.decision_note))
    return out


def _requests(org_id: uuid.UUID):
    return select(AppAccessRequest, Project).join(Project, Project.id == AppAccessRequest.project_id).where(
        AppAccessRequest.org_id == org_id, Project.status != ProjectStatus.archived)


@router.get("/api/orgs/{org_id}/app-access/requests", response_model=list[RequestRow])
async def requests(org_id: uuid.UUID, status: str | None = Query(None, pattern="^(pending|approved|rejected|revoked)$"),
                   limit: int = Query(200, ge=1, le=500), offset: int = Query(0, ge=0),
                   user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await _admin(org_id, user, db)
    q = _requests(org_id)
    if status:
        q = q.where(AppAccessRequest.status == status)
    rows = (await db.execute(q.order_by(AppAccessRequest.asked_at.desc(), AppAccessRequest.id).offset(offset).limit(limit))).all()
    return await _out(db, org_id, [(r, p) for r, p in rows], ids=True)


@router.get("/api/orgs/{org_id}/app-access/requests/mine", response_model=list[RequestRow])
async def my_requests(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await require_org_member(org_id, user, db)
    rows = (await db.execute(_requests(org_id).where(AppAccessRequest.email == aa.norm(user.email))
                             .order_by(AppAccessRequest.asked_at.desc()))).all()
    return await _out(db, org_id, [(r, p) for r, p in rows], ids=False)


@router.post("/api/orgs/{org_id}/app-access/requests", response_model=RequestRow, status_code=201)
async def ask(org_id: uuid.UUID, body: AskIn, user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    member = await require_org_member(org_id, user, db)
    project = await aa.by_handle(db, org_id, body.app)
    if project is None:
        raise HTTPException(status_code=404, detail="That app is not in this organisation.")
    door = (await aa.decisions(db, org_id, user, member, [project]))[project.id]
    if door.allowed:
        raise HTTPException(status_code=409, detail=f"You can already open {project.name}.")
    if door.reason == "inactive":
        raise HTTPException(status_code=403, detail=aa.said(project.name, door))
    row, asked = await aa.ask(db, project, email=user.email, name=user.name, user_id=user.id, source="forge", proved=True, note=body.note)
    if not asked and row.status == "rejected":
        raise HTTPException(status_code=429, detail="An admin has just turned this down. You can ask again in an hour.")
    await db.refresh(project)
    return (await _out(db, org_id, [(row, project)], ids=False))[0]


async def _request(db: AsyncSession, org_id: uuid.UUID, request_id: uuid.UUID) -> tuple[AppAccessRequest, Project]:
    row = (await db.execute(select(AppAccessRequest).where(
        AppAccessRequest.id == request_id, AppAccessRequest.org_id == org_id).with_for_update())).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="That request is not here any more.")
    return row, await _app(db, org_id, row.project_id)


async def _answer(org_id: uuid.UUID, request_id: uuid.UUID, body: AnswerIn, user: PlatformUser, db: AsyncSession,
                  status: str, from_: tuple[str, ...]) -> RequestRow:
    await _admin(org_id, user, db)
    row, project = await _request(db, org_id, request_id)
    if row.status not in from_:
        # Two admins answering at once: the second is told what the first said.
        raise HTTPException(status_code=409, detail=f"This was already {row.status}. Refresh to see it as it is now.")
    await aa.answer(db, row, project, user, status, body.note)
    await db.refresh(row)
    await db.refresh(project)
    return (await _out(db, org_id, [(row, project)], ids=True))[0]


@router.post("/api/orgs/{org_id}/app-access/requests/{request_id}/approve", response_model=RequestRow)
async def approve(org_id: uuid.UUID, request_id: uuid.UUID, body: AnswerIn, user: PlatformUser = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)):
    return await _answer(org_id, request_id, body, user, db, "approved", ("pending", "rejected", "revoked"))


@router.post("/api/orgs/{org_id}/app-access/requests/{request_id}/reject", response_model=RequestRow)
async def reject(org_id: uuid.UUID, request_id: uuid.UUID, body: AnswerIn, user: PlatformUser = Depends(get_current_user),
                 db: AsyncSession = Depends(get_db)):
    return await _answer(org_id, request_id, body, user, db, "rejected", ("pending",))


@router.post("/api/orgs/{org_id}/app-access/requests/{request_id}/revoke", response_model=RequestRow)
async def revoke(org_id: uuid.UUID, request_id: uuid.UUID, body: AnswerIn, user: PlatformUser = Depends(get_current_user),
                 db: AsyncSession = Depends(get_db)):
    """Take back an approval. The person keeps whatever their department opens."""
    return await _answer(org_id, request_id, body, user, db, "revoked", ("approved",))


@router.post("/api/orgs/{org_id}/app-access/grants", response_model=RequestRow, status_code=201)
async def let_in(org_id: uuid.UUID, body: GrantIn, user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """An admin lets somebody into one app without being asked."""
    await _admin(org_id, user, db)
    project = await _app(db, org_id, body.project_id)
    email = aa.norm(body.email)
    row = (await db.execute(select(AppAccessRequest).where(
        AppAccessRequest.project_id == project.id, AppAccessRequest.email == email).with_for_update())).scalar_one_or_none()
    if row is not None and row.status == "approved":
        raise HTTPException(status_code=409, detail=f"{email} can already open {project.name}.")
    if row is None:
        row = AppAccessRequest(org_id=org_id, project_id=project.id, email=email, asked_at=aa.now())
        db.add(row)
    row.source = "admin"
    await aa.answer(db, row, project, user, "approved")
    await db.refresh(row)
    await db.refresh(project)
    return (await _out(db, org_id, [(row, project)], ids=True))[0]


# ── The published app, at its sign-in. It carries the key only it was given. ─

@router.post("/api/projects/{project_id}/app-access/check")
async def check_sign_in(body: SignInCheck, project: Project = Depends(app_report), db: AsyncSession = Depends(get_db)) -> dict:
    got = await aa.sign_in(db, project, body.email, proved=body.proved)
    return {"allowed": got.allowed, "state": got.state, "restricted": got.restricted}


@router.post("/api/projects/{project_id}/app-access/requests", status_code=202)
async def ask_from_app(body: SignInAsk, project: Project = Depends(app_report), db: AsyncSession = Depends(get_db)) -> dict:
    got = await aa.sign_in(db, project, body.email, proved=body.proved)
    if got.allowed or got.state == "inactive":
        return {"state": got.state}
    # Already let in, from Forge: what is missing is proof of the address, which
    # asking again would not give (and must not undo the approval).
    asked = (await db.execute(select(AppAccessRequest).where(
        AppAccessRequest.project_id == project.id, AppAccessRequest.email == aa.norm(body.email)))).scalar_one_or_none()
    if got.state == "prove_email" and asked is not None and asked.status == "approved":
        return {"state": "prove_email"}
    row, _ = await aa.ask(db, project, email=body.email, name=body.name.strip() or None, user_id=None, source="app",
                          proved=body.proved, note=body.note)
    return {"state": row.status}
