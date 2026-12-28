"""Data Studio's alerts, the schedules' own page, and Health (plan 2026-12-22-data-studio-bi.md, part 3).

Under /api/orgs/{org_id}/studio. An alert is a schedule (`what = "alert"`) on a report, a board tile or an agreed Term.
Telling only yourself needs to be able to open it; telling others needs to be its editor, as a scheduled export does,
since they read the number as you see it. Any schedule — export, feed or alert — can be edited, paused, snoozed and
turned back on by whoever set it up, an editor of what it is on, or a data owner. Health is for data owners.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from pydantic import Field as PField
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from routers.data_studio import _ctx
from services.data_studio import access as A
from services.data_studio import alerts as AL
from services.data_studio import items as I
from services.data_studio import query as Q
from services.data_studio import runner as R
from services.data_studio import schedules as S
from services.features import feature_gate

router = APIRouter(prefix="/api/orgs/{org_id}/studio", tags=["data-studio-alerts"],
                   dependencies=[Depends(feature_gate("data_studio"))])


class AlertIn(BaseModel):
    when: dict[str, Any]
    tile: str | None = None
    measure: str | None = None
    check: str = "after_copy"
    every: dict[str, Any] | None = None           # the hour, for a daily check
    repeat: str = "once"
    email: bool = True
    channels: list[str] = PField(default_factory=list)
    recipients: list[str] = PField(default_factory=list)                 # emails
    share_with: list[dict[str, str]] = PField(default_factory=list)      # people, roles, teams


def _just_me(c: Any, emails: list[str], principals: list[dict[str, str]]) -> bool:
    mine = {("user", str(c.who.user_id))}
    return all(e == c.who.email for e in emails) and all(
        ((p.get("principal_kind") or p.get("kind")), str(p.get("principal_id") or p.get("id"))) in mine for p in principals)


async def _reports(db: AsyncSession, org_id: uuid.UUID, item: Any) -> dict[str, dict[str, Any]]:
    return await R.reports_of(db, org_id, item.body or {}) if item.kind == "board" else {}


@router.post("/items/{item_id}/alerts", status_code=201)
async def add_alert(org_id: uuid.UUID, item_id: uuid.UUID, body: AlertIn, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """"Tell me when open claims go above 50"."""
    from models.data_studio import StudioSchedule

    c = await _ctx(org_id, user, db)
    emails = sorted({e.strip().lower() for e in body.recipients if "@" in (e or "")})
    principals = body.share_with[:20]
    if not emails and not principals:
        emails = [c.who.email]
    item, _ = await I.get(db, org_id, item_id, c.who, "viewer" if _just_me(c, emails, principals) else "editor")
    ctx = await R.context(db, org_id)
    try:
        rule = AL.clean(ctx.cat, item, body.model_dump(), reports=await _reports(db, org_id, item))
    except (AL.AlertProblem, Q.QueryProblem) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await _channels_are_the_orgs(db, org_id, rule["channels"])
    every = AL.every_for(rule["check"], body.every)
    now = dt.datetime.now(dt.timezone.utc)
    sched = StudioSchedule(org_id=org_id, item_id=item.id, what="alert", every=every, format=None,
                           deliver={"emails": emails, "principals": principals}, enabled=True, created_by=c.who.user_id,
                           rule=rule, next_at=now if rule["check"] == "after_copy" else AL.next_check(every, now))
    db.add(sched)
    await I.event(db, org_id, item.id, c.who.email, "alert_made", {"name": rule["watch"]["name"], "rule": AL.words(rule)})
    await db.commit()
    return AL.view(sched, item)


async def _channels_are_the_orgs(db: AsyncSession, org_id: uuid.UUID, ids: list[str]) -> None:
    from services.connections import store as CS
    from services.connections.builtin import CHANNEL_HOSTS
    for cid in ids:
        try:
            row = await CS.get(db, org_id, cid)
        except Exception:  # noqa: BLE001
            raise HTTPException(status_code=422, detail="That channel is not one of your organisation's connections.") from None
        if row.connector not in CHANNEL_HOSTS:
            raise HTTPException(status_code=422, detail="That connection is not a Teams or Slack channel.")


@router.get("/channels")
async def channels(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    """The organisation's Teams and Slack channel connections an alert can post into (names only)."""
    from services.connections import store as CS
    from services.connections.builtin import CHANNEL_HOSTS
    await _ctx(org_id, user, db)
    rows = await CS.list_for_org(db, org_id)
    return [{"id": str(r.id), "label": r.label, "kind": r.connector, "ready": CS.has_keys(r, "live")}
            for r in rows if r.connector in CHANNEL_HOSTS]


async def _visible(db: AsyncSession, c: Any, org_id: uuid.UUID, scheds: list[Any]) -> list[tuple[Any, Any]]:
    """The schedules a person may see: their own, those that tell them, and — for a data owner — all."""
    from models.data_studio import StudioItem
    owner = A.is_data_owner(c.who, c.settings)
    items = {}
    ids = {s.item_id for s in scheds}
    if ids:
        items = {i.id: i for i in (await db.execute(select(StudioItem).where(StudioItem.id.in_(ids)))).scalars().all()}
    out = []
    for s in scheds:
        if owner or s.created_by == c.who.user_id or c.who.email in await AL.recipients(db, s):
            out.append((s, items.get(s.item_id)))
    return out


@router.get("/alerts")
async def list_alerts(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    from models.data_studio import StudioSchedule
    c = await _ctx(org_id, user, db)
    rows = (await db.execute(select(StudioSchedule).where(StudioSchedule.org_id == org_id, StudioSchedule.what == "alert")
                             .order_by(StudioSchedule.created_at.desc()))).scalars().all()
    return {"alerts": [AL.view(s, i) for s, i in await _visible(db, c, org_id, list(rows))],
            "is_data_owner": A.is_data_owner(c.who, c.settings)}


@router.get("/items/{item_id}/alerts")
async def item_alerts(org_id: uuid.UUID, item_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    from models.data_studio import StudioSchedule
    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, item_id, c.who)
    rows = (await db.execute(select(StudioSchedule).where(StudioSchedule.item_id == item.id,
                                                          StudioSchedule.what == "alert"))).scalars().all()
    return [AL.view(s, i) for s, i in await _visible(db, c, org_id, list(rows))]


async def _schedule_for_change(db: AsyncSession, c: Any, org_id: uuid.UUID, schedule_id: uuid.UUID) -> tuple[Any, Any]:
    from models.data_studio import StudioItem, StudioSchedule
    s = await db.get(StudioSchedule, schedule_id)
    if s is None or s.org_id != org_id:
        raise HTTPException(status_code=404, detail="No such schedule.")
    item = await db.get(StudioItem, s.item_id)
    if s.created_by == c.who.user_id or A.is_data_owner(c.who, c.settings):
        return s, item
    if item is not None and item.deleted_at is None:
        try:
            await I.get(db, org_id, item.id, c.who, "editor")
            return s, item
        except HTTPException:
            pass
    raise HTTPException(status_code=403, detail="Only the person who set this up, an editor of what it is on, or a data "
                                                "owner can change it.")


class ScheduleChange(BaseModel):
    enabled: bool | None = None
    #: "day" | "week" | "off"
    snooze: str | None = None
    every: dict[str, Any] | None = None
    check: str | None = None
    when: dict[str, Any] | None = None
    repeat: str | None = None
    email: bool | None = None
    channels: list[str] | None = None
    recipients: list[str] | None = None
    share_with: list[dict[str, str]] | None = None
    format: str | None = None


@router.patch("/schedules/{schedule_id}")
async def change_schedule(org_id: uuid.UUID, schedule_id: uuid.UUID, body: ScheduleChange,
                          user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Edit, pause, snooze or turn back on any schedule: an export, a feed or an alert."""
    from services.data_studio import export as X
    c = await _ctx(org_id, user, db)
    s, item = await _schedule_for_change(db, c, org_id, schedule_id)
    now = dt.datetime.now(dt.timezone.utc)
    said: dict[str, Any] = {}
    if body.recipients is not None or body.share_with is not None:
        emails = sorted({e.strip().lower() for e in (body.recipients if body.recipients is not None
                                                      else (s.deliver or {}).get("emails") or []) if "@" in (e or "")})
        principals = (body.share_with if body.share_with is not None else (s.deliver or {}).get("principals") or [])[:20]
        if not emails and not principals:
            raise HTTPException(status_code=422, detail="Say who is told.")
        if not _just_me(c, emails, principals) and item is not None:
            await I.get(db, org_id, item.id, c.who, "editor")
        s.deliver = {**(s.deliver or {}), "emails": emails, "principals": principals}
        said["who"] = len(emails) + len(principals)
    if body.format is not None:
        if s.what != "export" or body.format not in X.FORMATS:
            raise HTTPException(status_code=422, detail="Only an export has a format: pdf, png, xlsx, csv or pptx.")
        s.format = body.format
    if s.what == "alert" and any(v is not None for v in (body.when, body.repeat, body.email, body.channels, body.check)):
        rule = dict(s.rule or {})
        raw = {"when": body.when or rule.get("when"), "tile": (rule.get("watch") or {}).get("tile"),
               "measure": (rule.get("watch") or {}).get("measure"), "check": body.check or rule.get("check"),
               "repeat": body.repeat or rule.get("repeat"),
               "email": rule.get("email", True) if body.email is None else body.email,
               "channels": rule.get("channels") if body.channels is None else body.channels}
        if item is None or item.deleted_at is not None:
            raise HTTPException(status_code=422, detail="What it watched was deleted.")
        ctx = await R.context(db, org_id)
        try:
            new = AL.clean(ctx.cat, item, raw, reports=await _reports(db, org_id, item))
        except (AL.AlertProblem, Q.QueryProblem) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await _channels_are_the_orgs(db, org_id, new["channels"])
        if new["when"] != rule.get("when"):
            s.state = None              # a new rule starts from a fresh check
        s.rule = {**new, **({"last": rule["last"]} if rule.get("last") else {})}
        if body.check is not None or body.every is not None:
            s.every = AL.every_for(new["check"], body.every or s.every)
            s.next_at = now if new["check"] == "after_copy" else AL.next_check(s.every, now)
        said["rule"] = AL.words(s.rule)
    elif body.every is not None:
        s.every = S.clean(body.every)
        s.next_at = S.next_after(s.every, now)
        said["every"] = S.words(s.every)
    if body.snooze is not None:
        if body.snooze == "off":
            s.snoozed_until = None
        elif body.snooze in AL.SNOOZE:
            s.snoozed_until = now + AL.SNOOZE[body.snooze]
        else:
            raise HTTPException(status_code=422, detail="Snooze for a day or a week.")
        said["snooze"] = body.snooze
    if body.enabled is not None and body.enabled != s.enabled:
        s.enabled = body.enabled
        if body.enabled:
            # Turned back on: it starts again from now, its count of failures cleared and its reason for stopping gone.
            s.failures, s.stopped_why = 0, None
            s.next_at = now if (s.every or {}).get("kind") == "after_copy" else (
                AL.next_check(s.every, now) if s.what == "alert" else S.next_after(s.every, now))
            s.last_result = (s.last_result or "") if s.last_result and not s.last_result.startswith("Stopped") else None
        said["enabled"] = body.enabled
    await I.event(db, org_id, s.item_id, c.who.email, "schedule_changed", {"what": s.what, **{k: str(v)[:120] for k, v in said.items()}})
    await db.commit()
    return AL.view(s, item)


@router.delete("/schedules/{schedule_id}", status_code=204)
async def delete_schedule(org_id: uuid.UUID, schedule_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)) -> Response:
    c = await _ctx(org_id, user, db)
    s, _ = await _schedule_for_change(db, c, org_id, schedule_id)
    await I.event(db, org_id, s.item_id, c.who.email, "schedule_removed", {"what": s.what})
    await db.delete(s)
    await db.commit()
    return Response(status_code=204)


@router.post("/alerts/{schedule_id}/check")
async def check_now(org_id: uuid.UUID, schedule_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """The number now, and whether the alert would fire — nobody is told and nothing is kept."""
    c = await _ctx(org_id, user, db)
    s, _ = await _schedule_for_change(db, c, org_id, schedule_id)
    if s.what != "alert":
        raise HTTPException(status_code=404, detail="That is not an alert.")
    try:
        return await AL.check(db, s, tell=False)
    except (AL.AlertProblem, Q.QueryProblem) as exc:
        return {"state": None, "said": str(exc)}


@router.get("/alerts/{schedule_id}/history")
async def alert_history(org_id: uuid.UUID, schedule_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    from models.data_studio import StudioRun, StudioSchedule
    c = await _ctx(org_id, user, db)
    s = await db.get(StudioSchedule, schedule_id)
    if s is None or s.org_id != org_id or not await _visible(db, c, org_id, [s]):
        raise HTTPException(status_code=404, detail="No such alert.")
    runs = (await db.execute(select(StudioRun).where(StudioRun.org_id == org_id, StudioRun.kind == "alert",
                                                     StudioRun.item_id == s.item_id)
                             .order_by(StudioRun.started_at.desc()).limit(200))).scalars().all()
    return [{"at": r.started_at.isoformat() if r.started_at else None, "state": r.status, "said": r.message,
             "value": (r.detail or {}).get("value"), "told": (r.detail or {}).get("told"), "snoozed": (r.detail or {}).get("snoozed")}
            for r in runs if (r.detail or {}).get("schedule") == str(s.id)][:50]


# ── Health ─────────────────────────────────────────────────────────────────

def _ago(ts: float | None) -> str | None:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat() if ts else None


def _ask_spend(org_id: uuid.UUID) -> dict[str, Any]:
    from services import spending
    from services.build_usage import read_ledger
    start, end = spending.period_bounds("month")
    rows = [r for r in spending.of_scope(spending.within(read_ledger(), start, end), org=str(org_id))
            if str(r.get("agent") or "").startswith("data_studio")]
    return {"usd": round(sum(spending.cost_of(r) for r in rows), 4), "calls": len(rows)}


@router.get("/health")
async def health(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                 db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """For data owners: each app's copy, each source and feed, every schedule and alert, Ask's spend this month, and
    which boards are used."""
    from models.data_studio import StudioEvent, StudioItem, StudioRun, StudioSchedule
    from services.data_studio import store

    c = await _ctx(org_id, user, db)
    if not A.is_data_owner(c.who, c.settings):
        raise HTTPException(status_code=403, detail="Health is for the organisation's data owners.")
    ctx = await R.context(db, org_id)
    m = store.manifest(org_id)
    apps = []
    for short_id, a in sorted((m.get("apps") or {}).items()):
        p = ctx.projects.get(short_id)
        tables = a.get("tables") or {}
        apps.append({"short_id": short_id, "name": getattr(p, "name", short_id), "copied_at": _ago(a.get("synced_at")),
                     "from": a.get("source"), "rows": sum(int(t.get("rows") or 0) for t in tables.values()),
                     "tables": len(tables), "failed": [{"table": k, "said": t["error"]} for k, t in tables.items() if t.get("error")],
                     "error": a.get("error")})
    minutes = int(c.settings.get("refresh_minutes") or 60)
    copy = {"state": m.get("state"), "finished_at": _ago(m.get("finished_at")), "refresh_minutes": minutes,
            "old": bool(m.get("finished_at")) and time.time() - float(m["finished_at"]) > minutes * 60 * 2}
    items = (await db.execute(select(StudioItem).where(StudioItem.org_id == org_id, StudioItem.deleted_at.is_(None),
                                                       StudioItem.kind.in_(("source", "feed", "board", "report")))))
    items = list(items.scalars().all())
    by_id = {i.id: i for i in items}
    runs: dict[uuid.UUID, Any] = {}
    for r in (await db.execute(select(StudioRun).where(StudioRun.org_id == org_id, StudioRun.kind.in_(("refresh", "feed")))
                               .order_by(StudioRun.started_at.desc()).limit(500))).scalars().all():
        if r.item_id and r.item_id not in runs:
            runs[r.item_id] = r
    # A try writes nothing, and is said to be one: Health showed "done · 8 rows" for a feed that had
    # only been tried, counting the rows it read rather than the 6 it would write (2026-12-23).
    feeds = [{"id": str(i.id), "name": i.name, "kind": i.kind,
              "last": None if i.id not in runs else {"status": runs[i.id].status, "at": runs[i.id].ended_at.isoformat() if runs[i.id].ended_at else None,
                                                     "dry_run": bool(runs[i.id].dry_run), "rows_in": runs[i.id].rows_in,
                                                     "rows_written": runs[i.id].rows_new + runs[i.id].rows_changed + runs[i.id].rows_removed,
                                                     "set_aside": runs[i.id].rows_set_aside, "said": runs[i.id].message}}
             for i in items if i.kind in ("source", "feed")]
    scheds = (await db.execute(select(StudioSchedule).where(StudioSchedule.org_id == org_id)
                               .order_by(StudioSchedule.created_at.desc()))).scalars().all()
    missing = [s.item_id for s in scheds if s.item_id not in by_id]
    if missing:
        for i in (await db.execute(select(StudioItem).where(StudioItem.id.in_(missing)))).scalars().all():
            by_id[i.id] = i
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)
    opened = dict((await db.execute(select(StudioEvent.item_id, func.count()).where(
        StudioEvent.org_id == org_id, StudioEvent.action.in_(I.OPENED), StudioEvent.at >= since)
        .group_by(StudioEvent.item_id))).all())
    boards = sorted(({"id": str(i.id), "name": i.name, "opens_30d": int(opened.get(i.id) or 0),
                      "created_at": i.created_at.isoformat() if i.created_at else None} for i in items if i.kind == "board"),
                    key=lambda b: -b["opens_30d"])
    return {"copy": copy, "apps": apps, "feeds": feeds,
            "schedules": [AL.view(s, by_id.get(s.item_id)) for s in scheds],
            "ask": await asyncio.to_thread(_ask_spend, org_id),
            "boards": {"most": boards[:5], "unused": [b for b in boards if not b["opens_30d"]][:10]}}
