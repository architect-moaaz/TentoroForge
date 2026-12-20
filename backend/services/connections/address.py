"""An app's main address changes: its connections move with it, or the switch waits.

Called by the domain service just before the live app is pointed at a new address (`DomainService.follow`),
which is where every way of changing the main address ends up (making a domain main, a domain going live, the
old-address setting, a rename).

What Forge can change itself, it changes through the provider's API: payment webhooks are moved to the new
address (`services.payments.webhooks.ensure_webhooks`, which creates, reuses or moves each one).

A sign-in return address is added by Forge where it can (`setup.register`): at the platform's own SAML bridge
always, and in the client's Microsoft app registration once the client has granted Forge the permission for it.
Where it cannot — Google, LinkedIn and plain OpenID have no API for it, Microsoft without the permission — it
checks: the provider is asked about the new return address
(`setup.probe_redirect`), and a value already ticked or proven counts. Anything left marks the connection Needs
action (it is on its Provider setup checklist, with the address to copy), the organisation's admins are emailed,
and the switch waits: the live app keeps its current address until the last item is done, then the switch
resumes by itself (`resume`).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from services.connections import connectors as C

logger = logging.getLogger(__name__)


async def _project_for(db: Any, output_dir: str | Path) -> Any:
    from sqlalchemy import select

    from models.project import Project
    from services.deploy.domains import project_root
    root = str(project_root(output_dir))
    # Kept as the project folder or its `app/`: those two first, every project only when neither is.
    exact = (await db.execute(select(Project).where(Project.output_dir.in_([root, str(Path(root) / "app")])))).scalars().first()
    if exact is not None:
        return exact
    rows = (await db.execute(select(Project).where(Project.output_dir.is_not(None)))).scalars().all()
    return next((p for p in rows if str(project_root(p.output_dir)) == root), None)


def _origin(address: str) -> str:
    a = str(address or "").strip().rstrip("/")
    return a if a.startswith("http") else f"https://{a}" if a else ""


async def before_switch(output_dir: str | Path, new_address: str, *, session_factory: Any = None) -> dict[str, Any]:
    """{waiting: [{connection, item, value, said}], moved: [{provider, status, url}]}. Never raises: when
    something here breaks, the switch is not held for it (the address change itself must not break)."""
    out: dict[str, Any] = {"waiting": [], "moved": []}
    new = _origin(new_address)
    if not new:
        return out
    try:
        if session_factory is None:
            from database import async_session as session_factory
        async with session_factory() as db:
            project = await _project_for(db, output_dir)
            if project is None:
                return out
            out["waiting"] = await _sign_in_waits(db, project, new)
            out["moved"] = await _move_webhooks(db, project, new)
            await db.commit()
            if out["waiting"]:
                await _tell_admins(db, project, new, out["waiting"])
    except Exception:  # noqa: BLE001 — see above
        logger.warning("[connections] address change check for %s failed", output_dir, exc_info=True)
    return out


async def _sign_in_waits(db: Any, project: Any, new: str) -> list[dict[str, Any]]:
    from services.connections import setup, store
    from models.connection import Connection
    waits: list[dict[str, Any]] = []
    for app_row in await store.app_rows(db, project.id):
        if not app_row.need.startswith(C.SIGN_IN + ":") or not app_row.live_connection_id:
            continue
        row = await db.get(Connection, app_row.live_connection_id)
        connector = C.get(row.connector) if row is not None else None
        if row is None or connector is None or row.deleted_at is not None:
            continue
        entry = app_row.need.partition(":")[2]
        url = f"{new}/api/auth/callback/{entry}"
        key = setup.key_of("redirects", "live", url)
        state = {e.get("key"): e for e in (row.setup or []) if isinstance(e, dict)}
        if setup._done(state.get(key)):
            continue
        registrar = next((i.registers for i in connector.setup if i.id == "redirects" and i.registers), "")
        added: list[dict[str, Any]] = []
        if registrar:
            # Forge adds the address itself where the provider lets it (its own SAML bridge; Microsoft once the
            # client has granted the permission): the move then goes ahead without anyone copying anything.
            added = await setup.register(db, row, sides=("live",), extra={"live": [url]}, only=registrar)
            if any(a.get("ok") is True for a in added):
                continue
        if registrar == "saml_bridge":
            found = {"ok": False, "at": setup._now(),
                     "said": next((a.get("said") for a in added if a.get("said")), "The SAML bridge did not take the address.")}
        else:
            found = await setup.probe_redirect(connector, await store.keys_of(db, row, "live"), url)
        setup.mark(row, key, done=False, check=found)
        if found.get("ok") is True:
            continue
        waits.append({"connectionId": str(row.id), "connection": row.label, "item": "Sign-in return address",
                      "value": url, "said": found.get("said") or "", "where": connector.name})
    await db.flush()
    return waits


async def _move_webhooks(db: Any, project: Any, new: str) -> list[dict[str, Any]]:
    if not project.output_dir:
        return []
    try:
        from services.payments.webhooks import ensure_webhooks
        done = await ensure_webhooks(db, project_id=project.id, output_dir=project.output_dir, org_id=project.org_id,
                                     side="production", address=new)
    except Exception:  # noqa: BLE001 — a webhook Forge could not move is said on the gateway, not a held switch
        logger.warning("[connections] moving webhooks of %s failed", project.id, exc_info=True)
        return []
    return [{"provider": r.get("provider"), "status": r.get("status"), "url": r.get("url"), "detail": r.get("detail")}
            for r in (done or {}).get("report") or []]


async def _tell_admins(db: Any, project: Any, new: str, waits: list[dict[str, Any]]) -> None:
    from services.connections.health import admin_emails, connections_url
    from services.email_service import send_email
    lines = "; ".join(f"{w['where']}: add {w['value']}" for w in waits)
    for to in await admin_emails(db, project.org_id):
        try:
            await send_email(to, "connection_needs_action", {"app": project.name, "address": new, "items": lines,
                                                             "url": connections_url(project.org_id)})
        except Exception:  # noqa: BLE001 — an email that could not go is not a failed switch
            logger.warning("[connections] could not email %s about %s", "an admin", project.id, exc_info=True)


async def resume(db: Any, connection_row: Any) -> list[str]:
    """After something on a connection's checklist was done: every app waiting to move because of it tries again.
    The names of the apps that tried."""
    from sqlalchemy import or_, select

    from models.connection import AppConnection
    from models.project import Project
    from services.deploy.domains import read_ledger, project_root
    ids = (await db.execute(select(AppConnection.project_id).where(or_(
        AppConnection.test_connection_id == connection_row.id, AppConnection.live_connection_id == connection_row.id)))).scalars().all()
    tried: list[str] = []
    for pid in set(ids):
        project = await db.get(Project, pid)
        if project is None or not project.output_dir:
            continue
        updating = (read_ledger(str(project_root(project.output_dir))) or {}).get("updating") or {}
        if updating.get("state") != "waiting":
            continue
        try:
            await _follow_again(project)
            tried.append(project.name)
        except Exception:  # noqa: BLE001 — the next domain check tries again
            logger.warning("[connections] resuming the move of %s failed", project.id, exc_info=True)
    return tried


async def _follow_again(project: Any) -> None:
    import os

    if not os.environ.get("VERCEL_TOKEN"):
        return
    from services.deploy.domain_check import check_address
    from services.deploy.domains import DomainService, project_root, vercel_project_name
    from services.deploy.vercel_client import VercelClient
    client = VercelClient()
    try:
        svc = DomainService(output_dir=str(project_root(project.output_dir)), client=client,
                            project_name=vercel_project_name(project.short_id), say=lambda _t: None,
                            address_check=check_address)
        await svc.follow()
    finally:
        await client.close()


__all__ = ["before_switch", "resume"]
