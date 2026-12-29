"""Which build step wrote each file of an app, and under which knowledge release.

A runtime error in `app/orders/page.tsx` is only a lesson if Forge can say which
node wrote that file and what it knew at the time. Forge writes files from many
places (there is no one writer to hook), but every build already says when each
node started and finished in its run ledger. So at the end of a run the files
changed during it are matched to the node that was running when they changed:
the narrowest window that holds the file's time wins, and a file outside every
window goes to the run as a whole.

Kept in `.forge/provenance.json`:

    {"files": {"app/orders/page.tsx": {"node": "page_code", "component": "pages",
               "run": "...", "job": "build", "release": 3, "at": "..."}},
     "runs": [{"run": "...", "release": 3, "at": "...", "files": 42}]}

Later runs overwrite the entries for the files they touch; the rest stay.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from services.learning import components

FILE = Path(".forge") / "provenance.json"
_SKIP_DIRS = {".git", ".forge", "node_modules", ".next", ".turbo", "dist", "build", ".cache",
              "coverage", "__pycache__", ".venv"}
_MAX_FILES = 20_000
_SLACK_S = 2.0  # the ledger's times are to the second


def _parse(at: Any) -> float | None:
    if not at:
        return None
    try:
        return datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def read(output_dir: str | Path) -> dict[str, Any]:
    try:
        doc = json.loads((Path(output_dir) / FILE).read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def of_file(output_dir: str | Path, rel_path: str) -> dict[str, Any] | None:
    """Who wrote `rel_path` (as the app sees it, `app/orders/page.tsx`)."""
    files = read(output_dir).get("files") or {}
    rel = rel_path.replace("\\", "/").lstrip("./")
    if rel in files:
        return files[rel]
    for key, entry in files.items():  # a path given from inside a sub-folder
        if key.endswith("/" + rel) or rel.endswith("/" + key):
            return entry
    return None


def _windows(events: list[dict[str, Any]]) -> list[tuple[float, float, str]]:
    started: dict[str, float] = {}
    out: list[tuple[float, float, str]] = []
    for e in events:
        node, at = e.get("node"), _parse(e.get("at"))
        if not node or at is None:
            continue
        if e.get("event") == "node:start":
            started[node] = at
        elif e.get("event") in ("node:done", "node:failed", "node:blocked") and node in started:
            out.append((started.pop(node) - _SLACK_S, at + _SLACK_S, node))
    end = max((_parse(e.get("at")) or 0 for e in events), default=0)
    for node, at in started.items():  # still open when the run ended
        out.append((at - _SLACK_S, end + _SLACK_S, node))
    return out


def _changed_since(root: Path, since: float, until: float) -> list[tuple[str, float]]:
    out: list[tuple[str, float]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        for name in filenames:
            path = Path(dirpath) / name
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if since <= mtime <= until:
                out.append((path.relative_to(root).as_posix(), mtime))
                if len(out) >= _MAX_FILES:
                    return out
    return out


def stamp_run(output_dir: str | Path, run_id: str, events: list[dict[str, Any]], *,
              job: str = "build", release: int | None = None) -> int:
    """Attribute the files changed during a run to its nodes. Returns how many."""
    root = Path(output_dir)
    times = [t for t in (_parse(e.get("at")) for e in events) if t is not None]
    if not times:
        return 0
    since, until = min(times) - _SLACK_S, max(times) + _SLACK_S
    windows = _windows(events)
    changed = _changed_since(root, since, until)
    doc = read(root)
    files: dict[str, Any] = doc.get("files") or {}
    for rel, mtime in changed:
        holding = [w for w in windows if w[0] <= mtime <= w[1]]
        node = min(holding, key=lambda w: w[1] - w[0])[2] if holding else (job if job != "build" else None)
        files[rel] = {
            "node": node,
            "component": components.of_node(node) if node and job == "build" else components.of_file(rel),
            "run": run_id,
            "job": job,
            "release": release,
            "at": datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat(timespec="seconds"),
        }
    runs = list(doc.get("runs") or [])[-49:]
    runs.append({"run": run_id, "job": job, "release": release, "files": len(changed),
                 "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    path = root / FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"files": files, "runs": runs}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        return 0
    return len(changed)
