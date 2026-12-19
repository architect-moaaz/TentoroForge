"""Connections: an organisation's links to other systems, and which one each application uses.

    GET    /api/orgs/{org_id}/connections                      the systems Forge connects to, and the org's connections
    POST   /api/orgs/{org_id}/connections                      make one {connector, label?, shared?}
    PATCH  /api/orgs/{org_id}/connections/{id}                 {label?, shared?}
    PUT    /api/orgs/{org_id}/connections/{id}/keys/{side}     save Test or Live keys {values: {field: value}}
    DELETE /api/orgs/{org_id}/connections/{id}/keys/{side}     forget one side's keys
    DELETE /api/orgs/{org_id}/connections/{id}                 remove (kept for the apps that chose it)
    POST   /api/orgs/{org_id}/connections/bring-over           make connections from the keys already set
    GET    /api/projects/{project_id}/connections              what the app connects for, and what each side uses
    PUT    /api/projects/{project_id}/connections/{need}       {test?, live?}: a connection id, or null

The organisation's admins make connections and set their keys; a member sees which exist (never a key, nor a
mask). Keys come in here and nowhere else: never back out, never in a chat.
Plan: docs/plans/2026-12-19-connections.md.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from models.org import OrgMemberRole
from services.connections import connectors as C
from services.connections import store as S
from services.features import feature_gate

log = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(feature_gate("integrations"))])


class CreateBody(BaseModel):
    connector: str = Field(..., min_length=1, max_length=64)
    label: str = Field("", max_length=200)
    shared: bool = False


class ChangeBody(BaseModel):
    label: str | None = Field(None, max_length=200)
    shared: bool | None = None


class KeysBody(BaseModel):
    values: dict[str, str | None]


class ChooseBody(BaseModel):
    test: str | None = "__keep__"
    live: str | None = "__keep__"


def _refused(exc: S.ConnectionError_) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


async def _member(org_id: uuid.UUID, user: PlatformUser, db: AsyncSession, *, admin: bool) -> Any:
    from services.org_access import require_org_member
    return await require_org_member(org_id, user, db, min_role=OrgMemberRole.admin if admin else OrgMemberRole.member)


async def _is_admin(org_id: uuid.UUID, user: PlatformUser, db: AsyncSession) -> bool:
    try:
        await _member(org_id, user, db, admin=True)
        return True
    except HTTPException:
        return False


def _for_member(view: dict[str, Any]) -> dict[str, Any]:
    """A connection as a member sees it: which sides are set, no field values or masks."""
    return {**view, "sides": {side: {k: v for k, v in entry.items() if k != "fields"}
                              for side, entry in view["sides"].items()}}


async def _sync_previews(org_id: uuid.UUID, db: AsyncSession) -> None:
    """The org's previews read their `.env.local`: rewritten now, as the Integrations page does."""
    from routers.platform_integrations import _sync_org_projects_env
    await _sync_org_projects_env(org_id, db)


async def _done(db: AsyncSession, row: Any, sync_org: uuid.UUID | None) -> dict[str, Any]:
    """Commit, answer with the connection as it is now, then bring the org's previews up to date."""
    await db.commit()
    await db.refresh(row)
    out = S.view(row)
    if sync_org is not None:
        await _sync_previews(sync_org, db)
    return out


# --------------------------------------------------------------------------- #
# The organisation's connections
# --------------------------------------------------------------------------- #

@router.get("/api/orgs/{org_id}/connections")
async def list_connections(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                           db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await _member(org_id, user, db, admin=False)
    admin = await _is_admin(org_id, user, db)
    counts = await S.in_use_counts(db, org_id)
    views = [S.view(r, in_use=counts.get(str(r.id), 0)) for r in await S.list_for_org(db, org_id)]
    return {"connectors": C.catalogue(), "connections": views if admin else [_for_member(v) for v in views],
            "canChange": admin}


@router.post("/api/orgs/{org_id}/connections", status_code=201)
async def create_connection(org_id: uuid.UUID, body: CreateBody, user: PlatformUser = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await _member(org_id, user, db, admin=True)
    try:
        row = await S.create(db, org_id, body.connector, label=body.label, shared=body.shared, by=user.id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    return await _done(db, row, None)


@router.patch("/api/orgs/{org_id}/connections/{connection_id}")
async def change_connection(org_id: uuid.UUID, connection_id: str, body: ChangeBody,
                            user: PlatformUser = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await _member(org_id, user, db, admin=True)
    try:
        row = await S.change(db, await S.get(db, org_id, connection_id), label=body.label, shared=body.shared, by=user.id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    return await _done(db, row, org_id)


@router.put("/api/orgs/{org_id}/connections/{connection_id}/keys/{side}")
async def save_keys(org_id: uuid.UUID, connection_id: str, side: str, body: KeysBody,
                    user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await _member(org_id, user, db, admin=True)
    try:
        row = await S.set_keys(db, await S.get(db, org_id, connection_id), side, body.values, by=user.id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    return await _done(db, row, org_id)


@router.delete("/api/orgs/{org_id}/connections/{connection_id}/keys/{side}")
async def forget_keys(org_id: uuid.UUID, connection_id: str, side: str, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await _member(org_id, user, db, admin=True)
    if side not in S.SIDES:
        raise HTTPException(status_code=400, detail="Keys are kept for Test or for Live.")
    try:
        row = await S.clear_keys(db, await S.get(db, org_id, connection_id), side, by=user.id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    return await _done(db, row, org_id)


@router.delete("/api/orgs/{org_id}/connections/{connection_id}", status_code=204)
async def remove_connection(org_id: uuid.UUID, connection_id: str, user: PlatformUser = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> None:
    await _member(org_id, user, db, admin=True)
    try:
        await S.remove(db, await S.get(db, org_id, connection_id), by=user.id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    await db.commit()
    await _sync_previews(org_id, db)


@router.post("/api/orgs/{org_id}/connections/bring-over")
async def bring_over(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await _member(org_id, user, db, admin=True)
    out = await S.bring_over(db, org_id, by=user.id)
    await db.commit()
    return out


# --------------------------------------------------------------------------- #
# An application's connections
# --------------------------------------------------------------------------- #

async def _project(project_id: uuid.UUID, user: PlatformUser, db: AsyncSession) -> Any:
    from services.project_service import get_project_with_auth
    return await get_project_with_auth(project_id, user, db)


@router.get("/api/projects/{project_id}/connections")
async def app_connections(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    project = await _project(project_id, user, db)
    doc = S._load_doc(project.output_dir)
    chosen = {r.need: r for r in await S.app_rows(db, project.id)}
    connections = await S.list_for_org(db, project.org_id)
    by_id = {str(c.id): c for c in connections}
    needs = C.needs_of(doc)
    listed = {n["need"] for n in needs}
    # A need the app pointed at once and no longer declares is still shown, so it can be let go.
    needs += [{"need": need, "kind": C.need_kind(need), "declared": False,
               "label": f"{C.NEED_WORDS[C.need_kind(need)].capitalize()} ({need.partition(':')[2] or need}), no longer in the app"}
              for need in chosen if need not in listed and C.need_kind(need)]
    out = []
    for need in needs:
        row = chosen.get(need["need"])
        sides = {}
        for side in S.SIDES:
            cid = getattr(row, f"{side}_connection_id") if row else None
            conn = by_id.get(str(cid)) if cid else None
            sides[side] = {"connectionId": str(cid) if cid else None, "label": conn.label if conn else None,
                           "gone": bool(cid) and conn is None,
                           "keysSet": bool(conn) and (S.has_keys(conn, side) or bool(conn.source))}
        options = [{"id": str(c.id), "label": c.label, "connector": c.connector,
                    "connectorName": C.get(c.connector).name}
                   for c in connections if (C.get(c.connector) and C.get(c.connector).serves == need["kind"])]
        out.append({**need, "declared": need.get("declared", True), "chosen": row is not None, "sides": sides,
                    "options": options})
    return {"orgId": str(project.org_id), "needs": out, "canChange": await _is_admin(project.org_id, user, db)}


@router.put("/api/projects/{project_id}/connections/{need}")
async def choose_connection(project_id: uuid.UUID, need: str, body: ChooseBody,
                            user: PlatformUser = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    project = await _project(project_id, user, db)
    await _member(project.org_id, user, db, admin=True)
    keep = "__keep__"
    try:
        row = await S.choose(db, project, need, test=... if body.test == keep else body.test,
                             live=... if body.live == keep else body.live, by=user.id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    await db.commit()
    if project.output_dir:
        try:
            from services.env_writer import write_env_local_from_platform
            await write_env_local_from_platform(project.output_dir, project.org_id, db)
        except Exception:  # noqa: BLE001 — chosen; the preview catches up at its next sync
            log.warning("[connections] preview env not rewritten for %s", project.id, exc_info=True)
    return {"need": row.need, "test": str(row.test_connection_id) if row.test_connection_id else None,
            "live": str(row.live_connection_id) if row.live_connection_id else None}
