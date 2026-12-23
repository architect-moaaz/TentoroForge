"""A custom chart (plan 2026-12-23 part I): an ECharts option written as JSON, bound to the answer's columns by key
or label. Nothing is fetched from another host and the author's own data is never drawn: the chart shows the
answer's rows, as the reader may see them."""
from __future__ import annotations

import uuid

import pytest

from services.data_studio import catalogue as C
from services.data_studio import export as X
from services.data_studio import query as Q
from services.data_studio import sync
from services.data_studio import visuals as V

ORG = uuid.UUID("00000000-0000-0000-0000-0000000000fe")
DOC = {"data": {"entities": [{"id": "S", "name": "Sale", "table": "sales", "labelField": "ref", "fields": [
    {"name": "id", "type": "uuid"}, {"name": "ref", "type": "string"},
    {"name": "region", "type": "enum", "enumValues": ["North", "South"]}, {"name": "amount", "type": "money"}]}]}}
ROWS = [("a", "R-1", "North", 10.0), ("b", "R-2", "North", 5.0), ("c", "R-3", "South", 7.0)]


@pytest.fixture
def cat(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    c = C.build([("pg01", "Sales", "/x", DOC)])

    def reader(url):
        cols = ["id", "ref", "region", "amount"]

        class Con:
            def close(self): pass
            def rollback(self): pass
        return Con(), (lambda t: cols), (lambda t, want: (tuple(r[cols.index(x)] for x in want) for r in ROWS))
    sync.copy_all(ORG, c, {"pg01": ("x", "preview")}, reader=reader)
    return c


OPTION = {"title": {"text": "By region"}, "xAxis": {"type": "category"}, "yAxis": {},
          "series": [{"type": "bar", "encode": {"x": "Region", "y": "Total amount"}, "data": [[1, 2]],
                      "itemStyle": {"borderRadius": 6}}],
          "tooltip": {"renderMode": "html", "formatter": "{b}: {c}"}}
Q_ = {"from": {"record": "pg01.sales"}, "dimensions": [{"field": "region"}],
      "measures": [{"key": "a", "aggregation": "sum", "field": "amount"}], "show": "custom", "visual": OPTION}


def test_it_draws_the_answer_bound_by_column_names(cat):
    out = Q.run(ORG, cat, Q_)
    assert out["chart"] == "custom" and out["fits"][0] == "custom"
    s = out["visual"]["series"][0]
    assert s["encode"] == {"x": "region", "y": "a"}, "labels become the dataset's keys"
    assert "data" not in s, "the author's own rows are never drawn"
    assert "renderMode" not in out["visual"]["tooltip"], "tooltips are drawn as text"
    assert sorted(r[0] for r in out["rows"]) == ["North", "South"]


def test_a_name_that_is_no_column_is_said(cat):
    bad = {**Q_, "visual": {**OPTION, "series": [{"type": "bar", "encode": {"x": "Region", "y": "Profit"}}]}}
    with pytest.raises(Q.QueryProblem, match="no column for"):
        Q.run(ORG, cat, bad)


@pytest.mark.parametrize("option, says", [
    ({"series": [{"type": "bar", "symbol": "image://https://evil.example/p.png?x=1"}]}, "link or a picture"),
    ({"series": [{"type": "line"}], "backgroundColor": {"image": "https://evil.example/a.png"}}, "link or a picture"),
    ({"series": [{"type": "bar"}], "title": {"text": "x", "link": "https://evil.example"}}, None),
    ({"graphic": [{"type": "image"}], "series": [{"type": "bar"}]}, "can't use graphic"),
    ({"series": [{"type": "custom", "renderItem": "x"}]}, "needs a type"),
    ({"series": []}, "at least one series"),
    ("{not json", "not JSON"),
    ({"series": [{"type": "bar", "name": "x" * 30_000}]}, "stop at"),
])
def test_what_could_reach_past_the_chart_is_refused_or_dropped(option, says):
    if says is None:
        assert "link" not in V.clean(option)["title"]
        return
    with pytest.raises(V.VisualProblem, match=says):
        V.clean(option)


def test_an_svg_path_symbol_is_drawn_not_fetched():
    assert V.clean({"series": [{"type": "pictorialBar", "symbol": "path://M0,0 L1,1"}]})["series"][0]["symbol"].startswith("path://")


def test_a_custom_chart_needs_its_settings(cat):
    with pytest.raises(Q.QueryProblem, match="ECharts option"):
        Q.check(cat, {**Q_, "visual": None})


def test_a_file_prints_it_as_a_table(cat):
    t = {"kind": "report", **Q.run(ORG, cat, Q_)}
    assert X.still(t)["chart"] == "table" and "custom chart" in X.still(t)["how"]


def test_a_list_can_be_drawn_custom(cat):
    out = Q.run(ORG, cat, {"from": {"record": "pg01.sales"}, "columns": ["ref", "amount"], "show": "custom",
                           "visual": {"xAxis": {"type": "category"}, "yAxis": {}, "series": [{"type": "line", "encode": {"x": "Ref", "y": "amount"}}]}})
    assert out["chart"] == "custom" and len(out["rows"]) == 3
