"""Data Studio draws more ways than bars, a line, a ring and a table (plan 2026-12-22-data-studio-beyond.md, part A).

What matters: a person is offered only the ways an answer can be drawn so that the picture says something
(`query.fits`), a way that no longer fits is drawn as the nearest that does and said, colour rules are checked like
every other part of a report, a target can stand across bars, and a still export says what it drew instead.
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


def _c(key, role, kind="number", label=None, bucket=None):
    return {"key": key, "label": label or key, "kind": kind, "role": role, "bucket": bucket}


# ── what fits ──────────────────────────────────────────────────────────────

def test_one_number_fits_a_number_or_a_number_against_a_target():
    assert Q.fits({}, [_c("n", "measure")], [[4]]) == ["number", "kpi", "gauge", "table"]


def test_a_few_categories_fit_bars_a_ring_a_funnel_blocks_and_a_waterfall():
    cols = [_c("status", "dimension", "choice"), _c("n", "measure")]
    assert Q.fits({}, cols, [["Open", 1], ["Settled", 3]]) == ["bar", "donut", "funnel", "treemap", "waterfall", "breakdown", "tree", "matrix", "table"]


def test_many_categories_are_not_offered_a_ring_or_a_funnel():
    cols = [_c("carrier", "dimension", "text"), _c("n", "measure")]
    rows = [[f"c{i}", i] for i in range(20)]
    can = Q.fits({}, cols, rows)
    assert "donut" not in can and "funnel" not in can and can[0] == "bar"


def test_time_fits_a_line_and_a_band_and_never_a_ring():
    cols = [_c("dateFiled", "dimension", "date", bucket="month"), _c("n", "measure")]
    can = Q.fits({}, cols, [["2026-01-01", 1], ["2026-02-01", 2]])
    assert can[:2] == ["line", "area"] and "donut" not in can


def test_two_groupings_over_time_fit_a_line_each():
    cols = [_c("dateFiled", "dimension", "date", bucket="month"), _c("status", "dimension", "choice"), _c("n", "measure")]
    assert Q.fits({}, cols, [["2026-01-01", "Open", 1]])[:4] == ["line", "area", "stacked", "heatmap"]


def test_two_groupings_fit_stacked_bars_and_a_heat_map():
    cols = [_c("carrier", "dimension", "text"), _c("status", "dimension", "choice"), _c("n", "measure")]
    assert Q.fits({}, cols, [["a", "Open", 1]]) == ["stacked", "heatmap", "sankey", "sunburst", "breakdown", "tree", "matrix", "table"]


def test_two_values_fit_bars_with_a_line_and_dots():
    cols = [_c("carrier", "dimension", "text"), _c("n", "measure"), _c("paid", "measure", "money")]
    assert Q.fits({}, cols, [["a", 1, 2], ["b", 2, 3], ["c", 3, 1]]) == ["combo", "scatter", "matrix", "table"]


def test_a_latitude_and_a_longitude_fit_a_map():
    cols = [_c("name", "column", "text"), _c("latitude", "column"), _c("longitude", "column")]
    assert Q.fits({"columns": ["name", "latitude", "longitude"]}, cols, [["x", 24.7, 46.7]]) == ["map", "table"]
    assert Q.lat_lng(cols) == (1, 2)
    # by the words a person sees, too: "Average lat" of a grouped report
    grouped = [_c("city", "dimension", "text"), _c("m1", "measure", label="Average lat"), _c("m2", "measure", label="Average lng")]
    assert Q.lat_lng(grouped) == (1, 2) and "map" in Q.fits({}, grouped, [["Riyadh", 24.7, 46.7]])


def test_a_list_with_no_place_fits_only_a_table():
    assert Q.fits({"columns": ["a"]}, [_c("a", "column", "text")], [["x"]]) == ["table"]
    assert Q.lat_lng([_c("plate", "column", "text"), _c("total", "column")]) is None


# ── answers carry what fits, and a way that doesn't fit is said ────────────

def test_an_answer_says_what_it_can_be_drawn_as(copied):
    out = Q.run(ORG, _cat(), {**BASE, "measures": COUNT, "dimensions": [{"field": "status"}]})
    assert out["chart"] == "bar" and out["fits"][0] == "bar" and "donut" in out["fits"] and "note" not in out


def test_a_way_asked_for_that_does_not_fit_is_drawn_as_one_that_does_and_said(copied):
    out = Q.run(ORG, _cat(), {**BASE, "measures": COUNT, "dimensions": [{"field": "status"}], "show": "stacked"})
    assert out["chart"] == "bar"
    assert out["note"] == "It can't be drawn as stacked bars now, so it is shown as bars."


def test_a_way_that_fits_is_drawn_as_asked(copied):
    out = Q.run(ORG, _cat(), {**BASE, "measures": COUNT, "dimensions": [{"field": "status"}], "show": "treemap"})
    assert out["chart"] == "treemap" and "note" not in out


def test_the_new_ways_are_all_known_to_the_engine():
    for kind in ("kpi", "area", "stacked", "combo", "scatter", "funnel", "treemap", "waterfall", "heatmap", "map"):
        assert kind in Q.SHOWS and kind in Q.SHOW_WORDS


# ── a target across bars ───────────────────────────────────────────────────

def test_a_target_stands_beside_each_group(copied):
    out = Q.run(ORG, _cat(), {**BASE, "measures": COUNT, "dimensions": [{"field": "status"}], "compare": {"target": 2}})
    keys = [c["key"] for c in out["columns"]]
    assert keys[-2:] == ["n__target", "n__change"]
    by = {r[0]: r for r in out["rows"]}
    assert by["Settled"][2] == 2 and by["Settled"][3] == 50.0          # 3 settled against a target of 2: +50%
    assert by["Open"][3] == -50.0


# ── colour rules ───────────────────────────────────────────────────────────

def test_colour_rules_are_checked_and_kept():
    q = Q.check(_cat(), {**BASE, "measures": [PAID], "rules": [{"op": "lt", "value": "1000", "tone": "bad"},
                                                               {"measure": "paid", "op": "gte", "value": 2000, "tone": "good"}]}).q
    assert q["rules"] == [{"measure": "paid", "op": "lt", "value": 1000.0, "tone": "bad"},
                          {"measure": "paid", "op": "gte", "value": 2000.0, "tone": "good"}]


@pytest.mark.parametrize("bad,said", [
    ({"measure": "nope", "op": "lt", "value": 1, "tone": "bad"}, "one of the report's values"),
    ({"op": "about", "value": 1, "tone": "bad"}, "above or below"),
    ({"op": "lt", "value": 1, "tone": "red"}, "good, a warning or bad"),
    ({"op": "lt", "value": "lots", "tone": "bad"}, "not a figure"),
    ({"op": "lt", "tone": "bad"}, "needs a figure"),
])
def test_a_colour_rule_that_is_not_one_is_refused_in_words(bad, said):
    with pytest.raises(Q.QueryProblem, match=said):
        Q.check(_cat(), {**BASE, "measures": [PAID], "rules": [bad]})


def test_too_many_colour_rules_are_refused():
    with pytest.raises(Q.QueryProblem, match="at most 6"):
        Q.check(_cat(), {**BASE, "measures": [PAID], "rules": [{"op": "lt", "value": i, "tone": "bad"} for i in range(7)]})


def test_the_first_rule_a_value_meets_gives_its_colour():
    rules = [{"measure": "m", "op": "lt", "value": 10, "tone": "bad"}, {"measure": "m", "op": "lt", "value": 20, "tone": "warn"}]
    assert Q.tone_of(rules, "m", 5) == "bad"
    assert Q.tone_of(rules, "m", 15) == "warn"
    assert Q.tone_of(rules, "m", 25) is None
    assert Q.tone_of(rules, "other", 5) is None and Q.tone_of(rules, "m", None) is None and Q.tone_of(rules, "m", True) is None


def test_a_boards_tile_carries_its_colour_rules(copied):
    from services.data_studio import boards as B
    body = {"tiles": [{"id": "t1", "kind": "report", "w": 2, "h": 1,
                       "query": {**BASE, "measures": [PAID], "rules": [{"op": "lt", "value": 1, "tone": "bad"}]}}]}
    tile = B.run(ORG, _cat(), body, {})["tiles"][0]
    assert tile["rules"] == [{"measure": "paid", "op": "lt", "value": 1.0, "tone": "bad"}]


# ── still exports and app pages ────────────────────────────────────────────

def test_a_still_page_draws_each_new_way_as_its_nearest_and_says_so():
    t = X.still({"chart": "treemap", "how": "Counted claims."})
    assert t["chart"] == "bar" and t["how"].endswith("On screen this is blocks; here it is bars.")
    assert X.still({"chart": "kpi", "how": ""})["chart"] == "number"
    assert X.still({"chart": "heatmap"})["chart"] == "table"
    assert X.still({"chart": "bar", "how": "x"}) == {"chart": "bar", "how": "x"}


def test_every_way_has_an_app_chart_mark_or_is_drawn_as_bars():
    for kind in Q.SHOWS:
        if kind not in ("number", "kpi", "map"):
            assert AC.SHOW_TO_MARK.get(kind, "bar") in ("bar", "line", "area", "donut", "funnel", "treemap", "heatmap", "scatter")
