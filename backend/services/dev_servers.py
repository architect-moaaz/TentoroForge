"""Every `next dev` the platform starts, on disk, and the reaper that ends
the ones nobody is using.

A generated app's dev server grows to three or four gigabytes. The platform
starts them for the Preview tab, for the build's boot check, for the page
reviewer and for Smith's trials — each in its own process group, so it
survives the worker that started it. The registries that knew about them were
in that worker's memory. When a worker died (the host ran out of memory) its
servers kept running with nobody left to stop them, and a Preview opened two
hours earlier was never stopped either. On forge-v3 four of them held twelve
of the host's sixteen gigabytes; the kernel killed the reviewer's browser and
the backend's workers, and every Smith turn in flight died with them
(ihf6pjga, 2026-10-05).

So every server is written down here — one small file per process group, in a
directory every worker and every checkout on the machine shares — and a reaper
in each worker ends:

  * a server whose owner process is gone: nothing will ever use or stop it
    (a check's browser is written down here too, for the same end);
  * a Preview nobody has opened for `PREVIEW_IDLE_S`;
  * the least recently used Previews beyond `MAX_PREVIEWS`.

A server still in use by a live owner — a review, a trial, a boot check — is
never touched: those end themselves when their work does.

A Preview the reaper ended leaves a tombstone naming its app, so the next
request for it starts it again instead of answering 503 to an open tab.
"""
from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: Shared by every worker and every backend on the machine.
DIR = Path(os.environ.get("FORGE_DEV_SERVERS_DIR") or Path(tempfile.gettempdir()) / "forge-dev-servers")

#: A Preview unopened this long is ended.
PREVIEW_IDLE_S = int(os.environ.get("FORGE_PREVIEW_IDLE_MINUTES") or 30) * 60
#: At most this many Previews at once; starting one more ends the stalest.
MAX_PREVIEWS = int(os.environ.get("FORGE_MAX_PREVIEWS") or 2)
#: How long a tombstone lets an open tab bring its Preview back.
TOMBSTONE_S = 24 * 3600
#: How often each worker's reaper looks.
REAP_EVERY_S = 60


#: The heap every app dev server runs with, in MB. A generated app's page pulls
#: ~6,700 modules and `next dev` keeps every page it has compiled: a trial
#: server reached 7.5 GB, a backend worker missed its health ping, and the
#: kernel killed the server (forge-v3, 2026-10-09 12:42). Capped, a runaway
#: server fails on its own instead of taking the host and everyone's turns.
HEAP_MB = int(os.environ.get("FORGE_DEV_SERVER_HEAP_MB") or 2560)

#: The heap a server for TRYING an app runs with — the page review, the
#: statements, Smith's trials. A try opens every page of the app in one
#: sitting, and `next dev` keeps each page it compiled (~6,500 modules a
#: page); at 2.5 GB Next's own watchdog restarted the server ten times in one
#: turn (Personal Finance, forge-v3, 2026-10-15 05:00), each restart dropping
#: the request in flight. A Preview a person browses keeps the smaller cap;
#: at most `MAX_TRIALS` of these run at once.
TRIAL_HEAP_MB = int(os.environ.get("FORGE_TRIAL_HEAP_MB") or 4096)

#: WHAT THE HOST COUNTS IS RESIDENT MEMORY, NOT THE HEAP. `TRIAL_HEAP_MB`
#: caps JavaScript's heap; webpack's caches and SWC sit outside it. A check
#: server capped at 4 GB of heap held 6.1 GB when the kernel killed it, and
#: every page the build's check tried after that was counted as not working
#: (6m1a22xb, forge-v3, 2026-10-22 17:06). Two trial servers, their browsers
#: and the platform share sixteen gigabytes, so a trial server is held to:
#:
#: * `TRIAL_RSS_MB` — past it, the server is started afresh at the next moment
#:   nothing is using it (between one person's pages and the next's);
#: * `TRIAL_RSS_CEILING_MB` — past it, it is started afresh at once, before the
#:   kernel picks something to kill. What was in flight is asked again.
#:
#: The next check on the same app filled the host again at 04:31 the next
#: morning, and the kernel's choice took a backend worker with it; so the
#: shares leave room for two servers, their browsers and the platform.
TRIAL_RSS_MB = int(os.environ.get("FORGE_TRIAL_RSS_MB") or 3072)
TRIAL_RSS_CEILING_MB = int(os.environ.get("FORGE_TRIAL_RSS_CEILING_MB") or 4352)


def group_rss_mb(pgid: int) -> int:
    """Resident memory of every process in group `pgid`, in MB (0 when none
    can be read). `next dev` is several processes; the host counts them all."""
    pgid = int(pgid or 0)
    if pgid <= 0:
        return 0
    total_kb = 0
    proc = Path("/proc")
    if proc.is_dir():
        page_kb = os.sysconf("SC_PAGE_SIZE") // 1024
        for d in proc.iterdir():
            if not d.name.isdigit():
                continue
            try:
                stat = (d / "stat").read_text()
                if int(stat[stat.rindex(")") + 2:].split()[2]) != pgid:
                    continue
                total_kb += int((d / "statm").read_text().split()[1]) * page_kb
            except (OSError, ValueError, IndexError):
                continue
        return total_kb // 1024
    try:
        out = subprocess.run(["ps", "-A", "-o", "pgid=,rss="], capture_output=True, text=True, timeout=10).stdout
    except Exception:  # noqa: BLE001 — unreadable is unknown, never a reason to act
        return 0
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] == str(pgid):
            total_kb += int(parts[1])
    return total_kb // 1024


def tree_rss_mb(root_pid: int) -> int:
    """Memory held by a process and everything it started, in MB, on any host: what a run COSTS the machine.

    `group_rss_mb` reads Linux's process groups and gives 0 on Windows, where the limit it feeds therefore never acts. This
    one walks the parent-child tree there, and is used only to MEASURE: nothing is restarted by what it reads."""
    root_pid = int(root_pid or 0)
    if root_pid <= 0:
        return 0
    if os.name != "nt":
        return group_rss_mb(root_pid)
    script = ("Get-CimInstance Win32_Process | ForEach-Object "
              "{ \"$($_.ProcessId),$($_.ParentProcessId),$($_.WorkingSetSize)\" }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                             timeout=30).stdout
    except Exception:  # noqa: BLE001 - unreadable is unknown, never a reason to act
        return 0
    size: dict[int, int] = {}
    kids: dict[int, list[int]] = {}
    for line in out.splitlines():
        parts = line.strip().split(",")
        if len(parts) == 3 and all(x.isdigit() for x in parts):
            pid, ppid, ws = (int(x) for x in parts)
            size[pid] = ws
            kids.setdefault(ppid, []).append(pid)
    total, seen, stack = 0, set(), [root_pid]
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        total += size.get(pid, 0)
        stack.extend(kids.get(pid, []))
    return total // (1024 * 1024)


#: How many dev servers for trying an app — the statements, Smith's trials,
#: the page review — may run at once. More wait for a slot.
MAX_TRIALS = int(os.environ.get("FORGE_MAX_TRIAL_SERVERS") or 2)

#: How long a trial waits for a slot before it is said to be unavailable.
SLOT_WAIT_S = float(os.environ.get("FORGE_TRIAL_SLOT_WAIT_S") or 900)


#: FREE MEMORY A CHECK WAITS FOR. A place being free says how many checks run,
#: not what else the machine holds: with every rule above kept, forge-v3 went
#: down to 450 MB (2026-12-29). A server for trying an app starts once this
#: much is free, in MB (0: never wait), and never asks for more than
#: `FREE_SHARE` of the machine, so a small one can still check its apps.
TRIAL_FREE_MB = int(os.environ.get("FORGE_TRIAL_FREE_MB") or 2048)
FREE_SHARE = 0.15


#: Where memory is read. Module attributes so a test can point them at files of its own.
MEMINFO = Path("/proc/meminfo")
CGROUP = Path("/sys/fs/cgroup")


def _host_memory_mb() -> tuple[int, int] | None:
    try:
        text = MEMINFO.read_text()
        found = {k: int(v.split()[0]) // 1024 for k, v in
                 (line.split(":", 1) for line in text.splitlines() if ":" in line)
                 if k in ("MemAvailable", "MemTotal")}
        return found["MemAvailable"], found["MemTotal"]
    except (OSError, ValueError, KeyError, IndexError):
        return None


def _read_bytes(path: Path) -> int | None:
    try:
        text = path.read_text().strip()
        return None if not text or text == "max" else int(text.split()[0])
    except (OSError, ValueError):
        return None


def _stat(path: Path) -> dict[str, int]:
    try:
        return {k: int(v) for k, _, v in (line.partition(" ") for line in path.read_text().splitlines()) if v.isdigit()}
    except OSError:
        return {}


def _container_memory_mb() -> tuple[int, int] | None:
    """(available, limit) under THE BACKEND CONTAINER'S OWN LIMIT, in MB; None without one. Everything this platform
    starts runs inside it, and when it is full the kernel picks what to kill inside it, a worker as readily as a
    browser, however much the host has spare. Held memory counts less the file cache the kernel can drop: all of the
    inactive part, half of the active one (the rest is code the programs are running, and dropping it is the thrash
    that froze a host). cgroup v2 first, v1 where the host still has it."""
    limit = _read_bytes(CGROUP / "memory.max")
    if limit is not None:
        used, stat = _read_bytes(CGROUP / "memory.current") or 0, _stat(CGROUP / "memory.stat")
        cache = stat.get("inactive_file", 0) + stat.get("active_file", 0) // 2
    else:
        v1 = CGROUP / "memory"
        limit = _read_bytes(v1 / "memory.limit_in_bytes")
        if limit is None or limit >= 1 << 60:      # v1 writes "no limit" as a huge number
            return None
        used, stat = _read_bytes(v1 / "memory.usage_in_bytes") or 0, _stat(v1 / "memory.stat")
        cache = stat.get("total_inactive_file", 0) + stat.get("total_active_file", 0) // 2
    mb = 1024 * 1024
    return max(0, limit - max(0, used - cache)) // mb, limit // mb


def memory_mb() -> tuple[int, int] | None:
    """(available, total) memory in MB for what the platform starts: the tighter of the machine
    and the backend container's own limit. None where neither can be read (no /proc: a laptop),
    and then nothing waits for it."""
    seen = [m for m in (_host_memory_mb(), _container_memory_mb()) if m is not None]
    return min(seen) if seen else None


def wait_for_memory(need_mb: int, *, wait_s: float, what: str) -> None:
    """Wait until `short_of_memory(need_mb)` clears, for work that holds no place of its own (a Preview, a boot
    check): it starts only when the machine can take it. Raises `SlotUnavailable` after `wait_s`."""
    started = time.monotonic()
    told = -1.0
    while (free := short_of_memory(need_mb)) is not None:
        waited = time.monotonic() - started
        if waited >= wait_s:
            raise SlotUnavailable(f"the machine was short of memory ({free} MB free) for the whole {wait_s:.0f}s "
                                  f"{what} waited")
        if told < 0 or waited - told >= 60:
            told = waited
            logger.info("[dev-servers] %s waits: %s MB free", what, free)
        time.sleep(min(2.0, max(0.05, wait_s - waited)))


def short_of_memory(need_mb: int) -> int | None:
    """The MB available when that is less than a check needing `need_mb` may
    start with; None when there is enough, or it cannot be told."""
    seen = memory_mb() if need_mb > 0 else None
    if seen is None:
        return None
    free, total = seen
    return free if free < min(need_mb, int(total * FREE_SHARE)) else None


#: How many `next build`s run at once on the machine, and the free memory one waits for, in MB. A build grows to
#: gigabytes, like a check server, and was the one heavy thing that waited for nothing.
MAX_BUILDS = int(os.environ.get("FORGE_MAX_BUILDS") or 2)
BUILD_FREE_MB = int(os.environ.get("FORGE_BUILD_FREE_MB") or 2048)
#: The free memory a Preview's server waits for before it starts, in MB, and for how long a person waits on it.
PREVIEW_FREE_MB = int(os.environ.get("FORGE_PREVIEW_FREE_MB") or 2048)
PREVIEW_WAIT_S = 120
#: How long a build's own steps (its `next build`, its boot check) wait for room, in seconds. A build has paid for its
#: model work by then; a busy machine makes it later, and only after this long does it end, saying the machine was busy.
BUILD_ROOM_WAIT_S = float(os.environ.get("FORGE_BUILD_ROOM_WAIT_S") or 3600)


def capped_env(env: dict[str, str], *, heap_mb: int | None = None) -> dict[str, str]:
    """`env` with the dev server's heap cap in `NODE_OPTIONS` (one already
    there is kept). `heap_mb` names the cap; a Preview's by default."""
    cap = HEAP_MB if heap_mb is None else int(heap_mb)
    opts = str(env.get("NODE_OPTIONS") or "")
    if "--max-old-space-size" in opts or cap <= 0:
        return dict(env)
    return {**env, "NODE_OPTIONS": f"{opts} --max-old-space-size={cap}".strip()}


class SlotUnavailable(RuntimeError):
    """Every slot stayed taken, or the machine short of memory, for the whole wait."""


def _try_lock(fh: Any) -> bool:
    """Take the slot's lock file without waiting: `flock` where there is one, `msvcrt.locking` on Windows (which has no fcntl:
    `import fcntl` there was a ModuleNotFoundError that stopped every page trial)."""
    try:
        import fcntl
    except ImportError:
        import msvcrt

        try:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fh: Any) -> None:
    try:
        import fcntl
    except ImportError:
        import msvcrt

        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        return
    fcntl.flock(fh, fcntl.LOCK_UN)



class TrialSlot:
    """One of `MAX_TRIALS` places to run an app's dev server for a trial.

    A lock file per slot in the directory every worker shares, held with
    `flock`: released when it is let go, and by the kernel when the process
    holding it dies — a worker killed mid-trial never strands a slot.

    With a place in hand it also waits for free memory (`need_mb`), so those
    behind it do not all start on the same free gigabyte. `name` is another
    kind of place, counted apart (`services.check_browsers`)."""

    def __init__(self, *, wait_s: float | None = None, slots: int | None = None, on_wait: Any = None,
                 name: str = "trial-slot", need_mb: int | None = None, what: str = "apps were already being tried"):
        self.wait_s = SLOT_WAIT_S if wait_s is None else wait_s
        self.slots = max(1, MAX_TRIALS if slots is None else slots)
        self.name = name
        self.need_mb = TRIAL_FREE_MB if need_mb is None else need_mb
        self.what = what
        self._fh: Any = None
        #: Called as `on_wait(slots, seconds_waited)` when every place is taken, then again each minute: how a person
        #: in the line is told they are waiting and not stuck.
        self.on_wait = on_wait

    def _take(self) -> int | None:
        for i in range(self.slots):
            fh = open(DIR / f"{self.name}-{i}.lock", "a+")  # noqa: SIM115 — held until release
            if _try_lock(fh):
                self._fh = fh
                return i
            fh.close()
        return None

    def acquire(self) -> int:
        DIR.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        deadline = started + self.wait_s
        told = -1.0
        mine: int | None = None
        try:
            while True:
                if mine is None:
                    mine = self._take()
                free = None if mine is None else short_of_memory(self.need_mb)
                if mine is not None and free is None:
                    return mine
                waited = time.monotonic() - started
                if self.on_wait is not None and (told < 0 or waited - told >= 60):
                    told = waited
                    try:
                        self.on_wait(self.slots, waited)
                    except Exception:  # noqa: BLE001 - telling someone they wait never stops the wait
                        pass
                if time.monotonic() >= deadline:
                    raise SlotUnavailable(
                        f"{self.slots} {self.what} for the whole {self.wait_s:.0f}s wait" if mine is None else
                        f"the machine was short of memory ({free} MB free) for the whole {self.wait_s:.0f}s wait")
                time.sleep(2)
        except BaseException:
            self.release()
            raise

    def release(self) -> None:
        if self._fh is not None:
            try:
                _unlock(self._fh)
            finally:
                self._fh.close()
                self._fh = None


def _path(pgid: int) -> Path:
    return DIR / f"{int(pgid)}.json"


def _proc(pid: int, *, ask_ps: bool = True) -> tuple[int, str] | None:
    """(parent, start time) of `pid` as the OS tells it — the start time is
    what tells this process from a later one that reused its number. None
    when there is no such process, or it cannot be read."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        # The command may hold spaces and parentheses; fields resume after
        # the last ')': state, ppid, … start time is the 20th.
        rest = stat[stat.rindex(")") + 2:].split()
        return int(rest[1]), rest[19]
    except (OSError, ValueError, IndexError):
        pass
    if Path("/proc").is_dir() or not ask_ps:
        return None
    try:
        out = subprocess.run(["ps", "-o", "ppid=,lstart=", "-p", str(int(pid))],
                             capture_output=True, text=True, timeout=5).stdout.split(None, 1)
        return int(out[0]), out[1].strip()
    except Exception:  # noqa: BLE001 — unreadable is unknown, never a reason to act
        return None


def _started(pid: int) -> str | None:
    seen = _proc(pid)
    return seen[1] if seen else None


def _alive(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OSError):
        return True
    return True


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(int(pgid), 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OSError):
        return True
    return True


def track(pid: int, *, port: int, root: str | Path, kind: str, key: str = "") -> None:
    """A dev server started as the leader of its own process group `pid`.

    `kind` is "preview" for a server people open, anything else for one a
    piece of work started and will stop; `key` is what the Preview is found
    by again (the project's short id)."""
    # ONLY OUR OWN. A record is an order to end a process group one day; a
    # number that is not a group this process started — a test's fake, a
    # child that already exited and was replaced — must never become one.
    #
    # Read from /proc where there is one (the platform's containers). Without
    # it (a laptop) nothing is spawned to ask, here on the path that starts a
    # server: the record carries no start time and the group check is all.
    # PROCESS GROUPS ARE A POSIX NOTION. Where the platform has none (Windows) there is nothing to
    # record and nothing for the reaper to end: it only acts on what is written here, and every
    # caller already stops its own server (`proc_compat.kill_group`). Without this the missing
    # `os.getpgid` escaped as an AttributeError and the build's own check of the app ("the app could
    # not be started to check it") reported every page as not working.
    if not hasattr(os, "getpgid"):
        return
    seen = _proc(int(pid), ask_ps=False)
    try:
        ours = (seen is None or seen[0] == os.getpid()) and os.getpgid(int(pid)) == int(pid)
    except (OSError, AttributeError):
        # AttributeError: Windows has no process groups (`os.getpgid`). Nothing is recorded there, and the callers that
        # start a server end it themselves (`taskkill /T`): the build's last step used to die on this line.
        ours = False
    if not ours:
        return
    try:
        DIR.mkdir(parents=True, exist_ok=True)
        _path(pid).write_text(json.dumps({
            "pgid": int(pid), "port": int(port), "root": str(root), "kind": kind,
            "key": key, "owner": os.getpid(), "ownerStarted": (_proc(os.getpid(), ask_ps=False) or (0, None))[1],
            "started": seen[1] if seen else None, "at": time.time()}))
    except OSError as exc:
        logger.warning("[dev-servers] could not record %s on %s: %s", kind, port, exc)


def forget(pid: int | None) -> None:
    """The server was stopped by whoever started it."""
    if not pid:
        return
    try:
        _path(pid).unlink()
    except OSError:
        pass


def touch(port: int) -> None:
    """Someone used the server on `port` just now."""
    for path, rec in _records():
        if rec.get("port") == port:
            try:
                os.utime(path)
            except OSError:
                pass
            return


def reaped(key: str) -> str | None:
    """The app folder of `key`'s Preview if the reaper ended it, so a request
    for it can start it again. Consumed: one request brings it back."""
    if not key:
        return None
    for path in DIR.glob("*.reaped"):
        try:
            rec = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if rec.get("key") == key:
            try:
                path.unlink()
            except OSError:
                pass
            return str(rec.get("root") or "") or None
    return None


def was_reaped(pid: int) -> bool:
    """The reaper ended this server — it is not a crash to restart."""
    return (DIR / f"{int(pid)}.reaped").exists()


def _records() -> list[tuple[Path, dict[str, Any]]]:
    out = []
    try:
        paths = list(DIR.glob("*.json"))
    except OSError:
        return out
    for path in paths:
        try:
            rec = json.loads(path.read_text())
            rec["used"] = path.stat().st_mtime
        except (OSError, ValueError):
            continue
        out.append((path, rec))
    return out


def _gone(rec: dict[str, Any]) -> bool:
    """The process group is no longer the one recorded."""
    pgid = int(rec.get("pgid") or 0)
    if not pgid or not _group_alive(pgid):
        return True
    started = rec.get("started")
    return bool(started) and _started(pgid) not in (None, started)


def _orphaned(rec: dict[str, Any]) -> bool:
    owner = int(rec.get("owner") or 0)
    if not owner or not _alive(owner):
        return True
    started = rec.get("ownerStarted")
    return bool(started) and _started(owner) not in (None, started)


def _end(path: Path, rec: dict[str, Any], why: str) -> None:
    pgid = int(rec["pgid"])
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            break
        for _ in range(20):
            if not _group_alive(pgid):
                break
            time.sleep(0.25)
        if not _group_alive(pgid):
            break
    logger.info("[dev-servers] ended %s on port %s for %s (%s)", rec.get("kind"), rec.get("port"),
                rec.get("root"), why)
    try:
        if rec.get("kind") == "preview":
            path.rename(path.with_suffix(".reaped"))
        else:
            path.unlink()
    except OSError:
        pass


def make_room(*, keep: int = MAX_PREVIEWS) -> int:
    """End the least recently used Previews so at most `keep` remain.
    Returns how many were ended."""
    previews = sorted(((p, r) for p, r in _records() if r.get("kind") == "preview" and not _gone(r)),
                      key=lambda pr: pr[1]["used"])
    ended = 0
    for path, rec in previews[:max(0, len(previews) - max(0, keep))]:
        _end(path, rec, f"more than {keep} previews running")
        ended += 1
    return ended


def reap(now: float | None = None) -> list[str]:
    """One pass: forget what is gone, end what is orphaned, idle or over the
    cap. Returns a line per server ended."""
    now = time.time() if now is None else now
    ended: list[str] = []
    for path, rec in _records():
        if _gone(rec):
            forget(rec.get("pgid"))
            continue
        why = ""
        if _orphaned(rec):
            why = "the process that started it is gone"
        elif rec.get("kind") == "preview" and now - rec["used"] > PREVIEW_IDLE_S:
            why = f"not opened for {int((now - rec['used']) // 60)} minutes"
        if why:
            _end(path, rec, why)
            ended.append(f"{rec.get('kind')} {rec.get('root')}: {why}")
    ended += ["preview: more previews running than allowed"] * make_room()
    for stone in DIR.glob("*.reaped") if DIR.is_dir() else []:
        try:
            if now - stone.stat().st_mtime > TOMBSTONE_S:
                stone.unlink()
        except OSError:
            pass
    return ended


async def reaper() -> None:
    """Each worker's loop. Two workers reaping at once is harmless: ending a
    group twice finds it gone the second time."""
    import asyncio
    while True:
        try:
            await asyncio.to_thread(reap)
        except Exception:  # noqa: BLE001 — the reaper never takes a worker down
            logger.exception("[dev-servers] reap failed")
        try:
            from services.blueprint.page_review import reap_copies
            await asyncio.to_thread(reap_copies)           # copies of an app's data a killed review left behind
        except Exception:  # noqa: BLE001
            logger.exception("[dev-servers] reaping leftover database copies failed")
        await asyncio.sleep(REAP_EVERY_S)
