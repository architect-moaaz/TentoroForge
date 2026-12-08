"""TEST'S CLOCK. An app's scheduled processes run when its `/api/cron/tick` is
called; Vercel calls it every 15 minutes, but only on a project's production
deployment. The test side is a preview, so its tick was never called: DITANS's
sixteen schedules had never run on Test, and a timer a tester started never
ended (2026-11-24).

The platform calls it instead: every `INTERVAL_S` (an hour), each app whose test side
is live and has clocked processes (`clock_check.clocked`) has its test tick
called with the app's key as the platform keeps it (`tick_key`) — the one a
test publish always sends (`vercel_provider`, "TEST'S CLOCK IS THE PLATFORM'S
TO WIND"); an app the platform holds no key for yet is called with its own,
which is stored the first time Test accepts it. Started with
the backend on the leading worker; quiet when publishing is not set up."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

#: HOURLY, NOT EVERY 15 MINUTES. Every call wakes the test side's database,
#: a free Neon project with its own allowance (Test was cut off once already,
#: 2026-11-24); the scheduler looks 26 hours back for a missed firing
#: (`templates/runtime/events/cron.ts`), so a slower clock makes a test
#: schedule late, never lost. `FORGE_TEST_TICK_S=900` gives production's pace.
INTERVAL_S = int(os.environ.get("FORGE_TEST_TICK_S") or 3600)
TIMEOUT_S = 70.0  # the tick may take its whole 60 s function budget
AT_ONCE = 4

#: The last answer per app, so a log line says a change, not every call.
_last: dict[str, int] = {}


@dataclass(frozen=True)
class Site:
    short_id: str
    url: str
    app_dir: str
    project_id: str = ""
    #: The key the platform keeps for the app; "" when it holds none yet.
    key: str = ""


def _clocked(app_dir: str | Path) -> bool:
    """Whether the app has anything for a tick to do: a schedule, a process a
    record or event starts, or a step that waits."""
    from services.blueprint.clock_check import clocked
    from services.deploy.domains import project_root
    p = project_root(app_dir) / ".forge" / "blueprint" / "current.json"
    try:
        doc = json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return False
    return bool(clocked(doc)) if isinstance(doc, dict) else False


async def sites() -> list[Site]:
    """Every app whose test side has a live version, at that version's address."""
    from sqlalchemy import select

    from database import async_session
    from models.deployment import LIVE_STATUSES, Deployment
    from models.project import Project
    from routers.deployments import _deploy_app_dir
    from services.deploy import environments as envs

    async with async_session() as db:
        rows = (await db.execute(
            select(Deployment.project_id, Deployment.url, Project.short_id, Project.output_dir,
                   Project.tick_key_sealed)
            .join(Project, Project.id == Deployment.project_id)
            # Vercel's test sides only: an app on Azure runs as one always-on
            # process whose own clock ticks every minute (instrumentation.ts).
            .where(Deployment.environment == envs.TEST, Deployment.status.in_(LIVE_STATUSES),
                   Deployment.target == "vercel",
                   Deployment.url.is_not(None), Project.output_dir.is_not(None))
            .order_by(Deployment.created_at.desc()))).all()
    seen: set = set()
    out: list[Site] = []
    from services.deploy.tick_key import unseal
    for pid, url, short_id, output_dir, sealed in rows:
        if pid in seen:
            continue
        seen.add(pid)
        out.append(Site(short_id=short_id, url=str(url).rstrip("/"), app_dir=_deploy_app_dir(output_dir),
                        project_id=str(pid), key=unseal(sealed)))
    return out


async def call(site: Site, client) -> int:
    """Call one test side's tick with the app's key — the platform's, else the
    one in the app's files; the HTTP status (0 when it did not answer)."""
    from services.deploy.tick_key import adopt, in_app
    key = site.key or in_app(site.app_dir)
    try:
        r = await client.get(f"{site.url}/api/cron/tick",
                             headers={"authorization": f"Bearer {key}"} if key else {})
        status = r.status_code
    except Exception:  # noqa: BLE001 — an app that does not answer never stops the sweep
        status = 0
    if _last.get(site.short_id) != status:
        if status == 200:
            logger.info("[test-clock] %s: Test's tick runs", site.short_id)
        elif status == 401:
            logger.warning("[test-clock] %s: Test refused the app's key; publishing Test again sends it",
                           site.short_id)
        else:
            logger.warning("[test-clock] %s: Test's tick answered %s", site.short_id, status or "nothing")
    _last[site.short_id] = status
    if status == 200 and key and not site.key and site.project_id:
        # Test accepts the app's own key: the platform keeps it from now on.
        try:
            await adopt(site.project_id, key)
        except Exception:  # noqa: BLE001 — kept at the next test publish instead
            logger.warning("[test-clock] %s: could not keep the app's key", site.short_id, exc_info=True)
    return status


async def sweep() -> dict[str, int]:
    """One pass: each live test side with clocked processes, its tick's status."""
    if not os.environ.get("VERCEL_TOKEN"):
        return {}
    import httpx
    due = [s for s in await sites() if await asyncio.to_thread(_clocked, s.app_dir)]
    if not due:
        return {}
    gate = asyncio.Semaphore(AT_ONCE)
    async with httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=False) as client:
        async def one(s: Site) -> tuple[str, int]:
            async with gate:
                return s.short_id, await call(s, client)
        return dict(await asyncio.gather(*(one(s) for s in due)))


async def watch_forever() -> None:
    """Runs on the leading worker only (`services.leader`)."""
    while True:
        try:
            await sweep()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — the clock never dies
            logger.warning("[test-clock] sweep failed", exc_info=True)
        await asyncio.sleep(INTERVAL_S)


__all__ = ["INTERVAL_S", "Site", "call", "sites", "sweep", "watch_forever"]
