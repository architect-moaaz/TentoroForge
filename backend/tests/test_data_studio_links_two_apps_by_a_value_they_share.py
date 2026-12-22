"""Cross-app links (spec §3.3, §6): two apps keep the same person under different names. Code finds the pair on the
copied data; a person says Yes; reports then group by the other app's names. One row of the other app per value, only
the rows the person may read there, never a link on a value that does not identify one row."""
from __future__ import annotations

import datetime as dt
import uuid

import pytest

from services.data_studio import catalogue as C
from services.data_studio import matches as M
from services.data_studio import query as Q
from services.data_studio import slices, store, sync

ORG = uuid.UUID("00000000-0000-0000-0000-0000000000bb")

SHOP = {"data": {"entities": [
    {"id": "S1", "name": "Customer", "table": "customers", "labelField": "fullName", "fields": [
        {"name": "id", "type": "uuid"}, {"name": "fullName", "type": "string"}, {"name": "email", "type": "string"},
        {"name": "tier", "type": "enum", "enumValues": ["Gold", "Basic"]}, {"name": "iban", "type": "string", "sensitive": True}]},
    {"id": "S2", "name": "Order", "table": "orders", "labelField": "ref", "fields": [
        {"name": "id", "type": "uuid"}, {"name": "ref", "type": "string"}, {"name": "customerEmail", "type": "string"},
        {"name": "total", "type": "money"}]}]}}
STAY = {"data": {"entities": [
    {"id": "G1", "name": "Guest", "table": "guests", "labelField": "name", "fields": [
        {"name": "id", "type": "uuid"}, {"name": "name", "type": "string"}, {"name": "email", "type": "string"},
        {"name": "nights", "type": "number"}, {"name": "passport", "type": "string", "sensitive": True}]}]}}

CUSTOMERS = [("c1", "Karin Becker", "karin@x.com", "Gold"), ("c2", "Omar Haddad", "OMAR@x.com ", "Basic"),
             ("c3", "Li Wei", "li@x.com", "Gold"), ("c4", "Sam Fox", "sam@x.com", "Basic"), ("c5", "No Mail", None, "Basic")]
GUESTS = [("g1", "Karin B.", "karin@x.com", 4), ("g2", "O. Haddad", "omar@x.com", 2), ("g3", "Li W.", "li@x.com", 6),
          ("g4", "Someone Else", "else@x.com", 1)]
ORDERS = [("o1", "A-1", "karin@x.com", 10.0), ("o2", "A-2", "omar@x.com", 20.0), ("o3", "A-3", "karin@x.com", 5.0)]


def _cat():
    return C.build([("sh01", "Shop", "/x", SHOP), ("st01", "Stay", "/y", STAY)])


def _reader(url):
    tables = {
        "customers": (["id", "full_name", "email", "tier", "iban"], [c[:4] + ("x",) for c in CUSTOMERS]),
        "orders": (["id", "ref", "customer_email", "total"], ORDERS),
        "guests": (["id", "name", "email", "nights", "passport"], [g + ("p",) for g in GUESTS]),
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


@pytest.fixture
def copied(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    cat = _cat()
    sync.copy_all(ORG, cat, {"sh01": ("x", "preview"), "st01": ("y", "preview")}, reader=_reader)
    return cat


def _match(cat, status="yes"):
    return [{"id": "11111111-aaaa", "a": {"record": "sh01.customers", "field": "email"},
             "b": {"record": "st01.guests", "field": "email"}, "status": status}]


def test_the_pair_that_looks_like_the_same_person_is_found_and_says_how_well(copied):
    got = M.proposals(ORG, copied, set())
    assert len(got) == 1
    p = got[0]
    assert {p["a"]["record"], p["b"]["record"]} == {"sh01.customers", "st01.guests"}
    assert p["shared"] == 3 and p["of"] == 4 and p["rate"] == 0.75        # Omar's address differs only in case and a space
    assert "matched on email for 75%" in p["say"] and "3 of 4" in p["say"]
    # a pair already answered (Yes, No or Not sure) is not proposed again, whichever side is named first
    key = M.pair_key(p["b"], p["a"])
    assert M.proposals(ORG, copied, {key}) == []


def test_no_sensitive_field_and_no_generic_name_is_ever_a_candidate(copied):
    names = {(p["a"]["field"], p["b"]["field"]) for p in M.proposals(ORG, copied, set())}
    assert not any("iban" in n or "passport" in n for pair in names for n in pair)
    assert M._norm("Name") in M.GENERIC and M._norm("Status") in M.GENERIC


def test_a_value_that_does_not_identify_one_row_is_refused(copied, tmp_path):
    # the orders each carry the same customer address twice: linking on it could pick the wrong row
    sh, st = copied.record("sh01.orders"), copied.record("st01.guests")
    m = M.measure(ORG, sh, sh.field("customerEmail"), st, st.field("email"))
    assert m["a_unique"] < M.MIN_UNIQUE                                  # 3 rows, 2 addresses
    assert "same value" in M.fits({**m, "shared": 9, "rate": 0.9})       # with enough overlap, this is what stops it


def test_a_confirmed_link_lets_a_report_group_by_the_other_apps_names(copied):
    assert copied.add_matches(_match(copied)) == 1
    guest = copied.record("st01.guests").field("match_11111111")
    assert guest.virtual and guest.links_to == "sh01.customers" and guest.kind == "link"
    q = {"from": {"record": "st01.guests"}, "measures": [{"key": "n", "aggregation": "sum", "field": "nights"}],
         "dimensions": [{"field": "match_11111111"}], "sort": {"by": "n", "order": "desc"}}
    out = Q.run(ORG, copied, q)
    assert out["rows"] == [["Li Wei", 6], ["Karin Becker", 4], ["Omar Haddad", 2], ["(none)", 1]]      # Someone Else has no match
    # and the other way round, from the shop's side
    q2 = {"from": {"record": "sh01.customers"}, "measures": [{"key": "n", "aggregation": "count"}],
          "dimensions": [{"field": "match_11111111"}]}
    assert sorted(r[1] for r in Q.run(ORG, copied, q2)["rows"]) == [1, 1, 1, 2]                       # four unmatched share "(none)"


def test_a_link_never_multiplies_rows(copied, monkeypatch):
    # two guests with the same address: the link still picks one customer row, so totals stay the guests' own
    monkeypatch.setattr("tests.test_data_studio_links_two_apps_by_a_value_they_share.GUESTS", GUESTS + [("g5", "Karin again", "karin@x.com", 10)])
    sync.copy_all(ORG, copied, {"sh01": ("x", "preview"), "st01": ("y", "preview")}, reader=_reader)
    copied.add_matches(_match(copied))
    q = {"from": {"record": "st01.guests"}, "measures": [{"key": "n", "aggregation": "sum", "field": "nights"}]}
    assert Q.run(ORG, copied, q)["rows"] == [[23]]
    q["dimensions"] = [{"field": "match_11111111"}]
    assert sum(r[1] for r in Q.run(ORG, copied, q)["rows"]) == 23


def test_a_person_sees_the_other_apps_names_only_for_rows_they_may_read_there(copied):
    copied.add_matches(_match(copied))
    q = {"from": {"record": "st01.guests"}, "measures": [{"key": "n", "aggregation": "count"}],
         "dimensions": [{"field": "match_11111111"}]}
    only = slices.Slice(ids={"sh01.customers": frozenset({"c1"}), "st01.guests": None}, notes=[])
    rows = dict(Q.run(ORG, copied, q, allowed=only)["rows"])
    assert rows == {"Karin Becker": 1, "(none)": 3}                                       # Omar and Li are hidden, not named


def test_a_link_that_no_longer_fits_is_left_out_and_the_rest_still_apply(copied):
    bad = [{"id": "22222222-bbbb", "a": {"record": "sh01.customers", "field": "iban"}, "b": {"record": "st01.guests", "field": "email"}},
           {"id": "33333333-cccc", "a": {"record": "gone.thing", "field": "x"}, "b": {"record": "st01.guests", "field": "email"}},
           {"id": "44444444-dddd", "a": {"record": "sh01.customers", "field": "email"}, "b": {"record": "sh01.orders", "field": "customerEmail"}},
           *_match(copied)]
    assert copied.add_matches(bad) == 1


def test_what_the_copy_plans_from_never_has_the_virtual_field(copied):
    copied.add_matches(_match(copied))
    pairs = sync.columns_to_copy(copied.record("st01.guests"), ["id", "name", "email", "nights", "match_11111111"])
    assert "match_11111111" not in [n for _, n in pairs]
