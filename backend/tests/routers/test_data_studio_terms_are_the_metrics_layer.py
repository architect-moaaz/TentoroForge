"""Terms as the organisation's metrics layer (2026-12-22, docs/plans/2026-12-22-data-studio-bi.md part 1).

A term is the one agreed definition; reports, tiles, rates and row rules point at it. Anyone who may create in
Studio proposes; nothing moves until a data owner accepts, having seen what would move. A number term keeps its
own conditions; a rate divides two agreed numbers; a rename reaches everything that names the term.
"""
from __future__ import annotations

import uuid

import pytest

from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture

OPEN = {"definition": "A claim still being worked", "record": "ab12.claims",
        "where": [{"field": "status", "op": "is", "value": "Open"}]}
CLAIMS = {"definition": "Every claim filed", "record": "ab12.claims", "measure": {"aggregation": "count"}}
SETTLED = {"definition": "Claims that were paid out", "record": "ab12.claims", "measure": {"aggregation": "count"},
           "where": [{"field": "status", "op": "is", "value": "Settled"}]}
PAID = {"definition": "Money paid on settled claims", "record": "ab12.claims",
        "measure": {"aggregation": "sum", "field": "approvedPayoutAmount"},
        "where": [{"field": "status", "op": "is", "value": "Settled"}]}


def _q(**k):
    return {"from": {"record": "ab12.claims"}, **k}


async def _term(c, b, name, body):
    r = await c.post(f"{b}/items", json={"kind": "term", "name": name, "body": body})
    assert r.status_code == 201, r.text
    return r.json()


async def _rows(c, b, q):
    r = await c.post(f"{b}/query", json={"query": q})
    assert r.status_code == 200, r.text
    return r.json()


# ── review ─────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_member_proposes_and_nothing_counts_until_a_data_owner_agrees(studio):
    o, m, b = studio.owner, studio.member, studio.base
    await o.put(f"{b}/settings", json={"creators": "everyone"})
    # the member tries to write the review state into the body: it is the routes', never the body's
    t = await _term(m, b, "Open claim", {**OPEN, "status": "agreed", "agreed_by": "me"})
    assert t["body"]["status"] == "proposed" and t["body"].get("agreed_by") is None
    # not agreed, so no report may use it — not even its author's
    used = await o.post(f"{b}/query", json={"query": _q(where=[{"term": "Open claim"}])})
    assert used.status_code == 422 and "no agreed term" in used.json()["detail"]
    # the member may not agree their own term
    assert (await m.post(f"{b}/terms/{t['id']}/accept")).status_code == 403
    # data owners were told
    from database import async_session
    from models.notification import Notification
    from sqlalchemy import select
    async with async_session() as db:
        notes = (await db.execute(select(Notification).where(Notification.type == "studio_term"))).scalars().all()
    assert notes and all("Open claim" in n.title for n in notes)
    assert not any(str(n.user_id) == studio.mid for n in notes)       # not the person who proposed it
    ok = await o.post(f"{b}/terms/{t['id']}/accept")
    assert ok.status_code == 200 and ok.json()["body"]["status"] == "agreed"
    out = await _rows(o, b, _q(measures=[{"key": "n", "aggregation": "count"}], where=[{"term": "Open claim"}]))
    assert out["rows"] == [[1]]


@pytest.mark.asyncio
async def test_a_change_waits_shows_its_impact_and_can_be_turned_down(studio):
    o, m, b = studio.owner, studio.member, studio.base
    t = await _term(o, b, "Open claim", OPEN)
    assert t["body"]["status"] == "agreed"                           # a data owner's new term: nothing uses it yet
    rep = await o.post(f"{b}/items", json={"kind": "report", "name": "Open claims",
                                            "body": {"query": _q(measures=[{"key": "n", "aggregation": "count"}],
                                                                 where=[{"term": "Open claim"}])}})
    board = await o.post(f"{b}/items", json={"kind": "board", "name": "Desk", "body": {"tiles": [
        {"title": "By status", "query": _q(measures=[{"key": "n", "aggregation": "count"}], where=[{"term": "Open claim"}],
                                          dimensions=[{"field": "status"}])}]}})
    assert rep.status_code == 201 and board.status_code == 201
    nothing = (await o.get(f"{b}/terms/{t['id']}/impact")).json()
    assert nothing.get("nothing_waiting") is True

    wider = {**OPEN, "where": [{"field": "status", "op": "in", "value": ["Open", "Settled"]}]}
    p = await o.put(f"{b}/items/{t['id']}", json={"body": wider, "note": "count settled ones too"})
    assert p.status_code == 200 and p.json()["body"]["proposal"]["note"] == "count settled ones too"
    assert p.json()["body"]["where"] == OPEN["where"]               # the agreed meaning is untouched

    imp = (await o.get(f"{b}/terms/{t['id']}/impact")).json()
    by = {r["label"]: r for r in imp["reports"]}
    assert by["Open claims"]["before"] == {"number": 1} and by["Open claims"]["after"] == {"number": 4}
    assert by["Desk: By status"]["changes"] is True
    assert imp["own_rows"] is False                                  # the owner reads every row
    # anyone else sees what would move on the rows they may see (the member's app lets them read k1, k2: settled)
    await o.put(f"{b}/items/{rep.json()['id']}/shares",
                json={"shares": [{"principal_kind": "member_role", "principal_id": "member", "level": "viewer"}]})
    theirs = (await m.get(f"{b}/terms/{t['id']}/impact")).json()
    assert [r["label"] for r in theirs["reports"]] == ["Open claims"] and theirs["hidden"] == 1
    assert theirs["reports"][0]["before"] == {"number": 0} and theirs["reports"][0]["after"] == {"number": 2}
    assert theirs["own_rows"] is True

    down = await o.post(f"{b}/terms/{t['id']}/turn-down")
    assert down.status_code == 200 and down.json()["removed"] is False
    assert "proposal" not in down.json()["item"]["body"]
    assert (await o.post(f"{b}/terms/{t['id']}/accept")).status_code == 409
    assert (await _rows(o, b, _q(where=[{"term": "Open claim"}])))["rows"] == [[1]]


@pytest.mark.asyncio
async def test_only_the_proposer_or_a_data_owner_touches_a_proposed_term(studio):
    o, m, b = studio.owner, studio.member, studio.base
    await o.put(f"{b}/settings", json={"creators": "everyone"})
    mine = await _term(o, b, "Owner idea", OPEN)          # agreed (owner)
    theirs = await _term(m, b, "Member idea", OPEN)       # proposed (member)
    # the member edits their own proposal in place
    again = await m.put(f"{b}/items/{theirs['id']}", json={"body": {**OPEN, "definition": "Better words"}})
    assert again.status_code == 200 and again.json()["body"]["definition"] == "Better words"
    # a proposed term turned down is removed: it was never used
    down = await o.post(f"{b}/terms/{theirs['id']}/turn-down")
    assert down.status_code == 200 and down.json()["removed"] is True
    # the member may propose a change to an agreed term, but not delete it or turn down someone else's change
    assert (await m.put(f"{b}/items/{mine['id']}", json={"body": {**OPEN, "definition": "Mine now"}})).status_code == 200
    assert (await m.delete(f"{b}/items/{mine['id']}")).status_code == 403
    await o.put(f"{b}/items/{mine['id']}", json={"body": {**OPEN, "definition": "Owner's change"}})
    assert (await m.post(f"{b}/terms/{mine['id']}/turn-down")).status_code == 403


@pytest.mark.asyncio
async def test_a_data_owner_need_not_be_an_admin(studio):
    o, m, b = studio.owner, studio.member, studio.base
    await o.put(f"{b}/settings", json={"creators": "everyone"})
    t = await _term(o, b, "Open claim", OPEN)
    await o.put(f"{b}/items/{t['id']}", json={"body": {**OPEN, "definition": "Changed"}})
    assert (await m.post(f"{b}/terms/{t['id']}/accept")).status_code == 403
    bad = await o.put(f"{b}/settings", json={"data_owners": [{"principal_kind": "member_role", "principal_id": "member"}]})
    assert bad.status_code == 422                          # "every member" is not a data owner
    assert (await m.put(f"{b}/settings", json={"data_owners": [{"principal_kind": "user", "principal_id": studio.mid}]})).status_code == 403
    s = await o.put(f"{b}/settings", json={"data_owners": [{"principal_kind": "user", "principal_id": studio.mid}]})
    assert s.status_code == 200, s.text
    assert (await m.get(f"{b}/settings")).json()["is_data_owner"] is True
    assert (await m.post(f"{b}/terms/{t['id']}/accept")).status_code == 200
    # accepting checks the change again against the apps as they are now
    await o.put(f"{b}/items/{t['id']}", json={"body": {**OPEN, "definition": "Again"}})
    from routers import data_studio as RD
    from services.data_studio import org as O
    real = O.catalogue_for

    async def without_status(db, org_id):
        cat, found = await real(db, org_id)
        rec = cat.record("ab12.claims")
        rec.fields = [f for f in rec.fields if f.name != "status"]
        return cat, found
    import pytest as _p
    mp = _p.MonkeyPatch()
    mp.setattr(RD.O, "catalogue_for", without_status)
    try:
        gone = await m.post(f"{b}/terms/{t['id']}/accept")
    finally:
        mp.undo()
    assert gone.status_code == 422 and "status" in gone.json()["detail"].lower()
    # and a data owner marks Trusted (reports, boards, sources — not terms, which are agreed instead)
    r = await o.post(f"{b}/items", json={"kind": "report", "name": "r", "body": {"query": _q()}})
    await o.put(f"{b}/items/{r.json()['id']}/shares",
                json={"shares": [{"principal_kind": "user", "principal_id": studio.mid, "level": "viewer"}]})
    assert (await m.post(f"{b}/items/{r.json()['id']}/trust", json={"trusted": True})).status_code == 200
    assert (await o.post(f"{b}/items/{t['id']}/trust", json={"trusted": True})).status_code == 422


@pytest.mark.asyncio
async def test_saving_settings_keeps_what_it_was_not_asked_about(studio):
    """Found reading the code: PUT /settings kept only four keys, so the copy's refresh interval was wiped by any save."""
    o, b = studio.owner, studio.base
    assert (await o.put(f"{b}/settings", json={"refresh_minutes": 30})).status_code == 200
    assert (await o.put(f"{b}/settings", json={"links": False})).status_code == 200
    got = (await o.get(f"{b}/settings")).json()
    assert got["refresh_minutes"] == 30 and got["links"] is False
    assert (await o.put(f"{b}/settings", json={"refresh_minutes": 1})).status_code == 422


# ── numbers ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_number_term_keeps_its_own_conditions_and_a_rate_divides_two(studio):
    o, b = studio.owner, studio.base
    await _term(o, b, "Claims", CLAIMS)
    await _term(o, b, "Settled claims", SETTLED)
    await _term(o, b, "Paid out", PAID)
    # "Settled claims" counts settled ones even in a report about every claim, and per carrier
    out = await _rows(o, b, _q(measures=[{"key": "all", "term": "Claims"}, {"key": "s", "term": "Settled claims"},
                                         {"key": "p", "term": "Paid out"}]))
    assert out["rows"] == [[4, 3, 3900.0]]
    # the number's own condition and the report's are bound in the order the SQL reads them
    mixed = await _rows(o, b, _q(measures=[{"key": "p", "term": "Paid out"}, {"key": "n", "aggregation": "count"}],
                                 where=[{"field": "claimNumber", "op": "is_not", "value": "CL-1"}], dimensions=[{"field": "status"}]))
    assert sorted(mixed["rows"]) == [["Open", None, 1], ["Settled", 2900.0, 2]]
    rate = await _term(o, b, "Settlement rate", {"definition": "Share of claims settled", "record": "ab12.claims",
                                                  "rate": {"top": "Settled claims", "bottom": "Claims"}})
    assert rate["body"]["rate"] == {"top": "Settled claims", "bottom": "Claims"}
    out = await _rows(o, b, _q(measures=[{"key": "r", "term": "Settlement rate"}], dimensions=[{"field": "status"}]))
    assert sorted(out["rows"]) == [["Open", 0.0], ["Settled", 100.0]]
    whole = await _rows(o, b, _q(measures=[{"key": "r", "term": "Settlement rate"}]))
    assert whole["rows"] == [[75.0]] and "Settlement rate" in whole["how"]
    # a number's own conditions bind safely with "share of total" too (each written twice)
    share = await _rows(o, b, _q(measures=[{"key": "s", "term": "Settled claims", "as": "share"}], dimensions=[{"field": "status"}]))
    assert sorted(share["rows"]) == [["Open", 0.0], ["Settled", 100.0]]


@pytest.mark.asyncio
async def test_a_rate_is_refused_unless_it_divides_two_agreed_numbers_on_one_record(studio):
    o, b = studio.owner, studio.base
    await _term(o, b, "Open claim", OPEN)
    await _term(o, b, "Claims", CLAIMS)
    await _term(o, b, "Carriers", {"definition": "d", "record": "ab12.carriers", "measure": {"aggregation": "count"}})
    for top, bottom, words in (("Open claim", "Claims", "not an agreed number"),
                               ("Nothing", "Claims", "not an agreed number"),
                               ("Claims", "Carriers", "another kind of record"),
                               ("", "Claims", "on top and which below")):
        r = await o.post(f"{b}/items", json={"kind": "term", "name": f"r{top}{bottom}",
                                              "body": {"definition": "d", "record": "ab12.claims", "rate": {"top": top, "bottom": bottom}}})
        assert r.status_code == 422 and words in r.json()["detail"], (top, bottom, r.text)
    # a number used as a filter, a filter used as a number: refused in words, never quietly
    bad = await o.post(f"{b}/query", json={"query": _q(where=[{"term": "Claims"}])})
    assert bad.status_code == 422 and "is a number" in bad.json()["detail"]


# ── names, lineage, usage ──────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_rename_reaches_everything_that_names_the_term(studio):
    o, b = studio.owner, studio.base
    t = await _term(o, b, "Settled claims", SETTLED)
    await _term(o, b, "Claims", CLAIMS)
    rate = await _term(o, b, "Settlement rate", {"definition": "d", "record": "ab12.claims",
                                                  "rate": {"top": "Settled claims", "bottom": "Claims"}})
    rep = (await o.post(f"{b}/items", json={"kind": "report", "name": "Paid", "body": {
        "query": _q(measures=[{"key": "s", "term": "Settled claims"}])}})).json()
    assert (await o.post(f"{b}/items/{rep['id']}/trust", json={"trusted": True})).status_code == 200
    board = (await o.post(f"{b}/items", json={"kind": "board", "name": "Desk", "body": {"tiles": [
        {"title": "Paid", "report_id": rep["id"]}, {"title": "Inline", "query": _q(measures=[{"key": "s", "term": "settled CLAIMS"}])}]}})).json()

    lin = (await o.get(f"{b}/items/{t['id']}/lineage")).json()
    names = {(u["name"], u.get("via")) for u in lin["used_by"]}
    assert ("Settlement rate", None) in names and ("Paid", None) in names and ("Desk", None) in names

    await o.put(f"{b}/items/{t['id']}", json={"name": "Paid claims"})
    assert (await o.post(f"{b}/terms/{t['id']}/accept")).status_code == 200
    got_rep = (await o.get(f"{b}/items/{rep['id']}")).json()
    assert got_rep["body"]["query"]["measures"][0]["term"] == "Paid claims" and got_rep["trusted"] is True
    got_board = (await o.get(f"{b}/items/{board['id']}")).json()
    assert got_board["body"]["tiles"][1]["query"]["measures"][0]["term"] == "Paid claims"
    got_rate = (await o.get(f"{b}/items/{rate['id']}")).json()
    assert got_rate["body"]["rate"]["top"] == "Paid claims"
    assert (await _rows(o, b, got_rep["body"]["query"]))["rows"] == [[3]]
    # and a board's lineage names the report and the term it reaches through it
    bl = (await o.get(f"{b}/items/{board['id']}/lineage")).json()
    assert {"Paid", "Paid claims"} <= {u["name"] for u in bl["uses"]}


@pytest.mark.asyncio
async def test_trusted_is_dropped_on_rename_and_move_and_usage_is_counted(studio):
    o, m, b = studio.owner, studio.member, studio.base
    rep = (await o.post(f"{b}/items", json={"kind": "report", "name": "r", "body": {"query": _q()}})).json()
    folder = (await o.post(f"{b}/items", json={"kind": "folder", "name": "f", "body": {}})).json()
    await o.post(f"{b}/items/{rep['id']}/trust", json={"trusted": True})
    assert (await o.put(f"{b}/items/{rep['id']}", json={"name": "r2"})).json()["trusted"] is False
    await o.post(f"{b}/items/{rep['id']}/trust", json={"trusted": True})
    moved = await o.put(f"{b}/items/{rep['id']}", json={"folder_id": folder["id"], "move": True})
    assert moved.status_code == 200 and moved.json()["trusted"] is False
    await o.put(f"{b}/items/{rep['id']}/shares",
                json={"shares": [{"principal_kind": "member_role", "principal_id": "member", "level": "viewer"}]})
    for c in (o, o, m):
        assert (await c.get(f"{b}/items/{rep['id']}")).status_code == 200
    u = (await o.get(f"{b}/items/{rep['id']}/usage")).json()
    assert u["opens_30d"] == 3 and u["people_30d"] == 2 and u["last_opened"]
    from services.data_studio import items as I
    assert "link_opened" in I.AUDITED and {"term_proposed", "term_agreed", "term_turned_down"} <= I.AUDITED


@pytest.mark.asyncio
async def test_a_lineage_never_names_what_the_reader_may_not_open(studio):
    o, m, b = studio.owner, studio.member, studio.base
    t = await _term(o, b, "Open claim", OPEN)
    await o.post(f"{b}/items", json={"kind": "report", "name": "Board pay secrets",
                                     "body": {"query": _q(where=[{"term": "Open claim"}])}})
    lin = (await m.get(f"{b}/items/{t['id']}/lineage")).json()       # every member reads a term
    assert lin["used_by"] == [] and lin["hidden"] == 1
    assert (await m.get(f"{b}/items/{uuid.uuid4()}/lineage")).status_code == 404


# ── answers follow terms ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_an_answer_that_copied_a_terms_conditions_is_stored_as_the_term(studio, monkeypatch):
    import json
    o, b = studio.owner, studio.base
    await _term(o, b, "Open claim", OPEN)
    await _term(o, b, "Paid out", {**PAID, "where": []})
    reply = {"query": _q(measures=[{"key": "p", "aggregation": "sum", "field": "approvedPayoutAmount"}],
                         where=[{"field": "status", "op": "is", "value": "open"},
                                {"field": "claimNumber", "op": "is_not", "value": "CL-9"}])}
    monkeypatch.setattr("services.llm_client.complete", lambda **k: json.dumps(reply))
    r = await o.post(f"{b}/ask", json={"question": "how much on open claims since 2020"})
    assert r.status_code == 200 and r.json()["kind"] == "answer", r.text
    q = r.json()["query"]
    assert {"term": "Open claim"} in q["where"] and len(q["where"]) == 2
    assert q["measures"][0]["term"] == "Paid out"
    # a proposal is never told to the AI
    from routers import data_studio as RD
    from database import async_session
    await o.put(f"{b}/settings", json={"creators": "everyone"})
    await _term(studio.member, b, "Secret plan", OPEN)
    async with async_session() as db:
        names = [t["name"] for t in await RD._terms(db, uuid.UUID(studio.org))]
    assert "Secret plan" not in names and "Open claim" in names
