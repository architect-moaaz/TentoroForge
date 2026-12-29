"""A fix is proven on a copy before it touches the app (plan §10, step 4).

1. A throwaway copy of the app, with its own copy of the data (`trials.Bench`).
2. **Reproduce first**: the failing action must fail on the copy before the
   fix. If it cannot be made to fail, the fix is not applied and the error stays
   open: a fix for something nobody can show is a guess.
3. The fix goes on the copy. Then the failing action must pass, the files it
   touched must compile, and every expected-behaviour statement that passed
   last time must still pass. A fix that changes the data model starts a fresh
   copy of the data, so the change runs on copied data first.

The copy is the app as it is on disk, uncommitted work included: that is what
the fix will meet. Smith's own edits were already taken off it (`guard`).

A copy sends nothing out (`copy_guard.cjs`): it runs with the app's own
settings and a copy of its data, so mail, push, payments and connected systems
would otherwise be reached for real. A copy is made only with room to spare
on the disk, and one a stopped backend left behind is swept (`sweep_copies`).
"""
from __future__ import annotations

import contextlib
import fcntl
import logging
import os
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

from services.learning import events

logger = logging.getLogger(__name__)

_SCHEMA = re.compile(r"(^|/)(prisma/|drizzle/|migrations?/|schema\.(ts|prisma|sql)$|db/schema)")


class ProofUnavailable(RuntimeError):
    """The copy could not be made or started. Nothing is applied."""


def action_of(exc: dict[str, Any]) -> dict[str, Any] | None:
    """What a person did when the error happened, so it can be done again."""
    if exc.get("workflow_id"):
        return {"kind": "workflow", "workflow": exc["workflow_id"], "as": ""}
    url, method = exc.get("request_url"), (exc.get("request_method") or "GET").upper()
    if url:
        path = re.sub(r"^[a-z]+://[^/]+", "", str(url)) or "/"
        if path.startswith("/api/"):
            return {"kind": "request", "method": method, "path": path, "as": ""}
        return {"kind": "page", "route": path.split("?", 1)[0], "as": ""}
    if exc.get("page_route"):
        return {"kind": "page", "route": exc["page_route"], "as": ""}
    return None


# ── git, for the patch a fix is ────────────────────────────────────────────


def _git(cwd: str | Path, *args: str, stdin: str | None = None, check: bool = True) -> str:
    proc = subprocess.run(["git", *args], cwd=str(cwd), input=stdin, capture_output=True, text=True, timeout=120)
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])}: {(proc.stderr or proc.stdout).strip()[:300]}")
    return proc.stdout


def head(output_dir: str | Path) -> str | None:
    try:
        return _git(output_dir, "rev-parse", "HEAD").strip() or None
    except (RuntimeError, OSError):
        return None


def apply_patch(where: str | Path, patch: str, *, check_only: bool = False) -> tuple[bool, str]:
    if not patch.strip():
        return False, "the fix changes nothing"
    args = ["apply", "--whitespace=nowarn"] + (["--check"] if check_only else []) + ["-"]
    proc = subprocess.run(["git", *args], cwd=str(where), input=patch, capture_output=True, text=True, timeout=120)
    return proc.returncode == 0, (proc.stderr or proc.stdout).strip()[:500]


def files_of(patch: str) -> list[str]:
    return sorted(set(re.findall(r"^\+\+\+ b/(.+)$", patch, re.M)) | set(re.findall(r"^diff --git a/\S+ b/(\S+)", patch, re.M)))


# ── the copy ───────────────────────────────────────────────────────────────


class Runner(Protocol):
    def act(self, action: dict[str, Any]) -> tuple[bool, str]: ...
    def apply(self, patch: str) -> tuple[bool, str]: ...
    def typecheck(self, files: list[str]) -> list[str]: ...
    def statements(self, items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]: ...
    def close(self) -> None: ...


_NAMES = ("node_modules", ".next", ".next-*", ".git", ".forge-check", ".forge-jit", "*.log")
#: Forge's history of the app, never read by a running copy: on a large app the
#: Blueprint's old versions alone were 10 GB.
_HISTORY = (".forge/blueprint/versions", ".forge/figma", ".forge/backups", ".forge/trials", ".forge/runs",
            ".forge/editor", ".forge/learning")
#: Free disk a copy must leave, in GB, counting what it copies and builds.
DISK_FLOOR_GB = float(os.environ.get("FORGE_LEARNING_DISK_FLOOR_GB") or 12)
#: What a copy's dev server builds beside what is copied.
BUILD_ROOM_GB = 1.5
GUARD_JS = Path(__file__).with_name("copy_guard.cjs")
#: What a copy's server prints because it sends nothing out, never the app's fault: the held call itself, and
#: Next falling back to a system font it could not fetch (the page still renders).
QUIET = ("[forge-copy]", "from Google Fonts")
#: Calls a page makes for itself that change nothing anywhere: held, but never the reason a step failed.
HARMLESS = frozenset({"fonts.googleapis.com", "fonts.gstatic.com", "registry.npmjs.org"})


def _ignore_for(source: Path):
    names = shutil.ignore_patterns(*_NAMES)

    def ignore(folder: str, entries: list[str]) -> set[str]:
        out = set(names(folder, entries))
        rel = os.path.relpath(folder, source).replace(os.sep, "/")
        for entry in entries:
            if (entry if rel == "." else f"{rel}/{entry}") in _HISTORY:
                out.add(entry)
        return out

    return ignore


def no_room(source: str | Path) -> str:
    """Why a proof copy of `source` does not fit on this disk now, or "" when it does: the copy and the room its
    build needs, with `DISK_FLOOR_GB` still free after. Asked before anything is spent on a fix that could not be
    proven."""
    need = copy_size(source) + int(BUILD_ROOM_GB * 2**30)
    parent = events.home() / "copies"
    parent.mkdir(parents=True, exist_ok=True)
    os.chmod(parent, 0o700)  # a copy holds the app's settings files
    free = shutil.disk_usage(parent).free
    if free - need < DISK_FLOOR_GB * 2**30:
        return (f"not enough disk for a copy: {free / 2**30:.1f} GB free, a copy needs {need / 2**30:.1f} GB and "
                f"{DISK_FLOOR_GB:g} GB must stay free")
    return ""


def copy_size(source: str | Path) -> int:
    """What `CopyRunner` would copy, in bytes."""
    source = Path(source)
    ignore = _ignore_for(source)
    total = 0
    for here, dirs, files in os.walk(source):
        skipped = ignore(here, dirs + files)
        dirs[:] = [d for d in dirs if d not in skipped]
        for f in files:
            if f not in skipped:
                with contextlib.suppress(OSError):
                    total += os.lstat(os.path.join(here, f)).st_size
    return total


def _settings_as_the_original(source: Path, copy: Path) -> None:
    """Each settings file (`.env*`) in the copy: the original's mode, and its owner where this process may set
    it; where it may not, readable by this process alone."""
    for here, dirs, files in os.walk(copy):
        dirs[:] = [d for d in dirs if d != "node_modules"]
        for name in files:
            if not name.startswith(".env"):
                continue
            mine = Path(here) / name
            theirs = source / mine.relative_to(copy)
            try:
                st = os.lstat(theirs)
            except OSError:
                continue
            os.chmod(mine, st.st_mode & 0o7777)
            try:
                os.chown(mine, st.st_uid, st.st_gid)
            except OSError:
                if os.lstat(mine).st_uid != st.st_uid:
                    os.chmod(mine, 0o600)


def sweep_copies() -> int:
    """Copies whose maker has stopped (its lock is free), removed."""
    root = events.home() / "copies"
    if not root.exists():
        return 0
    gone = 0
    for folder in root.iterdir():
        lock = folder / ".copy.lock"
        if not lock.exists() and time.time() - folder.stat().st_mtime < 600:
            continue  # being made
        with open(lock, "a+") as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            shutil.rmtree(folder, ignore_errors=True)
            gone += 1
    return gone


class CopyRunner:
    """The app as it is on disk, copied, with a running copy of its data that reaches nothing outside."""

    def __init__(self, output_dir: str | Path):
        self.source = Path(output_dir)
        self.dir = events.home() / "copies" / f"{self.source.name}-{uuid.uuid4().hex[:8]}"
        self._lock: Any = None
        sweep_copies()
        why = no_room(self.source)
        if why:
            raise ProofUnavailable(why)
        try:
            self.dir.mkdir()
            self._lock = open(self.dir / ".copy.lock", "a+")
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            shutil.copytree(self.source, self.dir, ignore=_ignore_for(self.source), symlinks=True,
                            dirs_exist_ok=True)
            _settings_as_the_original(self.source, self.dir)
            modules = self.source / "app" / "node_modules"
            if modules.exists():
                os.symlink(modules, self.dir / "app" / "node_modules")
        except OSError as exc:
            self.close()
            raise ProofUnavailable(f"could not copy the app: {exc}") from exc
        from services.smith.trials import Bench

        self.bench = Bench(str(self.dir), idle_s=0)
        guard = str(GUARD_JS)
        self.bench.extra_env = {"NODE_OPTIONS": f'--require "{guard}"' if " " in guard else f"--require {guard}"}
        self.bench.quiet = QUIET
        self._doc: dict | None = None

    def doc(self) -> dict:
        if self._doc is None:
            from services.blueprint.service import BlueprintService
            try:
                self._doc = BlueprintService.load(output_dir=str(self.dir)).doc
            except Exception:  # noqa: BLE001
                self._doc = {}
        return self._doc

    def _held_since(self, at: int) -> list[str]:
        """Outgoing calls the copy held (`copy_guard.cjs`) since `at` in its server log."""
        try:
            data = self.bench.log.read_bytes()
            fresh = data[at if at <= len(data) else 0:].decode("utf-8", "replace")  # emptied when the server started
        except OSError:
            return []
        return sorted(set(re.findall(r"\[forge-copy\] held an outgoing connection to (\S+?):", fresh)) - HARMLESS)

    def act(self, action: dict[str, Any]) -> tuple[bool, str]:
        """The action on the copy. One that failed after the copy held a call it made outside is not a fault of
        the app: it is reported as not tried (`ProofUnavailable`), never as broken."""
        try:
            at = self.bench.log.stat().st_size
        except (OSError, AttributeError):
            at = 0
        failed, said = self._act(action)
        held = self._held_since(at) if failed else []
        if held:
            raise ProofUnavailable(f"it needs a call outside the app ({', '.join(held[:3])}), which a copy never "
                                   f"makes, so it cannot be tried here")
        return failed, said

    def _act(self, action: dict[str, Any]) -> tuple[bool, str]:
        from services.smith import trials

        try:
            if action["kind"] == "workflow":
                said = trials.try_workflow(self.bench, self.doc(), action["workflow"], action.get("input") or {},
                                           action.get("as") or "")
            elif action["kind"] == "request":
                said = trials.try_request(self.bench, self.doc(), action.get("method") or "GET", action["path"],
                                          action.get("body"), action.get("as") or "")
            else:
                said = trials.open_page(self.bench, self.doc(), action["route"], action.get("as") or "")
        except trials.TrialUnavailable as exc:
            raise ProofUnavailable(str(exc)) from exc
        return trials.failed(said), said

    def apply(self, patch: str) -> tuple[bool, str]:
        ok, said = apply_patch(self.dir, patch)
        if ok:
            self._doc = None
            if any(_SCHEMA.search(f) for f in files_of(patch)):
                self.bench.reset()  # a fresh copy of the data, made with the new data model
        return ok, said

    def typecheck(self, files: list[str]) -> list[str]:
        root = self.dir / "app"
        tsc = shutil.which("tsc", path=str(root / "node_modules" / ".bin"))
        mine = [f[len("app/"):] for f in files if f.startswith("app/") and f.endswith((".ts", ".tsx"))]
        if not tsc or not mine:
            return []
        proc = subprocess.run([tsc, "--noEmit", "-p", "tsconfig.json", "--pretty", "false"], cwd=str(root),
                              capture_output=True, text=True, timeout=300)
        return [l for l in (proc.stdout + proc.stderr).splitlines() if any(l.startswith(m) for m in mine)][:20]

    def statements(self, items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        out = {}
        for item in items:
            try:
                failed, said = self.act(item)
            except ProofUnavailable as exc:
                out[item["id"]] = {"passed": None, "said": str(exc)[:200]}
                continue
            out[item["id"]] = {"passed": not failed, "said": said.split("\n", 1)[0][:200]}
        return out

    def close(self) -> None:
        bench = getattr(self, "bench", None)
        if bench is not None:
            bench.close()
        shutil.rmtree(self.dir, ignore_errors=True)
        if self._lock is not None:
            with contextlib.suppress(OSError):
                self._lock.close()
            self._lock = None


# ── the proof ──────────────────────────────────────────────────────────────


@dataclass
class Proof:
    passed: bool = False
    reproduced: bool | None = None
    fixed: bool | None = None
    compiles: bool | None = None
    statements: dict[str, Any] = field(default_factory=dict)
    data_model: bool = False
    why: str = ""
    said_before: str = ""
    said_after: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def prove(output_dir: str | Path, action: dict[str, Any] | None, patch: str, *,
          statements: list[dict[str, Any]] | None = None, last_results: dict[str, Any] | None = None,
          runner_factory: Callable[[str | Path], Runner] = CopyRunner, preventive: bool = False) -> Proof:
    """Reproduce, fix, compile, act again, and keep what worked.

    `preventive`: a fix proven elsewhere, brought to an app that has not hit the
    error. There is nothing to reproduce, so it must apply cleanly, compile, and
    break none of the app's statements that held.
    """
    proof = Proof(data_model=any(_SCHEMA.search(f) for f in files_of(patch)))
    if not patch.strip():
        proof.why = "the fix changes nothing"
        return proof
    if action is None and not preventive:
        proof.why = "nothing to try: the error names no page, request or process"
        return proof
    try:
        runner = runner_factory(output_dir)
    except ProofUnavailable as exc:
        proof.why = str(exc)
        return proof
    try:
        if action is not None:
            failed, proof.said_before = runner.act(action)
            proof.reproduced = failed
            if not failed:
                proof.why = "it could not be made to fail on a copy, so the fix was not applied"
                return proof
        ok, said = runner.apply(patch)
        if not ok:
            proof.why = f"the fix does not apply: {said}"
            return proof
        errors = runner.typecheck(files_of(patch))
        proof.compiles = not errors
        if errors:
            proof.why = "the fix does not compile: " + "; ".join(errors[:3])
            return proof
        if action is not None:
            failed, proof.said_after = runner.act(action)
            proof.fixed = not failed
            if failed:
                proof.why = "the failing action still fails with the fix"
                return proof
        held = [s for s in (statements or []) if ((last_results or {}).get(s["id"]) or {}).get("passed")]
        results = runner.statements(held) if held else {}
        broken = [sid for sid, r in results.items() if r.get("passed") is False]
        proof.statements = {"run": len(results), "passed": sum(1 for r in results.values() if r.get("passed")),
                            "broken": broken}
        if broken:
            proof.why = f"the fix breaks {len(broken)} thing(s) that worked: {', '.join(broken[:3])}"
            return proof
        proof.passed = True
        proof.why = ("failed before the fix, passes with it, compiles, and breaks nothing that worked"
                     if action is not None else "applies cleanly, compiles, and breaks nothing that worked")
        return proof
    except ProofUnavailable as exc:
        proof.why = str(exc)
        return proof
    finally:
        try:
            runner.close()
        except Exception:  # noqa: BLE001
            logger.warning("[learning] copy not cleaned up", exc_info=True)
