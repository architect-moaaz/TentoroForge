"""A matrix with subtotals, and time intelligence (plan 2026-12-23 parts B and C).

A matrix nests up to three row groupings, puts one grouping across, and adds a subtotal for every group, a total per
column and a grand total, all from one GROUPING SETS query: the totals are the data's own, never the sum of what was
shown. Periods so far this month, quarter or year are set beside the same stretch before. A value can be shown as a
running total, a moving average, a rank or a change from the row before, along the first grouping."""
from __future__ import annotations

import datetime as dt
import uuid

import pytest

from services.data_studio import catalogue as C
from services.data_studio import query as Q
from services.data_studio import sync

ORG = uuid.UUID("00000000-0000-0000-0000-0000000000dd")
D = dt.date

DOC = {"data": {"entities": [
    {"id": "S", "name": "Sale", "table": "sales", "labelField": "ref", "fields": [
        {"name": "id", "type": "uuid"}, {"name": "ref", "type": "string"},
        {"name": "region", "type": "enum", "enumValues": ["North", "South"]},
        {"name": "channel", "type": "enum", "enumValues": ["Shop", "Web"]},
        {"name": "product", "type": "string"}, {"name": "amount", "type": "money"}, {"name": "soldOn", "type": "date"}]}]}}

SALES = [  # id, ref, region, channel, product, amount, sold on
    ("s1", "A1", "North", "Shop", "Tea", 10.0, D(2026, 1, 5)),
    ("s2", "A2", "North", "Web", "Tea", 20.0, D(2026, 1, 20)),
    ("s3", "A3", "North", "Web", "Cake", 5.0, D(2026, 2, 3)),
    ("s4", "A4", "South", "Shop", "Tea", 40.0, D(2026, 2, 14)),
    ("s5", "A5", "South", "Shop", "Cake", 1.0, D(2026, 3, 1)),
    ("s6", "A6", "South", "Web", "Cake", 4.0, D(2026, 3, 9)),
]


def _reader(url):
    cols = ["id", "ref", "region", "channel", "product", "amount", "sold_on"]

    class Con:
        def close(self): pass
        def rollback(self): pass
    return Con(), (lambda t: cols), (lambda t, want: (tuple(r[cols.index(c)] for c in want) for r in SALES))


@pytest.fixture
def cat(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    c = C.build([("sa01", "Sales", "/x", DOC)])
    sync.copy_all(ORG, c, {"sa01": ("x", "preview")}, reader=_reader)
    return c


def _q(dims, **kw):
    return {"from": {"record": "sa01.sales"}, "measures": [{"key": "total", "aggregation": "sum", "field": "amount"}],
            "dimensions": [{"field": d} if isinstance(d, str) else d for d in dims], **kw}


# ── B: the matrix ──────────────────────────────────────────────────────────

def test_a_matrix_nests_the_rows_and_adds_a_subtotal_for_each_group_and_a_grand_total(cat):
    out = Q.run(ORG, cat, _q(["region", "product"], show="matrix"))
    assert out["chart"] == "matrix"
    m = out["matrix"]
    lines = [(ln["level"], tuple(ln["at"]), ln["all"][0], ln["total"]) for ln in m["lines"]]
    assert lines == [(1, ("South",), 45.0, True), (2, ("South", "Tea"), 40.0, False), (2, ("South", "Cake"), 5.0, False),
                     (1, ("North",), 35.0, True), (2, ("North", "Tea"), 30.0, False), (2, ("North", "Cake"), 5.0, False)]
    assert m["grand"]["all"] == [80.0]
    assert "subtotals and a grand total" in out["how"]
    assert sorted(tuple(r) for r in out["rows"]) == sorted([("North", "Cake", 5.0), ("North", "Tea", 30.0),
                                                            ("South", "Cake", 5.0), ("South", "Tea", 40.0)])


def test_a_grouping_across_gives_a_column_each_and_a_total_per_column(cat):
    q = _q(["region"], show="matrix", across={"field": "channel"})
    q["measures"].append({"key": "n", "aggregation": "count"})
    m = Q.run(ORG, cat, q)["matrix"]
    assert m["heads"] == ["Shop", "Web"]              # the larger column first
    north = next(ln for ln in m["lines"] if ln["at"] == ["North"])
    assert north["cells"] == [[10.0, 1], [25.0, 2]] and north["all"] == [35.0, 3]
    assert m["grand"]["cells"] == [[51.0, 3], [29.0, 3]] and m["grand"]["all"] == [80.0, 6]


def test_a_date_across_is_in_date_order_and_rows_three_deep(cat):
    q = _q(["region", "channel", "product"], show="matrix", across={"field": "soldOn", "bucket": "month"})
    m = Q.run(ORG, cat, q)["matrix"]
    assert [str(h)[:7] for h in m["heads"]] == ["2026-01", "2026-02", "2026-03"]
    assert {ln["level"] for ln in m["lines"]} == {1, 2, 3}
    north_web = next(ln for ln in m["lines"] if ln["at"] == ["North", "Web"])
    assert north_web["total"] and north_web["all"] == [25.0] and north_web["cells"][0] == [20.0]


def test_a_totals_counts_each_record_once_even_where_a_mean_is_asked(cat):
    # an average subtotal is the average of the records, not the average of the averages shown
    q = {"from": {"record": "sa01.sales"}, "measures": [{"key": "avg", "aggregation": "avg", "field": "amount"}],
         "dimensions": [{"field": "region"}, {"field": "product"}], "show": "matrix"}
    m = Q.run(ORG, cat, q)["matrix"]
    assert m["grand"]["all"] == [round(80.0 / 6, 2)]
    south = next(ln for ln in m["lines"] if ln["at"] == ["South"])
    assert south["all"] == [15.0]


def test_what_a_matrix_cannot_be_is_said(cat):
    with pytest.raises(Q.QueryProblem, match="needs a grouping"):
        Q.check(cat, {"from": {"record": "sa01.sales"}, "measures": [{"aggregation": "count"}], "show": "matrix"})
    with pytest.raises(Q.QueryProblem, match="already one of the rows"):
        Q.check(cat, _q(["region"], show="matrix", across={"field": "region"}))
    with pytest.raises(Q.QueryProblem, match="as it is"):
        Q.check(cat, {**_q(["region"], show="matrix"), "measures": [{"key": "t", "aggregation": "sum", "field": "amount", "as": "share"}]})


def test_a_matrix_is_offered_and_a_fourth_row_or_an_across_elsewhere_is_left_out(cat):
    assert "matrix" in Q.run(ORG, cat, _q(["region"]))["fits"]
    checked = Q.check(cat, _q(["region", "channel"], across={"field": "product"}, show="bar"))
    assert "across" not in checked.q and len(checked.q["dimensions"]) == 2
    four = Q.check(cat, _q(["region", "channel", "product", "ref"], show="matrix"))
    assert len(four.q["dimensions"]) == 3


# ── C: time intelligence ───────────────────────────────────────────────────

@pytest.mark.parametrize("window,today,expect", [
    ("year_to_date", D(2026, 5, 10), (D(2026, 1, 1), D(2026, 5, 11))),
    ("quarter_to_date", D(2026, 5, 10), (D(2026, 4, 1), D(2026, 5, 11))),
    ("month_to_date", D(2026, 5, 10), (D(2026, 5, 1), D(2026, 5, 11))),
    ("last_quarter", D(2026, 2, 10), (D(2025, 10, 1), D(2026, 1, 1))),
    ("last_12_months", D(2026, 5, 10), (D(2025, 5, 11), D(2026, 5, 11))),
])
def test_periods_so_far_and_the_last_twelve_months(window, today, expect):
    assert Q.window_range(window, today) == expect


@pytest.mark.parametrize("window,mode,expect,said", [
    ("year_to_date", "previous_period", (D(2025, 1, 1), D(2025, 5, 11)), "the same stretch last year"),
    ("year_to_date", "last_year", (D(2025, 1, 1), D(2025, 5, 11)), "the same stretch last year"),
    ("month_to_date", "previous_period", (D(2026, 4, 1), D(2026, 4, 11)), "the same days of the month before"),
    ("quarter_to_date", "previous_period", (D(2026, 1, 1), D(2026, 2, 11)), "the same days of the quarter before"),
    ("last_12_months", "previous_period", (D(2024, 5, 11), D(2025, 5, 11)), "the twelve months before"),
])
def test_a_period_so_far_is_set_beside_the_same_stretch_before(window, mode, expect, said):
    lo, hi, words = Q.comparison_period({"field": "soldOn", "window": window, "range": None}, mode, D(2026, 5, 10))
    assert (lo, hi) == expect and words == said


@pytest.mark.parametrize("window,mode,today,expect", [
    ("month_to_date", "previous_period", D(2026, 3, 30), (D(2026, 2, 1), D(2026, 3, 1))),   # all of the shorter February
    ("month_to_date", "previous_period", D(2026, 3, 28), (D(2026, 2, 1), D(2026, 3, 1))),
    ("month_to_date", "previous_period", D(2026, 3, 27), (D(2026, 2, 1), D(2026, 2, 28))),
    ("year_to_date", "last_year", D(2028, 2, 29), (D(2027, 1, 1), D(2027, 3, 1))),          # a leap day: to 28 Feb with it
    ("month_to_date", "last_year", D(2026, 5, 10), (D(2025, 5, 1), D(2025, 5, 11))),
])
def test_the_same_stretch_never_runs_past_a_shorter_month_or_loses_its_last_day(window, mode, today, expect):
    lo, hi, _ = Q.comparison_period({"field": "soldOn", "window": window, "range": None}, mode, today)
    assert (lo, hi) == expect


def _by_month(how, cat, **extra):
    q = {"from": {"record": "sa01.sales"}, "dimensions": [{"field": "soldOn", "bucket": "month"}],
         "measures": [{"key": "total", "aggregation": "sum", "field": "amount", "as": how, **extra}]}
    out = Q.run(ORG, cat, q)
    return [r[1] for r in out["rows"]], out


def test_a_running_total_a_moving_average_a_rank_and_a_change_along_the_months(cat):
    # January 30, February 45, March 5
    assert _by_month("running_total", cat)[0] == [30.0, 75.0, 80.0]
    assert _by_month("moving_average", cat, over=2)[0] == [30.0, 37.5, 25.0]
    assert _by_month("rank", cat)[0] == [2, 1, 3]
    assert _by_month("change", cat)[0] == [None, 15.0, -40.0]
    vals, out = _by_month("pct_change", cat)
    assert vals == [None, 50.0, -88.9]
    m = next(c for c in out["columns"] if c["role"] == "measure")
    assert m["kind"] == "percent" and m["label"] == "Total amount (% change)"
    assert "% change from the one before" in out["how"]


def test_with_a_second_grouping_each_series_runs_on_its_own(cat):
    q = {"from": {"record": "sa01.sales"}, "dimensions": [{"field": "soldOn", "bucket": "month"}, {"field": "region"}],
         "measures": [{"key": "total", "aggregation": "sum", "field": "amount", "as": "running_total"}]}
    rows = Q.run(ORG, cat, q)["rows"]
    north = [r[2] for r in rows if r[1] == "North"]
    south = [r[2] for r in rows if r[1] == "South"]
    assert north == [30.0, 35.0] and south == [40.0, 45.0]


def test_a_running_total_needs_something_to_run_along(cat):
    with pytest.raises(Q.QueryProblem, match="runs along a grouping"):
        Q.check(cat, {"from": {"record": "sa01.sales"}, "measures": [{"aggregation": "count", "as": "running_total"}]})


def test_a_matrix_exports_with_its_subtotals_and_grand_total(cat):
    from services.data_studio import export as X
    out = Q.run(ORG, cat, _q(["region", "product"], show="matrix", across={"field": "channel"}))
    t = X.still({"kind": "report", "title": "Sales", **out})
    assert t["chart"] == "table"
    assert [c["label"] for c in t["columns"]] == ["Region", "Product", "Shop", "Web", "Total"]
    assert t["rows"][0] == ["South (subtotal)", None, 41.0, 4.0, 45.0]
    assert t["rows"][-1] == ["Grand total", None, 51.0, 29.0, 80.0]
    assert X.to_csv(t).decode("utf-8-sig").splitlines()[-1] == "Grand total,,51.0,29.0,80.0"


# ── F: what-if values and switches ────────────────────────────────────────

def test_a_formula_names_a_what_if_value_and_says_what_it_was(cat):
    q = {"from": {"record": "sa01.sales"}, "dimensions": [{"field": "region"}],
         "calcs": [{"key": "after", "label": "After discount", "expression": "[Amount] * (1 - [Discount] / 100)"}],
         "measures": [{"key": "t", "aggregation": "sum", "field": "after"}], "params": {"Discount": 10}}
    out = Q.run(ORG, cat, q)
    assert {r[0]: r[1] for r in out["rows"]} == {"North": 31.5, "South": 40.5}
    assert "with Discount at 10" in out["how"]
    with pytest.raises(Q.QueryProblem, match="no field “Discount”"):
        Q.check(cat, {**q, "params": {}})
    for bad in ({"Discount": "ten"}, {"Discount": float("nan")}, {"x]; drop": 1}, {f"p{i}": i for i in range(9)}):
        with pytest.raises(Q.QueryProblem):
            Q.check(cat, {**q, "params": bad})


BOARD = {"tiles": [
    {"id": "t1", "kind": "report", "title": "By region", "query": {
        "from": {"record": "sa01.sales"}, "dimensions": [{"field": "region"}],
        "calcs": [{"key": "after", "label": "After discount", "expression": "[Amount] * (1 - [Discount] / 100)"}],
        "measures": [{"key": "t", "aggregation": "sum", "field": "after"}]}},
    {"id": "t2", "kind": "report", "title": "Sales", "query": {
        "from": {"record": "sa01.sales"}, "dimensions": [{"field": "region"}],
        "measures": [{"key": "t", "aggregation": "sum", "field": "amount"}]}}],
    "params": [{"id": "p1", "name": "Discount", "min": 0, "max": 50, "step": 5, "value": 0}],
    "switches": [{"id": "s1", "name": "Split by", "record": "sa01.sales", "slot": "grouping",
                  "options": [{"label": "Region", "field": "region"}, {"label": "Channel", "field": "channel"}]},
                 {"id": "s2", "name": "Show", "record": "sa01.sales", "slot": "value",
                  "options": [{"label": "Takings", "field": "amount"}, {"label": "Sales", "field": None, "aggregation": "count"}]}]}


def test_a_board_slider_and_switch_change_every_tile_that_reads_that_record(cat):
    from services.data_studio import boards as B
    from services.data_studio import items as I
    body = I.clean("board", BOARD)
    assert body["params"][0]["value"] == 0 and len(body["switches"]) == 2
    first = B.run(ORG, cat, body, {})
    t1 = {r[0]: r[1] for r in first["tiles"][0]["rows"]}
    assert t1 == {"North": 35.0, "South": 45.0} and first["params"] == {"p1": 0.0}
    slid = B.run(ORG, cat, body, {}, params={"p1": 80}, switches={"s1": 1, "s2": 1})
    assert slid["params"] == {"p1": 50.0}, "kept inside its range"
    assert slid["switches"] == {"s1": 1, "s2": 1}
    t2 = slid["tiles"][1]
    assert t2["columns"][0]["label"] == "Channel" and {r[0]: r[1] for r in t2["rows"]} == {"Shop": 3, "Web": 3}
    t1 = slid["tiles"][0]          # its value is switched to a count too, its grouping to channel
    assert {r[0]: r[1] for r in t1["rows"]} == {"Shop": 3, "Web": 3}


def test_a_switch_to_a_field_a_report_lacks_is_said_on_the_tile(cat):
    from services.data_studio import boards as B
    from services.data_studio import items as I
    body = I.clean("board", {**BOARD, "switches": [{"id": "s1", "name": "Split by", "record": "sa01.sales", "slot": "grouping",
                                                     "options": [{"label": "Region", "field": "region"}, {"label": "Gone", "field": "gone"}]}]})
    got = B.run(ORG, cat, body, {}, switches={"s1": 1})
    assert "cannot use" in got["tiles"][1]["note"] and got["tiles"][1]["columns"][0]["label"] == "Region"


def test_a_board_keeps_only_well_made_what_if_values_and_switches():
    from services.data_studio import items as I
    body = I.clean("board", {"tiles": [], "params": [{"name": "x]y", "min": 0, "max": 1}, {"name": "Rate", "min": 5, "max": 5, "value": 9},
                                                      {"name": "rate", "min": 0, "max": 1}],
                             "switches": [{"name": "One", "slot": "value", "record": "a.b", "options": [{"label": "x", "field": "f"}]},
                                          {"name": "Bad", "slot": "nope", "options": []}]})
    assert [p["name"] for p in body["params"]] == ["Rate"] and body["params"][0]["max"] == 6.0 and body["params"][0]["value"] == 6.0
    assert "switches" not in body
