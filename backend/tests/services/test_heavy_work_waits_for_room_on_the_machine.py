"""One person's work can slow down, but never take the machine (2026-12-29).

A host with no swap froze for half an hour, every app on it down: check browsers and a check server growing past
its ceiling filled it, and the kernel acted too late. The checks' own browsers are capped and closed
(`test_a_page_check_leaves_no_browser_behind.py`). Here, the rest:

* memory is read under the backend container's own limit too, not only the machine's;
* every browser started from Python takes one of the same places as the checks' browsers;
* `next build`, the build's boot check, a journey's app and a Preview wait for room before they start;
* a guard ends work, the least harmful first, before the machine fills;
* the backend container has a memory limit of its own.
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from services import check_browsers, dev_servers, memory_guard

BACKEND = Path(__file__).resolve().parents[2]
GB = 1024 ** 3


@pytest.fixture
def places(tmp_path, monkeypatch):
    monkeypatch.setattr(dev_servers, "DIR", tmp_path / "servers")
    monkeypatch.setattr(dev_servers, "memory_mb", lambda: None)
    return tmp_path / "servers"


# --------------------------------------------------------------------------- what is free


def _meminfo(path: Path, available_mb: int, total_mb: int = 16000) -> None:
    path.write_text(f"MemTotal: {total_mb * 1024} kB\nMemFree: 100 kB\nMemAvailable: {available_mb * 1024} kB\n")


def test_free_memory_is_the_tighter_of_the_machine_and_the_backend_container(tmp_path, monkeypatch):
    meminfo, cg = tmp_path / "meminfo", tmp_path / "cgroup"
    monkeypatch.setattr(dev_servers, "MEMINFO", meminfo)
    monkeypatch.setattr(dev_servers, "CGROUP", cg)
    _meminfo(meminfo, 9000)
    assert dev_servers.memory_mb() == (9000, 16000), "no container limit: the machine's figures"

    cg.mkdir()
    (cg / "memory.max").write_text(str(12 * GB))
    (cg / "memory.current").write_text(str(11 * GB))
    (cg / "memory.stat").write_text(f"anon {9 * GB}\nactive_file {GB}\ninactive_file {GB}\n")
    # 11 GB held, of which the kernel can drop the inactive cache (1 GB) and half the active one (0.5 GB):
    # 9.5 GB really held under a 12 GB limit leaves 2.5 GB, tighter than the machine's 9 GB.
    assert dev_servers.memory_mb() == (2560, 12 * 1024)

    (cg / "memory.max").write_text("max\n")
    assert dev_servers.memory_mb() == (9000, 16000), "a container without a limit leaves the machine's figures"


def test_a_cgroup_v1_container_limit_is_read_too(tmp_path, monkeypatch):
    v1 = tmp_path / "cgroup" / "memory"
    v1.mkdir(parents=True)
    monkeypatch.setattr(dev_servers, "MEMINFO", tmp_path / "none")
    monkeypatch.setattr(dev_servers, "CGROUP", tmp_path / "cgroup")
    (v1 / "memory.limit_in_bytes").write_text(str(8 * GB))
    (v1 / "memory.usage_in_bytes").write_text(str(7 * GB))
    (v1 / "memory.stat").write_text(f"total_inactive_file {GB}\ntotal_active_file 0\n")
    assert dev_servers.memory_mb() == (2048, 8192)
    (v1 / "memory.limit_in_bytes").write_text(str(1 << 62))
    assert dev_servers.memory_mb() is None, "v1's 'no limit' is a huge number, and nothing else could be read"


def test_work_without_a_place_of_its_own_waits_for_room(places, monkeypatch):
    seen = iter([(900, 16000), (900, 16000), (5000, 16000)])
    monkeypatch.setattr(dev_servers, "memory_mb", lambda: next(seen))
    monkeypatch.setattr(dev_servers.time, "sleep", lambda s: None)
    dev_servers.wait_for_memory(2048, wait_s=60, what="a Preview")       # waited twice, then went ahead

    monkeypatch.setattr(dev_servers, "memory_mb", lambda: (900, 16000))
    with pytest.raises(dev_servers.SlotUnavailable, match=r"short of memory \(900 MB free\).*a Preview waited"):
        dev_servers.wait_for_memory(2048, wait_s=0, what="a Preview")


# --------------------------------------------------------------------------- browsers started from Python


class _Browser:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class _AsyncBrowser(_Browser):
    async def close(self):
        self.closed = True


class _Chromium:
    def __init__(self, fail: bool = False, is_async: bool = False):
        self.fail, self.is_async, self.kwargs, self.made = fail, is_async, None, []

    def launch(self, **kwargs):
        self.kwargs = kwargs
        if self.fail:
            raise RuntimeError("no browser here")
        browser = _AsyncBrowser() if self.is_async else _Browser()
        self.made.append(browser)
        if self.is_async:
            async def ready():
                return browser
            return ready()
        return browser


class _Playwright:
    def __init__(self, **kw):
        self.chromium = _Chromium(**kw)


def _taken(folder: Path, name: str = "light-browser-slot", places: int | None = None) -> int:
    held = 0
    for i in range(places or check_browsers.MAX_LIGHT_BROWSERS):
        path = folder / f"{name}-{i}.lock"
        if path.exists():
            with open(path, "a+") as fh:
                if dev_servers._try_lock(fh):
                    dev_servers._unlock(fh)
                else:
                    held += 1
    return held


def test_a_browser_holds_its_place_for_its_block_and_gives_it_back_however_it_ends(places, monkeypatch):
    monkeypatch.setattr(check_browsers, "MAX_LIGHT_BROWSERS", 1)
    pw = _Playwright()
    with check_browsers.opened_sync(pw, headless=True) as browser:
        assert pw.chromium.kwargs == {"headless": True}
        assert _taken(places) == 1
    assert browser.closed and _taken(places) == 0, "closed, and its place given back"

    with pytest.raises(ValueError):
        with check_browsers.opened_sync(_Playwright()):
            raise ValueError("the page broke")
    assert _taken(places) == 0, "an error in the block gives the place back too"

    async def errs():
        async with check_browsers.opened(_Playwright(is_async=True)):
            raise ValueError("the page broke")
    with pytest.raises(ValueError):
        asyncio.run(errs())
    assert _taken(places) == 0


def test_a_cancelled_turn_gives_its_browser_place_back(places, monkeypatch):
    monkeypatch.setattr(check_browsers, "MAX_LIGHT_BROWSERS", 1)

    async def cancelled_while_running():
        async def look():
            async with check_browsers.opened(_Playwright(is_async=True)):
                await asyncio.sleep(30)
        task = asyncio.create_task(look())
        await asyncio.sleep(0.3)
        assert _taken(places) == 1
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(cancelled_while_running())
    assert _taken(places) == 0

    holder = dev_servers.TrialSlot(slots=1, name="light-browser-slot", need_mb=0)
    holder.acquire()

    async def cancelled_while_waiting():
        task = asyncio.create_task(check_browsers.opened(_Playwright(is_async=True), wait_s=5).__aenter__())
        await asyncio.sleep(0.3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        holder.release()                     # the place frees while the cancelled wait is still asking for it
        await asyncio.sleep(2.5)
    asyncio.run(cancelled_while_waiting())
    assert _taken(places) == 0, "the place a cancelled wait got afterwards is given back at once"


def test_a_browser_that_would_not_start_holds_nothing(places, monkeypatch):
    with pytest.raises(RuntimeError, match="no browser here"):
        with check_browsers.opened_sync(_Playwright(fail=True)):
            pass
    assert _taken(places) == 0


def test_a_one_look_browser_never_queues_behind_the_check_scripts(places, monkeypatch):
    monkeypatch.setattr(check_browsers, "MAX_BROWSERS", 1)
    monkeypatch.setattr(check_browsers, "MAX_LIGHT_BROWSERS", 1)
    script = dev_servers.TrialSlot(slots=1, name="browser-slot", need_mb=0)
    script.acquire()                           # a page check's script holds every check place for minutes
    with check_browsers.opened_sync(_Playwright()) as browser:
        assert browser is not None, "an export, a picture or a web read has places of its own"
        started = time.monotonic()
        with pytest.raises(check_browsers.BrowserUnavailable, match="The machine is busy .* Try again in a minute"):
            with check_browsers.opened_sync(_Playwright(), wait_s=0.3):
                pass
        assert time.monotonic() - started < 5, "a short wait, then a plain answer"
    script.release()
    assert check_browsers.LIGHT_WAIT_S <= 60


def test_every_browser_the_platform_starts_takes_a_place():
    sources = [p for top in ("services", "routers") for p in (BACKEND / top).rglob("*.py")]
    direct = sorted(str(p.relative_to(BACKEND)) for p in sources
                    if ".chromium.launch(" in p.read_text() and p.name != "check_browsers.py")
    assert direct == [], f"a browser started outside `check_browsers.opened`: {direct}"


# --------------------------------------------------------------------------- builds and servers


def test_a_build_takes_a_place_and_a_busy_machine_is_not_the_apps_fault(places, monkeypatch):
    from services.blueprint import assembly
    monkeypatch.setattr(dev_servers, "MAX_BUILDS", 1)
    ran: list[str] = []

    class _Done:
        returncode, stdout, stderr = 0, "", ""
    monkeypatch.setattr("subprocess.run", lambda cmd, **kw: ran.append(cmd[-1]) or _Done())
    assembly._run_step("install", ["npm", "install"], root=places, timeout=5, env={})
    assembly._run_step("build", ["npm", "run", "build"], root=places, timeout=5, env={})
    assert ran == ["install", "build"]

    holder = dev_servers.TrialSlot(slots=1, name="build-slot", need_mb=0)
    holder.acquire()
    assert dev_servers.BUILD_ROOM_WAIT_S >= 3600, "a build that has paid for its model work waits, it is not lost"
    monkeypatch.setattr(dev_servers, "BUILD_ROOM_WAIT_S", 0.2)
    with pytest.raises(dev_servers.SlotUnavailable, match="apps were already being built") as raised:
        assembly._run_step("build", ["npm", "run", "build"], root=places, timeout=5, env={})
    assert not isinstance(raised.value, assembly.BuildFailed), "a BuildFailed would send the code to be repaired"
    holder.release()


def test_the_boot_check_waits_for_room_and_a_busy_machine_is_not_a_boot_failure(places, monkeypatch, tmp_path):
    from services.blueprint import assembly
    monkeypatch.setattr(dev_servers, "memory_mb", lambda: (500, 16000))
    monkeypatch.setattr(dev_servers, "BUILD_ROOM_WAIT_S", 0)
    monkeypatch.setattr("subprocess.Popen", lambda *a, **kw: pytest.fail("no server starts on a full machine"))
    with pytest.raises(dev_servers.SlotUnavailable) as raised:
        assembly.verify_boot(tmp_path)
    assert not isinstance(raised.value, assembly.BootFailed)


def test_a_busy_machine_ends_the_build_step_saying_so_and_is_never_repaired(monkeypatch):
    """What the build does when its step waited out: the node is a classified failure whose reason names the machine,
    not a `BuildFailed` (which `build_repair` answers by rewriting the app)."""
    from services.blueprint import assembly, orchestrator

    def busy(spec):
        raise dev_servers.SlotUnavailable("the machine was short of memory (700 MB free) for the whole 3600s "
                                          "the boot check waited")
    outcome = orchestrator._call(busy, None)
    assert isinstance(outcome, dev_servers.SlotUnavailable) and not isinstance(outcome, assembly.BuildFailed)
    assert orchestrator._reason(outcome).startswith("SlotUnavailable: the machine was short of memory")
    repair = (BACKEND / "services/blueprint/build_repair.py").read_text()
    assert "SlotUnavailable" not in repair, "nothing in the repair loop catches a busy machine to repair it"


def test_a_check_server_started_again_waits_for_room_first(monkeypatch, tmp_path):
    from services.blueprint import page_review
    app = page_review.RunningApp(tmp_path)
    app.clone = ("db", "name", "postgresql://x")
    monkeypatch.setattr(dev_servers, "memory_mb", lambda: (500, 16000))
    monkeypatch.setattr(dev_servers, "SLOT_WAIT_S", 0)
    monkeypatch.setattr(page_review.subprocess, "Popen", lambda *a, **kw: pytest.fail("not on a full machine"))
    app.generation = 1                          # it ran once; the guard ended it, or it grew too big
    with pytest.raises(page_review.ReviewUnavailable, match="short of memory .* a check server's restart waited"):
        app._start_server()


def test_every_dev_server_waits_for_room_before_it_starts():
    for path, starts in (("preview.py", 2), ("services/preview_manager.py", 2), ("services/blueprint/assembly.py", 1),
                         ("services/journey_verifier/boot.py", 1)):
        text = (BACKEND / path).read_text()
        assert text.count("wait_for_memory") >= starts, f"{path}: each dev server it starts waits for room"


# --------------------------------------------------------------------------- the guard


def _record(folder: Path, pgid: int, kind: str, *, used: float = 0, at: float = 0, root: str = "") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    import json
    path = folder / f"{pgid}.json"
    path.write_text(json.dumps({"pgid": pgid, "kind": kind, "root": root or f"/apps/{pgid}", "at": at}))
    import os
    os.utime(path, (used, used))


def test_the_guard_ends_previews_then_check_browsers_then_the_largest_server(places, monkeypatch):
    _record(places, 11, "preview", used=100)
    _record(places, 12, "preview", used=900)
    _record(places, 21, "browser", at=10)
    _record(places, 22, "browser", at=20)
    _record(places, 31, "review")
    _record(places, 32, "boot-check")
    _record(places, 40, "review")                   # its group is gone: never touched
    monkeypatch.setattr(dev_servers, "_gone", lambda rec: rec["pgid"] == 40)
    monkeypatch.setattr(dev_servers, "group_rss_mb", lambda pgid: {31: 1000, 32: 4000}.get(pgid, 0))
    ended: list[int] = []

    def end(path, rec, why):
        assert "only 600 MB of memory was free" in why
        ended.append(rec["pgid"])
        path.unlink()
    monkeypatch.setattr(dev_servers, "_end", end)
    frees = iter([600] * 6 + [9000])
    monkeypatch.setattr(dev_servers, "memory_mb", lambda: (next(frees), 16000))
    said = memory_guard.shed(settle_s=0, most=10)
    assert ended == [11, 12, 22, 21, 32, 31], \
        "the Preview opened least recently, then the youngest check browser, then the largest server"
    assert len(said) == 6 and said[0].startswith("the Preview of /apps/11")


def test_the_guard_leaves_a_machine_with_room_alone(places, monkeypatch):
    _record(places, 11, "preview")
    monkeypatch.setattr(dev_servers, "_gone", lambda rec: False)
    monkeypatch.setattr(dev_servers, "_end", lambda *a: pytest.fail("nothing is ended"))
    monkeypatch.setattr(dev_servers, "memory_mb", lambda: (1700, 16000))
    assert memory_guard.shed() == [], "low, but above the guard's line: the door holds new work back instead"
    monkeypatch.setattr(dev_servers, "memory_mb", lambda: None)
    assert memory_guard.shed() == [], "a figure it cannot read is never a reason to end anything"


def test_the_guards_line_grows_with_the_machine(monkeypatch):
    monkeypatch.delenv("FORGE_MEMORY_GUARD_MB", raising=False)
    monkeypatch.setattr(dev_servers, "TRIAL_FREE_MB", 2048)
    assert memory_guard.critical_mb(16 * 1024) == 1536
    assert memory_guard.critical_mb(12 * 1024) == 1382, "a 12 GB container: three quarters of its 15 %"
    assert memory_guard.critical_mb(768) == 86, "a small one is not emptied for having little"
    for total in (768, 4096, 12 * 1024, 64 * 1024):
        door = min(dev_servers.TRIAL_FREE_MB, int(total * dev_servers.FREE_SHARE))
        assert memory_guard.critical_mb(total) < door, "work waits for more than the guard's line: the door acts first"
    monkeypatch.setenv("FORGE_MEMORY_GUARD_MB", "3000")
    assert memory_guard.critical_mb(12 * 1024) == 3000


def test_one_worker_guards_and_another_takes_over_when_it_ends(places, monkeypatch):
    looks: list[str] = []
    monkeypatch.setattr(memory_guard, "shed", lambda: looks.append("look") or [])
    first, second = {}, {}
    memory_guard.look(first)
    memory_guard.look(second)
    assert looks == ["look"], "the second worker does not act while the first guards"
    first["fh"].close()                       # the first worker ends: the kernel lets go of its lock
    memory_guard.look(second)
    assert looks == ["look", "look"]
    second["fh"].close()


def test_a_real_process_group_is_ended_and_its_record_removed(places, monkeypatch):
    import subprocess
    import sys
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        dev_servers.track(proc.pid, port=0, root="/apps/real", kind="browser")
        assert (places / f"{proc.pid}.json").exists()
        frees = iter([500, 9000])
        monkeypatch.setattr(dev_servers, "memory_mb", lambda: (next(frees), 16000))
        assert memory_guard.shed(settle_s=0) == ["the youngest check browser, for /apps/real"]
        proc.wait(timeout=10)
        assert not (places / f"{proc.pid}.json").exists()
    finally:
        if proc.poll() is None:
            proc.kill()


# --------------------------------------------------------------------------- the deployment


def test_the_guard_runs_in_every_worker():
    assert "asyncio.create_task(memory_guard.guard_forever())" in (BACKEND / "main.py").read_text()


def test_the_backend_container_can_never_take_the_whole_machine():
    compose = (BACKEND.parent / "docker-compose.prod.yml").read_text()
    backend = compose.split("\n  backend:\n", 1)[1].split("\n  forge-verify:", 1)[0]
    assert "mem_limit: ${FORGE_BACKEND_MEMORY:-12g}" in backend
