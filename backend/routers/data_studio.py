"""Data Studio's routes (docs/plans/2026-12-09-data-studio.md).

Under /api/orgs/{org_id}/studio, behind the `data_studio` feature switch.
Every member may open Data Studio; what each person sees follows their access
in each app (`services.data_studio.slices`), and which saved items they can
open follows the item's sharing (`services.data_studio.access`). Copying the
apps' data again is for owners and admins.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field as PField
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from models.org import OrgMemberRole
from services import check_browsers
from services.data_studio import access as A
from services.data_studio.aiguard import ai_thread
from services.data_studio import doorway
from services.data_studio import ask as AI
from services.data_studio import explore as E
from services.data_studio import export as X
from services.data_studio import items as I
from services.data_studio import links as L
from services.data_studio import org as O
from services.data_studio import query as Q
from services.data_studio import runner as R
from services.data_studio import schedules as S
from services.data_studio import terms as T
from services.data_studio import slices, store, sync
from services.features import feature_gate
from services.org_access import require_org_member

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/orgs/{org_id}/studio", tags=["data-studio"],
                   dependencies=[Depends(feature_gate("data_studio"))])

#: Organisations whose copy is being made in this process: one copy at a time each.
_COPYING: set[str] = set()
#: What one question is expected to cost, for the spend gate (a small model, one or two calls).
ASK_USD = 0.05
DRAFT_USD = 0.15


@dataclass
class Ctx:
    org: Any
    who: A.Who
    settings: dict[str, Any]

    @property
    def reader(self) -> R.Reader:
        return R.Reader(email=self.who.email, sees_all=self.who.is_admin, who=self.who)


async def _ctx(org_id: uuid.UUID, user: PlatformUser, db: AsyncSession, min_role: OrgMemberRole = OrgMemberRole.member) -> Ctx:
    from models.org import Organization

    member = await require_org_member(org_id, user, db, min_role=min_role)
    org = await db.get(Organization, org_id)
    return Ctx(org=org, who=await A.who(db, org_id, user, member), settings=A.settings(org))


async def _admin(org_id: uuid.UUID, user: PlatformUser, db: AsyncSession) -> None:
    await require_org_member(org_id, user, db, min_role=OrgMemberRole.admin)


def _copied(manifest: dict[str, Any], app: str, table: str) -> dict[str, Any]:
    return ((manifest.get("apps") or {}).get(app) or {}).get("tables", {}).get(table) or {}


def _freshness(manifest: dict[str, Any], app: str) -> dict[str, Any]:
    a = (manifest.get("apps") or {}).get(app) or {}
    return {"source": a.get("source") or "none", "synced_at": a.get("synced_at"), "error": a.get("error")}


async def _terms(db: AsyncSession, org_id: uuid.UUID) -> list[dict[str, Any]]:
    """The organisation's agreed terms (every member's questions use them). A proposal waiting for a data owner is not
    among them: the AI is never told a meaning the organisation hasn't agreed."""
    from models.data_studio import StudioItem

    rows = (await db.execute(select(StudioItem).where(StudioItem.org_id == org_id, StudioItem.kind == "term",
                                                      StudioItem.deleted_at.is_(None)))).scalars().all()
    return [{"name": t.name, "body": T.definition(t.body)} for t in T.agreed_only(list(rows))]


# ── the map, the copy, Explore, a question ─────────────────────────────────

@router.get("")
async def overview(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """The data map: every app and record type, what was copied and when.
    Row counts are for owners and admins: a count of rows someone may not see is not theirs to know."""
    c = await _ctx(org_id, user, db)
    cat, _found = await O.catalogue_for(db, org_id)
    m = store.manifest(org_id)
    apps = []
    from services import app_access as aa
    shut = set() if c.who.is_admin else {p.short_id for p in _found} - {p.short_id for p in await aa.opens(db, org_id, user, None, _found)}
    for a in cat.apps:
        if a.short_id in shut:
            continue                      # an app for another department is not on this person's map
        records = []
        for r in a.records:
            got = _copied(m, a.short_id, r.table)
            records.append({
                "key": r.key, "name": r.label, "description": r.description, "table": r.table,
                "rows": got.get("rows") if c.who.is_admin else (None if got.get("rows") is None else -1),
                "error": got.get("error"), "cut": bool(got.get("cut")),
                "fields": [{"name": f.name, "label": f.label, "kind": f.kind, "sensitive": f.sensitive,
                            "choices": f.choices, "links_to": f.links_to, "same_in_another_app": f.virtual} for f in r.fields],
                "links": sorted({f.links_to for f in r.fields if f.links_to}),
                # fields one link away, offered under "Through …" in the builder (plan 2026-12-23 part A)
                "through": [{"name": p.name, "label": p.label, "kind": p.kind, "choices": list(p.choices),
                             "links_to": p.links_to, "via": p.hops[0][0].label} for p in Q.reachable(cat, r)],
                **({"combined": {"parts": [p["record"] for p in r.union]}} if r.union else {}),
            })
        is_app = getattr(a, "kind", "app") == "app"
        apps.append({"short_id": a.short_id, "name": a.name, "kind": getattr(a, "kind", "app"), "records": records,
                     # whether the app's door is ready (admins only: it says how an app is set up)
                     "door": doorway.state(a.output_dir) if (is_app and c.who.is_admin) else None,
                     **_freshness(m, a.short_id)})
    return {"apps": apps, "links": [l.__dict__ for l in cat.links],
            "state": "copying" if str(org_id) in _COPYING else m.get("state", "empty"),
            "updated_at": m.get("finished_at"),
            "me": {"user_id": str(c.who.user_id), "email": c.who.email, "is_admin": c.who.is_admin,
                   "is_data_owner": A.is_data_owner(c.who, c.settings),
                   "can_create": A.allowed_to(c.who, c.settings, "creators"),
                   "can_connect": A.allowed_to(c.who, c.settings, "connectors"),
                   "can_write": A.allowed_to(c.who, c.settings, "writers"),
                   "links_allowed": bool(c.settings.get("links"))}}


async def _copy(org_id: uuid.UUID) -> None:
    from database import async_session

    try:
        async with async_session() as db:
            cat, found = await O.catalogue_for(db, org_id, as_copied=False)
            where = await O.where_to_copy_from(db, found)
        await asyncio.to_thread(sync.copy_all, org_id, cat, where)
        # each outside source's copied tables come along (live ones need nothing)
        from models.data_studio import StudioItem
        from routers.data_studio_sources import _refresh
        async with async_session() as db:
            items = (await db.execute(select(StudioItem).where(StudioItem.org_id == org_id, StudioItem.kind == "source",
                                                               StudioItem.deleted_at.is_(None)))).scalars().all()
            for item in items:
                if (item.body or {}).get("kind") != "file":
                    try:
                        await _refresh(db, org_id, item, item.owner_id)
                    except Exception:  # noqa: BLE001 — one source failing is said on it; the others still copy
                        logger.exception("[studio] source %s refresh failed", item.id)
        slices.forget()
        # feeds set to "run when the app's data changes" look at what this copy brought
        from services.data_studio import feeds as F
        try:
            await F.run_on_changes(org_id)
        except Exception:  # noqa: BLE001 — a feed that cannot run is said on the feed; the copy stands
            logger.exception("[studio] feeds on change for %s failed", org_id)
    except Exception:  # noqa: BLE001 — said in the manifest, never raised into nowhere
        logger.exception("[studio] copy for %s failed", org_id)
        store.update_manifest(org_id, state="error", finished_at=time.time())
    finally:
        _COPYING.discard(str(org_id))


def start_copy(org_id: uuid.UUID) -> bool:
    """Begin a copy unless one is running here; True when one was started."""
    if str(org_id) in _COPYING:
        return False
    _COPYING.add(str(org_id))
    asyncio.get_running_loop().create_task(_copy(org_id))
    return True


@router.post("/refresh", status_code=202)
async def refresh(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Copy every app's records again. Answers at once; the copy runs behind."""
    await _admin(org_id, user, db)
    start_copy(org_id)
    return {"state": "copying"}


@router.post("/apps/{short_id}/prepare")
async def prepare_app(org_id: uuid.UUID, short_id: str, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Make one app's Data Studio door ready (its key and its route file), so each
    person's own rows and writes can go through it. Owners and admins."""
    await _admin(org_id, user, db)
    cat, found = await O.catalogue_for(db, org_id)
    project = next((p for p in found if p.short_id == short_id), None)
    app = next((a for a in cat.apps if a.short_id == short_id and getattr(a, "kind", "app") == "app"), None)
    if project is None or app is None:
        raise HTTPException(status_code=404, detail="That app is not in your organisation.")
    if not project.output_dir:
        raise HTTPException(status_code=409, detail="This app has no files on this platform yet, so there is nothing to prepare.")
    doc = O._blueprint(project.output_dir)
    try:
        out = await asyncio.to_thread(doorway.prepare, project.output_dir, doc)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    slices.forget(short_id)
    await I.event(db, org_id, None, user.email, "app_prepared", {"app": short_id, "files": len(out["changed"])})
    await db.commit()
    return out


class ExploreIn(BaseModel):
    record: str
    where: list[dict[str, Any]] = PField(default_factory=list)
    sort: dict[str, Any] | None = None
    offset: int = 0
    #: Only these records (a quality problem's, or a person's pick).
    ids: list[str] | None = PField(default=None, max_length=5000)
    #: The rows as they were at the end of a past day (plan 2026-12-27 part 3).
    as_at: str | None = None


@router.post("/explore")
async def explore(org_id: uuid.UUID, body: ExploreIn, user: PlatformUser = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _ctx(org_id, user, db)
    ctx = await R.context(db, org_id)
    record = ctx.cat.record(body.record)
    if record is None:
        raise HTTPException(status_code=404, detail="There is no such record type in your data.")
    allowed = await R.slice_for(db, ctx, c.reader, [{"from": {"record": body.record}}])
    copied = _copied(ctx.manifest, record.app, record.table).get("fields")
    try:
        out = await asyncio.to_thread(E.rows, org_id, ctx.cat, body.record, where=body.where, sort=body.sort,
                                      offset=body.offset, copied=None if body.as_at else copied, allowed=allowed,
                                      ids=body.ids, as_at=body.as_at)
    except Q.QueryProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {**out, **_freshness(ctx.manifest, record.app), "notes": allowed.notes}


@router.get("/quality")
async def quality(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """What is wrong with the apps' data (plan 2026-12-27 part 1), over the rows this person may see."""
    from services.data_studio import quality as QL

    c = await _ctx(org_id, user, db)
    ctx = await R.context(db, org_id)
    have = {r.key for r in ctx.cat.records() if not r.union and (r.live or store.has_table(org_id, r.app, r.table))}
    allowed = await R.slice_for(db, ctx, c.reader, [{"from": {"record": k}} for k in sorted(have)])
    out = await asyncio.to_thread(QL.check_org, org_id, ctx.cat, allowed=allowed, have=have)
    return {**out, "can_fix": A.allowed_to(c.who, c.settings, "writers"), "notes": allowed.notes}


@router.get("/insights")
async def this_week(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """This week in your data (plan 2026-12-27 part 5): what moved in the last 7 days across every app, the most
    surprising first, over the rows this person may see."""
    from services.data_studio import insights as IN

    c = await _ctx(org_id, user, db)
    ctx = await R.context(db, org_id)
    have = [r.key for r in ctx.cat.records() if not r.live and (r.union or store.has_table(org_id, r.app, r.table))]
    allowed = await R.slice_for(db, ctx, c.reader, [{"from": {"record": k}} for k in sorted(have)])
    out = await asyncio.to_thread(IN.week, org_id, ctx.cat, allowed=allowed)
    return {**out, "notes": allowed.notes}


@router.get("/quality/records/{record_key}")
async def quality_of(org_id: uuid.UUID, record_key: str, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """One kind of record's problems, each with the records it names."""
    from services.data_studio import quality as QL

    c = await _ctx(org_id, user, db)
    ctx = await R.context(db, org_id)
    record = ctx.cat.record(record_key)
    if record is None or record.union:
        raise HTTPException(status_code=404, detail="There is no such record type in your data.")
    allowed = await R.slice_for(db, ctx, c.reader, [{"from": {"record": record_key}}])
    try:
        out = await asyncio.to_thread(QL.check_record, org_id, ctx.cat, record, allowed=allowed)
    except Exception as exc:  # noqa: BLE001 — a copy that can't be read is said, never a 500
        raise HTTPException(status_code=409, detail="Its copy could not be read; refresh the data and try again.") from exc
    return {**out, "can_fix": A.allowed_to(c.who, c.settings, "writers") and not record.app.startswith(("src_", "feed_"))}


@router.get("/history/records/{record_key}")
async def history_days(org_id: uuid.UUID, record_key: str, user: PlatformUser = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """The days Data Studio has kept of one kind of record (dates only)."""
    from services.data_studio import history as H

    await _ctx(org_id, user, db)
    ctx = await R.context(db, org_id)
    try:
        return H.days(org_id, ctx.cat, record_key)
    except H.HistoryProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class ChangesIn(BaseModel):
    record: str
    since: str
    until: str | None = None


@router.post("/history/changes")
async def history_changes(org_id: uuid.UUID, body: ChangesIn, user: PlatformUser = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """What changed in one kind of record between two days, over the records this person may read."""
    from services.data_studio import history as H

    c = await _ctx(org_id, user, db)
    ctx = await R.context(db, org_id)
    if ctx.cat.record(body.record) is None:
        raise HTTPException(status_code=404, detail="There is no such record type in your data.")
    allowed = await R.slice_for(db, ctx, c.reader, [{"from": {"record": body.record}}])
    try:
        return await asyncio.to_thread(H.changes, org_id, ctx.cat, body.record, since=body.since, until=body.until,
                                       allowed=allowed)
    except H.HistoryProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class StoryIn(BaseModel):
    record: str
    id: str


@router.post("/history/record")
async def history_record(org_id: uuid.UUID, body: StoryIn, user: PlatformUser = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """One record across the days kept: each day something about it changed, and what."""
    from services.data_studio import history as H

    c = await _ctx(org_id, user, db)
    ctx = await R.context(db, org_id)
    if ctx.cat.record(body.record) is None:
        raise HTTPException(status_code=404, detail="There is no such record type in your data.")
    allowed = await R.slice_for(db, ctx, c.reader, [{"from": {"record": body.record}}])
    try:
        return await asyncio.to_thread(H.story, org_id, ctx.cat, body.record, body.id, allowed=allowed)
    except H.HistoryProblem as exc:
        raise HTTPException(status_code=404 if "not one you can see" in str(exc) else 422, detail=str(exc)) from exc


class UnderstandIn(BaseModel):
    record: str
    outcome: dict[str, Any]
    where: list[dict[str, Any]] | None = None
    learn_from: list[dict[str, Any]] | None = None
    predict_for: list[dict[str, Any]] | None = None


@router.post("/understand")
async def understand(org_id: uuid.UUID, body: UnderstandIn, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """What goes with an outcome: the values with it far more or less than usual, and the groups where it is most
    common, each with its records — over only the person's rows (plan 2026-12-27 part 6)."""
    from services.data_studio import predict as P

    c = await _ctx(org_id, user, db)
    ctx = await R.context(db, org_id)
    allowed = await R.slice_for(db, ctx, c.reader, [{"from": {"record": body.record}}])
    try:
        return await asyncio.to_thread(P.drivers, org_id, ctx.cat, body.record, body.outcome, where=body.where,
                                       allowed=allowed)
    except P.PredictProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/predict")
async def predict(org_id: uuid.UUID, body: UnderstandIn, user: PlatformUser = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Which records are likely to have an outcome: learned from the decided ones, tried on some held back and said,
    then the undecided ones scored, each with its reasons (plan 2026-12-27 part 4)."""
    from services.data_studio import predict as P

    c = await _ctx(org_id, user, db)
    ctx = await R.context(db, org_id)
    allowed = await R.slice_for(db, ctx, c.reader, [{"from": {"record": body.record}}])
    try:
        return await asyncio.to_thread(P.predict, org_id, ctx.cat, body.record, body.outcome,
                                       learn_from=body.learn_from, predict_for=body.predict_for, allowed=allowed)
    except P.PredictProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class QueryIn(BaseModel):
    query: dict[str, Any]


@router.post("/query")
async def run_query(org_id: uuid.UUID, body: QueryIn, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Answer a report object — the sentence builder's, or one Ask wrote."""
    c = await _ctx(org_id, user, db)
    ctx = await R.context(db, org_id)
    allowed = await R.slice_for(db, ctx, c.reader, [body.query])
    try:
        out = await asyncio.to_thread(Q.run, org_id, ctx.cat, body.query, allowed=allowed)
    except Q.QueryProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    record = ctx.cat.record(out["query"]["from"]["record"])
    return {**out, **_freshness(ctx.manifest, record.app if record else ""), "notes": allowed.notes}


class DrillIn(BaseModel):
    query: dict[str, Any]
    at: list[dict[str, Any]]
    to: str
    #: {"field", "bucket"?}: what to break the clicked group down by; none, the report's own next level
    by: dict[str, Any] | None = None


@router.post("/drill")
async def drill(org_id: uuid.UUID, body: DrillIn, user: PlatformUser = Depends(get_current_user),
                db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """A report on screen drilled into a clicked group: down a level, or the records behind it (the viewer's rows)."""
    c = await _ctx(org_id, user, db)
    ctx = await R.context(db, org_id)
    try:
        d = Q.drill(ctx.cat, body.query, body.at, body.to, body.by)
        allowed = await R.slice_for(db, ctx, c.reader, [d["query"]])
        out = await asyncio.to_thread(Q.run, org_id, ctx.cat, d["query"], allowed=allowed)
    except Q.QueryProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    record = ctx.cat.record(out["query"]["from"]["record"])
    return {**out, "drilled": d["said"], **_freshness(ctx.manifest, record.app if record else ""), "notes": allowed.notes}


@router.post("/explain")
async def explain(org_id: uuid.UUID, body: QueryIn, user: PlatformUser = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Why a number moved against an earlier period, split by each kind of thing in its record (the viewer's rows)."""
    from services.data_studio import analysis as AN
    c = await _ctx(org_id, user, db)
    ctx = await R.context(db, org_id)
    allowed = await R.slice_for(db, ctx, c.reader, [body.query])
    try:
        out = await asyncio.to_thread(AN.explain, org_id, ctx.cat, body.query, allowed=allowed)
    except Q.QueryProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {**out, "notes": allowed.notes}


# ── the report builder's functions and calculations ─────────────────────────

@router.get("/functions")
async def functions(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """What a calculation can call, as the builder lists it."""
    from services.data_studio import formula as FX

    await _ctx(org_id, user, db)
    return FX.catalogue()


class FormulaIn(BaseModel):
    record: str = PField(min_length=1, max_length=200)
    expression: str = PField(default="", max_length=600)
    label: str = PField(default="", max_length=60)
    words: str = PField(default="", max_length=400)
    calcs: list[dict[str, Any]] = PField(default_factory=list, max_length=12)


async def _sample(org_id: uuid.UUID, c: Ctx, db: AsyncSession, body: FormulaIn, label: str, expression: str) -> dict[str, Any]:
    """The calculation checked, and its first few values as the report would show them."""
    ctx = await R.context(db, org_id)
    calcs = [*body.calcs, {"key": "preview", "label": label or "New column", "expression": expression}]
    q = {"from": {"record": body.record}, "calcs": calcs, "columns": ["preview"], "limit": 8}
    allowed = await R.slice_for(db, ctx, c.reader, [q])
    try:
        out = await asyncio.to_thread(Q.run, org_id, ctx.cat, q, allowed=allowed)
    except Q.QueryProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    kind = next((x["kind"] for x in out["query"].get("calcs") or [] if x["key"] == "preview"), "text")
    return {"label": label or "New column", "expression": expression, "kind": kind, "sample": [r[0] for r in out["rows"]]}


@router.post("/formula/check")
async def check_formula(org_id: uuid.UUID, body: FormulaIn, user: PlatformUser = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """A calculation as typed: read, given a kind, and tried on a few rows — or why not, in words."""
    c = await _ctx(org_id, user, db)
    return await _sample(org_id, c, db, body, body.label.strip(), body.expression)


@router.post("/formula/words")
async def formula_in_words(org_id: uuid.UUID, body: FormulaIn, user: PlatformUser = Depends(get_current_user),
                           db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """A calculation described in words, written as a formula the person can read and change."""
    from services import credits
    from services.build_usage import acting, usage_scope

    c = await _ctx(org_id, user, db)
    await credits.gate(db, org_id=org_id, user_email=user.email, estimate=ASK_USD / 5, turn=True)
    ctx = await R.context(db, org_id)
    with acting(user=user.email, org=str(org_id)), \
            usage_scope(agent="data_studio_formula", project=f"studio-{org_id}", phase="change", kind="generation"):
        said = await ai_thread(AI.formula_from_words, ctx.cat, body.record, body.words, calcs=body.calcs)
    if "cannot" in said:
        raise HTTPException(status_code=422, detail=said["cannot"])
    return await _sample(org_id, c, db, body, said["label"], said["expression"])


class AskIn(BaseModel):
    question: str = PField(min_length=1, max_length=600)
    history: list[dict[str, str]] = PField(default_factory=list)
    current: dict[str, Any] | None = None


@router.post("/ask")
async def ask(org_id: uuid.UUID, body: AskIn, user: PlatformUser = Depends(get_current_user),
              db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """A question in words — or, with `current`, words that change the report on
    screen: the answer, one question back, or why it cannot be answered."""
    from services import credits
    from services.build_usage import acting, usage_scope

    c = await _ctx(org_id, user, db)
    await credits.gate(db, org_id=org_id, user_email=user.email, estimate=ASK_USD, turn=True)
    ctx = await R.context(db, org_id)
    terms = await _terms(db, org_id)
    with acting(user=user.email, org=str(org_id)), \
            usage_scope(agent="data_studio_ask", project=f"studio-{org_id}", phase="change", kind="generation"):
        said = await ai_thread(AI.ask, ctx.cat, body.question, history=body.history[-3:],
                                       current=body.current, terms=terms)
    if "query" not in said:
        return {"kind": "clarify" if "clarify" in said else "cannot", "question": body.question, **said}
    allowed = await R.slice_for(db, ctx, c.reader, [said["query"]])
    try:
        out = await asyncio.to_thread(Q.run, org_id, ctx.cat, said["query"], allowed=allowed)
    except Q.QueryProblem as exc:
        return {"kind": "cannot", "question": body.question, "cannot": str(exc)}
    record = ctx.cat.record(out["query"]["from"]["record"])
    # "Keep as a Term": offered only to those who may write terms (a term reaches row rules)
    keep = said.get("term") if c.who.is_admin else None
    return {"kind": "answer", "question": body.question, **out, "notes": allowed.notes,
            **({"keep_as_term": keep} if keep else {}),
            **_freshness(ctx.manifest, record.app if record else "")}


# ── settings and the people sharing can name ───────────────────────────────

@router.get("/settings")
async def get_settings(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _ctx(org_id, user, db)
    return {**c.settings, "can_change": c.who.is_admin, "is_data_owner": A.is_data_owner(c.who, c.settings)}


class SettingsIn(BaseModel):
    creators: str | None = None
    connectors: str | None = None
    writers: str | None = None
    links: bool | None = None
    #: Besides owners and admins, who agrees terms and marks items Trusted: [{principal_kind, principal_id}].
    data_owners: list[dict[str, Any]] | None = None
    #: How old (minutes) the copy of the apps may get before it is made again.
    refresh_minutes: int | None = None


@router.put("/settings")
async def put_settings(org_id: uuid.UUID, body: SettingsIn, user: PlatformUser = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Who may create, connect sources and write into apps; whether links are allowed. Owners and admins."""
    c = await _ctx(org_id, user, db, OrgMemberRole.admin)
    current = dict(c.settings)
    for k in ("creators", "connectors", "writers"):
        v = getattr(body, k)
        if v is not None:
            if v not in ("admins", "everyone"):
                raise HTTPException(status_code=422, detail=f"{k} is “admins” or “everyone”.")
            current[k] = v
    if body.links is not None:
        current["links"] = bool(body.links)
    if body.data_owners is not None:
        owners = []
        for p in body.data_owners[:50]:
            kind, pid = str((p or {}).get("principal_kind") or ""), str((p or {}).get("principal_id") or "")[:64]
            if kind not in A.DATA_OWNER_KINDS or not pid:
                raise HTTPException(status_code=422, detail="A data owner is a person, a role or a team.")
            owners.append({"principal_kind": kind, "principal_id": pid})
        current["data_owners"] = list({(o["principal_kind"], o["principal_id"]): o for o in owners}.values())
    if body.refresh_minutes is not None:
        if not 15 <= body.refresh_minutes <= 1440:
            raise HTTPException(status_code=422, detail="The copy is made again every 15 minutes to once a day (1440).")
        current["refresh_minutes"] = int(body.refresh_minutes)
    c.org.settings = {**(c.org.settings or {}), "studio": current}
    await I.event(db, org_id, None, c.who.email, "settings",
                  {k: v for k, v in current.items() if k != "data_owners"} | {"data_owners": len(current.get("data_owners") or [])})
    await db.commit()
    return current


@router.get("/people")
async def people(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                 db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Whom an item can be shared with: members, membership levels, roles and teams."""
    from models.org import InviteStatus, OrgMember, OrgRole, Team

    await _ctx(org_id, user, db)
    members = (await db.execute(select(OrgMember, PlatformUser).join(PlatformUser, PlatformUser.id == OrgMember.user_id)
                                .where(OrgMember.org_id == org_id, OrgMember.invite_status == InviteStatus.accepted))).all()
    roles = (await db.execute(select(OrgRole).where(OrgRole.org_id == org_id))).scalars().all()
    teams = (await db.execute(select(Team).where(Team.org_id == org_id))).scalars().all()
    return {
        "people": [{"kind": "user", "id": str(u.id), "name": u.name, "email": u.email} for _m, u in members],
        "levels": [{"kind": "member_role", "id": k, "name": n} for k, n in
                   (("owner", "Organisation owners"), ("admin", "Organisation admins"), ("member", "Everyone in the organisation"))],
        "roles": [{"kind": "role", "id": str(r.id), "name": r.name} for r in roles],
        "teams": [{"kind": "team", "id": str(t.id), "name": t.name} for t in teams],
    }


# ── saved items: reports, boards, folders, terms ───────────────────────────

class ItemIn(BaseModel):
    kind: str
    name: str = PField(min_length=1, max_length=255)
    body: dict[str, Any] = PField(default_factory=dict)
    folder_id: uuid.UUID | None = None


class ItemPatch(BaseModel):
    name: str | None = None
    body: dict[str, Any] | None = None
    folder_id: uuid.UUID | None = None
    move: bool = False
    #: For a term: why the change is proposed, for the data owner who reviews it.
    note: str | None = None


SAVED_KINDS = ("report", "board", "folder", "term", "combined")
#: What decides what everyone's numbers read: only a data owner makes or changes one.
OWNER_KINDS = ("combined",)


class CombineDraftIn(BaseModel):
    records: list[str]


@router.post("/combined/draft")
async def combined_draft(org_id: uuid.UUID, body: CombineDraftIn, user: PlatformUser = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """A first draft of a combined record for the chosen kinds of record: the fields they share. Nothing is saved."""
    from services.data_studio import combined
    c = await _ctx(org_id, user, db)
    if not A.is_data_owner(c.who, c.settings):
        raise HTTPException(status_code=403, detail="Only the organisation's data owners combine records.")
    cat, _ = await O.catalogue_for(db, org_id)
    return combined.suggest(cat, body.records[:combined.MAX_PARTS])


@router.get("/items")
async def list_items(org_id: uuid.UUID, kind: str | None = None, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    c = await _ctx(org_id, user, db)
    return await I.listing(db, org_id, c.who, kind)


@router.post("/items", status_code=201)
async def create_item(org_id: uuid.UUID, body: ItemIn, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _ctx(org_id, user, db)
    if body.kind not in SAVED_KINDS:
        raise HTTPException(status_code=422, detail=f"{body.kind} is not something Data Studio saves here.")
    if not A.allowed_to(c.who, c.settings, "creators"):
        raise HTTPException(status_code=403, detail="Your organisation lets only its owners and admins create in Data Studio.")
    if body.kind in OWNER_KINDS and not A.is_data_owner(c.who, c.settings):
        raise HTTPException(status_code=403, detail="Only the organisation's data owners combine records: it changes what everyone's reports read.")
    cat, _ = await O.catalogue_for(db, org_id)
    clean_body = I.clean(body.kind, body.body, cat)
    if body.kind == "term":
        # a data owner's new term is agreed at once (nothing uses it yet); anyone else's waits for one
        owner = A.is_data_owner(c.who, c.settings)
        item = await I.create(db, org_id, c.who, "term", body.name, T.new_body(clean_body, c.who, owner), None)
        if not owner:
            await I.event(db, org_id, item.id, c.who.email, "term_proposed", {"name": item.name, "new": True})
            await T.tell_data_owners(db, org_id, c.settings, item, c.who, f"proposed a new term, “{item.name}”")
        await db.commit()
        return I.full(item, "owner")
    item = await I.create(db, org_id, c.who, body.kind, body.name, clean_body, body.folder_id)
    await db.commit()
    return I.full(item, "owner")


@router.get("/items/{item_id}")
async def get_item(org_id: uuid.UUID, item_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _ctx(org_id, user, db)
    item, have = await I.get(db, org_id, item_id, c.who)
    await I.event(db, org_id, item.id, c.who.email, "viewed")
    await db.commit()
    if not A.at_least(have, "editor"):
        return I.full(await I.live(db, item), have)        # a viewer sees the published board, never the draft
    return I.full(item, have)


@router.put("/items/{item_id}")
async def update_item(org_id: uuid.UUID, item_id: uuid.UUID, body: ItemPatch,
                      user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _ctx(org_id, user, db)
    item, have = await I.get(db, org_id, item_id, c.who)
    if item.kind == "term":
        return await _change_term(db, c, item, have, body)
    if not A.at_least(have, "editor"):
        raise HTTPException(status_code=403, detail="You can view this, but not change it.")
    if item.kind in OWNER_KINDS and not A.is_data_owner(c.who, c.settings):
        raise HTTPException(status_code=403, detail="Only the organisation's data owners change a combined record.")
    cat, _ = await O.catalogue_for(db, org_id)
    clean_body = I.clean(item.kind, body.body, cat) if body.body is not None else None
    if body.move and body.folder_id:
        await I.get(db, org_id, body.folder_id, c.who, "editor", kind="folder")
    await I.save(db, item, c.who, name=body.name, body=clean_body,
                 folder_id=body.folder_id if body.move else ...)
    await db.commit()
    return I.full(item, have)


async def _change_term(db: AsyncSession, c: Ctx, item: Any, have: str, body: ItemPatch) -> dict[str, Any]:
    """A change to a term. An agreed term reaches every report, tile and row rule that names it — who may change one
    decides what others see — so a change waits beside it, changing nothing, until a data owner accepts it. A term
    still proposed is changed in place by whoever proposed it, or a data owner."""
    owner = A.is_data_owner(c.who, c.settings)
    if not (owner or A.allowed_to(c.who, c.settings, "creators")):
        raise HTTPException(status_code=403, detail="Your organisation lets only its owners and admins create in Data Studio, "
                                                    "and so propose terms.")
    if T.status(item.body) == "proposed" and not owner and (item.body or {}).get("proposed_by") != c.who.email:
        raise HTTPException(status_code=403, detail="Only the person who proposed this term, or a data owner, changes it before it is agreed.")
    cat, _ = await O.catalogue_for(db, c.org.id)
    clean_body = I.clean("term", body.body, cat) if body.body is not None else None
    if T.status(item.body) == "proposed":
        await I.save(db, item, c.who, name=body.name, body=T.propose(item, c.who, clean_body, None))
        await db.commit()
        return I.full(item, have)
    if body.name and body.name.strip().lower() != item.name.strip().lower():
        await I._term_name_is_free(db, item.org_id, body.name, besides=item.id)
    new_body = T.propose(item, c.who, clean_body, body.name, body.note or "")
    if new_body != (item.body or {}):
        item.body = new_body             # waiting beside the agreed definition: not a new version of it
        await I.event(db, item.org_id, item.id, c.who.email, "term_proposed", {"name": item.name})
        await T.tell_data_owners(db, item.org_id, c.settings, item, c.who, f"proposed a change to “{item.name}”")
    await db.commit()
    return I.full(item, have)


async def _term(db: AsyncSession, c: Ctx, item_id: uuid.UUID) -> Any:
    item, _ = await I.get(db, c.org.id, item_id, c.who, kind="term")
    return item


@router.post("/terms/{item_id}/accept")
async def accept_term(org_id: uuid.UUID, item_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """A data owner agrees a proposed term, or the change waiting on an agreed one; a rename reaches everything
    that names it."""
    c = await _ctx(org_id, user, db)
    if not A.is_data_owner(c.who, c.settings):
        raise HTTPException(status_code=403, detail="Only the organisation's data owners agree terms.")
    item = await _term(db, c, item_id)
    # checked again against the apps as they are now: a field may have gone since the change was proposed
    cat, _ = await O.catalogue_for(db, org_id)
    p = (item.body or {}).get("proposal")
    I.clean("term", (p or {}).get("body") if p else T.definition(item.body), cat)
    await T.accept(db, item, c.who)
    await db.commit()
    return I.full(item, await A.level(db, item, c.who) or "viewer")


@router.post("/terms/{item_id}/turn-down")
async def turn_down_term(org_id: uuid.UUID, item_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Clear the change waiting on a term (a data owner, or whoever proposed it); a proposed term turned down is removed."""
    c = await _ctx(org_id, user, db)
    item = await _term(db, c, item_id)
    body = item.body or {}
    by = (body.get("proposal") or {}).get("by") or body.get("proposed_by")
    if not (A.is_data_owner(c.who, c.settings) or by == c.who.email):
        raise HTTPException(status_code=403, detail="Only a data owner, or whoever proposed it, turns a change down.")
    kept = await T.turn_down(db, item, c.who)
    await db.commit()
    return {"removed": kept is None, **({"item": I.full(kept, await A.level(db, kept, c.who) or "viewer")} if kept else {})}


@router.get("/terms/{item_id}/impact")
async def term_impact(org_id: uuid.UUID, item_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """What agreeing the waiting change would move, before and after — worked out on the rows this person may see,
    as every number in Studio is (a data owner who isn't an admin does not read rows their apps would not show them)."""
    c = await _ctx(org_id, user, db)
    item = await _term(db, c, item_id)
    if not (item.body or {}).get("proposal") and T.status(item.body) != "proposed":
        return {"reports": [], "row_rules": [], "more": 0, "own_rows": False, "nothing_waiting": True}
    ctx = await R.context(db, org_id)
    everything = await T._all(db, org_id)
    allowed = await R.slice_for(db, ctx, c.reader, T.impact_queries(item, everything))
    out = await asyncio.to_thread(T.impact, org_id, ctx.cat, item, everything, allowed=allowed)
    visible = []
    hidden = 0
    by_id = {str(i.id): i for i in everything}
    for r in out["reports"]:
        if await A.level(db, by_id[r["id"]], c.who):
            visible.append(r)
        else:
            hidden += 1
    return {**out, "reports": visible, "hidden": hidden}


@router.get("/items/{item_id}/lineage")
async def item_lineage(org_id: uuid.UUID, item_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """The terms (and, for a board, reports) an item uses, and for a term what uses it."""
    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, item_id, c.who)
    return await T.lineage(db, item, c.who)


@router.get("/items/{item_id}/usage")
async def item_usage(org_id: uuid.UUID, item_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """How much an item is opened: in the last 30 and 90 days, by how many people, and when last."""
    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, item_id, c.who)
    return await I.usage(db, item)


@router.delete("/items/{item_id}", status_code=204)
async def delete_item(org_id: uuid.UUID, item_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> Response:
    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, item_id, c.who)
    if item.kind == "term" or item.kind in OWNER_KINDS:
        if not A.is_data_owner(c.who, c.settings):
            raise HTTPException(status_code=403, detail=f"Only the organisation's data owners remove a {'term' if item.kind == 'term' else 'combined record'}.")
    else:
        item, _ = await I.get(db, org_id, item_id, c.who, "owner")
    await I.remove(db, item, c.who)
    await db.commit()
    return Response(status_code=204)


@router.get("/items/{item_id}/versions")
async def item_versions(org_id: uuid.UUID, item_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, item_id, c.who)
    return await I.versions(db, item)


class RestoreIn(BaseModel):
    version: int


@router.post("/items/{item_id}/restore")
async def restore_item(org_id: uuid.UUID, item_id: uuid.UUID, body: RestoreIn,
                       user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _ctx(org_id, user, db)
    item, have = await I.get(db, org_id, item_id, c.who)
    if item.kind == "term":
        # an earlier meaning is proposed again, like any change: it waits for a data owner
        from models.data_studio import StudioItemVersion
        v = (await db.execute(select(StudioItemVersion).where(StudioItemVersion.item_id == item.id,
                                                             StudioItemVersion.version == body.version))).scalar_one_or_none()
        if v is None:
            raise HTTPException(status_code=404, detail="There is no such version.")
        return await _change_term(db, c, item, have, ItemPatch(name=v.name, body=T.definition(v.body),
                                                                note=f"Back to version {body.version}"))
    if not A.at_least(have, "editor"):
        raise HTTPException(status_code=403, detail="You can view this, but not change it.")
    if item.kind in OWNER_KINDS and not A.is_data_owner(c.who, c.settings):
        raise HTTPException(status_code=403, detail="Only the organisation's data owners change a combined record.")
    await I.restore(db, item, c.who, body.version)
    await db.commit()
    return I.full(item, have)


@router.get("/items/{item_id}/shares")
async def get_shares(org_id: uuid.UUID, item_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _ctx(org_id, user, db)
    item, have = await I.get(db, org_id, item_id, c.who)
    return {"owner_id": str(item.owner_id), "level": have, "shares": await I.shares(db, item),
            "rows": (item.body or {}).get("rows", "own")}


class SharesIn(BaseModel):
    shares: list[dict[str, Any]] = PField(default_factory=list)
    rows: str | None = None


@router.put("/items/{item_id}/shares")
async def put_shares(org_id: uuid.UUID, item_id: uuid.UUID, body: SharesIn,
                     user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _ctx(org_id, user, db)
    item, have = await I.get(db, org_id, item_id, c.who, "editor")
    await I.set_shares(db, item, c.who, have, body.shares)
    if body.rows in I.ROW_MODES and item.kind in ("board", "report") and body.rows != (item.body or {}).get("rows"):
        if have != "owner":
            raise HTTPException(status_code=403, detail="Only the owner decides whose rows a shared item shows.")
        await I.save(db, item, c.who, body={**(item.body or {}), "rows": body.rows})
        await I.event(db, org_id, item.id, c.who.email, "rows_mode", {"rows": body.rows})
    await db.commit()
    return {"shares": await I.shares(db, item), "rows": (item.body or {}).get("rows", "own")}


class TrustIn(BaseModel):
    trusted: bool


@router.post("/items/{item_id}/trust")
async def trust(org_id: uuid.UUID, item_id: uuid.UUID, body: TrustIn, user: PlatformUser = Depends(get_current_user),
                db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Mark an item Trusted — the organisation's data owners (its owners and admins, and whoever it added)."""
    c = await _ctx(org_id, user, db)
    if not A.is_data_owner(c.who, c.settings):
        raise HTTPException(status_code=403, detail="Only the organisation's data owners mark things Trusted.")
    item, have = await I.get(db, org_id, item_id, c.who)
    if item.kind not in ("report", "board", "source"):
        raise HTTPException(status_code=422, detail="Reports, boards and sources are marked Trusted; a term is agreed instead.")
    item.trusted = body.trusted
    await I.event(db, org_id, item.id, c.who.email, "trusted" if body.trusted else "untrusted")
    await db.commit()
    return I.full(item, have)


class RunIn(BaseModel):
    filters: list[dict[str, Any]] | None = None
    period: str | None = None
    #: {"tile": id, "at": [{"field", "value"}], "to": "down" | "records"}: one tile, drilled
    drill: dict[str, Any] | None = None
    #: a board with pages: answer this page's tiles only
    page: str | None = None
    #: the viewer's what-if values by id, and which option each switch is set to (plan 2026-12-23 part F)
    params: dict[str, float] | None = None
    switches: dict[str, int] | None = None
    #: an editor looking at what viewers see (a staged board's published version) instead of the draft
    published: bool = False


@router.post("/items/{item_id}/run")
async def run_item(org_id: uuid.UUID, item_id: uuid.UUID, body: RunIn, user: PlatformUser = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """A report's or board's answer, for the viewer (or the owner's numbers, when the owner chose that)."""
    c = await _ctx(org_id, user, db)
    item, have = await I.get(db, org_id, item_id, c.who)
    if item.kind not in ("report", "board"):
        raise HTTPException(status_code=422, detail="Only reports and boards have answers.")
    try:
        return await R.run_item(db, org_id, item, viewer=c.reader, filters=body.filters, period=body.period, drill=body.drill,
                                page=body.page, params=body.params, switches=body.switches,
                                draft=A.at_least(have, "editor") and not body.published)
    except Q.QueryProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class DraftIn(BaseModel):
    for_whom: str = PField(min_length=2, max_length=300)


@router.post("/boards/draft", status_code=201)
async def draft_board(org_id: uuid.UUID, body: DraftIn, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """"Make a board for the claims manager": a board drafted from your data, saved for you to keep or change."""
    from services import credits
    from services.build_usage import acting, usage_scope

    c = await _ctx(org_id, user, db)
    if not A.allowed_to(c.who, c.settings, "creators"):
        raise HTTPException(status_code=403, detail="Your organisation lets only its owners and admins create in Data Studio.")
    await credits.gate(db, org_id=org_id, user_email=user.email, estimate=DRAFT_USD, turn=True)
    cat, _ = await O.catalogue_for(db, org_id)
    terms = await _terms(db, org_id)
    with acting(user=user.email, org=str(org_id)), \
            usage_scope(agent="data_studio_draft", project=f"studio-{org_id}", phase="change", kind="generation"):
        got = await ai_thread(AI.draft_board, cat, body.for_whom, terms=terms)
    if "cannot" in got:
        raise HTTPException(status_code=422, detail=got["cannot"])
    item = await I.create(db, org_id, c.who, "board", got["name"], I.clean("board", got["body"]))
    await db.commit()
    return {**I.full(item, "owner"), "dropped": got.get("dropped", 0)}


class StageIn(BaseModel):
    #: True: edits become a draft, viewers keep what they see now; False: viewers see every save again
    on: bool | None = None
    #: the version viewers see from now on (the latest by default); an earlier one is a roll back
    publish: int | None = None


@router.post("/items/{item_id}/stage")
async def stage_item(org_id: uuid.UUID, item_id: uuid.UUID, body: StageIn, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """A board's draft and published stages (plan 2026-12-23 part H): turn them on or off, publish, roll back."""
    c = await _ctx(org_id, user, db)
    item, have = await I.get(db, org_id, item_id, c.who, "editor", kind="board")
    await I.set_stage(db, item, c.who, on=body.on, publish=body.publish if body.publish is not None
                      else (item.version if body.on is None else None))
    await db.commit()
    return I.full(item, have)


@router.get("/items/{item_id}/activity")
async def activity(org_id: uuid.UUID, item_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    """Who viewed, exported, shared and opened it by link — for its owner."""
    from models.data_studio import StudioEvent

    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, item_id, c.who, "owner")
    rows = (await db.execute(select(StudioEvent).where(StudioEvent.item_id == item.id)
                             .order_by(StudioEvent.at.desc()).limit(200))).scalars().all()
    return [{"at": e.at.isoformat() if e.at else None, "actor": e.actor, "action": e.action, "detail": e.detail}
            for e in rows]


# ── exports ────────────────────────────────────────────────────────────────

def _filters_text(result: dict[str, Any]) -> str:
    bits = [f"{f['label']}: {f['value']}" for f in result.get("filters") or [] if f.get("value") not in (None, "", [])]
    if result.get("period"):
        bits.append("Period: " + str(result["period"]).replace("_", " "))
    return " · ".join(bits) or "No filters"


async def _file(fmt: str, title: str, result: dict[str, Any], who: str, tile_id: str | None) -> Response:
    from services import llm_client

    try:
        data = await asyncio.to_thread(X.make, fmt, title, result, who=who, fresh=result.get("fresh") or "",
                                       filters_text=_filters_text(result), tile_id=tile_id,
                                       complete=llm_client.complete if fmt == "pptx" else None)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except check_browsers.BrowserUnavailable as exc:
        # A PDF or a picture is drawn by a browser, and every browser place on the machine was taken for the whole
        # short wait: the machine is busy, the board is not broken (`services.check_browsers.opened`).
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return Response(content=data, media_type=X.FORMATS[fmt],
                    headers={"Content-Disposition": f'attachment; filename="{X.filename(title, fmt)}"'})


class ExportIn(BaseModel):
    format: str
    tile_id: str | None = None
    filters: list[dict[str, Any]] | None = None
    period: str | None = None
    params: dict[str, float] | None = None
    switches: dict[str, int] | None = None


@router.post("/items/{item_id}/export")
async def export_item(org_id: uuid.UUID, item_id: uuid.UUID, body: ExportIn,
                      user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> Response:
    c = await _ctx(org_id, user, db)
    item, have = await I.get(db, org_id, item_id, c.who)
    if body.format not in X.FORMATS:
        raise HTTPException(status_code=422, detail="Export as pdf, a paged pdf, png, xlsx, csv or pptx.")
    result = await R.run_item(db, org_id, item, viewer=c.reader, filters=body.filters, period=body.period,
                              params=body.params, switches=body.switches, most=X.most_rows(body.format),
                              draft=A.at_least(have, "editor"))
    await I.event(db, org_id, item.id, c.who.email, "exported", {"format": body.format})
    await db.commit()
    return await _file(body.format, item.name, result, c.who.email, body.tile_id)


class AnswerExportIn(BaseModel):
    query: dict[str, Any]
    format: str
    title: str = "Answer"


@router.post("/export")
async def export_answer(org_id: uuid.UUID, body: AnswerExportIn, user: PlatformUser = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)) -> Response:
    """An answer on screen, exported before it is saved."""
    c = await _ctx(org_id, user, db)
    if body.format not in X.FORMATS:
        raise HTTPException(status_code=422, detail="Export as pdf, a paged pdf, png, xlsx, csv or pptx.")
    ctx = await R.context(db, org_id)
    allowed = await R.slice_for(db, ctx, c.reader, [body.query])
    try:
        out = await asyncio.to_thread(lambda: Q.run(org_id, ctx.cat, body.query, allowed=allowed, most=X.most_rows(body.format)))
    except Q.QueryProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    record = ctx.cat.record(out["query"]["from"]["record"])
    result = {"tiles": [{"id": "t1", "kind": "report", "title": body.title, "w": 4, **out}],
              "fresh": R.fresh_text(ctx, {record.app} if record else set())}
    await I.event(db, org_id, None, c.who.email, "exported", {"format": body.format, "answer": True})
    await db.commit()
    return await _file(body.format, body.title[:120], result, c.who.email, None)


# ── links ──────────────────────────────────────────────────────────────────

class LinkIn(BaseModel):
    cut: list[dict[str, Any]] = PField(default_factory=list)
    cut_label: str = "All of it"
    mode: str = "view"
    expires_in_days: int | None = 30
    password: str | None = None
    email_domain: str | None = None
    allow_export: bool = True


@router.get("/items/{item_id}/links")
async def list_links(org_id: uuid.UUID, item_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    from models.data_studio import StudioLink

    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, item_id, c.who, "editor")
    rows = (await db.execute(select(StudioLink).where(StudioLink.item_id == item.id)
                             .order_by(StudioLink.created_at.desc()))).scalars().all()
    return [L.describe(l) for l in rows]


@router.post("/items/{item_id}/links", status_code=201)
async def make_link(org_id: uuid.UUID, item_id: uuid.UUID, body: LinkIn, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Anyone with the link — boards and reports only, a chosen cut of rows, and the token shown this once."""
    from models.data_studio import StudioLink

    c = await _ctx(org_id, user, db)
    if not c.settings.get("links"):
        raise HTTPException(status_code=403, detail="Your organisation has turned link sharing off.")
    item, _ = await I.get(db, org_id, item_id, c.who, "editor")
    if item.kind not in L.LINKABLE:
        raise HTTPException(status_code=422, detail="Only boards and reports can be shared by link.")
    if body.mode not in ("view", "edit"):
        raise HTTPException(status_code=422, detail="A link is for viewing or for editing the layout.")
    token, digest_, last4 = L.mint()
    link = StudioLink(item_id=item.id, token_hash=digest_, last4=last4, cut=body.cut[:8], cut_label=body.cut_label[:255],
                      mode=body.mode, allow_export=body.allow_export, created_by=c.who.user_id,
                      expires_at=(dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=body.expires_in_days))
                      if body.expires_in_days else None,
                      password_hash=L.hash_password(body.password) if body.password else None,
                      email_domain=(body.email_domain or "").strip().lower().lstrip("@") or None)
    db.add(link)
    await I.event(db, org_id, item.id, c.who.email, "link_made", {"cut": body.cut_label, "mode": body.mode})
    await db.commit()
    return {**L.describe(link), "token": token}


@router.delete("/items/{item_id}/links/{link_id}", status_code=204)
async def revoke_link(org_id: uuid.UUID, item_id: uuid.UUID, link_id: uuid.UUID,
                      user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> Response:
    from models.data_studio import StudioLink

    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, item_id, c.who, "editor")
    link = await db.get(StudioLink, link_id)
    if link is None or link.item_id != item.id:
        raise HTTPException(status_code=404, detail="No such link.")
    link.revoked_at = dt.datetime.now(dt.timezone.utc)
    await I.event(db, org_id, item.id, c.who.email, "link_revoked", {"last4": link.last4})
    await db.commit()
    return Response(status_code=204)


# ── schedules ──────────────────────────────────────────────────────────────

class ScheduleIn(BaseModel):
    every: dict[str, Any]
    format: str = "pdf"
    recipients: list[str] = PField(default_factory=list)       # emails
    share_with: list[dict[str, str]] = PField(default_factory=list)  # principals, resolved to their emails
    enabled: bool = True


def _schedule_view(s: Any) -> dict[str, Any]:
    return {"id": str(s.id), "every": s.every, "words": S.words(s.every), "format": s.format, "deliver": s.deliver,
            "enabled": s.enabled, "next_at": s.next_at.isoformat() if s.next_at else None,
            "last_at": s.last_at.isoformat() if s.last_at else None, "last_result": s.last_result}


@router.get("/items/{item_id}/schedules")
async def list_schedules(org_id: uuid.UUID, item_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    from models.data_studio import StudioSchedule

    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, item_id, c.who)
    rows = (await db.execute(select(StudioSchedule).where(StudioSchedule.item_id == item.id))).scalars().all()
    return [_schedule_view(s) for s in rows]


@router.post("/items/{item_id}/schedules", status_code=201)
async def add_schedule(org_id: uuid.UUID, item_id: uuid.UUID, body: ScheduleIn,
                       user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """"Every Monday 09:00, PDF to the Claims Managers"."""
    from models.data_studio import StudioSchedule

    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, item_id, c.who, "editor")
    if item.kind not in ("report", "board") or body.format not in X.FORMATS:
        raise HTTPException(status_code=422, detail="Schedule a report or board as pdf, a paged pdf, png, xlsx, csv or pptx.")
    emails = sorted({e.strip().lower() for e in body.recipients if "@" in (e or "")})
    if not emails and not body.share_with:
        raise HTTPException(status_code=422, detail="Say who receives it.")
    every = S.clean(body.every)
    sched = StudioSchedule(org_id=org_id, item_id=item.id, what="export", every=every, format=body.format,
                           deliver={"emails": emails, "principals": body.share_with[:20]}, enabled=body.enabled,
                           created_by=c.who.user_id, next_at=S.next_after(every, dt.datetime.now(dt.timezone.utc)))
    db.add(sched)
    await I.event(db, org_id, item.id, c.who.email, "scheduled", {"every": S.words(every), "format": body.format})
    await db.commit()
    return _schedule_view(sched)


@router.delete("/items/{item_id}/schedules/{schedule_id}", status_code=204)
async def remove_schedule(org_id: uuid.UUID, item_id: uuid.UUID, schedule_id: uuid.UUID,
                          user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> Response:
    from models.data_studio import StudioSchedule

    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, item_id, c.who, "editor")
    s = await db.get(StudioSchedule, schedule_id)
    if s is None or s.item_id != item.id:
        raise HTTPException(status_code=404, detail="No such schedule.")
    await db.delete(s)
    await db.commit()
    return Response(status_code=204)
