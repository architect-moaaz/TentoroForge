"""Data Studio's routes for the apps' own charts (plan 2026-12-22-data-studio-bi.md, part 2).

Under /api/orgs/{org_id}/studio/app-charts. Anyone in the organisation may see the charts of its apps, drawn from the
Studio copy on the rows they may see. Changing a chart, or putting a report on an app page, needs both: being allowed
to create in Studio, and being someone who may edit the organisation's apps (its members — the editor's own rule).
Studio never publishes an app: a change is in the app's Preview at once and reaches Test and Production when someone
publishes the app on its own page.
"""
from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from routers.data_studio import _ctx
from services.data_studio import access as A
from services.data_studio import app_charts as AC
from services.data_studio import items as I
from services.data_studio import org as O
from services.data_studio import query as Q
from services.data_studio import runner as R
from services.data_studio import terms as T
from services.features import feature_gate

router = APIRouter(prefix="/api/orgs/{org_id}/studio/app-charts", tags=["data-studio-app-charts"],
                   dependencies=[Depends(feature_gate("data_studio"))])


async def _versions(db: AsyncSession, org_id: uuid.UUID) -> dict[str, int]:
    """Each agreed term's current version, by lower-case name."""
    from models.data_studio import StudioItem
    rows = (await db.execute(select(StudioItem).where(StudioItem.org_id == org_id, StudioItem.kind == "term",
                                                      StudioItem.deleted_at.is_(None)))).scalars().all()
    return {t.name.strip().lower(): int(t.version or 1) for t in T.agreed_only(list(rows))}


async def _live_state(db: AsyncSession, project: Any, doc: dict) -> dict[str, Any]:
    """Where the app is live: its last Test and Production publish, and whether the design moved on since."""
    from models.deployment import Deployment

    out: dict[str, Any] = {"design_version": doc.get("version")}
    for env in ("test", "production"):
        dep = (await db.execute(select(Deployment).where(
            Deployment.project_id == project.id, Deployment.environment == env, Deployment.status == "succeeded")
            .order_by(Deployment.created_at.desc()).limit(1))).scalar_one_or_none()
        out[env] = None if dep is None else {
            "version": dep.app_version, "at": (dep.finished_at or dep.created_at).isoformat() if (dep.finished_at or dep.created_at) else None}
    return out


def _changed_since(state: dict[str, Any], changed_at: str | None, env: str) -> bool:
    """Changed from Studio after the app's last publish to `env` (or never published there)."""
    pub = state.get(env)
    return bool(changed_at) and (pub is None or not pub.get("at") or str(changed_at) > str(pub["at"]))


async def _studio_changes(db: AsyncSession, org_id: uuid.UUID) -> dict[tuple[str, str], str]:
    """(app, widget id) → when Studio last changed it."""
    from models.data_studio import StudioEvent
    rows = (await db.execute(select(StudioEvent).where(StudioEvent.org_id == org_id,
                                                       StudioEvent.action.in_(("app_chart_changed", "app_chart_placed")))
                             .order_by(StudioEvent.at.asc()))).scalars().all()
    out = {}
    for e in rows:
        d = e.detail or {}
        if d.get("app") and d.get("widget"):
            out[(str(d["app"]), str(d["widget"]))] = e.at.isoformat() if e.at else None
    return out


async def _project(db: AsyncSession, org_id: uuid.UUID, short_id: str) -> Any:
    from models.project import Project
    p = (await db.execute(select(Project).where(Project.org_id == org_id, Project.short_id == short_id))).scalar_one_or_none()
    if p is None or not p.output_dir:
        raise HTTPException(status_code=404, detail="There is no such app in this organisation.")
    return p


async def _opens(db: AsyncSession, org_id: uuid.UUID, p: Any, who: A.Who) -> None:
    """An app closed to somebody keeps its charts closed too (`services.app_access`)."""
    from services import app_access as aa
    if who.is_admin:
        return
    door = aa.decide(await aa.OrgRules.load(db, org_id, [p.id]), await aa.person(db, org_id, email=who.email), p)
    if not door.allowed:
        raise HTTPException(status_code=403, detail=aa.said(p.name, door))


def _editor(output_dir: str):
    from services.react_editor import service
    return service.locate(output_dir)


def _may_change(c: Any) -> None:
    if not A.allowed_to(c.who, c.settings, "creators"):
        raise HTTPException(status_code=403, detail="Your organisation lets only its owners and admins create in Data Studio, "
                                                    "and so change the apps' charts.")


@router.get("")
async def list_charts(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Every live chart across the organisation's apps, with the report it reads as and where it is live."""
    c = await _ctx(org_id, user, db)
    cat, found = await O.catalogue_for(db, org_id)
    versions = await _versions(db, org_id)
    changes = await _studio_changes(db, org_id)
    apps = []
    from services import app_access as aa
    for p in found if c.who.is_admin else await aa.opens(db, org_id, user, None, found):
        doc = O._blueprint(p.output_dir)
        if not doc:
            continue
        state = await _live_state(db, p, doc)
        charts = await asyncio.to_thread(AC.charts_of, cat, p.short_id, p.name, doc, versions)
        for ch in charts:
            at = changes.get((p.short_id, ch["id"]))
            ch["studio_changed_at"] = at
            ch["not_on_test"] = _changed_since(state, at, "test")
            ch["not_on_production"] = _changed_since(state, at, "production")
        apps.append({"short_id": p.short_id, "name": p.name, "project_id": str(p.id), "live": state, "charts": charts,
                     "pages": AC.pages_of(doc)})
    return {"apps": apps, "can_change": A.allowed_to(c.who, c.settings, "creators")}


class ChartIn(BaseModel):
    #: The Studio report object. Left out on a chart written from Studio: the report it was written from, with the
    #: agreed Terms it names as they are now (Update after a Term changed).
    query: dict[str, Any] | None = None
    label: str | None = None


async def _write(db: AsyncSession, c: Any, org_id: uuid.UUID, short_id: str, *, widget_id: str | None,
                 page_id: str | None, body: ChartIn) -> dict[str, Any]:
    from services.react_editor import widgets as W
    from services.react_editor.service import EditorError

    _may_change(c)
    p = await _project(db, org_id, short_id)
    await _opens(db, org_id, p, c.who)
    cat, _ = await O.catalogue_for(db, org_id)
    doc = O._blueprint(p.output_dir) or {}
    existing = next((w for w in AC._live(doc.get("widgets")) if str(w.get("id")) == widget_id), None) if widget_id else None
    if widget_id and existing is None:
        raise HTTPException(status_code=404, detail="That chart is not part of the app any more.")
    query = body.query if body.query is not None else ((existing or {}).get("studio") or {}).get("query")
    if not isinstance(query, dict):
        raise HTTPException(status_code=422, detail="Say what the chart should show.")
    record = cat.record((query.get("from") or {}).get("record") or "")
    if record is None or record.app != short_id:
        raise HTTPException(status_code=422, detail="An app's chart reads that app's own records. For another app's "
                                                    "records, make a board and put it on the page instead.")
    versions = await _versions(db, org_id)
    label = (body.label or (existing or {}).get("label") or "").strip() or "Chart"
    try:
        spec = AC.to_spec(cat, doc, query, label=label, versions=versions)
    except (AC.NotForAnApp, Q.QueryProblem) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    project = _editor(p.output_dir)
    try:
        if widget_id:
            out = await asyncio.to_thread(W.update, project, widget_id, spec)
            action = "app_chart_changed"
        else:
            out = await asyncio.to_thread(W.create, project, page_id, spec)
            action = "app_chart_placed"
            placed = await asyncio.to_thread(_place_on_page, project, page_id, out["widget"])
            out["placed"] = placed
    except EditorError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    wid = out["widget"]["id"]
    await I.event(db, org_id, None, c.who.email, action,
                  {"app": short_id, "widget": wid, "label": label, "terms": [t["name"] for t in spec["studio"]["terms"]]})
    await db.commit()
    return out


def _place_on_page(project: Any, page_id: str, widget: dict[str, Any]) -> dict[str, Any]:
    """The widget in the page's code, with the editor's own ops — or, on a page laid out automatically, nothing more:
    its layout draws the page's widgets."""
    from services.react_editor import service
    page = service.open_page(project, page_id, annotate=False)
    if not page.get("coded"):
        return {"in_code": False, "says": "This page is laid out automatically; it shows its charts by itself."}
    ops = AC.widget_ops(page["model"], widget["key"])
    res = service.apply(project, page_id, base_revision=page["revision"], ops=ops,
                        label=f"Data Studio: add “{widget.get('label')}”", kind="edit")
    return {"in_code": True, "revision": res.get("revision")}


@router.put("/{short_id}/{widget_id}")
async def save_chart(org_id: uuid.UUID, short_id: str, widget_id: str, body: ChartIn,
                     user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Change an app chart from the Studio builder, through the editor's own widget service."""
    c = await _ctx(org_id, user, db)
    return await _write(db, c, org_id, short_id, widget_id=widget_id, page_id=None, body=body)


class PlaceIn(ChartIn):
    page_id: str


@router.post("/{short_id}")
async def place_chart(org_id: uuid.UUID, short_id: str, body: PlaceIn,
                      user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Put a report on an app page: a new chart there, in the page's code. The page's audience decides who sees it and
    the app's rules decide which rows each person sees, as for any of its charts."""
    c = await _ctx(org_id, user, db)
    return await _write(db, c, org_id, short_id, widget_id=None, page_id=body.page_id, body=body)


@router.post("/{short_id}/{widget_id}/check")
async def check_chart(org_id: uuid.UUID, short_id: str, widget_id: str, body: ChartIn,
                      user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Whether a report can be this app's chart, and the numbers it gives on the Studio copy, for the person asking."""
    c = await _ctx(org_id, user, db)
    p = await _project(db, org_id, short_id)
    await _opens(db, org_id, p, c.who)
    cat, _ = await O.catalogue_for(db, org_id)
    if not isinstance(body.query, dict):
        raise HTTPException(status_code=422, detail="Say what the chart should show.")
    try:
        AC.to_spec(cat, O._blueprint(p.output_dir) or {}, body.query, label=body.label or "Chart")
    except (AC.NotForAnApp, Q.QueryProblem) as exc:
        return {"ok": False, "cannot": str(exc)}
    ctx = await R.context(db, org_id)
    allowed = await R.slice_for(db, ctx, c.reader, [body.query])
    try:
        out = await asyncio.to_thread(Q.run, org_id, ctx.cat, body.query, allowed=allowed)
    except Q.QueryProblem as exc:
        return {"ok": True, "cannot_run": str(exc)}
    return {"ok": True, "answer": out}
