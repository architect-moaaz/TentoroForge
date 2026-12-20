"""Health: every connection is tested daily, after each publish of an app that uses it, and after an address
change; when one stops working its card turns red and the organisation's admins are emailed the reason and the fix.

Testing one side (`test_side`) is the same call the Test button makes (`checks.run`): what is said on the card is
what was proven. A provider sign-in renewed during a test is kept, so the next one starts from it.
An alert goes once, when a side goes from working (or never tested) to failing, not every day it stays failing.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from services.connections import connectors as C

logger = logging.getLogger(__name__)

#: How often the watch looks; each connection is tested when its last test is older than `DAILY`.
INTERVAL_S = 15 * 60
DAILY = timedelta(hours=24)


def connections_url(org_id: Any) -> str:
    """The Connections page, on the address invitations use (the platform's public frontend)."""
    import os

    from services.invites import PUBLIC_URL_ENV
    base = str(os.environ.get(PUBLIC_URL_ENV) or "").strip().rstrip("/")
    return f"{base}/org/{org_id}/settings/connections"


async def admin_emails(db: Any, org_id: Any) -> list[str]:
    from sqlalchemy import select

    from models.auth import PlatformUser
    from models.org import InviteStatus, OrgMember, OrgMemberRole
    rows = await db.execute(select(PlatformUser.email).join(OrgMember, OrgMember.user_id == PlatformUser.id).where(
        OrgMember.org_id == org_id, OrgMember.invite_status == InviteStatus.accepted,
        OrgMember.role.in_([OrgMemberRole.owner, OrgMemberRole.admin])))
    return sorted({str(e).lower() for (e,) in rows.all() if e})


async def _redirect_for(db: Any, row: Any, side: str) -> str:
    """A return address a sign-in test can name: an app's own on this side, else Forge's."""
    from services.connections import oauth, setup
    for project, app_row, s in await setup._apps_using(db, row):
        if s == side and app_row.need.startswith(C.SIGN_IN + ":"):
            urls = setup._callbacks(project, app_row.need.partition(":")[2], side)
            if urls:
                return urls[0]
    return oauth.redirect_uri()


async def test_side(db: Any, row: Any, side: str, *, http: Any = None, alert: bool = True) -> dict[str, Any]:
    """Test one side, keep the result (and a renewed sign-in), alert on a new failure. The result."""
    from services.connections import checks, store
    connector = C.get(row.connector)
    if connector is None:
        return checks.result(False, "This connection's system is no longer offered.")
    before = ((row.checks or {}).get(store._stored_side(row, side)) or {}).get("ok")
    if any(i.registers == "saml_bridge" for i in connector.setup):
        # Forge's own SAML bridge allows every address the apps sign in at, before the test reads it back.
        from services.connections import setup
        await setup.register(db, row, sides=(side,), only="saml_bridge")
    keys = await store.keys_of(db, row, side)
    result = await checks.run(connector, keys, redirect_uri=await _redirect_for(db, row, side), http=http)
    refreshed = result.pop("refreshed", None)
    if refreshed:
        try:
            await store.set_keys(db, row, side, refreshed, obtained=True)
        except store.ConnectionError_:
            logger.warning("[connections] could not keep a renewed sign-in on %s", row.id)
    store.record_check(row, side, result)
    await db.flush()
    if alert and result.get("ok") is False and before is not False:
        await _alert(db, row, side, result)
    return result


async def test_connection(db: Any, row: Any, *, alert: bool = True) -> dict[str, dict[str, Any]]:
    from services.connections import store
    sides = ("live",) if row.shared else store.SIDES
    return {side: await test_side(db, row, side, alert=alert) for side in sides
            if store.has_keys(row, side) or row.source}


async def _alert(db: Any, row: Any, side: str, result: dict[str, Any]) -> None:
    from services.connections import setup
    from services.email_service import send_email
    apps = sorted({p.name for p, _r, s in await setup._apps_using(db, row) if s == side or row.shared})
    words = "Test and Live" if row.shared else ("Test" if side == "test" else "Live")
    context = {"connection": row.label, "side": words, "said": result.get("said") or "The test failed.",
               "fix": result.get("fix") or "Open the connection, check its keys and press Test.",
               "apps": ", ".join(apps) or "none yet", "url": connections_url(row.org_id)}
    for to in await admin_emails(db, row.org_id):
        try:
            await send_email(to, "connection_failing", context)
        except Exception:  # noqa: BLE001 — an alert that could not go is logged, the check stands
            logger.warning("[connections] could not send the failure alert for %s", row.id, exc_info=True)
    try:
        from sqlalchemy import select

        from models.org import InviteStatus, OrgMember, OrgMemberRole
        from services.notification_service import NotificationService
        ids = (await db.execute(select(OrgMember.user_id).where(
            OrgMember.org_id == row.org_id, OrgMember.invite_status == InviteStatus.accepted,
            OrgMember.role.in_([OrgMemberRole.owner, OrgMemberRole.admin])))).scalars().all()
        for uid in ids:
            await NotificationService(db).create(uid, "connection_failing", f"{row.label} has stopped working ({words})",
                                                 context["said"], link=f"/org/{row.org_id}/settings/connections")
    except Exception:  # noqa: BLE001 — the in-app note is a courtesy
        logger.debug("[connections] in-app alert not made for %s", row.id, exc_info=True)


def _due(row: Any, now: datetime) -> bool:
    from services.connections import store
    for side in (("live",) if row.shared else store.SIDES):
        if not (store.has_keys(row, side) or row.source):
            continue
        at = ((row.checks or {}).get(store._stored_side(row, side)) or {}).get("at")
        try:
            last = datetime.fromisoformat(str(at)) if at else None
        except ValueError:
            last = None
        if last is None or now - last >= DAILY:
            return True
    return False


async def sweep(*, session_factory: Any = None, now: datetime | None = None) -> int:
    """Test every connection due a daily test. The number tested."""
    from sqlalchemy import select

    from models.connection import Connection
    if session_factory is None:
        from database import async_session as session_factory
    now = now or datetime.now(timezone.utc)
    async with session_factory() as db:
        ids = [r.id for r in (await db.execute(select(Connection).where(Connection.deleted_at.is_(None)))).scalars().all()
               if _due(r, now)]
    done = 0
    for cid in ids:
        async with session_factory() as db:
            row = await db.get(Connection, cid)
            if row is None:
                continue
            try:
                await test_connection(db, row)
                await db.commit()
                done += 1
            except Exception:  # noqa: BLE001 — one connection never stops the others
                await db.rollback()
                logger.warning("[connections] daily test of %s failed", cid, exc_info=True)
    return done


async def after_publish(project_id: Any, environment: str) -> None:
    """After an app is published: the connections that side uses are tested. Never raises."""
    try:
        from database import async_session
        from models.connection import Connection
        from services.connections import store
        side = store.side_of_environment(environment)
        async with async_session() as db:
            for app_row in await store.app_rows(db, project_id):
                cid = getattr(app_row, f"{side}_connection_id")
                row = await db.get(Connection, cid) if cid else None
                if row is not None and row.deleted_at is None:
                    await test_side(db, row, side)
            await db.commit()
    except Exception:  # noqa: BLE001 — a publish is never failed by its connections' tests
        logger.warning("[connections] post-publish tests for %s failed", project_id, exc_info=True)


async def watch_forever() -> None:
    while True:
        try:
            await sweep()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — the watch never dies
            logger.warning("[connections] health sweep failed", exc_info=True)
        await asyncio.sleep(INTERVAL_S)


__all__ = ["admin_emails", "after_publish", "connections_url", "sweep", "test_connection", "test_side", "watch_forever"]
