"""The same fault on different apps becomes one pattern, titled in words that
name no app, and a candidate for a lesson once three apps have it."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from services.learning import signatures

NOW = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)


def test_an_apps_own_names_never_reach_the_title():
    for message in ('column shop_orders.total_due does not exist', 'column "total_due" does not exist',
                    'relation "acme_orders" does not exist'):
        title = signatures.generalise(message)
        assert "total_due" not in title and "acme" not in title and "shop_orders" not in title
    assert signatures.generalise("invalid input syntax for type uuid: \"••••\"") == \
        "invalid input syntax for type uuid: <value>"
    assert signatures.generalise("Cannot read properties of undefined (reading 'total')") == \
        "Cannot read properties of undefined (reading <name>)"


def test_one_fault_on_two_apps_has_one_signature():
    a = signatures.for_runtime_error("page_render", "column a_orders.total does not exist",
                                     "at Orders (webpack-internal:///./app/orders/page.tsx:12:5)")
    b = signatures.for_runtime_error("page_render", "column b_invoices.amount does not exist",
                                     "at Invoices (app/invoices/page.tsx:40:1)")
    assert a == b
    assert a != signatures.for_runtime_error("workflow", "column a_orders.total does not exist")
    assert signatures.for_build("page_code:PAGE-1", "repair", "Reads field total the model lacks") == \
        signatures.for_build("page_code:PAGE-9", "repair", "Reads field amount the model lacks")


def test_the_apps_own_frames_are_kept_and_library_frames_dropped():
    stack = ("TypeError: x\n    at Orders (webpack-internal:///./app/orders/page.tsx:12:5)\n"
             "    at renderWithHooks (node_modules/react-dom/cjs/x.js:1:2)\n"
             "    at loadOrders (app/(app)/orders/load.ts:44:9)")
    assert signatures.app_frames(stack) == ["app/<route>/page.tsx", "loadOrders@app/<file>"]


@pytest.mark.asyncio
async def test_three_apps_make_a_candidate_and_a_hand_set_status_stays(test_db):
    from sqlalchemy import select

    from database import async_session
    from models.learning import LearningEvent, LearningPattern
    from services.learning import patterns

    sig = signatures.for_build("page_code", "repair", "reads a field the model lacks")
    other = signatures.for_text("something else")
    async with async_session() as db:
        for i, app in enumerate(("a1", "a2", "a3", "a3")):
            db.add(LearningEvent(at=NOW - timedelta(days=i), kind="build.repair", signature=sig, app=app,
                                 component="pages", node=f"page_code:PAGE-{i}", org_id=uuid.uuid4(),
                                 payload={"reason": "Reads field 'total' the model lacks"}))
        db.add(LearningEvent(at=NOW - timedelta(days=20), kind="build.failed", signature=other, app="a1",
                             component="workflows", node="workflow_steps", payload={"reason": "x"}))
        await db.commit()
        result = await patterns.rebuild(db, now=NOW)
        assert result == {"patterns": 2, "candidates": 1}
        found = {p.signature: p for p in (await db.execute(select(LearningPattern))).scalars()}
        p = found[sig]
        assert (p.events, p.apps, p.orgs, p.status, p.node) == (4, 3, 4, "candidate", "page_code")
        assert "total" not in p.title and p.title.startswith("page_code:")
        assert p.trend == "new"
        assert found[other].status == "no_lesson" and found[other].trend == "quiet"
        p.status = "not_a_fault"
        await db.commit()
        await patterns.rebuild(db, now=NOW)
        await db.refresh(p)
        assert p.status == "not_a_fault"


@pytest.mark.asyncio
async def test_one_runtime_error_with_a_stack_is_enough(test_db):
    from sqlalchemy import select

    from database import async_session
    from models.learning import LearningEvent, LearningPattern
    from services.learning import patterns

    async with async_session() as db:
        db.add(LearningEvent(at=NOW, kind="runtime.error", signature="s1", app="a1", component="pages",
                             payload={"message": "boom", "evidence": {"stack": "at x (app/a/page.tsx:1:1)"}}))
        await db.commit()
        await patterns.rebuild(db, now=NOW)
        [p] = (await db.execute(select(LearningPattern))).scalars().all()
        assert p.status == "candidate" and p.has_stack


def test_a_repair_brief_is_split_into_its_findings_and_each_has_a_shape():
    brief = ("The observer reviewed your output and found it incomplete. Author it again.\n\n"
             "- [Observer↔Requirement] PAGE-001: REQ-004: The list omits the status column the requirement asks for\n"
             "- [Navigation↔Page] PAGE-002: dashboard page is not reachable from navigation\n"
             "- [Data↔Database] ENTITY-3: the sample values of Person name Amina Haddad, Fatima Noor, Omar Ali as the owner")
    found = signatures.findings(brief)
    assert [t for t, _ in found] == ["Observer↔Requirement", "Navigation↔Page", "Data↔Database"]
    assert [signatures.shape_of(w) for _, w in found] == [
        "leaves out what was asked", "is not reachable", "sample data does not fit"]
    assert signatures.findings("Navigation↔Page: entity_list page is not reachable") == [
        ("Navigation↔Page", "entity_list page is not reachable")]


def test_people_and_client_words_never_reach_a_title():
    from services.learning.scrub import scrub_text

    text = "the sample values of Person name Amina Haddad, Fatima Noor, Omar Ali as the owner on ACMECORP jobs"
    for gone in ("Amina", "Fatima", "Omar", "ACMECORP"):
        assert gone not in signatures.generalise(text)
    assert "Haddad" not in scrub_text("assigned to Amina Haddad yesterday")
    assert scrub_text("Rename Customers to Clients") == "Rename Customers to Clients"


def test_the_runtime_shape_is_one_whether_the_name_is_quoted_or_not():
    assert signatures.for_runtime_error("page_render", 'column "total" does not exist') == \
        signatures.for_runtime_error("page_render", "column orders.total does not exist")


@pytest.mark.asyncio
async def test_a_repair_line_becomes_one_event_per_finding(tmp_path, monkeypatch):
    from services.learning import adapters, events

    monkeypatch.setattr(adapters, "_stamp_later", lambda *a, **k: None)
    adapters.from_run_event(tmp_path / "app", "20261228-1-abc", {
        "event": "observer:repair", "node": "page_contracts", "subject": "PAGE-1", "round": 1, "of": 2,
        "reason": "Fixed opening.\n- [Navigation↔Page] PAGE-1: is not reachable\n- [Observer↔Requirement] x: omits the date"})
    got = [e for e in events.spooled() if e["kind"] == "build.repair"]
    assert [(e["payload"]["check"], e["payload"]["shape"]) for e in got] == [
        ("Navigation↔Page", "is not reachable"), ("Observer↔Requirement", "leaves out what was asked")]
