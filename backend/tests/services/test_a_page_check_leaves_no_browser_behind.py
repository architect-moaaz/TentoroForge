"""A page check never fills the host with browsers (forge-v3, 2026-12-29).

Three checks' browsers held 6.7 GB in 185 processes: a control that opened a
new tab left it open until the whole check was over. The kernel killed a
backend worker, the person's turn died with it, and the check's own script
went on alone afterwards."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from services import check_browsers, dev_servers
from services.blueprint import page_review

posix = pytest.mark.skipif(os.name == "nt", reason="process groups are POSIX")


@pytest.fixture(autouse=True)
def own_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(dev_servers, "DIR", tmp_path / "servers")
    monkeypatch.setattr(dev_servers, "memory_mb", lambda: None)


def _state(pid: int) -> str:
    if Path("/proc").is_dir():                     # the platform's image has no `ps`
        try:
            return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except (OSError, IndexError):
            return ""
    return subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()


def _gone(pid: int, within: float = 5) -> bool:
    end = time.monotonic() + within
    while time.monotonic() < end:
        # A child this test left unreaped is a zombie, which is gone.
        state = _state(pid)
        if not state or state.startswith("Z"):
            return True
        time.sleep(0.1)
    return False


#: Starts a child of its own, says its number, then waits.
PARENT = ("import subprocess,sys,time;c=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
          "open(sys.argv[1],'w').write(str(c.pid));time.sleep(60)")


# ── what is started is ended ────────────────────────────────────────────────

def test_a_script_that_finishes_gives_its_output_and_its_place(tmp_path):
    done = check_browsers.run([sys.executable, "-c", "print('é')"], cwd=tmp_path, timeout=20, encoding="utf-8")
    assert (done.returncode, done.stdout.strip()) == (0, "é")
    assert not list(dev_servers.DIR.glob("*.json")), "nothing is left written down"


@posix
def test_a_script_that_is_late_is_ended_with_all_it_started(tmp_path):
    note = tmp_path / "child"
    with pytest.raises(subprocess.TimeoutExpired):
        check_browsers.run([sys.executable, "-c", PARENT, str(note)], cwd=tmp_path, timeout=3)
    assert _gone(int(note.read_text()))
    assert not list(dev_servers.DIR.glob("*.json"))
    place = dev_servers.TrialSlot(slots=1, name="browser-slot", wait_s=0)
    assert place.acquire() == 0, "its place is free again"
    place.release()


@posix
def test_a_script_whose_worker_died_is_ended_by_another_worker(tmp_path):
    note = tmp_path / "child"
    worker = subprocess.Popen(
        [sys.executable, "-c",
         "import sys;from pathlib import Path;from services import check_browsers,dev_servers;"
         "dev_servers.DIR=Path(sys.argv[1]);dev_servers.memory_mb=lambda:None;"
         "check_browsers.run([sys.executable,'-c',sys.argv[2],sys.argv[3]],cwd='.',timeout=60)",
         str(dev_servers.DIR), PARENT, str(note)], cwd=Path(__file__).resolve().parents[2])
    end = time.monotonic() + 20
    while not (note.exists() and note.read_text()) and time.monotonic() < end:
        time.sleep(0.1)
    child = int(note.read_text())
    assert dev_servers.reap() == [], "a live worker's browser is never touched"
    worker.kill()
    worker.wait()
    assert [line.split(":")[1].strip() for line in dev_servers.reap()] == ["the process that started it is gone"]
    assert _gone(child)


# ── how many, and when ──────────────────────────────────────────────────────

def test_only_so_many_browsers_run_at_once(tmp_path, monkeypatch):
    monkeypatch.setattr(check_browsers, "MAX_BROWSERS", 2)
    log = tmp_path / "log"
    code = ("import sys,time;f=open(sys.argv[1],'a');f.write('+');f.flush();time.sleep(1);f.write('-');f.flush()")
    each = [threading.Thread(target=check_browsers.run, args=([sys.executable, "-c", code, str(log)],),
                             kwargs={"cwd": tmp_path, "timeout": 30}) for _ in range(4)]
    [t.start() for t in each]
    [t.join() for t in each]
    now = most = 0
    for c in log.read_text():
        now += 1 if c == "+" else -1
        most = max(most, now)
    assert log.read_text().count("+") == 4 and most == 2


def test_browsers_and_app_servers_are_counted_apart():
    server = dev_servers.TrialSlot(slots=1, wait_s=0)
    browser = dev_servers.TrialSlot(slots=1, wait_s=0, name="browser-slot")
    assert server.acquire() == browser.acquire() == 0, "a check's browser never waits for the check's own server"
    server.release(); browser.release()


def test_a_check_waits_until_memory_is_free(monkeypatch):
    free = iter([(500, 16000), (500, 16000), (9000, 16000)])
    slept: list[float] = []
    monkeypatch.setattr(dev_servers, "memory_mb", lambda: next(free))
    monkeypatch.setattr(dev_servers.time, "sleep", slept.append)
    told: list = []
    place = dev_servers.TrialSlot(slots=1, wait_s=60, need_mb=1024, on_wait=lambda n, s: told.append(n))
    assert place.acquire() == 0 and len(slept) == 2 and told == [1]
    place.release()


def test_a_check_that_memory_never_came_for_says_so_and_gives_its_place_back(monkeypatch):
    monkeypatch.setattr(dev_servers, "memory_mb", lambda: (450, 16000))
    with pytest.raises(dev_servers.SlotUnavailable, match=r"short of memory \(450 MB free\)"):
        dev_servers.TrialSlot(slots=1, wait_s=0, need_mb=1024).acquire()
    after = dev_servers.TrialSlot(slots=1, wait_s=0, need_mb=0)
    assert after.acquire() == 0
    after.release()


def test_a_small_machine_can_still_check_its_apps(monkeypatch):
    monkeypatch.setattr(dev_servers, "memory_mb", lambda: (900, 4000))
    assert dev_servers.short_of_memory(2048) is None, "it never asks for more than its share of the machine"
    monkeypatch.setattr(dev_servers, "memory_mb", lambda: (500, 4000))
    assert dev_servers.short_of_memory(2048) == 500


def test_no_browser_is_the_checks_fault_never_the_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(page_review, "_playwright_modules", lambda: tmp_path)
    monkeypatch.setattr(page_review, "_link_node_modules", lambda modules, link: link.mkdir())
    app = type("A", (), {"base": "http://127.0.0.1:1"})()

    def fails(exc):
        def run(*a, **k):
            raise exc
        monkeypatch.setattr(check_browsers, "run", run)
        with pytest.raises(page_review.ReviewUnavailable) as said:
            page_review.run_shots(app, [], tmp_path / "out")
        return str(said.value)

    assert "short of memory" in fails(check_browsers.BrowserUnavailable("the machine was short of memory"))
    assert "had not finished" in fails(subprocess.TimeoutExpired("node", 1))


# ── the tabs an app opens, in a real browser ────────────────────────────────

PAGE = """<!doctype html><main><h1>%s</h1>
<a href="/doc/1" target="_blank">Document</a> <a href="/doc/2" target="_blank" rel="noopener">Quiet document</a>
<a href="/gone" target="_blank">Missing</a> <button type="button" onclick="window.open('/chain')">Print</button>
%s</main>"""
DEAD = '<p><button type="button" onclick="void 0">Dead</button></p>'


class _App(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        kind, body, code = "application/json", "{}", 200
        if self.path.startswith("/api/auth/csrf"):
            body = '{"csrfToken":"x"}'
        elif self.path.startswith("/api/auth/session"):
            body = '{"user":{"email":"a@example.com"}}'
        elif not self.path.startswith("/api/"):
            kind, body = "text/html", PAGE % (self.path, DEAD if self.path == "/b" else "")
            if self.path == "/gone":
                code = 404
            if self.path == "/chain":
                body = "<!doctype html><script>window.open('/doc/3')</script>chain"
        data = body.encode()
        self.send_response(code)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("content-length") or 0))
        self.do_GET()

    def log_message(self, *a):
        pass


def test_every_tab_a_page_opens_is_closed_and_read_as_working(tmp_path, monkeypatch):
    try:
        page_review._playwright_modules()
    except page_review.ReviewUnavailable as exc:
        pytest.skip(str(exc))
    # The script says how many tabs are open each time it is done with a page.
    real = page_review._SHOTS.read_text()
    counted = real.replace("  await closeLeft();", "  process.stderr.write(`open ${browser.contexts()"
                           ".flatMap((c) => c.pages()).length}\\n`);\n  await closeLeft();")
    assert counted != real
    script = tmp_path / "counted.mjs"
    script.write_text(counted)
    monkeypatch.setattr(page_review, "_SHOTS", script)
    ran: list[subprocess.CompletedProcess] = []
    run = check_browsers.run
    monkeypatch.setattr(check_browsers, "run", lambda *a, **k: ran.append(run(*a, **k)) or ran[-1])

    server = ThreadingHTTPServer(("127.0.0.1", 0), _App)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        app = type("A", (), {"base": f"http://127.0.0.1:{server.server_port}", "root": tmp_path})()
        shots = page_review.run_shots(app, [{"id": "a", "route": "/a"}, {"id": "b", "route": "/b"}],
                                      tmp_path / "out", states=False)
    except page_review.ReviewUnavailable as exc:
        if "install" in str(exc) or "Executable" in str(exc):
            pytest.skip("no browser on this machine")
        raise
    finally:
        server.shutdown()
    assert ran[0].stderr.split() == ["open", "0", "open", "0"], "no tab outlives the press that opened it"
    for shot in shots:
        did = {c["label"]: c["outcome"] for c in shot["controls"]}
        assert did == {"Document": "navigated", "Quiet document": "navigated", "Missing": "broken-link",
                       "Print": "navigated", **({"Dead": "nothing"} if shot["id"] == "b" else {})}, json.dumps(shot["controls"])
