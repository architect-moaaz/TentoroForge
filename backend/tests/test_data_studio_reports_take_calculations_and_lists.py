"""Data Studio's report builder (2026-12-09): fields dragged into a report,
functions on its values, calculations a person writes, and lists of records.

A calculation is read by `formula` — named fields, quoted text, listed
functions — and becomes SQL built from those pieces only; it then stands
wherever a field does. A report with columns and no values lists records.
"""
from __future__ import annotations

import pytest

from services.data_studio import formula as FX
from services.data_studio import query as Q
from tests.test_data_studio_answers_from_the_apps_data import ORG, copied  # noqa: F401 — the fixture

CLAIMS = {"record": "ab12.claims"}


def _run(cat, **q):
    return Q.run(ORG, cat, {"from": CLAIMS, **q})


# ── the formula reader ─────────────────────────────────────────────────────

def _fields(name):
    return {"payout": FX.Out('"p"', "number"), "status": FX.Out('"s"', "text"),
            "filed": FX.Out('"f"', "date")}.get(name.lower())


@pytest.mark.parametrize("text, kind", [
    ("[Payout] * 1.2", "number"),
    ("ROUND([Payout] / 3, 2)", "number"),
    ('IF([Payout] > 1000, "Large", "Small")', "text"),
    ("YEAR([Filed])", "number"),
    ("DAYS_BETWEEN([Filed], TODAY())", "number"),
    ('CONCAT(UPPER([Status]), " – ", [Status])', "text"),
    ('AND([Status] = "Settled", [Payout] >= 500)', "flag"),
    ("=[Payout] - -1", "number"),
])
def test_a_formula_is_read_into_sql_and_a_kind(text, kind):
    out, used = FX.compile(text, _fields)
    assert out.kind == kind and used


@pytest.mark.parametrize("text, words", [
    ("[Payot] * 2", "did you mean [Payout]"),
    ("ROUDN([Payout], 2)", "did you mean ROUND"),
    ("Payout * 2", "Put field names in square brackets"),
    ("YEAR([Payout])", "YEAR needs a date"),
    ("IF([Payout], 1, 2)", "IF needs a yes/no test"),
    ("ROUND([Payout])  )", "don't know what to do with “)”"),
    ("[Payout]; DROP TABLE x", "can't read"),
    ("read_csv('/etc/passwd')", "no function read_csv"),
    ("[Filed] * 2", "Dates can't be added or multiplied"),
    ("ROUND([Payout], [Payout])", "plain whole number"),
])
def test_a_wrong_formula_is_said_in_words(text, words):
    with pytest.raises(FX.FormulaProblem) as e:
        FX.compile(text, _fields, known=["Payout", "Status", "Filed"])
    assert words in str(e.value)


def test_text_in_a_formula_cannot_break_out_of_its_quotes():
    out, _ = FX.compile("CONCAT([Status], \"' OR 1=1 --\")", _fields)
    assert "'' OR 1=1 --'" in out.sql                                   # the quote is doubled, so it stays text


# ── calculations in reports ────────────────────────────────────────────────

def test_a_calculation_is_added_up_grouped_by_and_filtered_on(copied):
    cat, _ = copied
    calcs = [{"key": "tax", "label": "Payout with tax", "expression": "[Approved payout amount] * 1.2"},
             {"key": "size", "label": "Size", "expression": 'IF([Payout with tax] > 1000, "Large", "Small")'}]
    out = _run(cat, calcs=calcs, measures=[{"key": "t", "aggregation": "sum", "field": "tax"}],
               dimensions=[{"field": "size"}], sort={"by": "size", "order": "asc"})
    assert out["rows"] == [["Large", 4200.0], ["Small", 480.0]]          # 1000+2500 → 1200+3000; 400 → 480; open claim has none
    assert out["columns"][0]["label"] == "Size" and out["columns"][1]["label"] == "Total payout with tax"
    assert "Payout with tax is [Approved payout amount] * 1.2" in out["how"]
    big = _run(cat, calcs=calcs, measures=[{"key": "n", "aggregation": "count"}],
               where=[{"field": "size", "op": "is", "value": "Large"}])
    assert big["rows"] == [[2]]


def test_a_calculation_that_cannot_be_read_names_itself(copied):
    cat, _ = copied
    with pytest.raises(Q.QueryProblem) as e:
        _run(cat, calcs=[{"label": "Odd", "expression": "[Claimant bank account] & 'x'"}])
    assert "“Odd”" in str(e.value) and "sensitive" in str(e.value)


def test_values_can_be_a_middle_value_or_a_share_of_the_whole(copied):
    cat, _ = copied
    out = _run(cat, measures=[{"key": "n", "aggregation": "count", "as": "share"},
                              {"key": "mid", "aggregation": "median", "field": "approvedPayoutAmount"}],
               dimensions=[{"field": "status"}], sort={"by": "status", "order": "asc"})
    assert out["rows"] == [["Open", 25.0, None], ["Settled", 75.0, 1000.0]]
    assert out["columns"][1]["kind"] == "percent" and out["columns"][1]["label"].endswith("(% of all)")
    assert out["chart"] == "table"                                       # two values read best as a table


def test_a_list_report_shows_the_chosen_columns_in_order(copied):
    cat, _ = copied
    out = _run(cat, columns=["claimNumber", "carrierId", "late"], sort={"by": "claimNumber", "order": "asc"},
               calcs=[{"key": "late", "label": "Days open", "expression": "DAYS_BETWEEN([Date filed], TODAY())"}])
    assert [c["label"] for c in out["columns"]] == ["Claim number", "Carrier", "Days open"]
    assert out["rows"][0][:2] == ["CL-1", "Maersk Line"] and out["rows"][0][2] == 3
    assert out["chart"] == "table" and out["how"].startswith("I listed Claim number, Carrier and Days open")
    with pytest.raises(Q.QueryProblem):
        _run(cat, columns=["claimantBankAccount"])                          # sensitive columns are never listed


def test_the_function_list_is_what_the_builder_shows():
    names = [f["name"] for f in FX.catalogue()["functions"]]
    assert {"ROUND", "IF", "YEAR", "DAYS_BETWEEN", "CONCAT"} <= set(names)
    assert all(f["usage"] and f["about"] and f["example"] for f in FX.catalogue()["functions"])


# ── a design that names a column its database never got (forge-v3, 2026-12-09) ──

def test_a_field_the_database_lacks_is_never_offered_nor_joined_to(tmp_path, monkeypatch):
    from services.data_studio import catalogue as C, org as O, store, sync
    from tests.test_data_studio_answers_from_the_apps_data import _doc, _reader

    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    doc = _doc()
    carrier = doc["data"]["entities"][1]
    carrier["fields"].append({"name": "fullName", "type": "string"})      # in the design, not in the database
    carrier["labelField"] = "fullName"
    build = lambda: C.build([("ab12", "Claimsdesk", "/x", doc)])           # noqa: E731
    sync.copy_all(ORG, build(), {"ab12": ("postgres://stand-in", "preview")}, reader=_reader)

    raw = build()                                                          # as it was: the join reads a missing column
    with pytest.raises(Q.QueryProblem) as e:
        Q.run(ORG, raw, {"from": CLAIMS, "dimensions": [{"field": "carrierId"}]})
    assert "Refresh" not in str(e.value) and "Full name" in str(e.value)

    cat = O.only_what_was_copied(build(), store.manifest(ORG))            # what Data Studio now works from
    assert cat.record("ab12.carriers").field("fullName") is None
    assert cat.record("ab12.claims").field("claimantBankAccount").sensitive   # sensitive fields stay, locked
    out = Q.run(ORG, cat, {"from": CLAIMS, "dimensions": [{"field": "carrierId"}], "sort": {"by": "carrierId", "order": "asc"}})
    assert sorted(r[0] for r in out["rows"]) == ["DB Schenker", "MSC", "Maersk Line"]    # names, from the next label field
