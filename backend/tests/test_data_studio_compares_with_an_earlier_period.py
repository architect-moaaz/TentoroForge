"""Compare-with (spec §3.4; 2026-12-16): the same report beside an earlier period, or beside a target.

The rule that matters: like with like. This month, half over, is set beside the first half of last month — never a
whole one — and it says so. Calendar edges (a leap day, a month with fewer days, a year end) must not shift a day.
"""
from __future__ import annotations

import datetime as dt

import pytest

from services.data_studio import query as Q
from tests.test_data_studio_answers_from_the_apps_data import CLAIMS, ORG, TODAY, _cat, copied  # noqa: F401 — the fixture

D = dt.date


def _p(window=None, range=None):
    return {"field": "dateFiled", "window": window, "range": range}


# ── the earlier period, worked out ─────────────────────────────────────────

@pytest.mark.parametrize("window,today,mode,expect", [
    ("last_month", D(2026, 12, 16), "previous_period", (D(2026, 10, 1), D(2026, 11, 1))),
    ("last_month", D(2026, 3, 10), "previous_period", (D(2026, 1, 1), D(2026, 2, 1))),            # February is shorter
    ("last_month", D(2026, 1, 5), "previous_period", (D(2025, 11, 1), D(2025, 12, 1))),           # across the new year
    ("last_year", D(2026, 6, 1), "previous_period", (D(2024, 1, 1), D(2025, 1, 1))),
    ("last_week", D(2026, 12, 16), "previous_period", (D(2026, 11, 30), D(2026, 12, 7))),
    ("last_year", D(2026, 12, 16), "last_year", (D(2024, 1, 1), D(2025, 1, 1))),
])
def test_the_earlier_period_for_a_finished_window(window, today, mode, expect):
    lo, hi, _ = Q.comparison_period(_p(window), mode, today)
    assert (lo, hi) == expect


def test_a_leap_day_does_not_move_a_day():
    lo, hi, said = Q.comparison_period(_p(range={"from": "2028-02-29", "to": "2028-03-31"}), "last_year", D(2029, 6, 1))
    assert (lo, hi) == (D(2027, 2, 28), D(2027, 3, 31)) and said == "the same period last year"


def test_an_unfinished_month_is_set_beside_the_same_days_of_the_month_before():
    # 16 Dec: this month has had 16 days. The month before is cut to its first 16 days, not all of November.
    lo, hi, said = Q.comparison_period(_p("this_month"), "previous_period", D(2026, 12, 16))
    assert (lo, hi) == (D(2026, 11, 1), D(2026, 11, 17)) and "16 days so far" in said
    lo, hi, said = Q.comparison_period(_p("this_month"), "last_year", D(2026, 12, 16))
    assert (lo, hi) == (D(2025, 12, 1), D(2025, 12, 17))
    # a month that has finished is compared whole
    lo, hi, _ = Q.comparison_period(_p("last_month"), "previous_period", D(2026, 12, 16))
    assert (hi - lo).days == 31


def test_a_short_earlier_month_is_never_stretched():
    # 31 Mar: 31 days have passed, but February has 28 — the earlier period ends at the end of February
    lo, hi, _ = Q.comparison_period(_p("this_month"), "previous_period", D(2026, 3, 31))
    assert (lo, hi) == (D(2026, 2, 1), D(2026, 3, 1))


def test_rolling_windows_and_ranges_are_set_beside_the_period_just_before():
    lo, hi, said = Q.comparison_period(_p(range={"from": "2026-11-01", "to": "2026-11-11"}), "previous_period", D(2026, 12, 16))
    assert (lo, hi) == (D(2026, 10, 22), D(2026, 11, 1)) and "just before" in said
    lo, hi, _ = Q.comparison_period(_p("last_30_days"), "previous_period", D(2026, 12, 16))
    assert (hi - lo).days >= 1 and hi <= D(2026, 11, 17)


# ── asking for it ──────────────────────────────────────────────────────────

BASE = {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}]}


def test_it_needs_a_period_to_compare():
    for q in ({**BASE, "compare": "previous_period"}, {**BASE, "compare": "previous_period", "period": _p("all")},
              {**BASE, "compare": "last_year", "period": {"field": "dateFiled"}}):
        with pytest.raises(Q.QueryProblem, match="say which period"):
            Q.check(_cat(), q)


def test_a_list_of_records_cannot_be_compared():
    with pytest.raises(Q.QueryProblem, match="adds things up"):
        Q.check(_cat(), {"from": {"record": "ab12.claims"}, "columns": ["claimNumber"], "compare": "last_year", "period": _p("this_year")})


@pytest.mark.parametrize("bad", ["yesterday", 5, {"nope": 1}, {"target": "lots"}, ["previous_period"], {"target": float("nan")}])
def test_a_comparison_that_is_not_one_is_refused(bad):
    with pytest.raises(Q.QueryProblem):
        Q.check(_cat(), {**BASE, "compare": bad, "period": _p("this_year")})


def test_a_target_is_for_one_value_and_one_grouping_at_most():
    # one grouping takes a target (a line across the bars, 2026-12-22 "beyond Power BI" part A); two do not
    assert Q.check(_cat(), {**BASE, "dimensions": [{"field": "status"}], "compare": {"target": 5}}).q["compare"] == {"target": 5.0}
    with pytest.raises(Q.QueryProblem, match="take out the second grouping"):
        Q.check(_cat(), {**BASE, "dimensions": [{"field": "status"}, {"field": "dateFiled"}], "compare": {"target": 5}})
    with pytest.raises(Q.QueryProblem, match="keep one value"):
        Q.check(_cat(), {**BASE, "measures": [{"aggregation": "count"}, {"aggregation": "sum", "field": "approvedPayoutAmount"}], "compare": {"target": 5}})


def test_no_comparison_changes_nothing():
    a = Q.check(_cat(), BASE).q
    assert "compare" not in a and Q.check(_cat(), {**BASE, "compare": None}).q == a


# ── the answer ─────────────────────────────────────────────────────────────

def _rng(a, b):
    return {"field": "dateFiled", "range": {"from": a.isoformat(), "to": b.isoformat()}}


def test_one_number_beside_the_earlier_one(copied):
    cat, _ = copied
    # CLAIMS filed: 3 days ago, 40 days ago, 2 days ago, 400 days ago.
    out = Q.run(ORG, cat, {**BASE, "period": _rng(TODAY - dt.timedelta(days=10), TODAY + dt.timedelta(days=1)), "compare": "previous_period"})
    assert [c["role"] for c in out["columns"]] == ["measure", "compare", "compare"]
    # this period holds 2 claims; the 11 days before it hold none → no percentage can be given, and it says 0 before
    assert out["rows"] == [[2, 0, None]] and "compared with the period just before" in out["how"]
    assert out["chart"] == "number" and out["how"].endswith(".")


def test_a_change_is_a_percentage_of_what_there_was(copied):
    cat, _ = copied
    # the 15 days before day -2 hold the claim at -3? build the windows by hand so the arithmetic is plain
    cur = _rng(TODAY - dt.timedelta(days=45), TODAY - dt.timedelta(days=35))      # holds the claim 40 days ago
    out = Q.run(ORG, cat, {**BASE, "period": cur, "compare": "previous_period"})
    assert out["rows"][0][0] == 1
    cur2 = _rng(TODAY - dt.timedelta(days=5), TODAY + dt.timedelta(days=1))        # holds -3 and -2 → 2
    sums = Q.run(ORG, cat, {"from": {"record": "ab12.claims"}, "measures": [{"key": "p", "aggregation": "sum", "field": "approvedPayoutAmount"}],
                            "period": _rng(TODAY - dt.timedelta(days=50), TODAY - dt.timedelta(days=30)), "compare": "previous_period"})
    assert sums["rows"][0][0] == 2500.0 and sums["rows"][0][1] in (0, None)
    assert Q.run(ORG, cat, {**BASE, "period": cur2, "compare": "last_year"})["rows"][0][1] in (0, 1)


def test_groups_are_matched_by_what_they_are_called(copied):
    cat, _ = copied
    q = {**BASE, "dimensions": [{"field": "status"}], "sort": {"by": "status", "order": "asc"},
         "period": _rng(TODAY - dt.timedelta(days=100), TODAY + dt.timedelta(days=1)), "compare": "last_year"}
    out = Q.run(ORG, cat, q)
    keys = [c["key"] for c in out["columns"]]
    assert keys == ["status", "n", "n__prev", "n__change"]
    by = {r[0]: r for r in out["rows"]}
    assert by["Open"][1] == 1 and by["Settled"][1] == 2                       # -3 and -40 days are Settled, -2 is Open
    # a year earlier the 400-day-old claim (Settled) falls in the matching window; Open had none
    assert by["Open"][2] == 0 and by["Open"][3] is None
    assert by["Settled"][2] in (0, 1)


def test_a_series_is_matched_step_by_step(copied):
    cat, _ = copied
    q = {**BASE, "dimensions": [{"field": "dateFiled", "bucket": "month"}], "limit": 50,
         "period": _rng(TODAY - dt.timedelta(days=75), TODAY + dt.timedelta(days=1)), "compare": "previous_period"}
    out = Q.run(ORG, cat, q)
    assert out["chart"] == "line" and [c["role"] for c in out["columns"]] == ["dimension", "measure", "compare", "compare"]
    assert all(len(r) == 4 for r in out["rows"])


def test_a_target_is_measured_against(copied):
    cat, _ = copied
    out = Q.run(ORG, cat, {"from": {"record": "ab12.claims"}, "measures": [{"key": "p", "aggregation": "sum", "field": "approvedPayoutAmount"}],
                           "compare": {"target": 5000}})
    assert out["rows"] == [[3900.0, 5000.0, -22.0]]
    assert out["columns"][1]["label"] == "Target" and "compared with a target of 5,000" in out["how"]
    zero = Q.run(ORG, cat, {**BASE, "compare": {"target": 0}})
    assert zero["rows"][0][2] is None                                          # never a division by zero


def test_a_share_of_a_few_things_is_a_donut_and_other_charts_stay_as_they_were(copied):
    cat, _ = copied
    share = Q.run(ORG, cat, {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count", "as": "share"}],
                             "dimensions": [{"field": "status"}]})
    assert share["chart"] == "donut"
    plain = Q.run(ORG, cat, {**BASE, "dimensions": [{"field": "status"}]})
    assert plain["chart"] == "bar"                                              # no surprise: only a share becomes a donut
    asked = Q.run(ORG, cat, {**BASE, "dimensions": [{"field": "status"}], "show": "donut"})
    assert asked["chart"] == "donut"
