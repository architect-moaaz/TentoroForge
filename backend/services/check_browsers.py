"""The browsers that check an app, run so they can never fill the host.

A check drives a real browser from a node script (`page_shots.mjs`, the
journeys, the crawl). On forge-v3 (2026-12-29) those browsers held 6.7 GB of
the host's sixteen in 185 processes, the kernel killed a backend worker, and
the person's turn, eighty minutes in, died with it. Tabs the checked app
opened were never closed (fixed in the script), and nothing here limited the
rest: a check opens one browser per kind of person, two checks run beside each
other, and a script whose worker had died went on alone for as long as it had
pages left.

So every such script is run by `run`, which

  * takes one of `MAX_BROWSERS` places, shared by every worker on the machine;
  * waits while the machine is short of memory (`dev_servers.short_of_memory`);
  * ends the script and all it started when it is over, late or interrupted;
  * writes it down (`dev_servers.track`), so if the worker dies the reaper of
    another ends it. Ending the script ends its browser: Playwright closes it
    when asked to stop, and a browser whose script was killed exits by itself.
"""
from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Any

from services import dev_servers
from services.proc_compat import group_kwargs, kill_group

logger = logging.getLogger(__name__)

#: How many of these browsers run at once on the machine: the three kinds of
#: person one check opens together, and one for somebody else's.
MAX_BROWSERS = int(os.environ.get("FORGE_MAX_CHECK_BROWSERS") or 4)

#: Free memory a browser needs before it starts, in MB (0: never wait).
BROWSER_FREE_MB = int(os.environ.get("FORGE_CHECK_BROWSER_FREE_MB") or 1024)


class BrowserUnavailable(RuntimeError):
    """No browser could be started for the check, or it did not finish."""


def _end(proc: subprocess.Popen) -> None:
    for force in (False, True):
        kill_group(proc, force=force)
        try:
            proc.communicate(timeout=10)
            return
        except Exception:  # noqa: BLE001 — still there: asked harder, then left to the reaper
            continue


def run(argv: list[str], *, cwd: str | Path, timeout: float, env: dict[str, str] | None = None,
        **text: Any) -> subprocess.CompletedProcess:
    """`subprocess.run(argv, capture_output=True)` for a script that drives a
    browser. Raises `BrowserUnavailable` when its turn never came, and
    `subprocess.TimeoutExpired` when it did not finish; either way nothing it
    started is left running."""
    place = dev_servers.TrialSlot(slots=MAX_BROWSERS, name="browser-slot", need_mb=BROWSER_FREE_MB,
                                  what="browsers were already checking apps")
    try:
        place.acquire()
    except dev_servers.SlotUnavailable as exc:
        raise BrowserUnavailable(str(exc)) from exc
    proc: subprocess.Popen | None = None
    try:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                **group_kwargs(), **(text or {"text": True}))
        dev_servers.track(proc.pid, port=0, root=cwd, kind="browser")
        out, err = proc.communicate(timeout=timeout)
        return subprocess.CompletedProcess(argv, proc.returncode, out, err)
    finally:
        if proc is not None:
            if proc.poll() is None:
                _end(proc)
            if proc.poll() is not None:
                dev_servers.forget(proc.pid)
        place.release()
