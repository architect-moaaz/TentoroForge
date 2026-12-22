"""Data Studio says what the numbers do (plan 2026-12-22-data-studio-beyond.md, part D): the trend, a forecast with a
band, points far from the usual, and why a number changed. Worked out by code from the rows, never by a model; a
period that hasn't finished never reads as a fall; every figure in the words is one the rows back.
"""
from __future__ import annotations

import datetime as dt

import pytest

from services.data_studio import analysis as AN
from services.data_studio import query as Q
from tests.test_data_studio_answers_from_the_apps_data import ORG, _cat, copied  # noqa: F401 — the fixture

D = dt.date
MONTHLY = {"measures": [{"key": "n", "aggregation": "count"}]}


def _cols(bucket="month", kind="number", label="Count"):
    return [{"key": "dateFiled", "label": "Date filed", "kind": "date", "role": "dimension", "bucket": bucket},
            {"key": "n", "label": label, "kind": kind, "role": "measure"}]


# ── the pieces ─────────────────────────────────────────────────────────────

def test_a_straight_line_has_its_slope_and_fits_exactly():
    t = AN.trend([10, 12, 14, 16, 18])
    assert t["slope"] == pytest.approx(2) and t["intercept"] == pytest.approx(10) and t["r2"] == pytest.approx(1)


def test_too_few_points_have_no_trend_forecast_or_unusual_point():
    assert AN.trend([1, 2]) is None
    assert AN.forecast([1, 2, 3, 4, 5], 3) == []
    assert AN.unusual([1, 2, 3, 4, 50]) == []


def test_a_forecast_carries_the_trend_on_and_its_band_widens():
    fc = AN.forecast([10, 12, 14, 16, 18, 20, 22, 24], 3)
    assert [round(f["value"]) for f in fc] == [26, 28, 30]
    widths = [f["hi"] - f["lo"] for f in fc]
    assert widths == sorted(widths)


def test_a_forecast_of_counts_never_goes_below_nought():
    fc = AN.forecast([50, 40, 30, 20, 12, 5], 6)
    assert all(f["value"] >= 0 and f["lo"] >= 0 for f in fc)


def test_a_point_far_from_its_neighbours_is_unusual_and_the_rest_are_not():
    ys = [40, 42, 39, 41, 95, 40, 43, 41]
    odd = AN.unusual(ys)
    assert [u["i"] for u in odd] == [4] and odd[0]["usual"] == pytest.approx(41)


def test_a_flat_run_with_one_jump_marks_the_jump():
    assert [u["i"] for u in AN.unusual([5, 5, 5, 5, 30, 5, 5])] == [4]


# ── over an answer ─────────────────────────────────────────────────────────

def test_an_answer_over_time_says_its_trend_and_its_unusual_month():
    rows = [["2026-01", 40], ["2026-02", 42], ["2026-03", 95], ["2026-04", 41], ["2026-05", 43], ["2026-06", 44], ["2026-07", 46]]
    a = AN.analyse(MONTHLY, _cols(), rows, today=D(2026, 12, 22))
    assert a["unusual"][0]["at"] == "2026-03" and a["unusual"][0]["high"]
    assert "2026-03 was unusually high: 95 against a usual 42." in a["said"]
    assert "forecast" not in a


def test_a_month_not_yet_finished_is_left_out_and_said():
    rows = [["2026-09", 30], ["2026-10", 32], ["2026-11", 34], ["2026-12", 5]]
    a = AN.analyse(MONTHLY, _cols(), rows, today=D(2026, 12, 22))
    assert a["periods"] == ["2026-09", "2026-10", "2026-11"]
    assert a["notes"] == ["2026-12 hasn't finished, so it is left out of the trend and the forecast."]
    assert a["said"][0] == "Count is rising by about 2 a month."


def test_a_missing_month_of_counts_is_nought_not_skipped():
    rows = [["2026-01", 10], ["2026-02", 10], ["2026-04", 10]]
    a = AN.analyse(MONTHLY, _cols(), rows, today=D(2026, 12, 22))
    assert a["periods"] == ["2026-01", "2026-02", "2026-03", "2026-04"]


def test_a_missing_month_of_averages_is_left_out():
    q = {"measures": [{"key": "n", "aggregation": "avg", "field": "approvedPayoutAmount"}]}
    a = AN.analyse(q, _cols(), [["2026-01", 10], ["2026-02", 11], ["2026-04", 12]], today=D(2026, 12, 22))
    assert a["periods"] == ["2026-01", "2026-02", "2026-04"]


def test_a_forecast_is_given_when_asked_with_the_periods_it_is_for():
    rows = [[f"2026-{m:02d}", 10 + 2 * m] for m in range(1, 9)]
    a = AN.analyse({**MONTHLY, "analyse": {"forecast": 2}}, _cols(), rows, today=D(2026, 12, 22), steps=2)
    assert [f["at"] for f in a["forecast"]] == ["2026-09", "2026-10"]
    assert a["said"][-1].startswith("The forecast for 2026-10 is about 30")


def test_a_forecast_with_too_few_periods_says_so():
    rows = [["2026-01", 1], ["2026-02", 2], ["2026-03", 3]]
    a = AN.analyse(MONTHLY, _cols(), rows, today=D(2026, 12, 22), steps=3)
    assert a["forecast"] == [] and "A forecast needs 6 finished periods; this has 3." in a["notes"]


def test_quarters_and_years_go_on_in_order():
    q_rows = [["2025-Q3", 1], ["2025-Q4", 2], ["2026-Q1", 3], ["2026-Q2", 4], ["2026-Q3", 5], ["2026-Q4", 6]]
    a = AN.analyse(MONTHLY, _cols("quarter"), q_rows, today=D(2027, 2, 1), steps=2)
    assert [f["at"] for f in a["forecast"]] == ["2027-Q1", "2027-Q2"]


def test_an_answer_not_over_time_has_no_analysis():
    cols = [{"key": "status", "label": "Status", "kind": "choice", "role": "dimension", "bucket": None},
            {"key": "n", "label": "Count", "kind": "number", "role": "measure"}]
    assert AN.analyse(MONTHLY, cols, [["Open", 1], ["Settled", 3], ["x", 2]]) is None


def test_the_engine_answers_with_its_analysis_and_checks_the_ask(copied):
    out = Q.run(ORG, _cat(), {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}],
                              "dimensions": [{"field": "dateFiled", "bucket": "month"}], "analyse": {"trend": True, "forecast": 40}})
    assert out["query"]["analyse"] == {"trend": True, "forecast": 12}
    assert "analysis" in out and out["analysis"]["periods"]
    with pytest.raises(Q.QueryProblem, match="periods ahead"):
        Q.check(_cat(), {"from": {"record": "ab12.claims"}, "analyse": {"forecast": "soon"}})


# ── why did it change? ─────────────────────────────────────────────────────

CLAIMS = {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}],
          "period": {"field": "dateFiled", "window": "last_30_days"}}


def test_a_change_is_split_into_the_groups_that_made_it(copied):
    out = AN.explain(ORG, _cat(), CLAIMS)
    # two claims in the last 30 days, one in the 30 before: the new one is MSC's, and it is Open
    assert (out["now"], out["before"], out["change"]) == (2, 1, 1)
    by = {s["label"]: s for s in out["splits"]}
    assert by["Status"]["groups"] == [{"group": "Open", "now": 1.0, "before": 0.0, "change": 1.0}] and by["Status"]["share"] == 1
    assert by["Carrier"]["top"] == ["MSC"]
    assert out["said"] == ("Number of claim records rose by 1, from 1 to 2, against the period just before. "
                           "Most of the rise came from Carrier MSC (+1).")


def test_why_needs_a_period_and_a_number_that_adds_up(copied):
    with pytest.raises(Q.QueryProblem, match="give it a period"):
        AN.explain(ORG, _cat(), {**CLAIMS, "period": None})
    with pytest.raises(Q.QueryProblem, match="can't be split"):
        AN.explain(ORG, _cat(), {**CLAIMS, "measures": [{"key": "a", "aggregation": "avg", "field": "approvedPayoutAmount"}]})
    with pytest.raises(Q.QueryProblem, match="can't be split"):
        AN.explain(ORG, _cat(), {**CLAIMS, "measures": [{"key": "s", "aggregation": "count", "as": "share"}]})


def test_no_change_is_said_plainly(copied):
    out = AN.explain(ORG, _cat(), {**CLAIMS, "where": [{"field": "status", "op": "is", "value": "Settled"}]})
    assert out["change"] == 0 and out["said"] == "Number of claim records didn't change against the period just before: 1 both times."


def test_no_trend_is_said_only_when_the_trend_was_asked_for():
    rows = [["2026-01", 10], ["2026-02", 30], ["2026-03", 10], ["2026-04", 30], ["2026-05", 10]]
    assert AN.analyse(MONTHLY, _cols(), rows, today=D(2026, 12, 22))["said"] == []
    asked = AN.analyse({**MONTHLY, "analyse": {"trend": True}}, _cols(), rows, today=D(2026, 12, 22))
    assert asked["said"] == ["Count has no steady rise or fall."]
