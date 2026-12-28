"""Drilling anywhere through the routes: a report on screen goes down by the grouping a person picks; a board that
shows its owner's numbers goes down only the way its report does (its groupings, its saved drill path), so a viewer
can't break the owner's numbers down by anything they like, and is offered nothing to pick from.
"""
from __future__ import annotations

import pytest

from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture

BY_STATUS = {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}], "dimensions": [{"field": "status"}]}
SETTLED = [{"field": "status", "value": "Settled"}]


@pytest.mark.asyncio
async def test_a_report_on_screen_drills_down_by_the_grouping_picked(studio):
    o, b = studio.owner, studio.base
    r = await o.post(f"{b}/drill", json={"query": BY_STATUS, "at": SETTLED, "to": "down", "by": {"field": "carrierId"}})
    assert r.status_code == 200, r.text
    out = r.json()
    assert dict(out["rows"]) == {"Maersk Line": 2, "DB Schenker": 1} and out["drilled"] == "Status Settled, by carrier"
    assert out["drill"]["by"]
    bad = await o.post(f"{b}/drill", json={"query": BY_STATUS, "at": SETTLED, "to": "down", "by": {"field": "claimantBankAccount"}})
    assert bad.status_code == 422 and "sensitive" in bad.json()["detail"]


@pytest.mark.asyncio
async def test_the_owners_numbers_go_down_their_reports_path_and_no_other_way(studio):
    o, m, b = studio.owner, studio.member, studio.base
    q = {**BY_STATUS, "drill_path": [{"field": "status"}, {"field": "carrierId"}]}
    rid = (await o.post(f"{b}/items", json={"kind": "report", "name": "By status", "body": {"query": q}})).json()["id"]
    await o.put(f"{b}/items/{rid}/shares", json={"shares": [{"principal_kind": "user", "principal_id": studio.mid, "level": "viewer"}],
                                                 "rows": "same"})
    shown = await m.post(f"{b}/items/{rid}/run", json={})
    assert shown.status_code == 200, shown.text
    tile = shown.json()["tiles"][0]
    assert tile["drill"]["by"] == [] and [p["field"] for p in tile["drill"]["path"]] == ["status", "carrierId"]
    picked = await m.post(f"{b}/items/{rid}/run", json={"drill": {"tile": "t1", "steps": [
        {"at": SETTLED, "to": "down", "by": {"field": "dateFiled"}}]}})
    assert picked.status_code == 422 and "owner's numbers" in picked.json()["detail"]
    down = await m.post(f"{b}/items/{rid}/run", json={"drill": {"tile": "t1", "at": SETTLED, "to": "down"}})
    assert down.status_code == 200, down.text
    assert dict(down.json()["tiles"][0]["rows"]) == {"Maersk Line": 2, "DB Schenker": 1}
    # the same report shared to show each viewer their own rows: the member may pick
    await o.put(f"{b}/items/{rid}/shares", json={"shares": [{"principal_kind": "user", "principal_id": studio.mid, "level": "viewer"}],
                                                 "rows": "own"})
    own = await m.post(f"{b}/items/{rid}/run", json={"drill": {"tile": "t1", "steps": [
        {"at": SETTLED, "to": "down", "by": {"field": "carrierId"}}]}})
    assert own.status_code == 200, own.text
    assert own.json()["tiles"][0]["drill"]["by"]
