"""Data Studio answers from the apps' own data (2026-12-09, phase 1).

docs/plans/2026-12-09-data-studio.md. The catalogue comes from Blueprints; the
copy holds every non-sensitive field; a report object is checked against the
catalogue and answered by DuckDB over the copy; "How I got this" is written
from the object; Explore masks what is sensitive; Ask turns words into an
object or asks one question back. No database server and no model is used:
a stand-in reader plays the app's database, a stand-in model plays Ask.
"""
from __future__ import annotations

import datetime as dt
import json
import uuid

import pytest

from services.data_studio import ask as A
from services.data_studio import catalogue as C
from services.data_studio import explore as E
from services.data_studio import query as Q
from services.data_studio import store, sync

ORG = uuid.UUID("00000000-0000-0000-0000-0000000000aa")
TODAY = dt.date.today()


def _doc() -> dict:
    return {"data": {
        "entities": [
            {"id": "E1", "name": "Claim", "table": "claims", "labelField": "claimNumber",
             "description": "One cargo loss case.", "fields": [
                 {"name": "id", "type": "uuid"},
                 {"name": "claimNumber", "type": "string"},
                 {"name": "carrierId", "type": "uuid"},
                 {"name": "status", "type": "string", "enumValues": ["Open", "Settled"]},
                 {"name": "approvedPayoutAmount", "type": "money"},
                 {"name": "dateFiled", "type": "date"},
                 {"name": "claimantBankAccount", "type": "string", "sensitive": True},
                 {"name": "embedding", "type": "vector"}]},
            {"id": "E2", "name": "Carrier", "table": "carriers", "labelField": "name", "fields": [
                {"name": "id", "type": "uuid"}, {"name": "name", "type": "string"},
                {"name": "carrierType", "type": "enum", "enumValues": ["Ocean", "Road"]}]},
        ],
        "relationships": [{"from": "E2", "fromField": "id", "kind": "one_to_many", "to": "E1", "toField": "carrierId"}],
    }}


def _cat() -> C.Catalogue:
    return C.build([("ab12", "Claimsdesk", "/x", _doc())])


CARRIERS = [("c1", "Maersk Line", "Ocean"), ("c2", "MSC", "Ocean"), ("c3", "DB Schenker", "Road")]
CLAIMS = [  # id, number, carrier, status, paid, filed, bank account
    ("k1", "CL-1", "c1", "Settled", 1000.0, TODAY - dt.timedelta(days=3), "DE89 3704"),
    ("k2", "CL-2", "c1", "Settled", 2500.0, TODAY - dt.timedelta(days=40), "DE89 3705"),
    ("k3", "CL-3", "c2", "Open", None, TODAY - dt.timedelta(days=2), "DE89 3706"),
    ("k4", "CL-4", "c3", "Settled", 400.0, TODAY - dt.timedelta(days=400), "DE89 3707"),
]


def _reader(url):
    tables = {
        "claims": (["id", "claim_number", "carrier_id", "status", "approved_payout_amount", "date_filed",
                    "claimant_bank_account", "created_at"],
                   [c + (dt.datetime(2026, 1, 1),) for c in CLAIMS]),
        "carriers": (["id", "name", "carrier_type"], CARRIERS),
    }
    asked = {}

    def columns(table):
        return tables[table][0]

    def rows(table, cols):
        asked[table] = cols
        names = tables[table][0]
        for r in tables[table][1]:
            yield tuple(r[names.index(c)] for c in cols)

    class Con:
        def close(self): pass
        def rollback(self): pass
    _reader.asked = asked
    return Con(), columns, rows


@pytest.fixture
def copied(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    cat = _cat()
    m = sync.copy_all(ORG, cat, {"ab12": ("postgres://stand-in", "preview")}, reader=_reader)
    return cat, m


def test_the_catalogue_is_the_blueprint_in_peoples_words():
    cat = _cat()
    claim = cat.record("ab12.claims")
    assert [r.key for r in cat.records()] == ["ab12.carriers", "ab12.claims"]
    assert claim.field("approvedPayoutAmount").kind == "money"
    assert claim.field("approvedPayoutAmount").label == "Approved payout amount"
    assert claim.field("status").kind == "choice" and claim.field("status").choices == ["Open", "Settled"]
    assert claim.field("carrierId").kind == "link" and claim.field("carrierId").links_to == "ab12.carriers"
    assert claim.field("embedding") is None                         # nothing a person reads
    assert claim.field("claimantBankAccount").sensitive
    text = C.for_the_model(cat)
    assert "claimantBankAccount (text; sensitive: never shown or used)" in text and "DE89" not in text


def test_a_link_is_read_whichever_way_round_the_blueprint_wrote_it():
    doc = _doc()
    doc["data"]["relationships"] = [{"from": "E1", "fromField": "carrierId", "kind": "one_to_many", "to": "E2", "toField": "id"}]
    cat = C.build([("ab12", "Claimsdesk", "/x", doc)])
    assert cat.record("ab12.claims").field("carrierId").links_to == "ab12.carriers"
    assert cat.record("ab12.carriers").field("id").kind == "id"         # a record's own key is never a link
    assert [(l.source, l.field, l.target) for l in cat.links] == [("ab12.claims", "carrierId", "ab12.carriers")]


def test_the_copy_never_holds_a_sensitive_value(copied):
    cat, m = copied
    assert "claimant_bank_account" not in _reader.asked["claims"]
    t = m["apps"]["ab12"]["tables"]["claims"]
    assert t["rows"] == 4 and "claimantBankAccount" not in t["fields"] and "created_at" in t["fields"]
    assert m["apps"]["ab12"]["source"] == "preview" and m["state"] == "ready"
    assert store.table_path(ORG, "ab12", "claims").exists()


def test_a_report_by_a_linked_record_shows_its_names_and_says_how(copied):
    cat, _ = copied
    out = Q.run(ORG, cat, {"from": {"record": "ab12.claims"},
                           "measures": [{"key": "paid", "aggregation": "sum", "field": "approvedPayoutAmount"}],
                           "dimensions": [{"field": "carrierId"}],
                           "where": [{"field": "status", "op": "is", "value": "settled"}]})
    assert out["rows"] == [["Maersk Line", 3500.0], ["DB Schenker", 400.0]]
    assert out["chart"] == "bar"
    assert out["query"]["where"][0]["value"] == "Settled"          # the allowed value, as the app spells it
    assert out["how"] == ("I added up approved payout amount in Claim (Claimsdesk), where status is “Settled”, "
                          "grouped by carrier.")


def test_a_period_and_a_date_bucket(copied):
    cat, _ = copied
    out = Q.run(ORG, cat, {"from": {"record": "ab12.claims"}, "measures": [{"aggregation": "count"}],
                           "period": {"field": "dateFiled", "window": "last_30_days"}})
    assert out["rows"] == [[2]] and out["chart"] == "number"
    assert "with date filed in last 30 days" in out["how"]
    line = Q.run(ORG, cat, {"from": {"record": "ab12.claims"}, "measures": [{"aggregation": "count"}],
                            "dimensions": [{"field": "dateFiled", "bucket": "year"}]})
    assert line["chart"] == "line" and [r[0] for r in line["rows"]] == sorted(r[0] for r in line["rows"])


def test_a_wrong_report_is_refused_in_words_a_person_can_act_on(copied):
    cat, _ = copied
    with pytest.raises(Q.QueryProblem, match="did you mean Approved payout amount"):
        Q.check(cat, {"from": {"record": "ab12.claims"},
                      "measures": [{"aggregation": "sum", "field": "approvedPayout"}]})
    with pytest.raises(Q.QueryProblem, match="sensitive"):
        Q.check(cat, {"from": {"record": "ab12.claims"}, "dimensions": [{"field": "claimantBankAccount"}]})
    with pytest.raises(Q.QueryProblem, match="not a number"):
        Q.check(cat, {"from": {"record": "ab12.claims"}, "measures": [{"aggregation": "sum", "field": "status"}]})
    with pytest.raises(Q.QueryProblem, match="it can be Open, Settled"):
        Q.check(cat, {"from": {"record": "ab12.claims"}, "where": [{"field": "status", "op": "is", "value": "Closed"}]})
    with pytest.raises(Q.QueryProblem, match="no “ab12.payouts”"):
        Q.check(cat, {"from": {"record": "ab12.payouts"}})


def test_explore_masks_what_is_sensitive_and_names_what_is_linked(copied):
    cat, m = copied
    fields = m["apps"]["ab12"]["tables"]["claims"]["fields"]
    out = E.rows(ORG, cat, "ab12.claims", where=[{"field": "status", "op": "is", "value": "Settled"}],
                 sort={"by": "approvedPayoutAmount", "order": "desc"}, copied=fields)
    labels = [c["label"] for c in out["columns"]]
    assert out["total"] == 3 and labels[:2] == ["Claim number", "Carrier"]
    bank = labels.index("Claimant bank account")
    assert all(r[bank] == E.MASK for r in out["rows"]) and out["columns"][bank]["sensitive"]
    assert out["rows"][0][:2] == ["CL-2", "Maersk Line"]


def test_ask_turns_words_into_a_report_or_asks_one_question(copied):
    cat, _ = copied
    replies = iter([
        json.dumps({"query": {"from": {"record": "ab12.claims"},
                              "measures": [{"key": "paid", "aggregation": "sum", "field": "approvedPayout"}]}}),
        json.dumps({"query": {"from": {"record": "ab12.claims"},
                              "measures": [{"key": "paid", "aggregation": "sum", "field": "approvedPayoutAmount"}]}}),
    ])
    seen = []

    def model(system, messages, model, max_tokens):
        seen.append(messages[-1]["content"])
        return next(replies)
    got = A.ask(cat, "How much have we paid out?", complete=model)
    assert got["query"]["measures"][0]["field"] == "approvedPayoutAmount"
    assert "did you mean Approved payout amount" in seen[1]         # the refusal went back, once
    assert "DE89" not in seen[0]                                     # no row of data reaches the model

    clarify = A.ask(cat, "What does it cost?", complete=lambda **k: json.dumps(
        {"clarify": {"question": "Paid out, or paid out minus recovered?", "choices": ["Paid out", "Net"]}}))
    assert clarify == {"clarify": {"question": "Paid out, or paid out minus recovered?", "choices": ["Paid out", "Net"]}}
    assert "cannot" in A.ask(cat, "?", complete=lambda **k: "no json here")


def test_windows_are_half_open_ranges():
    d = dt.date(2026, 12, 9)
    assert Q.window_range("this_month", d) == (dt.date(2026, 12, 1), dt.date(2027, 1, 1))
    assert Q.window_range("last_month", d) == (dt.date(2026, 11, 1), dt.date(2026, 12, 1))
    assert Q.window_range("this_quarter", d) == (dt.date(2026, 10, 1), dt.date(2027, 1, 1))
    assert Q.window_range("last_7_days", d) == (dt.date(2026, 12, 3), dt.date(2026, 12, 10))
