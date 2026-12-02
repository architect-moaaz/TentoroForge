"""The review of PR #39 (2026-12-02) found, besides the database reader (see `test_a_run_can_be_walked_from_the_persons_own_computer`
and `test_what_the_review_found_in_the_overlays_the_queries_and_the_proxy`): a failed phone-screen fix could never be undone (it
was written back as the web page writer, which may not write phone screens); the report said "I put that screen back" of screens
it had left changed or never touched; the fix's lock was taken from a fix still running after 45 minutes; any caller could skip
the per-address request limit by changing the token in a remote-verify address; the start door handed out a runner command with
an address the person's computer could not use; and the small model Verify & fix may ask was paid for and never written down."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from services.blueprint import journey_fix as jf


def _svc(doc=None):
    return SimpleNamespace(lock=threading.RLock(), doc=doc or {}, output_dir="out")


# ── the undo ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("target,section,agent", [("phone", "nativeCode", "native_engineer"),
                                                  ("web", "pageCode", "ui_engineer"),
                                                  ("page", "pageCode", "ui_engineer")])
def test_a_screen_is_put_back_by_the_writer_that_owns_it(monkeypatch, target, section, agent):
    from services.blueprint import agent_contract

    written = []

    def apply(svc, result, commit=False):
        agent_contract.check_capability(result)           # the real rule: an agent writes only its own sections
        written.append(result)

    monkeypatch.setattr(agent_contract, "apply_agent_result", apply)
    monkeypatch.setattr(jf, "_project", lambda svc, root, section: None)
    snapshot = {section: [{"page": "PAGE-1", "status": "ACTIVE", "screen": "old", "view": "old"}]}
    jf.restore(_svc(), Path("."), snapshot, {"target": target, "slug": "s"}, "PAGE-1")
    assert written and written[0].agent == agent and written[0].proposals[0].section == section


def test_the_report_says_what_became_of_each_screen(monkeypatch):
    fixes = {"a": "PAGE-3", "b": "PAGE-3", "c": "PAGE-4", "d": "PAGE-5"}
    monkeypatch.setattr(jf, "fix_one", lambda svc, root, f, client, usage=None: fixes.get(f["slug"]))

    def restore(svc, root, snap, f, pid):
        if f["slug"] == "d":
            raise RuntimeError("refused")

    monkeypatch.setattr(jf, "restore", restore)
    fails = [{"target": "web", "slug": s, "name": s.upper(), "step": "s", "failure": "x"} for s in ("a", "b", "c", "d", "e")]
    # a passes; b shares a's page; c is put back; d cannot be put back; e is never rewritten (no page found)
    out = jf.fix_failures(_svc(), Path("."), fails, object(), rerun=lambda todo: [f for f in todo if f["slug"] != "a"], tries=1)
    screen = {f["slug"]: f["screen"] for f in out["left"]}
    assert screen == {"b": "kept", "c": "restored", "d": "not_restored", "e": "unchanged"}
    said = jf.said(out)
    for name, line in (("B", "left it as it is"), ("C", "I put that screen back as it was"),
                       ("D", "I could not put that screen back"), ("E", "That screen was not changed")):
        part = said.split(f"“{name}”", 1)[1].split("Not fixed:", 1)[0]
        assert line in part, (name, part)
    assert said.count("I put that screen back as it was") == 1


# ── the lock ─────────────────────────────────────────────────────────────────

def test_a_running_fix_keeps_its_lock_however_long_it_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(jf, "LOCK_BEAT_S", 0.05)
    lock = tmp_path / ".forge" / "verify" / "fix.lock"
    with jf.single_flight(tmp_path, stale_s=1):
        os.utime(lock, (time.time() - 3600, time.time() - 3600))      # as if it had run for an hour
        time.sleep(0.3)
        assert time.time() - lock.stat().st_mtime < 1, "the holder says it is alive"
        with pytest.raises(jf.AlreadyRunning):
            with jf.single_flight(tmp_path, stale_s=1):
                pass
    assert not lock.exists()


def test_a_lock_nobody_touches_any_more_is_taken_over(tmp_path):
    lock = tmp_path / ".forge" / "verify" / "fix.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text("12345")
    os.utime(lock, (time.time() - 3600, time.time() - 3600))
    with jf.single_flight(tmp_path, stale_s=60):
        assert lock.exists()


# ── the request limit ────────────────────────────────────────────────────────

def _limited_app(monkeypatch, runs: set[str], burst: int):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from middleware import rate_limit

    monkeypatch.setattr(rate_limit, "_is_remote_run", lambda token: token in runs)
    app = FastAPI()

    @app.get("/api/remote-verify/{token}/status")
    async def status(token: str):
        return {"ok": token}

    app.add_middleware(rate_limit.RateLimitMiddleware, requests_per_minute=1, burst=burst)
    return TestClient(app)


def test_a_made_up_run_address_counts_against_the_callers_own_limit(monkeypatch):
    client = _limited_app(monkeypatch, runs=set(), burst=3)
    codes = [client.get(f"/api/remote-verify/made-up-{i:04d}-aaaaaaaaaaaa/status").status_code for i in range(6)]
    assert codes[:3] == [200, 200, 200] and 429 in codes[3:]


def test_a_real_run_keeps_its_larger_limit_for_its_caller(monkeypatch):
    run = "R" * 32
    client = _limited_app(monkeypatch, runs={run}, burst=3)
    assert all(client.get(f"/api/remote-verify/{run}/status").status_code == 200 for _ in range(20))


# ── the start door ───────────────────────────────────────────────────────────

def test_the_start_door_hands_out_the_address_the_persons_computer_reaches(monkeypatch, tmp_path):
    import uuid

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import config
    from routers import blueprint_generate
    from routers import remote_verify as door
    from services import remote_verify
    from services.project_access import member_project

    monkeypatch.setattr(config, "FORGE_PUBLIC_URL", "https://forge.example.com")
    monkeypatch.setattr(blueprint_generate, "_output_dir", lambda project: tmp_path)
    monkeypatch.setattr(remote_verify, "start", lambda out, root: SimpleNamespace(token="TOK123", status="starting"))
    app = FastAPI()
    app.include_router(door.router)
    app.dependency_overrides[member_project] = lambda: SimpleNamespace()
    body = TestClient(app, base_url="http://backend:6500").post(f"/api/projects/{uuid.uuid4()}/remote-verify").json()
    assert body["command"] == "node forge_runner.mjs https://forge.example.com TOK123"
    assert body["runner"] == "https://forge.example.com/api/remote-verify/runner.mjs"


# ── the spend ────────────────────────────────────────────────────────────────

def test_what_verify_and_fix_asks_a_model_is_written_down_as_the_apps(monkeypatch, tmp_path):
    from routers import blueprint_generate
    from services import build_usage
    from services.blueprint import journey_fix as fix
    from services.blueprint import service, verify_run

    scopes = []

    def verify_app(svc, app_root, **kw):
        scopes.append(build_usage._SCOPE.get())
        return {"journeys": {"ran": False}, "pages": {"ran": False}}

    monkeypatch.setattr(verify_run, "verify_app", verify_app)
    monkeypatch.setattr(service.BlueprintService, "load", classmethod(lambda cls, **kw: SimpleNamespace(doc={})))
    monkeypatch.setattr(fix, "save", lambda out, failed: None)
    monkeypatch.setattr(build_usage, "_flush", lambda scope: None)
    blueprint_generate._run_smith_review(str(tmp_path), str(tmp_path / "app"), emit=lambda *a, **k: None)
    assert scopes and scopes[0] is not None and scopes[0].agent.endswith("verify") and scopes[0].kind == "review"
