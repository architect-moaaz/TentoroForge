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
* **query**   — a read-only `SELECT` against the copy, because the journeys count rows
  ("Create Board changed boards by +1") and no database address may leave the server;
* **results** — what Playwright found, posted back to be turned into the report.

Nothing here can write to the copy or reach anything but the copy.
"""
from __future__ import annotations

import base64
import json
import logging
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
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


def multi_worker() -> bool:
    """Is this process one of several the server runs (`uvicorn --workers 2`, as the platform's image does)?

    A run is held in THIS process's memory (`_runs`, and the events its waiting thread sleeps on). The person's computer asks for
    its files, sends its queries and returns its results in separate requests, and with two workers each one may land on the
    worker that does not hold the run: "unknown or expired run" for a run in full swing. Until a run's state lives on disk,
    a server like that cannot hand one to a person's computer, and says so. `uvicorn` starts several workers as child processes
    (so does `--reload`, in development: `FORGE_REMOTE_VERIFY=on` says "one worker, go ahead")."""
    import multiprocessing
    import os

    if os.environ.get("FORGE_REMOTE_VERIFY", "").strip().lower() in ("on", "1", "true", "yes"):
        return False
    return multiprocessing.parent_process() is not None


class RemoteRunError(Exception):
    """The run cannot do what was asked (unknown token, refused query, ...)."""


@dataclass
class RemoteRun:
    token: str
    output_dir: Path
    app_root: Path
    status: str = "starting"          # starting → ready → running → done | failed | expired
    error: str | None = None
    created: float = field(default_factory=time.monotonic)
    app: Any = None                   # the RunningApp, once up
    files: dict[str, bytes] = field(default_factory=dict)
    port: int = 0
    results: dict[str, Any] | None = None
    ready: threading.Event = field(default_factory=threading.Event)
    #: Set when the runner on the person's computer has asked for its files.
    claimed: threading.Event = field(default_factory=threading.Event)
    finished: threading.Event = field(default_factory=threading.Event)

    def expired(self) -> bool:
        return time.monotonic() - self.created > RUN_TTL_S


# ── starting and finding a run ──────────────────────────────────────────────

def start(output_dir: str | Path, app_root: str | Path) -> RemoteRun:
    """Bring the app copy up in the background and return at once; the run says when it is `ready`."""
    run = RemoteRun(token=secrets.token_urlsafe(24), output_dir=Path(output_dir), app_root=Path(app_root))
    with _lock:
        _sweep()
        _runs[run.token] = run
    threading.Thread(target=_hold, args=(run,), name=f"remote-verify-{run.token[:6]}", daemon=True).start()
    return run


def abandon(run: RemoteRun, why: str) -> None:
    """Let the app copy go: nobody came for it, or the person cancelled."""
    if run.status in ("starting", "ready", "running"):
        run.status, run.error = "expired", why
    run.finished.set()


def wait_until_claimed(run: RemoteRun, timeout: float | None = None) -> bool:
    """Block until the runner has asked for its files; False if nobody did in time (the copy is let go)."""
    if run.claimed.wait(READY_TTL_S if timeout is None else timeout):
        return True
    abandon(run, "nobody connected a runner in time")
    return False


def get(token: str) -> RemoteRun:
    with _lock:
        run = _runs.get(token)
    if run is None or (run.expired() and run.status not in ("done", "failed")):
        raise RemoteRunError("unknown or expired run")
    return run


def _sweep() -> None:
    """Forget runs long over, so tokens do not pile up."""
    for token, run in list(_runs.items()):
        if time.monotonic() - run.created > RUN_TTL_S * 2:
            run.finished.set()
            _runs.pop(token, None)


def _hold(run: RemoteRun) -> None:
    """Own the app copy for the life of the run: up, wait for the runner, tear down."""
    from services.blueprint.page_review import RunningApp
    try:
        with RunningApp(run.app_root) as app:
            run.app = app
            run.port = app.port
            run.files = _prepare(run.app_root, app)
            run.status = "ready"
            run.ready.set()
            run.finished.wait(timeout=RUN_TTL_S)
            if run.status in ("ready", "running"):
                run.status = "expired"
    except Exception as exc:  # noqa: BLE001 — told to the person through the status
        logger.warning("[remote-verify] %s could not hold its app copy: %s", run.token[:6], exc)
        run.status, run.error = "failed", f"{type(exc).__name__}: {str(exc).splitlines()[0][:200] if str(exc) else ''}"
        run.ready.set()
    finally:
        run.app = None
        run.finished.set()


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
    if run.claimed.is_set():
        # One runner per run: a second computer with the same token gets nothing.
        raise RemoteRunError("this run was already taken by a runner")
    run.claimed.set()
    run.status = "running"
    return {
        "port": run.port,
        "files": {name: base64.b64encode(data).decode("ascii") for name, data in run.files.items()},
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


def check_query(text: str) -> str:
    """The query, if it is a single read; else a refusal. A copy is still the app's data shape."""
    sql = (text or "").strip().rstrip(";").strip()
    if not sql or ";" in sql or not _SELECT.match(sql):
        raise RemoteRunError("only a single SELECT may be asked of the copy")
    return sql


def query(run: RemoteRun, text: str, params: list[Any] | None) -> list[dict[str, Any]]:
    """Rows of a read-only SELECT on this run's copy of the database."""
    import psycopg2
    import psycopg2.extras

    if run.app is None or not getattr(run.app, "clone", None):
        raise RemoteRunError("this run has no database copy to ask")
    sql = check_query(text)
    values = list(params or [])
    named = _PARAM.sub(lambda m: f"%(p{m.group(1)})s", sql.replace("%", "%%"))
    args = {f"p{i + 1}": v for i, v in enumerate(values)}
    con = psycopg2.connect(run.app.clone[2], connect_timeout=10)
    try:
        con.set_session(readonly=True, autocommit=True)   # whatever the text says, nothing is written
        with con.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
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
    run.finished.set()   # the copy comes down
    return run.results
