"""Data Studio finds what is wrong with the data and fixes many records at once (plan 2026-12-27, parts 1 and 2).

What matters: each check finds exactly the records that are wrong — no more — over only the rows the person may
read; the score is the share with no fault; a change to many records is planned before anything is written (each
record from what to what, the ones that already say it left out, a wrong value refused in words), then written
through the app as the person, kept so it can be undone, and shown in the copy at once.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from types import SimpleNamespace

import pyarrow as pa
import pytest

from services.data_studio import bulk as B
from services.data_studio import catalogue as C
from services.data_studio import explore as E
from services.data_studio import quality as QL
from services.data_studio import slices, store

ORG = uuid.UUID("00000000-0000-0000-0000-0000000000bb")
TODAY = dt.date(2026, 12, 27)


def _doc() -> dict:
    return {"data": {
        "entities": [
            {"id": "E1", "name": "Customer", "table": "customers", "labelField": "name", "fields": [
                {"name": "id", "type": "uuid"},
                {"name": "name", "type": "string", "required": True},
                {"name": "email", "type": "email"},
                {"name": "phone", "type": "phone"},
                {"name": "tier", "type": "enum", "enumValues": ["Gold", "Silver", "Bronze"]},
                {"name": "regionId", "type": "uuid"},
                {"name": "spend", "type": "money"},
                {"name": "joined", "type": "date"},
                {"name": "notes", "type": "text"},
                {"name": "taxId", "type": "string", "sensitive": True}]},
            {"id": "E2", "name": "Region", "table": "regions", "labelField": "title", "fields": [
                {"name": "id", "type": "uuid"}, {"name": "title", "type": "string"}]},
        ],
        "relationships": [{"from": "E2", "fromField": "id", "kind": "one_to_many", "to": "E1", "toField": "regionId"}],
    }}


def _cat() -> C.Catalogue:
    return C.build([("cd34", "Shopdesk", "/x", _doc())])


def _customers() -> list[dict]:
    rows = []
    for i in range(1, 25):               # 24 ordinary customers, spend near 100
        rows.append({"id": f"u{i:02d}", "name": f"Customer {i}", "email": f"c{i}@example.com", "phone": f"+44 7700 9000{i:02d}",
                     "tier": "Gold" if i % 3 == 0 else "Silver", "regionId": "r1", "spend": 90.0 + i,
                     "joined": dt.date(2025, 1, 1) + dt.timedelta(days=i), "notes": None})
    rows[0]["name"] = ""                       # u01: no name, which the app needs
    rows[1]["email"] = "not-an-email"          # u02: bad email
    rows[2]["phone"] = "call me"               # u03: bad phone
    rows[3]["tier"] = "Platinum"               # u04: not one of the choices
    rows[4]["tier"] = "gold"                   # u05: a choice in other case — fine
    rows[5]["regionId"] = "r9"                # u06: points at no region
    rows[6]["spend"] = 1_000_000.0             # u07: a slip of the keys
    rows[7]["joined"] = dt.date(1820, 1, 1)    # u08: a date no one means
    rows[8]["name"] = "Customer 10"            # u09: the same name as u10
    rows[9]["email"] = rows[10]["email"].upper()  # u10 and u11 share an email (case aside)
    return rows


@pytest.fixture
def shop(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    cat = _cat()
    store.write_table(ORG, "cd34", "customers", pa.Table.from_pylist(_customers()))
    store.write_table(ORG, "cd34", "regions", pa.Table.from_pylist([{"id": "r1", "title": "North"}, {"id": "r2", "title": "South"}]))
    return cat


def _by(rep, check, field=None):
    got = [p for p in rep["problems"] if p["check"] == check and (field is None or p["field"] == field)]
    return got[0] if got else None


# ── part 1: what is wrong ─────────────────────────────────────────────────

def test_each_check_names_exactly_the_wrong_records(shop):
    rep = QL.check_record(ORG, shop, shop.record("cd34.customers"), today=TODAY)
    assert rep["rows"] == 24
    assert _by(rep, "missing", "name")["ids"] == ["u01"]
    assert _by(rep, "bad_format", "email")["ids"] == ["u02"]
    assert _by(rep, "bad_format", "phone")["ids"] == ["u03"]
    na = _by(rep, "not_allowed", "tier")
    assert na["ids"] == ["u04"] and na["values"] == [["Platinum", 1]]      # "gold" is Gold, not a fault
    assert _by(rep, "broken_link", "regionId")["ids"] == ["u06"]
    assert _by(rep, "unusual", "spend")["ids"] == ["u07"]
    assert _by(rep, "odd_date", "joined")["ids"] == ["u08"]
    dup = _by(rep, "duplicate", "name")
    assert dup["count"] == 1 and dup["groups"][0]["ids"] == ["u09", "u10"] and dup["ids"] == ["u10"]
    assert _by(rep, "duplicate", "email")["groups"][0]["ids"] == ["u10", "u11"]
    assert _by(rep, "missing", "notes")["severity"] == "note"             # an empty field the app doesn't need is only said
    assert _by(rep, "missing", "notes")["ids"] == []


def test_a_sensitive_field_is_never_checked_and_the_score_counts_records_not_problems(shop):
    rep = QL.check_record(ORG, shop, shop.record("cd34.customers"), today=TODAY)
    assert not any(p["field"] == "taxId" for p in rep["problems"])
    faulty = {i for p in rep["problems"] if p["severity"] == "fault" for i in p["ids"]}
    assert rep["clean"] == 24 - len(faulty) and rep["score"] == round(100 * rep["clean"] / 24)
    assert rep["problems"][0]["severity"] == "fault" and rep["problems"][-1]["severity"] == "note"


def test_only_the_rows_a_person_may_read_are_checked(shop):
    mine = slices.Slice(ids={"cd34.customers": frozenset({"u02", "u12", "u13"})})
    rep = QL.check_record(ORG, shop, shop.record("cd34.customers"), allowed=mine, today=TODAY)
    assert rep["rows"] == 3
    assert [p["check"] for p in rep["problems"] if p["severity"] == "fault"] == ["bad_format"]
    assert _by(rep, "bad_format", "email")["ids"] == ["u02"]


def test_the_whole_organisation_is_scored_app_by_app_and_the_overview_names_no_records(shop):
    out = QL.check_org(ORG, shop, today=TODAY, have={"cd34.customers", "cd34.regions"})
    assert out["rows"] == 26 and len(out["apps"]) == 1
    app = out["apps"][0]
    assert app["name"] == "Shopdesk" and app["faults"] > 0
    assert [r["record"] for r in app["records"]] == ["cd34.customers", "cd34.regions"]    # worst first
    assert app["records"][1]["score"] == 100
    assert all("ids" not in p for r in app["records"] for p in r["problems"])


def test_a_copy_that_cannot_be_read_is_said_and_the_rest_still_checked(shop):
    store.table_path(ORG, "cd34", "regions").unlink()
    out = QL.check_org(ORG, shop, today=TODAY)          # every record, even one whose copy is gone
    recs = {r["record"]: r for r in out["apps"][0]["records"]}
    assert recs["cd34.regions"]["error"] and recs["cd34.regions"]["score"] is None
    assert recs["cd34.customers"]["rows"] == 24 and out["rows"] == 24
    assert _by(QL.check_record(ORG, shop, shop.record("cd34.customers"), today=TODAY), "broken_link") is None  # nothing to check against


def test_explore_shows_only_the_records_a_problem_names(shop):
    got = E.rows(ORG, shop, "cd34.customers", ids=["u02", "u03", "nope"])
    assert got["total"] == 2 and sorted(got["ids"]) == ["u02", "u03"]
    mine = slices.Slice(ids={"cd34.customers": frozenset({"u03"})})
    assert E.rows(ORG, shop, "cd34.customers", ids=["u02", "u03"], allowed=mine)["ids"] == ["u03"]


# ── part 2: changing many records ─────────────────────────────────────────

def test_a_change_is_planned_from_what_to_what_and_leaves_out_what_already_says_it(shop):
    r = shop.record("cd34.customers")
    p = B.plan(ORG, shop, r, ids=["u02", "u04", "u06"], set_={"tier": "gold"})
    assert p["changes"] == {"tier": "Gold"}                    # the choice as the app spells it
    assert {x["id"]: x["before"]["tier"] for x in p["rows"]} == {"u02": "Silver", "u04": "Platinum"}
    assert p["count"] == 2 and p["already"] == 1               # u06 is Gold already
    p2 = B.plan(ORG, shop, r, ids=["u03", "u04"], set_={"tier": "Gold"})
    assert p2["count"] == 1 and p2["already"] == 1 and p2["rows"][0]["id"] == "u04"
    assert p2["sample"][0]["fields"] == [{"field": "Tier", "before": "Platinum", "after": "Gold"}]
    assert p2["words"] == "Set Tier to Gold on 1 customer record"


def test_a_change_can_be_aimed_by_a_filter_and_never_past_the_persons_rows(shop):
    r = shop.record("cd34.customers")
    p = B.plan(ORG, shop, r, where=[{"field": "tier", "op": "is", "value": "Silver"}], set_={"notes": "Call back"})
    assert p["count"] == 14                   # 16 Silver, less u04 (Platinum) and u05 (gold)
    mine = slices.Slice(ids={"cd34.customers": frozenset({"u01", "u02"})})
    p = B.plan(ORG, shop, r, where=[{"field": "tier", "op": "is", "value": "Silver"}], set_={"notes": "x"}, allowed=mine)
    assert sorted(x["id"] for x in p["rows"]) == ["u01", "u02"]


@pytest.mark.parametrize("set_, said", [
    ({"tier": "Diamond"}, "is not a tier"),
    ({"spend": "lots"}, "is a number"),
    ({"joined": "soon"}, "is a date"),
    ({"name": ""}, "needs a name"),
    ({"taxId": "1"}, "sensitive"),
    ({"regionId": "Nowhere"}, "no region called"),
])
def test_a_value_that_cannot_be_is_refused_in_words(shop, set_, said):
    with pytest.raises(B.BulkProblem, match=said):
        B.plan(ORG, shop, shop.record("cd34.customers"), ids=["u01"], set_=set_)


def test_a_link_is_set_by_the_other_records_name(shop):
    p = B.plan(ORG, shop, shop.record("cd34.customers"), ids=["u06"], set_={"regionId": "south"})
    assert p["changes"] == {"regionId": "r2"}


def test_a_change_needs_records_and_one_thing_to_do(shop):
    r = shop.record("cd34.customers")
    with pytest.raises(B.BulkProblem, match="Pick the records"):
        B.plan(ORG, shop, r, set_={"notes": "x"})
    assert B.plan(ORG, shop, r, every=True, set_={"notes": "x"})["count"] == 24
    with pytest.raises(B.BulkProblem, match="one of the two"):
        B.plan(ORG, shop, r, ids=["u01"])
    with pytest.raises(B.BulkProblem, match="one of the two"):
        B.plan(ORG, shop, r, ids=["u01"], set_={"notes": "x"}, remove=True)


def test_removing_says_undo_brings_them_back_with_new_ids(shop):
    p = B.plan(ORG, shop, shop.record("cd34.customers"), ids=["u09"], remove=True)
    assert p["count"] == 1 and p["rows"][0]["before"]["name"] == "Customer 10" and "taxId" not in p["rows"][0]["before"]
    assert "new ids" in p["warnings"][0]
    assert p["words"] == "Removed 1 customer record"


class _Session:
    def __init__(self):
        self.added = []

    def add(self, x):
        if getattr(x, "id", None) is None and hasattr(x, "id"):
            x.id = uuid.uuid4()
        self.added.append(x)

    async def flush(self):
        for x in self.added:
            if hasattr(x, "id") and x.id is None:
                x.id = uuid.uuid4()

    async def execute(self, q):
        from models.data_studio import StudioBatch, StudioSetAside
        sql = str(q)
        rows = ([x.row_id for x in self.added if isinstance(x, StudioBatch)] if "studio_batches" in sql
                else [x.reason for x in self.added if isinstance(x, StudioSetAside)])
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))


def test_a_change_goes_through_the_app_as_the_person_is_kept_and_shows_at_once(shop, monkeypatch):
    from services.data_studio import door

    calls = []

    async def call(db, project, side, *, op, email, entity, id=None, data=None):
        calls.append((op, email, entity, id, data, side))
        if id == "u05":
            return {"status": 422, "body": {"error": {"message": "Gold needs a phone check first"}}}
        return {"status": 200, "body": {"id": id, **(data or {})}}

    monkeypatch.setattr(door, "call", call)
    r = shop.record("cd34.customers")
    p = B.plan(ORG, shop, r, ids=["u04", "u05", "u07"], set_={"tier": "Bronze"})
    db = _Session()
    out = asyncio.run(B.apply(db, ORG, SimpleNamespace(name="Shopdesk"), r, "preview", "ana@example.com", p, uuid.uuid4()))
    assert [c[0] for c in calls] == ["update"] * 3 and {c[1] for c in calls} == {"ana@example.com"}
    assert out["changed"] == 2 and out["refused"] == 1 and out["reasons"] == ["Shopdesk refused it: Gold needs a phone check first"]
    batches = [x for x in db.added if type(x).__name__ == "StudioBatch"]
    assert {b.row_id: b.before for b in batches} == {"u04": {"tier": "Platinum"}, "u07": {"tier": "Silver"}}
    run = next(x for x in db.added if type(x).__name__ == "StudioRun")
    assert run.kind == "bulk" and run.message == "Set Tier to Bronze on 2 customer records"
    tiers = {x["id"]: x["tier"] for x in store.read_table(ORG, "cd34", "customers").to_pylist()}
    assert tiers["u04"] == tiers["u07"] == "Bronze" and tiers["u05"] == "gold"    # the refused one is as it was


def test_the_copy_takes_a_date_and_loses_a_removed_record_at_once(shop):
    r = shop.record("cd34.customers")
    assert B.patch_copy(ORG, r, {"u01": {"joined": "2026-03-01"}}, {"u02"})
    rows = {x["id"]: x for x in store.read_table(ORG, "cd34", "customers").to_pylist()}
    assert rows["u01"]["joined"] == dt.date(2026, 3, 1) and "u02" not in rows


def test_only_an_apps_own_records_can_be_changed(shop):
    fake = SimpleNamespace(app="src_1234abcd", union=None, live=None)
    with pytest.raises(B.BulkProblem, match="app's own records"):
        B.changeable(fake)
