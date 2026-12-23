"""An agreed term is read by the engine, not hoped for from the model (spec §5.4; 2026-12-16).

"Open claim" is written once; a report says `{"term": "Open claim"}`; the engine replaces it with the stored
conditions, checks them like any others, and says in "How I got this" which term it used. The saved report keeps
the NAME, so changing the term changes every report that uses it. A term that does not exist, or that belongs to
another kind of record, is refused in words — never silently ignored (a report that quietly drops a condition
shows a wrong number, the one thing Studio must not do).
"""
from __future__ import annotations

import pytest

from services.data_studio import ask as A
from services.data_studio import query as Q
from services.data_studio.catalogue import Catalogue
from tests.test_data_studio_answers_from_the_apps_data import CLAIMS, ORG, _cat, copied  # noqa: F401 — the fixture

OPEN_CLAIM = {"name": "Open claim", "definition": "A claim still being worked", "record": "ab12.claims",
              "where": [{"field": "status", "op": "is", "value": "Open"}], "measure": None}
BIG_PAYOUT = {"name": "Settled payout", "definition": "Money paid out on settled claims", "record": "ab12.claims",
              "where": [], "measure": {"aggregation": "sum", "field": "approvedPayoutAmount"}}


def _with_terms(cat: Catalogue, *terms: dict) -> Catalogue:
    cat.terms = {t["name"].lower(): t for t in terms}
    return cat


def _count(cat, where):
    return Q.run(ORG, cat, {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}],
                            "where": where})


def test_a_term_in_where_is_replaced_by_its_conditions(copied):
    cat, _ = copied
    _with_terms(cat, OPEN_CLAIM)
    out = _count(cat, [{"term": "Open claim"}])
    assert out["rows"] == [[sum(1 for c in CLAIMS if c[3] == "Open")]]
    assert out["query"]["where"] == [{"term": "Open claim"}]          # the saved object keeps the NAME
    assert "“Open claim” (A claim still being worked)" in out["how"]


def test_a_term_matches_however_its_name_is_written(copied):
    cat, _ = copied
    _with_terms(cat, OPEN_CLAIM)
    assert _count(cat, [{"term": "  OPEN claim "}])["rows"] == [[1]]
    assert _count(cat, [{"term": "Open claim"}, {"field": "status", "op": "is", "value": "Open"}])["rows"] == [[1]]


def test_changing_a_term_changes_every_report_that_uses_it(copied):
    cat, _ = copied
    _with_terms(cat, OPEN_CLAIM)
    saved = _count(cat, [{"term": "Open claim"}])["query"]
    assert Q.run(ORG, cat, saved)["rows"] == [[1]]
    changed = dict(OPEN_CLAIM, where=[{"field": "status", "op": "is", "value": "Settled"}])
    _with_terms(cat, changed)
    assert Q.run(ORG, cat, saved)["rows"] == [[3]]                      # same saved report, new meaning


def test_a_term_that_is_not_there_is_refused_in_words_never_dropped(copied):
    cat, _ = copied
    _with_terms(cat, OPEN_CLAIM)
    with pytest.raises(Q.QueryProblem, match="did you mean Open claim"):
        _count(cat, [{"term": "Open claims"}])
    with pytest.raises(Q.QueryProblem, match="Terms you have: Open claim"):
        _count(cat, [{"term": "zzz"}])
    _with_terms(cat)
    with pytest.raises(Q.QueryProblem, match="none yet"):
        _count(cat, [{"term": "Open claim"}])


def test_a_term_of_another_kind_of_record_is_refused(copied):
    cat, _ = copied
    _with_terms(cat, dict(OPEN_CLAIM, name="Ocean carrier", record="ab12.carriers",
                          where=[{"field": "carrierType", "op": "is", "value": "Ocean"}]))
    with pytest.raises(Q.QueryProblem, match="defined on Carrier.*not on Claim"):
        _count(cat, [{"term": "Ocean carrier"}])


def test_a_term_whose_field_has_gone_is_refused_not_ignored(copied):
    cat, _ = copied
    _with_terms(cat, dict(OPEN_CLAIM, where=[{"field": "noSuchField", "op": "is", "value": "x"}]))
    with pytest.raises(Q.QueryProblem, match="no field"):
        _count(cat, [{"term": "Open claim"}])


def test_a_term_cannot_reach_a_sensitive_field(copied):
    cat, _ = copied
    _with_terms(cat, dict(OPEN_CLAIM, where=[{"field": "claimantBankAccount", "op": "is", "value": "x"}]))
    with pytest.raises(Q.QueryProblem, match="sensitive"):
        _count(cat, [{"term": "Open claim"}])


def test_a_term_that_is_a_number_works_out_that_number(copied):
    cat, _ = copied
    _with_terms(cat, BIG_PAYOUT)
    out = Q.run(ORG, cat, {"from": {"record": "ab12.claims"}, "measures": [{"key": "p", "term": "Settled payout"}],
                           "where": [{"field": "status", "op": "is", "value": "Settled"}]})
    assert out["rows"] == [[3900.0]]
    assert out["columns"][0]["label"] == "Settled payout"
    assert "worked out Settled payout as your organisation agreed" in out["how"]
    assert out["query"]["measures"][0]["term"] == "Settled payout"


def test_a_condition_term_is_not_a_number_and_the_reverse(copied):
    cat, _ = copied
    _with_terms(cat, OPEN_CLAIM, BIG_PAYOUT)
    with pytest.raises(Q.QueryProblem, match="way to pick records, not a number"):
        Q.run(ORG, cat, {"from": {"record": "ab12.claims"}, "measures": [{"key": "p", "term": "Open claim"}]})
    # a number used to pick records is refused in words (2026-12-22): it used to add no conditions and the
    # report still said it was applied — a wrong number with a true-sounding sentence
    with pytest.raises(Q.QueryProblem, match="is a number, not a way to pick records"):
        _count(cat, [{"term": "Settled payout"}])


def test_a_term_reaches_the_list_view_and_the_explorer_too(copied):
    cat, _ = copied
    _with_terms(cat, OPEN_CLAIM)
    out = Q.run(ORG, cat, {"from": {"record": "ab12.claims"}, "columns": ["claimNumber"], "where": [{"term": "Open claim"}]})
    assert out["rows"] == [["CL-3"]]
    from services.data_studio import explore as E
    page = E.rows(ORG, cat, "ab12.claims", where=[{"term": "Open claim"}])
    assert page["total"] == 1


def test_a_term_name_that_looks_like_sql_is_only_a_name(copied):
    cat, _ = copied
    _with_terms(cat, OPEN_CLAIM)
    with pytest.raises(Q.QueryProblem, match="no agreed term"):
        _count(cat, [{"term": "x'); DROP TABLE claims; --"}])


def test_ask_is_told_it_may_name_a_term_and_the_reply_is_checked(copied):
    cat, _ = copied
    _with_terms(cat, OPEN_CLAIM)
    seen = {}

    def model(system, messages, **k):
        seen["system"], seen["user"] = system, messages[0]["content"]
        return '{"query": {"from": {"record": "ab12.claims"}, "measures": [{"aggregation": "count"}], "where": [{"term": "Open claim"}]}}'

    got = A.ask(cat, "How many open claims?", complete=model, terms=[{"name": "Open claim", "body": OPEN_CLAIM}])
    assert got["query"]["where"] == [{"term": "Open claim"}]
    assert 'write {"term": "<its name>"}' in seen["system"] and "Open claim" in seen["user"]
    # a name the model made up is sent back once, then refused as a problem — not run without its condition
    bad = A.ask(cat, "q", complete=lambda **k: '{"query": {"from": {"record": "ab12.claims"}, "where": [{"term": "Made up"}]}}')
    assert "cannot" in bad and "no agreed term" in bad["cannot"]
