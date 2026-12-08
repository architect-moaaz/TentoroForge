"""Data Studio's routes (docs/plans/2026-12-09-data-studio.md, phase 1).

Under /api/orgs/{org_id}/studio, behind the `data_studio` feature switch. In
phase 1 only the organisation's owners and admins may use it: every row a
copy holds is visible to whoever asks, so it waits for per-person access
(phase 2, with sharing) before it opens to everyone.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field as PField
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from models.org import OrgMemberRole
from services.data_studio import ask as A
from services.data_studio import explore as E
from services.data_studio import org as O
from services.data_studio import query as Q
from services.data_studio import store, sync
from services.features import feature_gate
from services.org_access import require_org_member

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/orgs/{org_id}/studio", tags=["data-studio"],
                   dependencies=[Depends(feature_gate("data_studio"))])

#: Organisations whose copy is being made in this process: one copy at a time each.
_COPYING: set[str] = set()
#: What one question is expected to cost, for the spend gate (a small model, one or two calls).
ASK_USD = 0.05


async def _admin(org_id: uuid.UUID, user: PlatformUser, db: AsyncSession) -> None:
    await require_org_member(org_id, user, db, min_role=OrgMemberRole.admin)


def _copied(manifest: dict[str, Any], app: str, table: str) -> dict[str, Any]:
    return ((manifest.get("apps") or {}).get(app) or {}).get("tables", {}).get(table) or {}


def _freshness(manifest: dict[str, Any], app: str) -> dict[str, Any]:
    a = (manifest.get("apps") or {}).get(app) or {}
    return {"source": a.get("source") or "none", "synced_at": a.get("synced_at"), "error": a.get("error")}


@router.get("")
async def overview(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """The data map: every app and record type, what was copied and when."""
    await _admin(org_id, user, db)
    cat, _found = await O.catalogue_for(db, org_id)
    m = store.manifest(org_id)
    apps = []
    for a in cat.apps:
        records = []
        for r in a.records:
            got = _copied(m, a.short_id, r.table)
            records.append({
                "key": r.key, "name": r.label, "description": r.description, "table": r.table,
                "rows": got.get("rows"), "error": got.get("error"), "cut": bool(got.get("cut")),
                "fields": [{"name": f.name, "label": f.label, "kind": f.kind, "sensitive": f.sensitive,
                            "choices": f.choices, "links_to": f.links_to} for f in r.fields],
                "links": sorted({f.links_to for f in r.fields if f.links_to}),
            })
        apps.append({"short_id": a.short_id, "name": a.name, "records": records, **_freshness(m, a.short_id)})
    return {"apps": apps, "links": [l.__dict__ for l in cat.links],
            "state": "copying" if str(org_id) in _COPYING else m.get("state", "empty"),
            "updated_at": m.get("finished_at")}


async def _copy(org_id: uuid.UUID) -> None:
    from database import async_session

    try:
        async with async_session() as db:
            cat, found = await O.catalogue_for(db, org_id)
            where = await O.where_to_copy_from(db, found)
        await asyncio.to_thread(sync.copy_all, org_id, cat, where)
    except Exception:  # noqa: BLE001 — said in the manifest, never raised into nowhere
        logger.exception("[studio] copy for %s failed", org_id)
        store.update_manifest(org_id, state="error", finished_at=time.time())
    finally:
        _COPYING.discard(str(org_id))


@router.post("/refresh", status_code=202)
async def refresh(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Copy every app's records again. Answers at once; the copy runs behind."""
    await _admin(org_id, user, db)
    if str(org_id) not in _COPYING:
        _COPYING.add(str(org_id))
        asyncio.get_running_loop().create_task(_copy(org_id))
    return {"state": "copying"}


class ExploreIn(BaseModel):
    record: str
    where: list[dict[str, Any]] = PField(default_factory=list)
    sort: dict[str, Any] | None = None
    offset: int = 0


@router.post("/explore")
async def explore(org_id: uuid.UUID, body: ExploreIn, user: PlatformUser = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await _admin(org_id, user, db)
    cat, _ = await O.catalogue_for(db, org_id)
    record = cat.record(body.record)
    if record is None:
        raise HTTPException(status_code=404, detail="There is no such record type in your data.")
    m = store.manifest(org_id)
    copied = _copied(m, record.app, record.table).get("fields")
    try:
        out = await asyncio.to_thread(E.rows, org_id, cat, body.record, where=body.where, sort=body.sort,
                                      offset=body.offset, copied=copied)
    except Q.QueryProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {**out, **_freshness(m, record.app)}


class QueryIn(BaseModel):
    query: dict[str, Any]


@router.post("/query")
async def run_query(org_id: uuid.UUID, body: QueryIn, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Answer a report object — the sentence builder's, or one Ask wrote."""
    await _admin(org_id, user, db)
    cat, _ = await O.catalogue_for(db, org_id)
    try:
        out = await asyncio.to_thread(Q.run, org_id, cat, body.query)
    except Q.QueryProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    record = cat.record(out["query"]["from"]["record"])
    return {**out, **_freshness(store.manifest(org_id), record.app if record else "")}


class AskIn(BaseModel):
    question: str = PField(min_length=1, max_length=600)
    history: list[dict[str, str]] = PField(default_factory=list)


@router.post("/ask")
async def ask(org_id: uuid.UUID, body: AskIn, user: PlatformUser = Depends(get_current_user),
              db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """A question in words: the answer, one question back, or why it cannot be answered."""
    from services import credits
    from services.build_usage import acting, usage_scope

    await _admin(org_id, user, db)
    await credits.gate(db, org_id=org_id, user_email=user.email, estimate=ASK_USD, turn=True)
    cat, _ = await O.catalogue_for(db, org_id)
    with acting(user=user.email, org=str(org_id)), \
            usage_scope(agent="data_studio_ask", project=f"studio-{org_id}", phase="change", kind="generation"):
        said = await asyncio.to_thread(A.ask, cat, body.question, history=body.history[-3:])
    if "query" not in said:
        return {"kind": "clarify" if "clarify" in said else "cannot", "question": body.question, **said}
    try:
        out = await asyncio.to_thread(Q.run, org_id, cat, said["query"])
    except Q.QueryProblem as exc:
        return {"kind": "cannot", "question": body.question, "cannot": str(exc)}
    record = cat.record(out["query"]["from"]["record"])
    return {"kind": "answer", "question": body.question, **out,
            **_freshness(store.manifest(org_id), record.app if record else "")}
