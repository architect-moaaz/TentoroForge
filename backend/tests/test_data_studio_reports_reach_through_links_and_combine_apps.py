"""Several sources in one report (plan 2026-12-23 part A).

A report reaches fields through links — `customerId.tier`, two links at most, and across a confirmed link to another
app — and several kinds of record from different apps can be read as one (a combined record). The person's own row
rules hold at every step and in every part: reaching or combining never shows a row the person could not see."""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from services.data_studio import catalogue as C
from services.data_studio import combined as CB
from services.data_studio import items as I
from services.data_studio import query as Q
from services.data_studio import runner as R
from services.data_studio import slices, sync

ORG = uuid.UUID("00000000-0000-0000-0000-0000000000cc")

SHOP = {"data": {"entities": [
    {"id": "SG", "name": "Segment", "table": "segments", "labelField": "name", "fields": [
        {"name": "id", "type": "uuid"}, {"name": "name", "type": "string"}, {"name": "owner", "type": "string"}]},
    {"id": "S1", "name": "Customer", "table": "customers", "labelField": "fullName", "fields": [
        {"name": "id", "type": "uuid"}, {"name": "fullName", "type": "string"}, {"name": "email", "type": "string"},
        {"name": "tier", "type": "enum", "enumValues": ["Gold", "Basic"]}, {"name": "segmentId", "type": "uuid"},
        {"name": "iban", "type": "string", "sensitive": True}]},
    {"id": "S2", "name": "Order", "table": "orders", "labelField": "ref", "fields": [
        {"name": "id", "type": "uuid"}, {"name": "ref", "type": "string"}, {"name": "customerId", "type": "uuid"},
        {"name": "total", "type": "money"}]}],
    "relationships": [{"from": "S1", "fromField": "id", "to": "S2", "toField": "customerId"},
                      {"from": "SG", "fromField": "id", "to": "S1", "toField": "segmentId"}]}}
STAY = {"data": {"entities": [
    {"id": "G1", "name": "Guest", "table": "guests", "labelField": "name", "fields": [
        {"name": "id", "type": "uuid"}, {"name": "name", "type": "string"}, {"name": "email", "type": "string"},
        {"name": "nights", "type": "number"}, {"name": "country", "type": "string"},
        {"name": "passport", "type": "string", "sensitive": True}]}]}}

SEGMENTS = [("s1", "Retail", "Dana"), ("s2", "Wholesale", "Ravi")]
CUSTOMERS = [("c1", "Karin Becker", "karin@x.com", "Gold", "s1"), ("c2", "Omar Haddad", "omar@x.com", "Basic", "s2"),
             ("c3", "Li Wei", "li@x.com", "Gold", "s1")]
ORDERS = [("o1", "A-1", "c1", 10.0), ("o2", "A-2", "c2", 20.0), ("o3", "A-3", "c1", 5.0), ("o4", "A-4", "c3", 40.0)]
GUESTS = [("g1", "Karin B.", "karin@x.com", 4, "DE"), ("g2", "O. Haddad", "omar@x.com", 2, "JO"),
          ("g4", "Someone Else", "else@x.com", 1, "FR")]


def _cat():
    return C.build([("sh01", "Shop", "/x", SHOP), ("st01", "Stay", "/y", STAY)])


def _reader(url):
    tables = {
        "segments": (["id", "name", "owner"], SEGMENTS),
        "customers": (["id", "full_name", "email", "tier", "segment_id", "iban"], [c + ("x",) for c in CUSTOMERS]),
        "orders": (["id", "ref", "customer_id", "total"], ORDERS),
        "guests": (["id", "name", "email", "nights", "country", "passport"], [g + ("p",) for g in GUESTS]),
    }

    def columns(table):
        return tables[table][0]

    def rows(table, cols):
        names = tables[table][0]
        for r in tables[table][1]:
            yield tuple(r[names.index(c)] for c in cols)

    class Con:
        def close(self): pass
        def rollback(self): pass
    return Con(), columns, rows


MATCH = [{"id": "22222222-bbbb", "a": {"record": "sh01.customers", "field": "email"},
          "b": {"record": "st01.guests", "field": "email"}, "status": "yes"}]


@pytest.fixture
def cat(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    c = _cat()
    sync.copy_all(ORG, c, {"sh01": ("x", "preview"), "st01": ("y", "preview")}, reader=_reader)
    c.add_matches(MATCH)
    return c


def _by(out):
    return {r[0]: r[1] for r in out["rows"]}


def _orders(dim, **kw):
    return {"from": {"record": "sh01.orders"}, "measures": [{"key": "sales", "aggregation": "sum", "field": "total"}],
            "dimensions": [{"field": dim}], **kw}


# ── fields through links ───────────────────────────────────────────────────

def test_a_report_groups_by_a_field_of_the_record_a_link_points_at(cat):
    out = Q.run(ORG, cat, _orders("customerId.tier"))
    assert _by(out) == {"Gold": 55.0, "Basic": 20.0}
    assert out["columns"][0]["label"] == "Tier (Customer)" and out["columns"][0]["kind"] == "choice"


def test_two_links_away_and_a_link_at_the_end_reads_its_name(cat):
    assert _by(Q.run(ORG, cat, _orders("customerId.segmentId.owner"))) == {"Dana": 55.0, "Ravi": 20.0}
    assert _by(Q.run(ORG, cat, _orders("customerId.segmentId"))) == {"Retail": 55.0, "Wholesale": 20.0}


def test_a_field_through_a_link_filters_and_is_added_up_like_any_other(cat):
    q = {"from": {"record": "sh01.orders"}, "measures": [{"key": "n", "aggregation": "count"}],
         "where": [{"field": "customerId.tier", "op": "is", "value": "Gold"}]}
    assert Q.run(ORG, cat, q)["rows"] == [[3]]
    listed = Q.run(ORG, cat, {"from": {"record": "sh01.orders"}, "columns": ["ref", "customerId.email"],
                              "sort": {"by": "ref", "order": "asc"}})
    assert listed["rows"][0] == ["A-1", "karin@x.com"]


def test_across_a_confirmed_link_to_another_app_a_report_adds_up_that_apps_numbers(cat):
    q = {"from": {"record": "sh01.customers"}, "measures": [{"key": "nights", "aggregation": "sum", "field": "match_22222222.nights"}],
         "dimensions": [{"field": "tier"}]}
    assert _by(Q.run(ORG, cat, q)) == {"Gold": 4.0, "Basic": 2.0}           # Li has no stay; Someone Else is no customer
    two_apps = Q.run(ORG, cat, _orders("customerId.match_22222222.country"))
    assert _by(two_apps) == {"DE": 15.0, "JO": 20.0, None: 40.0}            # an order of a customer who never stayed


def test_joining_through_links_never_makes_a_count_grow(cat):
    plain = Q.run(ORG, cat, {"from": {"record": "sh01.orders"}, "measures": [{"key": "n", "aggregation": "count"}]})
    reached = Q.run(ORG, cat, {"from": {"record": "sh01.orders"}, "measures": [{"key": "n", "aggregation": "count"}],
                               "dimensions": [{"field": "customerId.match_22222222.country"}]})
    assert sum(r[1] for r in reached["rows"]) == plain["rows"][0][0] == 4


def test_what_cannot_be_reached_is_said(cat):
    for path, said in (("customerId.iban", "sensitive"), ("customerId.nope", "no field"), ("ref.tier", "does not point"),
                       ("customerId.segmentId.name.x", "too far"), ("customerId.match_22222222.passport", "sensitive")):
        with pytest.raises(Q.QueryProblem, match=said):
            Q.check(cat, _orders(path))


def test_row_rules_hold_at_every_step(cat):
    # this person may read only Karin among customers and only Retail among segments: others join as nothing
    only = slices.Slice(ids={"sh01.customers": frozenset({"c1"}), "sh01.segments": frozenset({"s1"}), "sh01.orders": None})
    out = Q.run(ORG, cat, _orders("customerId.tier"), allowed=only)
    assert _by(out).get("Gold") == 15.0 and "Basic" not in _by(out)           # Omar's and Li's tiers are not read
    deep = Q.run(ORG, cat, _orders("customerId.segmentId.owner"), allowed=slices.Slice(ids={"sh01.segments": frozenset()}))
    assert "Dana" not in _by(deep) and "Ravi" not in _by(deep)


def test_row_rules_are_worked_out_for_every_record_a_question_can_reach(cat):
    keys = {r.key for r in R.touched(cat, [_orders("customerId.segmentId.owner")])}
    assert {"sh01.orders", "sh01.customers", "sh01.segments", "st01.guests"} <= keys


def test_the_builder_is_offered_the_fields_one_link_away(cat):
    names = {p.name for p in Q.reachable(cat, cat.record("sh01.orders"))}
    assert {"customerId.tier", "customerId.email", "customerId.segmentId"} <= names
    assert "customerId.iban" not in names


# ── combined records ───────────────────────────────────────────────────────

BODY = {"fields": [{"name": "email", "label": "Email", "kind": "text"}, {"name": "who", "label": "Name", "kind": "text"},
                   {"name": "country", "label": "Country", "kind": "text"}],
        "parts": [{"record": "sh01.customers", "fields": {"email": "email", "who": "fullName", "country": ""}},
                  {"record": "st01.guests", "fields": {"email": "email", "who": "name", "country": "country"}}]}


class _Item:
    def __init__(self, body, name="All people"):
        self.id, self.name, self.body = uuid.UUID("33333333-0000-0000-0000-000000000001"), name, body


def _with_combined(cat, body=BODY):
    app = CB.record_of(_Item(CB.clean(body, cat)), cat)
    cat.apps.append(app)
    return app.records[0]


def test_records_from_two_apps_read_as_one_and_each_row_says_where_it_came_from(cat):
    r = _with_combined(cat)
    out = Q.run(ORG, cat, {"from": {"record": r.key}, "measures": [{"key": "n", "aggregation": "count"}],
                           "dimensions": [{"field": "came_from"}]})
    assert _by(out) == {"Customer (Shop)": 3, "Guest (Stay)": 3}
    listed = Q.run(ORG, cat, {"from": {"record": r.key}, "columns": ["who", "country", "came_from"],
                              "where": [{"field": "email", "op": "is", "value": "karin@x.com"}], "sort": {"by": "who", "order": "asc"}})
    assert listed["rows"] == [["Karin B.", "DE", "Guest (Stay)"], ["Karin Becker", None, "Customer (Shop)"]]


def test_each_part_is_read_with_the_persons_own_row_rules_there(cat):
    r = _with_combined(cat)
    only = slices.Slice(ids={"sh01.customers": frozenset({"c1"}), "st01.guests": frozenset()})
    out = Q.run(ORG, cat, {"from": {"record": r.key}, "measures": [{"key": "n", "aggregation": "count"}]}, allowed=only)
    assert out["rows"] == [[1]]
    keys = {x.key for x in R.touched(cat, [{"from": {"record": r.key}}])}
    assert {"sh01.customers", "st01.guests"} <= keys


def test_what_cannot_be_combined_is_said(cat):
    bad = [
        ({**BODY, "parts": BODY["parts"][:1]}, "between 2 and"),
        ({**BODY, "parts": [BODY["parts"][0], {"record": "st01.guests", "fields": {"email": "passport"}}]}, "sensitive"),
        ({"fields": [{"name": "n", "label": "Nights", "kind": "number"}],
          "parts": [{"record": "sh01.customers", "fields": {"n": "email"}}, {"record": "st01.guests", "fields": {"n": "nights"}}]}, "can't fill"),
        ({**BODY, "parts": [BODY["parts"][0], BODY["parts"][0]]}, "twice"),
        ({**BODY, "fields": [{"name": "id", "label": "Id", "kind": "text"}]}, "can't be a field"),
    ]
    for body, said in bad:
        with pytest.raises(CB.Problem, match=said):
            CB.clean(body, cat)
    with pytest.raises(HTTPException) as e:
        I.clean("combined", bad[0][0], cat)
    assert e.value.status_code == 422


def test_a_first_draft_offers_the_fields_both_share(cat):
    d = CB.suggest(cat, ["sh01.customers", "st01.guests"])
    assert {f["name"] for f in d["fields"]} == {"email"}
    assert {p["record"]: p["fields"]["email"] for p in d["parts"]} == {"sh01.customers": "email", "st01.guests": "email"}


def test_a_combined_record_whose_part_is_gone_is_not_offered(cat):
    item = _Item({**CB.clean(BODY, cat)})
    item.body["parts"][1]["record"] = "st01.gone"
    assert CB.record_of(item, cat) is None
