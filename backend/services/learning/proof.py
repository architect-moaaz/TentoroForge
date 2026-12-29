"""A fix is proven on a copy before it touches the app (plan §10, step 4).

1. A throwaway copy of the app, with its own copy of the data (`trials.Bench`).
2. **Reproduce first**: the failing action must fail on the copy before the
   fix. If it cannot be made to fail, the fix is not applied and the error stays
   open: a fix for something nobody can show is a guess.
3. The fix goes on the copy. Then the failing action must pass, the files it
   touched must compile, and every expected-behaviour statement that passed
   last time must still pass. A fix that changes the data model starts a fresh
   copy of the data, so the change runs on copied data first.

The copy is made from the app's last commit, so nothing unproven is in it.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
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


def take_patch(output_dir: str | Path, paths: list[str]) -> str:
    """The uncommitted change to `paths` as a patch, and the paths put back as committed."""
    if not paths:
        return ""
    _git(output_dir, "add", "--intent-to-add", "--", *paths, check=False)
    patch = _git(output_dir, "diff", "--binary", "HEAD", "--", *paths, check=False)
    tracked = set(_git(output_dir, "ls-tree", "-r", "--name-only", "HEAD", "--", *paths, check=False).split())
    _git(output_dir, "reset", "-q", "--", *paths, check=False)
    for rel in paths:
        if rel in tracked:
            _git(output_dir, "checkout", "HEAD", "--", rel, check=False)
        else:
            target = Path(output_dir) / rel
            if target.is_file():
                target.unlink()
    return patch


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


_IGNORE = shutil.ignore_patterns("node_modules", ".next", ".next-*", ".git", ".forge-check", "*.log", "copies")


class CopyRunner:
    """The app at its last commit, copied, with a running copy of its data."""

    def __init__(self, output_dir: str | Path):
        self.source = Path(output_dir)
        self.dir = events.home() / "copies" / f"{self.source.name}-{uuid.uuid4().hex[:8]}"
        try:
            self.dir.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(self.source, self.dir, ignore=_IGNORE, symlinks=True)
            # The copy is the last commit: anything uncommitted in the app is put back as committed.
            if (self.source / ".git").exists():
                for rel in _git(self.source, "diff", "--name-only", "HEAD", check=False).split():
                    blob = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=str(self.source),
                                          capture_output=True, timeout=60)
                    target = self.dir / rel
                    if blob.returncode == 0:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(blob.stdout)
                    elif target.exists():
                        target.unlink()
            modules = self.source / "app" / "node_modules"
            if modules.exists():
                os.symlink(modules, self.dir / "app" / "node_modules")
        except OSError as exc:
            self.close()
            raise ProofUnavailable(f"could not copy the app: {exc}") from exc
        from services.smith.trials import Bench

        self.bench = Bench(str(self.dir), idle_s=0)
        self._doc: dict | None = None

    def doc(self) -> dict:
        if self._doc is None:
            from services.blueprint.service import BlueprintService
            try:
                self._doc = BlueprintService.load(output_dir=str(self.dir)).doc
            except Exception:  # noqa: BLE001
                self._doc = {}
        return self._doc

    def act(self, action: dict[str, Any]) -> tuple[bool, str]:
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
