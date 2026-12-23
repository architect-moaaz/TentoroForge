"""Data Studio phase 5 (2026-12-09): feeds and writing into apps.

A feed takes an uploaded file through clean-up steps into an app's Test side.
Nothing is written until it has been tried; then every row goes through the
app's door as the feed's owner (stood in here, recording each call); refused
rows are set aside; a run can be undone, but never over a row changed since;
Production only after a good Test run; a cell edited in Explore goes through
the app as the person editing.
"""
from __future__ import annotations

import json

import pytest

from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture

CSV = (b"claim_no,reported_by,status,payout_eur,filed\n"
       b"CL-1,Karin Becker,settled,100,2026-11-02\n"          # exists: changes status? (it is Settled) and payout
       b"CL-9,Omar Haddad,open,50,2026-11-30\n"               # new
       b"CL-10,Li Wei,lost,20,2026-12-01\n")                  # refused: not an allowed status


@pytest.fixture
def app_door(monkeypatch):
    from services.data_studio import door

    calls, rows = [], {}

    async def fake(db, project, side, *, op, email, entity, id=None, data=None, **k):
        calls.append({"op": op, "side": side, "email": email, "entity": entity, "id": id, "data": data})
        if op == "ids":
            return {"ids": ["k1", "k2", "k3", "k4"], "complete": True}
        if op == "create":
            new_id = f"new{len(rows) + 1}"
            rows[new_id] = dict(data or {})
            return {"status": 201, "body": {"id": new_id, **(data or {})}}
        if op == "update":
            rows.setdefault(id, {}).update(data or {})
            return {"status": 200, "body": {"id": id, **rows[id]}}
        if op == "get":
            return {"status": 200, "body": {"id": id, **rows.get(id, {})}}
        if op == "delete":
            rows.pop(id, None)
            return {"status": 200, "body": {"id": id}}
        return {"status": 400, "body": {}}
    monkeypatch.setattr(door, "call", fake)
    return calls


async def _feed(studio):
    o, b = studio.owner, studio.base
    s = (await o.post(f"{b}/sources", json={"name": "Partner claims", "kind": "file"})).json()
    up = await o.post(f"{b}/sources/{s['id']}/upload", files={"file": ("claims.csv", CSV, "text/csv")})
    assert up.status_code == 200, up.text
    key = next(a for a in (await o.get(b)).json()["apps"] if a["kind"] == "source")["records"][0]["key"]
    body = {"from": {"record": key},
            "steps": [{"kind": "split", "column": "reported_by", "separator": " ", "into": ["first", "last"]},
                      {"kind": "convert_currency", "column": "payout_eur", "rate": 1.1}],
            "to": {"kind": "app", "record": "ab12.claims", "side": "production", "match_on": "claimNumber"},
            "mapping": {"claimNumber": "claim_no", "status": "status", "approvedPayoutAmount": "payout_eur", "dateFiled": "filed"}}
    return key, body


@pytest.mark.asyncio
async def test_a_feed_is_tried_then_run_through_the_app_and_undone(studio, app_door):
    o, b = studio.owner, studio.base
    key, body = await _feed(studio)
    pv = (await o.post(f"{b}/feeds/preview", json={"body": body, "suggest": False})).json()
    assert pv["steps"][0]["after"][0]["first"] == "Karin" and pv["steps"][0]["after"][0]["last"] == "Becker"
    assert pv["steps"][1]["after"][0]["payout_eur"] == 110.0
    assert pv["plan"] == {**pv["plan"], "new": 1, "changed": 1, "refused": 1}
    assert "must be one of Open, Settled" in pv["plan"]["refused_rows"][0]["reason"]

    made = await o.post(f"{b}/feeds", json={"name": "Partner claims → Claimsdesk", "body": body})
    assert made.status_code == 201, made.text
    fid = made.json()["id"]
    assert made.json()["body"]["to"]["side"] == "test"                       # a new feed writes to Test first
    tried = (await o.post(f"{b}/feeds/{fid}/run", json={"dry_run": True})).json()
    assert tried["dry_run"] and "Nothing was written" in tried["message"]
    assert not [c for c in app_door if c["op"] in ("create", "update")]      # trying wrote nothing
    # Health says it was a try, and what it would write — not "done" over the rows it read (2026-12-23)
    [hf] = [x for x in (await o.get(f"{b}/health")).json()["feeds"] if x["id"] == fid]
    assert hf["last"]["dry_run"] is True and hf["last"]["rows_written"] == 2

    ran = (await o.post(f"{b}/feeds/{fid}/run", json={})).json()
    assert ran["status"] == "done" and (ran["new"], ran["changed"], ran["set_aside"]) == (1, 1, 1)
    writes = [c for c in app_door if c["op"] in ("create", "update")]
    assert {c["side"] for c in writes} == {"test"} and {c["email"] for c in writes} == {"test@example.com"}
    created = next(c for c in writes if c["op"] == "create")["data"]
    assert created == {"claimNumber": "CL-9", "status": "Open", "approvedPayoutAmount": 55.0, "dateFiled": "2026-11-30"}

    pile = (await o.get(f"{b}/runs/{ran['run_id']}/set-aside")).json()
    assert len(pile) == 1 and "CL-10" in json.dumps(pile[0]["row"])
    runs = (await o.get(f"{b}/items/{fid}/runs")).json()
    assert [r["dry_run"] for r in runs] == [False, True]
    [hf] = [x for x in (await o.get(f"{b}/health")).json()["feeds"] if x["id"] == fid]
    assert hf["last"]["dry_run"] is False and hf["last"]["rows_written"] == 2

    undone = (await o.post(f"{b}/runs/{ran['run_id']}/undo", json={})).json()
    assert undone["put_back"] == 2 and undone["skipped"] == []
    ops = [c["op"] for c in app_door][-4:]
    assert "delete" in ops and "update" in ops                              # the new one removed, the change put back
    assert (await o.post(f"{b}/runs/{ran['run_id']}/undo", json={})).status_code == 409


@pytest.mark.asyncio
async def test_a_run_with_rows_changed_since_is_not_marked_undone(studio, app_door, monkeypatch):
    from services.data_studio import door
    o, b = studio.owner, studio.base
    _, body = await _feed(studio)
    fid = (await o.post(f"{b}/feeds", json={"name": "F", "body": body})).json()["id"]
    ran = (await o.post(f"{b}/feeds/{fid}/run", json={})).json()
    real = door.call

    async def changed_since(db, project, side, *, op, **k):
        if op == "get":
            return {"status": 200, "body": {"id": k.get("id"), "status": "Somebody changed it"}}
        return await real(db, project, side, op=op, **k)
    monkeypatch.setattr(door, "call", changed_since)
    out = (await o.post(f"{b}/runs/{ran['run_id']}/undo", json={})).json()
    assert out["put_back"] == 0 and len(out["skipped"]) == 2 and "changed since" in out["message"]
    runs = (await o.get(f"{b}/items/{fid}/runs")).json()
    assert runs[0]["undone"] is False                              # still undoable once the rows are put right


@pytest.mark.asyncio
async def test_production_only_after_a_good_test_run(studio, app_door):
    o, b = studio.owner, studio.base
    _, body = await _feed(studio)
    fid = (await o.post(f"{b}/feeds", json={"name": "F", "body": body})).json()["id"]
    assert (await o.post(f"{b}/feeds/{fid}/promote")).status_code == 409
    await o.post(f"{b}/feeds/{fid}/run", json={})
    promoted = (await o.post(f"{b}/feeds/{fid}/promote")).json()
    assert promoted["body"]["to"]["side"] == "production" and promoted["body"]["promoted"] is True


@pytest.mark.asyncio
async def test_a_member_writes_only_if_the_organisation_lets_them(studio, app_door):
    o, m, b = studio.owner, studio.member, studio.base
    await o.put(f"{b}/settings", json={"creators": "everyone"})
    _, body = await _feed(studio)
    assert (await m.post(f"{b}/feeds", json={"name": "F", "body": body})).status_code == 403
    assert (await m.post(f"{b}/explore/cell", json={"record": "ab12.claims", "id": "k1", "changes": {"status": "Open"}})).status_code == 403


@pytest.mark.asyncio
async def test_a_cell_is_changed_through_the_app_as_the_person(studio, app_door):
    o, b = studio.owner, studio.base
    r = (await o.post(f"{b}/explore/cell", json={"record": "ab12.claims", "id": "k3",
                                                  "changes": {"status": "Settled", "claimantBankAccount": "x"}})).json()
    assert r["ok"] is True
    call = [c for c in app_door if c["op"] == "update"][-1]
    assert call["data"] == {"status": "Settled"} and call["email"] == "test@example.com"   # never a sensitive field
    ex = (await o.post(f"{b}/explore", json={"record": "ab12.claims",
                                             "where": [{"field": "status", "op": "is", "value": "Open"}]})).json()
    assert ex["total"] == 0                                                 # the copy shows the change at once


def test_a_calculation_may_use_only_columns_and_plain_arithmetic():
    from services.data_studio import feeds as F
    assert F.check_expression('"a" * 2 + round("b", 1)', ["a", "b"])
    for bad in ('"a"; DROP TABLE x', "read_csv('/etc/passwd')", '"nope" + 1', "a /* x */"):
        with pytest.raises(F.FeedProblem):
            F.check_expression(bad, ["a", "b"])


def test_a_step_from_words(monkeypatch):
    from services.data_studio import feeds as F
    got = F.step_from_words("split the full name", ["full name", "amount"], complete=lambda **k: json.dumps(
        {"kind": "split", "column": "full name", "separator": " ", "into": ["first", "last"]}))
    assert got["step"]["kind"] == "split"
    asked = F.step_from_words("convert to dollars", ["amount"], complete=lambda **k: json.dumps({"ask": "At what rate?"}))
    assert asked == {"ask": "At what rate?"}


@pytest.mark.asyncio
async def test_rows_added_in_explore_show_in_the_copy_at_once_like_a_changed_cell(studio, app_door):
    """Found in the browser: a changed cell showed at once, an added row only after the next refresh."""
    o, b = studio.owner, studio.base
    before = (await o.post(f"{b}/explore", json={"record": "ab12.claims"})).json()["total"]
    r = (await o.post(f"{b}/explore/rows", json={"record": "ab12.claims", "rows": [
        {"claimNumber": "CL-NEW-1", "status": "Open", "approvedPayoutAmount": "125.5", "dateFiled": "2026-12-01",
         "claimantBankAccount": "must never be sent or copied"},
        {"claimNumber": "CL-NEW-2", "status": "Settled"}]})).json()
    assert r["added"] == 2 and r["shown"] is True and r["note"] is None
    sent = [c for c in app_door if c["op"] == "create"]
    assert all("claimantBankAccount" not in c["data"] for c in sent)                 # a sensitive field is never sent
    after = (await o.post(f"{b}/explore", json={"record": "ab12.claims"})).json()
    assert after["total"] == before + 2
    mine = (await o.post(f"{b}/explore", json={"record": "ab12.claims",
                                               "where": [{"field": "claimNumber", "op": "is", "value": "CL-NEW-1"}]})).json()
    assert mine["total"] == 1
    # and a report counts it: the same copy answers questions
    q = (await o.post(f"{b}/query", json={"query": {"from": {"record": "ab12.claims"},
                                                   "measures": [{"key": "n", "aggregation": "count"}]}})).json()
    assert q["rows"] == [[before + 2]]


@pytest.mark.asyncio
async def test_a_refused_row_is_said_on_its_row_and_is_not_added_to_the_copy(studio, monkeypatch):
    from services.data_studio import door

    async def refuse(db, project, side, *, op, **k):
        if op == "ids":
            return {"ids": ["k1", "k2", "k3", "k4"], "complete": True}
        return {"status": 422, "body": {"error": {"message": "Status must be Open or Settled."}}}

    monkeypatch.setattr(door, "call", refuse)
    o, b = studio.owner, studio.base
    before = (await o.post(f"{b}/explore", json={"record": "ab12.claims"})).json()["total"]
    r = (await o.post(f"{b}/explore/rows", json={"record": "ab12.claims", "rows": [{"claimNumber": "X", "status": "Nope"}]})).json()
    assert r["added"] == 0 and r["results"][0]["ok"] is False and "Status must be" in r["results"][0]["message"]
    assert (await o.post(f"{b}/explore", json={"record": "ab12.claims"})).json()["total"] == before


@pytest.mark.asyncio
async def test_an_answer_the_copy_cannot_hold_is_said_honestly(studio, app_door, monkeypatch):
    from routers import data_studio_feeds as F

    monkeypatch.setattr(F, "_append_copy", lambda *a, **k: False)
    r = (await studio.owner.post(f"{studio.base}/explore/rows", json={"record": "ab12.claims", "rows": [{"claimNumber": "Z"}]})).json()
    assert r["added"] == 1 and r["shown"] is False and "next “Refresh data”" in r["note"]


@pytest.mark.asyncio
async def test_trying_a_feed_says_exactly_what_would_change_row_by_row_and_writes_nothing(studio, app_door):
    o, b = studio.owner, studio.base
    _, body = await _feed(studio)
    pv = (await o.post(f"{b}/feeds/preview", json={"body": body, "suggest": False})).json()
    changes = pv["plan"]["changes"]
    assert [c["action"] for c in changes] == ["update", "create"] or sorted(c["action"] for c in changes) == ["create", "update"]
    update = next(c for c in changes if c["action"] == "update")
    paid = next(f for f in update["fields"] if f["field"] == "Approved payout amount")
    assert paid["before"] != paid["after"] and paid["after"] == 110.0           # the label a person reads, from → to
    create = next(c for c in changes if c["action"] == "create")
    assert {"field": "Claim number", "after": "CL-9"} in create["fields"]
    assert pv["plan"]["changes_more"] == 0

    fid = (await o.post(f"{b}/feeds", json={"name": "F", "body": body})).json()["id"]
    tried = (await o.post(f"{b}/feeds/{fid}/run", json={"dry_run": True})).json()
    assert tried["dry_run"] and len(tried["changes"]) == 2 and "Nothing was written" in tried["message"]
    assert not [c for c in app_door if c["op"] in ("create", "update", "delete")]
