"""A model may PROPOSE where an imported skill belongs; only a checked answer is ever kept."""
from __future__ import annotations

import asyncio

import pytest

from services import skill_classify as sc
from services import skill_import as imp
from services import skills as sk


@pytest.mark.parametrize("answer", [
    None, "text", [], {}, {"category": "nope", "agents": []},
    {"category": "design", "agents": "ui_director"},
    {"category": "design", "agents": ["backend"]},                 # runs no model
    {"category": "design", "agents": ["not_an_agent"]},
    {"category": "design", "agents": ["ui_director", 3]},
    {"category": "design", "agents": ["ui_director", "accessibility", "ui_engineer", "kit_engineer", "page_design"]},
])
def test_an_unacceptable_proposal_is_refused(answer):
    assert sc.checked(answer) is None


def test_an_acceptable_proposal_is_kept_without_smith_or_repeats():
    got = sc.checked({"category": "design", "agents": ["ui_director", "smith", "ui_director"], "reason": "r"})
    assert got == ("design", ["ui_director"], "r")
    assert sc.checked({"category": "engineering", "agents": []}) == ("engineering", [], "")


def test_the_model_text_is_parsed_even_with_chatter_around_it():
    assert sc._parse('Sure!\n```json\n{"category":"seo","agents":[]}\n```') == {"category": "seo", "agents": []}
    assert sc._parse("no json here") is None and sc._parse("{broken") is None


def test_classify_uses_the_model_answer_only_when_checked(monkeypatch):
    from services import llm_client
    monkeypatch.setattr(llm_client, "complete", lambda **k: '{"category":"data","agents":["analytics"],"reason":"charts"}')
    assert sc.classify("Funnel charts", "d") == ("data", ["analytics"], "charts")
    monkeypatch.setattr(llm_client, "complete", lambda **k: '{"category":"data","agents":["backend"]}')
    assert sc.classify("x", "d") is None


def test_no_model_is_not_a_failure(monkeypatch):
    from services import llm_client

    def boom(**k):
        raise RuntimeError("account suspended")
    monkeypatch.setattr(llm_client, "complete", boom)
    assert sc.classify("x", "d") is None


FIELDS = lambda: {"slug": "s", "name": "Remix data loading", "description": "d", "body": "b" * 300,  # noqa: E731
                  "category": "engineering", "agents": None}


def test_an_admin_who_chose_a_category_is_not_second_guessed(monkeypatch):
    monkeypatch.setattr(sc, "classify", lambda *a, **k: pytest.fail("the model must not be asked"))
    f = asyncio.run(imp.place(FIELDS(), chosen_category="frontend"))
    assert f["agents"] is None and f["category"] == "engineering"


def test_an_import_with_no_category_is_placed_by_the_model(monkeypatch):
    monkeypatch.setattr(sc, "classify", lambda *a, **k: ("frontend", ["ui_engineer", "kit_engineer"], "react"))
    f = asyncio.run(imp.place(FIELDS()))
    assert f["category"] == "frontend" and f["agents"] == ["ui_engineer", "kit_engineer"]
    s = sk._custom("remix", {**f, "tags": []})
    assert s.build_agents == ("ui_engineer", "kit_engineer") and s.routed_by == "named on the skill"


def test_an_import_the_model_cannot_place_falls_back_to_the_rules(monkeypatch):
    monkeypatch.setattr(sc, "classify", lambda *a, **k: None)
    f = asyncio.run(imp.place(FIELDS()))
    assert f["agents"] is None
    assert sk._custom("remix", {**f, "tags": []}).build_agents == ()
