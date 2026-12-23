"""OData `$filter` and `$orderby` (plan 2026-12-23 part E): what Excel and Power Query fold into a request is
answered, over rows the reader may already see, and never written into SQL. What Studio cannot answer is refused in
words, since ignoring it would hand back rows the tool believes were filtered."""
from __future__ import annotations

import pytest

from services.data_studio import keys as K

ROWS = [{"Region": "North", "Amount": 10.0, "Day": "2026-01-05", "At": "2026-01-05T10:00:00Z", "Open": True, "Note": None},
        {"Region": "South", "Amount": 40.0, "Day": "2026-02-14", "At": "2026-02-14T09:00:00Z", "Open": False, "Note": "it's late"},
        {"Region": "North", "Amount": 5.0, "Day": "2026-03-01", "At": "2026-03-01T08:00:00Z", "Open": True, "Note": "ok"}]
NAMES = set(ROWS[0])


def _keep(text):
    tree = K.parse_filter(text, NAMES)
    return [r["Amount"] for r in ROWS if K.matches(tree, r)]


@pytest.mark.parametrize("text,amounts", [
    ("Region eq 'North'", [10.0, 5.0]),
    ("Region ne 'North'", [40.0]),
    ("Amount gt 5 and Amount le 40", [10.0, 40.0]),
    ("Amount lt 6 or Region eq 'South'", [40.0, 5.0]),
    ("not (Region eq 'North')", [40.0]),
    ("(Region eq 'North' or Region eq 'South') and Open eq true", [10.0, 5.0]),
    ("Day ge 2026-02-01", [40.0, 5.0]),
    ("At lt 2026-02-01T00:00:00Z", [10.0]),
    ("At eq 2026-02-14", [40.0]),
    ("contains(Region,'ort')", [10.0, 5.0]),
    ("startswith(Region,'So') or endswith(Note,'ok')", [40.0, 5.0]),
    ("Note eq null", [10.0]),
    ("Note ne null", [40.0, 5.0]),
    ("Note eq 'it''s late'", [40.0]),
    ("Amount ge -1.5e1", [10.0, 40.0, 5.0]),
])
def test_what_excel_folds_is_answered(text, amounts):
    assert _keep(text) == amounts


@pytest.mark.parametrize("text,said", [
    ("tolower(Region) eq 'north'", "does not answer “tolower”"),
    ("Region has 'x'", "does not answer “has”"),
    ("Secret eq 1", "no Secret"),
    ("Region eq", "ends too soon"),
    ("Region eq 'x' Amount", "cannot read"),
    ("Region eq 'x'; drop table", "cannot read"),
    ("x" * 3000, "too long"),
])
def test_what_is_not_answered_is_said(text, said):
    with pytest.raises(K.ODataProblem, match=said):
        K.parse_filter(text, NAMES)


def test_orderby_sorts_by_each_key_in_turn_with_empty_values_last():
    got = K.ordered(ROWS, K.parse_orderby("Region asc, Amount desc", NAMES))
    assert [r["Amount"] for r in got] == [10.0, 5.0, 40.0]
    by_note = K.ordered(ROWS, K.parse_orderby("Note desc", NAMES))
    assert [r["Note"] for r in by_note] == ["ok", "it's late", None]
    with pytest.raises(K.ODataProblem):
        K.parse_orderby("Amount sideways", NAMES)
    with pytest.raises(K.ODataProblem):
        K.parse_orderby("Secret", NAMES)


def test_filter_and_orderby_are_answered_and_the_rest_still_refused():
    assert K.refused_options({"$filter": "x", "$orderby": "y", "$top": "1"}) == []
    assert K.refused_options({"$expand": "x", "$apply": "y"}) == ["$apply", "$expand"]
