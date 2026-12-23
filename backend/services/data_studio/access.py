"""Who may open, change and share each Data Studio item (spec §4.1).

Every item has one owner and a share list. A share names a person (their
platform login), a membership level of the organisation (owner, admin,
member), an organisation role, or a team — role and team reach the person
through their entry in the organisation's people (matched by email). A
folder's shares pass to what it holds. Organisation owners and admins may
manage every item, so nothing is ever left with nobody able to open it.

The organisation decides who may create in Studio at all, who may connect
outside sources, who may write into apps, and whether links are allowed
(`Organization.settings["studio"]`).

Its **data owners** agree Terms and mark items Trusted (2026-12-22): always its
owners and admins, and anyone the organisation adds — a person, a role or a team
(`data_owners`, a list of principals like a share's).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

LEVELS = {"owner": 3, "editor": 2, "viewer": 1}
PRINCIPALS = ("user", "member_role", "role", "team")
DEFAULT_SETTINGS = {"creators": "admins", "connectors": "admins", "writers": "admins", "links": True,
                    "data_owners": [], "refresh_minutes": 60}
#: Who besides owners and admins may be a data owner: a person, an organisation role or a team.
DATA_OWNER_KINDS = ("user", "role", "team")


@dataclass
class Who:
    user_id: uuid.UUID
    email: str
    member_role: str              # owner | admin | member
    role_ids: set[str] = field(default_factory=set)
    team_ids: set[str] = field(default_factory=set)

    @property
    def is_admin(self) -> bool:
        return self.member_role in ("owner", "admin")

    def principals(self) -> set[tuple[str, str]]:
        out = {("user", str(self.user_id)), ("member_role", self.member_role)}
        out |= {("role", r) for r in self.role_ids}
        out |= {("team", t) for t in self.team_ids}
        return out


async def who(db: AsyncSession, org_id: uuid.UUID, user: Any, member: Any) -> Who:
    """The person, with the roles and teams the organisation's people list gives them."""
    from models.org import OrgPerson, OrgPersonRole, TeamMember

    w = Who(user_id=user.id, email=str(user.email or "").lower(),
            member_role=str(getattr(member.role, "value", member.role)))
    people = (await db.execute(select(OrgPerson).where(
        OrgPerson.org_id == org_id, func.lower(OrgPerson.email) == w.email))).scalars().all()
    ids = [p.id for p in people]
    for p in people:
        if p.team_id:
            w.team_ids.add(str(p.team_id))
    if ids:
        w.team_ids |= {str(t) for t in (await db.execute(
            select(TeamMember.team_id).where(TeamMember.person_id.in_(ids)))).scalars().all()}
        w.role_ids |= {str(r) for r in (await db.execute(
            select(OrgPersonRole.role_id).where(OrgPersonRole.person_id.in_(ids)))).scalars().all()}
    return w


def settings(org: Any) -> dict[str, Any]:
    raw = ((getattr(org, "settings", None) or {}).get("studio") or {})
    return {**DEFAULT_SETTINGS, **{k: v for k, v in raw.items() if k in DEFAULT_SETTINGS}}


def is_data_owner(who_: Who, org_settings: dict[str, Any]) -> bool:
    """Agrees Terms and marks items Trusted: owners and admins always, and whoever the organisation added."""
    if who_.is_admin:
        return True
    mine = who_.principals()
    return any((str(p.get("principal_kind")), str(p.get("principal_id"))) in mine
               for p in org_settings.get("data_owners") or [] if isinstance(p, dict))


def allowed_to(who_: Who, org_settings: dict[str, Any], what: str) -> bool:
    """`what`: creators | connectors | writers. "admins" or "everyone"."""
    rule = org_settings.get(what, "admins")
    return who_.is_admin or rule == "everyone"


async def level(db: AsyncSession, item: Any, who_: Who, *, _depth: int = 0) -> str | None:
    """The highest level `who_` holds on `item`, or None."""
    from models.data_studio import StudioItem, StudioShare

    if item.owner_id == who_.user_id or who_.is_admin:
        return "owner"
    if getattr(item, "kind", None) == "term":
        return "viewer"           # a term is the organisation's definition, not data: every member reads it
    mine = who_.principals()
    best = 0
    for sh in (await db.execute(select(StudioShare).where(StudioShare.item_id == item.id))).scalars().all():
        if (sh.principal_kind, sh.principal_id) in mine:
            best = max(best, LEVELS.get(sh.level, 0))
    if item.folder_id and _depth < 6:
        folder = await db.get(StudioItem, item.folder_id)
        if folder is not None and folder.deleted_at is None:
            up = await level(db, folder, who_, _depth=_depth + 1)
            best = max(best, LEVELS.get(up or "", 0))
    return next((k for k, v in LEVELS.items() if v == best), None) if best else None


def at_least(have: str | None, need: str) -> bool:
    return LEVELS.get(have or "", 0) >= LEVELS[need]
