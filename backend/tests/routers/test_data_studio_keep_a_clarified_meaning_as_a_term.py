"""After a clarifying question, the person may keep what they chose as a Term (spec §5). The model names it; code
takes what it does from the report that ran, checks it, and offers it only to people who may write terms."""
from __future__ import annotations

import json

import pytest

from services.data_studio import ask as AI
from tests.routers.test_data_studio_routes import ORG, client  # noqa: F401 — the fixture
from tests.test_data_studio_answers_from_the_apps_data import _cat

ASKED = [{"question": "Big how?", "answer": "Paid over 500"}]
QUERY = {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}],
         "where": [{"field": "approvedPayoutAmount", "op": "gt", "value": 500}]}


def _said(**term):
    return lambda **k: json.dumps({"query": QUERY, "term": {"name": "Big claim", "definition": "A claim paid over 500",
                                                            "uses": "where", **term}})


def test_the_proposal_is_what_the_report_did_and_never_what_the_model_wrote():
    got = AI.ask(_cat(), "how many big claims?", complete=_said(where=[{"field": "evil", "op": "is", "value": 1}],
                                                               record="somewhere.else"), history=ASKED)
    t = got["term"]
    assert t["name"] == "Big claim" and t["definition"] == "A claim paid over 500"
    assert t["record"] == "ab12.claims" and t["where"] == [{"field": "approvedPayoutAmount", "op": "gt", "value": 500}]
    assert got["query"]["where"] == t["where"]


def test_nothing_is_offered_without_a_clarifying_answer_or_when_the_name_is_taken_or_it_is_empty():
    assert "term" not in AI.ask(_cat(), "how many big claims?", complete=_said())                         # no earlier question
    taken = [{"name": "big claim", "body": {}}]
    assert "term" not in AI.ask(_cat(), "q", complete=_said(), history=ASKED, terms=taken)
    assert "term" not in AI.ask(_cat(), "q", complete=_said(name=""), history=ASKED)
    no_conditions = lambda **k: json.dumps({"query": {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}]},
                                            "term": {"name": "Big claim", "definition": "x", "uses": "where"}})
    assert "term" not in AI.ask(_cat(), "q", complete=no_conditions, history=ASKED)


def test_a_term_that_is_a_measure_takes_the_reports_measure():
    q = {"from": {"record": "ab12.claims"}, "measures": [{"key": "total", "aggregation": "sum", "field": "approvedPayoutAmount"}]}
    got = AI.ask(_cat(), "q", history=ASKED, complete=lambda **k: json.dumps(
        {"query": q, "term": {"name": "Paid out", "definition": "Everything paid", "uses": "measure"}}))
    assert got["term"]["measure"] == {"aggregation": "sum", "field": "approvedPayoutAmount"} and got["term"]["where"] == []


def test_the_route_offers_it_to_an_admin_and_keeps_nothing_by_itself(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr("services.llm_client.complete", _said())
    a = client.post(f"/api/orgs/{ORG}/studio/ask", json={"question": "how many big claims?", "history": ASKED}).json()
    assert a["kind"] == "answer" and a["keep_as_term"]["name"] == "Big claim"
    again = client.post(f"/api/orgs/{ORG}/studio/ask", json={"question": "how many big claims?"}).json()
    assert "keep_as_term" not in again                                                                    # no clarifying answer


def test_the_route_does_not_offer_it_to_someone_who_may_not_write_terms(client, monkeypatch):  # noqa: F811
    from types import SimpleNamespace
    from routers import data_studio as R
    from services.data_studio.access import DEFAULT_SETTINGS, Who

    async def member(org_id, user, db, min_role=None):
        return R.Ctx(org=SimpleNamespace(settings={}), settings=dict(DEFAULT_SETTINGS),
                     who=Who(user_id=user.id, email=user.email, member_role="member"))

    monkeypatch.setattr(R, "_ctx", member)
    monkeypatch.setattr("services.llm_client.complete", _said())
    a = client.post(f"/api/orgs/{ORG}/studio/ask", json={"question": "how many big claims?", "history": ASKED}).json()
    assert a["kind"] == "answer" and "keep_as_term" not in a
