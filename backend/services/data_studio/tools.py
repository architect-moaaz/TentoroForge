"""Outside BI tools, managed from Data Studio (plan 2026-12-22-data-studio-bi.md §6.2, phase 6). Power BI first.

Which semantic models refresh after each Studio copy is kept per connection in the organisation's settings
(`settings["studio_tools"][<connection id>]`: models, who chose them, the copy last acted on). The leader clock:

- after a new copy, asks Power BI to refresh each chosen model (a run of kind "powerbi", "running");
- on later ticks, reads how each running refresh went: done, or failed — then whoever chose the model is told, in
  Forge and by email (the organisation's owners and admins when that person has left);
- one Power BI refresh at a time per model: a model still refreshing is not asked again.

Health shows each model's last run.
"""
from __future__ import annotations

import datetime as dt
import logging
import uuid
from typing import Any

from sqlalchemy import select

logger = logging.getLogger(__name__)

KIND = "powerbi"
MAX_MODELS = 20
#: A refresh still "running" after this long is called failed (Power BI's own limit is 2 hours on shared capacity).
GIVE_UP = dt.timedelta(hours=5)


def config_of(org: Any) -> dict[str, dict[str, Any]]:
    return dict(((getattr(org, "settings", None) or {}).get("studio_tools") or {}))


def set_config(org: Any, connection_id: str, value: dict[str, Any] | None) -> None:
    tools = config_of(org)
    if value is None:
        tools.pop(connection_id, None)
    else:
        tools[connection_id] = value
    org.settings = {**(org.settings or {}), "studio_tools": tools}


async def connection(db: Any, org_id: Any, connection_id: str) -> tuple[Any, dict[str, str]]:
    """The organisation's Power BI connection and its live keys; ValueError saying why when there isn't one."""
    from services.connections import store as S
    try:
        row = await S.get(db, org_id, uuid.UUID(str(connection_id)))
    except Exception:  # noqa: BLE001 — not there, not theirs, or not an id: all the same to the caller
        raise ValueError("That Power BI connection was removed.") from None
    if row.connector != "powerbi":
        raise ValueError("That connection is not Power BI.")
    keys = await S.keys_of(db, row, "live")
    if not keys:
        raise ValueError("The Power BI connection has no Live keys yet: add them in Connections.")
    return row, keys


async def fill_powerbi_tiles(db: Any, org_id: Any, tiles: list[dict[str, Any]]) -> None:
    """A Power BI tile's address (its secure embed), or why it can't be shown."""
    from services.data_studio import powerbi as P

    keys_by: dict[str, dict[str, str] | str] = {}
    for t in tiles:
        if t.get("kind") != "powerbi":
            continue
        cid = str(t.get("connection") or "")
        if cid not in keys_by:
            try:
                keys_by[cid] = (await connection(db, org_id, cid))[1]
            except ValueError as exc:
                keys_by[cid] = str(exc)
        got = keys_by[cid]
        if isinstance(got, str):
            t["error"] = got
        elif not t.get("report"):
            t["error"] = "Pick the Power BI report this tile shows."
        else:
            t["embed_url"] = P.embed_url(got, str(t["report"]))
            t["how"] = "Shown by Power BI: sign in to Power BI to see it, with what Power BI lets you see."


async def start_refresh(db: Any, org_id: Any, connection_id: str, model: dict[str, Any], keys: dict[str, str],
                        *, by: Any = None, why: str = "after_copy") -> Any:
    """Ask Power BI to refresh one model; the run that follows it."""
    from models.data_studio import StudioRun
    from services.data_studio import powerbi as P

    run = StudioRun(org_id=org_id, kind=KIND, status="running", started_by=by,
                    detail={"connection": connection_id, "model": model["id"], "name": model.get("name"), "why": why})
    db.add(run)
    try:
        await P.refresh(keys, str(model["id"]))
        run.message = f"Asked Power BI to refresh “{model.get('name') or model['id']}”."
    except P.PowerBIProblem as exc:
        run.status, run.message = "failed", str(exc)
        run.ended_at = dt.datetime.now(dt.timezone.utc)
    await db.flush()
    return run


async def tell(db: Any, org_id: Any, user_id: Any, title: str, text: str, link: str) -> None:
    """In Forge and by email: the person, or — when they are no longer in the organisation — its owners and admins."""
    from config import FORGE_PUBLIC_URL
    from models.auth import PlatformUser
    from models.org import InviteStatus, OrgMember, OrgMemberRole
    from services.notification_service import NotificationService

    members = (await db.execute(select(OrgMember).where(OrgMember.org_id == org_id,
                                                        OrgMember.invite_status == InviteStatus.accepted))).scalars().all()
    ids = [m.user_id for m in members if user_id is not None and str(m.user_id) == str(user_id)]
    if not ids:
        ids = [m.user_id for m in members if m.role in (OrgMemberRole.owner, OrgMemberRole.admin)]
    svc = NotificationService(db)
    for uid in ids:
        try:
            await svc.create(uid, "studio_tool", title, text, link=link, metadata={"tool": KIND})
        except Exception:  # noqa: BLE001 — one person's notice failing does not stop the others
            logger.warning("[studio] could not notify %s", uid, exc_info=True)
        u = await db.get(PlatformUser, uid)
        if u is not None and u.email:
            try:
                from html import escape

                from services.email_service import send_with_files
                await send_with_files(u.email, title, f"<p>{escape(text)}</p><p><a href='{FORGE_PUBLIC_URL}{link}'>Open Data Studio's Health</a></p>", [])
            except Exception:  # noqa: BLE001
                logger.warning("[studio] could not email %s", u.email, exc_info=True)


async def follow(db: Any, run: Any, keys: dict[str, str], now: dt.datetime | None = None) -> None:
    """How a running refresh went, read from Power BI; a failure is told once."""
    from services.data_studio import powerbi as P

    now = now or dt.datetime.now(dt.timezone.utc)
    d = run.detail or {}
    try:
        last = await P.last_refresh(keys, str(d.get("model")))
    except P.PowerBIProblem as exc:
        last = {"status": "Unknown", "said": str(exc)}
    status = (last or {}).get("status")
    started = run.started_at if run.started_at.tzinfo else run.started_at.replace(tzinfo=dt.timezone.utc)
    if status == "Completed":
        run.status, run.message, run.ended_at = "done", f"“{d.get('name')}” refreshed in Power BI.", now
        return
    if status in ("Failed", "Cancelled", "Disabled") or now - started > GIVE_UP:
        said = (last or {}).get("said") or ("it was still not done after five hours" if status not in ("Failed", "Cancelled", "Disabled")
                                            else status.lower())
        run.status, run.ended_at = "failed", now
        run.message = f"Power BI could not refresh “{d.get('name')}”: {said}"
        cfg = (config_of(await _org(db, run.org_id)).get(str(d.get("connection"))) or {})
        await tell(db, run.org_id, cfg.get("set_by"), f"Power BI did not refresh “{d.get('name')}”", run.message,
                   f"/org/{run.org_id}/data-studio/health")


async def _org(db: Any, org_id: Any) -> Any:
    from models.org import Organization
    return await db.get(Organization, org_id)


async def after_copy() -> None:
    """The clock's step: refresh the chosen models after a new copy, and follow refreshes already asked for."""
    from database import async_session
    from models.data_studio import StudioRun
    from models.org import Organization
    from services.data_studio import store

    async with async_session() as db:
        running = (await db.execute(select(StudioRun).where(StudioRun.kind == KIND, StudioRun.status == "running")
                                    .limit(100))).scalars().all()
        keys_cache: dict[tuple[str, str], dict[str, str] | None] = {}
        busy: set[tuple[str, str]] = set()
        for run in running:
            d = run.detail or {}
            k = (str(run.org_id), str(d.get("connection")))
            if k not in keys_cache:
                try:
                    keys_cache[k] = (await connection(db, run.org_id, k[1]))[1]
                except ValueError:
                    keys_cache[k] = None
            if keys_cache[k] is None:
                run.status, run.message = "failed", "Its Power BI connection was removed or has no keys."
                run.ended_at = dt.datetime.now(dt.timezone.utc)
                continue
            await follow(db, run, keys_cache[k])
            if run.status == "running":
                busy.add((k[1], str(d.get("model"))))
        await db.commit()

        root = store.root()
        for d in (root.iterdir() if root.is_dir() else ()):
            try:
                org = await db.get(Organization, uuid.UUID(d.name))
            except ValueError:
                continue
            tools = config_of(org) if org is not None and not org.is_removed else {}
            if not tools:
                continue
            finished = float(store.manifest(org.id).get("finished_at") or 0)
            changed = False
            for cid, cfg in tools.items():
                models = cfg.get("models") or []
                if not models or finished <= float(cfg.get("seen_copy") or 0):
                    continue
                try:
                    _, keys = await connection(db, org.id, cid)
                except ValueError as exc:
                    logger.info("[studio] Power BI refresh for %s skipped: %s", org.id, exc)
                    continue
                for m in models[:MAX_MODELS]:
                    if (cid, str(m.get("id"))) in busy:
                        continue
                    run = await start_refresh(db, org.id, cid, m, keys)
                    if run.status == "failed":
                        await tell(db, org.id, cfg.get("set_by"), f"Power BI did not refresh “{m.get('name')}”", run.message,
                                   f"/org/{org.id}/data-studio/health")
                tools[cid] = {**cfg, "seen_copy": finished}
                changed = True
            if changed:
                org.settings = {**(org.settings or {}), "studio_tools": tools}
            await db.commit()


async def last_runs(db: Any, org_id: Any) -> list[dict[str, Any]]:
    """Each model's latest run, for Health and the Tools page."""
    from models.data_studio import StudioRun
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for r in (await db.execute(select(StudioRun).where(StudioRun.org_id == org_id, StudioRun.kind == KIND)
                               .order_by(StudioRun.started_at.desc()).limit(200))).scalars().all():
        d = r.detail or {}
        k = (str(d.get("connection")), str(d.get("model")))
        if k not in out:
            out[k] = {"connection": k[0], "model": k[1], "name": d.get("name"), "status": r.status, "said": r.message,
                      "started_at": r.started_at.isoformat() if r.started_at else None,
                      "ended_at": r.ended_at.isoformat() if r.ended_at else None, "why": d.get("why")}
    return list(out.values())
