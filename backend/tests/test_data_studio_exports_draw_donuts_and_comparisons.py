"""Exports meet the new shapes (2026-12-16): a donut and a compared number must come out as a file, not an error.

Excel and PowerPoint draw a donut natively; a still page (PDF/PNG) draws its parts as bars; a number that was
compared says how it moved, in words, under the number.
"""
from __future__ import annotations

import io

from services.data_studio import export as X

SHARE = {"id": "t1", "kind": "report", "title": "Claims by status", "w": 2, "h": 1, "chart": "donut", "how": "I counted.",
         "columns": [{"key": "status", "label": "Status", "kind": "choice", "role": "dimension"},
                     {"key": "n", "label": "Share of claims", "kind": "percent", "role": "measure"}],
         "rows": [["Open", 40.0], ["Settled", 50.0], ["Rejected", 10.0]]}
NUMBER = {"id": "t2", "kind": "report", "title": "Claims last month", "w": 1, "h": 1, "chart": "number", "how": "I counted.",
          "columns": [{"key": "n", "label": "Number of claim records", "kind": "number", "role": "measure"},
                      {"key": "n__prev", "label": "Number of claim records (the month before)", "kind": "number", "role": "compare"},
                      {"key": "n__change", "label": "Number of claim records: change", "kind": "percent", "role": "compare"}],
         "rows": [[141, 143, -1.4]]}
RESULT = {"tiles": [SHARE, NUMBER], "filters": [], "period": None, "fresh": "Preview data", "notes": [], "rows_mode": "own"}


def _make(fmt, result=RESULT):
    return X.make(fmt, "Board", result, who="tester", fresh="Preview data", filters_text="")


def test_excel_draws_a_donut_and_keeps_the_compared_columns():
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(_make("xlsx")))
    assert wb.sheetnames[0] == "How these were made"
    first = wb["Claims by status"]
    assert [c.value for c in first[1]][:2] == ["Status", "Share of claims"]
    assert any(type(c).__name__ == "DoughnutChart" for c in first._charts)
    second = wb["Claims last month"]
    assert [c.value for c in second[1]] == ["Number of claim records", "Number of claim records (the month before)",
                                            "Number of claim records: change"]


def test_powerpoint_draws_a_doughnut():
    from pptx import Presentation
    deck = Presentation(io.BytesIO(_make("pptx")))
    kinds = [sh.chart.chart_type for s in deck.slides for sh in s.shapes if getattr(sh, "has_chart", False) and sh.has_chart]
    assert any("DOUGHNUT" in str(k) for k in kinds)


def test_a_still_page_draws_the_parts_as_bars_and_says_how_a_number_moved():
    html = X.board_html("Board", RESULT, filters_text="", foot="f")
    assert "Open" in html and "Settled" in html                              # the donut's parts are there, not a blank
    assert "-1.4%" in html and "the month before" in html and "143" in html  # the number says how it moved


def test_a_number_with_nothing_before_it_says_so():
    t = {**NUMBER, "rows": [[5, 0, None]]}
    html = X.board_html("Board", {**RESULT, "tiles": [t]}, filters_text="", foot="f")
    assert "no earlier figure to compare with" in html


def test_csv_keeps_the_compared_columns():
    out = _make("csv", {**RESULT, "tiles": [NUMBER]}).decode("utf-8-sig")
    assert out.splitlines()[0].count(",") == 2 and "-1.4" in out
