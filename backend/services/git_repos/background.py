"""Push after a commit, in the background, so GitHub being slow or down never holds up or fails a build.

`git_service.git_commit` calls `schedule(folder)` after every commit it makes. A folder with no link (the marker
beside its repo, `service.MARKER`) returns at once: no thread, no database. A linked one gets one push on a small
pool of threads of its own, a few seconds later, so the burst of commits a build makes goes out as one push; a commit
made while a push is running asks for one more after it. Each push opens its own database connection (the caller's
event loop may be gone by then: the fix applier commits inside `asyncio.run`), and whatever went wrong is written on
the link by `service.push`.
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

logger = logging.getLogger(__name__)

_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="git-push")
_GUARD = threading.Lock()
#: folder -> "queued" (waiting to start) or "running"; and the folders that asked again while running.
_STATE: dict[str, str] = {}
_AGAIN: set[str] = set()


def _delay() -> float:
    try:
        return float(os.environ.get("FORGE_GIT_PUSH_DELAY_S", "3"))
    except ValueError:
        return 3.0


def _repo_root(folder: str | Path) -> Path | None:
    """The folder whose `.git` holds the marker: the app's folder, or its parent for a commit made in `app/`."""
    from services.git_repos.service import marker_path
    here = Path(folder)
    for candidate in (here, here.parent):
        if marker_path(candidate).is_file():
            return candidate
    return None


def busy(folder: str | Path) -> bool:
    key = str(Path(folder).resolve())
    with _GUARD:
        return key in _STATE


def schedule(folder: str | Path) -> bool:
    """A push of this folder soon, if it is linked. Never raises; True when one was asked for."""
    try:
        root = _repo_root(folder)
        if root is None:
            return False
        key = str(root.resolve())
        with _GUARD:
            state = _STATE.get(key)
            if state == "queued":
                return True
            if state == "running":
                _AGAIN.add(key)
                return True
            _STATE[key] = "queued"
        _POOL.submit(_run, key)
        return True
    except Exception:  # noqa: BLE001 — a commit never fails for its push
        logger.warning("[git] a push could not be scheduled for %s", folder, exc_info=True)
        return False


def _run(key: str) -> None:
    time.sleep(_delay())
    while True:
        with _GUARD:
            _STATE[key] = "running"
            _AGAIN.discard(key)
        try:
            asyncio.run(push_folder_now(key))
        except Exception:  # noqa: BLE001 — written on the link where it can be; never raised into a build
            logger.warning("[git] background push of %s failed", key, exc_info=True)
        with _GUARD:
            if key not in _AGAIN:
                _STATE.pop(key, None)
                return


async def push_folder_now(folder: str) -> dict | None:
    """One push of a linked folder, on a database connection of its own."""
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    from config import DATABASE_URL
    from services.git_repos import service
    found = service.read_marker(folder)
    if not found:
        return None
    engine = create_async_engine(DATABASE_URL, poolclass=NullPool)
    try:
        async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as db:
            if await service.link_of(db, uuid.UUID(found["project_id"])) is None:
                service.drop_marker(folder)  # unlinked from elsewhere: stop asking
                return None
            return await service.push(db, uuid.UUID(found["project_id"]))
    finally:
        await engine.dispose()


__all__ = ["busy", "push_folder_now", "schedule"]
