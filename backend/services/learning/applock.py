"""One writer per app at a time (plan §10.1).

A heal holds this lock while it fixes, proves and writes the app. While it is
held, `run_registry.work_in_flight` says the app is busy, so another heal
waits, and every build and Smith turn waits for it as its tree is prepared
(`blueprint_generate.prepare_project_tree` → `wait_free`). The heal itself
writes only when no build or turn is working on the app and its last commit is
still the one it proved against.

A file lock (`fcntl`), so it holds across the backend's worker processes; the
holder is written beside it, so anyone can see who holds it and since when.
"""
from __future__ import annotations

import asyncio
import contextlib
import fcntl
import json
import os
import time
from pathlib import Path
from typing import AsyncIterator

LOCK = Path(".forge") / "app.lock"
HOLDER = Path(".forge") / "app.lock.json"


class Busy(RuntimeError):
    """Someone else is writing the app."""


def holder(output_dir: str | Path) -> dict | None:
    """Who holds the app's lock now, or None."""
    path = Path(output_dir) / LOCK
    if not path.exists():
        return None
    with open(path, "a+") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            try:
                return json.loads((Path(output_dir) / HOLDER).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {"who": "unknown"}
        fcntl.flock(fh, fcntl.LOCK_UN)
    return None


@contextlib.asynccontextmanager
async def hold(output_dir: str | Path, who: str, *, wait_s: float = 600.0, poll_s: float = 1.0) -> AsyncIterator[None]:
    """Hold the app's lock for `who`; Busy after `wait_s` without it."""
    path = Path(output_dir) / LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "a+")
    waited = 0.0
    try:
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if waited >= wait_s:
                    raise Busy(f"{Path(output_dir).name} is being written by {(holder(output_dir) or {}).get('who')}")
                await asyncio.sleep(poll_s)
                waited += poll_s
        (Path(output_dir) / HOLDER).write_text(
            json.dumps({"who": who, "pid": os.getpid(), "since": time.time()}), encoding="utf-8")
        try:
            yield
        finally:
            with contextlib.suppress(OSError):
                (Path(output_dir) / HOLDER).unlink()
            fcntl.flock(fh, fcntl.LOCK_UN)
    finally:
        fh.close()


async def wait_free(output_dir: str | Path, *, wait_s: float = 300.0, poll_s: float = 2.0) -> bool:
    """A build or a Smith turn starting: wait while a heal holds the app. True once it is free."""
    waited = 0.0
    while holder(output_dir) is not None:
        if waited >= wait_s:
            return False
        await asyncio.sleep(poll_s)
        waited += poll_s
    return True
