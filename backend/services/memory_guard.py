"""The guard that ends work before the machine fills.

Everything heavy waits for room before it starts (`dev_servers.TrialSlot`, `dev_servers.wait_for_memory`,
`check_browsers`). What started can still grow: a check server compiles page after page, a browser opens what the
page opens. When a host with no swap fills, the kernel drops the code every program runs from before it kills
anything, and the machine stops answering: on 2026-12-29 one froze for half an hour, every app on it down, until it
was rebooted. Inside the backend container's own memory limit the kernel kills sooner, but it picks its victim
itself, and that can be a worker with everyone's turns in it.

So one worker looks every `EVERY_S`. Below `critical_mb` free (the tighter of the machine and the container, as
`dev_servers.memory_mb` reads it) it ends work, the least harmful first, until there is room again:

  1. the Preview opened least recently: it starts again the next time it is opened;
  2. the youngest browser a check started (`check_browsers`): that check says its pages could not be tried;
  3. the largest other server the platform started (a check's, a boot check's): its check asks again or says the
     pages could not be tried, never that they are broken.

It ends only what is written down in `dev_servers.DIR`, and only while the process group there is still the one
written down (its leader and start time), never anything found by its name.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any

from services import dev_servers

logger = logging.getLogger(__name__)

#: How often the guard looks, in seconds. Reading two small files costs nothing.
EVERY_S = float(os.environ.get("FORGE_MEMORY_GUARD_EVERY_S") or 5)
#: When the guard last said it had nothing left to end: said once a minute, not at every look.
_SAID_NOTHING_LEFT = [0.0]


def critical_mb(total_mb: int) -> int:
    """Below this much free the guard acts, in MB: `FORGE_MEMORY_GUARD_MB`, else three quarters of what a check waits
    for before it starts (`dev_servers.TRIAL_FREE_MB`, capped at `FREE_SHARE` of the memory there is). Below the
    door's line, so the door holds new work back before the guard has to end any; and a share of the machine, so a
    small one is not emptied for having little."""
    given = int(os.environ.get("FORGE_MEMORY_GUARD_MB") or 0)
    if given > 0:
        return given
    return min(dev_servers.TRIAL_FREE_MB, int(total_mb * dev_servers.FREE_SHARE)) * 3 // 4


def _alive() -> list[tuple[Any, dict[str, Any]]]:
    return [(p, r) for p, r in dev_servers._records() if not dev_servers._gone(r)]


def _choose(records: list[tuple[Any, dict[str, Any]]]) -> tuple[Any, dict[str, Any], str] | None:
    previews = sorted((pr for pr in records if pr[1].get("kind") == "preview"), key=lambda pr: pr[1]["used"])
    if previews:
        path, rec = previews[0]
        return path, rec, f"the Preview of {rec.get('root')}, opened least recently"
    browsers = sorted((pr for pr in records if pr[1].get("kind") == "browser"),
                      key=lambda pr: float(pr[1].get("at") or 0), reverse=True)
    if browsers:
        path, rec = browsers[0]
        return path, rec, f"the youngest check browser, for {rec.get('root')}"
    servers = sorted(records, key=lambda pr: dev_servers.group_rss_mb(int(pr[1].get("pgid") or 0)), reverse=True)
    if servers:
        path, rec = servers[0]
        return path, rec, f"the {rec.get('kind')} server of {rec.get('root')}"
    return None


def shed(*, settle_s: float = 1.5, most: int = 6) -> list[str]:
    """One look: below the critical line, end work, the least harmful first, until there is room again. Returns a line
    per thing ended."""
    ended: list[str] = []
    while len(ended) < most:
        seen = dev_servers.memory_mb()
        if seen is None:
            break                                 # unknown is never a reason to end anything
        free, total = seen
        line = critical_mb(total)
        if free >= line:
            break
        chosen = _choose(_alive())
        why = f"only {free} MB of memory was free (the guard acts under {line} MB)"
        if chosen is None:
            if time.monotonic() - _SAID_NOTHING_LEFT[0] >= 60:
                _SAID_NOTHING_LEFT[0] = time.monotonic()
                logger.error("[memory-guard] %s, and nothing the platform started is left to end", why)
            break
        path, rec, what = chosen
        dev_servers._end(path, rec, why)
        logger.warning("[memory-guard] ended %s: %s", what, why)
        ended.append(what)
        time.sleep(settle_s)
    return ended


def look(state: dict[str, Any]) -> list[str]:
    """One look by this worker. Only the worker holding the guard's lock acts; the others try for it each time, so when
    that worker ends another takes over."""
    if state.get("fh") is None:
        dev_servers.DIR.mkdir(parents=True, exist_ok=True)
        fh = open(dev_servers.DIR / "memory-guard.lock", "a+")  # noqa: SIM115 - held for the worker's life
        if not dev_servers._try_lock(fh):
            fh.close()
            return []
        state["fh"] = fh
        logger.info("[memory-guard] this worker guards the machine's memory")
    return shed()


async def guard_forever() -> None:
    """Each worker's loop; see `look`."""
    state: dict[str, Any] = {}
    while True:
        try:
            await asyncio.to_thread(look, state)
        except Exception:  # noqa: BLE001 - the guard never takes a worker down
            logger.exception("[memory-guard] a look failed")
        await asyncio.sleep(EVERY_S)


def snapshot() -> dict[str, Any]:
    """What the machine holds now, for an administrator: memory, the guard's line, what the platform runs."""
    seen = dev_servers.memory_mb()
    kinds: dict[str, int] = {}
    for _path, rec in _alive():
        kinds[str(rec.get("kind"))] = kinds.get(str(rec.get("kind")), 0) + 1
    return {"freeMb": seen[0] if seen else None, "totalMb": seen[1] if seen else None,
            "guardActsUnderMb": critical_mb(seen[1]) if seen else None, "running": kinds}
