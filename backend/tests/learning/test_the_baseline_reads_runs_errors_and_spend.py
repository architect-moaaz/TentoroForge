"""The baseline reads build runs from the app folder, errors and spend, and names no one."""
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from services.learning.measures import App, RuntimeError_, baseline, build_runs, blueprint_commits, to_markdown

NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)


def _runs(tmp_path):
    runs = tmp_path / ".forge" / "runs"
    runs.mkdir(parents=True)
    (runs / "20261201-090000-abc123.jsonl").write_text("\n".join(json.dumps(e) for e in [
        {"event": "run:start", "at": "2026-12-01T09:00:00Z"},
        {"event": "observer:repair", "at": "2026-12-01T09:05:00Z"},
        {"event": "observer:repair", "at": "2026-12-01T09:06:00Z"},
        {"event": "node:failed", "at": "2026-12-01T09:07:00Z"},
        {"event": "run:end", "at": "2026-12-01T09:30:00Z"},
    ]))
    # a Smith turn's own ledger is not a build
    (runs / "20261202-090000-def456-smith-turn.jsonl").write_text(json.dumps({"event": "run:end", "at": "2026-12-02T09:00:00Z"}))
    bp = tmp_path / ".forge" / "blueprint"
    bp.mkdir(parents=True)
    (bp / "current.json").write_text(json.dumps({"changeHistory": [{"at": "2026-12-01T09:10:00+00:00"}]}))


def test_build_runs_leave_out_job_ledgers(tmp_path):
    _runs(tmp_path)
    found = build_runs(tmp_path)
    assert len(found) == 1
    assert found[0].repairs == 2 and found[0].failed == 1
    assert len(blueprint_commits(tmp_path)) == 1


def test_errors_spend_and_repairs(tmp_path):
    _runs(tmp_path)
    app = App(key="k1", runs=build_runs(tmp_path),
              errors=[RuntimeError_(NOW - timedelta(days=3), NOW - timedelta(days=1), 6)])
    usage = [
        {"ts": "2026-12-01T09:01:00Z", "project": "k1", "kind": "generation", "est_cost_usd": 3.0},
        {"ts": "2026-12-03T09:01:00Z", "project": "k1", "kind": "smith", "est_cost_usd": 1.5},
        {"ts": "2025-01-01T00:00:00Z", "project": "k1", "kind": "generation", "est_cost_usd": 99},
    ]
    b = baseline([app], usage, since=NOW - timedelta(days=28), until=NOW)
    assert b.runtime_errors == 6
    assert b.runtime_errors_per_app_week == 1.5
    assert b.repairs_per_build == 2
    assert b.cost_per_app_usd == 4.5 and b.cost_per_app_build_usd == 3.0 and b.cost_per_app_smith_usd == 1.5
    table = to_markdown(b)
    assert "k1" not in table
    assert "| Repairs per build | 2 |" in table


@pytest.mark.asyncio
async def test_the_loader_reads_the_database(test_db, tmp_path):
    from database import async_session
    from models.project import Conversation, MessageRole, Project
    from models.runtime_exception import RuntimeException, RuntimeExceptionKind
    from services.learning.baseline_sources import load_apps

    _runs(tmp_path)
    from models.org import Organization

    pid, oid = uuid.uuid4(), uuid.uuid4()
    async with async_session() as db:
        db.add(Organization(id=oid, name="O", slug=f"o-{oid.hex[:8]}"))
        await db.flush()
        db.add(Project(id=pid, org_id=oid, name="T", owner_id=uuid.uuid4(), output_dir=str(tmp_path)))
        await db.flush()
        db.add(Conversation(project_id=pid, role=MessageRole.user, content="The total is wrong",
                            created_at=datetime(2026, 12, 1, 10)))
        db.add(RuntimeException(project_id=pid, kind=RuntimeExceptionKind.page_render, message="x",
                                dedup_key="d1", occurrence_count=4))
        await db.commit()
        apps = await load_apps(db, since=datetime(2026, 11, 1, tzinfo=timezone.utc))
    app = next(a for a in apps if a.key == tmp_path.name)
    assert len(app.runs) == 1
    assert app.messages[0].role == "user" and app.messages[0].content == "The total is wrong"
    assert app.errors[0].occurrences == 4
