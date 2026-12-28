"""Data Studio — feeds and writing into apps (docs/plans/2026-12-09-data-studio.md §3.6, §9).

Writing into an app is for the people the organisation allows ("writers"),
and every row goes through the app's own door as a person — the feed's owner,
or the person editing a cell — so the app's role, rules and workflows decide.
A new feed writes to the app's Test side; it is promoted to Production by a
person after a run that looked right. Every run can be undone.
"""
from __future__ import annotations

import asyncio
import copy
import datetime as dt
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
from routers.data_studio import _ctx
from services.data_studio import access as A
from services.data_studio.aiguard import ai_thread
from services.data_studio import door
from services.data_studio import feeds as F
from services.data_studio import items as I
from services.data_studio import query as Q
from services.data_studio import runner as R
from services.data_studio import schedules as S
from services.data_studio import slices, sources, store
from services.features import feature_gate

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/orgs/{org_id}/studio", tags=["data-studio"],
                   dependencies=[Depends(feature_gate("data_studio"))])

SIDES = ("test", "production", "preview")


def _source_arrow(org_id: uuid.UUID, ctx: R.Context, key: str, allowed: Any = None) -> Any:
    """The source's rows, only those its reader may see when `allowed` is given (a feed reads as a report would)."""
    r = ctx.cat.record(key)
    if r is None:
        raise F.FeedProblem("Pick where the rows come from.")
    if r.live:
        arrow, _ = sources.adapter(r.live["kind"]).read(r.live["cfg"], r.live["table"])
    elif not store.has_table(org_id, r.app, r.table):
        raise F.FeedProblem(f"{r.label} has not been copied yet — press “Refresh data” first.")
    else:
        arrow = store.read_table(org_id, r.app, r.table)
    return F.only_allowed(arrow, allowed.for_record(r.key) if allowed is not None else None, r.label)


def _reads(b: dict[str, Any]) -> list[dict[str, Any]]:
    """Every record a feed reads, as queries, for working out its reader's row rules: its source, each dataset a
    lookup or an append reads, and the destination (whose rows a preview shows as they are now)."""
    keys = [(b.get("from") or {}).get("record")] + [s.get("dataset") for s in b.get("steps") or []
                                                   if s.get("kind") in ("lookup", "append")]
    if (b.get("to") or {}).get("kind") == "app":
        keys.append((b.get("to") or {}).get("record"))
    return [{"from": {"record": str(k)}} for k in keys if k]


def _restricted(ctx: R.Context, allowed: Any, b: dict[str, Any]) -> list[str]:
    """The records this feed reads that its reader sees only some rows of (by label)."""
    out = []
    for q in _reads(b)[:-1] if (b.get("to") or {}).get("kind") == "app" else _reads(b):
        r = ctx.cat.record(q["from"]["record"])
        if r is not None and allowed.for_record(r.key) is not None:
            out.append(r.label)
    return out


def _clean_body(body: dict[str, Any]) -> dict[str, Any]:
    to = dict(body.get("to") or {})
    if to.get("kind", "app") == "app":
        to["kind"] = "app"
        to["side"] = to.get("side") if to.get("side") in SIDES else "test"
        to["remove_missing"] = bool(to.get("remove_missing"))
    elif to.get("kind") == "outside":
        # Out of Studio, into a database or bucket the organisation brought in as a source (plan 2026-12-22 part 4):
        # Looker, Metabase, Superset and the rest then read the agreed numbers where they already look.
        to = {"kind": "outside", "source": str(to.get("source") or ""), "table": str(to.get("table") or "")[:60]}
    else:
        to = {"kind": "dataset", "name": str(to.get("name") or "Feed output")[:120]}
    steps = [s for s in body.get("steps") or [] if isinstance(s, dict) and s.get("kind") in F.STEP_KINDS][:40]
    return {"from": {"record": str((body.get("from") or {}).get("record") or "")}, "steps": steps, "to": to,
            "mapping": {str(k): str(v) for k, v in (body.get("mapping") or {}).items()},
            "paused": bool(body.get("paused")), "promoted": bool(body.get("promoted")),
            "on_change": bool(body.get("on_change"))}


def _own_output_loop(ctx: R.Context, b: dict[str, Any]) -> None:
    """A feed that runs when its source changes cannot write into that same source: it would run on its own writes."""
    to = b.get("to") or {}
    if b.get("on_change") and to.get("kind") == "app" and to.get("record") and to.get("record") == (b.get("from") or {}).get("record"):
        raise HTTPException(status_code=422, detail="A feed cannot run when its own destination changes: it would run on its own "
                                                    "writes. Pick another source, or run this one on a schedule.")


def _note_what_the_source_holds(org_id: uuid.UUID, ctx: R.Context, b: dict[str, Any], old: dict[str, Any] | None) -> None:
    """The server's own record of what the source held when the feed last ran (a person never sets it)."""
    seen = (old or {}).get("seen")
    if b.get("on_change") and not seen:
        d = F.source_digest(org_id, ctx.cat, (b.get("from") or {}).get("record") or "")
        if d:
            seen = {"digest": d, "at": time.time()}
    if seen:
        b["seen"] = seen


class StepWordsIn(BaseModel):
    words: str = PField(min_length=2, max_length=400)
    columns: list[str]


@router.post("/feeds/step-from-words")
async def step_from_words(org_id: uuid.UUID, body: StepWordsIn, user: PlatformUser = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """"Split the full name", "convert to dollars": a step card from words."""
    from services import credits
    from services.build_usage import acting, usage_scope

    await _ctx(org_id, user, db)
    await credits.gate(db, org_id=org_id, user_email=user.email, estimate=0.02, turn=True)
    ctx = await R.context(db, org_id)
    # the kinds of record a step may add rows from or look things up in, by key and name (never their rows)
    sets = [{"key": r.key, "name": f"{r.label} ({r.app_name})"} for r in ctx.cat.records() if not r.union and not r.live]
    with acting(user=user.email, org=str(org_id)), \
            usage_scope(agent="data_studio_feed", project=f"studio-{org_id}", phase="change", kind="generation"):
        return await ai_thread(F.step_from_words, body.words, body.columns[:200], None, sets)


class PreviewIn(BaseModel):
    body: dict[str, Any]
    suggest: bool = True


@router.post("/feeds/preview")
async def preview(org_id: uuid.UUID, body: PreviewIn, user: PlatformUser = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Each step's rows before and after; the columns matched to the destination
    ("11 match, 2 need you"); and what a run would do — nothing is written."""
    from services import llm_client

    c = await _ctx(org_id, user, db)
    ctx = await R.context(db, org_id)
    b = _clean_body(body.body)
    # the person trying a feed sees what a report would show them: only the rows their rules allow, of the source,
    # of every dataset a step reads, and of the destination as it is now
    allowed = await R.slice_for(db, ctx, c.reader, _reads(b))
    try:
        src = await asyncio.to_thread(_source_arrow, org_id, ctx, b["from"]["record"], allowed)
        out, steps = await asyncio.to_thread(F.apply_steps, org_id, ctx.cat, src, b["steps"], allowed)
    except (F.FeedProblem, sources.SourceProblem) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    result: dict[str, Any] = {"steps": steps, "columns": out.column_names, "rows_in": src.num_rows, "rows_out": out.num_rows,
                              "source_sample": F._sample(src, 5)}
    if b["to"]["kind"] == "app":
        dest = ctx.cat.record(b["to"].get("record") or "")
        if dest is not None:
            if body.suggest:
                sugg = await ai_thread(F.suggest_mapping, out.column_names, dest, llm_client.complete, F._sample(out))
                result["suggested"] = sugg
                b["mapping"] = {**sugg["mapping"], **b["mapping"]}
            result["mapping"] = b["mapping"]
            result["fields"] = [{"name": f.name, "label": f.label, "kind": f.kind, "required": f.required, "choices": f.choices[:20]}
                                for f in dest.fields if f.kind != "id" and not f.sensitive and not f.virtual]
            project = ctx.projects.get(dest.app)
            doc = O_blueprint(project)
            result["workflows"] = F.workflows_that_fire(doc, dest)
            try:
                p = await asyncio.to_thread(F.plan, org_id, ctx.cat, b, out)
                result["plan"] = {"new": p["new"], "changed": p["changed"], "removed": p["removed"],
                                  "refused": len(p["refused"]), "refused_rows": p["refused"][:20],
                                  "warnings": p.get("warnings") or [],
                                  **F.sample_changes(dest, p, may_read=allowed.for_record(dest.key))}
            except F.FeedProblem as exc:
                result["plan_problem"] = str(exc)
    return result


def O_blueprint(project: Any) -> dict[str, Any] | None:
    from services.data_studio.org import _blueprint
    return _blueprint(project.output_dir) if project is not None and project.output_dir else None


class FeedIn(BaseModel):
    name: str = PField(min_length=1, max_length=255)
    body: dict[str, Any]


async def _may_write(c: Any, b: dict[str, Any], db: AsyncSession | None = None, org_id: Any = None) -> None:
    if b["to"]["kind"] == "app" and not A.allowed_to(c.who, c.settings, "writers"):
        raise HTTPException(status_code=403, detail="Your organisation lets only its owners and admins write into apps.")
    if b["to"]["kind"] == "outside":
        if not A.is_data_owner(c.who, c.settings):
            raise HTTPException(status_code=403, detail="Only the organisation's data owners send rows out of Data Studio.")
        try:
            sources.out_name(b["to"]["table"])
        except sources.SourceProblem as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if db is not None:
            await _destination(db, org_id, b["to"])


async def _destination(db: AsyncSession, org_id: Any, to: dict[str, Any]) -> tuple[Any, Any]:
    """The source a feed sends its rows out to, and its adapter; or why it can't."""
    from models.data_studio import StudioItem
    try:
        src = await db.get(StudioItem, uuid.UUID(str(to.get("source") or "")))
    except ValueError:
        src = None
    if src is None or src.org_id != org_id or src.kind != "source" or src.deleted_at is not None:
        raise HTTPException(status_code=422, detail="Pick a database or bucket your organisation brought in as a source.")
    try:
        ad = sources.adapter(str((src.body or {}).get("kind") or ""))
    except sources.SourceProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not ad.receives:
        raise HTTPException(status_code=422, detail=f"{ad.title} can't receive a feed's rows yet; send them to Postgres, "
                                                    "Redshift, Amazon S3 or Google Cloud Storage.")
    return src, ad


@router.post("/feeds", status_code=201)
async def create_feed(org_id: uuid.UUID, body: FeedIn, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _ctx(org_id, user, db)
    if not A.allowed_to(c.who, c.settings, "creators"):
        raise HTTPException(status_code=403, detail="Your organisation lets only its owners and admins create in Data Studio.")
    b = _clean_body(body.body)
    await _may_write(c, b, db, org_id)
    ctx = await R.context(db, org_id)
    _own_output_loop(ctx, b)
    _note_what_the_source_holds(org_id, ctx, b, None)
    if b["to"]["kind"] == "app":
        b["to"]["side"] = "test" if b["to"]["side"] == "production" else b["to"]["side"]   # a new feed writes to Test first
    item = await I.create(db, org_id, c.who, "feed", body.name, b)
    await db.commit()
    return I.full(item, "owner")


@router.put("/feeds/{feed_id}")
async def update_feed(org_id: uuid.UUID, feed_id: uuid.UUID, body: FeedIn, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _ctx(org_id, user, db)
    item, have = await I.get(db, org_id, feed_id, c.who, "editor", kind="feed")
    b = _clean_body(body.body)
    await _may_write(c, b, db, org_id)
    old = item.body or {}
    ctx = await R.context(db, org_id)
    _own_output_loop(ctx, b)
    if (old.get("from") or {}).get("record") != b["from"]["record"]:
        old = {**old, "seen": None}          # another source: what it holds is noted afresh
    _note_what_the_source_holds(org_id, ctx, b, old)
    if b["to"]["kind"] == "app" and b["to"]["side"] == "production" and not old.get("promoted"):
        b["to"]["side"] = (old.get("to") or {}).get("side") or "test"      # Production only by promoting
    b["promoted"] = bool(old.get("promoted")) and b["to"].get("side") == "production"
    await I.save(db, item, c.who, name=body.name, body=b)
    await db.commit()
    return I.full(item, have)


async def run_feed(db: AsyncSession, org_id: uuid.UUID, item: Any, *, by_user_id: Any, dry_run: bool) -> dict[str, Any]:
    """One run (or a try that writes nothing). Recorded as a run either way."""
    from models.data_studio import StudioRun, StudioSetAside

    ctx = await R.context(db, org_id)
    b = copy.deepcopy(item.body or {})
    owner = await R.reader_for_user(db, org_id, item.owner_id)
    run = StudioRun(org_id=org_id, item_id=item.id, kind="feed", side=(b.get("to") or {}).get("side") or "store",
                    dry_run=dry_run, started_by=by_user_id)
    db.add(run)
    await db.flush()

    async def finish(status: str, message: str, detail: dict | None = None) -> dict[str, Any]:
        run.status, run.message, run.detail = status, message, detail
        run.ended_at = dt.datetime.now(dt.timezone.utc)
        await I.event(db, org_id, item.id, "Data Studio", "feed_tried" if dry_run else "feed_ran", {"status": status})
        await db.commit()
        return {"run_id": str(run.id), "status": status, "message": message, "dry_run": dry_run,
                "new": run.rows_new, "changed": run.rows_changed, "removed": run.rows_removed,
                "set_aside": run.rows_set_aside, **(detail or {})}

    if b.get("paused"):
        return await finish("paused", "This feed is paused.")
    if (b.get("to") or {}).get("kind") == "app":
        settings = A.settings(await _org(db, org_id))
        if owner.who is None or not A.allowed_to(owner.who, settings, "writers"):
            b["paused"] = True
            item.body = b
            return await finish("paused", "Paused: the feed's owner can no longer write into apps. "
                                          "An owner or admin can take it over or turn it off.")
    # a feed runs as its owner and reads what its owner may: a dataset or file it fills holds no row they could not
    # see in a report. Rows missing from what they see are not missing, so such a feed never removes any.
    allowed = await R.slice_for(db, ctx, owner, _reads(b))
    partial = _restricted(ctx, allowed, b)
    if partial and (b.get("to") or {}).get("kind") == "app" and (b.get("to") or {}).get("remove_missing"):
        return await finish("failed", f"The feed's owner sees only some rows of {', '.join(partial)}, so it can't tell "
                                      "which rows are really missing. Turn off removing missing rows, or have someone "
                                      "who sees every row own the feed.")
    try:
        src = await asyncio.to_thread(_source_arrow, org_id, ctx, (b.get("from") or {}).get("record") or "", allowed)
        out, _ = await asyncio.to_thread(F.apply_steps, org_id, ctx.cat, src, b.get("steps") or [], allowed)
        run.rows_in = src.num_rows
        p = await asyncio.to_thread(F.plan, org_id, ctx.cat, b, out)
    except (F.FeedProblem, sources.SourceProblem) as exc:
        return await finish("failed", str(exc))
    for r in p["refused"][:5000]:
        db.add(StudioSetAside(run_id=run.id, row=r["row"], reason=r["reason"]))
    run.rows_set_aside = len(p["refused"])
    to = b.get("to") or {}
    if to.get("kind") == "outside":
        settings = A.settings(await _org(db, org_id))
        if owner.who is None or not A.is_data_owner(owner.who, settings):
            b["paused"] = True
            item.body = b
            return await finish("paused", "Paused: the feed's owner is no longer a data owner, and only data owners "
                                          "send rows out of Data Studio.")
        try:
            src, ad = await _destination(db, org_id, to)
            name = sources.out_name(to.get("table"))
        except (HTTPException, sources.SourceProblem) as exc:
            return await finish("failed", getattr(exc, "detail", None) or str(exc))
        if dry_run:
            run.rows_new = out.num_rows
            return await finish("done", f"Would replace {name} in {src.name} with {out.num_rows:,} rows.")
        from services.data_studio import datasets
        try:
            n = await asyncio.to_thread(ad.write, datasets.config(src), name, out)
        except sources.SourceProblem as exc:
            return await finish("failed", str(exc))
        run.rows_new = n
        return await finish("done", f"{n:,} rows written to {name} in {src.name}.")
    if to.get("kind") == "dataset":
        if dry_run:
            run.rows_new = out.num_rows
            return await finish("done", f"Would write {out.num_rows:,} rows to the dataset “{to.get('name')}”.")
        from services.data_studio import datasets
        sid = "feed_" + str(item.id).replace("-", "")[:8]
        table, _ = datasets.normalise(out, datasets.fields_of(out))
        store.write_table(org_id, sid, sources.slug(to.get("name") or "output"), table)
        b["output_fields"] = datasets.fields_of(out)
        item.body = b
        m = store.manifest(org_id)
        store.update_manifest(org_id, apps={**(m.get("apps") or {}),
                                             sid: {"source": "feed", "synced_at": dt.datetime.now().timestamp(),
                                                   "tables": {sources.slug(to.get("name") or "output"): {"rows": table.num_rows}}}})
        run.rows_new = table.num_rows
        return await finish("done", f"{table.num_rows:,} rows written to the dataset “{to.get('name')}”.")
    dest = ctx.cat.record(to.get("record") or "")
    workflows = F.workflows_that_fire(O_blueprint(ctx.projects.get(dest.app)) if dest else None, dest) if dest else {}
    if dry_run:
        run.rows_new, run.rows_changed, run.rows_removed = p["new"], p["changed"], p["removed"]
        return await finish("done", f"If it ran: {p['new']:,} new, {p['changed']:,} changed, {p['removed']:,} removed, "
                                    f"{len(p['refused']):,} refused. Nothing was written.",
                            {"workflows": workflows, "refused_rows": p["refused"][:20], **F.sample_changes(dest, p)})
    project = ctx.projects.get(dest.app)
    if project is None:
        return await finish("failed", "That app is not in this organisation any more.")
    try:
        done = await F.write(db, org_id, project, dest, to.get("side") or "test", owner.email, p, run)
    except F.FeedProblem as exc:
        return await finish("failed", str(exc))
    run.rows_new, run.rows_changed, run.rows_removed = done["new"], done["changed"], done["removed"]
    run.rows_set_aside += done["refused"]
    slices.forget(dest.app)
    side = {"test": "Test", "production": "Production", "preview": "the preview"}.get(to.get("side"), to.get("side"))
    return await finish("done", f"{done['new']:,} new, {done['changed']:,} changed, {done['removed']:,} removed in "
                                f"{project.name} ({side}); {run.rows_set_aside:,} set aside.", {"workflows": workflows})


async def _org(db: AsyncSession, org_id: uuid.UUID) -> Any:
    from models.org import Organization
    return await db.get(Organization, org_id)


class RunIn(BaseModel):
    dry_run: bool = False


@router.post("/feeds/{feed_id}/run")
async def run(org_id: uuid.UUID, feed_id: uuid.UUID, body: RunIn, user: PlatformUser = Depends(get_current_user),
              db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """"Try it" (nothing written) or run it now."""
    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, feed_id, c.who, "editor", kind="feed")
    if not body.dry_run:
        await _may_write(c, _clean_body(item.body or {}))
    return await run_feed(db, org_id, item, by_user_id=c.who.user_id, dry_run=body.dry_run)


@router.post("/feeds/{feed_id}/promote")
async def promote(org_id: uuid.UUID, feed_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Point a feed that ran well on Test at Production."""
    from sqlalchemy import select

    from models.data_studio import StudioRun

    c = await _ctx(org_id, user, db)
    item, have = await I.get(db, org_id, feed_id, c.who, "owner", kind="feed")
    await _may_write(c, _clean_body(item.body or {}))
    ok = (await db.execute(select(StudioRun).where(StudioRun.item_id == item.id, StudioRun.side == "test",
                                                   StudioRun.dry_run.is_(False), StudioRun.status == "done")
                           .limit(1))).scalar_one_or_none()
    if ok is None:
        raise HTTPException(status_code=409, detail="Run it on Test first, and check the result, before Production.")
    b = copy.deepcopy(item.body or {})
    b["to"]["side"], b["promoted"] = "production", True
    await I.save(db, item, c.who, body=b)
    await I.event(db, org_id, item.id, c.who.email, "feed_promoted")
    await db.commit()
    return I.full(item, have)


class FeedScheduleIn(BaseModel):
    every: dict[str, Any]


@router.post("/feeds/{feed_id}/schedule", status_code=201)
async def schedule(org_id: uuid.UUID, feed_id: uuid.UUID, body: FeedScheduleIn, user: PlatformUser = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """"Run every night at 2"."""
    from models.data_studio import StudioSchedule

    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, feed_id, c.who, "editor", kind="feed")
    every = S.clean(body.every)
    s = StudioSchedule(org_id=org_id, item_id=item.id, what="feed", every=every, deliver={}, created_by=c.who.user_id,
                       next_at=S.next_after(every, dt.datetime.now(dt.timezone.utc)))
    db.add(s)
    await db.commit()
    return {"id": str(s.id), "words": S.words(every), "next_at": s.next_at.isoformat()}


@router.post("/runs/{run_id}/undo")
async def undo(org_id: uuid.UUID, run_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
               db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Put back what a run changed (within 30 days)."""
    from models.data_studio import StudioItem, StudioRun

    c = await _ctx(org_id, user, db)
    run_ = await db.get(StudioRun, run_id)
    if run_ is None or run_.org_id != org_id or run_.kind != "feed" or run_.dry_run:
        raise HTTPException(status_code=404, detail="No such run to undo.")
    item, _ = await I.get(db, org_id, run_.item_id, c.who, "editor", kind="feed")
    if run_.undone_at is not None:
        raise HTTPException(status_code=409, detail="This run was already undone.")
    started = run_.started_at if run_.started_at.tzinfo else run_.started_at.replace(tzinfo=dt.timezone.utc)
    if dt.datetime.now(dt.timezone.utc) - started > dt.timedelta(days=30):
        raise HTTPException(status_code=409, detail="Runs can be undone for 30 days.")
    b = item.body or {}
    ctx = await R.context(db, org_id)
    dest = ctx.cat.record((b.get("to") or {}).get("record") or "")
    project = ctx.projects.get(dest.app) if dest else None
    if project is None:
        raise HTTPException(status_code=409, detail="This run wrote into a dataset; run the feed again instead.")
    owner = await R.reader_for_user(db, org_id, item.owner_id)
    try:
        out = await F.undo(db, org_id, project, run_.side or "test", owner.email, run_)
    except door.DoorShut as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    # Undone only when everything was put back: a run with rows left (changed
    # since by someone else) stays undoable, and says which.
    if not out["skipped"]:
        run_.undone_at = dt.datetime.now(dt.timezone.utc)
    await I.event(db, org_id, item.id, c.who.email, "feed_undone" if not out["skipped"] else "feed_partly_undone", out)
    slices.forget(dest.app)
    await db.commit()
    names = ", ".join(out["skipped"][:10])
    return {**out, "message": f"Put back {out['put_back']} change(s)." + (
        f" Not put back, because they were changed since: {names}." if out["skipped"] else "")}


# ── editing in place, from Explore ─────────────────────────────────────────

class CellIn(BaseModel):
    record: str
    id: str
    changes: dict[str, Any]


async def _writer_for(org_id: uuid.UUID, user: PlatformUser, db: AsyncSession, record_key: str):
    c = await _ctx(org_id, user, db)
    if not A.allowed_to(c.who, c.settings, "writers"):
        raise HTTPException(status_code=403, detail="Your organisation lets only its owners and admins change apps' records here.")
    ctx = await R.context(db, org_id)
    r = ctx.cat.record(record_key)
    if r is None or r.app.startswith(("src_", "feed_")):
        raise HTTPException(status_code=422, detail="Only an app's own records can be changed here.")
    project = ctx.projects.get(r.app)
    side = ((ctx.manifest.get("apps") or {}).get(r.app) or {}).get("source") or "preview"
    return c, ctx, r, project, side


def _refusal(got: dict[str, Any]) -> str:
    body = got.get("body")
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        return body["error"].get("message") or body["error"].get("code") or "refused"
    return f"answered {got.get('status')}"


@router.post("/explore/cell")
async def edit_cell(org_id: uuid.UUID, body: CellIn, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Change cells of one record, through the app, as the person: a refusal is the app's own words."""
    c, ctx, r, project, side = await _writer_for(org_id, user, db, body.record)
    changes = {k: v for k, v in body.changes.items() if r.field(k) and not r.field(k).sensitive and r.field(k).kind != "id"}
    if not changes:
        raise HTTPException(status_code=422, detail="Nothing here can be changed.")
    try:
        got = await door.call(db, project, side, op="update", email=c.who.email, entity=r.table, id=body.id, data=changes)
    except door.DoorShut as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if got.get("error") in ("no_account", "cannot_sign_in"):
        return {"ok": False, "message": got.get("message")}
    if int(got.get("status") or 500) >= 400:
        return {"ok": False, "message": f"{project.name}: {_refusal(got)}"}
    await asyncio.to_thread(_patch_copy, org_id, r, body.id, changes)
    await I.event(db, org_id, None, c.who.email, "cell_changed", {"record": r.key, "id": body.id, "fields": list(changes)})
    await db.commit()
    slices.forget(r.app)
    return {"ok": True, "message": "Saved in " + project.name + "."}


def _patch_copy(org_id: uuid.UUID, r: Any, row_id: str, changes: dict[str, Any]) -> None:
    """Show the saved change in the copy at once, rather than at the next refresh."""
    import pyarrow as pa
    if not store.has_table(org_id, r.app, r.table):
        return
    t = store.read_table(org_id, r.app, r.table)
    rows = t.to_pylist()
    for row in rows:
        if str(row.get("id")) == str(row_id):
            row.update({k: v for k, v in changes.items() if k in row})
    store.write_table(org_id, r.app, r.table, pa.Table.from_pylist(rows, schema=t.schema) if rows else t)


def _coerce(value: Any, kind: Any) -> Any:
    """One value from the app's answer, as the copy's column holds it (text → date, number → money…); nothing
    when it cannot be, never a wrong value."""
    import json

    import pyarrow as pa

    if value is None:
        return None
    try:
        if isinstance(value, (dict, list)):
            value = json.dumps(value)
        return pa.array([value]).cast(kind)[0].as_py()
    except (pa.ArrowException, ValueError, TypeError, OverflowError):
        return None


def _append_copy(org_id: uuid.UUID, r: Any, created: list[dict[str, Any]]) -> bool:
    """Show rows the app has just made in the copy at once, as `_patch_copy` does for a changed cell. Only the
    columns the copy keeps (never a sensitive one); False when it could not (the next refresh shows them)."""
    import pyarrow as pa

    if not created or not store.has_table(org_id, r.app, r.table):
        return False
    try:
        t = store.read_table(org_id, r.app, r.table)
        cols = {f.name: pa.array([_coerce(row.get(f.name), f.type) for row in created], type=f.type) for f in t.schema}
        store.write_table(org_id, r.app, r.table, pa.concat_tables([t, pa.table(cols, schema=t.schema)]))
        return True
    except (pa.ArrowException, OSError, ValueError, KeyError):
        logger.warning("[studio] could not add %d new row(s) of %s to the copy; the next refresh will", len(created), r.key)
        return False


class RowsIn(BaseModel):
    record: str
    rows: list[dict[str, Any]] = PField(max_length=500)


@router.post("/explore/rows")
async def add_rows(org_id: uuid.UUID, body: RowsIn, user: PlatformUser = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Add rows (typed or pasted), each through the app as the person; each refusal said on its row."""
    c, ctx, r, project, side = await _writer_for(org_id, user, db, body.record)
    results = []
    made: list[dict[str, Any]] = []
    for i, row in enumerate(body.rows):
        data = {k: v for k, v in row.items() if r.field(k) and not r.field(k).sensitive and r.field(k).kind != "id"}
        try:
            got = await door.call(db, project, side, op="create", email=c.who.email, entity=r.table, data=data)
        except door.DoorShut as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        ok = got.get("error") is None and int(got.get("status") or 500) < 400
        results.append({"row": i + 1, "ok": ok, "message": "Added." if ok else (got.get("message") or _refusal(got))})
        if ok and isinstance(got.get("body"), dict) and got["body"].get("id") is not None:
            made.append(got["body"])
    in_copy = await asyncio.to_thread(_append_copy, org_id, r, made) if made else False
    await I.event(db, org_id, None, c.who.email, "rows_added", {"record": r.key, "added": sum(x["ok"] for x in results)})
    await db.commit()
    slices.forget(r.app)
    added = sum(x["ok"] for x in results)
    return {"results": results, "added": added, "shown": in_copy or not added,
            "note": None if (in_copy or not added) else "Added in the app. It shows in reports after the next “Refresh data”."}


# ── changing many records at once (plan 2026-12-27, part 2) ─────────────────

class BulkIn(BaseModel):
    record: str
    ids: list[str] | None = PField(default=None, max_length=5000)
    where: list[dict[str, Any]] = PField(default_factory=list)
    set: dict[str, Any] = PField(default_factory=dict)
    remove: bool = False
    #: Every record of the kind (that the person may read), with no filter.
    every: bool = False
    #: How many records the person saw in the plan; when the records have changed since, they look again.
    expect: int | None = None


async def _bulk_plan(org_id: uuid.UUID, user: PlatformUser, db: AsyncSession, body: BulkIn):
    from services.data_studio import bulk as B

    c, ctx, r, project, side = await _writer_for(org_id, user, db, body.record)
    if project is None:
        raise HTTPException(status_code=409, detail="This app is not connected, so its records can't be changed here.")
    allowed = await R.slice_for(db, ctx, c.reader, [{"from": {"record": r.key}}])
    try:
        p = await asyncio.to_thread(B.plan, org_id, ctx.cat, r, ids=body.ids, where=body.where, set_=body.set,
                                    remove=body.remove, allowed=allowed, every=body.every)
    except (B.BulkProblem, Q.QueryProblem) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return c, r, project, side, p


def _shown(p: dict[str, Any], side: str) -> dict[str, Any]:
    return {**{k: v for k, v in p.items() if k != "rows"}, "side": side}


@router.post("/bulk/plan")
async def bulk_plan(org_id: uuid.UUID, body: BulkIn, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """What a change to many records would do, record by record. Nothing is written."""
    _, _, project, side, p = await _bulk_plan(org_id, user, db, body)
    return {**_shown(p, side), "app_name": project.name}


@router.post("/bulk/apply")
async def bulk_apply(org_id: uuid.UUID, body: BulkIn, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Make the change: each record through the app, as the person; kept so it can be undone."""
    from services.data_studio import bulk as B

    c, r, project, side, p = await _bulk_plan(org_id, user, db, body)
    if body.expect is not None and body.expect != p["count"]:
        raise HTTPException(status_code=409, detail=f"These records have changed since you looked: it is now {p['count']:,}, "
                                                    f"not {body.expect:,}. Look at the change again.")
    if not p["count"]:
        return {"run": None, "changed": 0, "removed": 0, "refused": 0, "reasons": [], "shown": True,
                "message": "Nothing to change: these records already say that."}
    try:
        out = await B.apply(db, org_id, project, r, side, c.who.email, p, c.who.user_id)
    except B.BulkProblem as exc:
        await db.commit()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await I.event(db, org_id, None, c.who.email, "bulk_changed", {"record": r.key, "run": out["run"], "words": out["message"],
                                                                 "refused": out["refused"]})
    await db.commit()
    slices.forget(r.app)
    return out


@router.get("/bulk/recent")
async def bulk_recent(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """The last changes made here: the person's own, or everyone's for an owner or admin."""
    from sqlalchemy import select

    from models.data_studio import StudioRun

    c = await _ctx(org_id, user, db)
    q = select(StudioRun).where(StudioRun.org_id == org_id, StudioRun.kind == "bulk").order_by(StudioRun.started_at.desc()).limit(20)
    if not c.who.is_admin:
        q = q.where(StudioRun.started_by == c.who.user_id)
    now = dt.datetime.now(dt.timezone.utc)
    out = []
    for run_ in (await db.execute(q)).scalars().all():
        started = run_.started_at if run_.started_at.tzinfo else run_.started_at.replace(tzinfo=dt.timezone.utc)
        out.append({"id": str(run_.id), "words": run_.message or (run_.detail or {}).get("words"), "status": run_.status,
                    "record": (run_.detail or {}).get("record"), "side": run_.side, "at": started.isoformat(),
                    "changed": run_.rows_changed, "removed": run_.rows_removed, "refused": run_.rows_set_aside,
                    "undone": run_.undone_at is not None,
                    "can_undo": run_.status == "done" and run_.undone_at is None and now - started <= dt.timedelta(days=30)
                                and (run_.rows_changed or run_.rows_removed) > 0})
    return {"changes": out}


@router.post("/bulk/{run_id}/undo")
async def bulk_undo(org_id: uuid.UUID, run_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Put back what one change did — never over a record someone has changed since; those are named."""
    from sqlalchemy import select

    from models.data_studio import StudioBatch, StudioRun
    from services.data_studio import bulk as B

    run_ = await db.get(StudioRun, run_id)
    if run_ is None or run_.org_id != org_id or run_.kind != "bulk":
        raise HTTPException(status_code=404, detail="No such change to undo.")
    c, ctx, r, project, _ = await _writer_for(org_id, user, db, (run_.detail or {}).get("record") or "")
    if run_.started_by != c.who.user_id and not c.who.is_admin:
        raise HTTPException(status_code=403, detail="Only whoever made this change, or an admin, can undo it.")
    if run_.undone_at is not None:
        raise HTTPException(status_code=409, detail="This change was already undone.")
    started = run_.started_at if run_.started_at.tzinfo else run_.started_at.replace(tzinfo=dt.timezone.utc)
    if dt.datetime.now(dt.timezone.utc) - started > dt.timedelta(days=30):
        raise HTTPException(status_code=409, detail="Changes can be undone for 30 days.")
    try:
        out = await F.undo(db, org_id, project, run_.side or "preview", c.who.email, run_)
    except door.DoorShut as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    batches = (await db.execute(select(StudioBatch).where(StudioBatch.run_id == run_.id))).scalars().all()
    back = {b.row_id: b.before or {} for b in batches if b.action == "changed" and b.row_id not in out["skipped"]}
    shown = await asyncio.to_thread(B.patch_copy, org_id, r, back, set()) if back else False
    if not out["skipped"]:
        run_.undone_at = dt.datetime.now(dt.timezone.utc)
    await I.event(db, org_id, None, c.who.email, "bulk_undone" if not out["skipped"] else "bulk_partly_undone",
                  {"run": str(run_.id), **out})
    await db.commit()
    slices.forget(r.app)
    names = ", ".join(out["skipped"][:10])
    removed_back = any(b.action == "removed" for b in batches)
    return {**out, "shown": shown and not removed_back, "message": f"Put back {out['put_back']:,} record(s)." + (
        f" Not put back, because they were changed since: {names}." if out["skipped"] else "") + (
        " Records added back show after the next “Refresh data”." if removed_back and out["put_back"] else "")}
