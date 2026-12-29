"""The learning stream: scrubbed at the source, spooled without a database, flushed
with the app's organisation and its choice to contribute, aged into counts."""
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from services.learning import components, events
from services.learning.scrub import scrub, scrub_text


def test_personal_values_are_replaced_and_their_keys_dropped():
    text = scrub_text("Failed for jane.doe@example.com from 10.0.0.12, card 4242 4242 4242 4242, "
                      "call +44 20 7946 0958, Bearer abcdefghijklmnop, see https://x.io/a?token=zz")
    for gone in ("jane.doe", "10.0.0.12", "4242 4242", "7946", "abcdefghijklmnop", "token=zz"):
        assert gone not in text
    assert "<email>" in text and "<ip>" in text and "https://x.io/a?<query>" in text
    clean = scrub({"email": "a@b.co", "password": "x", "user": {"firstName": "J", "role": "admin"},
                   "rows": list(range(80))})
    assert "email" not in clean and "password" not in clean
    assert clean["user"] == {"role": "admin"}
    assert len(clean["rows"]) == 51


def test_two_errors_that_differ_only_in_whose_data_read_the_same():
    a = scrub_text("No order for amy@example.com")
    b = scrub_text("No order for bob@example.org")
    assert a == b


def test_components_from_nodes_and_files():
    assert components.of_node("data_model:data_model") == "data_model"
    assert components.of_node("page_code:ui_engineer") == "pages"
    assert components.of_node("workflow_steps") == "workflows"
    assert components.of_node("business_rules") == "business_rules"
    assert components.of_file("app/(app)/orders/page.tsx") == "pages"
    assert components.of_file("prisma/schema.prisma") == "data_model"
    assert components.of_file("src/app/tokens.css") == "design"


def test_record_spools_without_a_database_and_never_raises(tmp_path, monkeypatch):
    app = tmp_path / "abc123"
    events.pin_release(app, "run-1", release_id=4)
    eid = events.record("build.repair", output_dir=app, node="page_code", component="pages",
                        payload={"subject": "Orders", "email": "x@y.co"},
                        evidence="Traceback ... jane@example.com")
    assert eid
    [line] = events.spooled()
    assert line["app"] == "abc123" and line["release_id"] == 4
    assert "email" not in line["payload"]
    assert "jane@" not in json.dumps(line)
    # A spool that cannot be written loses the event, not the work.
    monkeypatch.setenv("FORGE_LEARNING_DIR", "/dev/null/nope")
    assert events.record("build.node") is None


def test_large_evidence_goes_to_the_store(tmp_path):
    stack = "\n".join(f"  at render (app/orders/page.tsx:{i}:7)" for i in range(200))
    eid = events.record("runtime.error", evidence={"stack": stack})
    assert eid
    [line] = events.spooled()
    assert line["evidence_key"]
    assert events.get_evidence(line["evidence_key"])["stack"] == stack


@pytest.mark.asyncio
async def test_flush_fills_in_the_project_and_the_orgs_choice(test_db, tmp_path):
    from sqlalchemy import select

    from database import async_session
    from models.learning import LearningEvent
    from models.org import Organization
    from models.project import Project

    on, off = uuid.uuid4(), uuid.uuid4()
    p_on, p_off = uuid.uuid4(), uuid.uuid4()
    async with async_session() as db:
        db.add(Organization(id=on, name="A", slug=f"a-{on.hex[:6]}"))
        db.add(Organization(id=off, name="B", slug=f"b-{off.hex[:6]}",
                            settings={"learning": {"contributes": False}}))
        await db.flush()
        db.add(Project(id=p_on, org_id=on, name="A", owner_id=uuid.uuid4(), output_dir=str(tmp_path / "appon")))
        db.add(Project(id=p_off, org_id=off, name="B", owner_id=uuid.uuid4(), output_dir=str(tmp_path / "appoff")))
        await db.commit()
    events.record("build.node", app="appon", outcome="ok")
    events.record("build.node", app="appoff", outcome="ok")
    events.record("build.node", app="unknown-app", outcome="ok")
    async with async_session() as db:
        assert await events.flush(db) == 3
        assert await events.flush(db) == 0
        rows = {r.app: r for r in (await db.execute(select(LearningEvent))).scalars()}
    assert rows["appon"].project_id == p_on and rows["appon"].org_id == on and rows["appon"].contributes
    assert rows["appoff"].org_id == off and not rows["appoff"].contributes
    assert rows["unknown-app"].project_id is None
    assert events.spooled() == []


@pytest.mark.asyncio
async def test_old_detail_becomes_monthly_counts_and_an_org_can_be_erased(test_db):
    from sqlalchemy import func, select

    from database import async_session
    from models.learning import LearningEvent, LearningEventCount

    now = datetime(2026, 12, 28, tzinfo=timezone.utc)
    oid = uuid.uuid4()
    async with async_session() as db:
        for days in (200, 120, 100, 5):
            db.add(LearningEvent(at=now - timedelta(days=days), kind="build.repair", component="pages",
                                 outcome="repaired", org_id=oid, cost_usd=0.5, payload={}))
        await db.commit()
        result = await events.age_out(db, now=now)
        assert result["rolled_up"] == 3
        assert (await db.execute(select(func.count()).select_from(LearningEvent))).scalar() == 1
        counts = (await db.execute(select(LearningEventCount))).scalars().all()
        assert sum(c.events for c in counts) == 3
        assert await events.erase_org(db, oid) == 1
        assert (await db.execute(select(func.count()).select_from(LearningEvent))).scalar() == 0


def test_a_build_pins_the_current_release(tmp_path):
    assert events.current_release() == 1
    events.set_current_release(7)
    assert events.pin_release(tmp_path / "app") == 7
    assert events.pinned_release(tmp_path / "app") == 7
