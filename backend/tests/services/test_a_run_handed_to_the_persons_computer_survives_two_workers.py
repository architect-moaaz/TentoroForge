"""The platform runs `uvicorn --workers 2`. The person's computer asks for its files, sends its queries and returns its results in separate
requests, and each may land on either worker; the app copy and its waiting thread belong to the worker that started the run. A run lives in
a folder named by its token, so a request on either worker finds it, and the waiting worker sees what the other did."""
from __future__ import annotations

import base64
import time

import pytest

from services import remote_verify

URL = "postgresql://u:p@localhost:5432/app_copy"
REPORT = {"suites": [{"title": "driver.spec.ts", "specs": [{"title": "Create Board", "ok": True, "tests": [
    {"projectName": "desktop", "status": "expected", "results": [{"status": "passed", "duration": 5, "steps": []}]}]}]}],
          "stats": {"unexpected": 0}}


@pytest.fixture
def system(monkeypatch, tmp_path):
    events: list[str] = []

    class FakeApp:
        port, base, clone = 5555, "http://127.0.0.1:5555", ("container", "app_copy", URL)

        def __init__(self, root): pass
        def __enter__(self): events.append("up"); return self
        def __exit__(self, *a): events.append("down")

    import services.blueprint.page_review as pr
    monkeypatch.setattr(pr, "RunningApp", FakeApp)
    monkeypatch.setattr(remote_verify, "_root", lambda: tmp_path / "forge_remote")
    monkeypatch.setattr(remote_verify, "_prepare", lambda root, app: {"journeys.json": b"{}", "driver.spec.ts": b"//"})
    (tmp_path / "app" / "journeys").mkdir(parents=True)
    run = remote_verify.start(tmp_path, tmp_path / "app")
    assert remote_verify.wait_for(run, "ready", 10)

    def another_worker():
        """A second process: it has none of the first one's memory, only the disk."""
        remote_verify._runs.clear()
        return remote_verify.get(run.token)

    return run, another_worker, events, tmp_path


def test_a_worker_that_did_not_start_the_run_can_serve_it(system):
    run, other_worker, _events, _tmp = system
    other = other_worker()
    assert other is not run and other.status == "ready" and other.port == 5555
    assert other.app.base == "http://127.0.0.1:5555"                 # it can forward the browser's requests to the copy
    assert other.app.clone[2] == URL                                  # and ask it a question
    out = remote_verify.manifest(other)
    assert out["port"] == 5555 and base64.b64decode(out["files"]["journeys.json"]) == b"{}"


def test_only_one_runner_gets_the_run_whichever_worker_it_asks(system):
    run, other_worker, _events, _tmp = system
    remote_verify.manifest(other_worker())
    with pytest.raises(remote_verify.RemoteRunError, match="already taken"):
        remote_verify.manifest(other_worker())                       # a third request, on a worker that never saw the first
    assert other_worker().status == "running"
    assert remote_verify.wait_for(run, "claimed", 5)                  # and the worker that started it sees that it was claimed


def test_results_posted_to_the_other_worker_reach_the_one_waiting_for_them(system):
    run, other_worker, events, tmp = system
    remote_verify.manifest(other_worker())
    out = remote_verify.accept_results(other_worker(), REPORT)
    assert out["results"][0]["status"] == "passed"
    assert remote_verify.wait_for(run, "finished", 10)                # the waiting worker sees it
    assert run.status == "done" and run.results["results"][0]["name"] == "Create Board"
    for _ in range(50):                                               # and its thread let the app copy go
        if events == ["up", "down"]:
            break
        time.sleep(0.1)
    assert events == ["up", "down"]
    folder = tmp / "forge_remote" / run.token
    for _ in range(50):                                               # the copy comes down, then the run is retired
        if not (folder / "files").exists():
            break
        time.sleep(0.1)
    assert not (folder / "files").exists()                            # the journey files and the copy's address are off the disk
    assert "clone" not in (remote_verify._read_json(folder / "state.json") or {})


def test_a_run_that_is_given_up_on_ends_on_every_worker(system):
    run, other_worker, events, _tmp = system
    remote_verify.abandon(other_worker(), "nobody connected a runner in time")
    assert remote_verify.wait_for(run, "finished", 10)
    for _ in range(50):
        if events == ["up", "down"]:
            break
        time.sleep(0.1)
    assert events == ["up", "down"]
    assert other_worker().status == "expired"


def test_a_copy_that_could_not_come_up_is_said_by_every_worker(monkeypatch, tmp_path):
    class Broken:
        def __init__(self, root): pass
        def __enter__(self): raise RuntimeError("Docker is not available")
        def __exit__(self, *a): return False

    import services.blueprint.page_review as pr
    monkeypatch.setattr(pr, "RunningApp", Broken)
    monkeypatch.setattr(remote_verify, "_root", lambda: tmp_path / "forge_remote")
    run = remote_verify.start(tmp_path, tmp_path / "app")
    assert remote_verify.wait_for(run, "ready", 10)
    remote_verify._runs.clear()
    other = remote_verify.get(run.token)
    assert other.status == "failed" and "Docker is not available" in (other.error or "")


@pytest.mark.parametrize("token", ["../x", "..%2Fx", "a/b", "short", "x" * 200, "", "not-a-real-token-at-all-0000"])
def test_a_token_that_is_not_one_opens_nothing(system, token):
    with pytest.raises(remote_verify.RemoteRunError):
        remote_verify.get(token)
