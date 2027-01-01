"""`git` against the organisation's repository, with the token kept out of every file and every word said.

The remote is always given as a URL on the command line, never added as a named remote, so nothing about it is
written into the app's `.git/config`. The token reaches `git` as an `http.<origin>.extraheader` set through
`GIT_CONFIG_COUNT`/`GIT_CONFIG_KEY_n`/`GIT_CONFIG_VALUE_n` in the child's environment: it is not in the URL (which
`git` repeats in its errors and its reflog), not in the argument list (which any process on the host can read), and
not in any config file. Credential helpers are switched off for the call, so a keychain does not keep it either.
Whatever `git` says is scrubbed of the token before anyone sees it.

What is fetched lands under `refs/forge-github/<branch>`: Forge's own refs, apart from the app's branches.
"""
from __future__ import annotations

import base64
import logging
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

#: Where the branches fetched from the organisation's repository are kept in the app's repo.
FETCHED = "refs/forge-github"
#: The trailer every commit Forge makes carries (`services.git_service.COMMIT_ACTOR_TRAILER`).
ACTOR = "Forge-Actor"
#: Who Forge's own commits are by, when the app's repo has no one set.
FORGE_NAME, FORGE_EMAIL = "Tentoro Forge", "forge@users.noreply.github.com"


class GitFailed(RuntimeError):
    """A `git` command that did not work; the message never holds the token."""


def _auth_env(url: str, token: str | None) -> dict[str, str]:
    env = {"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "SSH_ASKPASS": "",
           # No keychain or store keeps what this call was given.
           "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "credential.helper", "GIT_CONFIG_VALUE_0": ""}
    parts = urlsplit(url)
    if token and parts.scheme in ("http", "https") and parts.netloc:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env.update({"GIT_CONFIG_COUNT": "2",
                    # Scoped to the repository's host, so the header goes nowhere else.
                    "GIT_CONFIG_KEY_1": f"http.{parts.scheme}://{parts.netloc}/.extraheader",
                    "GIT_CONFIG_VALUE_1": f"AUTHORIZATION: basic {basic}"})
    return env


def scrub(text: str, token: str | None) -> str:
    if not text:
        return ""
    if token:
        text = text.replace(token, "***")
        text = text.replace(base64.b64encode(f"x-access-token:{token}".encode()).decode(), "***")
    return text


def git(repo: str | Path, *args: str, url: str = "", token: str | None = None, check: bool = True,
        env: dict[str, str] | None = None, input: bytes | None = None, timeout: int = 300) -> subprocess.CompletedProcess:
    """Run `git -C repo args…`; `url` + `token` authenticate a fetch or push. Raises `GitFailed` (scrubbed)."""
    full_env = {**os.environ, **_auth_env(url, token), **(env or {})}
    try:
        done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, env=full_env, input=input,
                              timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise GitFailed(f"git {args[0]} took longer than {timeout}s") from exc
    if check and done.returncode != 0:
        said = scrub((done.stderr or done.stdout or b"").decode(errors="replace").strip(), token)
        raise GitFailed(f"git {args[0]} failed: {said[-600:]}")
    return done


def out(repo: str | Path, *args: str, **kw) -> str:
    return git(repo, *args, **kw).stdout.decode(errors="replace").strip()


def head(repo: str | Path) -> str | None:
    done = git(repo, "rev-parse", "--verify", "-q", "HEAD", check=False)
    return done.stdout.decode().strip() or None if done.returncode == 0 else None


def has_commit(repo: str | Path, sha: str) -> bool:
    return bool(sha) and git(repo, "cat-file", "-e", f"{sha}^{{commit}}", check=False).returncode == 0


def resolve(repo: str | Path, rev: str) -> str | None:
    done = git(repo, "rev-parse", "--verify", "-q", f"{rev}^{{commit}}", check=False)
    return done.stdout.decode().strip() or None if done.returncode == 0 else None


def is_ancestor(repo: str | Path, older: str, newer: str) -> bool:
    return git(repo, "merge-base", "--is-ancestor", older, newer, check=False).returncode == 0


def shares_history(repo: str | Path, a: str, b: str) -> bool:
    return git(repo, "merge-base", a, b, check=False).returncode == 0


def fetched_ref(branch: str) -> str:
    return f"{FETCHED}/{branch}"


def fetch(repo: str | Path, url: str, branch: str, token: str | None) -> str | None:
    """The branch's tip from the organisation's repository, kept at `refs/forge-github/<branch>`; None when the
    branch is not there (a new, empty repository)."""
    if not git(repo, "ls-remote", "--heads", url, branch, url=url, token=token).stdout.strip():
        return None
    git(repo, "fetch", "--no-tags", "--quiet", url, f"+refs/heads/{branch}:{fetched_ref(branch)}", url=url, token=token)
    return resolve(repo, fetched_ref(branch))


def fetch_commit(repo: str | Path, url: str, sha: str, token: str | None) -> bool:
    """One commit by its sha (GitHub serves any reachable one)."""
    done = git(repo, "fetch", "--no-tags", "--quiet", url, sha, url=url, token=token, check=False)
    return done.returncode == 0 and has_commit(repo, sha)


def push(repo: str | Path, url: str, sha: str, branch: str, token: str | None, *, lease: str | None = None,
         force: bool = False) -> None:
    """`sha` to `branch`. `lease`: the sha Forge last pushed there — refused if someone else moved it since."""
    args = ["push", "--quiet", "--no-verify"]
    if lease is not None:
        args.append(f"--force-with-lease=refs/heads/{branch}:{lease}")
    elif force:
        args.append("--force")
    git(repo, *args, url, f"{sha}:refs/heads/{branch}", url=url, token=token)


@dataclass
class Commit:
    sha: str
    subject: str
    author: str
    date: str
    actor: str  # the Forge-Actor trailer, "" for a commit made outside Forge
    merge: bool


def _actor_of(message: str) -> str:
    """The Forge-Actor a commit's message names, anywhere in it: a pull request squashed on GitHub keeps each
    commit's message in one body, trailers included."""
    for line in message.splitlines():
        if line.strip().lower().startswith(ACTOR.lower() + ":"):
            return line.split(":", 1)[1].strip() or "forge"
    return ""


def commits(repo: str | Path, rev_range: str, *, limit: int = 200, first_parent: bool = False) -> list[Commit]:
    """Newest first."""
    sep, end = "\x1f", "\x1e"
    args = ["log", f"--max-count={limit}", f"--format=%H{sep}%P{sep}%an{sep}%aI{sep}%B{end}"]
    if first_parent:
        args.append("--first-parent")
    done = git(repo, *args, rev_range, "--", check=False)
    if done.returncode != 0:
        return []
    rows: list[Commit] = []
    for chunk in done.stdout.decode(errors="replace").split(end):
        chunk = chunk.strip("\n")
        if not chunk:
            continue
        sha, parents, author, date, message = (chunk.split(sep, 4) + [""] * 5)[:5]
        rows.append(Commit(sha=sha, subject=(message.strip().splitlines() or [""])[0][:200], author=author,
                           date=date, actor=_actor_of(message), merge=len(parents.split()) > 1))
    return rows


def changed(repo: str | Path, sha: str) -> list[tuple[str, str]]:
    """What one commit did to each file, against its first parent: [(status, path)], renames as a delete and an
    add, so each path is one file."""
    first = resolve(repo, f"{sha}^")
    args = ["diff", "--no-renames", "--name-status", "-z", first, sha] if first else \
        ["diff-tree", "--no-commit-id", "--no-renames", "--root", "-r", "--name-status", "-z", sha]
    raw = git(repo, *args).stdout.decode(errors="replace").split("\0")
    pairs = [(raw[i], raw[i + 1]) for i in range(0, len(raw) - 1, 2) if raw[i]]
    return [(status[:1], path) for status, path in pairs]


def blob(repo: str | Path, rev: str, path: str) -> bytes | None:
    """The file at `rev`, or None when it is not there."""
    done = git(repo, "cat-file", "blob", f"{rev}:{path}", check=False)
    return done.stdout if done.returncode == 0 else None


def forge_identity(repo: str | Path) -> dict[str, str]:
    """Who Forge's own commits are by: the repo's person when it has one, else Forge."""
    name = git(repo, "config", "user.name", check=False).stdout.decode().strip()
    email = git(repo, "config", "user.email", check=False).stdout.decode().strip()
    return {"GIT_AUTHOR_NAME": name or FORGE_NAME, "GIT_AUTHOR_EMAIL": email or FORGE_EMAIL,
            "GIT_COMMITTER_NAME": name or FORGE_NAME, "GIT_COMMITTER_EMAIL": email or FORGE_EMAIL}


__all__ = ["ACTOR", "Commit", "FETCHED", "GitFailed", "blob", "changed", "commits", "fetch", "fetch_commit",
           "fetched_ref", "forge_identity", "git", "has_commit", "head", "is_ancestor", "out", "push", "resolve",
           "scrub", "shares_history"]
