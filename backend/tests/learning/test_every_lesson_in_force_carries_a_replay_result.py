"""Every lesson in force is run against its cases: caught where it was seen,
quiet where it was not. A check that flags clean steps is a regression the hard
rules refuse. Silent failures and dead buttons reach the stream without the
app being written."""
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from services.learning import events, hard_rules, signatures

NOW = datetime.now(timezone.utc)


async def _lesson_in_force(db):
    from models.learning import LearningEvent
    from services.learning import patterns, pipeline

    sig = signatures.for_finding("page_contracts", "Navigation↔Page", "page is not reachable")
    for i, app in enumerate(("a1", "a2", "a3")):
        db.add(LearningEvent(at=NOW - timedelta(hours=i + 1), kind="build.repair", signature=sig, app=app,
                             org_id=uuid.uuid4(), component="pages", node=f"page_contracts:PAGE-{i}",
                             payload={"check": "Navigation↔Page", "shape": "is not reachable"}))
    for app in ("c1", "c2"):  # the same step passed in two other apps
        db.add(LearningEvent(at=NOW, kind="build.node", app=app, component="pages", node="page_contracts:PAGE-1",
                             outcome="ok", payload={}))
    await db.commit()
    await patterns.rebuild(db)
    await db.commit()
    return sig, pipeline


@pytest.mark.asyncio
async def test_a_lesson_is_caught_where_seen_and_quiet_where_not(test_db):
    from database import async_session
    from services.learning import lessons, replay

    def judge(case, lesson):  # the observer, told the lesson, finds the fault only where it was
        return not (case["inputs"] or {}).get("clean")

    async with async_session() as db:
        _sig, pipeline = await _lesson_in_force(db)
        [done] = (await pipeline.propose(db, use_model=False, judge=judge))["lessons"]
        assert done["status"] == "in_force"
        _lesson, version = await lessons.current(db, done["lesson"])
        assert version.proof["replay"] == {"cases": 3, "passed": 3, "not_run": 0}
        assert version.proof["library"] == {"run": 2, "regressions": 0, "not_run": 0}
        result = await replay.result_for(db, done["lesson"])
        assert (result["cases"], result["passed"], result["library"]) == (3, 3, {"run": 2, "regressions": 0})
        assert (await replay.run_in_force(db, judge=judge))["run"] == 0  # fresh: not run again
        assert (await replay.run_in_force(db, judge=judge, force=True))["run"] == 1


@pytest.mark.asyncio
async def test_a_check_that_flags_clean_steps_is_refused(test_db):
    from database import async_session

    async with async_session() as db:
        _sig, pipeline = await _lesson_in_force(db)
        [done] = (await pipeline.propose(db, use_model=False, judge=lambda case, lesson: True))["lessons"]
        assert done["status"] == "rejected"


def test_without_a_model_the_static_proof_stands_and_says_what_did_not_run():
    v = {"statement": "Every page must be reachable from the navigation.", "components": ["pages"],
         "rung": "check", "scope": {"level": "platform"}, "carrier": {"kind": "check"},
         "proof": {"kind": "static", "passed": True, "replay": {"cases": 0, "passed": 0, "not_run": 3}}}
    [own] = [r for r in hard_rules.check(v, contributing_orgs=3) if r.rule == "passes_its_own_cases"]
    assert own.passed and "3 cases not run" in own.detail


def test_the_nightly_check_finds_what_broke_silently_and_reads_buttons_without_writing(tmp_path, monkeypatch):
    from services.learning import silent, statements

    app = tmp_path / "app1"
    (app / "app" / "src" / "schemas").mkdir(parents=True)
    schema = app / "app" / "src" / "schemas" / "orders.json"
    schema.write_text(json.dumps({"type": "page", "children": [{"type": "button", "props": {"label": "Archive everything"}}]}))
    items = [{"id": "page:/orders", "kind": "page", "route": "/orders", "says": "/orders opens without an error"}]
    monkeypatch.setattr(statements, "refresh", lambda out: items)
    statements.write(app, {"statements": items, "results": {"page:/orders": {"passed": True}}})

    class Runner:
        def __init__(self, out): pass
        def statements(self, items): return {"page:/orders": {"passed": False, "said": "HTTP 500"}}
        def close(self): pass

    before = schema.read_text()
    got = silent.check_app(app, None, runner_factory=Runner)
    assert got["silent"] == 1 and got["statements"] == 1
    [ev] = [e for e in events.spooled() if e["kind"] == "runtime.silent"]
    assert ev["payload"]["statement"] == "page:/orders" and ev["signature"]
    assert schema.read_text() == before  # the audit reported; it did not rewire the page
    # Run again: still failing is not news.
    assert silent.check_app(app, None, runner_factory=Runner)["silent"] == 0


def test_statements_come_from_the_definition():
    from services.learning.statements import derive

    doc = {"pages": [{"route": "/orders", "roles": ["staff"]}, {"route": "/orders/[id]"}],
           "workflows": [{"id": "FLOW-1", "name": "Place order", "trigger": {"type": "form"}},
                         {"id": "FLOW-2", "trigger": {"type": "schedule"}}],
           "entities": [{"name": "Order"}]}
    got = {s["id"]: s for s in derive(doc)}
    assert set(got) == {"page:/orders", "workflow:FLOW-1", "list:order"}
    assert got["page:/orders"]["as"] == "staff"


@pytest.mark.asyncio
async def test_another_organisations_own_code_never_travels(test_db, auth_client, org_id, tmp_path):
    from database import async_session
    from models.learning import LearningEvent
    from models.project import Project
    from services.learning import fixes

    resp = await auth_client.post(f"/api/orgs/{org_id}/projects", json={"name": "Donor"})
    donor = uuid.UUID(resp.json()["id"])
    sig = "ab" * 16
    async with async_session() as db:
        p = await db.get(Project, donor)
        p.output_dir = str(tmp_path / "donor")
        (tmp_path / "donor" / ".forge" / "learning" / "fixes").mkdir(parents=True)
        (tmp_path / "donor" / ".forge" / "learning" / "fixes" / f"{sig}.patch").write_text("diff")
        for files in (["app/src/app/orders/page.tsx"],):
            db.add(LearningEvent(at=NOW, kind="heal.proven", signature=sig, project_id=donor, org_id=uuid.UUID(org_id),
                                 payload={"files": files, "why": "x"}))
        await db.commit()
        assert len(await fixes.similar(db, sig, org_id=org_id)) == 1          # the same organisation
        assert await fixes.similar(db, sig, org_id=str(uuid.uuid4())) == []   # its page code stays with it


@pytest.mark.asyncio
async def test_the_owner_undoes_a_fix_in_one_click(test_db, auth_client, org_id, tmp_path):
    import subprocess

    from database import async_session
    from models.learning import LearningWatch
    from models.project import Project
    from services.learning import watch

    out = tmp_path / "undo"
    out.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@e.com"], ["config", "user.name", "t"]):
        subprocess.run(["git", *args], cwd=out, check=True)
    (out / "f.ts").write_text("bad\n")
    subprocess.run(["git", "add", "-A"], cwd=out, check=True)
    subprocess.run(["git", "commit", "-qm", "a"], cwd=out, check=True)
    (out / "f.ts").write_text("good\n")
    subprocess.run(["git", "commit", "-qam", "fix"], cwd=out, check=True)
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=out, capture_output=True, text=True).stdout.strip()
    resp = await auth_client.post(f"/api/orgs/{org_id}/projects", json={"name": "Undo"})
    pid = uuid.UUID(resp.json()["id"])
    async with async_session() as db:
        (await db.get(Project, pid)).output_dir = str(out)
        await watch.start(db, project_id=pid, output_dir=out, commit=commit, previous_commit=None,
                          signatures=[], files=["f.ts"], exception_ids=[], proof={})
        await db.commit()
    r = await auth_client.post(f"/api/projects/{pid}/self-heal/{commit}/undo")
    assert r.status_code == 200, r.text
    assert (out / "f.ts").read_text() == "bad\n"
    async with async_session() as db:
        from sqlalchemy import select
        [w] = (await db.execute(select(LearningWatch))).scalars().all()
        assert w.status == "undone"
