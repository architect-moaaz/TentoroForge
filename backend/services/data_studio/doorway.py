"""Getting an app's Data Studio door ready (spec §4.2, §9; found 2026-12-16).

Per-person rows and every write into an app go through `/api/forge/studio` in
the app. That door needs two things the app does not have until it has been
published once: the route file, and `FORGE_STUDIO_KEY` in its environment.
Without them Studio says "publish it again" and a member sees nothing — which
is safe, but leaves every app that was only ever previewed unusable for
anyone but the owners and admins.

`state` says what is missing, in words; `prepare` writes the platform's own
files (the same ones a publish or Smith's catch-up would, and no others), makes
the key, and puts it in the preview's environment. A published app gets the key
with its next publish (a deployment's environment is fixed when it is made).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from services import app_settings

logger = logging.getLogger(__name__)

DOOR_FILE = Path("src") / "app" / "api" / "forge" / "studio" / "route.ts"


def _app_root(output_dir: str | Path) -> Path:
    out = Path(output_dir)
    nested = out / "app"
    return nested if (nested / "package.json").is_file() else out


def state(output_dir: str | Path | None) -> dict[str, Any]:
    """`{"key": bool, "file": bool, "ready": bool, "say": str}` for one app, never the key."""
    if not output_dir:
        return {"key": False, "file": False, "ready": False, "say": "This app has no files here."}
    key = bool(app_settings.studio_key(output_dir, make=False))
    file = (_app_root(output_dir) / DOOR_FILE).is_file()
    if key and file:
        say = "Ready: each person's own rows and writes into the app can go through it."
    elif file:
        say = "The app has the door, but not its key yet."
    elif key:
        say = "The app has its key, but not the door yet."
    else:
        say = "Not ready: until this app is prepared (or published again), only owners and admins can see its rows."
    return {"key": key, "file": file, "ready": key and file, "say": say}


def prepare(output_dir: str | Path, doc: dict[str, Any] | None) -> dict[str, Any]:
    """Make the key, write the door's files and the preview's environment.
    Returns `{"changed": [files], "state": state(...), "note": str}`; raises
    RuntimeError saying why when the platform cannot keep a key."""
    from services.smith import sync_app

    key = app_settings.studio_key(output_dir)
    if not key:
        raise RuntimeError("The platform cannot keep secrets yet (its FORGE_INTEGRATIONS_SECRET is not set), "
                           "so it cannot make this app's key.")
    root = _app_root(output_dir)
    changed: list[str] = []
    # AN APP KEPT BY HAND (`learning.events.kept_by_hand`) gets its key and the preview's environment, not the
    # platform's engine, SDK and pages written over its own: the door's files reach it with its next publish.
    from services.learning.events import kept_by_hand
    from services.smith.file_edit import EditsNoLongerFit
    refused = ""
    if (root / "package.json").is_file() and not kept_by_hand(output_dir):
        try:
            changed = list(sync_app.refresh_engine(root, doc, complete=False))
        except EditsNoLongerFit as exc:
            # The app's own edits would not fit the platform's new files: nothing of it is written, and why is said.
            refused = f"The door's files were not written: {exc}"
    app_settings.write_preview_env(output_dir)
    now = state(output_dir)
    note = refused or ("The preview picks the key up when it restarts. A published app gets it with its next publish."
                       if now["ready"] else now["say"])
    logger.info("[studio] prepared the door of %s (%d file(s) written)", output_dir, len(changed))
    return {"changed": [c for c in changed if "forge/studio" in c or "mcp" in c][:20], "state": now, "note": note}
