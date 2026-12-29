"""A run in the server's browser can be watched live: Chrome's screencast is written to a folder, and the
platform serves the latest picture as a stream behind a token that is the only key."""
from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import live_view as router
from services import live_view
from services.journey_verifier import emitter, harness
from services.blueprint import verify_run

JPEG = b"\xff\xd8\xff\xe0fakejpeg\xff\xd9"


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(router.router)
    return TestClient(app)


@pytest.fixture
def view():
    v = live_view.open_view()
    yield v
    live_view.close_view(v)


def test_the_driver_takes_a_picture_only_when_asked():
    ts = emitter.DRIVER_SPEC_TS
    assert "JOURNEY_FRAMES_DIR" in ts
    assert "if (!framesDir) return;" in ts          # unset: nothing happens
    assert "Page.startScreencast" in ts
    assert "renameSync" in ts                         # a reader never sees half a file
    assert "await watch(page);" in ts


def test_a_picture_never_fails_a_journey():
    ts = emitter.DRIVER_SPEC_TS
    assert ts.count("catch {") >= 3


def test_the_run_is_given_the_folder(monkeypatch, tmp_path):
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw["env"])
        raise RuntimeError("stop")
    (tmp_path / "journeys").mkdir()
    (tmp_path / "journeys" / "driver.spec.ts").write_text("x")
    monkeypatch.setattr(harness, "_wait_for_boot", lambda *a, **k: True)
    monkeypatch.setattr(harness.check_browsers, "run", fake_run)
    with pytest.raises(RuntimeError):
        harness.run_journey_suite(tmp_path, base_url="http://x", frames_dir=tmp_path / "f")
    assert seen["JOURNEY_FRAMES_DIR"] == str(tmp_path / "f")


def test_without_a_folder_the_run_has_no_picture_setting(monkeypatch, tmp_path):
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw["env"])
        raise RuntimeError("stop")
    (tmp_path / "journeys").mkdir()
    (tmp_path / "journeys" / "driver.spec.ts").write_text("x")
    monkeypatch.setattr(harness, "_wait_for_boot", lambda *a, **k: True)
    monkeypatch.setattr(harness.check_browsers, "run", fake_run)
    monkeypatch.delenv("JOURNEY_FRAMES_DIR", raising=False)
    with pytest.raises(RuntimeError):
        harness.run_journey_suite(tmp_path, base_url="http://x")
    assert "JOURNEY_FRAMES_DIR" not in seen


def test_a_view_has_its_own_secret_folder(view):
    other = live_view.open_view()
    try:
        assert view.token != other.token and len(view.token) >= 24
        assert view.dir != other.dir and view.dir.is_dir()
    finally:
        live_view.close_view(other)


def test_a_made_up_token_sees_nothing(client):
    assert client.get("/api/live-view/not-a-token/now").status_code == 404
    assert client.get("/api/live-view/not-a-token/stream").status_code == 404
    assert client.get("/api/live-view/not-a-token/frame.jpg").status_code == 404


def test_now_says_which_step_the_run_is_on(client, view):
    assert client.get(f"/api/live-view/{view.token}/now").json() == {}
    (view.dir / "now.json").write_text('{"journey":"Join an event","step":"Click Join","n":2,"of":5}')
    assert client.get(f"/api/live-view/{view.token}/now").json()["step"] == "Click Join"


def test_the_latest_picture_is_served(client, view):
    assert client.get(f"/api/live-view/{view.token}/frame.jpg").status_code == 404
    (view.dir / "frame.jpg").write_bytes(JPEG)
    r = client.get(f"/api/live-view/{view.token}/frame.jpg")
    assert r.status_code == 200 and r.content == JPEG and r.headers["content-type"] == "image/jpeg"
    assert r.headers["cache-control"] == "no-store"


def test_the_stream_sends_each_new_picture_once_and_ends_with_the_run(view):
    (view.dir / "frame.jpg").write_bytes(JPEG)
    got = []

    def read():
        async def consume():
            async for part in live_view.stream(view):
                got.append(part)
        asyncio.run(consume())
    t = threading.Thread(target=read)
    t.start()
    time.sleep(0.5)
    assert len(got) == 1                              # not again until it changes
    (view.dir / "frame.jpg").write_bytes(JPEG + b"2")
    time.sleep(0.5)
    assert len(got) == 2
    assert JPEG in got[0] and b"image/jpeg" in got[0] and live_view.BOUNDARY.encode() in got[0]
    live_view.close_view(view)
    t.join(timeout=3)
    assert not t.is_alive()


def test_the_stream_ends_when_the_watcher_leaves(view):
    """A watcher who closed the tab held a server thread until the run ended (PR #39 review, 2026-12-02)."""
    (view.dir / "frame.jpg").write_bytes(JPEG)
    left = {"now": False}

    async def gone() -> bool:
        return left["now"]

    async def watch() -> int:
        parts = 0
        async for _ in live_view.stream(view, gone):
            parts += 1
            left["now"] = True                         # the watcher closes the tab after the first picture
        return parts

    assert asyncio.run(asyncio.wait_for(watch(), timeout=3)) == 1
    assert not view.closed.is_set(), "the run goes on; only this watcher's stream ended"


def test_a_closed_view_is_gone(client):
    v = live_view.open_view()
    folder = v.dir
    live_view.close_view(v)
    assert not folder.exists()
    assert client.get(f"/api/live-view/{v.token}/now").status_code == 404


def test_a_view_that_was_never_closed_is_dropped_later(monkeypatch):
    v = live_view.open_view()
    monkeypatch.setattr(live_view, "VIEW_TTL_S", -1)
    live_view.open_view().dir  # opening another sweeps the stale one
    assert live_view.get(v.token) is None


def test_the_stream_is_not_sent_faster_than_the_limit():
    assert live_view.MAX_FPS <= 10


class _Svc:
    output_dir = "."
    doc: dict = {}
    import threading as _t
    lock = _t.Lock()


class _App:
    clone = None
    base = "http://x"


def _patch_run(monkeypatch, tmp_path):
    from services.blueprint import page_review

    class FakeApp:
        def __init__(self, root, **kw): ...
        def __enter__(self): return _App()
        def __exit__(self, *a): return False
    monkeypatch.setattr(page_review, "RunningApp", FakeApp)
    seen = {}
    monkeypatch.setattr(verify_run, "_walk_native_journeys", lambda *a, **k: None)

    def walk(root, app, viewports, frames_dir=None):
        seen["frames_dir"] = frames_dir
        seen["exists"] = frames_dir is not None and Path(frames_dir).is_dir()
        return {"ran": True, "results": []}
    monkeypatch.setattr(verify_run, "_walk_journeys", walk)
    return seen


def test_the_chat_is_told_where_to_watch_and_when_it_ended(monkeypatch, tmp_path):
    seen = _patch_run(monkeypatch, tmp_path)
    events = []
    verify_run.verify_app(_Svc(), tmp_path, emit=lambda k, d: events.append((k, d)), pages=False)
    phases = [d.get("phase") for k, d in events if k == "review"]
    assert phases == ["live", "live_ended"]
    live = next(d for k, d in events if d.get("phase") == "live")
    token = live["view"].rsplit("/", 1)[1]
    assert live["view"].startswith("/api/live-view/")
    assert seen["exists"] is True
    assert live_view.get(token) is None               # closed when the run ended
    assert not Path(seen["frames_dir"]).exists()


def test_nobody_listening_means_no_picture(monkeypatch, tmp_path):
    seen = _patch_run(monkeypatch, tmp_path)
    verify_run.verify_app(_Svc(), tmp_path, emit=None, pages=False)
    assert seen["frames_dir"] is None


def test_the_view_closes_even_when_the_journeys_blow_up(monkeypatch, tmp_path):
    _patch_run(monkeypatch, tmp_path)
    events = []

    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(verify_run, "_walk_journeys", boom)
    with pytest.raises(RuntimeError):
        verify_run.verify_app(_Svc(), tmp_path, emit=lambda k, d: events.append(d.get("phase")), pages=False)
    assert events == ["live", "live_ended"]


def test_a_view_that_cannot_open_does_not_stop_the_run(monkeypatch, tmp_path):
    seen = _patch_run(monkeypatch, tmp_path)

    def nope():
        raise OSError("disk full")
    monkeypatch.setattr(live_view, "open_view", nope)
    out = verify_run.verify_app(_Svc(), tmp_path, emit=lambda k, d: None, pages=False)
    assert out["journeys"]["ran"] is True and seen["frames_dir"] is None


def test_a_sign_in_that_did_nothing_is_tried_again_not_waited_on_for_three_minutes():
    ts = emitter.DRIVER_SPEC_TS
    block = ts[ts.index('case "login_as"'):ts.index('case "logout"')]
    assert "while (!signedIn" in block              # clicks again
    assert "Math.min(15_000" in block               # gives each try 15 seconds, not the whole timeout
    assert "still on the sign-in page after" in block


def test_a_phone_app_that_is_still_bundling_gets_more_than_ten_seconds_to_show_its_sign_in():
    ts = emitter.DRIVER_SPEC_TS
    block = ts[ts.index('case "login_as"'):ts.index('case "logout"')]
    assert 'emailInput.waitFor({ state: "visible", timeout: 10_000 })' not in block
    assert "Math.min(60_000" in block


def test_the_page_checks_can_be_watched_too():
    script = (Path(__file__).resolve().parents[2] / "scripts" / "page_shots.mjs").read_text(encoding="utf-8")
    assert "cfg.framesDir" in script and "Page.startScreencast" in script
    assert "await liveWatch(page," in script


def test_the_page_checks_are_given_the_same_folder(monkeypatch, tmp_path):
    from services.blueprint import page_review
    seen = {}

    def fake_run_shots(app, pages, out_dir, **kw):
        seen.update(kw)
        return []
    monkeypatch.setattr(page_review, "run_shots", fake_run_shots)
    page_review.shoot(_App(), {"pages": []}, [], tmp_path, frames_dir=tmp_path / "f")
    assert seen["frames_dir"] == tmp_path / "f"


def test_one_view_covers_the_journeys_and_the_page_checks(monkeypatch, tmp_path):
    _patch_run(monkeypatch, tmp_path)
    seen = {}

    def fake_pages(svc, app, routes, frames_dir=None):
        seen["pages"] = frames_dir
        seen["alive"] = frames_dir is not None and Path(frames_dir).is_dir()
        return {"ran": True, "checked": 0, "findings": {}, "forbidden": {}}
    monkeypatch.setattr(verify_run, "_check_pages", fake_pages)
    events = []
    verify_run.verify_app(_Svc(), tmp_path, emit=lambda k, d: events.append(d.get("phase")))
    assert events == ["live", "live_ended"] and seen["alive"] is True


def test_the_phone_app_journeys_are_watched_too(monkeypatch, tmp_path):
    """The window froze on the last website picture while the phone app was walked."""
    from services.blueprint import page_review
    import services.phone_preview as pp
    import services.journey_verifier as jv
    from services.journey_verifier import native_app

    seen = {}

    class FakeNative:
        def __init__(self, *a, **k): ...
        def __enter__(self): return "http://native"
        def __exit__(self, *a): return False

    class Spec:
        journeys = [object()]

    class Suite:
        error = None
        journeys = []

    def fake_suite(root, **kw):
        seen.update(kw)
        return Suite()
    monkeypatch.setattr(pp, "has_screens", lambda d: True)
    monkeypatch.setattr(pp, "native_dir", lambda d: d)
    monkeypatch.setattr(native_app, "NativeApp", FakeNative)
    monkeypatch.setattr(jv, "extract", lambda *a, **k: Spec())
    monkeypatch.setattr(jv, "emit", lambda *a, **k: None)
    monkeypatch.setattr(jv, "run_journey_suite", fake_suite)
    verify_run._walk_native_journeys(_Svc(), tmp_path, _App(), tmp_path / "f")
    assert seen["frames_dir"] == tmp_path / "f" and seen["target"] == "native"


def test_a_sign_in_the_app_refuses_stops_at_once_instead_of_trying_for_three_minutes():
    """The retry of a journey that had changed its own account's email pressed Sign in for the whole three minutes while the
    page said the password did not match."""
    ts = emitter.DRIVER_SPEC_TS
    block = ts[ts.index('case "login_as"'):ts.index('case "logout"')]
    assert "do not match" in block and "the app refused the sign-in" in block
    assert block.index("refused") < block.index("if (!signedIn)")        # decided inside the loop


def test_an_email_a_journey_changes_for_the_signed_in_person_is_followed_by_the_next_sign_in():
    ts = emitter.DRIVER_SPEC_TS
    assert "JOURNEY_CREDS_FILE" in ts and "rememberEmail(before," in ts
    assert ts.count("rememberEmail(before,") == 3                    # the website's form, the phone app's, and a form the page drew itself
    block = ts[ts.index('case "login_as"'):ts.index('case "logout"')]
    assert "currentEmail(step.email)" in block                       # signs in as the address the account has now
    assert "tried.has(e)" in block                                   # and falls back to the other one, once


def test_the_note_of_changed_emails_is_cleared_when_a_fresh_copy_of_the_data_is_made(tmp_path):
    (tmp_path / "journeys").mkdir()
    note = tmp_path / "journeys" / harness.CREDS_FILE
    note.write_text('{"admin@example.com": "journey@example.com"}')
    harness.reset_test_credentials(tmp_path)
    assert not note.exists()
    harness.reset_test_credentials(tmp_path)                         # nothing to clear: no error


def test_the_run_is_told_where_the_note_is(monkeypatch, tmp_path):
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw["env"])
        raise RuntimeError("stop")
    (tmp_path / "journeys").mkdir()
    (tmp_path / "journeys" / "driver.spec.ts").write_text("x")
    monkeypatch.setattr(harness, "_wait_for_boot", lambda *a, **k: True)
    monkeypatch.setattr(harness.check_browsers, "run", fake_run)
    with pytest.raises(RuntimeError):
        harness.run_journey_suite(tmp_path, base_url="http://x")
    assert seen["JOURNEY_CREDS_FILE"] == str(tmp_path / "journeys" / harness.CREDS_FILE)


def test_a_view_can_be_found_again_by_whose_run_it_is(view):
    owned = live_view.open_view("app-123")
    try:
        assert live_view.active_for("app-123").token == owned.token       # found again from the disk, not the same object
        assert live_view.active_for("someone-else") is None and live_view.active_for("") is None
    finally:
        live_view.close_view(owned)
    assert live_view.active_for("app-123") is None            # gone with the run


def test_a_reloaded_page_is_told_where_the_picture_is(monkeypatch, tmp_path):
    """The stream carried the address once; the run's snapshot says it again, behind the same login."""
    import asyncio
    import uuid
    from routers import blueprint_generate as bg

    class Project:
        id = uuid.uuid4()
        short_id = "app-live-1"

    async def auth(project_id, user, db):
        return Project()
    monkeypatch.setattr(bg, "get_project_with_auth", auth)
    out = tmp_path / "app-live-1"
    out.mkdir()
    monkeypatch.setattr(bg, "_output_dir", lambda project: out)
    monkeypatch.setattr(bg.run_registry, "snapshot", lambda pid: {"active": True, "status": "running"})
    v = live_view.open_view("app-live-1")
    try:
        got = asyncio.run(bg.read_run(Project.id, user=object(), db=object()))
        assert got["live"] == f"/api/live-view/{v.token}" and got["active"] is True
    finally:
        live_view.close_view(v)
    gone = asyncio.run(bg.read_run(Project.id, user=object(), db=object()))
    assert "live" not in gone



# ── two workers (the platform runs `uvicorn --workers 2`) ─────────────────────────────────────────────────────────────

def test_a_view_is_found_by_a_worker_that_did_not_open_it():
    """The worker that walks the journeys is not always the one the person's browser asks: the view lives on disk."""
    import importlib

    v = live_view.open_view("app-two-workers")
    try:
        (v.dir / "now.json").write_text('{"journey":"J","step":"S","n":1,"of":2}')
        other = importlib.reload(live_view)                 # a second process importing the module fresh: no shared memory
        assert not hasattr(other, "_views")                  # nothing is kept in memory
        seen = other.get(v.token)
        assert seen is not None and seen.now()["step"] == "S" and seen.owner == "app-two-workers"
        assert other.active_for("app-two-workers").token == v.token
    finally:
        live_view.close_view(v)
    assert live_view.get(v.token) is None and live_view.active_for("app-two-workers") is None


def test_a_token_that_is_not_one_is_never_made_into_a_path(client):
    for bad in ("../etc", "..%2F..%2Fx", "a/b", "short", "x" * 200, ""):
        assert live_view.get(bad) is None
    assert client.get("/api/live-view/not-a-real-token-at-all-0000/now").status_code == 404
