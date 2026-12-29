"""Forge learns from its own development (plan §13).

Read from the Forge repository's git history, daily:

* each merged pull request → a `forge.pr` event: its number, the files and
  parts of Forge it changed;
* each fix that lands within 14 days on a file a merged pull request changed →
  a `forge.post_merge_bug` event, grouped by the part of Forge it fixed. The
  same part fixed after merges again and again is a pattern, and its lesson is
  usually a check or test in Forge's own CI, drafted as a pull request.

Commit subjects are generalised like every other text (names become `<name>`).
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from services.learning import events
from services.learning.signatures import for_text, generalise

logger = logging.getLogger(__name__)

REPO = Path(__file__).resolve().parents[3]
STATE = "forge-dev.json"
FIX_WINDOW = timedelta(days=14)
_MERGE = re.compile(r"^Merge pull request #(\d+)")
_FIX = re.compile(r"\b(fix|fixes|fixed|repair|revert|regression|broke|broken)\b", re.I)


def part_of(path: str) -> str:
    """The part of Forge a file belongs to: `backend/services/blueprint`, `frontend/src/components/smith`."""
    bits = [b for b in path.split("/") if b]
    if not bits:
        return ""
    if bits[0] == "backend":
        return "/".join(bits[:3]) if len(bits) > 3 and bits[1] in ("services", "routers") else "/".join(bits[:2])
    if bits[0] == "frontend":
        return "/".join(bits[:4]) if len(bits) > 4 else "/".join(bits[:3])
    return bits[0]


def _git(*args: str, repo: Path = REPO) -> str:
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=120)
    return p.stdout if p.returncode == 0 else ""


def history(since: datetime, *, repo: Path = REPO) -> list[dict[str, Any]]:
    """Commits on the main line since `since`, oldest first, with their files."""
    out = _git("log", "--first-parent", "--reverse", f"--since={since.isoformat()}", "--name-only",
               "--format=@@%H|%cI|%s", repo=repo)
    commits, cur = [], None
    for line in out.splitlines():
        if line.startswith("@@"):
            sha, at, subject = line[2:].split("|", 2)
            cur = {"sha": sha, "at": datetime.fromisoformat(at), "subject": subject, "files": []}
            commits.append(cur)
        elif line.strip() and cur is not None:
            cur["files"].append(line.strip())
    for c in commits:
        if _MERGE.match(c["subject"]) and not c["files"]:
            # A merge commit lists no files with --first-parent; ask for what it brought in.
            c["files"] = [f for f in _git("diff", "--name-only", f"{c['sha']}^1", c["sha"], repo=repo).splitlines() if f]
    return commits


def _state() -> dict[str, Any]:
    try:
        return json.loads((events.home() / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def read(*, repo: Path = REPO, now: datetime | None = None, days: int = 30) -> dict[str, int]:
    """New commits since the last read: merged PRs and the fixes that followed them."""
    now = now or datetime.now(timezone.utc)
    state = _state()
    seen = set(state.get("seen") or [])
    commits = history(now - timedelta(days=days), repo=repo)
    merges = [c for c in commits if _MERGE.match(c["subject"])]
    out = {"prs": 0, "post_merge_bugs": 0}
    for c in commits:
        if c["sha"] in seen:
            continue
        m = _MERGE.match(c["subject"])
        if m:
            parts = sorted({part_of(f) for f in c["files"]} - {""})
            events.record("forge.pr", outcome="accepted", component="platform", at=c["at"],
                          payload={"pr": int(m.group(1)), "commit": c["sha"], "parts": parts[:20],
                                   "files": c["files"][:60]})
            out["prs"] += 1
        elif _FIX.search(c["subject"]):
            for merge in merges:
                if not (merge["at"] < c["at"] <= merge["at"] + FIX_WINDOW):
                    continue
                shared = sorted(set(c["files"]) & set(merge["files"]))
                if not shared:
                    continue
                part = part_of(shared[0])
                events.record("forge.post_merge_bug", outcome="failed", component="platform", node=part, at=c["at"],
                              signature=for_text("forge post-merge fix", part),
                              payload={"pr": int(_MERGE.match(merge["subject"]).group(1)), "fix": c["sha"],
                                       "files": shared[:20], "why": generalise(c["subject"], limit=200)})
                out["post_merge_bugs"] += 1
                break
        seen.add(c["sha"])
    path = events.home() / STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"seen": sorted(seen)[-5000:], "at": now.isoformat()}), encoding="utf-8")
    return out
