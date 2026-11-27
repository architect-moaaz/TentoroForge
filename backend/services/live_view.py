"""A live picture of a browser run, for the person to watch.

While the journeys are walked, Chrome's screencast is written to a folder (`frame.jpg`, and `now.json`
saying which journey and step it is on: `services/journey_verifier/emitter.py`). This module owns that
folder for one run and hands out a **token** that is the only way to see it. The router
(`routers/live_view.py`) turns the latest picture into a stream a plain `<img>` can show.

The token is a secret like the one a remote run uses: whoever holds it can watch that one run, for as long as
it lasts, and nothing else. A view closes when its run ends, and one that is never closed ends by itself.
"""
from __future__ import annotations

import json
import secrets
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

#: A view that was never closed (the run died) is dropped after this long.
VIEW_TTL_S = 3600
#: The most pictures a second the stream sends. The browser makes about 8; more would only cost network.
MAX_FPS = 10
BOUNDARY = "forgeframe"


@dataclass
class LiveView:
    token: str
    dir: Path
    #: Whose run it is (the application's folder name), so a page that was reloaded can find the view again.
    owner: str = ""
    opened: float = field(default_factory=time.monotonic)
    closed: threading.Event = field(default_factory=threading.Event)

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


_views: dict[str, LiveView] = {}
_lock = threading.Lock()


def open_view(owner: str = "") -> LiveView:
    """A new view with its own folder. The caller gives `view.dir` to the run and closes the view after."""
    _sweep()
    view = LiveView(token=secrets.token_urlsafe(24), dir=Path(tempfile.mkdtemp(prefix="forge_live_")), owner=owner)
    with _lock:
        _views[view.token] = view
    return view


def active_for(owner: str) -> LiveView | None:
    """The open view of this owner's run, if there is one: how a page reloaded mid-run gets its picture back."""
    if not owner:
        return None
    with _lock:
        live = [v for v in _views.values() if v.owner == owner and not v.closed.is_set()]
    return max(live, key=lambda v: v.opened) if live else None


def get(token: str) -> LiveView | None:
    with _lock:
        return _views.get(token)


def close_view(view: LiveView | None, *, keep_s: float = 0) -> None:
    """The run ended: tell the watchers, and drop the folder. A watcher that is mid-stream sees it end."""
    if view is None:
        return
    view.closed.set()
    with _lock:
        _views.pop(view.token, None)
    shutil.rmtree(view.dir, ignore_errors=True)


def _sweep() -> None:
    now = time.monotonic()
    with _lock:
        stale = [v for v in _views.values() if now - v.opened > VIEW_TTL_S]
    for v in stale:
        close_view(v)


def stream(view: LiveView) -> Iterator[bytes]:
    """The latest picture as a multipart stream (`multipart/x-mixed-replace`): each part replaces the last, so
    an `<img src>` shows it as video with no script. Sends a picture only when it changed, at most `MAX_FPS` a second."""
    last = None
    while not view.closed.is_set():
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
        time.sleep(1.0 / MAX_FPS)
