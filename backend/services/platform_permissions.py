"""Who in an organisation may do what to its apps — the platform's own roles.

Not the roles of a generated app's people (`OrgRole`, the Roles page in the
organisation's sidebar): those say who may do what INSIDE an app. These say
who may build, publish, delete or configure the apps themselves in Forge.

One fixed catalogue of actions, and three built-in roles mapped onto it. The
built-in roles are exactly what each membership could do before roles
existed, so nobody loses anything until their organisation defines a custom
role and gives it to them:

* owner  — every action, always. A custom role is never given to an owner:
  an organisation must not be able to lock its owners out of it.
* admin  — every action too. Billing is not held back from admins, because
  admins read Usage & Cost today; an organisation that wants an admin
  without it defines a custom role.
* member — the app work every member could always do (build, edit, publish
  to Test AND Production, delete, export, Data Studio), and none of the
  organisation's settings, which were always admin-only. Publishing to
  Production and deleting stay with members because they had them: an
  organisation that wants them held back gives its builders a custom role.

A custom role REPLACES the built-in set of the membership it is given to;
it may also be limited to chosen apps (`projects`), in which case its app
actions hold on those apps only.

`require_permission` is the one door: every route that does one of these
actions asks it. The super admin is never refused by it.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any, Iterable

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.auth import SUPER_ADMIN, PlatformUser
from models.org import OrgMember, OrgMemberRole, PlatformRole

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Action:
    id: str
    label: str
    group: str
    #: What the action covers, said once for the matrix editor.
    description: str

    def as_dict(self) -> dict[str, str]:
        return {"id": self.id, "label": self.label, "group": self.group, "description": self.description}


GROUPS: tuple[str, ...] = ("Apps", "Publishing", "Data", "Organisation")

ACTIONS: tuple[Action, ...] = (
    Action("app.view", "See apps", "Apps", "Open the organisation's apps and read them."),
    Action("app.create", "Create apps", "Apps", "Start a new app, or copy one."),
    Action("app.edit", "Change apps", "Apps", "Talk to Smith about an app and change it in the editors."),
    Action("app.build", "Build apps", "Apps", "Run a build or a rebuild, and stop one."),
    Action("app.settings", "App settings", "Apps", "Change an app's settings: sign-in, keys, languages and the rest."),
    Action("app.export", "Export code", "Apps", "Download or export an app's code."),
    Action("app.delete", "Delete apps", "Apps", "Remove an app with its data and its databases."),
    Action("app.publish_test", "Publish to Test", "Publishing", "Publish an app to its Test side."),
    Action("app.publish_production", "Publish to Production", "Publishing",
           "Publish or promote an app to its live side, or roll the live side back."),
    Action("data.studio", "Data Studio", "Data", "Use Data Studio over the organisation's apps."),
    Action("org.members", "Manage members", "Organisation", "Invite and remove people, and change their roles."),
    Action("org.roles", "Manage roles", "Organisation", "Create, change and delete the organisation's custom roles."),
    Action("org.integrations", "Integrations", "Organisation",
           "The organisation's integrations, connections and payment gateways."),
    Action("org.billing", "Usage and billing", "Organisation", "Read the organisation's usage, spend and credit."),
    Action("org.skills", "Skills", "Organisation", "Switch skills on for every app, and change the organisation's skills."),
)

ACTION_IDS: tuple[str, ...] = tuple(a.id for a in ACTIONS)
_BY_ID = {a.id: a for a in ACTIONS}
ALL: frozenset[str] = frozenset(ACTION_IDS)

#: Actions that concern one app, and so are what a role limited to chosen
#: apps holds on those apps only.
APP_ACTIONS: frozenset[str] = frozenset(a for a in ACTION_IDS if a.startswith("app."))

#: What each membership could do before roles existed (see the module's
#: docstring for why admin keeps billing and member keeps Production).
BUILTIN: dict[OrgMemberRole, frozenset[str]] = {
    OrgMemberRole.owner: ALL,
    OrgMemberRole.admin: ALL,
    OrgMemberRole.member: frozenset({
        "app.view", "app.create", "app.edit", "app.build", "app.export", "app.delete",
        "app.publish_test", "app.publish_production", "data.studio",
    }),
}

BUILTIN_TEXT: dict[OrgMemberRole, tuple[str, str]] = {
    OrgMemberRole.owner: ("Owner", "Everything, always. Only an owner changes another owner."),
    OrgMemberRole.admin: ("Admin", "Everything, including the organisation's settings and its people."),
    OrgMemberRole.member: ("Member", "Builds, changes and publishes the organisation's apps; none of its settings."),
}

#: Refusals worth a line in the audit trail even though nothing happened:
#: somebody tried to put an app live or remove it and was not allowed to.
AUDITED_REFUSALS: frozenset[str] = frozenset({"app.publish_production", "app.delete"})


def label_of(action: str) -> str:
    return _BY_ID[action].label


def catalogue() -> list[dict[str, str]]:
    return [a.as_dict() for a in ACTIONS]


def builtin_roles() -> list[dict[str, Any]]:
    out = []
    for role in (OrgMemberRole.owner, OrgMemberRole.admin, OrgMemberRole.member):
        name, description = BUILTIN_TEXT[role]
        out.append({"id": role.value, "name": name, "description": description,
                    "actions": [a for a in ACTION_IDS if a in BUILTIN[role]], "builtin": True})
    return out


def clean_actions(actions: Iterable[str] | None) -> list[str]:
    """The actions a role is saved with, in catalogue order. An id the
    catalogue does not know is refused rather than dropped: a matrix that
    silently lost a box would save something other than what was ticked."""
    given = list(actions or [])
    unknown = sorted({a for a in given if a not in _BY_ID})
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown permission: {', '.join(unknown)}.")
    chosen = set(given)
    return [a for a in ACTION_IDS if a in chosen]


def role_actions(role: PlatformRole | None) -> frozenset[str]:
    perms = (role.permissions or {}) if role is not None else {}
    return frozenset(a for a in (perms.get("actions") or []) if a in _BY_ID)


def role_projects(role: PlatformRole | None) -> list[str]:
    """The apps a role is limited to; empty when it holds on every app."""
    perms = (role.permissions or {}) if role is not None else {}
    return [str(p) for p in (perms.get("projects") or [])]


def actions_for(
    role: OrgMemberRole,
    custom: PlatformRole | None = None,
    *,
    project_id: uuid.UUID | str | None = None,
    super_admin: bool = False,
) -> frozenset[str]:
    """What a membership may do: everything for the super admin and an owner;
    a custom role's set when it holds one; its built-in role's otherwise.
    Asked about one app, a role limited to other apps holds no app action."""
    if super_admin or role == OrgMemberRole.owner:
        return ALL
    if custom is None:
        return BUILTIN.get(role, frozenset())
    held = role_actions(custom)
    scope = role_projects(custom)
    if scope and project_id is not None and str(project_id) not in scope:
        held = held - APP_ACTIONS
    return held


def _is_super_admin(user: PlatformUser) -> bool:
    return getattr(user, "platform_role", None) == SUPER_ADMIN


async def custom_role_of(membership: OrgMember, db: AsyncSession) -> PlatformRole | None:
    rid = getattr(membership, "custom_role_id", None)
    if rid is None:
        return None
    role = await db.get(PlatformRole, rid)
    # A role from another organisation is never honoured, whatever the row says.
    return role if role is not None and role.org_id == membership.org_id else None


async def permissions_of(
    user: PlatformUser,
    org_id: uuid.UUID,
    db: AsyncSession,
    project: Any = None,
    request: Request | None = None,
) -> tuple[OrgMember, PlatformRole | None, frozenset[str]]:
    """The caller's membership, their custom role (if any) and what they may
    do — about `project` when one is named. Membership is checked first, by
    the shared check, so an outsider or a blocked organisation is refused
    exactly as before."""
    from services.org_access import require_org_member

    membership = await require_org_member(org_id, user, db, request=request)
    custom = await custom_role_of(membership, db)
    held = actions_for(membership.role, custom,
                       project_id=getattr(project, "id", project) if project is not None else None,
                       super_admin=_is_super_admin(user))
    return membership, custom, held


def refusal(action: str) -> str:
    return (f"You do not have the \u201c{label_of(action)}\u201d permission ({action}) in this organisation. "
            "An owner or admin can give it to you under Settings \u2192 Roles.")


async def _audit_refusal(user: PlatformUser, org_id: uuid.UUID, action: str, project: Any,
                         request: Request | None) -> None:
    """The line for a refused attempt, on a session of its own: the request's
    session rolls back with the 403, and the line must outlive it."""
    from database import async_session
    from services.audit_service import audit_log

    actor = getattr(getattr(request, "state", None), "actor", None) if request is not None else None
    try:
        async with async_session() as rec:
            await audit_log(
                rec, user.id, "permission.refused",
                "project" if project is not None else "organization",
                str(getattr(project, "id", project)) if project is not None else str(org_id),
                changes={"permission": action},
                ip_address=getattr(getattr(request, "client", None), "host", None) if request is not None else None,
                actor_user_id=getattr(actor, "id", None),
                org_id=org_id,
            )
            await rec.commit()
    except Exception:  # noqa: BLE001 — the record never turns a 403 into a 500
        logger.warning("[permissions] could not record a refused %s", action, exc_info=True)


async def require_permission(
    user: PlatformUser,
    org_id: uuid.UUID,
    action: str,
    db: AsyncSession,
    project: Any = None,
    request: Request | None = None,
) -> OrgMember:
    """The caller's membership of `org_id` when they may do `action` (about
    `project`, when named); a 403 saying which permission is missing when
    they may not. Same 404/403 as `require_org_member` for everyone else."""
    if action not in _BY_ID:
        raise ValueError(f"unknown platform action {action!r}")
    membership, _custom, held = await permissions_of(user, org_id, db, project=project, request=request)
    if action in held:
        return membership
    if action in AUDITED_REFUSALS:
        await _audit_refusal(user, org_id, action, project, request)
    raise HTTPException(status_code=403, detail=refusal(action))


async def require_held(user: PlatformUser, membership: OrgMember, action: str, db: AsyncSession,
                       project: Any = None) -> None:
    """The same refusal for a route that already holds the caller's
    membership (and so need not look it up twice)."""
    if action not in _BY_ID:
        raise ValueError(f"unknown platform action {action!r}")
    held = actions_for(membership.role, await custom_role_of(membership, db),
                       project_id=getattr(project, "id", project) if project is not None else None,
                       super_admin=_is_super_admin(user))
    if action not in held:
        if action in AUDITED_REFUSALS:
            await _audit_refusal(user, membership.org_id, action, project, None)
        raise HTTPException(status_code=403, detail=refusal(action))


async def project_with_permission(project_id: uuid.UUID, user: PlatformUser, db: AsyncSession, action: str,
                                  request: Request | None = None):
    """`get_project_with_auth`, and the action on that app."""
    from services.project_service import get_project_with_auth

    project = await get_project_with_auth(project_id, user, db)
    await require_permission(user, project.org_id, action, db, project=project, request=request)
    return project


async def held_by(user: PlatformUser, org_id: uuid.UUID, db: AsyncSession, project: Any = None) -> frozenset[str]:
    """What the caller may do, for a route that answers differently rather
    than refusing (the membership check still refuses outsiders)."""
    _m, _c, held = await permissions_of(user, org_id, db, project=project)
    return held


__all__ = [
    "Action", "ACTIONS", "ACTION_IDS", "ALL", "APP_ACTIONS", "AUDITED_REFUSALS", "BUILTIN", "GROUPS",
    "actions_for", "builtin_roles", "catalogue", "clean_actions", "custom_role_of", "held_by", "label_of",
    "permissions_of", "project_with_permission", "refusal", "require_held", "require_permission", "role_actions", "role_projects",
]
