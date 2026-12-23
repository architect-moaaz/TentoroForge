"""Data Studio drills and filters (plan 2026-12-22-data-studio-beyond.md, parts B and C).

What matters: a click drills down a level or lists the records behind a number, and only ever adds conditions, so
a drill never shows more than the tile it came from (a board's filters and a link's cut hold). A board's filters
take the kind of filter each field fits: a pick, yes/no, a range of numbers or dates, a search.
"""
from __future__ import annotations

import datetime as dt

import pytest

from services.data_studio import boards as B
from services.data_studio import query as Q
from tests.test_data_studio_answers_from_the_apps_data import ORG, TODAY, _cat, copied  # noqa: F401 — the fixture

D = dt.date
BASE = {"from": {"record": "ab12.claims"}}
COUNT = [{"key": "n", "aggregation": "count"}]
PAID = {"key": "paid", "aggregation": "sum", "field": "approvedPayoutAmount"}


# ── a date group, as a range ───────────────────────────────────────────────

@pytest.mark.parametrize("bucket,value,expect", [
    ("year", "2026", (D(2026, 1, 1), D(2027, 1, 1))),
    ("quarter", "2026-Q4", (D(2026, 10, 1), D(2027, 1, 1))),
    ("month", "2028-02", (D(2028, 2, 1), D(2028, 3, 1))),
    ("month", "2026-12", (D(2026, 12, 1), D(2027, 1, 1))),
    ("week", "2026-12-21", (D(2026, 12, 21), D(2026, 12, 28))),
    ("day", "2026-12-22", (D(2026, 12, 22), D(2026, 12, 23))),
])
def test_a_date_group_is_the_range_it_stands_for(bucket, value, expect):
    assert Q.bucket_range(bucket, value) == expect


@pytest.mark.parametrize("bucket,value", [("year", "26"), ("quarter", "2026-Q5"), ("month", "2026-13"), ("day", "soon"), ("month", None)])
def test_a_date_group_that_is_not_one_is_none(bucket, value):
    assert Q.bucket_range(bucket, value) is None


# ── drilling down ──────────────────────────────────────────────────────────

def test_a_month_drills_to_its_days():
    q = {**BASE, "measures": COUNT, "dimensions": [{"field": "dateFiled", "bucket": "month"}]}
    d = Q.drill(_cat(), q, [{"field": "dateFiled", "value": "2026-03"}], "down")
    assert d["query"]["dimensions"] == [{"field": "dateFiled", "bucket": "day"}]
    assert {"field": "dateFiled", "op": "gte", "value": "2026-03-01"} in d["query"]["where"]
    assert {"field": "dateFiled", "op": "lt", "value": "2026-04-01"} in d["query"]["where"]
    assert d["said"] == "Date filed 2026-03, by day"


def test_a_year_drills_to_quarters_and_a_quarter_to_months():
    q = {**BASE, "measures": COUNT, "dimensions": [{"field": "dateFiled", "bucket": "year"}]}
    d = Q.drill(_cat(), q, [{"field": "dateFiled", "value": "2026"}], "down")
    assert d["query"]["dimensions"][0]["bucket"] == "quarter"
    d2 = Q.drill(_cat(), d["query"], [{"field": "dateFiled", "value": "2026-Q2"}], "down")
    assert d2["query"]["dimensions"][0]["bucket"] == "month"
    # each drill adds conditions; none is taken away
    assert len(d2["query"]["where"]) == 4


def test_the_first_of_two_groups_drills_into_the_second():
    q = {**BASE, "measures": COUNT, "dimensions": [{"field": "status"}, {"field": "carrierId"}],
         "where": [{"field": "approvedPayoutAmount", "op": "gt", "value": 0}]}
    d = Q.drill(_cat(), q, [{"field": "status", "value": "Settled"}], "down")
    assert d["query"]["dimensions"] == [{"field": "carrierId", "bucket": None}]
    assert d["query"]["where"][0]["field"] == "approvedPayoutAmount"          # the report's own conditions stand
    assert {"field": "status", "op": "is", "value": "Settled"} in d["query"]["where"]


def test_one_plain_group_has_nothing_finer():
    q = {**BASE, "measures": COUNT, "dimensions": [{"field": "status"}]}
    with pytest.raises(Q.QueryProblem, match="nothing finer"):
        Q.drill(_cat(), q, [{"field": "status", "value": "Open"}], "down")


@pytest.mark.parametrize("at,said", [
    ([{"field": "nope", "value": "x"}], "not one of this report's groups"),
    ([], "Click a bar"),
    ("status", "Click a bar"),
    ([{"field": "status", "value": {"$gt": 1}}], "not one of this report's groups"),
])
def test_a_click_that_is_not_on_the_report_is_refused(at, said):
    q = {**BASE, "measures": COUNT, "dimensions": [{"field": "status"}]}
    with pytest.raises(Q.QueryProblem, match=said):
        Q.drill(_cat(), q, at, "records")


def test_a_list_cannot_be_drilled_and_a_drill_must_say_which_way():
    with pytest.raises(Q.QueryProblem, match="already a list"):
        Q.drill(_cat(), {**BASE, "columns": ["claimNumber"]}, [{"field": "x", "value": 1}], "records")
    with pytest.raises(Q.QueryProblem, match="Drill down, or see"):
        Q.drill(_cat(), {**BASE, "measures": COUNT, "dimensions": [{"field": "status"}]}, [{"field": "status", "value": "Open"}], "sideways")


# ── the records behind it ──────────────────────────────────────────────────

def test_the_records_behind_a_bar_are_listed_name_first_and_never_a_sensitive_field():
    q = {**BASE, "measures": [PAID], "dimensions": [{"field": "carrierId"}]}
    d = Q.drill(_cat(), q, [{"field": "carrierId", "value": "Maersk Line"}], "records")
    cols = d["query"]["columns"]
    assert cols[:3] == ["claimNumber", "carrierId", "approvedPayoutAmount"]
    assert "claimantBankAccount" not in cols and "embedding" not in cols and "id" not in cols
    assert d["query"]["sort"] == {"by": "dateFiled", "order": "desc"}
    assert d["said"] == "The records behind Carrier Maersk Line"


def test_the_records_behind_a_bar_are_the_ones_it_counted(copied):
    q = {**BASE, "measures": COUNT, "dimensions": [{"field": "carrierId"}]}
    d = Q.drill(_cat(), q, [{"field": "carrierId", "value": "Maersk Line"}], "records")
    out = Q.run(ORG, _cat(), d["query"])
    assert sorted(r[0] for r in out["rows"]) == ["CL-1", "CL-2"]


def test_the_records_behind_a_month_are_that_months(copied):
    month = (TODAY - dt.timedelta(days=40)).strftime("%Y-%m")
    q = {**BASE, "measures": COUNT, "dimensions": [{"field": "dateFiled", "bucket": "month"}]}
    out = Q.run(ORG, _cat(), Q.drill(_cat(), q, [{"field": "dateFiled", "value": month}], "records")["query"])
    filed = {r[0] for r in out["rows"]}
    assert "CL-2" in filed and "CL-4" not in filed


# ── on a board: the filters and a link's cut hold through a drill ──────────

def _board(q):
    return {"tiles": [{"id": "t1", "kind": "report", "title": "Paid", "w": 2, "query": q},
                      {"id": "t2", "kind": "text", "title": "Note", "text": "x"}]}


def test_a_drill_on_a_board_answers_that_tile_only(copied):
    body = _board({**BASE, "measures": COUNT, "dimensions": [{"field": "status"}]})
    out = B.run(ORG, _cat(), body, {}, drill={"tile": "t1", "at": [{"field": "status", "value": "Settled"}], "to": "records"})
    assert [t["id"] for t in out["tiles"]] == ["t1"]
    assert len(out["tiles"][0]["rows"]) == 3 and out["tiles"][0]["drilled"] == "The records behind Status Settled"


def test_a_links_cut_holds_through_a_drill(copied):
    body = _board({**BASE, "measures": COUNT, "dimensions": [{"field": "carrierId"}]})
    cut = [{"label": "Status", "value": "Open"}]
    out = B.run(ORG, _cat(), body, {}, cut=cut,
                drill={"tile": "t1", "at": [{"field": "carrierId", "value": "Maersk Line"}], "to": "records"})
    assert out["tiles"][0]["rows"] == []                   # Maersk's claims are settled; the link shows open ones only


def test_a_drill_that_cannot_be_made_is_said_not_drawn():
    with pytest.raises(Q.QueryProblem, match="not on this board"):
        B.run(ORG, _cat(), _board({**BASE, "measures": COUNT}), {}, drill={"tile": "zz", "at": [], "to": "down"})


# ── filters that match the data ────────────────────────────────────────────

def _where(filters):
    q, skipped = B.with_filters(_cat(), {**BASE, "measures": COUNT, "where": [{"field": "status", "op": "is", "value": "Open"}]}, filters, None)
    return q["where"], skipped


def test_a_number_range_filter_narrows_and_never_replaces_the_reports_own():
    where, skipped = _where([{"label": "Approved payout amount", "op": "between", "value": [500, 3000]}])
    assert where == [{"field": "status", "op": "is", "value": "Open"},
                     {"field": "approvedPayoutAmount", "op": "gte", "value": 500.0},
                     {"field": "approvedPayoutAmount", "op": "lte", "value": 3000.0}] and not skipped


def test_an_open_ended_range_has_one_side():
    where, _ = _where([{"label": "Date filed", "op": "between", "value": ["2026-01-01", None]}])
    assert where[-1] == {"field": "dateFiled", "op": "gte", "value": "2026-01-01"}
    where, _ = _where([{"label": "Date filed", "op": "lte", "value": "2026-06-30T00:00:00"}])
    assert where[-1] == {"field": "dateFiled", "op": "lte", "value": "2026-06-30"}


def test_a_search_filter_looks_inside_words():
    where, _ = _where([{"label": "Claim number", "op": "contains", "value": " CL-1 "}])
    assert where[-1] == {"field": "claimNumber", "op": "contains", "value": "CL-1"}


def test_picking_a_value_stands_in_for_the_tiles_own_pick():
    where, _ = _where([{"label": "Status", "value": "Settled"}])
    assert where == [{"field": "status", "op": "is", "value": "Settled"}]


@pytest.mark.parametrize("f", [
    {"label": "Status", "op": "between", "value": [1, 2]},                 # words have no range
    {"label": "Approved payout amount", "op": "contains", "value": "12"},  # a number is not searched as words
    {"label": "Approved payout amount", "op": "between", "value": ["lots", None]},
    {"label": "Date filed", "op": "between", "value": ["soon", "later"]},
])
def test_a_filter_that_does_not_fit_the_field_is_said_as_not_filtered(f):
    where, skipped = _where([f])
    assert where == [{"field": "status", "op": "is", "value": "Open"}] and skipped == [f["label"]]


def test_an_unknown_way_of_filtering_is_passed_over():
    where, skipped = _where([{"label": "Status", "op": "drop table", "value": "x"}])
    assert where == [{"field": "status", "op": "is", "value": "Open"}] and not skipped


def test_filtered_rows_are_the_ones_in_range(copied):
    body = _board({**BASE, "measures": COUNT})
    out = B.run(ORG, _cat(), body, {}, filters=[{"label": "Approved payout amount", "op": "between", "value": [500, 3000]}])
    assert out["tiles"][0]["rows"] == [[2]]


def test_the_filter_bar_offers_each_field_as_the_filter_it_takes():
    opts = {o["label"]: o for o in B.filter_options(_cat(), _board({**BASE, "measures": COUNT}), {})}
    assert opts["Status"]["kind"] == "choice" and opts["Status"]["shown"] and opts["Status"]["choices"] == ["Open", "Settled"]
    assert opts["Approved payout amount"]["kind"] == "number" and not opts["Approved payout amount"]["shown"]
    assert opts["Date filed"]["kind"] == "date" and opts["Claim number"]["kind"] == "text"
    assert "Claimant bank account" not in opts and "Id" not in opts and "Embedding" not in opts


def test_a_drill_goes_on_from_a_drill_and_says_each_step(copied):
    body = _board({**BASE, "measures": COUNT, "dimensions": [{"field": "dateFiled", "bucket": "year"}]})
    year = str((TODAY - dt.timedelta(days=3)).year)
    q = (TODAY - dt.timedelta(days=3))
    quarter = f"{q.year}-Q{(q.month - 1) // 3 + 1}"
    out = B.run(ORG, _cat(), body, {}, drill={"tile": "t1", "steps": [
        {"at": [{"field": "dateFiled", "value": year}], "to": "down"},
        {"at": [{"field": "dateFiled", "value": quarter}], "to": "records"}]})
    t = out["tiles"][0]
    assert "CL-1" in {r[0] for r in t["rows"]} and "CL-4" not in {r[0] for r in t["rows"]}
    assert t["drilled"] == f"Date filed {year}, by quarter; then The records behind Date filed {quarter}"


def test_a_drill_too_deep_is_refused():
    body = _board({**BASE, "measures": COUNT, "dimensions": [{"field": "status"}]})
    with pytest.raises(Q.QueryProblem, match="at most 6 levels"):
        B.run(ORG, _cat(), body, {}, drill={"tile": "t1", "steps": [{"at": [], "to": "down"}] * 7})
