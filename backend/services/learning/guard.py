"""A heal changes only its own lines, and takes back only what it wrote itself.

An app's folder is not its last commit, and a heal is not its only writer: a
person edits files and commits later or never, a kit is placed in the folder by
hand, another request saves a Blueprint. So:

* What the heal writes is recorded as it writes it (`Guard.recording`): an
  audit hook sees every file opened for writing, renamed, truncated or removed
  under the app, in the heal's own context only (its turn, the pass after it,
  pools they start). Before its first write to a file, that file is copied as it
  is then; after each write, what the write left is hashed. The record is on
  disk with the guard as it grows.
* Only those files are put back, removed or put in the patch, and only while
  they still hold what the heal left (`Guard.restore`). A file anything else
  changed meanwhile is left as it is, and the heal is not applied
  (`Guard.others`, `Guard.later`). A write by a program the heal started that
  is not this process is not recorded: its file is left, and the heal refused.
* `commit_patch` commits only the patch's own lines: it is applied to the last
  commit in a separate index, and to the working tree on top of whatever else
  is there. A file never committed is refused, and the reason said. An undo
  (`revert`) is the same patch backwards, so a later edit stays.
* After a stop (`recover`), the record decides: a file is put back only if it
  holds exactly what the heal's last recorded write left; anything else is left,
  and said, with copies kept under `interrupted/`. A commit interrupted between
  its two halves is finished.
"""
from __future__ import annotations

import contextlib
import contextvars
import fcntl
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from services.learning import events

logger = logging.getLogger(__name__)

#: Folders never copied or compared: dependencies, build output, git, Forge's checks.
SKIP_DIRS = frozenset({"node_modules", ".git", ".forge-check", ".forge-jit", ".forge-drafts", "__pycache__",
                       ".turbo"})
#: Forge's own records are written during a heal (its ledger, its trials' log);
#: of `.forge` only the Blueprint's current document is the app's.
FORGE_KEPT = (".forge/blueprint/current.json",)
#: A file bigger than this is compared but not copied: a heal that changes one is not applied.
MAX_COPY = int(os.environ.get("FORGE_HEAL_MAX_COPY_BYTES") or 8 * 1024 * 1024)
#: Names git would have to quote in a patch; such a file is not patched.
_PLAIN = re.compile(r"^[A-Za-z0-9._\-/()\[\]@+,=~#&!$%^{}]+$")


class GuardError(RuntimeError):
    """The app could not be put back, or a patch could not be made, as promised."""


def _skip_dir(name: str) -> bool:
    return name in SKIP_DIRS or name == ".next" or name.startswith(".next-")


def walk(root: Path) -> tuple[dict[str, tuple[int, int]], set[str]]:
    """Every file of the app's source as (size, mtime_ns), and every folder."""
    files: dict[str, tuple[int, int]] = {}
    dirs: set[str] = set()
    root = Path(root)
    for here, subdirs, names in os.walk(root):
        rel_here = os.path.relpath(here, root)
        rel_here = "" if rel_here == "." else rel_here.replace(os.sep, "/")
        subdirs[:] = [d for d in subdirs if not _skip_dir(d) and not (rel_here == "" and d == ".forge")]
        for d in subdirs:
            dirs.add(f"{rel_here}/{d}" if rel_here else d)
        for name in names:
            rel = f"{rel_here}/{name}" if rel_here else name
            if name.endswith(".log"):
                continue
            try:
                st = os.lstat(os.path.join(here, name))
            except OSError:
                continue
            files[rel] = (st.st_size, st.st_mtime_ns)
    for rel in FORGE_KEPT:
        try:
            st = os.lstat(root / rel)
        except OSError:
            continue
        files[rel] = (st.st_size, st.st_mtime_ns)
    return files, dirs


def _same(a: Path, b: Path) -> bool:
    try:
        if a.is_symlink() or b.is_symlink():
            return a.is_symlink() and b.is_symlink() and os.readlink(a) == os.readlink(b)
        if a.stat().st_size != b.stat().st_size:
            return False
        with open(a, "rb") as fa, open(b, "rb") as fb:
            while True:
                x, y = fa.read(1 << 20), fb.read(1 << 20)
                if x != y:
                    return False
                if not x:
                    return True
    except OSError:
        return False


def fingerprint(output_dir: str | Path, rels: Iterable[str]) -> dict[str, str | None]:
    """The content of each file now (sha256, or None when absent): checked again before a write."""
    return {rel: _sha(Path(output_dir) / rel) for rel in rels}


def home() -> Path:
    return events.home() / "guards"


def _lock(path: Path) -> Any:
    fh = open(path, "a+")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        return None
    return fh


# ── what the heal writes, recorded as it writes ────────────────────────────

#: The heal whose writes are recorded in this context: (guard id, phase). Set by
#: `Guard.recording` around Smith's turn and the pass after it; a thread started
#: by `asyncio.to_thread` carries it, and so does a pool started from the turn
#: (`_carry_context`). Another request's work, another process, a person: never.
_TURN: contextvars.ContextVar[tuple[str, str] | None] = contextvars.ContextVar("forge_heal_turn", default=None)
_ACTIVE: dict[str, "Guard"] = {}
_local = threading.local()
_installed = False
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_EVENTS = frozenset({"open", "os.rename", "os.remove", "os.rmdir", "os.truncate", "os.symlink", "os.link",
                     "shutil.rmtree"})


def _fd_path(fd: Any) -> str | None:
    """The folder an open descriptor names (for the `dir_fd` forms of remove, rename and rmtree)."""
    if not isinstance(fd, int) or fd < 0:
        return None
    try:
        if hasattr(fcntl, "F_GETPATH"):  # macOS
            raw = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024))
            return os.fsdecode(raw.split(b"\0", 1)[0])
        return os.readlink(f"/proc/self/fd/{fd}")
    except OSError:
        return None


def _at(path: Any, dir_fd: Any = None) -> Any:
    if isinstance(path, int):
        return None
    if dir_fd is not None and not os.path.isabs(os.fsdecode(path)):
        base = _fd_path(dir_fd)
        return os.path.join(base, os.fsdecode(path)) if base else None
    return path


def _under(folder: Any) -> tuple[list[str], list[str]]:
    """Every file and folder below `folder` (folders deepest first), as paths."""
    files, dirs = [], []
    for here, subdirs, names in os.walk(folder):
        files += [os.path.join(here, n) for n in names]
        dirs += [os.path.join(here, d) for d in subdirs]
        for d in subdirs:  # links to folders are files here
            if os.path.islink(os.path.join(here, d)):
                files.append(os.path.join(here, d))
    return files, sorted(dirs, key=len, reverse=True)


def _writes(event: str, args: tuple) -> list[tuple[Any, str]]:
    """What `event` will do to which paths: ("write" | "gone" | "dir_gone")."""
    if event == "open":
        path, mode, flags = args[0], args[1], args[2]
        if isinstance(path, int):
            return []
        writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or \
            (mode is None and isinstance(flags, int) and flags & _WRITE_FLAGS)
        return [(path, "write")] if writing else []
    if event == "os.rename":
        src, dst = _at(args[0], args[2] if len(args) > 2 else None), _at(args[1], args[3] if len(args) > 3 else None)
        if src is None or dst is None:
            return []
        if os.path.isdir(src) and not os.path.islink(src):
            files, dirs = _under(src)
            out = [(f, "gone") for f in files] + [(d, "dir_gone") for d in dirs] + [(src, "dir_gone")]
            return out + [(os.path.join(dst, os.path.relpath(f, src)), "write") for f in files]
        return [(src, "gone"), (dst, "write")]
    if event == "os.remove":
        path = _at(args[0], args[1] if len(args) > 1 else None)
        return [(path, "gone")] if path is not None else []
    if event == "os.rmdir":
        path = _at(args[0], args[1] if len(args) > 1 else None)
        return [(path, "dir_gone")] if path is not None else []
    if event == "os.truncate":
        return [] if isinstance(args[0], int) else [(args[0], "write")]
    if event == "os.symlink":
        path = _at(args[1], args[2] if len(args) > 2 else None)
        return [(path, "write")] if path is not None else []
    if event == "os.link":
        path = _at(args[1], args[3] if len(args) > 3 else None)
        return [(path, "write")] if path is not None else []
    if event == "shutil.rmtree":
        root = _at(args[0], args[1] if len(args) > 1 else None)
        if root is None or os.path.islink(root):
            return []
        files, dirs = _under(root)
        return [(f, "gone") for f in files] + [(d, "dir_gone") for d in dirs] + [(root, "dir_gone")]
    return []


def _hook(event: str, args: tuple) -> None:
    if not _ACTIVE or getattr(_local, "busy", False):
        return
    tid = threading.get_ident()
    turn = _TURN.get()
    mine = _ACTIVE.get(turn[0]) if turn is not None else None
    writing = event in _EVENTS
    if not writing and not any(g._pending.get(tid) for g in list(_ACTIVE.values())):
        return
    _local.busy = True
    try:
        # What the heal's earlier writes left is hashed before anything else writes, whoever it is, so a write
        # by someone else is never hashed as the heal's.
        # Each guard's flush lock is held over its flush and the record of this write: a hook that finds the
        # flusher (or another thread) settling a file waits for it, so no write of this process goes ahead
        # meanwhile.
        # The frame that made this call: while it is still on the thread's stack, the call may not have returned,
        # so its write may not have finished. (Its instruction counter cannot tell: it moves during the call.)
        where = sys._getframe(1) if writing and mine is not None else None
        targets = _writes(event, args) if writing else []
        for g in list(_ACTIVE.values()):
            with g._flushing:
                about = None if g is mine else {r for r in (g._rel(p) for p, _ in targets) if r}
                for t in list(g._pending) if writing else [tid]:
                    try:
                        g._flush(t, at_once=writing, caller=tid, about=about)
                    except Exception:  # noqa: BLE001
                        g.unrecorded = True
                if g is mine and writing:
                    try:
                        for path, kind in targets:
                            mine._saw(path, turn[1], tid, kind, announce=event == "shutil.rmtree", where=where)
                    except Exception:  # noqa: BLE001 — recording must never break the write; an unrecorded file is left
                        mine.unrecorded = True
    finally:
        _local.busy = False


def _carry_context() -> None:
    """A thread or a pool started from the heal's turn runs in the turn's context, so its writes are the heal's."""
    import concurrent.futures as cf

    start = threading.Thread.start
    if not getattr(start, "_forge_carries", False):
        def starting(self, *a, **kw):
            if _TURN.get() is not None:
                ctx, run = contextvars.copy_context(), self.run
                self.run = lambda: ctx.run(run)
            return start(self, *a, **kw)

        starting._forge_carries = True  # type: ignore[attr-defined]
        threading.Thread.start = starting  # type: ignore[method-assign]

    submit = cf.ThreadPoolExecutor.submit
    if getattr(submit, "_forge_carries", False):
        return

    def carrying(self, fn, /, *args, **kwargs):
        if _TURN.get() is not None:
            ctx = contextvars.copy_context()
            return submit(self, ctx.run, fn, *args, **kwargs)
        return submit(self, fn, *args, **kwargs)

    carrying._forge_carries = True  # type: ignore[attr-defined]
    cf.ThreadPoolExecutor.submit = carrying  # type: ignore[method-assign]


#: How often what the heal's finished writes left is hashed even when it does nothing else (a stop right after a
#: write still leaves its record).
FLUSH_EVERY_S = 0.2
#: How long the hook of a writer outside the heal waits for the heal's write to the file it is about to write to
#: finish (its call returned, the file no longer open to write here); past that the file is unsure.
FINISH_WAIT_S = 0.5
#: A write of the heal's is hashed at the heal's next event, at once: someone else may change the file soon after.
#: Only a file this process still holds open to write waits, and is looked at again no sooner than this.
BUSY_LOOK_S = 0.005


def _flusher() -> None:
    _local.busy = True  # this thread's own reads and record lines are not anyone's writes
    while True:
        time.sleep(FLUSH_EVERY_S)
        for g in list(_ACTIVE.values()):
            for t in list(g._pending):
                try:
                    g._flush(t, at_once=True, caller=None)
                except Exception:  # noqa: BLE001
                    g.unrecorded = True


def _install() -> None:
    global _installed
    if not _installed:
        sys.addaudithook(_hook)
        _carry_context()
        threading.Thread(target=_flusher, daemon=True, name="forge-heal-record").start()
        _installed = True


def _stack(tid: int) -> list[Any] | None:
    """The frames thread `tid` is in now, innermost first; None when it has ended."""
    frame = sys._current_frames().get(tid)
    if frame is None:
        return None
    out = []
    while frame is not None:
        out.append(frame)
        frame = frame.f_back
    return out


def _returned(stack: list[Any] | None, where: Any) -> bool:
    """Whether the call made from frame `where` has surely returned: that frame is no longer on its thread's stack.
    While it is, the call may still be under way (it is taken as such)."""
    if where is None or stack is None:
        return True  # nothing known of the call, or its thread has ended
    return not any(f is where for f in stack)


def _open_for_writing() -> set[tuple[int, int]]:
    """(device, inode) of every file this process holds open for writing."""
    out: set[tuple[int, int]] = set()
    try:
        fds = [int(x) for x in os.listdir("/dev/fd") if x.isdigit()]
    except OSError:
        return out
    for fd in fds:
        try:
            if fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY:
                continue
            st = os.fstat(fd)
        except OSError:
            continue
        out.add((st.st_dev, st.st_ino))
    return out


def _stat(path: Path) -> tuple[int, int, int, int] | None:
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _sha(path: Path) -> str | None:
    try:
        if path.is_symlink():
            return "link:" + os.readlink(path)
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        return h.hexdigest()
    except FileNotFoundError:
        return None
    except OSError:
        return "unreadable"


class Guard:
    """What a heal writes into an app, recorded as it writes it, and how to take exactly that back."""

    def __init__(self, output_dir: str | Path, *, gid: str | None = None):
        self.source = Path(output_dir)
        self.id = gid or f"{self.source.name}-{datetime.now(timezone.utc):%Y%m%d%H%M%S}-{uuid.uuid4().hex[:6]}"
        self.dir = home() / self.id
        self.files = self.dir / "files"
        self._roots = tuple({os.path.abspath(self.source), os.path.realpath(self.source)})
        #: Every file of the app's source as (size, mtime_ns) when the guard was taken.
        self.seen: dict[str, tuple[int, int]] = {}
        self.dirs: set[str] = set()
        #: rel → {"pre": "copied" | "absent" | "too_big" (before the heal's first write), "phases": [...],
        #: "sha": what the heal's last write or removal left (None: gone), "known": that hash is taken,
        #: "base": what it is put back to ("pre", or "theirs" / "absent" when someone else changed it between
        #: the heal's writes), "moved": "before" | "between" when someone else changed it, else None}
        self.record: dict[str, dict[str, Any]] = {}
        #: Folders the heal removed.
        self.dirs_gone: set[str] = set()
        #: The heal's files left because someone else changed them after its last write.
        self._left_heal: set[str] = set()
        #: Per thread, each file the heal announced a write to: what the file was when announced (inode, size,
        #: mtime_ns, ctime_ns; until that changes, the write may not have happened yet), and the file's write count
        #: then (a later write of the file makes this one's hash stale).
        # thread → file → (its stat when announced, the file's write count then, the frame that made the call)
        self._pending: dict[int, dict[str, tuple[tuple[int, int, int, int] | None, int, Any]]] = {}
        self._looked: dict[int, float] = {}
        #: Files an rmtree announced it removes: its own removal of each is not someone else's change.
        self._removing: dict[str, tuple[str | None, float]] = {}
        self._lock_rec = threading.Lock()
        #: One flush at a time: check, keep a copy, hash and record, and the hook's record of a write, are never
        #: interleaved with another flush (lock order: `_flushing`, then `_lock_rec`).
        self._flushing = threading.RLock()
        #: A write could not be recorded: the app may hold changes nobody can attribute.
        self.unrecorded = False
        #: Files changed while the heal ran that it did not write: left, and the heal is not applied.
        self.others: list[str] = []
        #: Files the heal wrote that someone changed after: left, and the heal is not applied.
        self.later: list[str] = []
        self.settled = False
        #: What each of the heal's files held when `changed` looked.
        self.after: dict[str, str | None] = {}
        #: Files `restore` left, and why.
        self.left_why: dict[str, str] = {}
        self._fh: Any = None

    @classmethod
    def take(cls, output_dir: str | Path) -> "Guard":
        _install()
        g = cls(output_dir)
        home().mkdir(parents=True, exist_ok=True)
        os.chmod(home(), 0o700)  # it holds copies of the app's own files
        g.dir.mkdir(mode=0o700, exist_ok=False)
        g._fh = _lock(g.dir / "guard.lock")
        try:
            g.seen, g.dirs = walk(g.source)
            g._append({"take": {"output_dir": str(g.source), "dirs": sorted(g.dirs)}})
            g.stage("turn")
            _ACTIVE[g.id] = g
        except BaseException:
            g.close()
            raise
        return g

    @contextlib.contextmanager
    def recording(self, phase: str):
        """Writes made in this context are the heal's, recorded as `phase`."""
        token = _TURN.set((self.id, phase))
        try:
            yield self
        finally:
            _TURN.reset(token)
            self._flush_all()

    # ── the record, on disk as it grows ────────────────────────────────────

    def _append(self, line: dict[str, Any]) -> None:
        with open(self.dir / "record.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line) + "\n")
            fh.flush()

    def _rel(self, path: Any) -> str | None:
        try:
            p = os.path.abspath(os.fsdecode(path))
        except (TypeError, ValueError):
            return None
        for root in self._roots:
            if p.startswith(root + os.sep):
                rel = p[len(root) + 1:].replace(os.sep, "/")
                parts = rel.split("/")
                if any(_skip_dir(x) for x in parts[:-1]) or rel.endswith(".log"):
                    return None
                if parts[0] == ".forge" and rel not in FORGE_KEPT:
                    return None  # Forge's own records
                return rel
        return None

    def _saw(self, path: Any, phase: str, tid: int, kind: str = "write", announce: bool = False,
             where: Any = None) -> None:
        rel = self._rel(path)
        if rel is None:
            return
        with self._lock_rec:
            if kind == "dir_gone":
                if rel not in self.dirs_gone:
                    self.dirs_gone.add(rel)
                    self._append({"rmdir": rel})
                return
            src = self.source / rel
            rec = self.record.get(rel)
            if rec is None:
                if src.is_symlink() or src.is_file():
                    if src.is_symlink() or src.stat().st_size <= MAX_COPY or rel in FORGE_KEPT:
                        dst = self.files / rel
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, dst, follow_symlinks=False)
                        pre = "copied"
                    else:
                        pre = "too_big"
                elif src.exists():
                    return  # a folder
                else:
                    pre = "absent"
                try:
                    st = os.lstat(src)
                    now: tuple[int, int] | None = (st.st_size, st.st_mtime_ns)
                except FileNotFoundError:
                    now = None
                rec = self.record[rel] = {
                    "pre": pre, "phases": [], "at": 0, "sha": None, "known": False, "base": "pre",
                    "mode": os.lstat(src).st_mode if pre == "copied" else None,
                    # someone else changed it between the guard and the heal's first write
                    "moved": "before" if self.seen.get(rel) != now else None}
                self._append({"rel": rel, "pre": pre, "mode": rec["mode"], "moved": rec["moved"]})
            elif rec["known"] or rec.get("unsure"):
                unsure = bool(rec.get("unsure"))
                cur = _sha(src)
                announced = self._removing.pop(rel, None) if kind == "gone" else None
                if (not unsure and announced is not None and announced[0] == cur
                        and time.monotonic() - announced[1] < 5):
                    pass  # rmtree's own removal of a file its event already recorded
                elif unsure or cur != rec["sha"]:
                    # Someone else changed it since the heal's last write (or wrote it while that write was being
                    # recorded): what they left is kept, and is what it is put back to from here on; the heal is
                    # not applied. An unsure file's lines cannot be told apart, so it is kept whole.
                    clean = ""
                    if cur is None:
                        rec["base"] = "absent"
                    else:
                        dst = self.dir / "theirs" / rel
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        tmp = dst.with_name(dst.name + ".new")
                        shutil.copy2(src, tmp, follow_symlinks=False)
                        if not unsure:
                            clean = self._without_the_heal(rel, tmp)
                        self._keep_earlier(rel, dst, tmp)
                        os.replace(tmp, dst)
                        rec["base"] = "theirs"
                    rec["moved"] = "unsure" if unsure else (rec["moved"] or "between")
                    rec["clean"], rec["unsure"] = clean, False
                    self._append({"rel": rel, "base": rec["base"], "moved": rec["moved"], "clean": clean})
            if phase not in rec["phases"]:
                rec["phases"].append(phase)
                self._append({"rel": rel, "phase": phase})
            rec["at"] = time.time_ns()
            rec["gen"] = rec.get("gen", 0) + 1
            if kind == "gone":
                if announce:
                    self._removing[rel] = (_sha(src), time.monotonic())
                rec["sha"], rec["known"] = None, True
                with contextlib.suppress(FileNotFoundError):
                    (self.dir / "last" / rel).unlink()
                for pending in self._pending.values():
                    pending.pop(rel, None)
                self._append({"rel": rel, "sha": None, "at": rec["at"]})
            else:
                rec["known"] = False
                self._pending.setdefault(tid, {})[rel] = (_stat(src), rec["gen"], where)
                self._looked.pop(tid, None)

    def _flush(self, tid: int, *, final: bool = False, at_once: bool = False, caller: int | None = None,
               about: set[str] | None = None) -> None:
        """Hash what the heal's announced writes left, once each write has finished: its call has returned and
        nothing of this process still has the file open to write.

        The hook runs just before a write. When `caller` is the thread that announced it, that thread has moved on,
        so the call has returned. Anyone else (the flusher, another thread's hook) looks at that thread's stack: the
        call has surely returned once the frame that made it is gone. A file can look written before then (an
        open for writing empties or makes it before its descriptor shows), so a call still under way is left for
        later; when the hook of a writer outside the heal finds one under way on a file it is about to write
        (`about`), what the file will hold cannot be told from the heal's write: it is unsure, left and named."""
        with self._flushing:
            rels = self._pending.get(tid)
            if not rels:
                return
            same = caller == tid
            now = time.monotonic()
            if same and not final and not at_once and now - self._looked.get(tid, 0.0) < BUSY_LOOK_S:
                return  # what is left is still open to write: looked at a moment ago
            # Each file's stat, then what this process holds open to write, then the stat again. A write of this
            # process that ends between the two looks shows as a change, and the file waits for the next look; once
            # both agree and the file is not open here, no new write of this process can begin while the flush lock
            # is held (its hook waits for it), so whatever changes the file after this is someone else.
            def look() -> dict[str, Any]:
                out: dict[str, Any] = {}
                for rel in list(rels):
                    try:
                        out[rel] = os.lstat(self.source / rel)
                    except OSError:
                        out[rel] = None
                return out

            def same_stat(a: Any, b: Any) -> bool:
                return (a is None and b is None) or (a is not None and b is not None and (
                    a.st_ino, a.st_size, a.st_mtime_ns, a.st_ctime_ns) == (b.st_ino, b.st_size, b.st_mtime_ns,
                                                                           b.st_ctime_ns))

            if about and not same and not final:
                self._wait_for_finish(tid, {r: rels[r][2] for r in rels if r in about})
            # Whether each call has returned is taken before the looks: a call that had returned by then has made
            # its descriptor, so a write not finished yet shows as open to write in the looks that follow.
            stack = None if same or final else _stack(tid)
            stats = look()
            busy = set() if final else _open_for_writing()
            again = stats if final else look()
            for rel, (announced, gen, where) in list(rels.items()):
                rec = self.record[rel]
                if rec.get("gen") != gen:
                    rels.pop(rel, None)  # written again since: that write's own entry settles it
                    continue
                full = again.get(rel)
                st: tuple[int, int, int, int] | None = (
                    (full.st_ino, full.st_size, full.st_mtime_ns, full.st_ctime_ns) if full is not None else None)
                if not final:
                    why_not = (
                        "under way" if stack is not None and not _returned(stack, where) else
                        "changed while looked at" if not same_stat(stats.get(rel), full) else
                        "still being written" if full is not None and (full.st_dev, full.st_ino) in busy else
                        "not yet happened" if not same and st == announced else "")
                    if why_not:
                        if about and rel in about:
                            # A writer outside the heal is about to write it, and the heal's write to it has not
                            # finished: what it will hold cannot be told from the heal's. Unsure: left and named.
                            with self._lock_rec:
                                if rec.get("gen") == gen:
                                    rec["sha"], rec["known"], rec["unsure"] = None, False, True
                                    rels.pop(rel, None)
                                    self._append({"rel": rel, "unsure": True, "at": rec["at"]})
                        continue  # looked at again next time
                sha, sure = self._keep_last(rel, st)
                with self._lock_rec:
                    if rec.get("gen") != gen:
                        rels.pop(rel, None)
                        continue
                    if sure:
                        rec["sha"], rec["known"] = sha, True
                        line: dict[str, Any] = {"rel": rel, "sha": sha, "at": rec["at"]}
                    else:
                        # The file changed while its hash was taken (another process wrote it): what it holds
                        # cannot be told from the heal's write, so it is not the heal's. Left, and named.
                        rec["sha"], rec["known"], rec["unsure"] = None, False, True
                        line = {"rel": rel, "unsure": True, "at": rec["at"]}
                    rels.pop(rel, None)
                self._append(line)
            with self._lock_rec:
                if not rels:
                    self._pending.pop(tid, None)
                    self._looked.pop(tid, None)
                elif same and not final:
                    self._looked[tid] = now

    def _wait_for_finish(self, tid: int, wheres: dict[str, Any]) -> None:
        """Wait (at most FINISH_WAIT_S) for the heal's writes to `wheres` to finish: each call returned, and the file
        no longer open to write here. The heal's thread needs nothing held here to finish its call."""
        deadline = time.monotonic() + FINISH_WAIT_S
        while wheres and time.monotonic() < deadline:
            stack, busy = _stack(tid), _open_for_writing()
            for rel, where in list(wheres.items()):
                try:
                    st = os.lstat(self.source / rel)
                    open_here = (st.st_dev, st.st_ino) in busy
                except OSError:
                    open_here = False
                if _returned(stack, where) and not open_here:
                    wheres.pop(rel)
            if wheres:
                time.sleep(0.0005)

    def _keep_last(self, rel: str, settling: tuple[int, int, int, int] | None) -> tuple[str | None, bool]:
        """What the heal's write left in `rel`, kept (so their work can be told from the heal's lines if someone
        else changes the file before the heal writes it again), and its hash; and whether that is sure.

        `settling` is the file as the flush decided to settle it. Not sure when the file is no longer that, or
        changes while it is copied (stat before and after, and the copy hashed): someone else wrote it."""
        src, last = self.source / rel, self.dir / "last" / rel
        with contextlib.suppress(FileNotFoundError):
            last.unlink()
        before = _stat(src)
        if before != settling:
            return None, False
        if before is None:
            return None, True
        if src.is_symlink() or before[1] <= MAX_COPY:
            last.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(src, last, follow_symlinks=False)
            except FileNotFoundError:
                return None, False
            sha = _sha(last)
        else:
            sha = _sha(src)
        if _stat(src) != before:
            with contextlib.suppress(FileNotFoundError):
                last.unlink()
            return None, False
        return sha, True

    def _keep_earlier(self, rel: str, dst: Path, new: Path) -> None:
        """What someone else left in `rel` before is never replaced: an earlier copy that the new one does not
        hold as it is moves to earlier/<n>/, and is kept and named with the rest."""
        if not (dst.exists() or dst.is_symlink()) or (not dst.is_symlink() and _sha(dst) == _sha(new)):
            return
        n = 0
        while (self.dir / "earlier" / str(n) / rel).exists() or (self.dir / "earlier" / str(n) / rel).is_symlink():
            n += 1
        keep = self.dir / "earlier" / str(n) / rel
        keep.parent.mkdir(parents=True, exist_ok=True)
        os.replace(dst, keep)

    def _earlier(self, rel: str) -> list[Path]:
        root = self.dir / "earlier"
        if not root.is_dir():
            return []
        dirs = sorted((d for d in root.iterdir() if d.name.isdigit()), key=lambda d: int(d.name))
        return [d / rel for d in dirs if (d / rel).exists() or (d / rel).is_symlink()]

    def _without_the_heal(self, rel: str, theirs: Path) -> str:
        """`theirs` (the file as someone else left it) with the heal's own changes since the last put-back point
        taken out, when that comes out clean: "done" when something of the heal's was taken out, "nothing" when
        the heal changed nothing there since that point, "" when it could not be done (`theirs` as it was)."""
        last = self.dir / "last" / rel
        rec = self.record[rel]
        if rec["known"] and rec["sha"] is None:  # the heal's last step removed it
            last = self.dir / "empty"
            last.write_bytes(b"")
        if not last.is_file() or last.is_symlink() or theirs.is_symlink():
            return ""
        try:
            base = self._base(rel)
        except GuardError:
            return ""
        with tempfile.TemporaryDirectory(dir=self.dir) as tmp:
            other = Path(tmp) / "base"
            if base is None:
                other.write_bytes(b"")
            elif base.is_symlink():
                return ""
            else:
                shutil.copyfile(base, other)
            proc = subprocess.run(["git", "merge-file", "-p", "--quiet", str(theirs), str(last), str(other)],
                                  capture_output=True, timeout=60)
            if proc.returncode == 0:
                changed = proc.stdout != theirs.read_bytes()
                theirs.write_bytes(proc.stdout)
                return "done" if changed else "nothing"
            # Next to their lines a merge sees a conflict; the heal's own change taken out where its lines still
            # stand exactly where it put them (no context), or not at all.
            diff = subprocess.run(["git", "diff", "--no-index", "-U0", "--no-color", "--no-ext-diff",
                                   "--src-prefix=a/", "--dst-prefix=b/", str(other), str(last)],
                                  capture_output=True, text=True, timeout=60)
            if diff.returncode == 0:
                return "nothing"  # the heal changed nothing there since that point
            if diff.returncode != 1 or not diff.stdout:
                return ""
            work = Path(tmp) / "f"
            shutil.copyfile(theirs, work)
            patch = re.sub(r"^(diff --git |--- a/|\+\+\+ b/).*$", lambda m: {
                "diff --git ": "diff --git a/f b/f", "--- a/": "--- a/f", "+++ b/": "+++ b/f"}[m.group(1)],
                diff.stdout, flags=re.M)
            done = subprocess.run(["git", "apply", "-R", "--unidiff-zero", "--whitespace=nowarn", "-"], cwd=tmp,
                                  input=patch, capture_output=True, text=True, timeout=60)
            if done.returncode != 0:
                return ""
            changed = work.read_bytes() != theirs.read_bytes()
            theirs.write_bytes(work.read_bytes())
        return "done" if changed else "nothing"

    def _flush_all(self) -> None:
        prev = getattr(_local, "busy", False)
        _local.busy = True
        try:
            with self._flushing:
                for tid in list(self._pending):
                    self._flush(tid, final=True)
        finally:
            _local.busy = prev

    @classmethod
    def _load(cls, folder: Path) -> tuple["Guard", dict[str, Any]]:
        g = cls("/", gid=folder.name)
        doc: dict[str, Any] = {}
        try:
            doc = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        for line in (folder / "record.jsonl").read_text(encoding="utf-8").splitlines():
            item = json.loads(line)
            if "take" in item:
                g.source = Path(item["take"]["output_dir"])
                g._roots = tuple({os.path.abspath(g.source), os.path.realpath(g.source)})
                g.dirs = set(item["take"].get("dirs") or [])
                continue
            if "rmdir" in item:
                g.dirs_gone.add(item["rmdir"])
                continue
            rec = g.record.setdefault(item["rel"], {"pre": None, "phases": [], "at": 0, "sha": None, "known": False,
                                                    "base": "pre", "mode": None, "moved": None})
            if "pre" in item:
                rec["pre"], rec["mode"], rec["moved"] = item["pre"], item.get("mode"), item.get("moved")
            if "base" in item:
                rec["base"], rec["moved"] = item["base"], item.get("moved") or rec["moved"]
                rec["clean"] = item.get("clean") or ""
                rec["unsure"] = False  # what someone else left is kept: put back to that from here on
            if "phase" in item:
                rec["phases"].append(item["phase"])
            if "sha" in item:
                rec["sha"], rec["known"], rec["at"] = item["sha"], True, item.get("at") or rec["at"]
            if item.get("unsure"):
                rec["sha"], rec["known"], rec["unsure"] = None, False, True
        return g, doc

    def stage(self, name: str) -> None:
        tmp = self.dir / "manifest.json.tmp"
        with contextlib.suppress(OSError):
            tmp.write_text(json.dumps({"output_dir": str(self.source), "stage": name}), encoding="utf-8")
            os.replace(tmp, self.dir / "manifest.json")

    def settle(self) -> None:
        """The heal's writes are taken back (or kept by a commit); nothing more is restored from this record.
        Every file of the heal's that is left keeps its copy from before the heal, and the reason says where."""
        self._keep_left()
        self.settled = True
        self.stage("settled")

    def _reconcile(self) -> None:
        """Each of the heal's files someone else changed after the heal's last write: their version, with the
        heal's own change taken out, when that comes out clean and nobody changed the file again meanwhile."""
        for rel in sorted(self._left_heal):
            target = self.source / rel
            if rel not in self.record or not target.is_file() or target.is_symlink():
                continue
            if self.record[rel].get("unsure"):
                continue  # what the heal left in it is not known: nothing of it can be taken out
            seen = _sha(target)
            work = self.dir / "work" / rel
            work.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, work)
            try:
                # Said only when it was done: something of the heal's taken out, and the file not changed again
                # meanwhile; otherwise the file is left as it is, and said so.
                if self._without_the_heal(rel, work) != "done" or _sha(work) == seen or _sha(target) != seen:
                    continue
                os.replace(work, target)
                self.left_why[rel] = ("changed by someone else after the heal wrote it; it was put back to their "
                                      "work without the heal's change")
            finally:
                with contextlib.suppress(FileNotFoundError):
                    work.unlink()

    def _keep_left(self) -> Path:
        self._reconcile()
        spare = events.home() / "interrupted" / self.id
        for rel in sorted(self.left_why):
            rec = self.record.get(rel)
            if rec is None or "is kept at" in self.left_why[rel]:
                continue
            kept = []
            for src, where, said in ((self.files / rel, "before-the-heal", "its copy from before the heal"),
                                     (self.dir / "theirs" / rel, "theirs", "what someone else left in it"),
                                     *((e, f"earlier-{i}", "what someone else left in it earlier")
                                       for i, e in enumerate(self._earlier(rel)))):
                if (src.exists() or src.is_symlink()) and not (where == "before-the-heal" and rec["pre"] != "copied"):
                    dst = spare / where / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    with contextlib.suppress(OSError):
                        shutil.copy2(src, dst, follow_symlinks=False)
                        kept.append(f"{said} is kept at {dst}")
            if kept:
                self.left_why[rel] += "; " + "; ".join(kept)
            elif rec["pre"] == "absent":
                self.left_why[rel] += "; it did not exist before the heal"
        return spare

    # ── what the heal did, and what others did meanwhile ───────────────────

    def _base(self, rel: str) -> Path | None:
        """The file `rel` is put back from; None when it is put back to absent."""
        rec = self.record[rel]
        if rec["base"] == "theirs":
            return self.dir / "theirs" / rel
        if rec["base"] == "absent" or rec["pre"] == "absent":
            return None
        if rec["pre"] == "too_big":
            raise GuardError(f"{rel}: too big to have been copied before the heal wrote it")
        return self.files / rel

    def _differs(self, rel: str) -> bool:
        target = self.source / rel
        there = target.exists() or target.is_symlink()
        try:
            base = self._base(rel)
        except GuardError:
            return True
        if base is None:
            return there
        return not there or not _same(base, target)

    def written(self, phase: str | None = None) -> list[str]:
        """Files the heal wrote (in `phase`) and that now differ from before its first write."""
        return sorted(r for r, rec in self.record.items()
                      if (phase is None or phase in rec["phases"]) and self._differs(r))

    def changed(self) -> list[str]:
        """The heal's own changes. Sets `others` (files changed meanwhile by anyone else) and `later` (files the
        heal wrote that hold something else now than its last write left): `later` are left as they are."""
        self._flush_all()
        now, _dirs = walk(self.source)
        mine, self.later = [], []
        held = fingerprint(self.source, self.written())
        for rel, sha in held.items():
            rec = self.record[rel]
            if rec.get("unsure"):
                self.later.append(rel)
                self.left_why[rel] = ("written by someone else while the heal's write to it was being recorded, so "
                                      "what it holds cannot be told from the heal's; it was left as it is")
            elif not rec["known"] or sha != rec["sha"]:
                self.later.append(rel)
                self._left_heal.add(rel)
                self.left_why[rel] = "changed by someone else after the heal wrote it, so it was left as it is"
            else:
                mine.append(rel)
        self.others = sorted(r for r in set(now) | set(self.seen)
                             if r not in self.record and now.get(r) != self.seen.get(r))
        for rel in self.others:
            self.left_why[rel] = "changed while the heal ran, but not by the heal, so it was left as it is"
        # The heal's own files someone else put back to how they were before the heal: nothing to undo, but the
        # app changed while the heal ran.
        undone = sorted(r for r, rec in self.record.items()
                        if r not in held and rec["known"] and not rec.get("unsure")
                        and _sha(self.source / r) != rec["sha"])
        for rel in undone:
            self.left_why[rel] = ("changed by someone else after the heal wrote it, back to how it was before the "
                                  "heal; it was left as it is")
        self.others = sorted(set(self.others) | set(undone))
        # Changed by someone else before or between the heal's writes: put back to what they left.
        moved = sorted(r for r, rec in self.record.items() if rec.get("moved") and r not in self.later)
        for rel in moved:
            self.left_why.setdefault(rel, self.moved_why(rel))
        self.others = sorted(set(self.others) | set(moved))
        self.after.update(held)
        return mine

    def moved_why(self, rel: str) -> str:
        """Why a file someone else changed while the heal ran was put back to what it is put back to."""
        return ((
                "written by someone else while the heal's write to it was being recorded; before the heal wrote "
                "it again, what it held then was kept, and it was put back to that: their work, with what the "
                "heal wrote before it still in it") if self.record[rel]["moved"] == "unsure" else (
                "changed by someone else while the heal ran, before the heal wrote it; it was put back to what "
                "they wrote") if self.record[rel]["moved"] == "before" else (
                "changed by someone else between the heal's writes; it was put back to their work without the "
                "heal's lines") if self.record[rel].get("clean") == "done" else (
                "changed by someone else between the heal's writes; it was put back to what they left, which "
                "holds nothing of the heal's") if self.record[rel].get("clean") == "nothing" else (
                "changed by someone else between the heal's writes; it was put back to what it held when the "
                "heal next wrote it: their work kept, with the heal's lines from before that still in it"))

    def unrestorable(self, rels: Iterable[str]) -> list[str]:
        """The heal's files too big to have been copied before its first write."""
        return [r for r in rels if (self.record.get(r) or {}).get("pre") == "too_big"]

    def patch(self, rels: Iterable[str]) -> str:
        """The heal's change to `rels` as a git patch, measured from each file just before the heal first wrote it."""
        parts = []
        for rel in rels:
            if not _PLAIN.match(rel):
                raise GuardError(f"{rel}: a name a patch cannot carry plainly")
            pre = (self.record.get(rel) or {}).get("pre")
            if pre not in ("copied", "absent"):
                raise GuardError(f"{rel}: no copy of it was kept, so its change cannot be measured")
            a = self.files / rel if pre == "copied" else None
            b = self.source / rel
            b_there = b.exists() or b.is_symlink()
            if a is None and not b_there:
                continue
            proc = subprocess.run(
                ["git", "diff", "--no-index", "--binary", "--no-color", "--no-ext-diff", "--no-renames",
                 "--src-prefix=a/", "--dst-prefix=b/", str(a) if a else "/dev/null", str(b) if b_there else "/dev/null"],
                capture_output=True, text=True, timeout=120)
            if proc.returncode not in (0, 1):
                raise GuardError(f"{rel}: {proc.stderr.strip()[:200]}")
            if proc.stdout:
                parts.append(_named(proc.stdout, rel))
        return "".join(parts)

    def restore(self, rels: Iterable[str], *, keep_displaced: Path | None = None,
                by_record: bool = False) -> list[str]:
        """Put each of the heal's files back: as it was just before the heal first wrote it, or, when someone else
        changed it between the heal's writes, as they left it.

        A file is touched only while it holds what the heal left: what `changed` saw, or with `by_record` (after a
        stop) what the heal's last recorded write left. Anything else is left, with the reason in `left_why`.
        Returns the files left."""
        left = []
        rels = list(rels)
        for rel in rels:
            rec, target = self.record.get(rel), self.source / rel
            if rec is None:
                left.append(rel)
                self.left_why.setdefault(rel, "not written by the heal, so it was left as it is")
                continue
            now = fingerprint(self.source, [rel])[rel]
            if by_record:
                if not rec["known"] or rec.get("unsure") or rec.get("sha") != now:
                    left.append(rel)
                    self._left_heal.add(rel)
                    self.left_why[rel] = ((
                        "written by someone else while the heal's write to it was being recorded, so what it holds "
                        "cannot be told from the heal's; it was left as it is") if rec.get("unsure") else (
                        "no record that the heal wrote what it holds now, so it was left as it is"))
                    continue
            elif rel in self.after and now != self.after[rel]:
                left.append(rel)
                self._left_heal.add(rel)
                self.left_why[rel] = "changed by someone else after the heal's turn, so it was left as it is"
                continue
            try:
                base = self._base(rel)
            except GuardError:
                left.append(rel)
                self.left_why[rel] = "too big to have been copied before the heal wrote it, so it was left as it is"
                continue
            if keep_displaced is not None and (target.exists() or target.is_symlink()):
                spare = keep_displaced / rel
                spare.parent.mkdir(parents=True, exist_ok=True)
                with contextlib.suppress(OSError):
                    shutil.copy2(target, spare, follow_symlinks=False)
            if base is not None:
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.is_symlink() or (base.is_symlink() and (target.exists() or target.is_symlink())):
                    target.unlink()
                if base.is_symlink():
                    os.symlink(os.readlink(base), target)
                else:
                    shutil.copy2(base, target)
                    if rec.get("mode") and rec["base"] == "pre":
                        with contextlib.suppress(OSError):
                            os.chmod(target, rec["mode"] & 0o7777)
            else:
                with contextlib.suppress(FileNotFoundError):
                    target.unlink()
                parent = target.parent
                while parent != self.source and os.path.relpath(parent, self.source).replace(os.sep, "/") \
                        not in self.dirs:
                    try:
                        parent.rmdir()
                    except OSError:
                        break
                    parent = parent.parent
        for rel in sorted(self.dirs_gone & self.dirs):  # folders the heal removed, there before it
            with contextlib.suppress(OSError):
                (self.source / rel).mkdir(parents=True, exist_ok=True)
        wrong = [r for r in rels if r not in left and self._differs(r)]
        if wrong:
            raise GuardError(f"could not put back: {', '.join(wrong[:5])}")
        return left

    def close(self, *, keep: bool = False) -> None:
        """Stop recording and let go; with `keep`, leave the record for `recover`."""
        _ACTIVE.pop(self.id, None)
        if self._fh is not None:
            with contextlib.suppress(OSError):
                fcntl.flock(self._fh, fcntl.LOCK_UN)
            self._fh.close()
            self._fh = None
        if not keep:
            shutil.rmtree(self.dir, ignore_errors=True)


def _named(diff: str, rel: str) -> str:
    """A `git diff --no-index` of two paths outside the app, renamed to the app's own path."""
    out = []
    head = True
    for line in diff.splitlines(keepends=True):
        if head:
            if line.startswith("diff --git "):
                line = f"diff --git a/{rel} b/{rel}\n"
            elif line.startswith("--- ") and not line.startswith("--- /dev/null"):
                line = f"--- a/{rel}\n"
            elif line.startswith("+++ ") and not line.startswith("+++ /dev/null"):
                line = f"+++ b/{rel}\n"
            elif line.startswith(("@@", "GIT binary patch", "Binary files")):
                head = False
        elif line.startswith("diff --git "):
            head = True
            line = f"diff --git a/{rel} b/{rel}\n"
        out.append(line)
    return "".join(out)


# ── committing only the heal's lines ───────────────────────────────────────


def _git(cwd: str | Path, *args: str, stdin: str | None = None, env: dict[str, str] | None = None
         ) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(cwd), input=stdin, capture_output=True, text=True, timeout=120,
                          env=env)


def files_of(patch: str) -> list[str]:
    return sorted(set(re.findall(r"^\+\+\+ b/(.+)$", patch, re.M)) | set(re.findall(r"^diff --git a/\S+ b/(\S+)", patch, re.M)))


def _created(patch: str) -> set[str]:
    """Files the patch itself creates."""
    out, current = set(), None
    for line in patch.splitlines():
        if line.startswith("diff --git a/"):
            current = line.split(" b/", 1)[1]
        elif line.startswith("new file mode") and current:
            out.add(current)
    return out


def _journal_dir() -> Path:
    return events.home() / "journal"


def can_commit(output_dir: str | Path, patch: str) -> tuple[bool, str]:
    """Whether `commit_patch` would commit `patch` on its own, and why not; nothing is written."""
    made, why = commit_patch(output_dir, patch, "", dry_run=True)
    return bool(made), why


def commit_patch(output_dir: str | Path, patch: str, message: str, *, reverse: bool = False,
                 actor: str = "smith", dry_run: bool = False) -> tuple[str | None, str]:
    """Commit exactly `patch` on the last commit and put it in the working tree.

    Neither half takes anything else along: the commit is built in an index of
    its own from the last commit, and the working tree gets the patch on top of
    whatever else is in it. Returns (commit, "") or (None, why nothing was done).
    """
    from services.git_service import COMMIT_ACTOR_TRAILER

    root = Path(output_dir)
    flag = ["-R"] if reverse else []
    if not patch.strip():
        return None, "the change is empty"
    head = _git(root, "rev-parse", "HEAD")
    if head.returncode != 0:
        return None, "the app has no commit to build on"
    parent = head.stdout.strip()
    check = _git(root, "apply", "--check", "--whitespace=nowarn", *flag, "-", stdin=patch)
    if check.returncode != 0:
        return None, ("the files it changes have been edited since, in the same lines: "
                      + (check.stderr or check.stdout).strip()[:300])
    with tempfile.TemporaryDirectory(prefix="forge-index-") as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}
        r = _git(root, "read-tree", parent, env=env)
        if r.returncode != 0:
            return None, f"git read-tree: {r.stderr.strip()[:200]}"
        cached = _git(root, "apply", "--cached", "--whitespace=nowarn", *flag, "-", stdin=patch, env=env)
        never = [f for f in files_of(patch) if _git(root, "cat-file", "-e", f"{parent}:{f}").returncode != 0
                 and f not in _created(patch)]
        if never:
            return None, (f"{', '.join(never[:3])} {'has' if len(never) == 1 else 'have'} never been committed, "
                          "so the fix cannot be committed on its own without taking the rest of the file along; "
                          "nothing was applied and the file is as it was")
        if cached.returncode != 0:
            return None, ("a file it changes also holds changes nobody has committed in or next to the same "
                          "lines, or was never committed, so the change cannot be committed on its own: "
                          + (cached.stderr or cached.stdout).strip()[:300])
        if dry_run:
            return parent, ""
        tree = _git(root, "write-tree", env=env)
        if tree.returncode != 0:
            return None, f"git write-tree: {tree.stderr.strip()[:200]}"
        made = _git(root, "commit-tree", tree.stdout.strip(), "-p", parent, "-m",
                    f"{message.rstrip()}\n\n{COMMIT_ACTOR_TRAILER}: {actor}")
        if made.returncode != 0:
            return None, f"git commit-tree: {made.stderr.strip()[:200]}"
        commit = made.stdout.strip()
    # The journal names the commit before HEAD moves, so a stop between the two
    # halves is finished on the next start (`recover`).
    jdir = _journal_dir()
    jdir.mkdir(parents=True, exist_ok=True)
    journal = jdir / f"{commit}.json"
    journal.write_text(json.dumps({"output_dir": str(root), "commit": commit, "parent": parent, "patch": patch,
                                   "reverse": reverse}), encoding="utf-8")
    # Only an answer removes the journal; a stop leaves it for `recover`.
    moved = _git(root, "update-ref", "HEAD", commit, parent)
    if moved.returncode != 0:
        _forget(journal)
        return None, "the app's last commit changed meanwhile, so nothing was applied"
    worked = _git(root, "apply", "--whitespace=nowarn", *flag, "-", stdin=patch)
    if worked.returncode != 0:
        _git(root, "update-ref", "HEAD", parent, commit)
        _forget(journal)
        return None, "the files changed meanwhile, so nothing was applied: " + worked.stderr.strip()[:200]
    _git(root, "reset", "-q", commit, "--", *files_of(patch))
    _forget(journal)
    return commit, ""


def _forget(journal: Path) -> None:
    with contextlib.suppress(OSError):
        journal.unlink()


def revert(output_dir: str | Path, commit: str) -> tuple[bool, str]:
    """Take a heal's commit back out, leaving everything since that nobody committed."""
    shown = _git(output_dir, "show", "--binary", "--format=", "--no-color", "--no-ext-diff", commit)
    if shown.returncode != 0:
        return False, shown.stderr.strip()[:300]
    made, why = commit_patch(output_dir, shown.stdout, f"Revert {commit[:8]} (undone after it went live)",
                             reverse=True)
    return (True, "") if made else (False, why)


# ── after a stop ───────────────────────────────────────────────────────────


def recover(output_dir: str | Path | None = None) -> dict[str, int]:
    """Guards and half-made commits nobody holds any more: put back, or finish."""
    out = {"guards": 0, "files": 0, "commits": 0, "left": 0}
    for j in sorted(_journal_dir().glob("*.json")) if _journal_dir().exists() else []:
        try:
            doc = json.loads(j.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if output_dir is not None and Path(doc["output_dir"]) != Path(output_dir):
            continue
        root, flag = doc["output_dir"], (["-R"] if doc.get("reverse") else [])
        head = _git(root, "rev-parse", "HEAD").stdout.strip()
        if head == doc["commit"] and _git(root, "apply", "--check", *flag, "-", stdin=doc["patch"]).returncode == 0:
            _git(root, "apply", "--whitespace=nowarn", *flag, "-", stdin=doc["patch"])
            _git(root, "reset", "-q", doc["commit"], "--", *files_of(doc["patch"]))
            out["commits"] += 1
            events.record("heal.interrupted", output_dir=root, outcome="finished",
                          payload={"commit": doc["commit"], "files": files_of(doc["patch"])})
        with contextlib.suppress(OSError):
            j.unlink()
    if not home().exists():
        return out
    for folder in sorted(home().iterdir()):
        if not folder.is_dir():
            continue
        fh = _lock(folder / "guard.lock")
        if fh is None:
            continue  # in use
        try:
            try:
                g, doc = Guard._load(folder)
            except (OSError, ValueError, KeyError):
                logger.warning("[learning] heal record %s unreadable; left in place", folder.name)
                continue
            if output_dir is not None and g.source != Path(output_dir):
                continue
            if g.source.exists() and doc.get("stage", "turn") == "turn" and (g.record or g.dirs_gone):
                # Only what the record shows the heal wrote, and only while the file still holds what the heal's
                # last recorded write left; anything else is left, and what it held is kept beside it.
                rels = g.written()
                spare = events.home() / "interrupted" / g.id
                left = g.restore(rels, keep_displaced=spare, by_record=True) if rels else []
                moved = [r for r, rec in g.record.items() if rec.get("moved") and r not in left]
                for rel in moved:
                    g.left_why.setdefault(rel, g.moved_why(rel))
                g._keep_left()
                out["files"] += len(rels) - len(left)
                out["left"] += len(left)
                if rels or g.dirs_gone:
                    events.record("heal.interrupted", output_dir=str(g.source), outcome="put_back",
                                  payload={"files": rels[:50], "not_put_back": {r: g.left_why.get(r, "") for r in left},
                                           "put_back_to_what_others_left": {r: g.left_why.get(r, "") for r in moved},
                                           "kept_under": str(spare)})
            out["guards"] += 1
            shutil.rmtree(folder, ignore_errors=True)
        except Exception:  # noqa: BLE001 — left for the next start
            logger.warning("[learning] could not recover heal guard %s", folder.name, exc_info=True)
        finally:
            with contextlib.suppress(OSError):
                fcntl.flock(fh, fcntl.LOCK_UN)
            fh.close()
    return out
