"""Data Studio's clock: scheduled exports go out, scheduled feeds run, alerts
are checked, and each organisation's copy is refreshed when it grows old.

Runs on the leading worker only (`services.leader`), once a minute. A
delivery that fails is tried again on the next tick, up to three times; then
the schedule's owner is told and the schedule waits for them.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time
import uuid
from typing import Any

from sqlalchemy import select

logger = logging.getLogger(__name__)

TICK_SECONDS = 60
#: A copy older than this is made again (minutes). An organisation may change it in its Studio settings.
REFRESH_MINUTES = 60
MAX_FAILURES = 3


async def emails_for(db: Any, org_id: uuid.UUID, principals: list[dict[str, str]]) -> set[str]:
    """The addresses a schedule's people, levels, roles and teams stand for."""
    from models.auth import PlatformUser
    from models.org import InviteStatus, OrgMember, OrgPerson, OrgPersonRole, TeamMember

    out: set[str] = set()
    for p in principals or []:
        kind, pid = p.get("principal_kind") or p.get("kind"), str(p.get("principal_id") or p.get("id") or "")
        try:
            if kind == "user":
                u = await db.get(PlatformUser, uuid.UUID(pid))
                if u:
                    out.add(u.email.lower())
            elif kind == "member_role":
                q = (select(PlatformUser.email).join(OrgMember, OrgMember.user_id == PlatformUser.id)
                     .where(OrgMember.org_id == org_id, OrgMember.invite_status == InviteStatus.accepted))
                if pid != "member":              # "member" is everyone in the organisation
                    q = q.where(OrgMember.role == pid)
                out |= {e.lower() for (e,) in (await db.execute(q)).all() if e}
            elif kind == "role":
                rows = await db.execute(select(OrgPerson.email).join(OrgPersonRole, OrgPersonRole.person_id == OrgPerson.id)
                                        .where(OrgPerson.org_id == org_id, OrgPersonRole.role_id == uuid.UUID(pid)))
                out |= {e.lower() for (e,) in rows.all() if e}
            elif kind == "team":
                rows = await db.execute(select(OrgPerson.email).join(TeamMember, TeamMember.person_id == OrgPerson.id)
                                        .where(OrgPerson.org_id == org_id, TeamMember.team_id == uuid.UUID(pid)))
                out |= {e.lower() for (e,) in rows.all() if e}
                rows = await db.execute(select(OrgPerson.email).where(OrgPerson.org_id == org_id,
                                                                      OrgPerson.team_id == uuid.UUID(pid)))
                out |= {e.lower() for (e,) in rows.all() if e}
        except (ValueError, TypeError):
            continue
    return {e for e in out if "@" in e}


async def deliver(db: Any, sched: Any) -> str:
    """Make the export and send it. Returns what happened, in words."""
    from models.data_studio import StudioItem
    from routers.data_studio import _filters_text
    from services import llm_client
    from services.data_studio import export as X
    from services.data_studio import items as I
    from services.data_studio import runner as R
    from services.email_service import send_with_files

    item = await db.get(StudioItem, sched.item_id)
    if item is None or item.deleted_at is not None:
        sched.enabled = False
        return "Stopped: what it sent was deleted."
    creator = await R.reader_for_user(db, sched.org_id, sched.created_by)
    if creator.who is None:
        # It goes out as the person who set it up, with only what they may see. Someone who is no longer in the
        # organisation (or never accepted) has no standing to send anything, so it stops, says why, and the
        # organisation's admins are told.
        from services.data_studio import alerts
        await alerts.stop(db, sched, "The person who set this up is no longer in the organisation. "
                                     "An owner or admin can schedule it again.", tell_admins=True)
        return sched.last_result
    result = await R.run_item(db, sched.org_id, item, viewer=creator)
    data = await asyncio.to_thread(X.make, sched.format or "pdf", item.name, result, who="Data Studio (scheduled)",
                                   fresh=result.get("fresh") or "", filters_text=_filters_text(result),
                                   complete=llm_client.complete if sched.format == "pptx" else None)
    to = set((sched.deliver or {}).get("emails") or []) | await emails_for(db, sched.org_id, (sched.deliver or {}).get("principals") or [])
    if not to:
        return "Nobody to send it to."
    sent = 0
    for email in sorted(to):
        ok = await send_with_files(email, f"{item.name} — {dt.date.today():%d %b %Y}",
                                   f"<p>Your scheduled {X.filename(item.name, sched.format)} from Data Studio is attached.</p>"
                                   f"<p style='color:#666'>{result.get('fresh') or ''}</p>",
                                   [(X.filename(item.name, sched.format), data, X.FORMATS[sched.format].split(";")[0])])
        sent += 1 if ok else 0
    await I.event(db, sched.org_id, item.id, "Data Studio", "scheduled_sent", {"to": len(to), "sent": sent})
    if sent < len(to):
        raise RuntimeError(f"Sent to {sent} of {len(to)}.")
    return f"Sent to {sent} {'person' if sent == 1 else 'people'}."


async def due_schedules() -> None:
    from database import async_session
    from models.data_studio import StudioSchedule
    from services.data_studio import alerts
    from services.data_studio import schedules as S

    now = dt.datetime.now(dt.timezone.utc)
    async with async_session() as db:
        due = (await db.execute(select(StudioSchedule).where(StudioSchedule.enabled.is_(True),
                                                             StudioSchedule.next_at <= now).limit(20))).scalars().all()
        for sched in due:
            try:
                if sched.what == "alert":
                    got = await alerts.check(db, sched, now=now)
                    if not got.get("skipped") and sched.enabled:
                        sched.failures = 0
                    sched.next_at = alerts.next_check(sched.every, now)
                    sched.last_at = now if not got.get("skipped") else sched.last_at
                    await db.commit()
                    continue
                if sched.what == "feed":
                    from services.data_studio import feeds
                    sched.last_result = await feeds.run_scheduled(db, sched)
                else:
                    sched.last_result = await deliver(db, sched)
                sched.failures = 0
                sched.next_at = S.next_after(sched.every, now)
            except Exception as exc:  # noqa: BLE001 — said on the schedule, tried again
                logger.warning("[studio] schedule %s failed: %s", sched.id, exc)
                sched.failures = (sched.failures or 0) + 1
                sched.last_result = f"Failed: {str(exc)[:200]}"
                if sched.failures >= MAX_FAILURES:
                    await alerts.stop(db, sched, f"It failed three times in a row; the last time: {str(exc)[:200]}")
                else:
                    sched.next_at = now + dt.timedelta(minutes=5 * sched.failures)
            sched.last_at = now
            await db.commit()


async def old_copies() -> None:
    """Refresh each organisation's copy once it is older than its refresh interval."""
    from database import async_session
    from models.org import Organization
    from routers.data_studio import start_copy
    from services.data_studio import store
    from services.features import is_enabled

    root = store.root()
    if not root.is_dir():
        return
    async with async_session() as db:
        for d in root.iterdir():
            try:
                org_id = uuid.UUID(d.name)
            except ValueError:
                continue
            m = store.manifest(org_id)
            org = await db.get(Organization, org_id)
            if org is None or org.is_removed or not await is_enabled(db, org_id, "data_studio"):
                continue
            minutes = int(((org.settings or {}).get("studio") or {}).get("refresh_minutes") or REFRESH_MINUTES)
            last = float(m.get("finished_at") or 0)
            if m.get("state") != "copying" and time.time() - last > minutes * 60:
                start_copy(org_id)


async def watch_forever() -> None:
    while True:
        from services.data_studio import tools
        for step in (due_schedules, old_copies, tools.after_copy):
            try:
                await step()
            except Exception:  # noqa: BLE001 — the clock keeps ticking
                logger.exception("[studio] clock step %s failed", step.__name__)
        await asyncio.sleep(TICK_SECONDS)
