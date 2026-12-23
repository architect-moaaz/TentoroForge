"""Feed steps that reshape rows (plan 2026-12-23 part D): replace values, turn columns into rows, group and add up,
add the rows of another dataset, fill down, sort. Each runs on DuckDB over the rows in hand and says plainly what is
missing when it cannot."""
from __future__ import annotations

import json
import uuid

import pyarrow as pa
import pytest

from services.data_studio import catalogue as C
from services.data_studio import feeds as F
from services.data_studio import store, sync

ORG = uuid.UUID("00000000-0000-0000-0000-0000000000ee")

BUDGET = pa.table({
    "Region": ["North", None, "", "South", None],
    "Item": ["Tea", "Cake", "Coffee", "Tea", "Cake"],
    "Jan": [10, 1, 2, 30, 3],
    "Feb": [11, 2, 3, 31, 4],
    "Country": ["UK", "N/A", "United Kingdom", "Untd Kingdom", "n/a"],
})


def _run(steps, arrow=BUDGET, cat=None):
    return F.apply_steps(ORG, cat or C.Catalogue(apps=[], links=[]), arrow, steps)


def test_replace_a_whole_value_in_any_case_or_text_wherever_it_appears():
    out, _ = _run([{"kind": "replace", "column": "Country", "find": "n/a", "with": ""}])
    assert out.column("Country").to_pylist() == ["UK", "", "United Kingdom", "Untd Kingdom", ""]
    out, _ = _run([{"kind": "replace", "column": "Country", "find": "Untd", "with": "United", "whole": False}])
    assert out.column("Country").to_pylist()[3] == "United Kingdom"


def test_months_across_become_rows():
    out, prev = _run([{"kind": "unpivot", "columns": ["Jan", "Feb"], "name": "Month", "value": "Units"}])
    assert out.num_rows == 10 and prev[0]["rows_before"] == 5
    rows = {(r["Item"], r["Month"]): r["Units"] for r in out.to_pylist() if r["Region"] == "North"}
    assert rows == {("Tea", "Jan"): 10.0, ("Tea", "Feb"): 11.0}
    assert "Jan" not in out.column_names


def test_fill_down_takes_the_value_above_into_empty_cells_in_order():
    out, _ = _run([{"kind": "fill_down", "columns": ["Region"]}])
    assert out.column("Region").to_pylist() == ["North", "North", "North", "South", "South"]
    assert "__row" not in out.column_names and out.column("Item").to_pylist() == BUDGET.column("Item").to_pylist()


def test_group_and_add_up():
    out, _ = _run([{"kind": "fill_down", "columns": ["Region"]},
                   {"kind": "group", "by": ["Region"], "add": [{"column": "Jan", "how": "sum", "into": "Jan units"},
                                                              {"how": "count", "into": "Lines"}]},
                   {"kind": "sort", "by": [{"column": "Region", "order": "asc"}]}])
    assert out.to_pylist() == [{"Region": "North", "Jan units": 13.0, "Lines": 3}, {"Region": "South", "Jan units": 33.0, "Lines": 2}]


def test_sort_by_several_columns():
    out, _ = _run([{"kind": "sort", "by": [{"column": "Item", "order": "asc"}, {"column": "Jan", "order": "desc"}]}])
    assert list(zip(out.column("Item").to_pylist(), out.column("Jan").to_pylist())) == [
        ("Cake", 3), ("Cake", 1), ("Coffee", 2), ("Tea", 30), ("Tea", 10)]


def test_the_rows_of_another_dataset_are_added_by_column_name(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    doc = {"data": {"entities": [{"id": "X", "name": "Extra", "table": "extras", "labelField": "item", "fields": [
        {"name": "id", "type": "uuid"}, {"name": "item", "type": "string"}, {"name": "jan", "type": "number"}]}]}}
    cat = C.build([("ex01", "Extras", "/x", doc)])

    def reader(url):
        class Con:
            def close(self): pass
            def rollback(self): pass
        cols = ["id", "item", "jan"]
        return Con(), (lambda t: cols), (lambda t, want: iter([tuple({"id": "e1", "item": "Scone", "jan": 7}[c] for c in want)]))

    sync.copy_all(ORG, cat, {"ex01": ("x", "preview")}, reader=reader)
    base = pa.table({"item": ["Tea"], "jan": [1.0], "note": ["kept"]})
    out, _ = _run([{"kind": "append", "dataset": "ex01.extras"}], arrow=base, cat=cat)
    rows = out.to_pylist()
    assert len(rows) == 2 and rows[1]["item"] == "Scone" and rows[1]["note"] is None and rows[1]["id"] == "e1"
    with pytest.raises(F.FeedProblem, match="not there"):
        _run([{"kind": "append", "dataset": "ex01.nope"}], arrow=base, cat=cat)


@pytest.mark.parametrize("step,said", [
    ({"kind": "unpivot", "columns": []}, "Pick the columns"),
    ({"kind": "unpivot", "columns": ["Mar"]}, "no column “Mar”"),
    ({"kind": "group", "by": ["Region"], "add": [{"column": "Jan", "how": "median"}]}, "not a way to add up"),
    ({"kind": "fill_down"}, "Pick the column"),
    ({"kind": "sort", "by": []}, "which column"),
    ({"kind": "replace", "column": "Country", "find": "", "whole": False}, "what to replace"),
])
def test_what_a_step_needs_is_said(step, said):
    with pytest.raises(F.FeedProblem, match=said):
        _run([step])


def test_a_step_in_words_may_name_only_a_dataset_it_was_given():
    def model(reply):
        return lambda **kw: json.dumps(reply)
    sets = [{"key": "ex01.extras", "name": "Extra (Extras)"}]
    got = F.step_from_words("add the extras", ["item"], model({"kind": "append", "dataset": "ex01.extras"}), sets)
    assert got == {"step": {"kind": "append", "dataset": "ex01.extras"}}
    got = F.step_from_words("add the extras", ["item"], model({"kind": "append", "dataset": "zz.secret"}), sets)
    assert "ask" in got
    got = F.step_from_words("months to rows", ["Jan", "Feb"], model({"kind": "unpivot", "columns": ["Jan", "Feb"]}))
    assert got["step"]["kind"] == "unpivot"
