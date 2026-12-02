"""A verify run whose Chrome is on the person's computer: what the server lets that computer do.

The server keeps the app copy and its data. The runner on the person's machine may ask for the
journey files, send browser requests through to the copy, count rows, and post results — nothing
else, and only with the run's one token.
"""
from __future__ import annotations

import base64
import json
import threading
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import remote_verify as router_mod
from services import remote_verify
from services.journey_verifier.emitter import DRIVER_SPEC_TS


def _run(app=None, status="running"):
    run = remote_verify.RemoteRun(token="t0k", output_dir=None, app_root=None)  # type: ignore[arg-type]
    run.status = status
    run.app = app
    return run


@pytest.fixture
def client(monkeypatch):
    web = FastAPI()
    web.include_router(router_mod.router)
    runs: dict[str, remote_verify.RemoteRun] = {}
    monkeypatch.setattr(remote_verify, "_runs", runs)
    return TestClient(web), runs


# ── the token is the only key ────────────────────────────────────────────────

def test_an_unknown_token_opens_no_door(client):
    web, _ = client
    for method, path in (("get", "status"), ("get", "manifest"), ("get", "proxy/"), ("post", "query"), ("post", "results")):
        res = getattr(web, method)(f"/api/remote-verify/nope/{path}", **({"json": {"text": "select 1"}} if method == "post" else {}))
        assert res.status_code == 404, path


def test_a_run_that_has_run_out_of_time_opens_no_door(client, monkeypatch):
    web, runs = client
    run = _run()
    run.created -= remote_verify.RUN_TTL_S + 5
    runs[run.token] = run
    assert web.get("/api/remote-verify/t0k/status").status_code == 404


# ── only a single read may be asked of the copy ──────────────────────────────

@pytest.mark.parametrize("text", [
    "DELETE FROM boards", "update boards set name = 'x'", "drop table boards",
    "select 1; delete from boards", "", "  ", "insert into boards values (1)",
    "with gone as (delete from boards returning *) select * from gone",
])
def test_the_copy_refuses_anything_but_one_select(text):
    with pytest.raises(remote_verify.RemoteRunError):
        remote_verify.check_query(text)


def test_a_count_is_allowed():
    assert remote_verify.check_query("SELECT COUNT(*)::int AS n FROM boards;") == "SELECT COUNT(*)::int AS n FROM boards"


def test_a_query_runs_read_only_with_its_values_and_a_percent_sign_survives(monkeypatch):
    seen: dict = {}
    monkeypatch.setattr(remote_verify, "_readers_ready", set())

    class Cur:
        description = [("n",)]
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, sql, args=None):
            if not isinstance(sql, str):                          # the reader is made with composed SQL (names quoted safely)
                seen.setdefault("made", []).append(repr(sql))
                return
            seen.setdefault("all", []).append(sql)
            if not sql.startswith(("SET statement_timeout", "SELECT nspname")):   # the time limit comes first
                seen["sql"], seen["args"] = sql, args
        def fetchall(self): return [{"n": 2}] if seen.get("sql") else []

    class Con:
        autocommit = False
        def set_session(self, **kw): seen["session"] = kw
        def cursor(self, **kw): return Cur()
        def close(self): seen["closed"] = True

    import psycopg2
    monkeypatch.setattr(psycopg2, "connect", lambda url, **kw: seen.setdefault("url", url) and Con())
    run = _run(app=types.SimpleNamespace(clone=("", "copy", "postgresql://copy")))
    rows = remote_verify.query(run, "SELECT COUNT(*)::int AS n FROM boards WHERE name LIKE '50%' AND owner = $1", ["me"])
    assert rows == [{"n": 2}]
    assert seen["session"]["readonly"] is True            # nothing can be written, whatever the text says
    assert seen["args"] == {"p1": "me"}
    # asked AS the run's own login (made first, by the administrator), with a time limit, then the question itself
    questions = [q for q in seen["all"] if not q.startswith(("CREATE ROLE", "ALTER ROLE", "GRANT", "REVOKE", "SELECT nspname"))]
    assert questions[0] == f"SET statement_timeout = {remote_verify.QUERY_TIMEOUT_MS}"
    made = " ".join(seen["made"])
    assert "CREATE ROLE" in made and "GRANT pg_read_all_data" not in made
    assert "%(p1)s" in seen["sql"] and "50%%" in seen["sql"]
    assert seen["closed"] is True


def test_a_run_with_no_database_copy_cannot_be_asked():
    with pytest.raises(remote_verify.RemoteRunError):
        remote_verify.query(_run(app=types.SimpleNamespace(clone=None)), "select 1", [])


# ── the doorway to the app copy ──────────────────────────────────────────────

def test_a_request_is_forwarded_to_the_copy_and_its_answer_comes_back_as_data(monkeypatch):
    import httpx
    sent: dict = {}

    class Fake:
        def __init__(self, **kw): sent["opts"] = kw
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def request(self, method, url, headers, content):
            sent.update(method=method, url=url, headers=headers, content=content)
            return httpx.Response(200, content=b"<p>hi</p>",
                                  headers=[("content-type", "text/html"), ("set-cookie", "a=1"), ("set-cookie", "b=2"),
                                           ("transfer-encoding", "chunked")])

    monkeypatch.setattr(httpx, "Client", Fake)
    run = _run(app=types.SimpleNamespace(base="http://127.0.0.1:5555"))
    out = remote_verify.forward(run, "POST", "api/x", "a=1", {"cookie": "c=1", "connection": "keep-alive"}, b"body")
    assert sent["url"] == "http://127.0.0.1:5555/api/x?a=1"
    assert sent["method"] == "POST" and sent["content"] == b"body"
    assert "connection" not in sent["headers"] and sent["headers"]["cookie"] == "c=1"
    assert sent["headers"]["accept-encoding"] == "identity"
    assert sent["opts"]["follow_redirects"] is False        # a redirect is the browser's to follow
    assert base64.b64decode(out["body"]) == b"<p>hi</p>"
    cookies = [v for k, v in out["headers"] if k.lower() == "set-cookie"]
    assert cookies == ["a=1", "b=2"]                         # two cookies stay two
    assert all(k.lower() != "transfer-encoding" for k, _ in out["headers"])


def test_nothing_is_forwarded_once_the_run_is_over():
    with pytest.raises(remote_verify.RemoteRunError):
        remote_verify.forward(_run(app=None, status="done"), "GET", "", "", {}, b"")


# ── the files and the results ────────────────────────────────────────────────

def test_the_manifest_carries_the_files_and_the_port_the_copy_answers_on():
    run = _run(status="ready")
    run.port, run.files = 5555, {"journeys.json": b"{}"}
    out = remote_verify.manifest(run)
    assert out["port"] == 5555 and base64.b64decode(out["files"]["journeys.json"]) == b"{}"
    assert run.status == "running"


def test_a_run_that_is_not_ready_gives_no_manifest():
    with pytest.raises(remote_verify.RemoteRunError):
        remote_verify.manifest(_run(status="starting"))


def test_the_runners_results_become_the_reports_rows_and_let_the_copy_go(tmp_path):
    (tmp_path / "journeys").mkdir()
    run = remote_verify.RemoteRun(token="t", output_dir=tmp_path, app_root=tmp_path)
    report = {"suites": [{"title": "driver.spec.ts", "specs": [{
        "title": "Create Board", "ok": True,
        "tests": [{"projectName": "desktop", "status": "expected",
                   "results": [{"status": "passed", "duration": 5, "steps": []}]}]}]}],
              "stats": {"unexpected": 0}}
    out = remote_verify.accept_results(run, report)
    assert run.status == "done" and run.finished.is_set()    # the copy comes down
    assert out["results"] and out["results"][0]["status"] == "passed"
    assert (tmp_path / "journeys" / "results.remote.json").is_file()


# ── the driver can run where there is no database ────────────────────────────

def test_the_driver_asks_the_server_when_it_has_no_database_of_its_own():
    assert "JOURNEY_QUERY_URL" in DRIVER_SPEC_TS
    assert 'import postgres from "postgres"' not in DRIVER_SPEC_TS      # not needed on the person's computer
    assert 'await import("postgres")' in DRIVER_SPEC_TS                # still used where the database is local


def test_the_run_is_held_open_until_results_arrive(monkeypatch, tmp_path):
    """`_hold` keeps the app copy for the run and lets it go when the results are in."""
    events: list[str] = []

    class FakeApp:
        port, base, clone = 5, "http://127.0.0.1:5", None
        def __init__(self, root): pass
        def __enter__(self): events.append("up"); return self
        def __exit__(self, *a): events.append("down")

    import services.blueprint.page_review as pr
    monkeypatch.setattr(pr, "RunningApp", FakeApp)
    monkeypatch.setattr(remote_verify, "_prepare", lambda root, app: {"journeys.json": b"{}"})
    run = remote_verify.RemoteRun(token="h", output_dir=tmp_path, app_root=tmp_path)
    t = threading.Thread(target=remote_verify._hold, args=(run,), daemon=True)
    t.start()
    assert run.ready.wait(5) and run.status == "ready" and events == ["up"]
    run.finished.set()
    t.join(5)
    assert events == ["up", "down"] and run.app is None
