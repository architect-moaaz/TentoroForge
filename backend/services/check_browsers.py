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

A BROWSER STARTED FROM PYTHON takes a place too. The page look, the Drafts
Room, the Data Studio export, Smith reading the web and the rest open Chromium
with `opened` (or `opened_sync`), in places of their own (`MAX_LIGHT_BROWSERS`)
given back however the block ends. Nothing in the platform calls
`chromium.launch` itself (a test reads the code for it).
"""
from __future__ import annotations

import contextlib
import logging
import os
import subprocess
from collections.abc import AsyncIterator, Iterator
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


#: A BROWSER FOR ONE LOOK, started from Python: the page look, a Drafts Room picture, a Data Studio export, Smith
#: reading the web. These are short, and often someone is waiting on them (an export is an HTTP request), so they do
#: not queue behind the check scripts above, which hold their places for many minutes: they have places of their own,
#: and wait `LIGHT_WAIT_S` at most before the answer is that the machine is busy.
MAX_LIGHT_BROWSERS = int(os.environ.get("FORGE_MAX_LIGHT_BROWSERS") or 4)
LIGHT_WAIT_S = float(os.environ.get("FORGE_LIGHT_BROWSER_WAIT_S") or 45)


def _light_place(wait_s: float | None) -> dev_servers.TrialSlot:
    place = dev_servers.TrialSlot(slots=MAX_LIGHT_BROWSERS, name="light-browser-slot", need_mb=BROWSER_FREE_MB,
                                  wait_s=LIGHT_WAIT_S if wait_s is None else wait_s,
                                  what="browsers were already open")
    try:
        place.acquire()
    except dev_servers.SlotUnavailable as exc:
        raise BrowserUnavailable(f"The machine is busy ({exc}). Try again in a minute.") from exc
    return place


@contextlib.contextmanager
def opened_sync(playwright: Any, *, wait_s: float | None = None, **kwargs: Any) -> Iterator[Any]:
    """`playwright.chromium.launch(**kwargs)` in one of the machine's `MAX_LIGHT_BROWSERS` places, for the length of a
    `with`. The browser is closed and the place given back in this block's own `finally`, however the block ends: an
    error, a cancelled turn, or leaving `sync_playwright()` before the browser closed. Playwright's own "disconnected"
    did not come in those cases, and a place left held is one page check fewer until the worker ends. Raises
    `BrowserUnavailable` when no place came within `wait_s` (`LIGHT_WAIT_S`)."""
    place = _light_place(wait_s)
    try:
        browser = playwright.chromium.launch(**kwargs)
        try:
            yield browser
        finally:
            with contextlib.suppress(Exception):
                browser.close()
    finally:
        place.release()


@contextlib.asynccontextmanager
async def opened(playwright: Any, *, wait_s: float | None = None, **kwargs: Any) -> AsyncIterator[Any]:
    """`opened_sync` for Playwright's async API. Cancelled while it waits for a place, the place it then gets is given
    back at once."""
    import asyncio
    waiting = asyncio.ensure_future(asyncio.to_thread(_light_place, wait_s))
    try:
        place = await asyncio.shield(waiting)
    except asyncio.CancelledError:
        waiting.add_done_callback(lambda f: None if f.cancelled() or f.exception() else f.result().release())
        raise
    try:
        browser = await playwright.chromium.launch(**kwargs)
        try:
            yield browser
        finally:
            with contextlib.suppress(Exception):
                await browser.close()
    finally:
        place.release()
