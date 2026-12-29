"""A heal changes only its own lines, and takes back only its own lines.

An app's folder is not its last commit: a person's edit not yet committed, a
file git has never seen, must be exactly as they were after any heal: applied,
not proven, asked about, crashed, or stopped halfway. The commit carries only
the heal's lines; an undo leaves a later edit nobody committed. A copy the
proof runs on is the app as it is on disk, and it reaches nothing outside.
"""
import asyncio
import contextvars
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from services.learning import events, guard, heal, proof

FILE = "app/src/lib/orders.ts"
BUILT = "export const total = BUG;\n// one\n// two\n// three\n// four\n// five\n// six\n// end\n"
FIXED = BUILT.replace("BUG", "order?.total ?? 0")


def _git(cwd, *args) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def _app(root: Path, name: str = "shop") -> Path:
    out = root / name
    (out / "app" / "src" / "lib").mkdir(parents=True)
    (out / FILE).write_text(BUILT)
    _git(out, "init", "-q")
    _git(out, "config", "user.email", "t@example.com")
    _git(out, "config", "user.name", "t")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "built")
    return out


def _state(out: Path) -> dict:
    """Every file of the app but git's and Forge's own records, as bytes, mode and time."""
    seen = {}
    for p in sorted(out.rglob("*")):
        if {".git", ".forge"} & set(p.relative_to(out).parts) or not p.is_file():
            continue
        st = p.stat()
        seen[str(p.relative_to(out))] = (p.read_bytes(), st.st_mode, st.st_mtime_ns)
    return seen


class _Runner(proof.CopyRunner):
    """The real copy; the failing action fails while the copied file still says BUG."""

    def act(self, action):
        bug = "BUG" in (self.dir / FILE).read_text()
        return bug, ("HTTP 500 the step failed" if bug else "HTTP 200 finished")

    def typecheck(self, files):
        return []

    def statements(self, items):
        return {i["id"]: {"passed": True} for i in items}


class _NeverFixed(_Runner):
    def act(self, action):
        return True, "HTTP 500 the step failed"


async def _project(auth_client, org_id, out: Path):
    from database import async_session
    from models.project import Project
    from models.runtime_exception import RuntimeException, RuntimeExceptionKind

    resp = await auth_client.post(f"/api/orgs/{org_id}/projects", json={"name": f"Keep {out.name}"})
    pid = uuid.UUID(resp.json()["id"])
    async with async_session() as db:
        project = await db.get(Project, pid)
        project.output_dir = str(out)
        exc = RuntimeException(project_id=pid, kind=RuntimeExceptionKind.workflow,
                               message="Cannot read properties of undefined (reading 'total')",
                               workflow_id="FLOW-1", source_file=FILE, dedup_key=uuid.uuid4().hex[:16])
        db.add(exc)
        await db.commit()
        return pid, exc.id


@pytest.fixture
def smith(monkeypatch):
    """Smith's turn writes into the live app, as the real loop does; what it writes is set per test."""

    def turn(project_id, output_dir, prompt, **kw):
        contextvars.Context().run(smith.before, Path(output_dir))  # someone else, while the heal runs
        for rel, text in smith.writes.items():
            p = Path(output_dir) / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        contextvars.Context().run(smith.after, Path(output_dir))
        if smith.crash:
            raise RuntimeError("Smith stopped halfway")
        return {"edited_paths": list(smith.writes), "answer": "Read the total once the order has loaded.",
                **({"question": "Which total did you mean?"} if smith.asks else {})}

    smith.writes, smith.crash, smith.asks = {FILE: FIXED}, False, False
    smith.before = smith.after = lambda out: None
    monkeypatch.setattr("services.smith4.platform.smith_result", turn)
    monkeypatch.setattr("services.post_generate_fixes.apply_post_generate_fixes", lambda out: None)
    monkeypatch.setattr(heal, "RUNNER_FACTORY", _Runner)
    return smith


async def _heal(pid):
    from services import self_healing as sh

    return await sh._heal_application(pid)


# ── the heal's own lines, and nobody else's ────────────────────────────────


@pytest.mark.asyncio
async def test_an_earlier_hand_edit_in_the_same_file_stays_and_is_not_committed(test_db, auth_client, org_id,
                                                                                 tmp_path, smith):
    out = _app(tmp_path)
    hand = BUILT.replace("// end", "// end, as the owner left it")
    (out / FILE).write_text(hand)
    smith.writes = {FILE: hand.replace("BUG", "order?.total ?? 0")}
    pid, _ = await _project(auth_client, org_id, out)

    assert (await _heal(pid))["status"] == "resolved"
    assert (out / FILE).read_text() == hand.replace("BUG", "order?.total ?? 0")
    committed = _git(out, "show", f"HEAD:{FILE}")
    assert committed == FIXED, "the commit holds the heal's line and not the owner's"
    assert "as the owner left it" in _git(out, "diff", "--", FILE), "the owner's line is still theirs to commit"
    assert _git(out, "diff", "--cached") == ""


@pytest.mark.asyncio
async def test_a_hand_edit_in_the_same_lines_means_nothing_is_applied_and_nothing_is_lost(test_db, auth_client,
                                                                                          org_id, tmp_path, smith):
    out = _app(tmp_path)
    hand = BUILT.replace("BUG;", "BUG; // the owner was here")
    (out / FILE).write_text(hand)
    smith.writes = {FILE: hand.replace("BUG", "order?.total ?? 0")}
    pid, exc_id = await _project(auth_client, org_id, out)
    before, head = _state(out), _git(out, "rev-parse", "HEAD")

    result = await _heal(pid)
    assert _state(out) == before and _git(out, "rev-parse", "HEAD") == head
    assert result["status"] != "resolved"


@pytest.mark.asyncio
async def test_a_file_git_has_never_seen_is_never_deleted(test_db, auth_client, org_id, tmp_path, smith):
    out = _app(tmp_path)
    (out / "app" / "src" / "middleware.ts").write_text("export const guard = 'not in git';\n")
    (out / "app" / "src" / "api").mkdir()
    (out / "app" / "src" / "api" / "read.ts").write_text("export const read = 1;\n")
    smith.writes = {"app/src/middleware.ts": "export const guard = 'changed by the heal';\n", FILE: FIXED}
    pid, _ = await _project(auth_client, org_id, out)
    before = _state(out)

    result = await _heal(pid)
    # The untracked file cannot be committed on its own, so nothing is applied, and both are as they were.
    assert result["status"] != "resolved"
    assert _state(out) == before
    from database import async_session
    from models.runtime_exception import RuntimeException

    async with async_session() as db:
        row = (await db.execute(__import__("sqlalchemy").select(RuntimeException).where(
            RuntimeException.project_id == pid))).scalars().first()
        assert "app/src/middleware.ts has never been committed" in (row.resolution_summary or "")


@pytest.mark.asyncio
async def test_untracked_work_beside_the_fix_stays_and_the_proof_sees_it(test_db, auth_client, org_id, tmp_path,
                                                                        smith, monkeypatch):
    out = _app(tmp_path)
    (out / "app" / "src" / "api").mkdir()
    (out / "app" / "src" / "api" / "read.ts").write_text("export const read = 1;\n")
    seen_on_copy = []

    class _Looks(_Runner):
        def act(self, action):
            seen_on_copy.append((self.dir / "app/src/api/read.ts").exists())
            return super().act(action)

    monkeypatch.setattr(heal, "RUNNER_FACTORY", _Looks)
    pid, _ = await _project(auth_client, org_id, out)

    assert (await _heal(pid))["status"] == "resolved"
    assert (out / "app/src/api/read.ts").read_text() == "export const read = 1;\n"
    assert "?? app/src/api/read.ts" in _git(out, "status", "--porcelain", "-uall")
    assert seen_on_copy and all(seen_on_copy), "the copy is the app as it is on disk"
    assert _git(out, "show", "--name-only", "--format=", "HEAD").split() == [FILE]


@pytest.mark.asyncio
async def test_a_file_smith_creates_is_committed_with_the_fix_and_removed_when_not_proven(test_db, auth_client,
                                                                                         org_id, tmp_path, smith,
                                                                                         monkeypatch):
    out = _app(tmp_path)
    smith.writes = {FILE: FIXED, "app/src/lib/guards/total.ts": "export const safe = 1;\n"}
    pid, _ = await _project(auth_client, org_id, out)
    assert (await _heal(pid))["status"] == "resolved"
    assert sorted(_git(out, "show", "--name-only", "--format=", "HEAD").split()) == sorted([
        FILE, "app/src/lib/guards/total.ts"])

    other = _app(tmp_path, "other")
    monkeypatch.setattr(heal, "RUNNER_FACTORY", _NeverFixed)
    pid2, _ = await _project(auth_client, org_id, other)
    before = _state(other)
    await _heal(pid2)
    assert _state(other) == before
    assert not (other / "app/src/lib/guards").exists(), "a folder only the heal made goes with its file"


@pytest.mark.asyncio
async def test_a_failed_proof_leaves_every_file_byte_for_byte(test_db, auth_client, org_id, tmp_path, smith,
                                                              monkeypatch):
    out = _app(tmp_path)
    (out / FILE).write_text(BUILT + "// uncommitted\n")
    (out / "notes.md").write_text("not in git\n")
    smith.writes = {FILE: FIXED, "notes.md": "rewritten\n"}
    monkeypatch.setattr(heal, "RUNNER_FACTORY", _NeverFixed)
    pid, _ = await _project(auth_client, org_id, out)
    before, head = _state(out), _git(out, "rev-parse", "HEAD")

    result = await _heal(pid)
    assert result["status"] != "resolved"
    assert _state(out) == before and _git(out, "rev-parse", "HEAD") == head


@pytest.mark.asyncio
async def test_smith_asking_instead_puts_everything_back(test_db, auth_client, org_id, tmp_path, smith):
    out = _app(tmp_path)
    (out / "notes.md").write_text("not in git\n")
    smith.writes, smith.asks = {FILE: FIXED, "notes.md": "rewritten\n", "app/new.ts": "x\n"}, True
    pid, _ = await _project(auth_client, org_id, out)
    before = _state(out)
    await _heal(pid)
    assert _state(out) == before


@pytest.mark.asyncio
async def test_smith_crashing_halfway_puts_everything_back(test_db, auth_client, org_id, tmp_path, smith):
    out = _app(tmp_path)
    (out / "notes.md").write_text("not in git\n")
    smith.writes, smith.crash = {FILE: FIXED, "notes.md": "half written\n"}, True
    pid, _ = await _project(auth_client, org_id, out)
    before = _state(out)
    await _heal(pid)
    assert _state(out) == before
    assert not guard.home().exists() or not any(guard.home().iterdir()), "no copy is left behind"


# ── a backend that stopped ─────────────────────────────────────────────────


def test_a_heal_the_backend_stopped_in_is_put_back_on_the_next_start(tmp_path):
    out = _app(tmp_path)
    (out / "notes.md").write_text("not in git\n")
    before = _state(out)
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        (out / FILE).write_text(FIXED)
        (out / "notes.md").write_text("half written\n")
        (out / "app" / "made.ts").write_text("x\n")
    kept.close(keep=True)  # the process stopped: its lock is gone, its copy is not

    done = guard.recover()
    assert done["guards"] == 1 and done["files"] == 3
    assert _state(out) == before
    spare = events.home() / "interrupted" / kept.id
    assert (spare / "notes.md").read_text() == "half written\n", "what was put back over is kept, not lost"


def test_a_heal_still_running_is_left_alone(tmp_path):
    out = _app(tmp_path)
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        (out / FILE).write_text(FIXED)
    assert guard.recover()["guards"] == 0
    assert (out / FILE).read_text() == FIXED
    kept.restore(kept.changed())
    kept.close()


def test_a_commit_stopped_between_its_halves_is_finished(tmp_path, monkeypatch):
    out = _app(tmp_path)
    (out / "notes.md").write_text("not in git\n")
    patch = subprocess.run(["git", "diff"], cwd=out, capture_output=True, text=True).stdout
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        (out / FILE).write_text(FIXED)
    patch = kept.patch([FILE])
    kept.restore([FILE])
    kept.close()

    class _Stop(BaseException):
        pass

    real = guard._git

    def stops(cwd, *args, **kw):
        if args[:2] == ("apply", "--whitespace=nowarn"):
            raise _Stop()
        return real(cwd, *args, **kw)

    monkeypatch.setattr(guard, "_git", stops)
    with pytest.raises(_Stop):
        guard.commit_patch(out, patch, "smith(self-heal): orders")
    monkeypatch.setattr(guard, "_git", real)
    assert _git(out, "show", f"HEAD:{FILE}") == FIXED and (out / FILE).read_text() == BUILT

    assert guard.recover()["commits"] == 1
    assert (out / FILE).read_text() == FIXED and (out / "notes.md").read_text() == "not in git\n"
    assert _git(out, "status", "--porcelain", "-uall").split() == ["??", "notes.md"]


# ── undo ───────────────────────────────────────────────────────────────────


def _applied(out: Path) -> str:
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        (out / FILE).write_text(FIXED)
    patch = kept.patch([FILE])
    kept.restore([FILE])
    kept.close()
    commit, why = guard.commit_patch(out, patch, "smith(self-heal): orders")
    assert commit, why
    return commit


def test_an_undo_leaves_a_later_edit_nobody_committed(tmp_path):
    out = _app(tmp_path)
    commit = _applied(out)
    later = FIXED.replace("// end", "// end, edited after the fix")
    (out / FILE).write_text(later)
    (out / "notes.md").write_text("not in git\n")

    ok, why = guard.revert(out, commit)
    assert ok, why
    assert (out / FILE).read_text() == later.replace("order?.total ?? 0", "BUG")
    assert _git(out, "show", f"HEAD:{FILE}") == BUILT
    assert (out / "notes.md").read_text() == "not in git\n"


def test_an_undo_that_would_take_a_later_edit_with_it_changes_nothing(tmp_path):
    out = _app(tmp_path)
    commit = _applied(out)
    later = FIXED.replace("order?.total ?? 0", "order?.total ?? 0 /* and the owner's change */")
    (out / FILE).write_text(later)
    head = _git(out, "rev-parse", "HEAD")

    ok, why = guard.revert(out, commit)
    assert not ok and "edited since" in why
    assert (out / FILE).read_text() == later and _git(out, "rev-parse", "HEAD") == head


# ── the copy ───────────────────────────────────────────────────────────────


class _NoServer:
    def __init__(self, *a, **kw):
        self.extra_env = {}

    def close(self):
        pass


def test_the_copy_is_the_app_on_disk_without_its_history_and_reaches_nothing_outside(tmp_path, monkeypatch):
    monkeypatch.setattr("services.smith.trials.Bench", _NoServer)
    out = _app(tmp_path)
    (out / FILE).write_text(BUILT + "// uncommitted\n")
    (out / "app/src/new.ts").write_text("untracked\n")
    (out / ".forge/blueprint/versions").mkdir(parents=True)
    (out / ".forge/blueprint/versions/v1.json").write_text("{}")
    (out / ".forge/blueprint/current.json").write_text("{}")

    runner = proof.CopyRunner(out)
    try:
        assert (runner.dir / FILE).read_text() == BUILT + "// uncommitted\n"
        assert (runner.dir / "app/src/new.ts").exists()
        assert (runner.dir / ".forge/blueprint/current.json").exists()
        assert not (runner.dir / ".forge/blueprint/versions").exists()
        assert str(proof.GUARD_JS) in runner.bench.extra_env["NODE_OPTIONS"]
    finally:
        runner.close()
    assert not runner.dir.exists()


def test_no_copy_is_made_without_room_on_the_disk(tmp_path, monkeypatch):
    monkeypatch.setattr("services.smith.trials.Bench", _NoServer)
    monkeypatch.setattr(proof, "DISK_FLOOR_GB", 10**6)
    with pytest.raises(proof.ProofUnavailable, match="not enough disk"):
        proof.CopyRunner(_app(tmp_path))
    assert not any((events.home() / "copies").iterdir())


def test_a_copy_left_by_a_stopped_backend_is_swept_and_one_in_use_is_not(tmp_path, monkeypatch):
    monkeypatch.setattr("services.smith.trials.Bench", _NoServer)
    out = _app(tmp_path)
    left = events.home() / "copies" / "shop-left"
    left.mkdir(parents=True)
    (left / ".copy.lock").write_text("")
    runner = proof.CopyRunner(out)
    try:
        assert not left.exists()
        assert proof.sweep_copies() == 0 and runner.dir.exists()
    finally:
        runner.close()


@pytest.mark.skipif(not shutil.which("node"), reason="no node")
def test_a_copy_sends_nothing_out(tmp_path):
    script = tmp_path / "out.js"
    script.write_text("""
const http=require('http'), https=require('https'), net=require('net'), tls=require('tls');
const r={}; const done=(k,v)=>{r[k]=v; if(Object.keys(r).length===7){console.log(JSON.stringify(r)); process.exit(0)}};
const s=http.createServer((q,a)=>a.end('ok')).listen(0,'127.0.0.1',()=>{
  http.get(`http://127.0.0.1:${s.address().port}/`,a=>{a.resume(); done('local',a.statusCode)});
  fetch('https://api.stripe.com/v1/charges').then(()=>done('fetch','SENT')).catch(e=>done('fetch',String(e.cause&&e.cause.code)));
  https.get('https://fcm.googleapis.com/',()=>done('push','SENT')).on('error',e=>done('push',e.code));
  net.connect(587,'smtp.example.com').on('error',e=>done('smtp',e.code)).on('connect',()=>done('smtp','SENT'));
  net.connect({host:'db.example.internal',port:6379}).on('error',e=>done('db host, other port',e.code)).on('connect',()=>done('db host, other port','SENT'));
  tls.connect(443,'graph.facebook.com').on('error',e=>done('tls',e.code)).on('secureConnect',()=>done('tls','SENT'));
  require('child_process').exec(`"${process.execPath}" -e "require('https').get('https://example.com',()=>console.log('SENT')).on('error',e=>console.log(e.code))"`,(e,o)=>done('child',o.trim()));
});
""")
    env = {**os.environ, "NODE_OPTIONS": f"--require {proof.GUARD_JS}",
           "DATABASE_URL": "postgres://u:p@db.example.internal:5432/app"}
    said = subprocess.run(["node", str(script)], env=env, capture_output=True, text=True, timeout=60)
    got = json.loads(said.stdout.strip().splitlines()[-1])
    assert got == {"local": 200, "fetch": "ECONNREFUSED", "push": "ECONNREFUSED", "smtp": "ECONNREFUSED",
                   "tls": "ECONNREFUSED", "child": "ECONNREFUSED", "db host, other port": "ECONNREFUSED"}
    assert "[forge-copy] held an outgoing connection to api.stripe.com" in said.stderr


# ── the loop ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_restart_does_not_run_the_days_steps_again(test_db, monkeypatch):
    ran = []

    async def step(db, name, fn):
        ran.append(name)

    monkeypatch.setattr(events, "_step", step)

    async def one_pass():
        task = asyncio.create_task(events.watch_forever(interval_s=0.05))
        await asyncio.sleep(0.4)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    await one_pass()
    assert ran.count("propose") == 1 and ran.count("reviewer drift") == 1
    await one_pass()  # a restart: the day's and the week's steps are not run again
    assert ran.count("propose") == 1 and ran.count("reviewer drift") == 1



@pytest.mark.asyncio
async def test_the_loop_pauses_without_a_restart(test_db, monkeypatch):
    ran = []

    async def step(db, name, fn):
        ran.append(name)

    monkeypatch.setattr(events, "_step", step)
    events.home().mkdir(parents=True, exist_ok=True)
    (events.home() / events.PAUSED).write_text("")
    task = asyncio.create_task(events.watch_forever(interval_s=0.05))
    await asyncio.sleep(0.3)
    assert ran == []
    (events.home() / events.PAUSED).unlink()
    await asyncio.sleep(0.3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert "propose" in ran


# ── what the coordinator added ─────────────────────────────────────────────


def test_a_file_someone_else_changed_after_the_turn_is_left_and_said(tmp_path):
    out = _app(tmp_path)
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        (out / FILE).write_text(FIXED)
    assert kept.changed() == [FILE]
    (out / FILE).write_text(FIXED + "// the owner, meanwhile\n")
    assert kept.restore([FILE]) == [FILE]
    assert "changed by someone else" in kept.left_why[FILE]
    assert (out / FILE).read_text() == FIXED + "// the owner, meanwhile\n"
    kept.close()


@pytest.mark.asyncio
async def test_an_undo_of_a_file_the_heal_created_and_someone_edited_since_leaves_it(test_db, auth_client, org_id,
                                                                                     tmp_path, smith):
    from database import async_session
    from services.learning import watch

    out = _app(tmp_path)
    made = "app/src/lib/guards/total.ts"
    smith.writes = {FILE: FIXED, made: "export const safe = 1;\n"}
    pid, _ = await _project(auth_client, org_id, out)
    assert (await _heal(pid))["status"] == "resolved"
    commit = _git(out, "rev-parse", "HEAD").strip()
    (out / made).write_text("export const safe = 1;\n// kept by the owner\n")
    before = _state(out)

    async with async_session() as db:  # the owner's undo
        said = await watch.undo(db, pid, commit, by="owner")
    assert not said["ok"] and "edited since" in said["why"]
    assert _state(out) == before and _git(out, "rev-parse", "HEAD").strip() == commit

    ok, why = watch.revert(out, commit)  # the automatic one
    assert not ok and _state(out) == before

    (out / made).write_text("export const safe = 1;\n")  # as the heal left it: the undo takes only the heal's own
    ok, why = watch.revert(out, commit)
    assert ok, why
    assert not (out / made).exists() and (out / FILE).read_text() == BUILT


@pytest.mark.asyncio
async def test_with_self_heal_off_or_learning_paused_no_learned_fix_is_written(test_db, monkeypatch, tmp_path):
    from database import async_session

    out = _app(tmp_path)
    monkeypatch.setattr(heal.fixes, "heals", lambda **kw: [{"signature": "s", "patch": "diff"}])
    calls = []

    async def apps(db, now=None):
        calls.append(1)
        return [(uuid.uuid4(), str(out))]

    monkeypatch.setattr("services.learning.silent.recent_apps", apps)
    monkeypatch.delenv("FORGE_SELF_HEAL", raising=False)
    async with async_session() as db:
        assert await heal.apply_learned_everywhere(db) == {"apps": 0, "applied": 0}
    monkeypatch.setenv("FORGE_SELF_HEAL", "1")
    events.home().mkdir(parents=True, exist_ok=True)
    (events.home() / events.PAUSED).write_text("")
    async with async_session() as db:
        assert await heal.apply_learned_everywhere(db) == {"apps": 0, "applied": 0}
    assert calls == []


@pytest.mark.asyncio
async def test_while_learning_is_paused_no_heal_writes_to_an_app(test_db, auth_client, org_id, tmp_path, smith):
    out = _app(tmp_path)
    pid, exc_id = await _project(auth_client, org_id, out)
    events.home().mkdir(parents=True, exist_ok=True)
    (events.home() / events.PAUSED).write_text("")
    before = _state(out)
    assert (await _heal(pid))["status"] == "deferred"
    assert _state(out) == before


def test_a_step_that_fails_only_because_a_call_was_held_is_not_tried_not_broken(tmp_path, monkeypatch):
    monkeypatch.setattr("services.smith.trials.Bench", _NoServer)
    runner = proof.CopyRunner(_app(tmp_path))
    log = runner.dir / "server.log"
    runner.bench.log = log
    log.write_text("")

    def acts(action):
        log.write_text("[forge-copy] held an outgoing connection to api.stripe.com:443 - a copy sends nothing\n")
        return True, "HTTP 500 the step failed"

    monkeypatch.setattr(runner, "_act", acts)
    try:
        got = runner.statements([{"id": "pay", "kind": "workflow", "workflow": "PAY"}])
        assert got["pay"]["passed"] is None and "api.stripe.com" in got["pay"]["said"]
    finally:
        runner.close()


def test_a_copys_settings_file_is_as_private_as_the_original(tmp_path, monkeypatch):
    monkeypatch.setattr("services.smith.trials.Bench", _NoServer)
    out = _app(tmp_path)
    (out / "app" / ".env.local").write_text("SECRET=1\n")
    os.chmod(out / "app" / ".env.local", 0o600)
    runner = proof.CopyRunner(out)
    try:
        st = os.stat(runner.dir / "app" / ".env.local")
        assert st.st_mode & 0o777 == 0o600 and st.st_uid == os.stat(out / "app" / ".env.local").st_uid
        assert os.stat(runner.dir.parent).st_mode & 0o777 == 0o700
    finally:
        runner.close()
    assert not runner.dir.exists()


def test_a_held_font_or_held_call_is_not_read_as_the_apps_error_on_a_copy(tmp_path, monkeypatch):
    from services.smith.trials import Bench

    bench = Bench(str(tmp_path), idle_s=0)
    bench.quiet = proof.QUIET
    bench.log.parent.mkdir(parents=True, exist_ok=True)
    bench.log.write_text("Error: [forge-copy] held an outgoing connection to fonts.googleapis.com:443 - x\n"
                         "⨯ Failed to download `Inter` from Google Fonts. Using fallback font instead.\n"
                         "⨯ TypeError: total is undefined\n")
    assert bench.server_said() == ["⨯ TypeError: total is undefined"]

    monkeypatch.setattr("services.smith.trials.Bench", _NoServer)
    runner = proof.CopyRunner(_app(tmp_path, "fonts"))
    runner.bench.log = runner.dir / "server.log"
    runner.bench.log.write_text("[forge-copy] held an outgoing connection to fonts.googleapis.com:443 - x\n")
    try:
        assert runner._held_since(0) == []
    finally:
        runner.close()



# ── someone else, while a heal runs (the coordinator's second round) ───────

MIDDLEWARE = "app/src/middleware.ts"


def _with_middleware(out: Path) -> Path:
    (out / MIDDLEWARE).write_text("export const guard = 'as built';\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "middleware")
    return out


def _kit(out: Path) -> None:
    """A kit placed in the live folder by hand: one file changed, one added."""
    (out / MIDDLEWARE).write_text("export const guard = 'from the kit';\n")
    (out / "app" / "src" / "kit-new.ts").write_text("export const kit = 1;\n")


async def _summary(exc_id) -> tuple[str, str]:
    from database import async_session
    from models.runtime_exception import RuntimeException

    async with async_session() as db:
        row = await db.get(RuntimeException, exc_id)
        return row.status.value, row.resolution_summary or ""


async def _refused(pid, out: Path, exc_id) -> str:
    head = _git(out, "rev-parse", "HEAD").strip()
    result = await _heal(pid)
    assert result["status"] != "resolved", result
    status, why = await _summary(exc_id)
    assert status != "resolved"
    assert _git(out, "rev-parse", "HEAD").strip() == head, "nothing was committed"
    return why


@pytest.mark.asyncio
async def test_a_kit_placed_while_smith_edits_another_file_stays_and_the_heal_is_refused(
        test_db, auth_client, org_id, tmp_path, smith):
    out = _with_middleware(_app(tmp_path))
    smith.after = _kit
    pid, exc_id = await _project(auth_client, org_id, out)
    why = await _refused(pid, out, exc_id)
    assert (out / FILE).read_text() == BUILT, "Smith's own edit is taken back"
    assert (out / MIDDLEWARE).read_text() == "export const guard = 'from the kit';\n"
    assert (out / "app/src/kit-new.ts").read_text() == "export const kit = 1;\n"
    assert "changed while the heal ran" in why, why


@pytest.mark.asyncio
async def test_a_kit_that_changes_the_file_before_smith_writes_it_is_what_it_is_put_back_to(
        test_db, auth_client, org_id, tmp_path, smith):
    out = _app(tmp_path)
    kit = BUILT.replace("// end", "// end, from the kit")
    smith.before = lambda o: (o / FILE).write_text(kit)
    pid, exc_id = await _project(auth_client, org_id, out)
    await _refused(pid, out, exc_id)
    assert (out / FILE).read_text() == kit


@pytest.mark.asyncio
async def test_a_kit_that_changes_the_file_after_smith_wrote_it_stays(test_db, auth_client, org_id, tmp_path, smith):
    out = _app(tmp_path)
    kit = FIXED + "// from the kit, after Smith\n"
    smith.after = lambda o: (o / FILE).write_text(kit)
    pid, exc_id = await _project(auth_client, org_id, out)
    why = await _refused(pid, out, exc_id)
    assert (out / FILE).read_text() == BUILT + "// from the kit, after Smith\n", "their work, without the heal's"
    assert "put back to their work without the heal's change" in why, why


@pytest.mark.asyncio
async def test_a_blueprint_saved_while_the_heal_runs_stays(test_db, auth_client, org_id, tmp_path, smith):
    out = _app(tmp_path)
    bp = out / ".forge" / "blueprint"
    (bp / "versions").mkdir(parents=True)
    (bp / "current.json").write_text('{"v": 1}')

    def save(o):
        (o / ".forge/blueprint/current.json").write_text('{"v": 2}')
        (o / ".forge/blueprint/versions/2.json").write_text('{"v": 2}')

    smith.after = save
    pid, exc_id = await _project(auth_client, org_id, out)
    await _refused(pid, out, exc_id)
    assert (bp / "current.json").read_text() == '{"v": 2}' and (bp / "versions/2.json").read_text() == '{"v": 2}'
    assert (out / FILE).read_text() == BUILT


@pytest.mark.asyncio
async def test_the_pass_after_smith_takes_back_only_what_it_wrote(test_db, auth_client, org_id, tmp_path, smith,
                                                                  monkeypatch):
    out = _app(tmp_path)

    def the_pass(o):
        o = Path(o)
        (o / "contracts").mkdir(exist_ok=True)
        (o / "contracts" / "data-contract.json").write_text("{}")
        contextvars.Context().run(lambda: (o / "app" / "kit2.ts").write_text("export const k = 2;\n"))

    monkeypatch.setattr("services.post_generate_fixes.apply_post_generate_fixes", the_pass)
    smith.writes = {FILE: BUILT.replace("// end", "// end, a note")}  # not the fix: the proof fails
    monkeypatch.setattr(heal, "RUNNER_FACTORY", _NeverFixed)
    pid, exc_id = await _project(auth_client, org_id, out)
    await _refused(pid, out, exc_id)
    assert not (out / "contracts").exists(), "what the pass wrote is taken back, with its folder"
    assert (out / "app/kit2.ts").read_text() == "export const k = 2;\n", "what someone else wrote stays"
    assert (out / FILE).read_text() == BUILT


@pytest.mark.asyncio
async def test_a_write_by_a_program_smith_started_is_left_and_said(test_db, auth_client, org_id, tmp_path, smith):
    out = _app(tmp_path)
    smith.after = lambda o: subprocess.run(["sh", "-c", "echo 'export const s = 1;' > app/src/sub.ts"], cwd=o,
                                           check=True)
    pid, exc_id = await _project(auth_client, org_id, out)
    why = await _refused(pid, out, exc_id)
    assert "app/src/sub.ts was changed while the heal ran, but not by the heal" in why, why
    assert (out / "app/src/sub.ts").read_text() == "export const s = 1;\n", "not recorded, so left as it is"
    assert (out / FILE).read_text() == BUILT


@pytest.mark.asyncio
async def test_what_smith_writes_from_a_thread_or_a_pool_is_the_heals(test_db, auth_client, org_id, tmp_path,
                                                                     smith):
    import concurrent.futures as cf
    import threading

    out = _app(tmp_path)
    made = "app/src/lib/guards/total.ts"
    smith.writes = {}

    def write_fix(o):
        t = threading.Thread(target=lambda: (o / FILE).write_text(FIXED))
        t.start()
        t.join()
        with cf.ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(lambda: ((o / made).parent.mkdir(parents=True, exist_ok=True),
                                 (o / made).write_text("export const safe = 1;\n"))).result()

    import services.smith4.platform as platform
    turn = platform.smith_result

    def smiths(project_id, output_dir, prompt, **kw):
        write_fix(Path(output_dir))
        return turn(project_id, output_dir, prompt, **kw)

    platform.smith_result = smiths
    try:
        pid, exc_id = await _project(auth_client, org_id, out)
        assert (await _heal(pid))["status"] == "resolved"
    finally:
        platform.smith_result = turn
    assert sorted(_git(out, "show", "--name-only", "--format=", "HEAD").split()) == sorted([FILE, made])


def test_after_a_stop_only_what_the_heal_wrote_is_put_back(tmp_path):
    out = _with_middleware(_app(tmp_path))
    made = "app/made.ts"
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        (out / FILE).write_text(FIXED)
        (out / made).write_text("x\n")
        (out / "app/edited.ts").write_text("by the heal\n")
    kept.close(keep=True)  # kept for the next start; the backend runs on
    _kit(out)  # days of work meanwhile
    (out / "app/edited.ts").write_text("by the owner, after\n")

    done = guard.recover()
    assert done["guards"] == 1 and done["files"] == 2 and done["left"] == 1
    assert (out / FILE).read_text() == BUILT and not (out / made).exists()
    assert (out / MIDDLEWARE).read_text() == "export const guard = 'from the kit';\n"
    assert (out / "app/src/kit-new.ts").exists()
    assert (out / "app/edited.ts").read_text() == "by the owner, after\n"


def test_killed_mid_turn_then_someone_edits_before_the_restart(tmp_path):
    import sys

    out = _with_middleware(_app(tmp_path))
    script = f"""
import os, sys
sys.path.insert(0, {str(Path(__file__).resolve().parents[2])!r})
os.environ["FORGE_LEARNING_DIR"] = {str(events.home())!r}
from pathlib import Path
from services.learning import guard
out = Path({str(out)!r})
g = guard.Guard.take(out)
with g.recording("smith"):
    (out / {FILE!r}).write_text("half a fix\\n")
    os.listdir(out)  # Smith moves on
    half = open(out / "app" / "half.ts", "w")
    half.write("still being written")
    half.flush()
    os.kill(os.getpid(), 9)
"""
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
    assert proc.returncode == -9, proc.stderr
    (out / MIDDLEWARE).write_text("export const guard = 'by the owner, before the restart';\n")

    done = guard.recover()
    assert done["guards"] == 1 and done["files"] == 1
    assert (out / FILE).read_text() == BUILT
    assert (out / MIDDLEWARE).read_text() == "export const guard = 'by the owner, before the restart';\n"
    assert (out / "app/half.ts").read_text() == "still being written", "no record of what it holds: left"


def test_a_folder_named_copies_in_the_app_is_guarded_and_copied(tmp_path, monkeypatch):
    out = _app(tmp_path)
    (out / "app" / "src" / "copies").mkdir()
    (out / "app" / "src" / "copies" / "text.ts").write_text("export const t = 1;\n")
    assert "app/src/copies/text.ts" in guard.walk(out)[0]
    monkeypatch.setattr("services.smith.trials.Bench", _NoServer)
    runner = proof.CopyRunner(out)
    try:
        assert (runner.dir / "app/src/copies/text.ts").exists()
    finally:
        runner.close()


# ── the coordinator's third round ──────────────────────────────────────────


def _other_process(path: Path, text: str, mode: str = "a") -> None:
    import sys

    subprocess.run([sys.executable, "-c", f"open({str(path)!r}, {mode!r}).write({text!r})"], check=True)


def test_someone_edits_the_file_between_two_of_the_heals_writes(tmp_path):
    out = _app(tmp_path)
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        (out / FILE).write_text(BUILT + "// smith 1\n")
        os.listdir(out)  # Smith moves on
        _other_process(out / FILE, "// SECURITY FIX by a kit\n")
        (out / FILE).write_text((out / FILE).read_text() + "// smith 2\n")
    left = heal.put_back(kept)
    assert FILE in left
    assert (out / FILE).read_text() == BUILT + "// SECURITY FIX by a kit\n", "their work, without the heal's lines"
    assert "between the heal's writes" in kept.left_why[FILE] and "is kept at" in kept.left_why[FILE]
    assert (events.home() / "interrupted" / kept.id / "before-the-heal" / FILE).read_text() == BUILT
    kept.close()


def test_a_folder_the_heal_removes_comes_back(tmp_path):
    out = _app(tmp_path)
    (out / "app/src/d").mkdir()
    for name in ("x.ts", "y.ts", "z.ts"):
        (out / "app/src/d" / name).write_text(f"{name}\n")
    (out / "app/src/e").mkdir()
    (out / "app/src/e/w.ts").write_text("w\n")
    (out / "app/src/empty").mkdir()
    before = _state(out)
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        shutil.rmtree(out / "app/src/d")
        os.rename(out / "app/src/e", out / "app/src/e2")
        os.rmdir(out / "app/src/empty")
        fd = os.open(out / "app/src/lib", os.O_RDONLY)
        try:
            os.remove("orders.ts", dir_fd=fd)
        finally:
            os.close(fd)
    assert heal.put_back(kept) == []
    assert _state(out) == before and (out / "app/src/empty").is_dir() and not (out / "app/src/e2").exists()
    kept.close()


def test_a_file_the_heal_leaves_keeps_its_copy_and_says_where(tmp_path):
    out = _app(tmp_path)
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        (out / FILE).write_text(FIXED)
    _other_process(out / FILE, "something else entirely\n", "w")
    assert FILE in heal.put_back(kept)
    copy = events.home() / "interrupted" / kept.id / "before-the-heal" / FILE
    assert str(copy) in kept.left_why[FILE] and copy.read_text() == BUILT
    kept.close()
    assert copy.exists(), "closing the guard does not take the only copy"


# ── the moment between a write's announcement and the write (fourth round) ─

_WINDOW: dict = {"event": None, "name": None}


def _settle_as_someone_else():
    """What the flusher or another thread does: settle what it may."""
    prev = getattr(guard._local, "busy", False)
    guard._local.busy = True
    try:
        for g in list(guard._ACTIVE.values()):
            for t in list(g._pending):
                g._flush(t, at_once=True, caller=None)
    finally:
        guard._local.busy = prev


def _in_the_window(event, args):
    """Runs after the guard's hook and before the write itself: anyone else settles there."""
    want = _WINDOW["event"]
    if want and event == want and _WINDOW["name"] in str(args[0] if event != "os.rename" else args[1]) \
            and (event != "open" or (isinstance(args[1], str) and any(c in args[1] for c in "wa+"))):
        _WINDOW["event"] = None
        _settle_as_someone_else()


def _windowed():
    if not getattr(_windowed, "on", False):
        guard._install()  # the guard's hook first
        import sys
        sys.addaudithook(_in_the_window)
        _windowed.on = True


@pytest.mark.parametrize("case", ["rename", "write", "append", "replace", "remove", "write_twice"])
def test_a_hash_taken_between_the_announcement_and_the_write_is_never_the_heals(tmp_path, case):
    _windowed()
    out = _app(tmp_path)
    (out / "app/src/b.ts").write_text("b as built\n")
    before = _state(out)
    target = out / FILE
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        if case == "rename":
            _WINDOW.update(event="os.rename", name="orders.ts")
            os.rename(out / "app/src/b.ts", target)
        elif case == "write":
            _WINDOW.update(event="open", name="orders.ts")
            target.write_text("UNPROVEN smith\n")
        elif case == "append":
            _WINDOW.update(event="open", name="orders.ts")
            with open(target, "a") as fh:
                fh.write("UNPROVEN smith\n")
        elif case == "replace":
            (out / "app/src/tmp.ts").write_text("UNPROVEN smith\n")
            _WINDOW.update(event="os.rename", name="orders.ts")
            os.replace(out / "app/src/tmp.ts", target)
        elif case == "remove":
            _WINDOW.update(event="os.remove", name="orders.ts")
            os.remove(target)
        else:
            _WINDOW.update(event="open", name="orders.ts")
            target.write_text("UNPROVEN smith\n")
            _WINDOW.update(event="open", name="orders.ts")
            target.write_text("UNPROVEN smith\nmore\n")
        assert _WINDOW["event"] is None, "the window was reached"
    assert heal.put_back(kept) == [], kept.left_why
    assert _state(out) == before
    kept.close()


def test_a_kits_edit_before_the_heals_write_survives_the_window(tmp_path):
    _windowed()
    out = _app(tmp_path)
    kept = guard.Guard.take(out)
    _other_process(out / FILE, "// SECURITY by a kit\n")
    with kept.recording("smith"):
        _WINDOW.update(event="open", name="orders.ts")
        (out / FILE).write_text("UNPROVEN smith\n")
    assert FILE in heal.put_back(kept)
    assert (out / FILE).read_text() == BUILT + "// SECURITY by a kit\n"
    assert "put back to what they wrote" in kept.left_why[FILE]
    kept.close()


def test_their_work_without_the_heals_change_is_said_only_when_it_was_done(tmp_path):
    out = _app(tmp_path)
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        (out / FILE).write_text(FIXED)
    _other_process(out / FILE, FIXED, "w")  # rewritten by someone else to exactly what the heal wrote
    os.utime(out / FILE, ns=(1, 1))
    _other_process(out / FILE, "// theirs, entirely\n", "w")
    heal.put_back(kept)
    assert (out / FILE).read_text() == "// theirs, entirely\n"
    assert "without the heal's change" not in kept.left_why[FILE] and "left as it is" in kept.left_why[FILE]
    kept.close()


def test_the_heals_write_is_hashed_at_its_next_step_before_anyone_else_writes(tmp_path):
    """The heal replaces a file and moves on at once; another process rewrites the file right after. What the heal
    recorded is its own write, so the put back leaves their work and says so."""
    out = _app(tmp_path)
    other = subprocess.Popen([sys.executable, "-c", "import sys\nfor line in sys.stdin:\n"
                              "    p, text = line.rstrip('\\n').split('\\t')\n"
                              "    open(p, 'w').write(text + '\\n'); print('ok', flush=True)\n"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        kept = guard.Guard.take(out)
        with kept.recording("smith"):
            (out / "app/src/first.ts").write_text("smith\n")
            os.listdir(out)
            tmp = out / "app/src/orders.ts.tmp"
            tmp.write_text(BUILT + "UNPROVEN smith\n")
            os.replace(tmp, out / FILE)
            os.listdir(out)  # the heal moves on, a moment after its last look
            other.stdin.write(f"{out / FILE}\t// theirs, after the heal\n"); other.stdin.flush()
            assert other.stdout.readline().strip() == "ok"
            time.sleep(guard.FLUSH_EVERY_S * 2)  # the flusher looks meanwhile
        left = heal.put_back(kept)
        assert (out / FILE).read_text() == "// theirs, after the heal\n"
        assert FILE in left and not (out / "app/src/first.ts").exists()
        kept.close()
    finally:
        other.stdin.close(); other.wait(5)


# ── one flush at a time, and a copy that changes while it is taken (fifth round) ─


@pytest.fixture
def slow_flusher(monkeypatch):
    """The flusher's copy of `slow_flusher.name` sleeps `slow_flusher.sleep` seconds before copying, and runs
    `slow_flusher.during` meanwhile (once). `slow_flusher.hit` is set when it begins."""
    import threading

    real = shutil.copy2
    slow_flusher.hit, slow_flusher.sleep, slow_flusher.name = threading.Event(), 0.6, "orders.ts"
    slow_flusher.during, slow_flusher.armed = None, True

    def copy2(src, dst, **kw):
        if (slow_flusher.armed and threading.current_thread().name == "forge-heal-record"
                and str(src).endswith(slow_flusher.name)):
            slow_flusher.armed = False
            slow_flusher.hit.set()
            if slow_flusher.during:
                slow_flusher.during()
            time.sleep(slow_flusher.sleep)
        return real(src, dst, **kw)

    monkeypatch.setattr(guard.shutil, "copy2", copy2)
    monkeypatch.setattr(guard, "FLUSH_EVERY_S", 0.01)
    return slow_flusher


KIT = FIXED + "// SECURITY by a kit\n"


def test_a_writer_of_this_process_waits_while_the_flusher_keeps_the_heals_write(tmp_path, slow_flusher):
    import threading

    out = _app(tmp_path)
    kept = guard.Guard.take(out)
    took: list[float] = []

    def kit():
        t0 = time.monotonic()
        contextvars.Context().run((out / FILE).write_text, KIT)
        took.append(time.monotonic() - t0)

    with kept.recording("smith"):
        (out / FILE).write_text(FIXED)
        assert slow_flusher.hit.wait(3), "the flusher began to keep the heal's write"
        writer = threading.Thread(target=kit)
        writer.start()
        writer.join(5)
    assert took and took[0] >= 0.3, "the other writer waited for the flusher's copy"
    left = heal.put_back(kept)
    assert left == [FILE]
    assert (out / FILE).read_text() == BUILT + "// SECURITY by a kit\n", "their work, without the heal's change"
    assert "put back to their work without the heal's change" in kept.left_why[FILE]
    kept.close()


def test_another_process_writing_while_the_flusher_copies_is_left_and_named(tmp_path, slow_flusher):
    out = _app(tmp_path)
    slow_flusher.during = lambda: _other_process(out / FILE, KIT, "w")
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        (out / FILE).write_text(FIXED)
        assert slow_flusher.hit.wait(3)
        time.sleep(slow_flusher.sleep + 0.3)
    left = heal.put_back(kept)
    assert left == [FILE] and (out / FILE).read_text() == KIT, "what they wrote stays, whole"
    assert "while the heal's write to it was being recorded" in kept.left_why[FILE], kept.left_why
    assert "its copy from before the heal is kept at" in kept.left_why[FILE]
    kept.close()


def test_another_process_writing_after_the_flushers_copy_keeps_their_work(tmp_path, slow_flusher):
    out = _app(tmp_path)
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        (out / FILE).write_text(FIXED)
        assert slow_flusher.hit.wait(3)
    _other_process(out / FILE, KIT, "w")
    time.sleep(slow_flusher.sleep + 0.3)  # the flusher's late copy, if it were taken now, would be theirs
    left = heal.put_back(kept)
    assert left == [FILE] and (out / FILE).read_text() == BUILT + "// SECURITY by a kit\n"
    assert "put back to their work without the heal's change" in kept.left_why[FILE]
    kept.close()


@pytest.mark.asyncio
async def test_a_kit_after_smith_stays_while_the_flusher_is_slow(test_db, auth_client, org_id, tmp_path, smith,
                                                                 slow_flusher):
    out = _app(tmp_path)
    kit = FIXED + "// from the kit, after Smith\n"

    def after(o):
        assert slow_flusher.hit.wait(3), "the flusher began to keep Smith's write"
        (o / FILE).write_text(kit)  # waits for the flusher's copy
        time.sleep(slow_flusher.sleep + 0.3)  # a late copy, if it were taken now, would be the kit's

    smith.after = after
    pid, exc_id = await _project(auth_client, org_id, out)
    why = await _refused(pid, out, exc_id)
    assert (out / FILE).read_text() == BUILT + "// from the kit, after Smith\n", "their work, without the heal's"
    assert "put back to their work without the heal's change" in why, why


def test_a_late_flush_never_replaces_a_newer_record(tmp_path):
    """Two threads of the heal write the same file; the first's entry is settled after the second wrote: it is
    dropped, and the record is the second write."""
    import threading

    out = _app(tmp_path)
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        (out / FILE).write_text(FIXED)
        first = threading.get_ident()
        t = threading.Thread(target=lambda: (out / FILE).write_text(FIXED + "// second\n"))
        t.start()
        t.join()
        assert kept.record[FILE]["gen"] == 2
    assert kept.record[FILE]["known"] and first not in kept._pending
    assert kept.record[FILE]["sha"] == guard._sha(out / FILE)
    assert heal.put_back(kept) == [] and (out / FILE).read_text() == BUILT
    kept.close()


# ── a file someone wrote while the heal's write was recorded, then touched by the heal again (sixth round) ──


@pytest.fixture
def flusher_idle(monkeypatch):
    """Only the heal's own steps settle its writes: the shared flusher's passes do nothing while the test runs. Its
    interval is left alone, so it never sleeps past the test's end."""
    import threading

    real = guard.Guard._flush

    def flush(self, *a, **kw):
        if threading.current_thread().name == "forge-heal-record":
            return None
        return real(self, *a, **kw)

    monkeypatch.setattr(guard.Guard, "_flush", flush)


@pytest.mark.parametrize("ending", ["put_back", "killed"])
@pytest.mark.parametrize("how", ["write", "append", "remove", "rename", "none"])
def test_what_someone_left_in_an_unsure_file_is_kept_when_the_heal_touches_it_again(tmp_path, monkeypatch, how,
                                                                                    ending, flusher_idle):
    out = _app(tmp_path)
    (out / "app/src/b.ts").write_text("b\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "b")
    target, theirs = out / FILE, "// SECURITY by a kit\n"
    real, hit = shutil.copy2, []

    def copy2(src, dst, **kw):
        got = real(src, dst, **kw)
        if "last" in Path(dst).parts and Path(src) == target and not hit:
            hit.append(1)
            _other_process(target, theirs)  # someone else, while the heal's write is being kept
        return got

    monkeypatch.setattr(guard.shutil, "copy2", copy2)
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        target.write_text(target.read_text() + "// heal 1\n")
        os.listdir(out)
        assert hit and kept.record[FILE]["unsure"]
        monkeypatch.setattr(guard.shutil, "copy2", real)
        if how == "write":
            target.write_text("// heal 2\n")
        elif how == "append":
            target.write_text(target.read_text() + "// heal 2\n")
        elif how == "remove":
            os.remove(target)
        elif how == "rename":
            os.rename(target, out / "app/src/b.ts")
        os.listdir(out)
    spare = events.home() / "interrupted" / kept.id
    if ending == "put_back":
        heal.put_back(kept)
        why = dict(kept.left_why)
        kept.close()
    else:
        kept.close(keep=True)
        told = []
        monkeypatch.setattr(events, "record", lambda kind, **kw: told.append(kw.get("payload") or {}))
        guard.recover(out)
        why = {}
        for payload in told:
            why.update(payload.get("not_put_back") or {})
            why.update(payload.get("put_back_to_what_others_left") or {})
    assert theirs in target.read_text(), "their line is in the app"
    if how == "none":
        assert target.read_text() == BUILT + "// heal 1\n" + theirs, "left as it is"
        assert "cannot be told from the heal's; it was left as it is" in why[FILE], why
    else:
        assert target.read_text() == BUILT + "// heal 1\n" + theirs, "put back to what it held, theirs whole"
        assert "what it held then was kept, and it was put back to that" in why[FILE], why
        assert (spare / "theirs" / FILE).read_text() == BUILT + "// heal 1\n" + theirs
        assert "what someone else left in it is kept at" in why[FILE]
    assert (spare / "before-the-heal" / FILE).read_text() == BUILT
    if how == "rename":
        assert (out / "app/src/b.ts").read_text() == "b\n", "the rename's target is put back too"


@pytest.mark.parametrize("ending", ["put_back", "killed"])
def test_what_someone_left_earlier_is_kept_when_the_file_goes_unsure_twice(tmp_path, monkeypatch, ending,
                                                                          flusher_idle):
    """Someone writes while each of two heal writes is being recorded; the heal then writes a third time. The
    first copy of what they left is not replaced by the second: both are kept and named."""
    out = _app(tmp_path)
    target = out / FILE
    real, lines = shutil.copy2, iter(["// SECURITY by a kit\n", "// AUDIT by a kit\n"])

    def copy2(src, dst, **kw):
        got = real(src, dst, **kw)
        if "last" in Path(dst).parts and Path(src) == target:
            line = next(lines, None)
            if line:
                _other_process(target, line)
        return got

    monkeypatch.setattr(guard.shutil, "copy2", copy2)
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        target.write_text("// heal 1\n")
        os.listdir(out)
        target.write_text("// heal 2\n")  # what they left first is kept here, then the heal's write replaces it
        os.listdir(out)
        assert kept.record[FILE]["unsure"]
        target.write_text("// heal 3\n")
        os.listdir(out)
    spare = events.home() / "interrupted" / kept.id
    if ending == "put_back":
        heal.put_back(kept)
        why = kept.left_why[FILE]
        kept.close()
    else:
        kept.close(keep=True)
        told = []
        monkeypatch.setattr(events, "record", lambda kind, **kw: told.append(kw.get("payload") or {}))
        guard.recover(out)
        why = next(p["put_back_to_what_others_left"][FILE] for p in told if p.get("put_back_to_what_others_left"))
    assert target.read_text() == "// heal 2\n// AUDIT by a kit\n", "put back to what they left last"
    assert (spare / "theirs" / FILE).read_text() == "// heal 2\n// AUDIT by a kit\n"
    assert (spare / "earlier-0" / FILE).read_text() == "// heal 1\n// SECURITY by a kit\n", "the first is kept too"
    assert "what someone else left in it earlier is kept at" in why and str(spare / "earlier-0" / FILE) in why, why


# ── a write still under way is not settled by anyone else (seventh round) ─────


_UNDER_WAY: dict = {"path": None, "held": None, "go": None}


def _hold_the_open(event, args):
    """Holds the heal's open of one file inside the call, after the guard's hook has seen it: the file is emptied
    (as an open for writing does) before the call returns, and nothing of this process has it open yet."""
    if event != "open" or _UNDER_WAY["path"] is None or args[0] != _UNDER_WAY["path"]:
        return
    if guard._TURN.get() is None or getattr(guard._local, "busy", False):
        return
    _UNDER_WAY["path"] = None
    _UNDER_WAY["held"].set()
    _UNDER_WAY["go"].wait(5)


@pytest.mark.parametrize("ending", ["put_back", "killed"])
def test_a_write_under_way_is_never_settled_by_the_flusher(tmp_path, monkeypatch, ending):
    import threading

    if not getattr(_hold_the_open, "on", False):
        guard._install()  # the guard's hook first
        sys.addaudithook(_hold_the_open)
        _hold_the_open.on = True
    monkeypatch.setattr(guard, "FLUSH_EVERY_S", 0.002)
    out = _app(tmp_path)
    target = out / FILE
    settled_at: list[int] = []
    real = guard.Guard._keep_last

    def keep_last(self, rel, settling):
        if rel == FILE:
            settled_at.append(os.lstat(target).st_size)
        return real(self, rel, settling)

    monkeypatch.setattr(guard.Guard, "_keep_last", keep_last)
    _UNDER_WAY.update(path=str(target), held=threading.Event(), go=threading.Event())

    def empty_it():
        assert _UNDER_WAY["held"].wait(5), "the heal's open was held"
        _other_process(target, "", "w")  # what the open does first: the file is empty, no descriptor yet
        time.sleep(0.2)  # the flusher looks many times meanwhile
        _UNDER_WAY["go"].set()

    helper = threading.Thread(target=lambda: contextvars.Context().run(empty_it))
    helper.start()
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        target.write_text(FIXED)
        os.listdir(out)
    helper.join(5)
    assert 0 not in settled_at, f"settled while the open was under way: sizes {settled_at}"
    if ending == "put_back":
        left = heal.put_back(kept)
        why = dict(kept.left_why)
        kept.close()
    else:
        kept.close(keep=True)
        told = []
        monkeypatch.setattr(events, "record", lambda kind, **kw: told.append(kw.get("payload") or {}))
        guard.recover(out)
        left = [r for p in told for r in (p.get("not_put_back") or {})]
        why = {k: v for p in told for k, v in (p.get("not_put_back") or {}).items()}
    assert left == [] and target.read_text() == BUILT, (left, why)


@pytest.mark.parametrize("hold", ["short", "long"])
def test_a_writer_of_this_process_waits_for_the_heals_write_under_way_to_finish(tmp_path, hold):
    """A writer outside the heal is about to write a file whose heal write is still under way: its hook waits for
    that write to finish and to be settled (short), or, when it does not finish in time, the file is unsure (long)."""
    import threading

    if not getattr(_hold_the_open, "on", False):
        guard._install()
        sys.addaudithook(_hold_the_open)
        _hold_the_open.on = True
    out = _app(tmp_path)
    target = out / FILE
    _UNDER_WAY.update(path=str(target), held=threading.Event(), go=threading.Event())
    took: list[float] = []

    def kit():
        assert _UNDER_WAY["held"].wait(5)
        if hold == "short":
            threading.Timer(0.05, _UNDER_WAY["go"].set).start()
        t0 = time.monotonic()
        target.write_text(KIT)  # its hook finds the heal's open of this file not yet returned
        took.append(time.monotonic() - t0)
        _UNDER_WAY["go"].set()

    writer = threading.Thread(target=lambda: contextvars.Context().run(kit))
    writer.start()
    kept = guard.Guard.take(out)
    with kept.recording("smith"):
        target.write_text(FIXED)
        time.sleep(0.05 if hold == "short" else 0)
        os.listdir(out)
    writer.join(5)
    left = heal.put_back(kept)
    assert left == [FILE]
    if hold == "short":
        assert 0.04 < took[0] < guard.FINISH_WAIT_S, took
        assert target.read_text() == BUILT + "// SECURITY by a kit\n", "their work, without the heal's change"
        assert "put back to their work without the heal's change" in kept.left_why[FILE], kept.left_why
    else:
        assert took[0] >= guard.FINISH_WAIT_S * 0.9, took
        assert target.read_text() == FIXED, "left as it is: the heal's open emptied what they wrote"
        assert "while the heal's write to it was being recorded" in kept.left_why[FILE], kept.left_why
    kept.close()
