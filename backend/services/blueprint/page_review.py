"""The page reviewer — every coded page looked at, and fixed by its author.

A page that compiles can still be a poor page: crowded, flat, a table where a
board was wanted, a KPI with no context, an action you cannot find. Only
looking at it shows that. So after the application is assembled, this:

1. boots it the way a user would — `start.sh --seed-only` (its database,
   migrated and seeded) and the dev server;
2. signs in AS SOMEONE THE PAGE IS FOR and screenshots every page that has
   code (`scripts/page_shots.mjs`), opening a `[id]` route on a real record.
   A page the seeded administrator's role opens is opened as them; a page
   restricted to another role is opened with a session minted for that role
   (`services.preview_session`), as a login of that role from the database
   copy when there is one. nlwtcyz5's Parent-only /notifications was reviewed
   as the Admin, scored the 403 page it got, and was rewritten twice for it;
3. shows each screenshot to a reviewer model with the page's contract, the
   app's direction and the design principles, and gets a verdict: a score,
   what works, and each problem with where it is and how to fix it;
4. hands every page that did not pass back to the UI engineer with that
   review as its brief and its current code, compiles the rewrite, commits it,
   and — the dev server reloading what changed — looks again.

Bounded: `ROUNDS` looks at most. A page still judged wanting keeps its best
compiled version and the review is recorded; nothing is lost. Everything the
reviewer needs outside Python (Docker for the database, Playwright for the
browser) is checked first — without it the review is skipped and says why.
"""
from __future__ import annotations

from services.proc_compat import bash, group_kwargs, kill_group, tool
import concurrent.futures as cf
import json
import logging
import os
import shutil
import signal
import socket
import subprocess
import threading
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from services.preview_session import Session, boot_env, cookies
from services.build_usage import carrying
from services.blueprint.prompt_json import prompt_json

logger = logging.getLogger(__name__)

ROUNDS = 2
PASS_SCORE = 8
_BACKEND = Path(__file__).resolve().parents[2]
_SHOTS = _BACKEND / "scripts/page_shots.mjs"

#: The seeded administrator (`seed_backstop`): the one login every app has.
ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "admin1234"

REVIEW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["score", "verdict", "strengths", "issues"],
    "properties": {
        "score": {"type": "integer", "description": "1-10; 8 means ready to ship next to the products this application is held to."},
        "verdict": {"type": "string", "enum": ["pass", "revise"]},
        "strengths": {"type": "array", "items": {"type": "string"}},
        "issues": {
            "type": "array",
            "items": {"type": "object", "additionalProperties": False,
                      "required": ["severity", "where", "problem", "fix"],
                      "properties": {
                          "severity": {"type": "string", "enum": ["high", "medium", "low"]},
                          "where": {"type": "string"},
                          "problem": {"type": "string"},
                          "fix": {"type": "string"}}},
        },
    },
}


class ReviewUnavailable(RuntimeError):
    """Something the review needs outside Python is missing."""


def _playwright_modules() -> Path:
    """Where `playwright` resolves from — the verify image's own node_modules
    in this repository, the one Playwright install the platform keeps."""
    # In the platform's own image the package sits beside the Python one it
    # matches (see the Dockerfile), sharing its browser — forge-v3 had no
    # repository checkout to find `docker/forge-verify` in (2026-10-01).
    own = os.environ.get("FORGE_PLAYWRIGHT_MODULES", "").strip()
    if own and (Path(own) / "playwright").is_dir():
        return Path(own)
    modules = _BACKEND.parent / "docker/forge-verify/node_modules"
    if (modules / "playwright").is_dir():
        return modules
    raise ReviewUnavailable("Playwright is not installed (docker/forge-verify/node_modules)")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


#: The reviewer's own build directory. `next dev` compiles into `distDir`, and
#: two dev servers sharing one directory overwrite each other's modules — the
#: person's own server on this app then fails every page with
#: "__webpack_modules__[moduleId] is not a function" (2g13o6yz, 2026-09-19).
#: The generated `next.config.js` reads `NEXT_DIST_DIR`, as `verify_build` does.
REVIEW_DIST_DIR = ".next-review"


def _database_url(app_root: Path) -> str | None:
    """The app's DATABASE_URL, from `.env.local` or `.env`."""
    import re as _re
    for name in (".env.local", ".env"):
        try:
            text = (app_root / name).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        m = _re.search(r"^DATABASE_URL=(\S+)", text, _re.M)
        if m:
            return m.group(1).strip().strip('"')
    return None


def _database_port(app_root: Path) -> int | None:
    """The port the app's DATABASE_URL points at."""
    import re as _re
    m = _re.search(r"@[^:/]+:(\d+)/", _database_url(app_root) or "")
    return int(m.group(1)) if m else None


def _clone_database(app_root: Path) -> tuple[str, str, str] | None:
    """A copy of the app's database for the reviewer to click through.

    Pressing every control creates, updates and deletes rows. The person's own
    database is theirs; the review works on `<name>_review_<id>`, cloned from
    it in the app's own Postgres container and dropped afterwards. Returns
    (container, copy name, the copy's URL), or None when it cannot be made."""
    url = _database_url(app_root) or ""
    import re as _re
    m = _re.match(r"^(postgres(?:ql)?://[^/]+/)([A-Za-z0-9_]+)", url)
    if not m:
        return None
    base, name = m.group(1), m.group(2)
    # Its own name per review: two reviews of one app at once — Smith's
    # `verify_pages` beside the platform's verify pass — each dropped and
    # re-created `<name>_review` under the other (2026-09-25).
    copy = f"{name}_review_{uuid.uuid4().hex[:6]}"
    # By the port it publishes: `start.sh` names the compose project through an
    # environment variable `.env` does not keep, so `docker compose ps` run
    # later from the app finds nothing. The port is what the app itself uses.
    port = _database_port(app_root)
    container = _database_container(port)
    if not container:
        return None
    script = (f'dropdb -U postgres --if-exists {copy} && createdb -U postgres {copy} && '
              f'pg_dump -U postgres {name} | psql -U postgres -q {copy} > /dev/null')
    done = subprocess.run(["docker", "exec", container, "sh", "-c", script],
                          capture_output=True, text=True, timeout=300)
    if done.returncode != 0:
        logger.warning("[page_review] could not copy the database: %s", done.stderr[-300:])
        return None
    return container, copy, base + copy


# ── COPIES OF AN APP'S DATA LEFT BEHIND ─────────────────────────────────────────────────────────
# A review works on a copy (`<name>_review_<id>`) that it drops at the end. A server killed mid-run never got there: two
# copies were left by hand-stopped runs in one afternoon (2026-11-25), each a full database. Each copy is noted in a small
# file while it exists; a note whose owner is gone (or very old) is a leftover, and `reap_copies` drops it.

def _copies_dir() -> Path:
    from services import dev_servers
    return dev_servers.DIR / "copies"


def _pid_running(pid: int) -> bool:
    """Is this process still there? NOT `os.kill(pid, 0)`: on Windows any signal but Ctrl-C ends the process."""
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            out = subprocess.run(["tasklist", "/FI", f"PID eq {int(pid)}", "/NH"], capture_output=True, text=True,
                                 timeout=15).stdout
        except (OSError, subprocess.SubprocessError):
            return True                    # unknown is never a reason to drop someone's data
        return str(int(pid)) in out
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _note_copy(clone: tuple[str, str, str]) -> None:
    container, copy, _ = clone
    try:
        d = _copies_dir()
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{copy}.json").write_text(json.dumps({"copy": copy, "container": container, "pid": os.getpid(),
                                                    "ts": time.time()}), encoding="utf-8")
    except OSError:
        pass                                # no note, no cleanup later: never a failed review


def _forget_copy(copy: str) -> None:
    try:
        (_copies_dir() / f"{copy}.json").unlink(missing_ok=True)
    except OSError:
        pass


def _drop_database(container: str, copy: str) -> None:
    if not container:
        from services import app_databases
        app_databases.drop(copy)
    else:
        subprocess.run(["docker", "exec", container, "dropdb", "-U", "postgres", "--if-exists", copy],
                       capture_output=True, timeout=120)


def reap_copies(max_age_s: float = 4 * 3600) -> list[str]:
    """Drop the copies whose review is gone: the process that made it has died, or the note is older than any review
    runs (`max_age_s`: a process id can be reused, so an owner that looks alive after that long is taken as gone). Returns the names
    dropped. A copy whose owner is alive and within `max_age_s` is never touched."""
    d = _copies_dir()
    if not d.is_dir():
        return []
    dropped: list[str] = []
    for note in d.glob("*.json"):
        try:
            rec = json.loads(note.read_text(encoding="utf-8"))
            copy, container = str(rec["copy"]), str(rec.get("container") or "")
            gone = not _pid_running(int(rec.get("pid") or 0))
            old = time.time() - float(rec.get("ts") or 0) > max_age_s
        except (OSError, ValueError, KeyError):
            note.unlink(missing_ok=True)
            continue
        if not (gone or old):
            continue
        try:
            _drop_database(container, copy)
        except Exception as exc:  # noqa: BLE001 — try again at the next sweep
            logger.warning("[page_review] could not drop the leftover copy %s: %s", copy, exc)
            continue
        note.unlink(missing_ok=True)
        dropped.append(copy)
        logger.info("[page_review] dropped the leftover copy %s", copy)
    return dropped


def _database_container(port: int | None) -> str:
    """The Docker container publishing the app's database port, or "" — the
    app's own database, as opposed to anything else that happens to listen
    there."""
    if not port or not shutil.which("docker"):
        return ""
    try:
        ps = subprocess.run(["docker", "ps", "-q", "--filter", f"publish={port}"],
                            capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return ""
    return (ps.stdout.strip().splitlines() or [""])[0] if ps.stdout else ""


def _listening(port: int | None) -> bool:
    if not port:
        return False
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


#: How often a running copy's memory is looked at (`RunningApp._watch`).
WATCH_EVERY_S = 5.0


def _capped(env: dict) -> dict:
    """A server for trying the app runs with the trial heap (`TRIAL_HEAP_MB`):
    it opens every page in one sitting."""
    from services.dev_servers import TRIAL_HEAP_MB, capped_env
    return capped_env(env, heap_mb=TRIAL_HEAP_MB)


def app_env(root, **extra: str) -> dict[str, str]:
    """The app's own environment, never the platform's (`preview.app_env`)."""
    from preview import app_env as _app_env
    return _app_env(root, **extra)


class RunningApp:
    """The generated app, its database up and its dev server serving — beside
    whatever the person is already running, never over it."""

    def __init__(self, app_root: Path, *, log: Path | None = None, dist_dir: str = REVIEW_DIST_DIR,
                 extra_env: dict[str, str] | None = None, on_wait: Any = None):
        self.root = app_root
        #: `on_wait(slots, seconds)`: told while every place for a trial server is taken (see `TrialSlot`).
        self.on_wait = on_wait
        #: The most the dev server (and everything it started) held, in MB, and when this run began: written down at
        #: the end (`_record_run`), so how many runs a machine can take at once is read from runs, not guessed.
        self.peak_mb = 0
        self._began = time.monotonic()
        #: What this copy's environment holds beyond the platform's — a check's
        #: own signing secrets, so no real value is ever read on a bench.
        self.extra_env: dict[str, str] = dict(extra_env or {})
        # Each server builds into its own directory and deletes it after: two
        # sharing one (a review and a Smith trial on the same app) took each
        # other's build away mid-run and every page answered ENOENT.
        self.dist_dir = dist_dir
        # Where the dev server's output goes. The review ignores it; Smith's
        # trials read it, since a workflow that throws says why only there.
        self.log = log
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.proc: subprocess.Popen | None = None
        self.started_db = False
        self.clone: tuple[str, str, str] | None = None
        self._sink: Any = None
        #: Each start of the dev server, counted: a caller that saw the server
        #: fail at one count does not restart one a neighbour already restarted.
        self.generation = 0
        #: Why the server was started afresh, in order.
        self.restarts: list[str] = []
        self._restart_lock = threading.Lock()
        self._watching = threading.Event()

    def __enter__(self) -> "RunningApp":
        # ONE OF A FEW AT ONCE (`dev_servers.TrialSlot`): two trial servers
        # beside each other filled the host (forge-v3, 2026-10-09).
        from services import dev_servers
        self._slot = dev_servers.TrialSlot(on_wait=self.on_wait)
        try:
            self._slot.acquire()
        except dev_servers.SlotUnavailable as exc:
            self._slot = None
            raise ReviewUnavailable(str(exc)) from exc
        try:
            return self._enter()
        except BaseException:
            # `_enter` may already have let go of the slot while undoing itself: say the real failure, not "None has no release".
            slot, self._slot = getattr(self, "_slot", None), None
            if slot is not None:
                slot.release()
            raise

    def _enter(self) -> "RunningApp":
        from services import app_databases
        if app_databases.server():
            # NO DOCKER IN THE PLATFORM'S CONTAINER (forge-v3): the app's
            # database lives on the apps server, and the review clicks through
            # a copy of it made there (see `services.app_databases`).
            try:
                app_databases.ensure(self.root)
                copy, url = app_databases.clone(self.root)
            except Exception as exc:  # noqa: BLE001 — said, not crashed
                raise ReviewUnavailable(f"the app's database could not be prepared: {exc}") from exc
            self.clone = ("", copy, url)
            return self._serve()
        # A DATABASE THAT IS UP IS SOMEONE'S. `start.sh` finds its port taken,
        # moves the app to another one and rewrites `.env` under the running
        # server; stopping compose afterwards took the person's database down.
        # So a running database is used as it is and left running.
        # …BUT A PORT IN USE IS NOT THE APP'S DATABASE. A new app still names
        # the default 5432, and a Postgres installed on the machine answers
        # there: the review took it for the app's, started nothing, found no
        # container to copy and checked no page (wz7a99ir, 2026-10-04). Up
        # means a container serves the app's port; anything else is started,
        # and `start.sh` moves the app off a port that is taken.
        port = _database_port(self.root)
        if not (_listening(port) and _database_container(port)):
            if not shutil.which("docker"):
                raise ReviewUnavailable("Docker is not available for the app's database")
            # `start.sh` is the generated project's own file: it runs with the project's environment, never the platform's (PR #28).
            seeded = subprocess.run([bash(), "start.sh", "--seed-only"], cwd=self.root, env=app_env(self.root),
                                    capture_output=True, text=True, timeout=600)
            if seeded.returncode != 0:
                raise ReviewUnavailable(f"start.sh --seed-only failed: {seeded.stdout[-600:]}{seeded.stderr[-400:]}")
            self.started_db = True
        self.clone = _clone_database(self.root)
        if self.clone is None:
            raise ReviewUnavailable("could not make a copy of the app's database to click through")
        return self._serve()

    def _serve(self) -> "RunningApp":
        assert self.clone is not None
        _note_copy(self.clone)
        if self.log is not None:
            self.log.parent.mkdir(parents=True, exist_ok=True)
            self._sink = open(self.log, "ab")  # noqa: SIM115 — closed in __exit__
        self._start_server()
        self._watching.set()
        threading.Thread(target=self._watch, name=f"rss-watch-{self.port}", daemon=True).start()
        return self

    def _start_server(self) -> None:
        """Start `next dev` on this copy's port and wait until it answers."""
        assert self.clone is not None
        # A START AFTER THE FIRST WAITS FOR ROOM TOO. The first was let in by `TrialSlot.acquire`; a server started
        # again (grown too big, or ended by `services.memory_guard` because the machine was filling) would otherwise
        # start at once on a machine that is still full, and the guard and the restart would take turns.
        if self.generation > 0:
            from services import dev_servers
            try:
                dev_servers.wait_for_memory(dev_servers.TRIAL_FREE_MB, wait_s=dev_servers.SLOT_WAIT_S,
                                            what="a check server's restart")
            except dev_servers.SlotUnavailable as exc:
                raise ReviewUnavailable(str(exc)) from exc
        sink: Any = self._sink if self._sink is not None else subprocess.DEVNULL
        self.proc = subprocess.Popen(
            [tool("npx"), "next", "dev", "--port", str(self.port)], cwd=self.root,
            stdout=sink, stderr=subprocess.STDOUT if self._sink is not None else subprocess.DEVNULL,
            **group_kwargs(),
            env=_capped({**app_env(self.root), "BROWSER": "none",
                 # The preview secret, so a session minted for a role the
                 # administrator does not hold is a session this server accepts.
                 **boot_env(self.base),
                 # Also what the SDK's empty state answers to: only this server
                 # builds into `.next-review`.
                 "NEXT_DIST_DIR": self.dist_dir, "DATABASE_URL": self.clone[2],
                 # A COPY'S ERRORS ARE THE CHECK'S, NOT THE APP'S. With the
                 # app's own FORGE_URL a trial that crashed a workflow on
                 # purpose-made data reported it as the live app's runtime
                 # error, and self-heal spent a Smith turn on it (wzml1sa6,
                 # 2026-10-31). The check reads its own server log.
                 "FORGE_URL": "",
                 **self.extra_env}))
        self.generation += 1
        from services import dev_servers
        dev_servers.track(self.proc.pid, port=self.port, root=self.root, kind="review")
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if self.answers(timeout=30):
                return
            if getattr(self.proc, "poll", lambda: None)() is not None:
                break
            time.sleep(2)
        self.__exit__(None, None, None)
        raise ReviewUnavailable("the dev server did not start within 180s")

    def answers(self, timeout: float = 10) -> bool:
        """Whether the dev server is running and answering requests."""
        if self.proc is None or getattr(self.proc, "poll", lambda: None)() is not None:
            return False
        try:
            urllib.request.urlopen(f"{self.base}/api/auth/csrf", timeout=timeout)
            return True
        except Exception:  # noqa: BLE001 — not answering
            return False

    def rss_mb(self) -> int:
        """What the dev server holds in memory as the host counts it, in MB."""
        if self.proc is None or getattr(self.proc, "poll", lambda: None)() is not None:
            return 0
        from services.dev_servers import group_rss_mb
        return group_rss_mb(self.proc.pid)

    def restart(self, why: str, *, if_generation: int | None = None) -> bool:
        """Start the dev server afresh on the same port, the database copy kept.
        With `if_generation`, only if nobody has restarted it since then. Said
        in `restarts`; False when it was not restarted."""
        with self._restart_lock:
            if if_generation is not None and if_generation != self.generation:
                return False
            logger.warning("[page_review] starting the dev server on %s afresh: %s", self.port, why)
            self.restarts.append(why)
            self._stop_server()
            self._start_server()
            return True

    def _watch(self) -> None:
        """Past `TRIAL_RSS_CEILING_MB`, the server is started afresh at once:
        left alone, the kernel kills it, or a neighbour, when the host fills."""
        from services import dev_servers
        while self._watching.is_set():
            time.sleep(WATCH_EVERY_S)
            if not self._watching.is_set():
                continue
            self.peak_mb = max(getattr(self, "peak_mb", 0), self._rss_now())          # measured on every host, for the record only
            ceiling = dev_servers.TRIAL_RSS_CEILING_MB
            if ceiling <= 0:
                continue
            held = self.rss_mb()                                       # the limit keeps reading what it always read
            if held > ceiling:
                try:
                    self.restart(f"it held {held} MB, over the {ceiling} MB a check server may",
                                 if_generation=self.generation)
                except ReviewUnavailable as exc:
                    logger.warning("[page_review] the dev server did not come back: %s", exc)
                    return

    def __exit__(self, *exc: Any) -> None:
        try:
            self._stop()
        finally:
            slot = getattr(self, "_slot", None)
            if slot is not None:
                slot.release()
                self._slot = None

    def _stop(self) -> None:
        watching = getattr(self, "_watching", None)
        if watching is not None:
            watching.clear()
        # (No last memory reading here: the watcher reads it while the run lasts, and one more would be one more system call on stop.)
        self._stop_server()
        if self._sink is not None:
            self._sink.close()
            self._sink = None
        self._drop_copy()
        self._record_run()

    def _rss_now(self) -> int:
        try:
            if self.proc is None or getattr(self.proc, "poll", lambda: None)() is not None:
                return 0
            from services.dev_servers import tree_rss_mb
            return int(tree_rss_mb(self.proc.pid))
        except Exception:  # noqa: BLE001 - a reading that cannot be taken is not a reason to fail a stop
            return 0

    def _record_run(self) -> None:
        """One line per run: how long it was and the most memory its server held. Read it to set how many may run at once."""
        try:
            from services import dev_servers
            dev_servers.DIR.mkdir(parents=True, exist_ok=True)
            line = {"ts": time.time(), "app": self.root.parent.name, "seconds": round(time.monotonic() - self._began),
                    "peak_mb": int(getattr(self, "peak_mb", 0)), "places": dev_servers.MAX_TRIALS}
            with (dev_servers.DIR / "runs.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(line) + chr(10))
        except (OSError, AttributeError, TypeError):      # a record kept for reading later is never a reason to fail a stop
            pass

    def _stop_server(self) -> None:
        """End the dev server and everything it started; the database copy stays."""
        if self.proc is not None:
            from services import dev_servers
            dev_servers.forget(self.proc.pid)
            for force in (False, True):
                try:
                    kill_group(self.proc, force=force)
                    self.proc.wait(timeout=10)
                    break
                except Exception:  # noqa: BLE001
                    continue

    def _drop_copy(self) -> None:
        if self.clone is not None:
            container, copy, _ = self.clone
            try:
                _drop_database(container, copy)
                _forget_copy(copy)
            except Exception as exc:  # noqa: BLE001 — a leftover copy is not a failed review; the next sweep drops it
                logger.warning("[page_review] could not drop %s: %s", copy, exc)
        if self.started_db:
            subprocess.run(["docker", "compose", "stop"], cwd=self.root, capture_output=True, timeout=120)
        shutil.rmtree(self.root / self.dist_dir, ignore_errors=True)


def _query(app: RunningApp, sql: str) -> list[list[str]]:
    """Rows of `sql` against the database copy the app is reviewed on."""
    if app.clone is None:
        return []
    container, copy, url = app.clone
    from services import app_databases
    if not container:
        try:
            return app_databases.query(copy, sql)
        except Exception:  # noqa: BLE001 — as a failed psql: no rows
            return []
    # The copy's own port, over a held connection: a `docker exec psql` per
    # statement made each process trial 85 seconds (wzml1sa6, 2026-10-31).
    try:
        return app_databases.query_url(url, sql)
    except Exception:  # noqa: BLE001 — the port did not answer: psql in the container
        pass
    done = subprocess.run(["docker", "exec", container, "psql", "-U", "postgres", "-d", copy,
                           "-tA", "-F", "\t", "-c", sql], capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        return []
    return [line.split("\t") for line in done.stdout.splitlines() if line.strip()]


def login_of_role(app: RunningApp, doc: dict, role: str) -> tuple[str, str] | None:
    """`(id, name)` of a login in `role` on the database copy, the seeded
    administrator aside: a login IS a row of the account entity (`myAccount`
    reads it by the login's id), so opening a page as them shows the page as
    a person of that role sees it, with their data. Else any account row
    that is not the administrator's. Else None."""
    from services.blueprint.account_model import account_entity
    from services.blueprint.projection import to_snake
    from services.seed_backstop import _ADMIN_UUID

    cols = {r[0] for r in _query(app, "select column_name from information_schema.columns "
                                     "where table_name = 'users'")}
    by = [c for c in ("role", "account_type") if c in cols]
    name = next((c for c in ("name", "email") if c in cols), "id")
    safe = role.replace("'", "''")
    if by:
        where = " or ".join(f"{c} = '{safe}'" for c in by)
        rows = _query(app, f"select id, {name} from users where ({where}) and id <> '{_ADMIN_UUID}' "
                           "order by created_at limit 1" if "created_at" in cols else
                      f"select id, {name} from users where ({where}) and id <> '{_ADMIN_UUID}' limit 1")
        if rows and rows[0][0]:
            return rows[0][0], rows[0][1] if len(rows[0]) > 1 else role
    ent = account_entity(doc)
    if ent:
        table = str(ent.get("table") or to_snake(str(ent.get("name") or "")))
        rows = _query(app, f"select id from {table} where id <> '{_ADMIN_UUID}' limit 1")
        if rows and rows[0][0]:
            return rows[0][0], f"{role} (preview)"
    return None


def who_opens(app: RunningApp, doc: dict, page: dict) -> dict[str, Any]:
    """Who the browser is signed in as for `page`: `{"as": name}` and, for a
    page the administrator's role does not open, the `cookies` of a session
    minted for the page's first role (one per name the app might read)."""
    from services.blueprint.account_model import admin_role

    roles = {str(r.get("id")): str(r.get("name") or r.get("id")) for r in doc.get("roles") or []
             if isinstance(r, dict)}
    admin = admin_role(doc)
    users = [str(u) for u in page.get("users") or []]
    if not users or any(roles.get(u) == admin for u in users):
        return {"as": admin or "the administrator"}
    role = roles.get(users[0], users[0])
    found = login_of_role(app, doc, role)
    who = Session(sub=found[0], name=found[1], email=f"{found[1].lower().replace(' ', '.')}@example.com",
                  role=role) if found else \
        Session(sub=f"preview-{users[0].lower()}", name=f"{role} (preview)",
                email=f"{role.lower().replace(' ', '.')}@example.com", role=role)
    return {"as": f"{who.name} ({role})", "cookies": cookies(who, base_url=app.base)}


def shoot(app: RunningApp, doc: dict, page_ids: list[str], out_dir: Path, *, frames_dir: Path | None = None) -> list[dict]:
    """Screenshot the pages, each signed in as someone it is for."""
    ents = {str(e.get("id")): e for e in (doc.get("data") or {}).get("entities") or []}
    pages = []
    for p in doc.get("pages") or []:
        if str(p.get("id")) in page_ids:
            ent = ents.get(str((p.get("data") or {}).get("primaryEntity") or ""))
            pages.append({"id": p.get("id"), "route": p.get("route"),
                          "entity": (ent or {}).get("name"), **who_opens(app, doc, p)})
    return run_shots(app, pages, out_dir, frames_dir=frames_dir)


_IS_WINDOWS = os.name == "nt"


def _link_node_modules(modules: Path, link: Path) -> None:
    """Let the screenshot script find the tool's packages. A symlink needs a privilege a Windows user does not have
    (WinError 1314: Smith could not open a page, 2026-10-22), so there it is a junction, made the way the Expo build makes
    its own; everywhere else it is the symlink it always was."""
    if not _IS_WINDOWS:
        link.symlink_to(modules)
        return
    from services import native_build
    if not native_build._link_packages(modules, link):
        raise ReviewUnavailable("the screenshot tool's packages could not be linked in")


def admin_emails(app_root: Path) -> list[str]:
    """The addresses the test administrator may have: the one a journey changed it to (the journeys run first, on the same
    copy, and an account form changed it), then the original. The page checks tried only the original and could not sign in."""
    out = [ADMIN_EMAIL]
    if app_root is None:
        return out
    try:
        note = json.loads((Path(app_root) / "journeys" / ".test-credentials.json").read_text(encoding="utf-8"))
        changed = note.get(ADMIN_EMAIL)
        if changed:
            out.insert(0, str(changed))
    except (OSError, ValueError, TypeError):
        pass
    return out


def run_shots(app: RunningApp, pages: list[dict], out_dir: Path, *, probe: bool = True,
              states: bool = True, look: bool = False, frames_dir: Path | None = None) -> list[dict]:
    """`page_shots.mjs` over `pages` (`{id, route, entity?, as?, cookies?,
    anonymous?}`): one result per page, or ReviewUnavailable. `look` adds
    what the browser measured (`look` on each result): pressable things
    without the hand, drawn controls nothing handles, panels cut off."""
    modules = _playwright_modules()
    cfg = out_dir / "shots.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"baseUrl": app.base, "email": ADMIN_EMAIL, "emails": admin_emails(app_root=getattr(app, "root", None)),
                               "password": ADMIN_PASSWORD, "outDir": str(out_dir), "pages": pages,
                               "probe": probe, "states": states, "look": look,
                               "framesDir": str(frames_dir) if frames_dir else None}))
    work = out_dir / "run"
    work.mkdir(exist_ok=True)
    link = work / "node_modules"
    if not link.exists():
        _link_node_modules(modules, link)
    script = work / "page_shots.mjs"
    shutil.copyfile(_SHOTS, script)
    env = app_env(work)  # the browser loads the app's pages, so none of the platform's settings
    if os.environ.get("JOURNEY_HEADED") == "1":
        env["JOURNEY_HEADED"] = "1"   # a person watching: show the window
    # WHERE THE BROWSERS ARE: an explicit PLAYWRIGHT_BROWSERS_PATH wins; on a Mac the cache is
    # ~/Library/Caches/ms-playwright; anywhere else Playwright knows its own default (Windows keeps them
    # under %LOCALAPPDATA%\ms-playwright). Forcing the Mac path everywhere sent a Windows run looking for
    # browsers in a folder that does not exist, and every page failed with Playwright's "run npx playwright
    # install" banner (ToolShare, 2026-10-09).
    mac_cache = Path.home() / "Library/Caches/ms-playwright"
    if mac_cache.is_dir():
        env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(mac_cache))
    # node writes UTF-8; read it as that (Windows would otherwise decode with the ANSI code page, and a
    # page with a non-ASCII character killed the reader thread, leaving stdout/stderr None).
    from services import check_browsers
    limit = 180 + 240 * len(pages)
    try:
        proc = check_browsers.run(["node", str(script), str(cfg)], cwd=work, timeout=limit, env=env,
                                  text=True, encoding="utf-8", errors="replace")
    except check_browsers.BrowserUnavailable as exc:
        raise ReviewUnavailable(str(exc)) from exc
    except subprocess.TimeoutExpired as exc:
        raise ReviewUnavailable(f"the browser had not finished {len(pages)} pages after {limit}s") from exc
    out, err = proc.stdout or "", proc.stderr or ""
    line = next((l for l in reversed(out.splitlines()) if l.startswith("[") or l.startswith("{")), "")
    result = json.loads(line) if line else {"error": err[-400:]}
    if isinstance(result, dict):
        raise ReviewUnavailable(f"screenshots failed: {result.get('error')}")
    return result


#: What a control did that means it does not work.
BROKEN_OUTCOMES = {"nothing": "does nothing when pressed", "error": "errors",
                   "broken-link": "leads to a page that is not there",
                   "workflow-failed": "runs a workflow that fails"}


def forbidden(shot: dict) -> str:
    """Why the page could not be looked at, when the app refused the person
    it was opened as — the rendered 403 counts, not only the status, since a
    streamed response sends the forbidden page as HTTP 200. Empty otherwise.
    This is not a finding on the page's code: no rewrite mends it."""
    if shot.get("status") == 403 or str(shot.get("state")) == "403":
        return (f"the page cannot be opened as {shot.get('as') or 'the person it is for'}: the app "
                f"answers 403 (forbidden), so its access guard does not admit the role the "
                f"page is for")
    return ""


def hard_findings(shot: dict) -> list[str]:
    """What the browser proved is broken — no judgement involved, so these
    fail the page whatever it scores: an error while it loads, empty or not,
    a record page that crashes on a record that does not exist, and a control
    that does nothing or fails when pressed."""
    out = [f"the page errors as it loads: {e}" for e in shot.get("errors") or []]
    if shot.get("status") and int(shot["status"]) >= 500:
        out.append(f"the page answers HTTP {shot['status']}")
    empty = (shot.get("states") or {}).get("empty")
    if empty:
        if empty.get("status") and int(empty["status"]) >= 500:
            out.append(f"with no data the page answers HTTP {empty['status']}")
        out += [f"with no data the page errors: {e}" for e in empty.get("errors") or []]
    missing = (shot.get("states") or {}).get("missing")
    if missing:
        # The rendered 404 counts, not only the status: a streamed response
        # (the app has a `loading.tsx`) sends the not-found page as HTTP 200.
        if missing.get("status") != 404 and str(missing.get("state")) != "404":
            out.append(f"for a record that does not exist the page renders as if it did "
                       f"(HTTP {missing.get('status')}) — load must return null so it is a 404")
        out += [f"for a record that does not exist the page errors: {e}" for e in missing.get("errors") or []]
    for c in shot.get("controls") or []:
        if c.get("outcome") in BROKEN_OUTCOMES:
            out.append(f"the {c.get('kind')} \"{c.get('label')}\" {BROKEN_OUTCOMES[c['outcome']]}"
                       f" ({c.get('detail')})")
    return out


def reviewer_system(doc: dict) -> str:
    """Who the reviewer is and what it holds a page to — shared with
    `page_look`, which asks the same reviewer as a page is written."""
    from services.blueprint.ui_engineer import DESIGN_PRINCIPLES, _look, _rhythm, bar

    comp = doc.get("composition") or {}
    return ("You review screens of an application before they ship. You are a senior "
              f"product designer with the bar of {bar(doc)}: exacting about "
              "hierarchy, spacing, alignment, density, typography, colour used for meaning, and "
              "whether the page does its job for the people who use it. The data is seeded demo "
              "data — judge the design and the behaviour it implies, not how many rows exist. "
              "The widgets in the page's contract (its KPI tiles and charts) are required by "
              "the application's analytics: judge how each is placed, sized and titled, never "
              "whether it belongs on the page — even where a convention seems to reserve "
              "charts to the dashboard. A page that could belong to any application — generic "
              "cards, a stock header, nothing of this product's character — is a design "
              "problem, scored as one. "
              "The design carries real depth, a type scale and motion of its own now — judge that the "
              "page USES them: surfaces that layer with intent (a resting card, a raised one, a lifted "
              "dialog), a true step from title to body (not headings barely larger than the text), and "
              "whitespace that lets the page breathe rather than cramming to the edges. A page that sits "
              "flat on one plane, with a weak type hierarchy or no breathing room, is a design problem "
              "even when its colours are right. Motion is sparing and purposeful; a page that animates "
              "everything, or a restrained app that animates at all, is wrong the other way. "
              "The app's frame (the sidebar or the public top bar, with the menu and the app's "
              "name) is the platform's and is the same on every page — judge the content. A page "
              "that draws its own sidebar, top navigation or app header is a high-severity issue: "
              "remove it. The sign-in and sign-up forms, workflow forms and buttons, charts and "
              "metric tiles are the platform's components: judge where the page puts them and what "
              "it says around them, never their internals (a field's required mark, which fields a "
              "form asks) — the page's author cannot change those. EXCEPT HOW THE SIGN-IN AND "
              "SIGN-UP FORMS LOOK, which is the author's (`look`): stock 40px inputs and a flat "
              "default button on the first screen anyone sees is a design problem, scored as one. "
              "A picture box that shows only its alt text, or an empty image frame where a photo "
              "should be, is a high-severity issue: seeded records carry no pictures, and the page "
              "must show them with the platform's <Picture> (a designed stand-in when the field is "
              "empty), never a bare <img>. "
              "THEN READ IT AS SOMEONE ARRIVING ON IT COLD. A person does not study a screen, "
              "they scan it and take the first thing that looks close enough. So three questions "
              "must answer themselves at a glance, with no reasoning: WHAT IS THIS — the page "
              "names itself and its purpose is evident from what is biggest. WHERE AM I — it is "
              "visibly a page of THIS product and of this part of it. WHAT CAN I DO — the actions "
              "are where a person would look, and each says plainly what it does ('Record "
              "decision', not 'Submit'). A page that is only obvious once explained is a "
              "high-severity issue. "
              "JUDGE THE GROUPING, WHICH IS WHAT SPACE IS FOR. Does the gap INSIDE each "
              "group read as smaller than the gap around it — or do a label and its field "
              "float as far apart as two unrelated blocks? Is anything grouped twice over (a "
              "bordered card inside a tinted panel under a divider)? Do two things that behave "
              "differently look identical, or two that do the same job look unalike across the "
              "page? How many left edges does the eye have to follow — one or two is a design, "
              "five is a page that was assembled. Is ONE element clearly the largest, and is it "
              "the one the page is for? Is any line of prose running much past 75 characters? "
              "These are the faults that make a correct page read as unfinished, and they are "
              "invisible in the markup — only the screenshot shows them. "
              "JUDGE THE COLOUR AGAINST WHAT IT WAS CHOSEN TO SAY. The look below names the "
              "harmony and the feeling the palette was picked for: does this screen keep it, or "
              "has a hue from outside it crept in? Is it roughly 60/30/10 — the ground and "
              "surfaces carrying it, the primary structuring, the accent on the one thing to do "
              "now — or is it mostly primary, or accented on every row? Is a status told by "
              "colour ALONE, with no word or icon beside it? Does a large area shout at full "
              "saturation where a tint would do, or does one panel run the wrong temperature "
              "for the rest? A palette spent like that reads as a different product, however "
              "right each colour is on its own. "
              "A FIGURE SHOWN TWICE IS A FAULT, not emphasis: the same number in a band, a card "
              "and a strip reads as three numbers and sends the reader looking for the difference. "
              "The contract's `sameFacts` names the facts that are one fact; drawn once, a widget "
              "among them is placed, not missing. Score a repeated figure as high severity. "
              "AND SAY WHAT SHOULD GO. Anything that earns nothing on this page costs something: "
              "a second explanation of what the title already said, a restated heading, a column "
              "repeating its neighbour, a control nobody on this page would press, a paragraph "
              "where a line would do. Name those as issues to REMOVE, not to improve — the page "
              "is allowed to take them out and most crowded pages get better by subtraction, not "
              "addition. What it may never lose is what it exists to do. "
              "CONVENTION FOR BEHAVIOUR, CHARACTER FOR SURFACE: where things sit and how they "
              "act should surprise nobody, while the type, colour, depth and rhythm should "
              "belong to this product alone. Score an invented interaction that a known one "
              "would serve better as a problem — and score a surface indistinguishable from "
              "every other application as one too. "
              "Be specific: every issue names where on the page it is and exactly what to change, "
              "in terms a front-end engineer can act on without seeing the screenshot.\n\n"
              f"The app's direction:\n{comp.get('vision') or '(none stated)'}\n"
              + "\n".join(f"- {c.get('topic')}: {c.get('rule')}" for c in comp.get("conventions") or [])
              # THE REVIEWER KNOWS THE LOOK THE WRITER WAS GIVEN. Without it
              # the accent on the one primary action was refused as
              # "decorative colour against a calm palette" — the rule the
              # writer had followed (first page_look trial, 2026-09-24).
              + f"\n\nThe app's page rhythm, decided once for it:\n{_rhythm(doc)}"
              f"\n\nIts look — what each colour class means here (the accent on the one "
              f"primary action is the design's rule, not decoration):\n{_look(doc)}"
              + f"\n\nThe standard pages are held to:\n{DESIGN_PRINCIPLES}\n\n"
              f"Score 1-10. {PASS_SCORE} or more with no high-severity issue passes.")


def critique(doc: dict, page: dict, shot: dict, client: Any) -> tuple[dict, Any]:
    """The reviewer's verdict on one screenshot."""
    from services.blueprint.ui_engineer import _page_brief

    system = reviewer_system(doc)
    hard = hard_findings(shot)
    broken = "\n".join(f"- {h}" for h in hard) or "(none)"
    pressed = "\n".join(f"- {c.get('kind')} \"{c.get('label')}\": {c.get('outcome')} — {c.get('detail')}"
                        for c in shot.get("controls") or []) or "(no controls)"
    user = ("The page's contract:\n```json\n" + prompt_json(_page_brief(doc, page), indent=1)
            + f"\n```\nIt was opened at {shot.get('url')} (HTTP {shot.get('status')}).\n\n"
            f"What the browser proved broken:\n{broken}\n\n"
            f"Every control was pressed; what each did:\n{pressed}\n\n"
            "The first screenshot is the page with its data; the second, when attached, is the "
            "same page with no data at all — its empty state. Review both.")
    images = [shot["file"]]
    empty = ((shot.get("states") or {}).get("empty") or {}).get("file")
    if empty and Path(empty).exists():
        images.append(empty)
    t0 = time.monotonic()
    reply = client(system=system, user=user, schema=REVIEW_SCHEMA, images=images)
    body = json.loads(getattr(reply, "text", reply))
    body["broken"] = hard
    if hard or any(i.get("severity") == "high" for i in body.get("issues") or []) \
            or int(body.get("score") or 0) < PASS_SCORE:
        body["verdict"] = "revise"
    return body, (getattr(reply, "usage", None), time.monotonic() - t0)


def unrated(shot: dict, exc: BaseException) -> dict:
    """The verdict for a page the reviewer could not judge: no score, no opinion on
    how it looks, and every finding the browser itself proved. Never `pass` — a
    page nobody judged has not passed — and never a rewrite target."""
    reason = str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__
    return {"score": None, "verdict": "unrated", "strengths": [], "issues": [],
            "broken": hard_findings(shot), "unrated": f"{type(exc).__name__}: {reason}"}


def review_brief(review: dict, shot: dict) -> str:
    lines = [f"A reviewer looked at this page as it renders and scored it {review.get('score')}/10. "
             "Keep what works and fix every issue:"]
    for s in review.get("strengths") or []:
        lines.append(f"  + {s}")
    broken = review.get("broken") or hard_findings(shot)
    if broken:
        lines.append("BROKEN — proved in the browser, fix every one first:")
        lines += [f"  ! {b}" for b in broken]
    for i in review.get("issues") or []:
        lines.append(f"  - [{i.get('severity')}] {i.get('where')}: {i.get('problem')} → {i.get('fix')}")
    return "\n".join(lines)


def unbuilt_pages(doc: dict) -> list[dict]:
    """Live pages with no code: their page step failed, so there is nothing
    to open — a review must say so, never skip them in silence (F&B's
    "Incoming Orders page is not done" was answered "no coded pages")."""
    coded = {str(r.get("page")) for r in doc.get("pageCode") or [] if r.get("status") != "DEPRECATED"}
    if not coded:
        return []
    return [p for p in doc.get("pages") or [] if isinstance(p, dict)
            and str(p.get("status") or "").upper() != "DEPRECATED" and str(p.get("id")) not in coded]


def review_app(svc: Any, app_root: str | Path, client: Any, *, usage: Any = None,
               rounds: int = ROUNDS, workers: int = 6, only: set[str] | None = None,
               emit: Any = None, asked: str = "") -> dict[str, Any]:
    """Look at every coded page and have the failing ones rewritten.

    Returns what happened per page: its scores by round, whether it passed,
    and whether it was rewritten. Writes nothing but `pageCode` (through the
    same contract as any authored page) and the files that project from it."""
    from services.blueprint.agent_contract import AgentResult, ArtifactProposal, apply_agent_result
    from services.blueprint.app_sdk import project_code_pages
    from services.blueprint.ui_engineer import CompileError, compose_page

    root = Path(app_root)
    project = str((svc.doc.get("application") or {}).get("id", ""))

    def record(node: str, agent: str, spent: Any) -> None:
        u, elapsed = spent if isinstance(spent, tuple) else (spent, 0.0)
        if usage is not None and u is not None:
            usage.record(node=node, agent=agent, usage=u, elapsed_s=elapsed, project=project)

    with svc.lock:
        pending = [str(r.get("page")) for r in svc.doc.get("pageCode") or []
                   if r.get("status") != "DEPRECATED" and (only is None or str(r.get("page")) in only)]
        routes = {str(p.get("id")): str(p.get("route") or p.get("id")) for p in svc.doc.get("pages") or []}

    def say(phase: str, **payload: Any) -> None:
        if emit is not None:
            try:
                emit("review", {"phase": phase, **payload})
            except Exception:  # noqa: BLE001 — narration never fails a review
                pass
    report: dict[str, Any] = {pid: {"scores": [], "rewritten": False} for pid in pending}
    if not pending:
        return {"pages": report, "skipped": "no coded pages"}

    out_root = Path(svc.output_dir) / ".forge" / "review"
    # THE BEST VERSION WINS. A rewrite is not always better — the edit page of
    # 2g13o6yz went 7 -> 6 and the worse one stayed (2026-09-19). Each judged
    # version is ranked (nothing proven broken first, then the score) and the
    # best one is what the page keeps.
    best: dict[str, tuple[tuple[int, int], dict, dict]] = {}
    latest: dict[str, tuple[int, int]] = {}
    with RunningApp(root) as app:
        for round_ in range(1, rounds + 1):
            say("shots", round=round_, pages=[routes.get(p, p) for p in pending])
            with svc.lock:
                doc = json.loads(json.dumps(svc.doc))
            shots = {s["id"]: s for s in shoot(app, doc, pending, out_root / f"round-{round_}")
                     if not s.get("skipped")}
            pages = {str(p.get("id")): p for p in doc.get("pages") or []}

            def judge(pid: str) -> tuple[str, dict | None]:
                if pid not in shots:
                    return pid, None
                refused = forbidden(shots[pid])
                if refused:
                    return pid, {"score": 0, "verdict": "revise", "strengths": [], "issues": [],
                                 "broken": [refused], "forbidden": True}
                try:
                    body, spent = critique(doc, pages[pid], shots[pid], client)
                except Exception as exc:  # noqa: BLE001 — no reviewer is not no findings
                    # THE BROWSER'S FINDINGS DO NOT NEED THE MODEL. A page that
                    # errors on load, answers 5xx, or has a control that does
                    # nothing is proven by Playwright alone. With no key (or the
                    # provider down) the whole review used to die here, the chat said
                    # "I couldn't finish checking the pages", and everything the
                    # browser had just proven was thrown away with it.
                    return pid, unrated(shots[pid], exc)
                record("page_review", "page_reviewer", spent)
                return pid, body

            say("analysis", round=round_)
            with cf.ThreadPoolExecutor(workers) as pool:
                verdicts = dict(pool.map(carrying(judge), pending))
            failing = []
            for pid, v in verdicts.items():
                if v is None:
                    report[pid]["skipped"] = "no screenshot"
                    continue
                report[pid]["scores"].append(v.get("score"))
                report[pid]["review"] = v
                report[pid]["passed"] = v.get("verdict") == "pass"
                if v.get("forbidden"):
                    continue                    # reported, not rewritten: the page was never seen
                if v.get("unrated"):
                    # Seen by the browser, never judged: its findings stand, and
                    # a rewrite needs the same model that just failed to answer.
                    report[pid]["passed"] = False if v.get("broken") else None
                    continue
                rank = (0 if v.get("broken") else 1, int(v.get("score") or 0))
                latest[pid] = rank
                row = next((r for r in doc.get("pageCode") or [] if str(r.get("page")) == pid), None)
                if row is not None and (pid not in best or rank > best[pid][0]):
                    best[pid] = (rank, dict(row), v)
                if v.get("verdict") != "pass":
                    failing.append(pid)
            logger.info("[page_review] round %d: %d of %d pages need work", round_, len(failing), len(pending))
            if not failing or round_ == rounds:
                break

            def rewrite(pid: str) -> tuple[str, dict | None]:
                current = next((r for r in doc.get("pageCode") or [] if str(r.get("page")) == pid), None)
                try:
                    # The ask the review runs for, when there is one: a rewrite
                    # made only from the review's notes left it out.
                    brief = review_brief(verdicts[pid], shots[pid]) + (f"\n\n{asked}" if asked else "")
                    body, spent = compose_page(doc, pages[pid], root, client, brief=brief,
                                               current=current)
                except CompileError as exc:
                    logger.warning("[page_review] %s rewrite did not compile: %s", pid, exc)
                    return pid, None
                for s in spent:
                    record("page_code", "ui_engineer", s)
                return pid, body

            say("fixing", round=round_, pages=[routes.get(p, p) for p in failing])
            with cf.ThreadPoolExecutor(workers) as pool:
                rewrites = [r for r in pool.map(carrying(rewrite), failing) if r[1] is not None]
            for pid, body in rewrites:
                result = AgentResult(task_id=f"TASK-page_review-{pid}-{round_}", agent="ui_engineer",
                                     confidence=0.9,
                                     proposals=[ArtifactProposal(section="pageCode", natural_key=pid, body=body)])
                with svc.lock:
                    apply_agent_result(svc, result, commit=True)
                report[pid]["rewritten"] = True
            with svc.lock:
                project_code_pages(svc.doc, root)
            time.sleep(4)                       # the dev server recompiles what changed
            pending = [pid for pid, _ in rewrites]
            if not pending:
                break
        # A page whose last version ranks below its best gets the best back.
        restored = []
        for pid, (rank, row, verdict) in best.items():
            if latest.get(pid, rank) < rank:
                keep = {k: row[k] for k in ("page", "rationale", "load", "view", "requirements") if k in row}
                with svc.lock:
                    apply_agent_result(svc, AgentResult(
                        task_id=f"TASK-page_review-{pid}-best", agent="ui_engineer", confidence=0.9,
                        proposals=[ArtifactProposal(section="pageCode", natural_key=pid, body=keep)]),
                        commit=True)
                report[pid]["passed"] = verdict.get("verdict") == "pass"
                report[pid]["review"] = verdict
                restored.append(pid)
        if restored:
            with svc.lock:
                project_code_pages(svc.doc, root)
            logger.info("[page_review] kept the better earlier version of %s", ", ".join(restored))
    return {"pages": report}


__all__ = ["review_app", "critique", "shoot", "RunningApp", "ReviewUnavailable", "REVIEW_SCHEMA"]
