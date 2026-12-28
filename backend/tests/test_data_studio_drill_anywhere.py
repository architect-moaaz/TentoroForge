"""Drilling anywhere: a click goes down by any grouping the person picks, down a drill path saved on the report,
and from the charts whose points are not plain groups — a matrix's cells, a map's countries, a histogram's bands.

What matters: each drill only adds conditions (it never shows more than the report did), never groups by a
sensitive field or an amount, and a path's next level is the one after the deepest level clicked.
"""
from __future__ import annotations

import pytest

from services.data_studio import boards as B
from services.data_studio import query as Q
from tests.test_data_studio_answers_from_the_apps_data import ORG, _cat, copied  # noqa: F401 — the fixture

BASE = {"from": {"record": "ab12.claims"}}
COUNT = [{"key": "n", "aggregation": "count"}]
PAID = {"key": "paid", "aggregation": "sum", "field": "approvedPayoutAmount"}
SETTLED = [{"field": "status", "value": "Settled"}]
BY_STATUS = {**BASE, "measures": COUNT, "dimensions": [{"field": "status"}]}


# ── down by a grouping the person picks ────────────────────────────────────

def test_one_plain_group_drills_down_by_any_grouping_picked():
    d = Q.drill(_cat(), BY_STATUS, SETTLED, "down", {"field": "carrierId"})
    assert d["query"]["dimensions"] == [{"field": "carrierId", "bucket": None}]
    assert d["query"]["where"] == [{"field": "status", "op": "is", "value": "Settled"}]
    assert d["said"] == "Status Settled, by carrier"


def test_what_a_pick_drills_to_is_the_records_it_counted(copied):
    d = Q.drill(_cat(), BY_STATUS, SETTLED, "down", {"field": "carrierId"})
    assert dict(Q.run(ORG, _cat(), d["query"])["rows"]) == {"Maersk Line": 2, "DB Schenker": 1}


def test_a_date_picked_is_grouped_by_the_step_picked():
    d = Q.drill(_cat(), BY_STATUS, SETTLED, "down", {"field": "dateFiled", "bucket": "week"})
    assert d["query"]["dimensions"] == [{"field": "dateFiled", "bucket": "week"}]


def test_a_month_may_be_picked_down_to_its_days_but_not_to_itself():
    q = {**BASE, "measures": COUNT, "dimensions": [{"field": "dateFiled", "bucket": "month"}]}
    at = [{"field": "dateFiled", "value": "2026-03"}]
    assert Q.drill(_cat(), q, at, "down", {"field": "dateFiled", "bucket": "day"})["query"]["dimensions"][0]["bucket"] == "day"
    with pytest.raises(Q.QueryProblem, match="the group you clicked"):
        Q.drill(_cat(), q, at, "down", {"field": "dateFiled", "bucket": "month"})


@pytest.mark.parametrize("by,said", [
    ({"field": "status"}, "the group you clicked"),
    ({"field": "claimantBankAccount"}, "sensitive"),
    ({"field": "approvedPayoutAmount"}, "one group per amount"),
    ({"field": "nope"}, ""),
])
def test_a_pick_that_cannot_be_grouped_by_is_refused(by, said):
    with pytest.raises(Q.QueryProblem, match=said):
        Q.drill(_cat(), BY_STATUS, SETTLED, "down", by)


def test_a_plain_group_with_no_pick_and_no_path_still_has_nothing_finer():
    with pytest.raises(Q.QueryProblem, match="Pick what to break it down by"):
        Q.drill(_cat(), BY_STATUS, SETTLED, "down")


# ── down a drill path saved on the report ──────────────────────────────────

PATH = [{"field": "status"}, {"field": "carrierId"}, {"field": "dateFiled", "bucket": "month"}]


def test_a_drill_path_is_checked_and_kept_on_the_report():
    q = Q.check(_cat(), {**BY_STATUS, "drill_path": PATH + [{"field": "status"}]}).q
    assert q["drill_path"] == [{"field": "status", "bucket": None}, {"field": "carrierId", "bucket": None},
                               {"field": "dateFiled", "bucket": "month"}]


@pytest.mark.parametrize("path,said", [
    ("status", "list of groupings"),
    ([{"field": "claimantBankAccount"}], "sensitive"),
    ([{"field": "approvedPayoutAmount"}], "one group per amount"),
])
def test_a_drill_path_that_cannot_be_made_is_refused(path, said):
    with pytest.raises(Q.QueryProblem, match=said):
        Q.check(_cat(), {**BY_STATUS, "drill_path": path})


def test_a_list_carries_no_drill_path():
    q = Q.check(_cat(), {**BASE, "columns": ["claimNumber"], "drill_path": PATH}).q
    assert "drill_path" not in q


def test_a_click_goes_down_the_path_level_by_level_and_stops_at_its_end():
    q = {**BY_STATUS, "drill_path": PATH}
    one = Q.drill(_cat(), q, SETTLED, "down")
    assert one["query"]["dimensions"] == [{"field": "carrierId", "bucket": None}]
    assert one["query"]["drill_path"] == Q.check(_cat(), q).q["drill_path"]          # the next click goes on down it
    two = Q.drill(_cat(), one["query"], [{"field": "carrierId", "value": "Maersk Line"}], "down")
    assert two["query"]["dimensions"] == [{"field": "dateFiled", "bucket": "month"}]
    assert len(two["query"]["where"]) == 2
    # past the path's end a month still goes to its days, the way any month does
    three = Q.drill(_cat(), two["query"], [{"field": "dateFiled", "value": "2026-03"}], "down")
    assert three["query"]["dimensions"] == [{"field": "dateFiled", "bucket": "day"}]


def test_a_path_starts_after_the_deepest_level_clicked():
    q = {**BASE, "measures": COUNT, "dimensions": [{"field": "carrierId"}], "drill_path": PATH}
    d = Q.drill(_cat(), q, [{"field": "carrierId", "value": "MSC"}], "down")
    assert d["query"]["dimensions"] == [{"field": "dateFiled", "bucket": "month"}]


def test_a_report_grouped_by_something_off_the_path_goes_to_the_paths_first_level():
    q = {**BASE, "measures": COUNT, "dimensions": [{"field": "dateFiled", "bucket": "year"}],
         "drill_path": [{"field": "status"}, {"field": "carrierId"}]}
    d = Q.drill(_cat(), q, [{"field": "dateFiled", "value": "2026"}], "down")
    assert d["query"]["dimensions"] == [{"field": "status", "bucket": None}]


def test_a_pick_goes_its_own_way_even_on_a_path():
    d = Q.drill(_cat(), {**BY_STATUS, "drill_path": PATH}, SETTLED, "down", {"field": "dateFiled", "bucket": "year"})
    assert d["query"]["dimensions"] == [{"field": "dateFiled", "bucket": "year"}]


def test_a_path_goes_down_a_date_to_a_finer_step_of_it():
    q = {**BASE, "measures": COUNT, "dimensions": [{"field": "dateFiled", "bucket": "year"}],
         "drill_path": [{"field": "dateFiled", "bucket": "year"}, {"field": "dateFiled", "bucket": "week"}]}
    d = Q.drill(_cat(), q, [{"field": "dateFiled", "value": "2026"}], "down")
    assert d["query"]["dimensions"] == [{"field": "dateFiled", "bucket": "week"}]


# ── a matrix's rows and cells ──────────────────────────────────────────────

MATRIX = {**BASE, "measures": COUNT, "show": "matrix", "dimensions": [{"field": "status"}, {"field": "carrierId"}],
          "across": {"field": "dateFiled", "bucket": "year"}}


def test_a_matrix_row_drills_into_the_next_row_grouping():
    d = Q.drill(_cat(), MATRIX, SETTLED, "down")
    assert d["query"]["dimensions"] == [{"field": "carrierId", "bucket": None}] and "across" not in d["query"]


def test_a_matrix_cell_is_its_row_and_its_column(copied):
    year = str(__import__("datetime").date.today().year)
    at = [{"field": "status", "value": "Settled"}, {"field": "carrierId", "value": "Maersk Line"},
          {"field": "dateFiled", "value": year}]
    d = Q.drill(_cat(), MATRIX, at, "records")
    assert {"field": "status", "op": "is", "value": "Settled"} in d["query"]["where"]
    assert {"field": "dateFiled", "op": "gte", "value": f"{year}-01-01"} in d["query"]["where"]
    assert "dateFiled" in d["query"]["columns"]
    rows = Q.run(ORG, _cat(), d["query"])["rows"]
    assert "CL-4" not in {r[0] for r in rows} and {r[0] for r in rows} <= {"CL-1", "CL-2"}


def test_a_matrix_cell_under_a_date_drills_into_that_dates_finer_steps_for_its_row():
    year = "2026"
    at = [{"field": "status", "value": "Settled"}, {"field": "carrierId", "value": "Maersk Line"}, {"field": "dateFiled", "value": year}]
    d = Q.drill(_cat(), MATRIX, at, "down")
    assert d["query"]["dimensions"] == [{"field": "dateFiled", "bucket": "quarter"}]
    assert {"field": "carrierId", "op": "is", "value": "Maersk Line"} in d["query"]["where"]


def test_a_matrix_cell_on_the_whole_path_goes_no_further_down_it():
    at = [{"field": "status", "value": "Settled"}, {"field": "carrierId", "value": "Maersk Line"}]
    q = {**MATRIX, "across": {"field": "claimNumber"}, "drill_path": [{"field": "status"}, {"field": "carrierId"}]}
    at = at + [{"field": "claimNumber", "value": "CL-1"}]
    with pytest.raises(Q.QueryProblem, match="nothing finer"):
        Q.drill(_cat(), q, at, "down")


def test_a_click_naming_one_grouping_twice_is_refused():
    with pytest.raises(Q.QueryProblem, match="not one of this report's groups"):
        Q.drill(_cat(), MATRIX, SETTLED * 2, "records")


# ── a map's countries, a histogram's bands ─────────────────────────────────

def test_a_country_written_two_ways_drills_into_both():
    q = {**BASE, "measures": COUNT, "dimensions": [{"field": "status"}]}
    d = Q.drill(_cat(), q, [{"field": "status", "values": ["Settled", "Open"]}], "records")
    assert {"field": "status", "op": "in", "value": ["Settled", "Open"]} in d["query"]["where"]
    one = Q.drill(_cat(), q, [{"field": "status", "values": ["Settled"]}], "records")
    assert {"field": "status", "op": "is", "value": "Settled"} in one["query"]["where"]


HIST = {**BASE, "measures": [PAID], "show": "histogram"}


def test_a_histogram_band_lists_the_records_in_it(copied):
    out = Q.run(ORG, _cat(), HIST)
    band, edges = out["columns"][0], out["columns"][0]["edges"]
    k = next(i for i, e in enumerate(edges) if e[0] <= 1000 < e[1])
    d = Q.drill(_cat(), HIST, [{"field": band["key"], "range": edges[k]}], "records")
    assert {"field": "approvedPayoutAmount", "op": "lt", "value": edges[k][1]} in d["query"]["where"]
    listed = Q.run(ORG, _cat(), d["query"])
    i = listed["query"]["columns"].index("approvedPayoutAmount")
    assert all(edges[k][0] <= r[i] < edges[k][1] for r in listed["rows"])
    assert len(listed["rows"]) == out["rows"][k][1]                  # as many as the band counted


def test_a_histogram_band_drills_down_by_a_grouping_picked():
    d = Q.drill(_cat(), HIST, [{"field": "approvedPayoutAmount", "range": [0, 1000]}], "down", {"field": "status"})
    assert d["query"]["dimensions"] == [{"field": "status", "bucket": None}]
    assert d["said"] == "Approved payout amount 0 to 1K, by status" or d["said"].endswith(", by status")


@pytest.mark.parametrize("at", [
    [{"field": "status", "range": [0, 10]}],
    [{"field": "approvedPayoutAmount", "range": [10, 0]}],
    [{"field": "approvedPayoutAmount", "range": ["a", "b"]}],
    [{"field": "approvedPayoutAmount", "range": [0]}],
])
def test_a_band_that_is_not_the_histograms_is_refused(at):
    with pytest.raises(Q.QueryProblem, match="not one of this histogram's"):
        Q.drill(_cat(), HIST, at, "records")


def test_a_band_on_a_report_that_is_not_a_histogram_is_refused():
    with pytest.raises(Q.QueryProblem, match="not one of this histogram's"):
        Q.drill(_cat(), BY_STATUS, [{"field": "approvedPayoutAmount", "range": [0, 10]}], "records")


# ── what an answer offers to drill by ──────────────────────────────────────

def test_an_answer_says_what_it_can_be_broken_down_by_and_its_path(copied):
    out = Q.run(ORG, _cat(), {**BY_STATUS, "drill_path": PATH})
    by = {b["field"] for b in out["drill"]["by"]}
    assert {"status", "carrierId", "dateFiled", "claimNumber"} <= by
    assert not by & {"claimantBankAccount", "approvedPayoutAmount", "id", "embedding"}
    assert [p["label"] for p in out["drill"]["path"]] == ["Status", "Carrier", "Date filed"]


def test_a_board_tile_carries_its_drill_choices_and_a_step_its_pick(copied):
    body = {"tiles": [{"id": "t1", "kind": "report", "title": "By status", "w": 2, "query": BY_STATUS}]}
    out = B.run(ORG, _cat(), body, {})
    assert out["tiles"][0]["drill"]["by"]
    drilled = B.run(ORG, _cat(), body, {}, drill={"tile": "t1", "steps": [
        {"at": SETTLED, "to": "down", "by": {"field": "carrierId"}}]})
    assert dict(drilled["tiles"][0]["rows"]) == {"Maersk Line": 2, "DB Schenker": 1}


# ── the AI sets the path ───────────────────────────────────────────────────

def test_a_drill_path_ask_writes_is_kept_and_a_bad_one_is_sent_back_once():
    import json

    from services.data_studio import ask as A

    assert "drill_path" in A.SYSTEM and "drill_path" in A.DRAFT_SYSTEM
    replies = iter([
        json.dumps({"query": {**BY_STATUS, "drill_path": [{"field": "status"}, {"field": "claimantBankAccount"}]}}),
        json.dumps({"query": {**BY_STATUS, "drill_path": [{"field": "status"}, {"field": "carrierId"}]}}),
    ])
    seen = []

    def model(**k):
        seen.append(k)
        return next(replies)
    got = A.ask(_cat(), "Claims by status; a click shows each carrier", complete=model)
    assert got["query"]["drill_path"] == [{"field": "status", "bucket": None}, {"field": "carrierId", "bucket": None}]
    assert len(seen) == 2                                  # the sensitive one was refused and sent back
