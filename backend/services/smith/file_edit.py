"""Smith changes any file of the application, directly — and the change lasts.

Every one-line fix used to be a brief to an agent that rewrote a whole page or
a whole definition: minutes per step, a reply the turn could not use, and on
UAT 12 of Smith's 121 replies in ten days ended with something changed
(2026-10-07). A fix is an exact edit — the text that is there, the text that
should be — and what happens to it depends on whose the file is:

* **page** — a coded page's view, load or part. The edit goes into the page's
  code in the Blueprint (`pageCode`), is type-checked, and the files are
  written from it, so a rebuild keeps it.
* **definition** — a file the projection writes from the Blueprint (a
  workflow's definition, the schema, who may open what, where a role lands).
  Edited in place it would be written over on the next turn and disagree with
  the definition every check reads, so the edit is made to the definition
  (`edit_definition`, the text `read_section` shows) and the app is written
  out again from it.
* **platform** — the engine, the SDK, the runtime routes, the frame: the
  platform's, copied into every app. A fault there is every app's; the edit is
  kept for THIS app as a recorded patch, re-applied after each platform
  refresh, and filed for the platform. It is held to proof: a try must show
  the fault before the edit, and a try after it must pass, or the patch is
  taken back at the end of the turn. When the platform's own copy changes at
  that spot — the fix folded in, or the code moved on — the patch retires.
* **app** — anything else in `app/`: edited in place and recorded, so a
  rewrite of the file brings the edit back.
"""
from __future__ import annotations

import contextvars
import json
import logging
import re
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

logger = logging.getLogger(__name__)

try:
    import fcntl
except ImportError:  # pragma: no cover — not a Unix; the threads here still hold each other off
    fcntl = None  # type: ignore[assignment]

PATCHES_FILE = "patches.json"
#: The platform's own list of open patches, across every app, for the people
#: who fold them in (`open_patches`).
REGISTRY_DIR = "_platform_patches"

#: Directories under `app/` that are built or installed, never edited.
_NEVER = ("node_modules/", ".next/", ".next-review/", ".next-preview/", ".next-verify/", ".forge-check/", ".turbo/")

#: Files written from the definition, and the section that writes each.
_DEFINITION = (
    (re.compile(r"^src/lib/workflows/definitions/[^/]+\.json$"), "workflows"),
    (re.compile(r"^src/lib/workflows/launch-roles\.ts$"), "pages (each page's `access` and `users`) and workflows (`launchedFrom`)"),
    (re.compile(r"^src/lib/entity-access\.ts$"), "pages (each page's `access`, `users` and the records it shows)"),
    (re.compile(r"^src/lib/(ownership-rules|sensitive-columns|searchable-columns|embedding-columns|append-only-entities)\.ts$"), "security"),
    (re.compile(r"^src/lib/account(-table)?\.ts$"), "navigation.initialRoute, roles and the account entity in data.entities"),
    (re.compile(r"^src/db/schema/(?!_forge|user\.ts|index\.ts)[^/]+\.ts$"), "data.entities"),
    (re.compile(r"^src/db/seed\.json$"), "data.entities (sample rows)"),
    (re.compile(r"^src/schemas/"), "pages"),
    (re.compile(r"^src/middleware\.ts$"), "pages (each page's `access`)"),
    (re.compile(r"^src/app/tokens\.css$"), "designSystem"),
    (re.compile(r"^src/lib/(entity-aliases\.ts|fk-labels\.json|languages\.ts)$"), "data.entities"),
    (re.compile(r"^rules/blueprint-rules\.json$"), "businessRules"),
)

#: The SDK modules generated from the definition; the rest of `src/sdk` is the platform's.
_SDK_GENERATED = ("src/sdk/schema.ts", "src/sdk/pages.ts", "src/sdk/workflows.ts", "src/sdk/widgets.ts")


# --------------------------------------------------------------------------- #
# Whose file is it
# --------------------------------------------------------------------------- #

def _platform_paths() -> tuple[list[str], list[str]]:
    """(directories, files) the platform owns inside an app."""
    from services.smith.sync_app import (DB_SCRIPTS, ENGINE_DIRS, ENGINE_FOUNDATION_FILES, FRAME_FILES,
                                         RUNTIME_FILES, WORKFLOW_ROUTES)
    dirs = [d.rstrip("/") + "/" for d in ENGINE_DIRS.values()] + ["src/sdk/", "vendor/"]
    files = ([rel for _t, rel in RUNTIME_FILES] + list(DB_SCRIPTS) + list(ENGINE_FOUNDATION_FILES)
             + list(WORKFLOW_ROUTES) + list(FRAME_FILES)
             + ["src/app/api/data/[...path]/route.ts", "src/lib/schema-page.tsx",
                "src/lib/SchemaPageBoundary.tsx", "vercel.json", "src/auth.ts"])
    return dirs, files


def classify(doc: dict, rel: str) -> dict:
    """`{kind, ...}` for an app-relative path: `page` (with page and key),
    `definition` (with the section that writes it), `platform` or `app`."""
    from services.blueprint.app_sdk import code_page_files

    for row in doc.get("pageCode") or []:
        if not isinstance(row, dict) or not str(row.get("view") or "").strip():
            continue
        for path in code_page_files(doc, row):
            if path == rel:
                key = ("view" if rel.endswith("/view.tsx") else "load" if rel.endswith("/load.ts")
                       else f"parts.{Path(rel).stem}" if "/parts/" in rel else "")
                if key:
                    return {"kind": "page", "page": str(row.get("page")), "key": key}
    for rx, section in _DEFINITION:
        if rx.search(rel):
            return {"kind": "definition", "section": section}
    if rel in _SDK_GENERATED:
        return {"kind": "definition", "section": "the definition as a whole (the SDK is generated from it)"}
    dirs, files = _platform_paths()
    if rel in files or any(rel.startswith(d) for d in dirs):
        # Inside the engine's directories, what the projection writes is the definition's.
        if rel.startswith("src/lib/workflows/") and rel.endswith("launch-roles.ts"):
            return {"kind": "definition", "section": "pages and workflows"}
        return {"kind": "platform"}
    return {"kind": "app"}


def platform_text(rel: str) -> str | None:
    """The platform's current copy of an app's platform file, or None when it
    is written by code rather than copied (or not the platform's)."""
    from services.runtime_injector import _TEMPLATE_DIR
    from services.smith.sync_app import DB_SCRIPTS, ENGINE_DIRS, ENGINE_FOUNDATION_FILES, RUNTIME_FILES
    foundation = Path(__file__).resolve().parents[2] / "templates" / "app-foundation"
    candidates: list[Path] = []
    for src, dst in ENGINE_DIRS.items():
        if rel.startswith(dst.rstrip("/") + "/"):
            candidates.append(_TEMPLATE_DIR / src / rel[len(dst.rstrip("/")) + 1:])
    candidates += [_TEMPLATE_DIR / t for t, a in RUNTIME_FILES if a == rel]
    if rel in DB_SCRIPTS or rel in ENGINE_FOUNDATION_FILES or rel.startswith("src/sdk/"):
        candidates.append(foundation / rel)
    for c in candidates:
        if c.is_file():
            try:
                return c.read_text("utf-8")
            except (OSError, UnicodeDecodeError):
                return None
    return None


# --------------------------------------------------------------------------- #
# The patch record
# --------------------------------------------------------------------------- #

#: The repair turn whose patches these are. Page repairs run side by side
#: (`fix_to_green._fix`), and whose patch is whose cannot be read off the
#: record: a sibling's patch, landing between one repair's first look at the
#: record and its last, was read as that repair's own — which blamed the wrong
#: page for the platform's fault and dropped a red that was the app's to fix.
_TURN: contextvars.ContextVar[str] = contextvars.ContextVar("forge_patch_turn", default="")


@contextmanager
def patches_by(turn: str) -> Iterator[None]:
    """Patches made inside this block say they are `turn`'s."""
    token = _TURN.set(str(turn or ""))
    try:
        yield
    finally:
        _TURN.reset(token)


def current_turn() -> str:
    """The repair turn whose patches are being made here, or "" outside one."""
    return _TURN.get()


def another_turns(patch: dict, turn: str | None) -> bool:
    """Whether this patch is some OTHER repair's. The repairs run side by side
    on one application, so a patch stamped with a turn that is not this one is
    not this one's — not to name as the platform's fault, and not to settle at
    the end of the turn. A patch naming no turn is nobody else's by this test:
    the record it was already in tells it apart, as every patch was told apart
    before turns were stamped."""
    other = str(patch.get("turn") or "")
    return bool(turn and other and other != str(turn))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _patches_path(output_dir: str | Path) -> Path:
    return Path(output_dir) / ".forge" / PATCHES_FILE


def load_patches(output_dir: str | Path) -> list[dict]:
    try:
        data = json.loads(_patches_path(output_dir).read_text("utf-8"))
        return [p for p in data if isinstance(p, dict)] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save_patches(output_dir: str | Path, patches: list[dict]) -> None:
    path = _patches_path(output_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(patches, indent=1, ensure_ascii=False), "utf-8")
    tmp.replace(path)


#: One writer at a time on an application's patch record. Every change to it
#: is a read, a change and a write of the whole list, and there is more than
#: one writer: the repairs run side by side (`fix_to_green._fix`), and a
#: person's turn runs beside them in another process. Two of them reading the
#: same list wrote each other's patches away — the row, the settlement it was
#: owed at the end of the turn, and its line in the platform's register.
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


@contextmanager
def _writing(output_dir: str | Path) -> Iterator[None]:
    """Nobody else changing this application's patch record: no other thread
    here, and no other process on the same tree."""
    path = _patches_path(output_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCKS_GUARD:
        lock = _LOCKS.setdefault(str(path), threading.Lock())
    with lock:
        if fcntl is None:
            yield
            return
        with path.with_suffix(".lock").open("w", encoding="utf-8") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)


@contextmanager
def amending(output_dir: str | Path) -> Iterator[list[dict]]:
    """The patch record, read and written back as one change with no other
    writer in between. The list handed over is the one to change: it is
    written out on the way out if it changed, and left as it was if the
    change raises."""
    with _writing(output_dir):
        patches = load_patches(output_dir)
        was = json.dumps(patches, sort_keys=True)
        yield patches
        if json.dumps(patches, sort_keys=True) != was:
            _save_patches(output_dir, patches)


def _register(output_dir: str | Path, patch: dict) -> None:
    """Every platform patch's state, for the platform's people: one line per
    change, beside every app's folder."""
    if patch.get("kind") != "platform":
        return
    try:
        reg = Path(output_dir).parent / REGISTRY_DIR
        reg.mkdir(parents=True, exist_ok=True)
        with (reg / "patches.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"app": Path(output_dir).name, "at": _now(),
                                 **{k: patch.get(k) for k in ("id", "path", "status", "why", "find", "replace",
                                                              "proof", "note")}},
                                ensure_ascii=False) + "\n")
    except OSError:
        logger.warning("[patches] could not register %s", patch.get("id"), exc_info=True)


def open_patches(output_root: str | Path) -> list[dict]:
    """Every app's platform patches that are still in force or awaiting proof."""
    out = []
    for f in sorted(Path(output_root).glob(f"*/.forge/{PATCHES_FILE}")):
        app = f.parent.parent.name
        for p in load_patches(f.parent.parent):
            if p.get("kind") == "platform" and p.get("status") in ("active", "pending"):
                out.append({"app": app, **p})
    return out


def _replace_once(text: str, find: str, replace: str, where: str) -> tuple[str | None, str]:
    """(new text, "") or (None, why not)."""
    if not find:
        return None, "`find` is empty — give the exact text that is there now."
    n = text.count(find)
    if n == 0:
        return None, (f"The text to find is not in {where}. Read it again (it may have changed) and give "
                      "the exact text, spaces and line breaks included.")
    if n > 1:
        return None, f"The text to find appears {n} times in {where}; include more of what surrounds it."
    return text.replace(find, replace, 1), ""


# --------------------------------------------------------------------------- #
# Whether the app's edits still fit
# --------------------------------------------------------------------------- #

#: Why a platform patch retires for good: the platform's own copy carries it.
PLATFORM_HAS_IT = "the platform now has this fix"
_PLATFORM_MOVED = "the platform changed this code; the patch no longer applies"
_TEXT_GONE = "the file no longer holds the text the patch changed"


class Misfit:
    """One of the app's own edits that the file it changes no longer takes."""

    __slots__ = ("file", "patch", "reason", "kind")

    def __init__(self, file: str, patch: str, reason: str, kind: str = "app") -> None:
        self.file, self.patch, self.reason, self.kind = file, patch, reason, kind

    def line(self) -> str:
        return f"`{self.file}` (edit {self.patch}): {self.reason}"

    def as_dict(self) -> dict:
        return {"file": self.file, "patch": self.patch, "reason": self.reason, "kind": self.kind}

    def __repr__(self) -> str:  # pragma: no cover — read in a failing test
        return f"Misfit({self.file!r}, {self.patch!r}, {self.reason!r})"


class EditsNoLongerFit(Exception):
    """An app kept by hand whose own edits the platform's new files would not
    take, each named for its keepers to fit again to the new text or retire.

    `written` says whether the app's folder was written before this was found:
    asked first (`sync_app.hold_edits`) nothing was; found only in the files as
    they came out (`sync_app.settle_edits`) the platform's files were written,
    and these edits are not in them. `cause` is what stopped an edit being
    put back, when something did."""

    def __init__(self, misfits: list[Misfit], *, written: bool = False, cause: str = ""):
        self.misfits, self.written, self.cause = list(misfits), written, cause
        super().__init__(self._words())

    def _words(self) -> str:
        n = len(self.misfits)
        listed = "; ".join(m.line() for m in self.misfits)
        after = " Fit each edit again to the new text, or retire it, then try again."
        if not self.written:
            return (f"{n} of this app's own edits no longer fit{'s' if n == 1 else ''} the platform's new files, "
                    f"so nothing was written: {listed}.{after}")
        said = "The platform's files were written into the app, but "
        if self.cause:
            said += f"this app's own edits could not be put back into them ({self.cause})"
            said += f"; {n} of them {'is' if n == 1 else 'are'} not in the files: {listed}." if n else "."
        else:
            said += f"{n} of this app's own edits {'is' if n == 1 else 'are'} not in them: {listed}."
        return said + after


class EditsUnchecked(EditsNoLongerFit):
    """An app kept by hand whose edits could not be tried on the platform's
    new files at all (the trial itself failed): nothing is written."""

    def __init__(self, cause: str):
        self.misfits, self.written, self.cause = [], False, cause
        Exception.__init__(self, f"This app's own edits could not be tried on the platform's new files ({cause}), "
                                 "so nothing was written. Try again; if it keeps failing, the platform's people "
                                 "need to look at why.")


def _already_in(text: str, find: str, replace: str) -> bool:
    """The edit's result is in the text and nothing of what it changes is left
    outside it (an edit may keep its own `find` inside its `replace`). An edit
    that takes text out holds while that text is not there."""
    if not replace:
        return bool(find) and find not in text
    if replace not in text:
        return False
    if not find or find not in text:
        return True
    return find in replace and text.count(find) == text.count(replace) * replace.count(find)


def _replay(patches: list[dict], text: str | None, fresh: str | None) -> tuple[str | None, list[tuple[dict, str, str]]]:
    """One file's active patches, in the order they were made, over `text`
    (the file as it is now or as a refresh would write it); `fresh` is the
    platform's own copy of the file, when there is one. A later patch may
    look for text an earlier one wrote, so each is tried on the text the ones
    before it left. Returns the text they leave and, per patch, a verdict —
    `fits` (put in), `in` (already there), `platform` (the platform's copy
    carries it: retired for good) or `misfit` — with the reason in words."""
    out: list[tuple[dict, str, str]] = []
    running, fresh_running = text, fresh
    for p in patches:
        find, replace = str(p.get("find") or ""), str(p.get("replace") or "")
        if p.get("kind") == "platform" and fresh is not None:
            if (replace and replace in fresh) or (not replace and find and find not in fresh):
                out.append((p, "platform", PLATFORM_HAS_IT))
                continue
            if not find or find not in (fresh_running or ""):
                out.append((p, "misfit", _PLATFORM_MOVED))
                continue
            if fresh_running is not None and fresh_running.count(find) == 1:
                fresh_running = fresh_running.replace(find, replace, 1)
        if running is None:
            continue                                   # no file to put it in: left as it is
        if _already_in(running, find, replace):
            out.append((p, "in", ""))
            continue
        n = running.count(find) if find else 0
        if n == 1:
            running = running.replace(find, replace, 1)
            out.append((p, "fits", ""))
        elif n == 0:
            out.append((p, "misfit", _TEXT_GONE))
        else:
            out.append((p, "misfit", f"the text the patch changes now appears {n} times in the file"))
    # AN EDIT A LATER ONE CHANGED AGAIN is not missing: its text is gone because the later edit, which is in the
    # file, took it in its `find`.
    for i, (p, verdict, _why) in enumerate(out):
        mine = str(p.get("replace") or "")
        if verdict == "misfit" and mine and any(
                v == "in" and (mine in str(q.get("find") or "") or str(q.get("find") or "") in mine)
                for q, v, _w in out[i + 1:] if str(q.get("find") or "")):
            out[i] = (p, "in", "")
    return running, out


def _active_by_file(patches: list[dict], only: set[str] | None = None) -> dict[str, list[dict]]:
    by: dict[str, list[dict]] = {}
    for p in patches:
        rel = str(p.get("path") or "")
        if p.get("status") == "active" and rel and (only is None or rel in only):
            by.setdefault(rel, []).append(p)
    return by


def misfits(output_dir: str | Path, new_texts: dict[str, str]) -> list[Misfit]:
    """The app's active edits that would no longer fit if each file in
    `new_texts` (app-relative path -> the text a refresh would write) were
    written. Pure: reads the patch record, writes nothing. An edit the new
    text already carries, or a platform edit the platform's new copy has
    folded in, is not a misfit."""
    found: list[Misfit] = []
    for rel, group in _active_by_file(load_patches(output_dir), set(new_texts)).items():
        text = new_texts[rel]
        _final, verdicts = _replay(group, text, text)
        found += [Misfit(rel, str(p.get("id") or ""), why, str(p.get("kind") or "app"))
                  for p, verdict, why in verdicts if verdict == "misfit"]
    return found


def missing_edits(output_dir: str | Path) -> list[Misfit]:
    """The app's active edits that are not in their files as the files are
    now: each should read as already in (`_replay`). What a refresh wrote is
    checked here, not what a trial of it said it would write."""
    app = Path(output_dir) / "app"
    found: list[Misfit] = []
    for rel, group in _active_by_file(load_patches(output_dir)).items():
        try:
            text = (app / rel).read_text("utf-8")
        except (OSError, UnicodeDecodeError):
            found += [Misfit(rel, str(p.get("id") or ""), "the file is not there", str(p.get("kind") or "app"))
                      for p in group]
            continue
        _final, verdicts = _replay(group, text, None)
        found += [Misfit(rel, str(p.get("id") or ""), why or "the edit is not in the file",
                         str(p.get("kind") or "app"))
                  for p, verdict, why in verdicts if verdict != "in"]
    return found


def active_ids(output_dir: str | Path) -> set[str]:
    """The ids of the app's edits in force now."""
    return {str(p.get("id")) for p in load_patches(output_dir) if p.get("status") == "active" and p.get("id")}


def retired_since(output_dir: str | Path, before: set[str]) -> list[Misfit]:
    """Which of the edits in force at `before` (`active_ids`) have retired
    since, each with why — for the person who set the refresh going."""
    return [Misfit(str(p.get("path") or ""), str(p.get("id")), str(p.get("note") or "retired"),
                   str(p.get("kind") or "app"))
            for p in load_patches(output_dir)
            if str(p.get("id")) in before and p.get("status") == "retired"]


def reapply(output_dir: str | Path, *, keep: bool | None = None) -> list[str]:
    """Bring every kept patch back after something rewrote its file, in the
    order the patches were made, and retire a platform patch whose spot the
    platform has since changed. In an app kept by hand (`keep`, read from its
    marker when not given) an edit that no longer fits is left in force for
    its keepers, never retired behind them. Returns one line per patch that
    moved."""
    if keep is None:
        from services.learning.events import kept_by_hand
        keep = bool(kept_by_hand(output_dir))
    app = Path(output_dir) / "app"
    said: list[str] = []
    with amending(output_dir) as patches:
        for rel, group in _active_by_file(patches).items():
            target = app / rel
            try:
                text: str | None = target.read_text("utf-8")
            except OSError:
                text = None
            has_platform = any(p.get("kind") == "platform" for p in group)
            final, verdicts = _replay(group, text, platform_text(rel) if has_platform else None)
            for p, verdict, why in verdicts:
                label = "platform patch" if p.get("kind") == "platform" else "patch"
                if verdict == "fits":
                    said.append(f"{rel}: patch {p.get('id')} put back")
                elif verdict == "platform" or (verdict == "misfit" and not keep):
                    p.update(status="retired", note=why, retired=_now())
                    _register(output_dir, p)
                    said.append(f"{rel}: {label} {p.get('id')} retired — {why}")
                elif verdict == "misfit":
                    said.append(f"{rel}: {label} {p.get('id')} no longer fits — {why}; left in force for the "
                                "app's keepers to fit again or retire")
            if text is not None and final is not None and final != text:
                target.write_text(final, "utf-8")
    if said:
        logger.info("[patches] %s: %s", Path(output_dir).name, "; ".join(said))
    return said


def settle(output_dir: str | Path, ids: list[str], proven: bool) -> list[str]:
    """A turn's pending platform patches: kept when a try after them passed,
    taken back when not. Returns what the person is told."""
    if not ids:
        return []
    app = Path(output_dir) / "app"
    said: list[str] = []
    with amending(output_dir) as patches:
        for p in patches:
            if p.get("id") not in ids or p.get("status") != "pending":
                continue
            if proven:
                p.update(status="active", proven=_now())
                said.append(f"Kept the platform patch to `{p.get('path')}` for this app — a try after it passed — "
                            "and filed it for the platform to fold in.")
            else:
                target = app / str(p.get("path"))
                try:
                    text = target.read_text("utf-8")
                    if str(p.get("replace")) in text:
                        target.write_text(text.replace(str(p.get("replace")), str(p.get("find")), 1), "utf-8")
                except OSError:
                    pass
                p.update(status="reverted", note="no try after it passed", retired=_now())
                said.append(f"Took back the change to `{p.get('path')}`: no try after it showed it fixed anything.")
            _register(output_dir, p)
    return said


# --------------------------------------------------------------------------- #
# The edits
# --------------------------------------------------------------------------- #

def _app_rel(output_dir: str, path: str) -> tuple[str | None, str]:
    from services.smith.reads import ReadRefused, _jail, _secret_name
    try:
        target = _jail(output_dir, path)
    except ReadRefused as exc:
        return None, str(exc)
    app = (Path(output_dir) / "app").resolve()
    if app not in target.parents:
        return None, f"`{path}` is not a file of the application (`app/`)."
    rel = target.relative_to(app).as_posix()
    if any(rel.startswith(n) or f"/{n}" in f"/{rel}" for n in _NEVER):
        return None, f"`{path}` is built or installed output; change its source instead."
    if _secret_name(target):
        return None, f"`{path}` holds credentials and is not edited here."
    return rel, ""


def edit_file(output_dir: str, path: str, find: str, replace: str, why: str = "") -> dict:
    """Change `find` (exact, once) to `replace` in an app file. Returns
    `{applied, said, finding, touched, kind, patch}`."""
    from services.blueprint.service import BlueprintService

    rel, refused = _app_rel(output_dir, path)
    if rel is None:
        return {"applied": False, "said": "", "finding": refused, "touched": []}
    try:
        svc = BlueprintService.load(output_dir=str(output_dir))
        doc = svc.doc
    except FileNotFoundError:
        svc, doc = None, {}
    kind = classify(doc, rel)
    why = " ".join(str(why or "").split())

    if kind["kind"] == "definition":
        return {"applied": False, "said": "", "touched": [], "kind": "definition",
                "finding": (f"`{rel}` is written from the definition — {kind['section']} — and an edit here "
                            "would be written over on the next turn and disagree with what every check "
                            "reads. Make the edit in the definition with `edit_definition` (read_section "
                            "shows its text); the app is written out again from it.")}

    if kind["kind"] == "page" and svc is not None:
        return _edit_page(svc, output_dir, rel, kind, find, replace, why)

    target = Path(output_dir) / "app" / rel
    try:
        text = target.read_text("utf-8")
    except FileNotFoundError:
        return {"applied": False, "said": "", "touched": [],
                "finding": f"There is no `{rel}` in the app. `list_files` shows what is there."}
    except UnicodeDecodeError:
        return {"applied": False, "said": "", "touched": [], "finding": f"`{rel}` is not a text file."}
    new, why_not = _replace_once(text, find, replace, f"`{rel}`")
    if new is None:
        return {"applied": False, "said": "", "touched": [], "finding": why_not}
    target.write_text(new, "utf-8")
    turn = _TURN.get()
    patch = {"id": uuid.uuid4().hex[:10], "path": rel, "kind": kind["kind"], "find": find, "replace": replace,
             "why": why, "at": _now(), "status": "pending" if kind["kind"] == "platform" else "active",
             **({"turn": turn} if turn else {})}
    with amending(output_dir) as patches:
        patches.append(patch)
    _register(output_dir, patch)
    if kind["kind"] == "platform":
        said = (f"Changed the platform's `{rel}` for this app" + (f": {why}" if why else "") +
                " — kept only if a try after it passes.")
    else:
        said = f"Changed `{rel}`" + (f": {why}" if why else "") + "."
    return {"applied": True, "said": said, "finding": "", "touched": [f"app/{rel}"],
            "kind": kind["kind"], "patch": patch["id"]}


def _edit_page(svc: Any, output_dir: str, rel: str, kind: dict, find: str, replace: str, why: str) -> dict:
    from services.blueprint.app_sdk import code_page_files
    from services.blueprint.ui_engineer import typecheck

    row = next(r for r in svc.doc.get("pageCode") or [] if isinstance(r, dict) and str(r.get("page")) == kind["page"])
    key = kind["key"]
    current = (str((row.get("parts") or {}).get(key[6:]) or "") if key.startswith("parts.")
               else str(row.get(key) or ""))
    new, why_not = _replace_once(current, find, replace, f"`{rel}` (as the page's code holds it)")
    if new is None:
        return {"applied": False, "said": "", "touched": [], "finding": why_not}
    edited = json.loads(json.dumps(row))
    if key.startswith("parts."):
        edited.setdefault("parts", {})[key[6:]] = new
    else:
        edited[key] = new
    app_root = Path(output_dir) / "app"
    try:
        errors = typecheck(svc.doc, app_root, kind["page"], str(edited.get("load") or ""),
                           str(edited.get("view") or ""), parts=edited.get("parts") or None)
    except Exception as exc:  # noqa: BLE001 — no compiler is not a pass
        return {"applied": False, "said": "", "touched": [],
                "finding": f"`{rel}` was not changed: it could not be type-checked ({type(exc).__name__}: {exc})."}
    if errors:
        return {"applied": False, "said": "", "touched": [],
                "finding": f"`{rel}` was not changed — it would not compile:\n" + "\n".join(errors[:8])}
    before = svc.snapshot()
    row.clear()
    row.update(edited)
    try:
        svc.commit(user_request=why or f"Edit {rel}", smith_interpretation=f"Edited {rel}", before=before,
                   affected=[kind["page"]] if re.match(r"^PAGE-\d{3,}$", kind["page"]) else [])
    except Exception as exc:  # noqa: BLE001 — the document refused it; nothing is written
        svc.doc = before
        return {"applied": False, "said": "", "touched": [], "finding": f"`{rel}` was not changed: {exc}"}
    touched = []
    for path, content in code_page_files(svc.doc, row).items():
        dest = app_root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists() or dest.read_text("utf-8") != content:
            dest.write_text(content, "utf-8")
            touched.append(f"app/{path}")
    return {"applied": True, "said": f"Changed `{rel}`" + (f": {why}" if why else "") + ".",
            "finding": "", "touched": touched or [f"app/{rel}"], "kind": "page"}


def _locate(doc: dict, name: str) -> tuple[Any, Any, Any]:
    """(parent, key, node) for a dotted section name, as `read_section` reads it."""
    from services.smith.reads import _item
    parent, key, node = None, None, doc
    for part in [p for p in (name or "").split(".") if p]:
        if isinstance(node, dict) and part in node:
            parent, key, node = node, part, node[part]
        elif isinstance(node, list) and _item(node, part) is not None:
            item = _item(node, part)
            parent, key, node = node, node.index(item), item
        else:
            return None, None, None
    return parent, key, node


#: The contract's own checks, by the section an edit reaches.
def _check(section_root: str, doc: dict, body: Any, natural_key: str) -> None:
    from services.blueprint import agent_contract as ac
    sec = {"data": "data.entities"}.get(section_root, section_root)
    proposals = [ac.ArtifactProposal(section=sec, natural_key=natural_key or sec, body=body)]
    if sec == "widgets":
        # THE WIDGETS ARE CHECKED AS A SET: every page's charts and metrics are
        # counted across all of them. One edited widget checked alone read as
        # an app with no charts, and every widget edit was refused (m1dck85j,
        # 2026-10-13). The set as it stands after the edit goes instead.
        proposals = [ac.ArtifactProposal(section="widgets", natural_key=str(w.get("id") or w.get("key") or ""), body=w)
                     for w in doc.get("widgets") or [] if isinstance(w, dict)
                     and str(w.get("status") or "").upper() not in ("DEPRECATED", "REMOVED")]
    result = ac.AgentResult(task_id="smith-edit", agent="smith", proposals=proposals)
    for check in (ac.check_workflow_steps, ac.check_business_rules, ac.check_entity_fields,
                  ac.check_page_content, ac.check_page_access, ac.check_role_doors, ac.check_navigation,
                  ac.check_analytics, ac.check_security):
        check(result, doc)


def edit_definition(output_dir: str, section: str, find: str, replace: str, why: str = "",
                    edits: list[dict] | None = None) -> dict:
    """Change `find` to `replace` in one part of the definition — the text
    `read_section(section)` shows — check it as the build would, record it,
    and write the app out again from it.

    `edits` carries more of the same, `{section, find, replace}` each, applied
    with the first as ONE change: all of them land or none do, and the app is
    written out once. One edit was one step, so a fix that is the same change
    in fourteen places — AquaTrack's tiles each needing the period their label
    named — ran out of a turn's steps before half of it landed (m1dck85j,
    2026-10-13)."""
    from services.blueprint.service import BlueprintService
    from services.smith.sync_app import sync

    try:
        svc = BlueprintService.load(output_dir=str(output_dir))
    except FileNotFoundError:
        return {"applied": False, "said": "", "touched": [], "finding": "This project has no definition yet."}
    # THE OUTER SECTION IS AN EDIT ONLY WHEN IT CARRIES TEXT TO FIND. Smith
    # sent `section: "widgets"` with the edits in the list, and the empty outer
    # find refused all of them, five times (m1dck85j, 2026-10-13). Without a
    # find it is where the list's edits are: an entry without a section takes
    # it, and an entry's short name ("WIDGET-007") is read inside it.
    wanted = [{"section": section, "find": find, "replace": replace}] if section and find else []
    for e in edits or []:
        if not isinstance(e, dict):
            continue
        own = str(e.get("section") or "")
        if not own:
            own = section
        elif section and _locate(svc.doc, own)[2] is None and _locate(svc.doc, f"{section}.{own}")[2] is not None:
            own = f"{section}.{own}"
        wanted.append({**e, "section": own})
    if not wanted:
        return {"applied": False, "said": "", "touched": [], "finding": "No edit was given: name a `section`, `find` and `replace`."}
    before = svc.snapshot()
    changed: list[tuple[str, Any]] = []
    for i, e in enumerate(wanted):
        sec = str(e.get("section") or "")
        where = f"`{sec}`" + (f" (edit {i + 1} of {len(wanted)})" if len(wanted) > 1 else "")
        parent, key, node = _locate(svc.doc, sec)
        if node is None or parent is None:
            svc.doc = before
            return {"applied": False, "said": "", "touched": [],
                    "finding": f"The definition has no {where}. `read_section` with a top-level name lists what is there."
                               + (" Nothing was changed." if len(wanted) > 1 else "")}
        text = json.dumps(node, indent=1, ensure_ascii=False)
        new, why_not = _replace_once(text, str(e.get("find") or ""),
                                     str(e.get("replace") if e.get("replace") is not None else ""), where)
        if new is None:
            svc.doc = before
            return {"applied": False, "said": "", "touched": [],
                    "finding": why_not + (" Nothing was changed." if len(wanted) > 1 else "")}
        try:
            value = json.loads(new)
        except ValueError as exc:
            svc.doc = before
            return {"applied": False, "said": "", "touched": [],
                    "finding": f"{where} would no longer be valid JSON after that edit: {exc}."
                               + (" Nothing was changed." if len(wanted) > 1 else "")}
        parent[key] = value
        changed.append((sec, value))
    sections = list(dict.fromkeys(sec for sec, _ in changed))
    try:
        svc.validate()
        for sec, value in changed:
            root = sec.split(".")[0]
            natural = str((value.get("name") or value.get("id")) if isinstance(value, dict) else "")
            _check(root, svc.doc, value if isinstance(value, dict) else {root: value}, natural)
        if any(sec.split(".")[0] == "workflows" for sec, _ in changed):
            # WRITTEN OUT BEFORE IT IS KEPT. A workflow the projection cannot
            # write stops EVERY workflow of the app being written (a guard
            # node twice did, 2026-10-07): tried in a scratch folder first.
            import tempfile
            from services.blueprint.projection import project_workflows
            with tempfile.TemporaryDirectory() as scratch:
                project_workflows(svc.doc, scratch)
        affected = list(dict.fromkeys(str(v.get("id")) for _, v in changed if isinstance(v, dict) and re.match(
            r"^[A-Z]+-\d{3,}$", str(v.get("id") or ""))))
        label = ", ".join(sections)
        svc.commit(user_request=why or f"Edit {label}", smith_interpretation=f"Edited {label}",
                   before=before, affected=affected)
    except Exception as exc:  # noqa: BLE001 — the contract's words go back to the loop
        svc.doc = before
        return {"applied": False, "said": "", "touched": [],
                "finding": f"`{', '.join(sections)}` was not changed — the definition refuses it: {exc}"}
    try:
        out = sync(svc, str(Path(output_dir) / "app"))
    except EditsNoLongerFit as exc:
        # The definition changed; the app kept by hand was not brought in step, and the turn hears why.
        return {"applied": True, "touched": [f"definition:{s}" for s in sections], "finding": "",
                "said": f"Changed {', '.join(sections)} in the definition. The app was not brought in step with it: {exc}"}
    moved = out["changed"] + out["added"] + out["removed"]
    return {"applied": True,
            "said": f"Changed {', '.join(sections)}" + (f": {' '.join(str(why).split())}" if why else "") + ".",
            "finding": "", "touched": [f"app/{m}" for m in moved] or [f"definition:{s}" for s in sections]}


__all__ = ["EditsNoLongerFit", "EditsUnchecked", "Misfit", "active_ids", "amending", "another_turns", "classify",
           "current_turn", "edit_definition", "edit_file", "load_patches", "misfits", "missing_edits", "open_patches",
           "patches_by", "platform_text", "reapply", "retired_since", "settle"]
