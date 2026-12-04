"""What the three steps share: the briefs, where a run lives, what it cost."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, Iterable

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent.parent
REPO = BACKEND.parent
#: Runs sit beside the apps Forge builds, not inside the repo's tracked files.
DEFAULT_ROOT = REPO / "output" / "design-bench"

_LABEL = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")


def briefs(only: Iterable[str] = ()) -> list[dict[str, str]]:
    """The fixed briefs, in file order; ``only`` picks some by id."""
    every = json.loads((HERE / "briefs.json").read_text("utf-8"))
    wanted = [b for b in only if b]
    if not wanted:
        return every
    known = {b["id"]: b for b in every}
    unknown = [w for w in wanted if w not in known]
    if unknown:
        raise SystemExit(f"no such brief: {', '.join(unknown)} (known: {', '.join(known)})")
    return [known[w] for w in wanted]


def check_label(label: str) -> str:
    """A label names one side of a comparison: `base-3e330674`, `new-sample-data`.
    It becomes part of a directory and of the usage ledger's project name, so
    it is kept to lowercase letters, digits and dashes."""
    if not _LABEL.match(label or ""):
        raise SystemExit(f"a label is lowercase letters, digits and dashes (got {label!r})")
    return label


def run_dir(root: Path, label: str, brief_id: str) -> Path:
    """One build of one brief. Its directory name is also the project the
    usage ledger tags every call with (the application id is the directory's
    name), so it is unique per label and brief."""
    return Path(root) / label / f"bench-{label}-{brief_id}"


def runs_of(root: Path, label: str) -> list[Path]:
    """Every built run under a label, in brief order."""
    order = {b["id"]: i for i, b in enumerate(briefs())}
    found = [p for p in (Path(root) / label).glob("bench-*") if p.is_dir() and (p / "bench.json").exists()]
    return sorted(found, key=lambda p: order.get(json.loads((p / "bench.json").read_text("utf-8")).get("brief"), 99))


def entry_cost(e: dict[str, Any]) -> float:
    """The ledger's own rule: the SDK's reported cost when it gave one, else
    the estimate from the tokens (`build_usage._entry_cost`)."""
    sdk = float(e.get("sdk_cost_usd") or 0.0)
    return sdk if sdk > 0 else float(e.get("est_cost_usd") or 0.0)


def spend_of(rows: Iterable[dict[str, Any]], project: str, since: float = 0.0,
             until: float | None = None) -> dict[str, Any]:
    """What the ledger recorded for one project between two moments: dollars,
    calls, and the dollars by stage (the first part of the agent's name).

    Not everything a build calls is in the ledger: a page drawn from a Figma
    frame or composed over A2UI writes no row (2026-09-09). The benchmark's
    briefs use neither, so for them this is the whole bill."""
    total, calls, by_stage = 0.0, 0, {}
    for e in rows:
        if str(e.get("project")) != project:
            continue
        ts = float(e.get("ts") or 0.0)
        if ts < since or (until is not None and ts > until):
            continue
        cost = entry_cost(e)
        total += cost
        calls += 1
        stage = str(e.get("agent") or "unknown").split(":")[0] or "unknown"
        by_stage[stage] = by_stage.get(stage, 0.0) + cost
    return {"usd": round(total, 2), "calls": calls,
            "by_stage": {k: round(v, 2) for k, v in sorted(by_stage.items(), key=lambda kv: -kv[1])}}


def read_ledger() -> list[dict[str, Any]]:
    from services.build_usage import read_ledger as _read
    return _read()


def checkout_state() -> dict[str, Any]:
    """Which Forge built this: the commit, and whether the tree had changes."""
    def git(*args: str) -> str:
        try:
            return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, timeout=20).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""
    return {"commit": git("rev-parse", "--short=8", "HEAD"),
            "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": bool(git("status", "--porcelain", "--untracked-files=no"))}


def missing_build_parts() -> list[str]:
    """What a build needs that only the main checkout has. A worktree has no
    `packages/*/dist`; the page composer's catalogue then comes out with no
    props and every composition is refused (2026-09-10)."""
    needed = [REPO / "packages" / "registry" / "dist" / "component-contracts.json",
              REPO / "packages" / "schema" / "dist" / "index.js",
              REPO / "node_modules"]
    return [str(p.relative_to(REPO)) for p in needed if not p.exists()]
