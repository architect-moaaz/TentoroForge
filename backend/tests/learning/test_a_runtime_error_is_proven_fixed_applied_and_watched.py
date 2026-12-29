"""A runtime error is reproduced on a copy, fixed there, applied at once and
watched; a fix that brings the error back is undone on its own; the same
error in a second app is fixed from the first app's proven fix without asking
Smith; and a fix nobody can show is needed is never applied.

The copy is real (`proof.CopyRunner` copies the app as it is on disk); only
"trying" the failing action is stood in for: it fails while the code says BUG.
"""
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from services.learning import heal, proof, watch

FILE = "app/src/lib/orders.ts"


class _Runner(proof.CopyRunner):
    """The real copy; the failing action fails while the copied file still says BUG."""

    tries: list = []

    def act(self, action):
        text = (self.dir / FILE).read_text()
        _Runner.tries.append((action["kind"], "BUG" in text))
        return ("BUG" in text), ("HTTP 500 the step failed" if "BUG" in text else "HTTP 200 finished")

    def typecheck(self, files):
        return [f"{f}: does not compile" for f in files if "SYNTAX" in (self.dir / f).read_text()]

    def statements(self, items):
        return {i["id"]: {"passed": True} for i in items}


class _NeverFails(_Runner):
    def act(self, action):
        return False, "HTTP 200 finished"


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _app(root: Path, name: str, code: str = "export const total = BUG;\n") -> Path:
    out = root / name
    (out / "app" / "src" / "lib").mkdir(parents=True)
    (out / FILE).write_text(code)
    _git(out, "init", "-q")
    _git(out, "config", "user.email", "t@example.com")
    _git(out, "config", "user.name", "t")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "built")
    return out


async def _project(auth_client, org_id, out: Path, message="Cannot read properties of undefined (reading 'total')"):
    from database import async_session
    from models.project import Project
    from models.runtime_exception import RuntimeException, RuntimeExceptionKind

    resp = await auth_client.post(f"/api/orgs/{org_id}/projects", json={"name": f"Heal {out.name}"})
    pid = uuid.UUID(resp.json()["id"])
    async with async_session() as db:
        project = await db.get(Project, pid)
        project.output_dir = str(out)
        exc = RuntimeException(project_id=pid, kind=RuntimeExceptionKind.workflow, message=message,
                               workflow_id="FLOW-1", source_file=FILE, dedup_key=uuid.uuid4().hex[:16])
        db.add(exc)
        await db.commit()
        return pid, exc.id


@pytest.fixture
def smith(monkeypatch):
    """Smith's turn: writes the fix into the live app, as the real loop does."""
    calls = []

    def turn(project_id, output_dir, prompt, **kw):
        calls.append(project_id)
        (Path(output_dir) / FILE).write_text(smith.fix)
        return {"edited_paths": [FILE], "answer": "Read the total only once the order has loaded."}

    smith.fix = "export const total = order?.total ?? 0;\n"
    monkeypatch.setattr("services.smith4.platform.smith_result", turn)
    monkeypatch.setattr(heal, "RUNNER_FACTORY", _Runner)
    _Runner.tries = []
    smith.calls = calls
    return smith


async def _heal(pid):
    from services import self_healing as sh

    return await sh._heal_application(pid)


async def _status(exc_id):
    from database import async_session
    from models.runtime_exception import RuntimeException

    async with async_session() as db:
        return (await db.get(RuntimeException, exc_id)).status.value


@pytest.mark.asyncio
async def test_reproduced_fixed_on_a_copy_applied_and_watched(test_db, auth_client, org_id, tmp_path, smith):
    from database import async_session
    from models.learning import LearningWatch
    from sqlalchemy import select

    out = _app(tmp_path, "shop")
    built = proof.head(out)
    pid, exc_id = await _project(auth_client, org_id, out)
    result = await _heal(pid)
    assert result["status"] == "resolved", result
    # Failed on the copy before the fix, passed with it.
    assert _Runner.tries == [("workflow", True), ("workflow", False)]
    assert (out / FILE).read_text() == smith.fix and proof.head(out) != built
    assert FILE not in subprocess.run(["git", "status", "--porcelain"], cwd=out, capture_output=True, text=True).stdout
    assert await _status(exc_id) == "resolved"
    assert (out / ".forge/learning/fixes").is_dir()
    async with async_session() as db:
        [w] = (await db.execute(select(LearningWatch))).scalars().all()
        assert (w.status, w.commit, w.previous_commit, w.files) == ("watching", proof.head(out), built, [FILE])
        assert w.until_at - w.started_at == timedelta(hours=24) and w.proof["passed"] is True
        # A day later, nothing came back: kept.
        assert (await watch.check(db, now=datetime.now(timezone.utc) + timedelta(hours=25)))["kept"] == 1
        await db.refresh(w)
        assert w.status == "kept" and "does not report sessions" in w.reason
    assert not list((tmp_path.parent).glob("**/copies/shop-*"))  # the copy is gone


@pytest.mark.asyncio
async def test_a_bad_fix_is_undone_on_its_own(test_db, auth_client, org_id, tmp_path, smith):
    from database import async_session
    from models.learning import LearningWatch
    from models.runtime_exception import RuntimeException
    from sqlalchemy import select

    out = _app(tmp_path, "crm")
    built = (out / FILE).read_text()
    pid, exc_id = await _project(auth_client, org_id, out)
    assert (await _heal(pid))["status"] == "resolved"
    told = []
    async with async_session() as db:
        row = await db.get(RuntimeException, exc_id)
        row.last_seen_at = datetime.now(timezone.utc) + timedelta(minutes=5)  # it came back
        await db.commit()
        async def tell(project_id, text, meta):
            told.append(text)
        assert (await watch.check(db, now=datetime.now(timezone.utc) + timedelta(minutes=6), tell=tell))["reverted"] == 1
        await db.commit()
        [w] = (await db.execute(select(LearningWatch))).scalars().all()
        assert w.status == "reverted" and w.reason == "the same error came back"
    assert (out / FILE).read_text() == built
    assert await _status(exc_id) == "open"
    assert told and "undid my fix" in told[0]


@pytest.mark.asyncio
async def test_the_same_error_in_a_second_app_takes_the_first_apps_fix(test_db, auth_client, org_id, tmp_path, smith):
    first, second = _app(tmp_path, "one"), _app(tmp_path, "two")
    pid1, _ = await _project(auth_client, org_id, first)
    assert (await _heal(pid1))["status"] == "resolved"
    assert len(smith.calls) == 1
    pid2, exc2 = await _project(auth_client, org_id, second)
    result = await _heal(pid2)
    assert result["status"] == "resolved", result
    assert len(smith.calls) == 1  # no new reasoning: Smith was not asked
    assert (second / FILE).read_text() == smith.fix
    assert await _status(exc2) == "resolved"


@pytest.mark.asyncio
async def test_a_fix_nobody_can_show_is_needed_is_not_applied(test_db, auth_client, org_id, tmp_path, smith, monkeypatch):
    monkeypatch.setattr(heal, "RUNNER_FACTORY", _NeverFails)
    out = _app(tmp_path, "blog")
    built = (out / FILE).read_text()
    pid, exc_id = await _project(auth_client, org_id, out)
    result = await _heal(pid)
    assert result["status"] == "attempted" and "could not be made to fail" in result["reason"]
    assert (out / FILE).read_text() == built  # Smith's edit is not left live
    assert await _status(exc_id) == "open"


@pytest.mark.asyncio
async def test_a_fix_that_does_not_compile_is_not_applied(test_db, auth_client, org_id, tmp_path, smith):
    smith.fix = "export const total = SYNTAX(;\n"
    out = _app(tmp_path, "pos")
    built = (out / FILE).read_text()
    pid, _ = await _project(auth_client, org_id, out)
    result = await _heal(pid)
    assert "does not compile" in result["reason"]
    assert (out / FILE).read_text() == built


def test_the_failing_action_is_read_from_the_error():
    assert proof.action_of({"workflow_id": "FLOW-2"}) == {"kind": "workflow", "workflow": "FLOW-2", "as": ""}
    assert proof.action_of({"request_url": "https://x.app/api/orders?page=2", "request_method": "post"}) == \
        {"kind": "request", "method": "POST", "path": "/api/orders?page=2", "as": ""}
    assert proof.action_of({"request_url": "https://x.app/orders"})["kind"] == "page"
    assert proof.action_of({"page_route": "/orders"}) == {"kind": "page", "route": "/orders", "as": ""}
    assert proof.action_of({"message": "x"}) is None


@pytest.mark.asyncio
async def test_a_turn_waits_while_a_heal_holds_the_app(tmp_path):
    import asyncio

    from services.learning import applock
    from services.run_registry import work_in_flight

    async with applock.hold(tmp_path, "self-heal"):
        assert applock.holder(tmp_path)["who"] == "self-heal"
        assert work_in_flight(tmp_path) and not work_in_flight(tmp_path, ignore_lock=True)
        assert await applock.wait_free(tmp_path, wait_s=0.2, poll_s=0.05) is False
        with pytest.raises(applock.Busy):
            async with applock.hold(tmp_path, "another heal", wait_s=0.1, poll_s=0.05):
                pass
    assert applock.holder(tmp_path) is None and await applock.wait_free(tmp_path)


@pytest.mark.asyncio
async def test_a_fix_kept_in_two_apps_reaches_a_third_before_it_fails(test_db, auth_client, org_id, tmp_path, smith,
                                                                      monkeypatch):
    """Kept after the watch in two apps, a change to a file every app has the same
    becomes a learned heal; a third app with the same code gets it on a copy first."""
    from database import async_session
    from models.learning import LearningWatch
    from services.learning import events, fixes
    from sqlalchemy import select

    monkeypatch.setattr(fixes, "_same_everywhere", lambda rel: rel.startswith("app/src/lib/"))
    apps = [_app(tmp_path, n) for n in ("first", "second")]
    pids = []
    for out in apps:
        pid, _ = await _project(auth_client, org_id, out)
        pids.append(pid)
        assert (await _heal(pid))["status"] == "resolved"
    async with async_session() as db:
        assert (await watch.check(db, now=datetime.now(timezone.utc) + timedelta(hours=25)))["kept"] == 2
        await db.commit()
        await events.flush_quietly(db)
        [sig] = await fixes.draft_heals(db)
        await db.commit()
    third = _app(tmp_path, "third")
    pid3, exc3 = await _project(auth_client, org_id, third)
    told = []
    async with async_session() as db:
        async def tell(project_id, text, meta):
            told.append(meta)
        [out] = await heal.apply_learned(db, pid3, str(third), tell=tell)
        await db.commit()
    assert out.applied and (third / FILE).read_text() == smith.fix
    assert len(smith.calls) == 1  # only the first app needed reasoning
    assert told and told[0]["watch"]["undo"] and told[0]["commit"] == out.commit
    async with async_session() as db:
        assert await heal.apply_learned(db, pid3, str(third)) == []  # once per app


@pytest.mark.asyncio
async def test_with_no_room_for_a_proof_copy_smith_is_not_asked(test_db, auth_client, org_id, tmp_path, smith,
                                                                monkeypatch):
    """A fix is applied only once proven on a copy: with no disk for the copy, the heal waits, the error stays open
    and nothing is spent on a turn whose fix would be put back."""
    out = _app(tmp_path, "shop")
    built = proof.head(out)
    pid, exc_id = await _project(auth_client, org_id, out)
    monkeypatch.setattr(proof, "DISK_FLOOR_GB", 10**6)
    result = await _heal(pid)
    assert result["status"] == "deferred" and "not enough disk for a copy" in result["reason"], result
    assert smith.calls == [] and _Runner.tries == []
    assert await _status(exc_id) == "open"
    assert proof.head(out) == built and (out / FILE).read_text() != smith.fix
