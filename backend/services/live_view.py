"""A live picture of a browser run, for the person to watch.

While the journeys are walked, Chrome's screencast is written to a folder (`frame.jpg`, and `now.json`
saying which journey and step it is on: `services/journey_verifier/emitter.py`). This module owns that
folder for one run and hands out a **token** that is the only way to see it. The router
(`routers/live_view.py`) turns the latest picture into a stream a plain `<img>` can show.

The token is a secret like the one a remote run uses: whoever holds it can watch that one run, for as long as
it lasts, and nothing else. A view closes when its run ends, and one that is never closed ends by itself.

WHERE A VIEW LIVES: ON DISK, NOT IN A WORKER'S MEMORY. The platform runs `uvicorn --workers 2`: the worker that
walks the journeys is not always the worker the person's browser asks for the picture, and a registry kept in
one process's memory answered "this live view has ended" for a run that was in full swing. A view is a folder
named by its token, with a small `meta.json`; any worker finds it from the token alone. (Same host, one
container: that is where the pictures are written to begin with.)
"""
from __future__ import annotations

import asyncio
import json
import re
import secrets
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import AsyncIterator, Awaitable, Callable

#: A view that was never closed (the run died) is dropped after this long.
VIEW_TTL_S = 3600
#: The most pictures a second the stream sends. The browser makes about 8; more would only cost network.
MAX_FPS = 10
BOUNDARY = "forgeframe"
#: A token as `secrets.token_urlsafe` makes it. Checked before a token is made into a path: it comes from the address bar.
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def _root() -> Path:
    return Path(tempfile.gettempdir()) / "forge_live"


class _Closed:
    """Whether the run has ended, for every worker: a marker in the view's folder, or the folder gone."""

    def __init__(self, folder: Path):
        self._folder = folder
        self._marker = folder / ".closed"

    def is_set(self) -> bool:
        return self._marker.exists() or not self._folder.exists()

    def set(self) -> None:
        try:
            self._marker.touch()
        except OSError:
            pass


@dataclass
class LiveView:
    token: str
    dir: Path
    #: Whose run it is (the application's folder name), so a page that was reloaded can find the view again.
    owner: str = ""
    opened: float = field(default_factory=time.time)
    closed: _Closed = field(init=False)

    def __post_init__(self) -> None:
        self.closed = _Closed(self.dir)

    def now(self) -> dict:
        """Which journey and step the run is on. Empty before the first step."""
        try:
            return json.loads((self.dir / "now.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def frame(self) -> bytes | None:
        try:
            data = (self.dir / "frame.jpg").read_bytes()
        except OSError:
            return None
        return data or None


def _read(folder: Path, token: str) -> LiveView | None:
    try:
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return LiveView(token=token, dir=folder, owner=str(meta.get("owner") or ""), opened=float(meta.get("opened") or 0.0))


def open_view(owner: str = "") -> LiveView:
    """A new view with its own folder. The caller gives `view.dir` to the run and closes the view after."""
    _sweep()
    token = secrets.token_urlsafe(24)
    folder = _root() / token
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    view = LiveView(token=token, dir=folder, owner=owner)
    (folder / "meta.json").write_text(json.dumps({"owner": owner, "opened": view.opened}), encoding="utf-8")
    return view


def active_for(owner: str) -> LiveView | None:
    """The open view of this owner's run, if there is one: how a page reloaded mid-run gets its picture back."""
    if not owner:
        return None
    live: list[LiveView] = []
    try:
        folders = [p for p in _root().iterdir() if p.is_dir() and _TOKEN.match(p.name)]
    except OSError:
        return None
    for folder in folders:
        v = _read(folder, folder.name)
        if v is not None and v.owner == owner and not v.closed.is_set():
            live.append(v)
    return max(live, key=lambda v: v.opened) if live else None


def get(token: str) -> LiveView | None:
    if not token or not _TOKEN.match(token):
        return None
    folder = _root() / token
    view = _read(folder, token) if folder.is_dir() else None
    return view if view is not None and not view.closed.is_set() else None


def close_view(view: LiveView | None, *, keep_s: float = 0) -> None:
    """The run ended: tell the watchers, and drop the folder. A watcher that is mid-stream sees it end."""
    if view is None:
        return
    view.closed.set()
    shutil.rmtree(view.dir, ignore_errors=True)


def _sweep() -> None:
    now = time.time()
    try:
        folders = [p for p in _root().iterdir() if p.is_dir() and _TOKEN.match(p.name)]
    except OSError:
        return
    for folder in folders:
        v = _read(folder, folder.name)
        opened = v.opened if v is not None else folder.stat().st_mtime
        if now - opened > VIEW_TTL_S:
            shutil.rmtree(folder, ignore_errors=True)


async def stream(view: LiveView, is_disconnected: Callable[[], Awaitable[bool]] | None = None) -> AsyncIterator[bytes]:
    """The latest picture as a multipart stream (`multipart/x-mixed-replace`): each part replaces the last, so
    an `<img src>` shows it as video with no script. Sends a picture only when it changed, at most `MAX_FPS` a second.

    ASYNC, AND IT STOPS WHEN THE WATCHER LEAVES (PR #39 review, 2026-12-02). A plain generator that slept between pictures was
    run a step at a time in the server's shared thread pool, and a step lasted until the picture changed: every watcher held a
    thread for the whole run, and one who closed the tab held it until the run ended. `is_disconnected` is the request's own."""
    last = None
    while not view.closed.is_set():
        if is_disconnected is not None and await is_disconnected():
            return
        try:
            stamp = (view.dir / "frame.jpg").stat().st_mtime_ns
        except OSError:
            stamp = None
        if stamp is not None and stamp != last:
            data = view.frame()
            if data:
                last = stamp
                yield (b"--" + BOUNDARY.encode() + b"\r\nContent-Type: image/jpeg\r\nContent-Length: "
                       + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
        await asyncio.sleep(1.0 / MAX_FPS)
