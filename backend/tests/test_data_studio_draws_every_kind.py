"""Data Studio draws the ways it was missing (plan 2026-12-27, part 7).

A dial, a progress ring, a bullet against its target and number cards; how one value is spread over its records (a
histogram, a box plot); groupings as flows, rings within rings, a tree, a breakdown to click through and a network;
days on a calendar, spans on a timeline, countries filled in and words sized by their value.

What matters: each is offered only where the answer fits it (`query.fits`), the two that spread a value out are
answered by their own SQL over every record the person may see, a way that can't be drawn is drawn the nearest way
and said, and every still export and app chart says what it drew instead.
"""
from __future__ import annotations

import pytest

from services.data_studio import app_charts as AC
from services.data_studio import export as X
from services.data_studio import query as Q
from tests.test_data_studio_answers_from_the_apps_data import ORG, _cat, copied  # noqa: F401 — the fixture

BASE = {"from": {"record": "ab12.claims"}}
COUNT = [{"key": "n", "aggregation": "count"}]
PAID = {"key": "paid", "aggregation": "sum", "field": "approvedPayoutAmount"}
NEW = ("gauge", "ring", "bullet", "cards", "histogram", "boxplot", "sankey", "sunburst", "tree", "breakdown", "graph",
       "calendar", "gantt", "regions", "wordcloud")


def _c(key, role, kind="number", label=None, bucket=None, **more):
    return {"key": key, "label": label or key, "kind": kind, "role": role, "bucket": bucket, **more}


def test_every_new_way_is_known_said_and_drawn_still():
    for kind in NEW:
        assert kind in Q.SHOWS and kind in Q.SHOW_WORDS
        assert kind in X.STILL, kind                       # a PDF, picture, Excel or PowerPoint says what it drew instead
        assert X.STILL[kind] in ("number", "bar", "line", "table")


# ── what fits ──────────────────────────────────────────────────────────────

def test_one_number_fits_a_dial_and_with_a_target_a_ring_and_a_bullet():
    assert "gauge" in Q.fits({}, [_c("n", "measure")], [[4]])
    assert "ring" not in Q.fits({}, [_c("n", "measure")], [[4]])
    with_target = [_c("n", "measure"), _c("n__target", "compare"), _c("n__change", "compare", "percent")]
    can = Q.fits({}, with_target, [[4, 5, -20.0]])
    assert "ring" in can and "bullet" in can
    assert "ring" in Q.fits({}, [_c("rate", "measure", "percent")], [[42.0]])     # a percent is a ring of 100


def test_several_numbers_fit_cards():
    assert Q.fits({}, [_c("a", "measure"), _c("b", "measure")], [[1, 2]])[:2] == ["kpi", "cards"]


def test_a_value_worked_out_from_a_number_field_can_be_spread_out():
    one = [_c("paid", "measure", "money", aggregation="sum")]
    assert {"histogram", "boxplot"} <= set(Q.fits({}, one, [[3900.0]]))
    assert "histogram" not in Q.fits({}, [_c("n", "measure", aggregation="count")], [[4]])    # a count has nothing to spread
    grouped = [_c("carrier", "dimension", "link"), _c("paid", "measure", "money", aggregation="avg")]
    can = Q.fits({}, grouped, [["a", 1.0], ["b", 2.0]])
    assert "boxplot" in can and "histogram" not in can


def test_groupings_fit_flows_rings_a_tree_a_breakdown_and_a_network():
    two = [_c("from", "dimension", "text"), _c("to", "dimension", "text"), _c("n", "measure")]
    can = Q.fits({}, two, [["a", "b", 1], ["b", "c", 2]])
    assert {"sankey", "sunburst", "tree", "breakdown", "graph"} <= set(can)
    three = two[:2] + [_c("kind", "dimension", "choice"), _c("n", "measure")]
    can3 = Q.fits({}, three, [["a", "b", "x", 1]])
    assert {"sankey", "sunburst", "tree", "breakdown"} <= set(can3) and "stacked" not in can3 and "graph" not in can3
    timed = [_c("d", "dimension", "date", bucket="month"), _c("s", "dimension", "choice"), _c("n", "measure")]
    assert "graph" not in Q.fits({}, timed, [["2026-01", "a", 1], ["2026-02", "b", 2]])


def test_days_fit_a_calendar_and_months_do_not():
    day = [_c("d", "dimension", "date", bucket="day"), _c("n", "measure")]
    month = [_c("d", "dimension", "date", bucket="month"), _c("n", "measure")]
    assert "calendar" in Q.fits({}, day, [["2026-01-01", 1]])
    assert "calendar" not in Q.fits({}, month, [["2026-01", 1]])


def test_a_start_and_an_end_fit_a_timeline_and_not_bars_with_a_line():
    spans = [_c("project", "dimension", "text"), _c("start", "measure", "date"), _c("end", "measure", "date")]
    can = Q.fits({}, spans, [["a", "2026-01-01", "2026-02-01"], ["b", "2026-01-05", "2026-03-01"], ["c", "2026-02-01", "2026-04-01"]])
    assert can[0] == "gantt" and "combo" not in can and "scatter" not in can
    listed = [_c("name", "column", "text"), _c("from", "column", "date"), _c("to", "column", "date")]
    assert Q.fits({"columns": ["name", "from", "to"]}, listed, [["x", "2026-01-01", "2026-01-09"]]) == ["gantt", "table"]


def test_countries_fit_a_filled_map_and_words_fit_a_word_cloud():
    places = [_c("country", "dimension", "place"), _c("n", "measure")]
    assert {"map", "regions"} <= set(Q.fits({}, places, [["SA", 1], ["AE", 2]]))
    words = [_c("tag", "dimension", "text"), _c("n", "measure")]
    assert "wordcloud" in Q.fits({}, words, [[f"w{i}", i] for i in range(8)])
    assert "wordcloud" not in Q.fits({}, words, [["a", 1], ["b", 2]])                  # too few words to say anything


# ── a histogram: each record's value in a band of a round width ────────────

def test_a_histogram_counts_the_records_in_each_band_and_keeps_the_empty_ones(copied):
    out = Q.run(ORG, _cat(), {**BASE, "measures": [PAID], "show": "histogram"})
    assert out["chart"] == "histogram" and "note" not in out
    band, counted = out["columns"]
    assert band["kind"] == "range" and band["of"] == "money" and counted["role"] == "measure"
    # 400, 1,000 and 2,500 paid (one claim has none): five bands of 500 from 0, the empty ones kept
    assert band["edges"] == [[0, 500], [500, 1000], [1000, 1500], [1500, 2000], [2000, 2500]]
    assert out["rows"] == [["0 to 500", 1], ["500 to 1,000", 0], ["1,000 to 1,500", 1], ["1,500 to 2,000", 0], ["2,000 to 2,500", 1]]
    # offered beside every way the same report fits when it adds the value up
    assert out["fits"][0] == "histogram" and {"number", "gauge", "boxplot"} <= set(out["fits"])
    assert "analysis" not in out


def test_a_histogram_keeps_to_the_reports_conditions(copied):
    out = Q.run(ORG, _cat(), {**BASE, "measures": [PAID], "show": "histogram",
                              "where": [{"field": "status", "op": "is", "value": "Settled"},
                                        {"field": "approvedPayoutAmount", "op": "gte", "value": 1000}]})
    assert sum(r[1] for r in out["rows"]) == 2


def test_a_histogram_of_one_value_is_one_band():
    cols = [_c("x", "dimension", "range"), _c("n", "measure")]
    assert Q.bins(cols, [[0, None, None, 7.0, 3]]) == [["7", 3]] and cols[0]["edges"] == [[7.0, 7.0]]
    assert Q.bins(cols, []) == [] and cols[0]["edges"] == []


def test_band_edges_are_said_as_people_write_them():
    assert Q._short(0.30000000000000004) == "0.3" and Q._short(1500.0) == "1,500" and Q._short(0.25) == "0.25"


def test_a_histogram_with_a_grouping_is_drawn_another_way_and_said(copied):
    out = Q.run(ORG, _cat(), {**BASE, "measures": [PAID], "dimensions": [{"field": "status"}], "show": "histogram"})
    assert out["chart"] != "histogram" and "can't be drawn as a histogram" in out["note"]


# ── a box plot: how a value is spread in each group ────────────────────────

def test_a_box_plot_gives_each_group_its_five_numbers(copied):
    out = Q.run(ORG, _cat(), {**BASE, "measures": [{**PAID, "aggregation": "avg"}],
                              "dimensions": [{"field": "carrierId"}], "show": "boxplot"})
    assert out["chart"] == "boxplot"
    keys = [c["key"] for c in out["columns"]]
    assert keys == ["carrierId", "paid__min", "paid__q1", "paid__median", "paid__q3", "paid__max", "n"]
    by = {r[0]: r[1:] for r in out["rows"]}
    assert by["Maersk Line"] == [1000.0, 1375.0, 1750.0, 2125.0, 2500.0, 2]
    assert by["DB Schenker"] == [400.0, 400.0, 400.0, 400.0, 400.0, 1]
    assert "MSC" not in by                        # its one claim has nothing paid: nothing to spread
    assert out["fits"][0] == "boxplot" and "bar" in out["fits"]


def test_a_box_plot_of_everything_is_one_box(copied):
    out = Q.run(ORG, _cat(), {**BASE, "measures": [PAID], "show": "boxplot"})
    assert out["rows"] == [[400.0, 700.0, 1000.0, 1750.0, 2500.0, 3]]


def test_a_count_cannot_be_spread_out(copied):
    out = Q.run(ORG, _cat(), {**BASE, "measures": COUNT, "show": "boxplot"})
    assert out["chart"] != "boxplot" and "note" in out


def test_spreading_is_not_set_beside_an_earlier_period(copied):
    out = Q.run(ORG, _cat(), {**BASE, "measures": [PAID], "show": "histogram",
                              "period": {"field": "dateFiled", "window": "this_year"}, "compare": "previous_period"})
    assert out["chart"] != "histogram"


# ── groupings three deep, and a timeline from a list ───────────────────────

def test_ways_that_nest_take_three_groupings_and_others_two():
    dims = [{"field": "status"}, {"field": "carrierId"}, {"field": "dateFiled", "bucket": "year"}]
    deep = Q.check(_cat(), {**BASE, "measures": COUNT, "dimensions": dims, "show": "sankey"}).q
    flat = Q.check(_cat(), {**BASE, "measures": COUNT, "dimensions": dims, "show": "bar"}).q
    assert len(deep["dimensions"]) == 3 and len(flat["dimensions"]) == 2


def test_a_three_deep_answer_is_drawn_as_flows(copied):
    out = Q.run(ORG, _cat(), {**BASE, "measures": COUNT, "show": "sunburst",
                              "dimensions": [{"field": "status"}, {"field": "carrierId"}, {"field": "dateFiled", "bucket": "year"}]})
    assert out["chart"] == "sunburst" and len([c for c in out["columns"] if c["role"] == "dimension"]) == 3


def test_a_list_can_be_a_timeline():
    q = Q.check(_cat(), {**BASE, "columns": ["claimNumber", "dateFiled"], "show": "gantt"}).q
    assert q["show"] == "gantt"
    assert Q.check(_cat(), {**BASE, "columns": ["claimNumber"], "show": "sankey"}).q["show"] == "table"


# ── an app's chart ─────────────────────────────────────────────────────────

def test_an_app_chart_refuses_what_it_cannot_work_out_and_draws_the_rest_its_nearest_way():
    assert AC.SHOW_TO_MARK["sunburst"] == "treemap" and AC.SHOW_TO_MARK["calendar"] == "line"
    for kind in NEW:
        assert AC.SHOW_TO_MARK.get(kind, "bar") in ("bar", "line", "area", "donut", "funnel", "treemap", "heatmap", "scatter")


@pytest.mark.parametrize("report,said", [
    ({**BASE, "measures": [PAID], "show": "histogram"}, "spreads each record's value out"),
    ({**BASE, "measures": COUNT, "show": "tree",
      "dimensions": [{"field": "status"}, {"field": "carrierId"}, {"field": "dateFiled", "bucket": "year"}]}, "three things"),
])
def test_an_app_chart_says_why_it_cannot(report, said):
    with pytest.raises(AC.NotForAnApp, match=said):
        AC.to_spec(_cat(), {"data": {}}, report, label="x")
