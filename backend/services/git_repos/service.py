"""One app's code in its organisation's repository: link it, push Forge's changes, bring a person's back.

**Push.** The app's folder is a git repo already (`services.git_service`); every build, editor save and Smith change
is a commit there with a `Forge-Actor` trailer. A push sends HEAD to the repository's `forge` branch (Forge's own: a
push is refused when someone else moved it) and keeps one pull request open from it into the default branch, its
body listing the commits it holds and who made each. The first push into an empty repository also starts its
default branch. A repository that already had a history is joined to the app's once, with a commit that has both as
parents and the app's files as its tree, so the pull request can be opened at all and shows Forge's version.

**Import.** A commit on the default branch with no `Forge-Actor` trailer was made outside Forge (a merge commit is
GitHub's, not a person's change, and is passed over). For each file those commits changed, Forge compares three
versions: what the person started from, what the person made, and what the app's folder holds now. Forge had not
changed it: the person's version is written in. Both had: it is a conflict, reported, and the folder keeps Forge's
version until someone chooses. Every file brought in is kept by hand from then on
(`learning.events.keep_files_by_hand`), so writing the app out again does not undo it.

Nothing here fails the work that caused it: a push runs in the background after a commit
(`services.git_repos.background`), and what went wrong is written on the link and shown in App settings.
"""
from __future__ import annotations

import logging
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.git_repository import AppGitLink, GitConnection
from services.git_repos import connections
from services.git_repos import github as gh
from services.git_repos import remote as R

logger = logging.getLogger(__name__)

DEFAULT_FORGE_BRANCH = "forge"
#: Beside the app's repo, never inside its tree (nothing under `.git` is committed or pushed): which link the folder
#: has, so a commit can tell at once whether there is anything to push. Holds no secret.
MARKER = "forge-git-link.json"
#: Who Forge's own commits here are attributed to (`Forge-Actor`).
ACTOR_IMPORT = "github"
ACTOR_JOIN = "forge"


class GitRefused(RuntimeError):
    """What a person asked for cannot be done, in words; `status` is the HTTP status to answer with."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(when: datetime | None) -> str | None:
    return when.isoformat() if when else None


# --------------------------------------------------------------------------- #
# The marker beside the repo
# --------------------------------------------------------------------------- #

def marker_path(output_dir: str | Path) -> Path:
    return Path(output_dir) / ".git" / MARKER


def write_marker(output_dir: str | Path, project_id: uuid.UUID, repo: str) -> None:
    import json
    p = marker_path(output_dir)
    if p.parent.is_dir():
        p.write_text(json.dumps({"project_id": str(project_id), "repo": repo}) + "\n", encoding="utf-8")


def read_marker(output_dir: str | Path) -> dict[str, str] | None:
    import json
    try:
        doc = json.loads(marker_path(output_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and doc.get("project_id") else None


def drop_marker(output_dir: str | Path) -> None:
    try:
        marker_path(output_dir).unlink()
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# Per-folder lock: a background push and a person's "Push now" never run at once
# --------------------------------------------------------------------------- #

_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def folder_lock(output_dir: str | Path) -> threading.Lock:
    key = str(Path(output_dir).resolve())
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.Lock())


# --------------------------------------------------------------------------- #
# Reading the link
# --------------------------------------------------------------------------- #

async def link_of(db: AsyncSession, project_id: uuid.UUID) -> AppGitLink | None:
    return (await db.execute(select(AppGitLink).where(AppGitLink.project_id == project_id))).scalars().first()


def link_view(link: AppGitLink | None) -> dict[str, Any] | None:
    if link is None:
        return None
    return {"repo": link.repo, "htmlUrl": link.html_url, "defaultBranch": link.default_branch,
            "forgeBranch": link.forge_branch, "lastPushedSha": link.last_pushed_sha,
            "lastPushedAt": _iso(link.last_pushed_at), "lastImportedSha": link.last_imported_sha,
            "lastImportedAt": _iso(link.last_imported_at), "prNumber": link.pr_number, "prUrl": link.pr_url,
            "lastError": link.last_error, "lastErrorAt": _iso(link.last_error_at),
            "conflicts": list(link.conflicts or [])}


async def status(db: AsyncSession, project: Any) -> dict[str, Any]:
    """Everything App settings → Code & Git shows."""
    import asyncio

    from services.learning.events import kept_by_hand_files
    conn = await connections.get(db, project.org_id)
    link = await link_of(db, project.id)
    out_dir = project.output_dir

    def local() -> dict[str, Any]:
        head = R.head(out_dir) if Path(out_dir, ".git").exists() else None
        waiting = 0
        if head and link and link.last_pushed_sha and R.has_commit(out_dir, link.last_pushed_sha):
            waiting = len(R.commits(out_dir, f"{link.last_pushed_sha}..{head}", limit=500))
        elif head and link:
            waiting = len(R.commits(out_dir, head, limit=500))
        return {"head": head, "waiting": waiting}

    here = await asyncio.to_thread(local)
    from services.git_repos import background
    return {"orgId": str(project.org_id), "connection": connections.view(conn), "link": link_view(link), "local": here,
            "pushing": background.busy(out_dir), "keptByHand": sorted(kept_by_hand_files(out_dir))}


# --------------------------------------------------------------------------- #
# Link and unlink
# --------------------------------------------------------------------------- #

def _http_status(exc: Exception) -> int:
    """GitHub's refusal as the answer's status: a missing repository is 404, a refused token or a name GitHub would
    not take is the person's to fix (400), GitHub out of reach is 502."""
    status = int(getattr(exc, "status", 0) or 0)
    if status in (404, 409):
        return status
    if status in (400, 401, 403, 422):
        return 400
    return 502


def _clean_repo_name(name: str) -> str:
    import re
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", (name or "").strip()).strip("-.")[:100]
    if not name:
        raise GitRefused("Give the new repository a name.")
    return name


def _clean_branch(name: str) -> str:
    import re
    name = (name or "").strip() or DEFAULT_FORGE_BRANCH
    if not re.fullmatch(r"[A-Za-z0-9._/-]{1,100}", name) or ".." in name or name.startswith(("/", "-")) \
            or name.endswith(("/", ".lock")):
        raise GitRefused("That is not a branch name GitHub takes.")
    return name


async def link(db: AsyncSession, project: Any, user_id: uuid.UUID | None, *, repo: str = "", create: dict | None = None,
               forge_branch: str = "") -> AppGitLink:
    """Link the app to an existing repository (`repo`, "owner/name") or a new one in the organisation's account
    (`create`: {name, private, description})."""
    import asyncio

    conn = await connections.get(db, project.org_id)
    if conn is None:
        raise GitRefused("Connect your organisation to GitHub first.", 409)
    if await link_of(db, project.id) is not None:
        raise GitRefused("The app is linked to a repository already. Unlink it first to choose another.", 409)
    branch = _clean_branch(forge_branch)
    if not Path(project.output_dir, ".git").is_dir():
        from services.git_service import git_init
        await git_init(project.output_dir)

    def reach() -> tuple[gh.Repo, str | None]:
        client = connections.client_for(conn)
        if create is not None:
            found = client.create_repo(conn.account or "", _clean_repo_name(str(create.get("name") or "")),
                                       owner_type=conn.account_type or "Organization",
                                       private=bool(create.get("private", True)),
                                       description=str(create.get("description") or ""))
        else:
            full = (repo or "").strip().strip("/")
            if full.startswith(gh.WEB + "/"):
                full = full[len(gh.WEB) + 1:]
            full = full.removesuffix(".git")
            if full.count("/") != 1:
                raise GitRefused('Name the repository as "owner/name".')
            found = client.get_repo(full)
        # WHAT THE DEFAULT BRANCH HELD WHEN THE APP WAS LINKED is not a person's change to bring in: only what is
        # committed there after this is.
        tip = R.fetch(project.output_dir, client.clone_url(found.full_name), found.default_branch, client.token)
        return found, tip

    try:
        found, tip = await asyncio.to_thread(reach)
    except (gh.GitHubError, R.GitFailed, connections.GitNotConnected) as exc:
        raise GitRefused(str(exc), _http_status(exc)) from exc
    if branch == found.default_branch:
        raise GitRefused(f"Forge pushes to its own branch; choose one other than {found.default_branch}.")
    row = AppGitLink(id=uuid.uuid4(), project_id=project.id, org_id=project.org_id, provider="github",
                     repo=found.full_name, html_url=found.html_url, default_branch=found.default_branch or "main",
                     forge_branch=branch, last_imported_sha=tip, last_imported_at=_now() if tip else None,
                     conflicts=[], created_by=user_id)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    write_marker(project.output_dir, project.id, row.repo)
    return row


async def unlink(db: AsyncSession, project: Any) -> bool:
    """The app stops pushing to and reading from the repository. The repository and the files kept by hand stay."""
    row = await link_of(db, project.id)
    drop_marker(project.output_dir)
    if row is None:
        return False
    await db.delete(row)
    await db.commit()
    return True


# --------------------------------------------------------------------------- #
# Push
# --------------------------------------------------------------------------- #

def _pr_body(rows: list[R.Commit], default_branch: str, *, more: int = 0) -> str:
    lines = [f"Changes made in Tentoro Forge, waiting to go into `{default_branch}`.", "",
             "| Commit | What changed | By |", "| --- | --- | --- |"]
    for c in rows:
        subject = c.subject.replace("|", "\\|")
        who = c.actor or c.author or "unknown"
        lines.append(f"| `{c.sha[:7]}` | {subject} | {who} |")
    if more:
        lines.append(f"| | and {more} more | |")
    lines += ["", "Forge updates this pull request on every push. Changes you make on "
              f"`{default_branch}` come back into Forge with **Bring in changes from GitHub**."]
    return "\n".join(lines)[:60000]


def _join(repo: str, theirs: str) -> str:
    """A commit with the app's HEAD and the repository's history as parents and the app's files as its tree: the
    two histories share an ancestor from here, and the default branch's earlier contents are not brought in."""
    msg = (f"Join this repository's history to the app's\n\nThe app's files are kept as Forge has them.\n\n"
           f"{R.ACTOR}: {ACTOR_JOIN}")
    sha = R.out(repo, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-p", theirs, "-m", msg, env=R.forge_identity(repo))
    R.git(repo, "update-ref", "-m", "forge: join the repository's history", "HEAD", sha)
    return sha


def push_folder(output_dir: str, conn: GitConnection, *, repo: str, default_branch: str, forge_branch: str,
                last_pushed: str | None, pr_number: int | None) -> dict[str, Any]:
    """The blocking part of a push (git and GitHub). Returns what to write on the link."""
    with folder_lock(output_dir):
        local = R.head(output_dir)
        if not local:
            raise GitRefused("The app has no commits yet: build it first.", 409)
        client = connections.client_for(conn)
        url, token = client.clone_url(repo), client.token
        theirs = R.fetch(output_dir, url, default_branch, token)
        if theirs and not R.shares_history(output_dir, local, theirs):
            local = _join(output_dir, theirs)
        if theirs is None:
            # A new repository: the app's history starts its default branch.
            R.push(output_dir, url, local, default_branch, token)
            theirs = local
        # FORGE'S BRANCH IS FORGE'S. Pushed with a lease on what Forge last put there, so a commit someone else
        # pushed to it is never thrown away.
        listed = R.git(output_dir, "ls-remote", "--heads", url, forge_branch, url=url, token=token).stdout.decode()
        there = listed.split()[0] if listed.strip() else ""
        if there and there != local and not R.has_commit(output_dir, there):
            R.fetch(output_dir, url, forge_branch, token)
        if there and not R.is_ancestor(output_dir, there, local) and there != (last_pushed or ""):
            raise GitRefused(f"Someone pushed to the {forge_branch} branch on GitHub. Forge keeps that branch to "
                             f"itself: move those commits to {default_branch}, then delete {forge_branch} on GitHub "
                             "and push again.", 409)
        if there != local:
            R.push(output_dir, url, local, forge_branch, token, lease=there)
        result: dict[str, Any] = {"sha": local, "pr_number": pr_number, "pr_url": None}
        if local == theirs or R.is_ancestor(output_dir, local, theirs):
            # Nothing the default branch lacks (Forge's pull request was merged): none is kept open.
            return {**result, "pr_number": None, "merged": True}
        rows = R.commits(output_dir, f"{theirs}..{local}", limit=101)
        rows = [c for c in rows if not c.merge] or rows
        body = _pr_body(rows[:100], default_branch, more=max(0, len(rows) - 100))
        open_ = client.list_pulls(repo, head=forge_branch, base=default_branch)
        if open_:
            pr = client.update_pull(repo, int(open_[0]["number"]), body=body) or open_[0]
        else:
            pr = client.open_pull(repo, head=forge_branch, base=default_branch,
                                  title="Changes from Tentoro Forge", body=body)
        result.update(pr_number=int(pr.get("number") or 0) or None, pr_url=pr.get("html_url"))
        return result


async def push(db: AsyncSession, project_id: uuid.UUID) -> dict[str, Any]:
    """Push the app now and keep its pull request current. Never raises for GitHub's sake: the outcome is written
    on the link (`lastError` when it failed) and returned."""
    import asyncio

    from models.project import Project
    project = await db.get(Project, project_id)
    link_row = await link_of(db, project_id)
    if project is None or link_row is None:
        raise GitRefused("The app is not linked to a repository.", 404)
    conn = await connections.get(db, project.org_id)
    try:
        if conn is None:
            raise connections.GitNotConnected("The organisation is no longer connected to GitHub.")
        done = await asyncio.to_thread(push_folder, project.output_dir, conn, repo=link_row.repo,
                                       default_branch=link_row.default_branch, forge_branch=link_row.forge_branch,
                                       last_pushed=link_row.last_pushed_sha, pr_number=link_row.pr_number)
    except (gh.GitHubError, R.GitFailed, connections.GitNotConnected, GitRefused, OSError) as exc:
        said = R.scrub(str(exc), None)
        logger.warning("[git] push of %s to %s failed: %s", project_id, link_row.repo, said)
        link_row.last_error, link_row.last_error_at = f"Push: {said}"[:1000], _now()
        await db.commit()
        return {"ok": False, "error": link_row.last_error, "link": link_view(link_row)}
    link_row.last_pushed_sha, link_row.last_pushed_at = done["sha"], _now()
    if done.get("pr_url") or done.get("merged"):
        link_row.pr_number, link_row.pr_url = done["pr_number"], done["pr_url"]
    link_row.last_error = link_row.last_error_at = None
    await db.commit()
    return {"ok": True, "link": link_view(link_row)}


# --------------------------------------------------------------------------- #
# Import hand edits
# --------------------------------------------------------------------------- #

def _safe(path: str) -> bool:
    p = PurePosixPath(path)
    return bool(path) and not p.is_absolute() and ".." not in p.parts and p.parts[0] != ".git"


def import_folder(output_dir: str, conn: GitConnection, *, repo: str, default_branch: str, since: str | None,
                  conflicts: list[dict], take_theirs: list[str], keep_ours: list[str]) -> dict[str, Any]:
    """The blocking part of an import. Returns what came in, the conflicts left, and the tip read up to."""
    from services.learning.events import KEPT_BY_HAND_FILES, keep_files_by_hand
    with folder_lock(output_dir):
        client = connections.client_for(conn)
        url = client.clone_url(repo)
        tip = R.fetch(output_dir, url, default_branch, client.token)
        if tip is None:
            raise GitRefused(f"The repository's {default_branch} branch has nothing on it yet.", 409)
        local = R.head(output_dir)
        start = since if since and R.has_commit(output_dir, since) and R.is_ancestor(output_dir, since, tip) else None
        if start is None and local and R.shares_history(output_dir, local, tip):
            start = R.out(output_dir, "merge-base", local, tip)
        rows = list(reversed(R.commits(output_dir, f"{start}..{tip}" if start else tip, limit=1000)))
        hand = [c for c in rows if not c.merge and not c.actor]

        # path -> the first hand commit that touched it (its parent is what the person started from) and the last.
        touched: dict[str, dict[str, R.Commit]] = {}
        for c in hand:
            for _status, path in R.changed(output_dir, c.sha):
                if _safe(path):
                    touched.setdefault(path, {"first": c})["last"] = c
        root = Path(output_dir)
        left = {c["path"]: c for c in conflicts if isinstance(c, dict) and c.get("path")}
        for path in keep_ours:
            left.pop(path, None)
        chosen = {p for p in take_theirs if _safe(p)}
        for path in chosen - set(touched):
            if path in left:
                touched[path] = {"first": None, "last": None}  # an earlier conflict, settled for their version

        came: list[dict[str, str]] = []  # each: path, action (changed, added, deleted), commit, author
        kept: dict[str, dict] = {}
        wrote: list[str] = []
        for path, which in sorted(touched.items()):
            first, last = which["first"], which["last"]
            theirs = R.blob(output_dir, tip, path)
            base = R.blob(output_dir, f"{first.sha}^", path) if first is not None and R.resolve(output_dir, f"{first.sha}^") \
                else None
            f = root / path
            ours = f.read_bytes() if f.is_file() else None
            if ours == theirs:
                # NOTHING CAME: the folder already holds it. Not kept by hand either — a Forge pull request squashed
                # on GitHub under a new message reads as a person's commit, and keeping its files would freeze
                # Forge's own work.
                left.pop(path, None)
                continue
            if path in chosen or ours == base:
                if theirs is None:
                    f.unlink(missing_ok=True)
                    action = "deleted"
                else:
                    f.parent.mkdir(parents=True, exist_ok=True)
                    f.write_bytes(theirs)
                    action = "added" if ours is None else "changed"
                wrote.append(path)
            else:
                left[path] = {"path": path, "commit": last.sha if last else tip,
                              "subject": last.subject if last else "", "author": last.author if last else ""}
                continue
            left.pop(path, None)
            who = last or first
            kept[path] = {"by": "github", "commit": who.sha if who else tip, "subject": who.subject if who else "",
                          "author": who.author if who else "", "at": _now().isoformat()}
            came.append({"path": path, "action": action, "commit": (who.sha if who else tip)[:12],
                         "author": who.author if who else ""})

        committed = None
        if kept:
            keep_files_by_hand(output_dir, kept)
            committed = _commit_import(output_dir, [*wrote, str(KEPT_BY_HAND_FILES)], hand)
        return {"tip": tip, "came": came, "conflicts": sorted(left.values(), key=lambda c: c["path"]),
                "commits": [{"sha": c.sha, "subject": c.subject, "author": c.author} for c in hand],
                "committed": committed}


def _commit_import(output_dir: str, paths: list[str], hand: list[R.Commit]) -> str | None:
    """Forge's commit of what came in, so the app's history says where it came from and the next push carries it."""
    # An ignored path is not the app's history to keep (an app whose `.forge` is ignored keeps its list unseen).
    present = [p for p in paths
               if ((Path(output_dir) / p).exists()
                   or R.git(output_dir, "ls-files", "--error-unmatch", "--", p, check=False).returncode == 0)
               and R.git(output_dir, "check-ignore", "-q", "--", p, check=False).returncode != 0]
    if not present:
        return None
    R.git(output_dir, "add", "-A", "--", *present)
    if R.git(output_dir, "diff", "--cached", "--quiet", "--", *present, check=False).returncode == 0:
        return None
    listed = "\n".join(f"- {c.sha[:7]} {c.subject} ({c.author})" for c in hand[:50])
    msg = (f"Bring in {len(hand)} change(s) made on GitHub\n\n{listed}\n\n{R.ACTOR}: {ACTOR_IMPORT}")
    R.git(output_dir, "commit", "--quiet", "--no-verify", "-m", msg, "--", *present, env=R.forge_identity(output_dir))
    return R.head(output_dir)


async def bring_in(db: AsyncSession, project: Any, *, take_theirs: list[str] | None = None,
                   keep_ours: list[str] | None = None) -> dict[str, Any]:
    """Bring the changes made on the default branch outside Forge into the app."""
    import asyncio

    link_row = await link_of(db, project.id)
    if link_row is None:
        raise GitRefused("The app is not linked to a repository.", 404)
    conn = await connections.get(db, project.org_id)
    if conn is None:
        raise GitRefused("The organisation is no longer connected to GitHub.", 409)
    try:
        done = await asyncio.to_thread(import_folder, project.output_dir, conn, repo=link_row.repo,
                                       default_branch=link_row.default_branch, since=link_row.last_imported_sha,
                                       conflicts=list(link_row.conflicts or []), take_theirs=list(take_theirs or []),
                                       keep_ours=list(keep_ours or []))
    except GitRefused:
        raise
    except (gh.GitHubError, R.GitFailed, connections.GitNotConnected, OSError) as exc:
        said = R.scrub(str(exc), None)
        logger.warning("[git] import into %s from %s failed: %s", project.id, link_row.repo, said)
        link_row.last_error, link_row.last_error_at = f"Bring in: {said}"[:1000], _now()
        await db.commit()
        raise GitRefused(link_row.last_error, 502) from exc
    link_row.last_imported_sha, link_row.last_imported_at = done["tip"], _now()
    link_row.conflicts = done["conflicts"]
    link_row.last_error = link_row.last_error_at = None
    await db.commit()
    if done["committed"]:
        from services.git_repos import background
        background.schedule(project.output_dir)
    return {"came": done["came"], "conflicts": done["conflicts"], "commits": done["commits"],
            "link": link_view(link_row)}


# --------------------------------------------------------------------------- #
# The commits a person can publish
# --------------------------------------------------------------------------- #

def commit_choices(output_dir: str, default_branch: str | None, *, limit: int = 40) -> list[dict[str, Any]]:
    """The app's own commits and, once fetched, the default branch's: newest first, each saying where it is."""
    seen: dict[str, dict[str, Any]] = {}
    sources = [("forge", "HEAD")]
    if default_branch and R.resolve(output_dir, R.fetched_ref(default_branch)):
        sources.append(("github", R.fetched_ref(default_branch)))
    for where, rev in sources:
        if not R.resolve(output_dir, rev):
            continue
        for c in R.commits(output_dir, rev, limit=limit):
            row = seen.get(c.sha)
            if row:
                row["where"] = "both"
                continue
            seen[c.sha] = {"sha": c.sha, "short": c.sha[:7], "subject": c.subject, "author": c.author,
                           "date": c.date, "actor": c.actor, "where": where}
    return sorted(seen.values(), key=lambda r: r["date"], reverse=True)[:limit]


__all__ = ["DEFAULT_FORGE_BRANCH", "GitRefused", "bring_in", "commit_choices", "import_folder", "link", "link_of",
           "link_view", "push", "push_folder", "read_marker", "status", "unlink"]
