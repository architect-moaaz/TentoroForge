"""Verify & fix with the browser on the PERSON's computer, the app on ours.

The heavy half of a run is the app copy (its dev server and its database copy); the
light half is Chrome clicking through it. This moves only Chrome. The app copy and its
data stay here, and the person's machine reaches them through three narrow doors, all
guarded by one unguessable token that dies with the run:

* **bundle**  — the journey files to run (`journeys.json`, the driver, the config);
* **proxy**   — plain HTTP forwarded to the app copy. The runner on the person's machine
  listens on a port of its own and swaps the copy's address (`http://127.0.0.1:<port>`) for
  its own in what it sends up and what comes back, so every absolute address the app builds
  for itself (`/api/auth/...` redirects, callback urls) still leads back to the proxy;
* **query**   — a read-only `SELECT` against the copy, asked as a login made for this run alone, because the journeys count rows
  ("Create Board changed boards by +1") and no database address may leave the server;
* **results** — what Playwright found, posted back to be turned into the report.

Nothing here can write to the copy or reach anything but the copy.

WHERE A RUN LIVES. The platform runs `uvicorn --workers 2`, and the person's computer asks for its files, sends its queries and returns its
results in separate requests, each of which may land on either worker. Only the worker that started the run holds the app copy (its
processes) and a thread; everything the other worker needs lives in a folder named by the token (`forge_remote/<token>/`): `state.json`
(written by the owner only: status, port, the copy's address), `files/` (the journey files), `claimed` (made with O_EXCL: one runner per
run), `results.json`, `expired.json` and `finished`. A request on any worker finds the run from the token alone (`get`), and a waiting
thread sees what another worker did by looking again (`wait_for`).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

logger = logging.getLogger(__name__)

#: How long a run may hold an app copy open without the runner finishing.
RUN_TTL_S = 30 * 60
#: How long the runner has to ask for the bundle after the copy is up.
READY_TTL_S = 10 * 60

#: A request header the proxy must not carry over: set by the connection itself.
_HOP_BY_HOP = frozenset({
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
    "transfer-encoding", "upgrade", "content-length", "content-encoding", "accept-encoding",
})

_runs: dict[str, "RemoteRun"] = {}
_lock = threading.Lock()


#: A token as `secrets.token_urlsafe` makes it. Checked before a token is made into a path: it comes from the address bar.
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def _root() -> Path:
    return Path(tempfile.gettempdir()) / "forge_remote"


def _dir(token: str) -> Path:
    if not _TOKEN.match(token or ""):
        raise RemoteRunError("unknown or expired run")
    return _root() / token


def _write_json(path: Path, data: Any) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)                       # the copy's address is in here
    except OSError:
        pass
    os.replace(tmp, path)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class RemoteRunError(Exception):
    """The run cannot do what was asked (unknown token, refused query, ...)."""


@dataclass
class RemoteRun:
    token: str
    output_dir: Path
    app_root: Path
    status: str = "starting"          # starting → ready → running → done | failed | expired
    error: str | None = None
    created: float = field(default_factory=time.time)
    app: Any = None                   # the RunningApp, once up
    files: dict[str, bytes] = field(default_factory=dict)
    port: int = 0
    results: dict[str, Any] | None = None
    ready: threading.Event = field(default_factory=threading.Event)
    #: Set when the runner on the person's computer has asked for its files.
    claimed: threading.Event = field(default_factory=threading.Event)
    finished: threading.Event = field(default_factory=threading.Event)
    #: Kept on disk too, so any worker finds it (a run `start` made). A bare object, as a test makes one, lives in memory only.
    persist: bool = False

    def expired(self) -> bool:
        return time.time() - self.created > RUN_TTL_S


# ── starting and finding a run ──────────────────────────────────────────────

def start(output_dir: str | Path, app_root: str | Path) -> RemoteRun:
    """Bring the app copy up in the background and return at once; the run says when it is `ready`."""
    run = RemoteRun(token=secrets.token_urlsafe(24), output_dir=Path(output_dir), app_root=Path(app_root), persist=True)
    with _lock:
        _sweep()
        folder = _dir(run.token)
        folder.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(folder, 0o700)
        except OSError:
            pass
        _write_json(folder / "state.json", {"status": "starting", "created": run.created,
                                            "output_dir": str(run.output_dir), "app_root": str(run.app_root)})
        _runs[run.token] = run
    threading.Thread(target=_hold, args=(run,), name=f"remote-verify-{run.token[:6]}", daemon=True).start()
    return run


def abandon(run: RemoteRun, why: str) -> None:
    """Let the app copy go: nobody came for it, or the person cancelled."""
    if run.status in ("starting", "ready", "running"):
        run.status, run.error = "expired", why
    if run.persist:
        folder = _dir(run.token)
        _write_json(folder / "expired.json", {"why": why})
        (folder / "finished").touch()
    run.finished.set()


def wait_for(run: RemoteRun, what: str, timeout: float) -> bool:
    """Block until `what` ("ready", "claimed" or "finished") has happened to the run, whichever worker made it happen. For a run kept
    on disk the disk is looked at again and again: an Event only knows what THIS process did."""
    event = {"ready": run.ready, "claimed": run.claimed, "finished": run.finished}[what]
    deadline = time.monotonic() + timeout
    while True:
        if event.is_set():
            return True
        if run.persist:
            _refresh(run)
            if event.is_set():
                return True
        left = deadline - time.monotonic()
        if left <= 0:
            return False
        event.wait(min(0.5, left))


def wait_until_claimed(run: RemoteRun, timeout: float | None = None) -> bool:
    """Block until the runner has asked for its files; False if nobody did in time (the copy is let go)."""
    if wait_for(run, "claimed", READY_TTL_S if timeout is None else timeout):
        return True
    abandon(run, "nobody connected a runner in time")
    return False


def get(token: str) -> RemoteRun:
    with _lock:
        run = _runs.get(token)
    if run is None:
        run = _load(token)                    # another worker's run: found from the disk
    elif run.persist:
        _refresh(run)                         # what another worker did to it
    if run is None or (run.expired() and run.status not in ("done", "failed")):
        raise RemoteRunError("unknown or expired run")
    return run


def _load(token: str) -> RemoteRun | None:
    try:
        folder = _dir(token)
    except RemoteRunError:
        return None
    state = _read_json(folder / "state.json")
    if not isinstance(state, dict):
        return None
    run = RemoteRun(token=token, output_dir=Path(state.get("output_dir") or "."), app_root=Path(state.get("app_root") or "."),
                    created=float(state.get("created") or 0.0), persist=True)
    _refresh(run)
    return run


def _refresh(run: RemoteRun) -> None:
    """Bring a run up to date with what has been written to its folder, by this worker or by another."""
    if not run.persist:
        return
    folder = _dir(run.token)
    state = _read_json(folder / "state.json")
    if not isinstance(state, dict):
        return
    base = str(state.get("status") or "starting")
    run.error = state.get("error") or run.error
    run.port = int(state.get("port") or run.port or 0)
    if run.app is None and state.get("base"):
        clone = state.get("clone")
        run.app = SimpleNamespace(base=state["base"], clone=tuple(clone) if clone else None)
    results = _read_json(folder / "results.json")
    expired = _read_json(folder / "expired.json")
    if results is not None:
        run.results, run.status = results, "done"
        run.ready.set()
        run.finished.set()
    else:
        if base in ("ready", "running") and (folder / "claimed").exists():
            base = "running"
        if expired is not None and base in ("starting", "ready", "running"):
            base, run.error = "expired", str(expired.get("why") or run.error or "")
        run.status = base
        if base != "starting":
            run.ready.set()
    if (folder / "claimed").exists():
        run.claimed.set()
    if (folder / "finished").exists():
        run.finished.set()


def _sweep() -> None:
    """Forget runs long over, so tokens and folders do not pile up."""
    for token, run in list(_runs.items()):
        if time.time() - run.created > RUN_TTL_S * 2:
            run.finished.set()
            _runs.pop(token, None)
    try:
        folders = [p for p in _root().iterdir() if p.is_dir() and _TOKEN.match(p.name)]
    except OSError:
        return
    for folder in folders:
        try:
            if time.time() - folder.stat().st_mtime > RUN_TTL_S * 2:
                shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            pass


def _hold(run: RemoteRun) -> None:
    """Own the app copy for the life of the run: up, wait for the runner, tear down."""
    from services.blueprint.page_review import RunningApp
    try:
        with RunningApp(run.app_root) as app:
            run.app = app
            run.port = app.port
            from services.build_usage import usage_scope
            # A thread of its own starts with no scope: the small model `extract` may ask is the application's spend.
            with usage_scope(agent="verify", output_dir=str(run.output_dir), kind="review"):
                run.files = _prepare(run.app_root, app)
            _publish(run, app)
            run.status = "ready"
            run.ready.set()
            wait_for(run, "finished", RUN_TTL_S)
            if run.status in ("ready", "running"):
                run.status = "expired"
            if getattr(app, "clone", None):
                drop_reader(app.clone[2], run.token)       # while the copy it was granted on still exists
    except Exception as exc:  # noqa: BLE001 — told to the person through the status
        logger.warning("[remote-verify] %s could not hold its app copy: %s", run.token[:6], exc)
        run.status, run.error = "failed", f"{type(exc).__name__}: {str(exc).splitlines()[0][:200] if str(exc) else ''}"
        _update_state(run, status="failed", error=run.error)       # written BEFORE it is announced: another worker reads the disk
        run.ready.set()
    finally:
        run.app = None
        run.finished.set()
        _retire(run)


def _update_state(run: RemoteRun, **fields: Any) -> None:
    """The owner's word on the run, on disk (only the worker that started the run writes `state.json`)."""
    if not run.persist:
        return
    try:
        folder = _dir(run.token)
        state = _read_json(folder / "state.json") or {}
        state.update(fields)
        _write_json(folder / "state.json", state)
    except (OSError, RemoteRunError):
        pass


def _publish(run: RemoteRun, app: Any) -> None:
    """What the other workers need to serve this run, written before the run says it is ready."""
    if not run.persist:
        return
    folder = _dir(run.token)
    (folder / "files").mkdir(exist_ok=True)
    for name, data in run.files.items():
        (folder / "files" / name).write_bytes(data)
    state = _read_json(folder / "state.json") or {}
    clone = getattr(app, "clone", None)
    state.update(status="ready", port=run.port, base=getattr(app, "base", ""), clone=list(clone) if clone else None)
    _write_json(folder / "state.json", state)


def _retire(run: RemoteRun) -> None:
    """The run is over: the copy's address and the journey files are taken off the disk, and the end is written down."""
    if not run.persist:
        return
    try:
        folder = _dir(run.token)
        shutil.rmtree(folder / "files", ignore_errors=True)
        state = _read_json(folder / "state.json") or {}
        for key in ("base", "clone"):
            state.pop(key, None)
        if run.status in ("failed", "expired", "done"):
            state["status"] = run.status
        if run.error:
            state["error"] = run.error
        _write_json(folder / "state.json", state)
        (folder / "finished").touch()
    except (OSError, RemoteRunError):
        pass


def _prepare(app_root: Path, app: Any) -> dict[str, bytes]:
    """The journey files the runner needs, as they would be run here."""
    from services.blueprint.verify_run import _REPO_ROOT
    from services.journey_verifier import collect_needed_slugs, emit, extract, resolve_fixtures

    spec = extract(app_root, base_url=app.base)
    spec.fixtures = resolve_fixtures(collect_needed_slugs(spec), app_root, _REPO_ROOT)
    if spec.fixtures:
        # A file the journey uploads would have to travel too; the journeys written from a
        # Blueprint upload nothing, so this is said rather than half done.
        raise RemoteRunError("these journeys upload files, which a remote run cannot carry yet")
    emit(spec, app_root)
    folder = app_root / "journeys"
    return {name: (folder / name).read_bytes() for name in ("driver.spec.ts", "playwright.config.ts", "journeys.json")}


# ── the four doors ──────────────────────────────────────────────────────────

def manifest(run: RemoteRun) -> dict[str, Any]:
    """What the runner needs to start: the files, and the port the copy answers on here."""
    if run.status not in ("ready", "running"):
        raise RemoteRunError(f"the run is {run.status}")
    if run.persist:
        # One runner per run, whichever worker it asks: the first to make the marker has the run (O_EXCL), a second gets nothing.
        try:
            os.close(os.open(str(_dir(run.token) / "claimed"), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except FileExistsError:
            raise RemoteRunError("this run was already taken by a runner") from None
    elif run.claimed.is_set():
        raise RemoteRunError("this run was already taken by a runner")
    run.claimed.set()
    run.status = "running"
    files = run.files
    if not files and run.persist:
        folder = _dir(run.token) / "files"
        files = {f.name: f.read_bytes() for f in folder.iterdir() if f.is_file()} if folder.is_dir() else {}
    return {
        "port": run.port,
        "files": {name: base64.b64encode(data).decode("ascii") for name, data in files.items()},
    }


def forward(run: RemoteRun, method: str, path: str, query: str, headers: dict[str, str], body: bytes) -> dict[str, Any]:
    """One request to the app copy; its answer as plain data (a status, headers in order, the body)."""
    import httpx

    if run.app is None or run.status not in ("ready", "running"):
        raise RemoteRunError(f"the run is {run.status}")
    url = f"{run.app.base}/{path.lstrip('/')}" + (f"?{query}" if query else "")
    sent = {k: v for k, v in headers.items() if k.lower() not in _HOP_BY_HOP}
    sent["accept-encoding"] = "identity"   # the body is carried as bytes, never re-compressed
    with httpx.Client(follow_redirects=False, timeout=120) as client:
        res = client.request(method, url, headers=sent, content=body or None)
    return {
        "status": res.status_code,
        "headers": [[k, v] for k, v in res.headers.multi_items() if k.lower() not in _HOP_BY_HOP],
        "body": base64.b64encode(res.content).decode("ascii"),
    }


_SELECT = re.compile(r"^\s*select\b", re.IGNORECASE)
_PARAM = re.compile(r"\$(\d+)")


#: What a journey's row count never needs: the server's files, waiting for ever, other servers, settings. The database already refuses
#: all of it to the reader below; this list is a second layer, so a name it cannot read (a quoted or `U&"..."` identifier) is refused too.
_DENIED = re.compile(r"\b(pg_read_file|pg_read_binary_file|pg_ls_\w+|pg_stat_file|pg_sleep\w*|lo_\w+|dblink\w*|pg_terminate_backend|"
                     r"pg_cancel_backend|set_config|pg_reload_conf|pg_file_\w+|copy|pg_authid|pg_shadow)\b", re.IGNORECASE)
_ESCAPED_NAME = re.compile(r"\bU&[\"']", re.IGNORECASE)
#: How long one question may take, in milliseconds.
QUERY_TIMEOUT_MS = 15_000
#: The role the review found over-privileged (`pg_read_all_data` over the whole server); its grant is taken back where it was made.
_OLD_ROLE = "forge_remote_ro"
_readers_ready: set[str] = set()       # the runs (tokens) this process has made a reader for


def check_query(text: str) -> str:
    """The query, if it is a single read; else a refusal. A copy is still the app's data shape."""
    sql = (text or "").strip().rstrip(";").strip()
    if not sql or ";" in sql or not _SELECT.match(sql):
        raise RemoteRunError("only a single SELECT may be asked of the copy")
    if _DENIED.search(sql) or _ESCAPED_NAME.search(sql):
        raise RemoteRunError("that function may not be called on the copy")
    return sql


# ── the reader: a login of its own, for one run ─────────────────────────────
# THE QUESTION IS NEVER ASKED AS THE ADMINISTRATOR (PR #39 review, 2026-12-02). It was: the administrator's connection, then
# `SET ROLE` to a role holding `pg_read_all_data`. Two holes: `pg_read_all_data` reads every relation on the server, `pg_authid`
# (every login's password hash, the administrator's among them) included; and a role set from a superuser's session can be set
# back (`set_config('role', 'none', false)`), which a word list cannot stop. Now each run has its own LOGIN role, granted SELECT on
# the copy's own tables and nothing else, and the question connects AS it. Any worker can make it: its name and password come
# from the run's token and the platform's secret key.

def reader_name(token: str) -> str:
    return "forge_ro_" + hashlib.sha256(token.encode()).hexdigest()[:16]


def _reader_password(token: str) -> str:
    from config import SECRET_KEY
    return hmac.new(SECRET_KEY.encode(), f"remote-verify-reader:{token}".encode(), hashlib.sha256).hexdigest()


def _as_reader(url: str, token: str) -> str:
    """The copy's address with the reader's login in place of the administrator's."""
    from urllib.parse import quote, urlsplit, urlunsplit

    parts = urlsplit(url)
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    netloc = f"{reader_name(token)}:{quote(_reader_password(token), safe='')}@{host}" + (f":{parts.port}" if parts.port else "")
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def _ensure_reader(admin_url: str, token: str) -> None:
    """Make the run's reader on the copy (by the administrator, once per run per process; two workers may race to make it)."""
    from urllib.parse import urlsplit

    import psycopg2
    from psycopg2 import sql as q

    if token in _readers_ready:
        return
    role = q.Identifier(reader_name(token))
    database = urlsplit(admin_url).path.lstrip("/")
    con = psycopg2.connect(admin_url, connect_timeout=10)
    try:
        con.autocommit = True
        with con.cursor() as cur:
            password = _reader_password(token)
            try:
                cur.execute(q.SQL("CREATE ROLE {} LOGIN PASSWORD %s NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT "
                                  "NOREPLICATION CONNECTION LIMIT 8").format(role), (password,))
            except (psycopg2.errors.DuplicateObject, psycopg2.errors.UniqueViolation):
                cur.execute(q.SQL("ALTER ROLE {} WITH LOGIN PASSWORD %s").format(role), (password,))
            cur.execute(q.SQL("ALTER ROLE {} SET statement_timeout = %s").format(role), (int(QUERY_TIMEOUT_MS),))
            if database:
                cur.execute(q.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(q.Identifier(database), role))
            cur.execute("SELECT nspname FROM pg_namespace WHERE nspname NOT LIKE 'pg\\_%%' AND nspname <> 'information_schema'")
            for (schema,) in cur.fetchall():
                cur.execute(q.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(q.Identifier(schema), role))
                cur.execute(q.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(q.Identifier(schema), role))
            try:
                cur.execute(q.SQL("REVOKE pg_read_all_data FROM {}").format(q.Identifier(_OLD_ROLE)))
            except psycopg2.Error:
                pass                                    # never made on this server, or already taken back
    finally:
        con.close()
    _readers_ready.add(token)


def drop_reader(admin_url: str, token: str) -> None:
    """The run is over: its reader goes, while the copy it was granted on is still there (`_hold`). Never raises."""
    import psycopg2
    from psycopg2 import sql as q

    _readers_ready.discard(token)
    try:
        con = psycopg2.connect(admin_url, connect_timeout=10)
    except Exception:  # noqa: BLE001 — the copy is already gone: so are its grants
        return
    try:
        con.autocommit = True
        with con.cursor() as cur:
            role = q.Identifier(reader_name(token))
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (reader_name(token),))
            if cur.fetchone():
                cur.execute(q.SQL("DROP OWNED BY {}").format(role))     # its grants here and its CONNECT on the copy
                cur.execute(q.SQL("DROP ROLE {}").format(role))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[remote-verify] the reader %s was not dropped: %s", reader_name(token), exc)
    finally:
        con.close()


def query(run: RemoteRun, text: str, params: list[Any] | None) -> list[dict[str, Any]]:
    """Rows of a read-only SELECT on this run's copy of the database, asked as the run's own reader."""
    import psycopg2
    import psycopg2.extras

    if run.app is None or not getattr(run.app, "clone", None):
        raise RemoteRunError("this run has no database copy to ask")
    sql = check_query(text)
    values = list(params or [])
    named = _PARAM.sub(lambda m: f"%(p{m.group(1)})s", sql.replace("%", "%%"))
    args = {f"p{i + 1}": v for i, v in enumerate(values)}
    admin_url = run.app.clone[2]
    _ensure_reader(admin_url, run.token)
    con = psycopg2.connect(_as_reader(admin_url, run.token), connect_timeout=10)
    try:
        con.set_session(readonly=True, autocommit=True)   # whatever the text says, nothing is written
        with con.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(f"SET statement_timeout = {int(QUERY_TIMEOUT_MS)}")     # a question that never ends holds a thread for ever
            cur.execute(named, args)
            rows = cur.fetchall() if cur.description else []
        return json.loads(json.dumps(rows, default=str))
    finally:
        con.close()


def accept_results(run: RemoteRun, results: dict[str, Any]) -> dict[str, Any]:
    """The runner's Playwright results: kept, turned into the report's rows, and the copy let go."""
    from services.journey_verifier.harness import _parse_results

    journeys_dir = run.app_root / "journeys"
    (journeys_dir / "results.remote.json").write_text(json.dumps(results), encoding="utf-8")
    suite = _parse_results(journeys_dir, 0, "", "", 0 if not results.get("stats", {}).get("unexpected") else 1,
                           "results.remote.json")
    run.results = {
        "ran": suite.error is None,
        "error": suite.error,
        "results": [
            {"slug": j.slug, "name": j.name, "viewport": j.viewport, "status": j.status,
             "failing_step": j.failing_step, "failure": j.failure}
            for j in suite.journeys
        ],
    }
    run.status = "done"
    if run.persist:
        folder = _dir(run.token)
        _write_json(folder / "results.json", run.results)     # for the worker that is waiting for them
        (folder / "finished").touch()
    run.finished.set()   # the copy comes down
    return run.results
