"""A fact the page is asked for three times is drawn once.

Claimsdesk's supervisor dashboard showed "Overdue 3" in a band, again in a
dark card and a third time in a strip, and its total payout twice
(2026-11-06). Its content plan led with Overdue Claims, a section summarised
them, and the analytics counted the same rows as a widget — and the page was
told every content fact, every section and every widget must be on it.
"""
from __future__ import annotations

from services.blueprint.page_content import SAME_FACTS_RULE, same_facts
from services.blueprint.page_review import reviewer_system
from services.blueprint.ui_engineer import DESIGN_PRINCIPLES, _page_brief

OVERDUE = {"entity": "ENTITY-001", "kind": "count", "where": {"status": "Overdue"}}
PAYOUT = {"entity": "ENTITY-002", "kind": "total", "fn": "sum", "field": "payoutAmount",
          "where": {"outcome": "Approved"}}


def _widget(key, entity, measure, filt=None, dims=None):
    return {"id": f"W-{key}", "key": key, "page": "PAGE-004", "kind": "metric", "label": key,
            "dataSource": {"entity": entity, "op": "query", "measures": [measure],
                           **({"filter": filt} if filt else {}), **({"dimensions": dims} if dims else {})}}


def _doc(widgets=None, sections=None):
    page = {"id": "PAGE-004", "name": "Supervisor Dashboard", "route": "/supervisor",
            "content": [{"label": "Overdue Claims", "prominence": "lead", "source": OVERDUE},
                        {"label": "Total Payout", "prominence": "key", "source": PAYOUT}],
            "sections": sections if sections is not None else [
                {"key": "overdueSummary", "label": "Overdue Claims", "entity": "ENTITY-001", "shows": "summary"},
                {"key": "payoutSummary", "label": "Total Payout", "entity": "ENTITY-002", "shows": "summary"}]}
    return {"pages": [page],
            "data": {"entities": [{"id": "ENTITY-001", "name": "Claim", "fields": [{"name": "status"}]},
                                  {"id": "ENTITY-002", "name": "Decision", "fields": [{"name": "payoutAmount"}]}]},
            "widgets": widgets if widgets is not None else [
                _widget("overdueClaims", "ENTITY-001", {"aggregation": "count", "key": "n"}, {"status": "Overdue"}),
                _widget("totalPayout", "ENTITY-002", {"aggregation": "sum", "field": "payoutAmount", "key": "t"},
                        {"outcome": "Approved"})]}


def _page(doc):
    return doc["pages"][0]


def test_the_three_askings_are_named_as_one():
    facts = same_facts(_doc(), _page(_doc()))
    assert facts[0] == {"label": "Overdue Claims", "prominence": "lead",
                        "widget": "widgets.overdueClaims", "section": "overdueSummary"}
    assert facts[1]["widget"] == "widgets.totalPayout" and facts[1]["section"] == "payoutSummary"


def test_a_widget_with_another_filter_is_another_fact():
    doc = _doc(widgets=[_widget("openClaims", "ENTITY-001", {"aggregation": "count", "key": "n"},
                                {"status": "Open"})], sections=[])
    assert same_facts(doc, _page(doc)) == []


def test_a_chart_by_a_dimension_is_not_the_figure():
    doc = _doc(widgets=[_widget("byStatus", "ENTITY-001", {"aggregation": "count", "key": "n"},
                                {"status": "Overdue"}, dims=[{"field": "depotId"}])], sections=[])
    assert same_facts(doc, _page(doc)) == []


def test_a_sum_of_another_field_is_not_the_total():
    doc = _doc(widgets=[_widget("declared", "ENTITY-002", {"aggregation": "sum", "field": "declaredValue",
                                                            "key": "t"}, {"outcome": "Approved"})], sections=[])
    assert same_facts(doc, _page(doc)) == []


def test_a_section_is_the_fact_only_on_the_same_record_type():
    doc = _doc(widgets=[], sections=[
        {"key": "x", "label": "Overdue Claims", "entity": "ENTITY-002", "shows": "summary"}])
    assert same_facts(doc, _page(doc)) == []


def test_the_writer_is_told_and_the_reviewer_marks_a_repeat_down():
    brief = _page_brief(_doc(), _page(_doc()))
    assert brief["sameFacts"]["rule"] == SAME_FACTS_RULE and len(brief["sameFacts"]["facts"]) == 2
    assert "EACH FACT ONCE" in DESIGN_PRINCIPLES
    review = reviewer_system({"composition": {}, "designSystem": {"colors": {}}})
    assert "A FIGURE SHOWN TWICE IS A FAULT" in review and "`sameFacts`" in review


def test_a_page_asked_once_hears_nothing_of_it():
    doc = _doc(widgets=[], sections=[])
    assert "sameFacts" not in _page_brief(doc, _page(doc))
