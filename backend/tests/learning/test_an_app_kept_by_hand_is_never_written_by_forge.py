"""An app kept by hand (its folder holds `.forge/kept-by-hand`) is never written by Forge's learning.

Every route that could write into it is tried: the heal (before Smith is asked), a fix proven in another app,
a learned fix (one app, and the nightly pass), the watch taking a fix back out, the owner's one-click undo, and
the nightly statements. In each, not one byte of the app's folder changes. The errors stay open and say why,
and learning still reads the app (the nightly audits).
"""
import hashlib
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from services.learning import events, heal, silent, watch
from tests.learning.test_a_runtime_error_is_proven_fixed_applied_and_watched import (  # noqa: F401 — the fixture
    FILE, _app, _heal, _project, _status, smith)

MARK = events.KEPT_BY_HAND


def _keep_by_hand(out: Path, said: str = "hand-made changes; a sync would undo them") -> None:
    (out / MARK).parent.mkdir(parents=True, exist_ok=True)
    (out / MARK).write_text(said)


def _tree(out: Path) -> dict[str, str]:
    """Every file and folder of the app, .git included, with its content."""
    seen = {}
    for p in sorted(out.rglob("*")):
        rel = str(p.relative_to(out))
        seen[rel] = "dir" if p.is_dir() else hashlib.sha1(p.read_bytes()).hexdigest()
    return seen


async def _summary(exc_id):
    from database import async_session
    from models.runtime_exception import RuntimeException

    async with async_session() as db:
        return (await db.get(RuntimeException, exc_id)).resolution_summary or ""


def test_the_mark_is_read_and_an_unreadable_one_counts():
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        out = Path(d)
        assert events.kept_by_hand(out) is None and events.kept_by_hand(None) is None
        _keep_by_hand(out, "")
        assert events.kept_by_hand(out) == "the app is kept by hand, so Forge does not write into it"
        _keep_by_hand(out, "  changes\n made by hand  ")
        assert events.kept_by_hand(out).endswith("(changes made by hand)")
        (out / MARK).unlink()
        (out / MARK).mkdir()  # there, but not a file: still kept
        assert events.kept_by_hand(out) == "the app is kept by hand, so Forge does not write into it"
        (out / MARK).rmdir()
        _keep_by_hand(out, "x")
        if os.geteuid() != 0:
            os.chmod(out / MARK, 0)
            try:
                assert events.kept_by_hand(out) == "the app is kept by hand, so Forge does not write into it"
            finally:
                os.chmod(out / MARK, 0o644)


@pytest.mark.asyncio
async def test_a_heal_never_starts_and_the_error_stays_open_saying_why(test_db, auth_client, org_id, tmp_path, smith):
    out = _app(tmp_path, "kept")
    _keep_by_hand(out)
    before = _tree(out)
    pid, exc_id = await _project(auth_client, org_id, out)
    result = await _heal(pid)
    assert result["status"] == "deferred" and "kept by hand" in result["reason"], result
    assert smith.calls == []  # Smith was never asked, so no turn wrote into the folder
    assert _tree(out) == before
    assert await _status(exc_id) == "open"
    assert "kept by hand" in await _summary(exc_id) and "Fix it by hand" in await _summary(exc_id)


@pytest.mark.asyncio
async def test_a_fix_proven_in_another_app_is_not_brought_in(test_db, auth_client, org_id, tmp_path, smith):
    from database import async_session

    first = _app(tmp_path, "first")
    pid1, _ = await _project(auth_client, org_id, first)
    assert (await _heal(pid1))["status"] == "resolved"
    kept = _app(tmp_path, "kept")
    _keep_by_hand(kept)
    before = _tree(kept)
    pid2, exc2 = await _project(auth_client, org_id, kept)
    assert (await _heal(pid2))["status"] == "deferred"
    # Past the heal's own check too: the route from another app stops before its first check-only step,
    async with async_session() as db:
        assert await heal.try_similar(db, pid2, str(kept), [{"id": exc2, "kind": "workflow", "message": "x",
                                                              "workflow_id": "FLOW-1", "source_file": FILE}]) is None
        # and the one place a fix is written refuses it, whatever reached it.
        from services.learning import proof
        patch = "--- a/%s\n+++ b/%s\n@@ -1 +1 @@\n-export const total = BUG;\n+export const total = 0;\n" % (FILE, FILE)
        out = await heal._apply(db, pid2, str(kept), [], patch, proof.Proof(passed=True), why="w",
                                before=proof.head(kept), touched={})
    assert not out.applied and "kept by hand" in out.why
    assert len(smith.calls) == 1
    assert _tree(kept) == before
    assert await _status(exc2) == "open"


@pytest.mark.asyncio
async def test_a_learned_fix_is_not_tried_nor_noted(test_db, auth_client, org_id, tmp_path, smith, monkeypatch):
    from database import async_session
    from services.learning import fixes

    monkeypatch.setattr(fixes, "heals", lambda with_patch=False: [
        {"signature": "s1", "patch": "--- a/x\n+++ b/x\n", "why": "a fix kept in two apps", "apps": 2}])
    kept = _app(tmp_path, "kept")
    _keep_by_hand(kept)
    before = _tree(kept)
    pid, _ = await _project(auth_client, org_id, kept)
    async with async_session() as db:
        assert await heal.apply_learned(db, pid, str(kept)) == []
    assert _tree(kept) == before  # not even .forge/learning/heals-applied.json

    # The nightly pass leaves it out before it takes the app's lock.
    monkeypatch.setenv("FORGE_SELF_HEAL", "1")
    monkeypatch.setattr(events, "paused", lambda: False)
    monkeypatch.setattr(silent, "recent_apps", _recent([(pid, str(kept))]))
    tried = []
    monkeypatch.setattr(heal, "apply_learned", lambda db, p, o, **kw: tried.append(o))
    async with async_session() as db:
        assert await heal.apply_learned_everywhere(db) == {"apps": 0, "applied": 0}
    assert tried == [] and _tree(kept) == before


def _recent(apps):
    async def recent_apps(db, *, now=None, limit=0):
        return apps
    return recent_apps


@pytest.mark.asyncio
async def test_the_watch_leaves_the_fix_in_and_opens_the_error_again(test_db, auth_client, org_id, tmp_path, smith):
    from database import async_session
    from models.learning import LearningWatch
    from models.runtime_exception import RuntimeException
    from sqlalchemy import select

    out = _app(tmp_path, "later")
    pid, exc_id = await _project(auth_client, org_id, out)
    assert (await _heal(pid))["status"] == "resolved"
    _keep_by_hand(out)  # marked after the fix went in
    before = _tree(out)
    told = []
    async with async_session() as db:
        row = await db.get(RuntimeException, exc_id)
        row.last_seen_at = datetime.now(timezone.utc) + timedelta(minutes=5)  # it came back
        await db.commit()

        async def tell(project_id, text, meta):
            told.append(text)
        got = await watch.check(db, now=datetime.now(timezone.utc) + timedelta(minutes=6), tell=tell)
        await db.commit()
        assert (got["held"], got["reverted"]) == (1, 0)
        [w] = (await db.execute(select(LearningWatch))).scalars().all()
        assert w.status == "held" and "kept by hand" in w.reason
        # Held, not watched again: the next pass leaves it.
        assert (await watch.check(db, now=datetime.now(timezone.utc) + timedelta(minutes=7), tell=tell))["held"] == 0
    assert _tree(out) == before and (out / FILE).read_text() == smith.fix
    assert await _status(exc_id) == "open" and "kept by hand" in await _summary(exc_id)
    assert told and "left it in" in told[0] and "Take it out by hand" in told[0]


@pytest.mark.asyncio
async def test_the_owners_undo_is_refused_with_the_reason(test_db, auth_client, org_id, tmp_path, smith):
    from services.learning import proof

    out = _app(tmp_path, "undo")
    pid, _ = await _project(auth_client, org_id, out)
    assert (await _heal(pid))["status"] == "resolved"
    commit = proof.head(out)
    _keep_by_hand(out)
    before = _tree(out)
    resp = await auth_client.post(f"/api/projects/{pid}/self-heal/{commit}/undo")
    assert resp.status_code == 409 and "kept by hand" in resp.json()["detail"], resp.text
    assert _tree(out) == before and (out / FILE).read_text() == smith.fix


def test_the_nightly_check_reads_the_app_but_keeps_no_statements_in_it(tmp_path, monkeypatch):
    from services.learning import statements

    def refresh(output_dir):
        # As for an app with a definition: its statements are kept in its folder.
        statements.write(output_dir, {"statements": [{"id": "s1", "kind": "page"}], "results": {}})
        return [{"id": "s1", "kind": "page"}]
    monkeypatch.setattr(statements, "refresh", refresh)
    out = tmp_path / "kept"
    (out / "app" / "src").mkdir(parents=True)
    (out / "app" / "src" / "page.tsx").write_text("export default function P() { return <button>Go</button> }\n")
    _keep_by_hand(out)
    before = _tree(out)

    def no_copy(_):
        raise AssertionError("no copy of an app kept by hand is run for its statements")
    got = silent.check_app(out, None, runner_factory=no_copy)
    assert got["statements"] == 0 and set(got) == {"statements", "silent", "buttons", "accessibility"}
    assert _tree(out) == before and not (out / ".forge" / "expects.json").exists()
