"""Data Studio keeps each day's copy and reads the records as they were (plan 2026-12-27, part 3).

What matters: every refresh keeps that day's copy, and a day when nothing changed keeps no new file; days are kept
every day for 90 days, then monthly; a report, its comparison, Explore, "what changed" and one record's story read
the right day — only the person's rows, never a sensitive field — and asking before the first kept day says which
day that is.
"""
from __future__ import annotations

import datetime as dt

import pyarrow as pa
import pytest

from services.data_studio import app_charts as AC
from services.data_studio import history as H
from services.data_studio import query as Q
from services.data_studio import slices, store
from services.data_studio.sync import digest_of
from tests.test_data_studio_quality_and_bulk_changes import ORG, _cat

TODAY = dt.date.today()
D3, D2, D1 = (TODAY - dt.timedelta(days=n) for n in (3, 2, 1))


def _rows(tiers: dict[str, str], extra: dict[str, dict] | None = None) -> pa.Table:
    rows = [{"id": i, "name": f"Customer {i}", "email": f"{i}@example.com", "tier": t, "spend": 100.0,
             "joined": dt.date(2025, 1, 1)} for i, t in tiers.items()]
    for r in rows:
        r.update((extra or {}).get(r["id"], {}))
    return pa.Table.from_pylist(rows)


def _keep(arrow: pa.Table, day: dt.date) -> str:
    store.write_table(ORG, "cd34", "customers", arrow)
    return store.keep_history(ORG, "cd34", "customers", arrow, digest_of(arrow), today=day)


def _with_region(arrow: pa.Table) -> pa.Table:
    return arrow.append_column("regionId", pa.array(["r1"] * arrow.num_rows))


@pytest.fixture
def days(tmp_path, monkeypatch):
    """Three days: on D3 a, b, c (Gold, Silver, Silver); D2 the same; on D1 b is Gold and d joined; now c has gone."""
    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    cat = _cat()
    first = _rows({"a": "Gold", "b": "Silver", "c": "Silver"})
    assert _keep(first, D3) == D3.isoformat()
    assert _keep(first, D2) == D3.isoformat()                     # nothing changed: no new file
    assert _keep(_rows({"a": "Gold", "b": "Gold", "c": "Silver", "d": "Bronze"}), D1) == D1.isoformat()
    store.write_table(ORG, "cd34", "customers", _rows({"a": "Gold", "b": "Gold", "d": "Bronze"},
                                                      {"a": {"spend": 250.0}}))
    store.write_table(ORG, "cd34", "regions", pa.Table.from_pylist([{"id": "r1", "title": "North"}]))
    return cat


def test_a_day_when_nothing_changed_keeps_no_new_file(days):
    files = sorted(p.stem for p in (store.org_dir(ORG) / "_history" / "cd34" / "customers").glob("*.parquet"))
    assert files == [D3.isoformat(), D1.isoformat()]
    assert store.history_days(ORG, "cd34", "customers") == [D3.isoformat(), D2.isoformat(), D1.isoformat()]
    assert store.history_day(ORG, "cd34", "customers", D2.isoformat()) == (D2.isoformat(), D3.isoformat())
    assert store.history_day(ORG, "cd34", "customers", "2001-01-01") == (None, D3.isoformat())


def test_every_day_for_ninety_days_then_the_first_of_each_month_for_two_years():
    t = dt.date(2026, 12, 27)
    days = {(t - dt.timedelta(days=n)).isoformat(): (t - dt.timedelta(days=n)).isoformat() for n in range(0, 1000)}
    kept = store.kept_days(days, t)
    assert all((t - dt.timedelta(days=n)).isoformat() in kept for n in range(0, 91))
    older = sorted(d for d in kept if d < (t - dt.timedelta(days=90)).isoformat())
    assert all(d.endswith("-01") for d in older) and older[0] == "2024-12-01" and len(older) == len(set(d[:7] for d in older))


def test_a_report_reads_the_day_it_is_as_at_and_says_so(days):
    by_tier = {"from": {"record": "cd34.customers"}, "measures": [{"key": "n", "aggregation": "count"}],
               "dimensions": [{"field": "tier"}]}
    now = {r[0]: r[1] for r in Q.run(ORG, days, by_tier)["rows"]}
    then = Q.run(ORG, days, {**by_tier, "as_at": D2.isoformat()})
    assert now == {"Gold": 2, "Bronze": 1}
    assert {r[0]: r[1] for r in then["rows"]} == {"Gold": 1, "Silver": 2}
    assert f"as the records were at the end of {D2:%d %b %Y}" in then["how"]


def test_a_report_set_beside_how_it_was_on_a_day(days):
    q = {"from": {"record": "cd34.customers"}, "measures": [{"key": "n", "aggregation": "count"}],
         "where": [{"field": "tier", "op": "is", "value": "Gold"}], "compare": {"as_at": D3.isoformat()}}
    got = Q.run(ORG, days, q)
    keys = [c["key"] for c in got["columns"]]
    assert keys == ["n", "n__prev", "n__change"] and got["rows"] == [[2, 1, 100.0]]
    assert f"compared with as it was on {D3:%d %b %Y}" in got["how"]
    assert "kpi" in got["fits"]


def test_before_the_first_kept_day_or_with_nothing_kept_it_says_which_day(days, monkeypatch):
    with pytest.raises(Q.QueryProblem, match=f"since {D3:%d %b %Y}"):
        Q.run(ORG, days, {"from": {"record": "cd34.customers"}, "measures": [{"key": "n", "aggregation": "count"}],
                          "as_at": "2020-01-01"})
    with pytest.raises(Q.QueryProblem, match="not kept any earlier days of Region"):
        Q.run(ORG, days, {"from": {"record": "cd34.regions"}, "measures": [{"key": "n", "aggregation": "count"}],
                          "as_at": D1.isoformat()})
    assert "as_at" not in Q.check(days, {"from": {"record": "cd34.customers"}, "as_at": TODAY.isoformat()}).q  # today is now
    with pytest.raises(Q.QueryProblem, match="needs a day"):
        Q.check(days, {"from": {"record": "cd34.customers"}, "as_at": "last tuesday"})


def test_an_app_chart_does_not_read_a_past_day():
    with pytest.raises(AC.NotForAnApp, match="past day"):
        AC.to_spec(_cat(), {"data": {}}, {"from": {"record": "cd34.customers"}, "measures": [{"key": "n", "aggregation": "count"}],
                                          "as_at": (TODAY - dt.timedelta(days=1)).isoformat()}, label="x")


def test_explore_shows_a_past_days_rows_and_only_the_persons(days):
    from services.data_studio import explore as E
    got = E.rows(ORG, days, "cd34.customers", as_at=D2.isoformat())     # regions were never kept: names as now
    assert sorted(got["ids"]) == ["a", "b", "c"] and got["as_at"] == D2.isoformat()
    mine = slices.Slice(ids={"cd34.customers": frozenset({"c"})})
    assert E.rows(ORG, days, "cd34.customers", as_at=D2.isoformat(), allowed=mine)["ids"] == ["c"]


def test_what_changed_between_a_day_and_now(days):
    got = H.changes(ORG, days, "cd34.customers", since=D2.isoformat())
    assert (got["added"], got["removed"], got["changed"]) == (1, 1, 2)
    assert {f["field"]: f["count"] for f in got["fields"]} == {"tier": 1, "spend": 1}
    by_id = {x["id"]: x["fields"] for x in got["sample"]}
    assert by_id["b"] == [{"field": "tier", "label": "Tier", "before": "Silver", "after": "Gold"}]
    assert by_id["a"] == [{"field": "spend", "label": "Spend", "before": 100.0, "after": 250.0}]
    assert got["added_sample"] == [{"id": "d", "name": "Customer d"}] and got["removed_sample"] == [{"id": "c", "name": "Customer c"}]
    assert got["words"] == f"Since {D2:%d %b %Y}: 1 added, 1 removed, 2 changed customer records."     # a tie names no field
    between = H.changes(ORG, days, "cd34.customers", since=D3.isoformat(), until=D2.isoformat())
    assert between["words"] == f"From {D3:%d %b %Y} to {D2:%d %b %Y}, nothing changed in customer records."


def test_what_changed_is_only_over_the_persons_rows(days):
    mine = slices.Slice(ids={"cd34.customers": frozenset({"b"})})
    got = H.changes(ORG, days, "cd34.customers", since=D2.isoformat(), allowed=mine)
    assert (got["added"], got["removed"], got["changed"]) == (0, 0, 1) and got["sample"][0]["id"] == "b"


def test_one_records_story(days):
    got = H.story(ORG, days, "cd34.customers", "b")
    assert [s["day"] for s in got["steps"]] == [D3.isoformat(), D1.isoformat()]
    assert got["steps"][0]["first"] is True
    assert got["steps"][1]["fields"] == [{"field": "tier", "label": "Tier", "before": "Silver", "after": "Gold"}]
    gone = H.story(ORG, days, "cd34.customers", "c")
    assert gone["steps"][-1] == {"day": "now", "removed": True, "fields": []}
    new = H.story(ORG, days, "cd34.customers", "d")
    assert new["steps"][0]["day"] == D1.isoformat() and new["steps"][0]["added"] is True
    with pytest.raises(H.HistoryProblem, match="not one you can see"):
        H.story(ORG, days, "cd34.customers", "b", allowed=slices.Slice(ids={"cd34.customers": frozenset({"a"})}))


def test_a_refresh_keeps_the_days_copy(tmp_path, monkeypatch):
    from services.data_studio import sync
    from tests.test_data_studio_answers_from_the_apps_data import _cat as claims_cat, _reader
    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    sync.copy_all(ORG, claims_cat(), {"ab12": ("postgres://stand-in", "preview")}, reader=_reader)
    assert store.history_days(ORG, "ab12", "claims") == [dt.datetime.now(dt.timezone.utc).date().isoformat()]
    kept = store.history_ref(ORG, "ab12", "claims", store.history_days(ORG, "ab12", "claims")[0])
    import pyarrow.parquet as pq
    assert "claimant_bank_account" not in pq.read_table(kept).column_names and "claimantBankAccount" not in pq.read_table(kept).column_names


def test_a_linked_record_kept_only_since_later_shows_its_names_as_now(days):
    from services.data_studio import explore as E
    _keep(_with_region(_rows({"a": "Gold"})), D1)                  # customers kept with a region; regions never kept
    got = E.rows(ORG, days, "cd34.customers", as_at=D1.isoformat())
    at = [c["key"] for c in got["columns"]].index("regionId")
    assert got["rows"][0][at] == "North"
    with pytest.raises(Q.QueryProblem, match="not kept any earlier days of Region"):
        E.rows(ORG, days, "cd34.regions", as_at=D1.isoformat())    # the record read itself must have the day


def test_a_link_in_a_records_story_is_said_by_name(days):
    _keep(_with_region(_rows({"a": "Gold"})), D1)
    got = H.story(ORG, days, "cd34.customers", "a")
    region = next(f for s in got["steps"] for f in s["fields"] if f["field"] == "regionId")
    assert region["after"] == "North"
