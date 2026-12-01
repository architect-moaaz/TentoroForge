"""An app agent's sign-off rate reaches the platform's Insights: the share of the changes it asked to make that people agreed to.

Why (2026-11-27): a change an app's agent wants to make waits for the person's Go ahead or Cancel, but nothing counted the answers,
so Insights could not say whether people trusted what an agent did. Each tool call to a held tool now carries a sign-off mark
(asked, agreed or declined); the ingest keeps it as one letter, the rollups and tool tables add it up, the summary returns it, and
enrich turns it into ``quality.signedOff``, a per-tool rate and a tip. The app half is pinned by
templates/runtime/__tests__/an-agents-sign-off-is-counted.test.mts.
"""
from __future__ import annotations

import importlib.util
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
import pytest_asyncio

from database import async_session
from models.agent_insights import ROLLUP_TABLES, SIGN_OFF_COLUMNS, TOOL_TABLES
from services import agent_insights as v1
from services import agent_insights_bus as bus_mod
from services import agent_insights_ingest as ingest
from services import agent_insights_store as store
from services import agent_insights_summary as summary
from tests.insights_stream_helpers import NOW, norm, turn

PID = uuid.UUID("bbbbbbbb-1111-2222-3333-444444444444")


def call(name: str, sign_off: str | None = None, ok: bool = True) -> dict:
    return {"name": name, "ok": ok, "ms": 10, **({"signOff": sign_off} if sign_off else {})}


@pytest_asyncio.fixture
async def db(test_db):
    bus_mod.use_bus(None)
    yield
    bus_mod.reset_bus()


async def apply(events):
    async with async_session() as s, s.begin():
        return await store.apply_events(s, PID, norm(events), now=NOW)


async def get(agent=None):
    async with async_session() as s:
        out = await summary.build_summary(s, PID, range_="24h", agent_id=agent, role=None, now=NOW)
    assert out["ok"], out
    return out["insights"]


# --- ingest ------------------------------------------------------------------------------------------------------

def test_the_mark_is_kept_as_one_letter_and_a_call_without_one_is_unchanged():
    ev = norm([turn(1, NOW, tools=[call("update_ticket", "asked"), call("list_tickets"), call("close_ticket", "declined")])])[0]
    assert ev["tl"] == [["update_ticket", True, 10, "a"], ["list_tickets", True, 10], ["close_ticket", True, 10, "n"]]


def test_a_mark_the_platform_does_not_know_is_refused_with_the_reason():
    with pytest.raises(ingest.Reject, match="signOff"):
        norm([turn(1, NOW, tools=[call("update_ticket", "maybe")])])


# --- rollups and the summary -------------------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_summary_counts_asked_agreed_and_declined_per_agent_and_per_tool(db):
    at = NOW - timedelta(minutes=5)
    await apply([
        turn(1, at, tools=[call("update_ticket", "asked"), call("list_tickets")]),
        turn(2, at, tools=[call("update_ticket", "agreed"), call("close_ticket", "asked")]),
        turn(3, at, tools=[call("close_ticket", "declined"), call("update_ticket", "asked")]),
        turn(4, at, tools=[call("update_ticket", "agreed", ok=False)]),
        turn(5, at, agent="billing", tools=[call("refund", "declined")]),
    ])
    s = await get(agent="support")
    t = s["totals"]
    assert (t["changesAsked"], t["changesAgreed"], t["changesDeclined"]) == (3, 2, 1)
    assert s["quality"]["signedOff"] == {"pct": 66.7, "count": 2, "of": 3, "asked": 3, "declined": 1, "unanswered": 0}
    by = {x["name"]: (x["asked"], x["agreed"], x["declined"], x["signedOffPct"]) for x in s["tools"]}
    assert by == {"update_ticket": (2, 2, 0, 100.0), "close_ticket": (1, 0, 1, 0.0), "list_tickets": (0, 0, 0, None)}
    assert (await get(agent="billing"))["quality"]["signedOff"]["declined"] == 1


@pytest.mark.asyncio
async def test_a_batch_delivered_twice_counts_once_and_an_event_from_before_the_mark_still_counts(db):
    events = [turn(1, NOW - timedelta(minutes=3), tools=[call("update_ticket", "agreed")])]
    await apply(events)
    await apply(events)
    # an event checked by the platform before the mark existed, still waiting in the stream during the upgrade
    old = norm([turn(2, NOW - timedelta(minutes=2), tools=[call("update_ticket")])])[0]
    old["tl"] = [t[:3] for t in old["tl"]]
    async with async_session() as s, s.begin():
        await store.apply_events(s, PID, [old], now=NOW)
    s = await get()
    assert (s["totals"]["changesAgreed"], s["totals"]["toolCalls"]) == (1, 2)


# --- enrich: the rate, the tips, an older app -------------------------------------------------------------------

def _raw(asked: int, agreed: int, declined: int, tools: list[dict] | None = None) -> dict:
    return {"days": 7, "totals": {"turns": 40, "toolCalls": 40, "changesAsked": asked, "changesAgreed": agreed, "changesDeclined": declined},
            "tools": tools or []}


def test_many_declined_changes_raise_a_warning_that_names_the_tool():
    tools = [{"name": "close_ticket", "calls": 9, "asked": 6, "agreed": 1, "declined": 5}, {"name": "update_ticket", "calls": 5, "agreed": 3, "declined": 1}]
    out = v1.enrich(_raw(12, 4, 6, tools), 7)
    assert out["quality"]["signedOff"] == {"pct": 40.0, "count": 4, "of": 10, "asked": 12, "declined": 6, "unanswered": 2}
    tip = next(t for t in out["tips"] if t["id"] == "sign-off-declined")
    assert tip["severity"] == "warn" and "6 of the 10" in tip["text"] and "close_ticket" in tip["text"]


def test_changes_nobody_answered_raise_a_hint_and_few_answers_raise_nothing():
    assert any(t["id"] == "sign-off-unanswered" for t in v1.enrich(_raw(10, 2, 1), 7)["tips"])
    quiet = v1.enrich(_raw(3, 1, 2), 7)["tips"]
    assert not any(t["id"].startswith("sign-off") for t in quiet)


def test_an_app_from_before_the_sign_off_rate_shows_no_rate_rather_than_zero():
    out = v1.enrich({"days": 7, "totals": {"turns": 4}, "tools": [{"name": "x", "calls": 2}]}, 7)
    assert out["quality"]["signedOff"] == {"pct": None, "count": 0, "of": 0, "asked": 0, "declined": 0, "unanswered": 0}
    assert out["tools"][0]["signedOffPct"] is None


# --- the migration matches the tables ----------------------------------------------------------------------------

def test_the_migration_adds_exactly_the_columns_the_tables_declare():
    path = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "sm1127_agent_sign_off_counters.py"
    spec = importlib.util.spec_from_file_location("sm1127", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert set(mig.COLUMNS) == set(SIGN_OFF_COLUMNS.values())
    assert set(mig.TABLES) == {t.name for t in (*ROLLUP_TABLES.values(), *TOOL_TABLES.values())}
    for table in (*ROLLUP_TABLES.values(), *TOOL_TABLES.values()):
        assert set(mig.COLUMNS) <= set(table.c.keys()), table.name
