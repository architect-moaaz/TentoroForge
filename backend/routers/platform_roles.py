"""Platform roles — the organisation decides who may do what to its apps.

The catalogue and the built-in roles are fixed (`services.platform_permissions`);
an organisation adds its own roles with a chosen set of actions, optionally
limited to chosen apps, and gives them to its members. Every change of a role
and of who holds one is written to the audit trail.

The paths are `/platform-roles`, not `/roles`: `/api/orgs/{id}/roles` is the
roles of the people who use the organisation's apps, and every app-side
picker reads it.

Nobody grants what they do not hold: a role saved, or a role given, must not
carry an action the person saving or giving it lacks — else holding
"Manage roles" would be holding everything. Owners and the super admin hold
everything, so they are never stopped by it; and only an owner changes an
owner.
"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import SUPER_ADMIN, PlatformUser
from models.org import InviteStatus, OrgMember, OrgMemberRole, PlatformRole
from models.project import Project
from services import platform_permissions as P
from services.audit_service import audit_request

router = APIRouter(tags=["platform-roles"])

_BUILTIN_NAMES = {r.value for r in OrgMemberRole} | {P.BUILTIN_TEXT[r][0].lower() for r in OrgMemberRole}


class RoleIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    actions: list[str] = Field(default_factory=list)
    #: The apps the role is limited to; empty is every app.
    projects: list[uuid.UUID] = Field(default_factory=list)


class RolePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    actions: list[str] | None = None
    projects: list[uuid.UUID] | None = None


class MemberRoleIn(BaseModel):
    role: OrgMemberRole | None = None
    #: Sent as null to take the custom role away; left out to keep it.
    custom_role_id: uuid.UUID | None = None


def _role_out(role: PlatformRole, members: int = 0) -> dict[str, Any]:
    return {
        "id": str(role.id), "name": role.name, "description": role.description,
        "actions": [a for a in P.ACTION_IDS if a in P.role_actions(role)],
        "projects": P.role_projects(role), "builtin": False, "member_count": members,
        "created_at": role.created_at.isoformat() if role.created_at else None,
    }


async def _role(org_id: uuid.UUID, role_id: uuid.UUID, db: AsyncSession) -> PlatformRole:
    role = (await db.execute(select(PlatformRole).where(
        PlatformRole.id == role_id, PlatformRole.org_id == org_id))).scalar_one_or_none()
    if role is None:
        raise HTTPException(status_code=404, detail="Role not found")
    return role


async def _check_name(org_id: uuid.UUID, name: str, db: AsyncSession, *, other_than: uuid.UUID | None = None) -> str:
    clean = name.strip()
    if not clean:
        raise HTTPException(status_code=400, detail="A role needs a name.")
    if clean.lower() in _BUILTIN_NAMES:
        raise HTTPException(status_code=400, detail=f"\u201c{clean}\u201d is a built-in role; choose another name.")
    q = select(PlatformRole.id).where(PlatformRole.org_id == org_id, func.lower(PlatformRole.name) == clean.lower())
    if other_than is not None:
        q = q.where(PlatformRole.id != other_than)
    if (await db.execute(q)).first() is not None:
        raise HTTPException(status_code=409, detail=f"There is already a role called \u201c{clean}\u201d.")
    return clean


async def _check_projects(org_id: uuid.UUID, projects: list[uuid.UUID], db: AsyncSession) -> list[str]:
    if not projects:
        return []
    found = set((await db.execute(select(Project.id).where(
        Project.org_id == org_id, Project.id.in_(projects)))).scalars().all())
    missing = [str(p) for p in projects if p not in found]
    if missing:
        raise HTTPException(status_code=400, detail=f"Not an app of this organisation: {', '.join(missing)}.")
    return [str(p) for p in dict.fromkeys(projects)]


def _no_more_than_held(wanted: frozenset[str] | set[str], held: frozenset[str]) -> None:
    beyond = [a for a in P.ACTION_IDS if a in wanted and a not in held]
    if beyond:
        raise HTTPException(status_code=403, detail=(
            "You cannot give permissions you do not hold yourself: "
            + ", ".join(f"\u201c{P.label_of(a)}\u201d" for a in beyond) + "."))


async def _counts(org_id: uuid.UUID, db: AsyncSession) -> dict[uuid.UUID, int]:
    rows = (await db.execute(select(OrgMember.custom_role_id, func.count()).where(
        OrgMember.org_id == org_id, OrgMember.custom_role_id.is_not(None)).group_by(OrgMember.custom_role_id))).all()
    return {rid: n for rid, n in rows}


# --------------------------------------------------------------------------- #
# The roles
# --------------------------------------------------------------------------- #

@router.get("/api/orgs/{org_id}/platform-roles")
async def list_platform_roles(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                              db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """The catalogue, the built-in roles and the organisation's own — for any
    member, so everyone can read what a role means."""
    _m, _c, held = await P.permissions_of(user, org_id, db)
    roles = (await db.execute(select(PlatformRole).where(PlatformRole.org_id == org_id)
                              .order_by(PlatformRole.name))).scalars().all()
    counts = await _counts(org_id, db)
    return {
        "groups": list(P.GROUPS),
        "catalogue": P.catalogue(),
        "builtin": P.builtin_roles(),
        "custom": [_role_out(r, counts.get(r.id, 0)) for r in roles],
        "can_manage_roles": "org.roles" in held,
        "can_manage_members": "org.members" in held,
    }


@router.post("/api/orgs/{org_id}/platform-roles", status_code=201)
async def create_platform_role(org_id: uuid.UUID, body: RoleIn, request: Request,
                               user: PlatformUser = Depends(get_current_user),
                               db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await P.require_permission(user, org_id, "org.roles", db, request=request)
    held = await P.held_by(user, org_id, db)
    actions = P.clean_actions(body.actions)
    _no_more_than_held(set(actions), held)
    name = await _check_name(org_id, body.name, db)
    projects = await _check_projects(org_id, body.projects, db)
    role = PlatformRole(org_id=org_id, name=name, description=(body.description or "").strip() or None,
                        permissions={"actions": actions, "projects": projects}, created_by=user.id)
    db.add(role)
    await db.flush()
    await audit_request(request, db, "platform_role.create", "platform_role", str(role.id),
                        {"name": name, "actions": actions, "projects": projects}, org_id=org_id)
    await db.commit()
    await db.refresh(role)
    return _role_out(role)


@router.put("/api/orgs/{org_id}/platform-roles/{role_id}")
async def update_platform_role(org_id: uuid.UUID, role_id: uuid.UUID, body: RolePatch, request: Request,
                               user: PlatformUser = Depends(get_current_user),
                               db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await P.require_permission(user, org_id, "org.roles", db, request=request)
    held = await P.held_by(user, org_id, db)
    role = await _role(org_id, role_id, db)
    before = {"name": role.name, "actions": sorted(P.role_actions(role)), "projects": P.role_projects(role)}
    # Changing a role changes everyone who holds it: one that already carries
    # more than the editor holds is not theirs to change.
    _no_more_than_held(P.role_actions(role), held)
    perms = {"actions": list(before["actions"]), "projects": list(before["projects"])}
    if body.actions is not None:
        perms["actions"] = P.clean_actions(body.actions)
        _no_more_than_held(set(perms["actions"]), held)
    if body.projects is not None:
        perms["projects"] = await _check_projects(org_id, body.projects, db)
    if body.name is not None:
        role.name = await _check_name(org_id, body.name, db, other_than=role.id)
    if "description" in body.model_fields_set:
        role.description = (body.description or "").strip() or None
    role.permissions = perms
    after = {"name": role.name, "actions": sorted(perms["actions"]), "projects": perms["projects"]}
    await audit_request(request, db, "platform_role.update", "platform_role", str(role.id),
                        {"before": before, "after": after}, org_id=org_id)
    await db.commit()
    await db.refresh(role)
    return _role_out(role, (await _counts(org_id, db)).get(role.id, 0))


@router.delete("/api/orgs/{org_id}/platform-roles/{role_id}", status_code=204)
async def delete_platform_role(org_id: uuid.UUID, role_id: uuid.UUID, request: Request,
                               user: PlatformUser = Depends(get_current_user),
                               db: AsyncSession = Depends(get_db)) -> None:
    await P.require_permission(user, org_id, "org.roles", db, request=request)
    role = await _role(org_id, role_id, db)
    holders = (await db.execute(select(OrgMember).where(
        OrgMember.org_id == org_id, OrgMember.custom_role_id == role.id))).scalars().all()
    # The people who held it go back to their built-in role. Done here, not
    # left to the foreign key, so the trail can say who they were.
    for m in holders:
        m.custom_role_id = None
    await audit_request(request, db, "platform_role.delete", "platform_role", str(role.id),
                        {"name": role.name, "actions": sorted(P.role_actions(role)),
                         "members_back_to_builtin": [str(m.id) for m in holders]}, org_id=org_id)
    await db.delete(role)
    await db.commit()


# --------------------------------------------------------------------------- #
# Who holds which
# --------------------------------------------------------------------------- #

async def _owners(org_id: uuid.UUID, db: AsyncSession) -> int:
    return int((await db.execute(select(func.count()).select_from(OrgMember).where(
        OrgMember.org_id == org_id, OrgMember.role == OrgMemberRole.owner,
        OrgMember.invite_status == InviteStatus.accepted))).scalar_one())


@router.put("/api/orgs/{org_id}/members/{member_id}/role")
async def set_member_role(org_id: uuid.UUID, member_id: uuid.UUID, body: MemberRoleIn, request: Request,
                          user: PlatformUser = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Change a member's built-in role, their custom role, or both."""
    mine, _c, held = await P.permissions_of(user, org_id, db, request=request)
    if "org.members" not in held:
        raise HTTPException(status_code=403, detail=P.refusal("org.members"))
    target = (await db.execute(select(OrgMember).where(
        OrgMember.id == member_id, OrgMember.org_id == org_id,
        OrgMember.invite_status.in_([InviteStatus.accepted, InviteStatus.pending])))).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="Member not found")

    new_role = body.role or target.role
    new_custom_id = body.custom_role_id if "custom_role_id" in body.model_fields_set else target.custom_role_id
    new_custom = await _role(org_id, new_custom_id, db) if new_custom_id is not None else None
    if new_role == OrgMemberRole.owner and new_custom is not None:
        raise HTTPException(status_code=400, detail="An owner always holds every permission; a custom role is not given to an owner.")

    caller_is_owner = mine.role == OrgMemberRole.owner or getattr(user, "platform_role", None) == SUPER_ADMIN
    if target.role == OrgMemberRole.owner and not caller_is_owner:
        raise HTTPException(status_code=403, detail="Only an owner changes an owner's role.")
    current = P.actions_for(target.role, await P.custom_role_of(target, db))
    wanted = P.actions_for(new_role, new_custom)
    if not caller_is_owner:
        # Neither raise somebody above yourself nor change somebody who is.
        _no_more_than_held(current, held)
        _no_more_than_held(wanted, held)
    if (target.role == OrgMemberRole.owner and new_role != OrgMemberRole.owner
            and target.invite_status == InviteStatus.accepted and await _owners(org_id, db) <= 1):
        raise HTTPException(status_code=400, detail="An organisation keeps at least one owner. Make somebody else an owner first.")

    before = {"role": target.role.value, "custom_role_id": str(target.custom_role_id) if target.custom_role_id else None}
    target.role = new_role
    target.custom_role_id = new_custom.id if new_custom is not None else None
    after = {"role": new_role.value, "custom_role_id": str(new_custom.id) if new_custom is not None else None,
             "custom_role": new_custom.name if new_custom is not None else None}
    if before != {k: after[k] for k in before}:
        await audit_request(request, db, "member.role_change", "org_member", str(target.id),
                            {"before": before, "after": after,
                             "user_id": str(target.user_id) if target.user_id else None}, org_id=org_id)
    await db.commit()
    return {"id": str(target.id), "role": new_role.value, "custom_role_id": after["custom_role_id"],
            "actions": [a for a in P.ACTION_IDS if a in wanted]}


@router.get("/api/orgs/{org_id}/me/permissions")
async def my_permissions(org_id: uuid.UUID, project_id: uuid.UUID | None = Query(default=None),
                         user: PlatformUser = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """What the signed-in person may do in the organisation — about one app
    when `project_id` is given — so a page can hide or disable what would be
    refused. The routes still refuse; this only spares the person the try."""
    project = None
    if project_id is not None:
        project = (await db.execute(select(Project).where(
            Project.id == project_id, Project.org_id == org_id))).scalar_one_or_none()
        if project is None:
            # Membership first, so an outsider learns nothing about the app.
            await P.permissions_of(user, org_id, db)
            raise HTTPException(status_code=404, detail="Project not found")
    membership, custom, held = await P.permissions_of(user, org_id, db, project=project)
    return {
        "org_id": str(org_id),
        "project_id": str(project_id) if project_id else None,
        "role": membership.role.value,
        "custom_role": {"id": str(custom.id), "name": custom.name} if custom is not None else None,
        "super_admin": getattr(user, "platform_role", None) == SUPER_ADMIN,
        "actions": [a for a in P.ACTION_IDS if a in held],
        "can": {a: a in held for a in P.ACTION_IDS},
    }
