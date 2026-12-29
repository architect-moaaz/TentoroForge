"""Who may open an app — one answer, for Forge and for the live app alike.

Every door asks here: opening an app in Forge (`project_service.
get_project_with_auth`), the lists of apps, Data Studio's rows, and a sign-in
to the published app (`routers/app_access`). In order:

1. The organisation's owners and admins, and whoever created the app: always.
2. A person marked inactive in People: never.
3. A person an admin blocked: no. A person an admin approved: yes.
4. How the app is decided (`app_access_settings.mode`):
   - everyone: the whole organisation.
   - restricted: the departments, groups, roles and people an admin chose.
   - auto (no setting, nothing chosen): the departments the app's name and
     purpose point to (`services.app_genre`). An app that points to none, or
     an organisation that has not set up departments, stays open; an app that
     is plainly HR's in an organisation with departments but no HR stays
     closed until an admin says.

A department includes the ones under it: someone in Recruitment, under HR, is
in HR. People are matched by email, which is how People, Forge and the live
app each know a person.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.app_access import AppAccessRequest, AppAccessSetting
from models.auth import PlatformUser
from models.org import (Department, InviteStatus, OrgGroupMember, OrgMember, OrgMemberRole, OrgPerson, OrgPersonRole)
from models.project import Project
from models.rules import AppAccessPolicy
from services import app_genre

ADMIN_ROLES = (OrgMemberRole.owner, OrgMemberRole.admin)
REFUSED = "APP_ACCESS_REQUIRED"
ASK_AGAIN_AFTER = timedelta(hours=1)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    #: admin | creator | inactive | blocked | approved | everyone | chosen |
    #: department | outsider | not_chosen | other_department | no_department
    reason: str
    #: The person's own request, when they have one: pending | approved | rejected | revoked
    request: str | None = None


@dataclass
class Policy:
    """How one app is decided, worked out."""
    mode: str                                   # auto | everyone | restricted
    open_to_all: bool
    department_ids: set[uuid.UUID] = field(default_factory=set)
    group_ids: set[uuid.UUID] = field(default_factory=set)
    role_ids: set[uuid.UUID] = field(default_factory=set)
    person_ids: set[uuid.UUID] = field(default_factory=set)
    blocked: set[tuple[str, uuid.UUID]] = field(default_factory=set)
    allow_outsiders: bool = False
    genre: app_genre.Genre = app_genre.Genre()


def norm(email: str | None) -> str:
    return str(email or "").strip().lower()


class OrgRules:
    """An organisation's departments and every app's settings, read once."""

    def __init__(self, departments: list[Department], settings: dict, policies: dict[uuid.UUID, list[AppAccessPolicy]]):
        self.departments = departments
        self._settings = settings
        self._policies = policies
        self._children: dict[uuid.UUID, list[uuid.UUID]] = {}
        for d in departments:
            if d.parent_id:
                self._children.setdefault(d.parent_id, []).append(d.id)

    @classmethod
    async def load(cls, db: AsyncSession, org_id: uuid.UUID, project_ids: Iterable[uuid.UUID]) -> "OrgRules":
        ids = list(project_ids)
        depts = list((await db.execute(select(Department).where(Department.org_id == org_id))).scalars())
        settings = {s.project_id: s for s in (await db.execute(
            select(AppAccessSetting).where(AppAccessSetting.project_id.in_(ids)))).scalars()} if ids else {}
        policies: dict[uuid.UUID, list[AppAccessPolicy]] = {}
        if ids:
            for p in (await db.execute(select(AppAccessPolicy).where(AppAccessPolicy.project_id.in_(ids)))).scalars():
                policies.setdefault(p.project_id, []).append(p)
        return cls(depts, settings, policies)

    def under(self, ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
        """These departments and every one below them."""
        out: set[uuid.UUID] = set()
        todo = list(ids)
        while todo:
            d = todo.pop()
            if d not in out:
                out.add(d)
                todo += self._children.get(d, [])
        return out

    def policy(self, project: Any) -> Policy:
        setting = self._settings.get(project.id)
        rows = self._policies.get(project.id, [])
        chosen = [r for r in rows if r.access_level != "none"]
        blocked = {(r.target_type, r.target_id) for r in rows if r.access_level == "none"}
        # Someone chose departments before apps had a mode: what they chose holds.
        mode = setting.mode if setting else ("restricted" if chosen else "auto")
        ids = {k: {r.target_id for r in chosen if r.target_type == k} for k in ("department", "group", "role", "person")}
        outsiders = bool(setting and setting.allow_outsiders)
        genre = app_genre.of_project(project)
        if mode == "everyone":
            return Policy(mode, True, person_ids=ids["person"], blocked=blocked, allow_outsiders=True, genre=genre)
        if mode == "restricted":
            return Policy(mode, False, self.under(ids["department"]), ids["group"], ids["role"], ids["person"],
                          blocked, outsiders, genre)
        theirs = {d.id for d in app_genre.departments_for(genre, str(project.name or ""), self.departments)}
        is_open = not self.departments or (not theirs and (genre.public or not genre.kinds))
        return Policy(mode, is_open, set() if is_open else self.under(theirs), person_ids=ids["person"], blocked=blocked,
                      allow_outsiders=outsiders or is_open, genre=genre)


@dataclass
class Person:
    """Someone at an app's door, as the organisation knows them."""
    email: str
    user_id: uuid.UUID | None = None
    role: OrgMemberRole | None = None           # their membership in Forge
    people_id: uuid.UUID | None = None          # their entry in People
    active: bool = True
    department_id: uuid.UUID | None = None
    group_ids: set[uuid.UUID] = field(default_factory=set)
    role_ids: set[uuid.UUID] = field(default_factory=set)
    requests: dict[uuid.UUID, AppAccessRequest] = field(default_factory=dict)

    @property
    def is_admin(self) -> bool:
        return self.role in ADMIN_ROLES

    @property
    def known(self) -> bool:
        return self.role is not None or self.people_id is not None

    def targets(self, rules: OrgRules) -> set[tuple[str, uuid.UUID]]:
        """What a rule can name that takes this person in."""
        out = {("group", g) for g in self.group_ids} | {("role", r) for r in self.role_ids}
        if self.people_id:
            out.add(("person", self.people_id))
        parents = {d.id: d.parent_id for d in rules.departments}
        d, seen = self.department_id, set()
        while d and d not in seen:
            seen.add(d)
            out.add(("department", d))
            d = parents.get(d)
        return out


async def person(db: AsyncSession, org_id: uuid.UUID, *, user: Any = None, member: OrgMember | None = None,
                 email: str | None = None) -> Person:
    """The person behind a Forge login, or behind an address alone."""
    who = Person(email=norm(email or getattr(user, "email", "")))
    if user is None and who.email:
        user = (await db.execute(select(PlatformUser).where(func.lower(PlatformUser.email) == who.email).limit(1))).scalar_one_or_none()
        if user is not None and getattr(user, "disabled_at", None) is not None:
            user = None
    if user is not None:
        who.user_id = user.id
        if member is None:
            member = (await db.execute(select(OrgMember).where(
                OrgMember.org_id == org_id, OrgMember.user_id == user.id,
                OrgMember.invite_status == InviteStatus.accepted))).scalars().first()
        who.role = member.role if member else None
    if who.is_admin or not who.email:
        return who
    entry = (await db.execute(select(OrgPerson).where(
        OrgPerson.org_id == org_id, func.lower(OrgPerson.email) == who.email)
        .order_by(OrgPerson.is_active.desc()).limit(1))).scalar_one_or_none()
    if entry is not None:
        who.people_id, who.active, who.department_id = entry.id, bool(entry.is_active), entry.department_id
        who.group_ids = set((await db.execute(select(OrgGroupMember.group_id).where(OrgGroupMember.person_id == entry.id))).scalars())
        who.role_ids = set((await db.execute(select(OrgPersonRole.role_id).where(OrgPersonRole.person_id == entry.id))).scalars())
    who.requests = {r.project_id: r for r in (await db.execute(select(AppAccessRequest).where(
        AppAccessRequest.org_id == org_id, AppAccessRequest.email == who.email))).scalars()}
    return who


def decide(rules: OrgRules, who: Person, project: Any) -> Decision:
    if who.is_admin:
        return Decision(True, "admin")
    asked = who.requests.get(project.id)
    state = asked.status if asked else None
    if not who.active:
        return Decision(False, "inactive", state)
    if who.role is not None and who.user_id is not None and getattr(project, "owner_id", None) == who.user_id:
        return Decision(True, "creator", state)
    policy, mine = rules.policy(project), who.targets(rules)
    if who.people_id and ("person", who.people_id) in policy.blocked:
        return Decision(False, "blocked", state)
    if state == "approved":
        return Decision(True, "approved", state)
    if policy.blocked & mine:
        return Decision(False, "blocked", state)
    if not who.known:
        return Decision(policy.open_to_all or policy.allow_outsiders, "outsider", state)
    if policy.open_to_all:
        return Decision(True, "everyone", state)
    if who.people_id in policy.person_ids or policy.group_ids & who.group_ids or policy.role_ids & who.role_ids:
        return Decision(True, "chosen", state)
    if who.department_id in policy.department_ids:
        return Decision(True, "department", state)
    if policy.mode == "restricted":
        return Decision(False, "not_chosen", state)
    return Decision(False, "other_department" if policy.department_ids else "no_department", state)


# ── The doors ──────────────────────────────────────────────────────────────

def handle(project_id: uuid.UUID) -> uuid.UUID:
    """What a person who cannot open an app is given in place of its id. The
    app's preview address is its id, so a list that handed out the ids of
    closed apps would hand out their previews; this names the app for one
    thing only, asking to be let in."""
    from config import SECRET_KEY

    return uuid.UUID(bytes=hmac.new(SECRET_KEY.encode(), f"app-door:{project_id}".encode(), hashlib.sha256).digest()[:16], version=4)


def said(name: str, d: Decision) -> str:
    if d.request == "pending":
        return f"Your request to open {name} is waiting for an admin."
    if d.reason == "inactive":
        return "Your entry in this organisation is inactive. Ask an admin."
    return f"{name} is for another department. You can ask an admin to let you in."


async def require(db: AsyncSession, project: Project, user: Any, member: OrgMember) -> None:
    """403, with what the page needs to offer "Request access", unless this
    member may open the app."""
    if member.role in ADMIN_ROLES:
        return
    who = await person(db, project.org_id, user=user, member=member)
    d = decide(await OrgRules.load(db, project.org_id, [project.id]), who, project)
    if d.allowed:
        return
    raise HTTPException(status_code=403, detail={
        "code": REFUSED, "message": said(project.name, d), "app": str(handle(project.id)), "name": project.name,
        "reason": d.reason, "request": d.request})


async def decisions(db: AsyncSession, org_id: uuid.UUID, user: Any, member: OrgMember | None,
                    projects: list[Project]) -> dict[uuid.UUID, Decision]:
    """Each of these apps, for this member."""
    who = await person(db, org_id, user=user, member=member)
    if who.is_admin:
        return {p.id: Decision(True, "admin") for p in projects}
    rules = await OrgRules.load(db, org_id, [p.id for p in projects])
    # Reading each app's design is disk work: off the event loop, and kept.
    await asyncio.to_thread(lambda: [app_genre.of_project(p) for p in projects])
    return {p.id: decide(rules, who, p) for p in projects}


async def opens(db: AsyncSession, org_id: uuid.UUID, user: Any, member: OrgMember | None, projects: list[Project]) -> list[Project]:
    """Only the apps this member may open."""
    got = await decisions(db, org_id, user, member, projects)
    return [p for p in projects if got[p.id].allowed]


async def by_handle(db: AsyncSession, org_id: uuid.UUID, ref: uuid.UUID) -> Project | None:
    """The app of this organisation a handle (or an id) names."""
    from models.project import ProjectStatus

    ids = (await db.execute(select(Project.id).where(Project.org_id == org_id, Project.status != ProjectStatus.archived))).scalars().all()
    found = next((i for i in ids if i == ref or handle(i) == ref), None)
    return await db.get(Project, found) if found else None


async def keep_closed(db: AsyncSession, project: Project, before: Policy, user: Any) -> None:
    """After a rename: an app its old name closed stays with the departments
    that had it, now as an admin's choice would be kept. An admin may still
    change it in App access; a member's rename cannot."""
    if before.mode != "auto" or before.open_to_all:
        return
    after = (await OrgRules.load(db, project.org_id, [project.id])).policy(project)
    if not after.open_to_all and after.department_ids <= before.department_ids:
        return
    db.add(AppAccessSetting(project_id=project.id, mode="restricted", allow_outsiders=before.allow_outsiders, updated_by=user.id))
    have = set((await db.execute(select(AppAccessPolicy.target_id).where(
        AppAccessPolicy.project_id == project.id, AppAccessPolicy.target_type == "department"))).scalars())
    for d in before.department_ids - have:
        db.add(AppAccessPolicy(project_id=project.id, target_type="department", target_id=d, access_level="user"))


# ── The live app's sign-in ─────────────────────────────────────────────────

@dataclass(frozen=True)
class SignIn:
    allowed: bool
    #: ok | prove_email | ask | pending | rejected | inactive
    state: str
    #: The app is for some, not all: a sign-in that could not be checked is refused.
    restricted: bool


async def sign_in(db: AsyncSession, project: Project, email: str, *, proved: bool) -> SignIn:
    """Whether this address may sign in to the live app. `proved`: the app
    knows the person holds the address. Without it a stranger could sign up as
    somebody in HR and be let in as them, so the app is told to prove it."""
    who = await person(db, project.org_id, email=email)
    rules = await OrgRules.load(db, project.org_id, [project.id])
    policy, d = rules.policy(project), decide(rules, who, project)
    restricted = not policy.open_to_all
    if d.allowed:
        asked = who.requests.get(project.id)
        # An admin who approved a request made in the app saw whether its address was proved.
        settled = d.reason == "approved" and asked is not None and asked.source == "app"
        if restricted and not proved and not settled and d.reason != "outsider":
            return SignIn(False, "prove_email", True)
        return SignIn(True, "ok", restricted)
    if d.reason == "inactive":
        return SignIn(False, "inactive", restricted)
    return SignIn(False, d.request if d.request in ("pending", "rejected") else "ask", restricted)


# ── Asking, and answering ──────────────────────────────────────────────────

def now() -> datetime:
    return datetime.now(timezone.utc)


async def admins_of(db: AsyncSession, org_id: uuid.UUID) -> list[uuid.UUID]:
    return [u for u in (await db.execute(select(OrgMember.user_id).where(
        OrgMember.org_id == org_id, OrgMember.role.in_(ADMIN_ROLES),
        OrgMember.invite_status == InviteStatus.accepted))).scalars() if u]


async def ask(db: AsyncSession, project: Project, *, email: str, name: str | None, user_id: uuid.UUID | None,
              source: str, proved: bool, note: str | None) -> tuple[AppAccessRequest, bool]:
    """The person's request, open. True when it is newly asked (the admins are
    told then, and not again for every click). Commits."""
    from sqlalchemy.exc import IntegrityError

    from services.audit_service import audit_log
    from services.notification_service import NotificationService

    email = norm(email)
    note = (note or "").strip()[:500] or None

    async def _row() -> AppAccessRequest | None:
        return (await db.execute(select(AppAccessRequest).where(
            AppAccessRequest.project_id == project.id, AppAccessRequest.email == email).with_for_update())).scalar_one_or_none()

    org_id, project_id, app_name = project.org_id, project.id, project.name
    row = await _row()
    # TURNED DOWN AN HOUR AGO IS STILL TURNED DOWN: asking again at once would
    # ring every admin's bell for as long as somebody kept clicking.
    if row is not None and row.status == "rejected" and row.decided_at is not None:
        at = row.decided_at if row.decided_at.tzinfo else row.decided_at.replace(tzinfo=timezone.utc)
        if now() - at < ASK_AGAIN_AFTER:
            return row, False
    if row is not None and row.status in ("pending", "approved"):
        if row.status == "pending" and ((note and note != row.note) or (proved and not row.email_proved)):
            row.note = note or row.note
            row.email_proved = row.email_proved or proved
            await db.commit()
        return row, False
    if row is None:
        row = AppAccessRequest(org_id=org_id, project_id=project_id, email=email)
        db.add(row)
    row.status, row.source, row.email_proved, row.note = "pending", source, proved, note
    row.name, row.user_id, row.asked_at = (name or row.name or None), (user_id or row.user_id), now()
    row.decided_by = row.decided_at = row.decision_note = None
    try:
        await db.flush()
    except IntegrityError:                       # the same person's other click got there first
        await db.rollback()
        row = await _row()
        if row is None:
            raise
        return row, False
    notes = NotificationService(db)
    who = name or email
    for admin in await admins_of(db, org_id):
        await notes.create(admin, "app_access", f"{who} asks to open {app_name}", note or f"{email} asked for access.",
                           link=f"/org/{org_id}/app-access", metadata={"request_id": str(row.id)})
    await audit_log(db, user_id, "app_access.asked", "project", str(project_id),
                    changes={"email": email, "source": source}, org_id=org_id)
    await db.commit()
    return row, True


async def answer(db: AsyncSession, row: AppAccessRequest, project: Project, admin: Any, status: str, note: str | None = None) -> None:
    """approved | rejected | revoked, said to the person. Commits."""
    from services.audit_service import audit_log
    from services.notification_service import NotificationService

    row.status, row.decided_by, row.decided_at = status, admin.id, now()
    row.decision_note = (note or "").strip()[:500] or None
    if status == "approved":
        # An approval is the last word over an older block on the same person.
        entry = (await db.execute(select(OrgPerson.id).where(
            OrgPerson.org_id == row.org_id, func.lower(OrgPerson.email) == row.email))).scalars().all()
        for p in (await db.execute(select(AppAccessPolicy).where(
                AppAccessPolicy.project_id == project.id, AppAccessPolicy.target_type == "person",
                AppAccessPolicy.target_id.in_(entry), AppAccessPolicy.access_level == "none"))).scalars() if entry else []:
            await db.delete(p)
    user_id = row.user_id or (await db.execute(
        select(PlatformUser.id).where(func.lower(PlatformUser.email) == row.email))).scalars().first()
    if user_id:
        title = {"approved": f"You can open {project.name} now", "rejected": f"Your request for {project.name} was not approved",
                 "revoked": f"Your access to {project.name} was removed"}[status]
        await NotificationService(db).create(
            user_id, "app_access", title, row.decision_note or title,
            link=f"/org/{row.org_id}/projects/{project.id}" if status == "approved" else f"/org/{row.org_id}/projects")
    await audit_log(db, admin.id, f"app_access.{status}", "project", str(project.id),
                    changes={"email": row.email, "note": row.decision_note}, org_id=row.org_id)
    await db.commit()


async def publish_env(db: AsyncSession, project_id: uuid.UUID) -> dict[str, str]:
    """What a published app is told, so its sign-in asks here: `restricted` or
    `open` as of the publish, which it falls back on only while this platform
    cannot be reached. Nothing when a deployed app has no address to ask."""
    from services.app_reporting import public_url

    project = await db.get(Project, project_id) if public_url() else None
    if project is None:
        return {}
    rules = await OrgRules.load(db, project.org_id, [project.id])
    return {"FORGE_APP_ACCESS": "open" if rules.policy(project).open_to_all else "restricted"}


__all__ = ["REFUSED", "Decision", "OrgRules", "Person", "Policy", "SignIn", "answer", "ask", "by_handle", "decide",
           "decisions", "handle", "keep_closed", "norm", "opens", "person", "publish_env", "require", "said", "sign_in"]
