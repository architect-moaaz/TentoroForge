"""Publish a chosen commit: exactly its files, checked out apart from the app's folder.

The commit is a sha of the app's own repo, or one on its linked repository (fetched first when the app's repo does
not have it). Its tree is written into a fresh directory with `git archive` — the app's folder, its index and its
branches are not touched, so whatever Forge or a person has in progress there stays as it is. The few things a
publish needs that are never committed come from the app's folder: its `.env.local` (the keys it keeps between
publishes, such as its sign-in secret, which a fresh one would sign everybody out with) and its `node_modules`
(linked, not copied: the publish only reads it). The directory is removed when the publish ends.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path

from services.git_repos import remote as R

logger = logging.getLogger(__name__)

#: Kept by the app between publishes and never committed (`app/.gitignore`).
LOCAL_ONLY = (".env.local", ".env")


class CommitRefused(RuntimeError):
    status = 400


@dataclass
class CommitTree:
    root: Path
    sha: str
    subject: str

    def remove(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def resolve(output_dir: str, commit: str, *, url: str = "", token: str | None = None) -> tuple[str, str]:
    """The full sha and subject of `commit` in the app's repo, fetched from the linked repository when needed."""
    commit = (commit or "").strip()
    if not re.fullmatch(r"[0-9a-fA-F]{7,40}", commit):
        raise CommitRefused("A commit is named by its sha (7 to 40 hexadecimal characters).")
    sha = R.resolve(output_dir, commit)
    if sha is None and url and len(commit) == 40:
        R.fetch_commit(output_dir, url, commit, token)
        sha = R.resolve(output_dir, commit)
    if sha is None:
        raise CommitRefused(f"There is no commit {commit[:12]} in the app's history"
                            + (" or its repository." if url else "."))
    subject = R.out(output_dir, "log", "-1", "--format=%s", sha)
    return sha, subject[:200]


def check_out(output_dir: str, sha: str) -> CommitTree:
    """`sha`'s files in a new directory (the app's folder untouched)."""
    root = Path(tempfile.mkdtemp(prefix="forge-publish-"))
    try:
        proc = subprocess.Popen(["git", "-C", output_dir, "archive", "--format=tar", sha],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc.stdout is not None
        with tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
            tar.extractall(root, filter="data")
        err = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
        if proc.wait() != 0:
            raise CommitRefused(f"The commit could not be checked out: {err.strip()[:300]}")
        _bring_local_only(Path(output_dir), root)
        subject = R.out(output_dir, "log", "-1", "--format=%s", sha)
        return CommitTree(root=root, sha=sha, subject=subject[:200])
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise


def _bring_local_only(folder: Path, root: Path) -> None:
    for app in ("app", "."):
        here, there = folder / app, root / app
        if not there.is_dir():
            continue
        for name in LOCAL_ONLY:
            src = here / name
            if src.is_file() and not (there / name).exists():
                shutil.copy2(src, there / name)
                os.chmod(there / name, 0o600)
        modules = here / "node_modules"
        if modules.is_dir() and not (there / "node_modules").exists():
            (there / "node_modules").symlink_to(modules.resolve(), target_is_directory=True)


__all__ = ["CommitRefused", "CommitTree", "check_out", "resolve"]
