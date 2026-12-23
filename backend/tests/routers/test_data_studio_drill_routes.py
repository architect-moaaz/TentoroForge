"""Drilling through the routes (plan 2026-12-22-data-studio-beyond.md, part B): as the owner, as a member who sees
their own rows, on a board that shows its owner's numbers, and through a link. The records behind a number are shown
only when the rows are the viewer's own; a link's cut holds; a fixed-view link can't be drilled.
"""
from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from main import app
from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture

BY_STATUS = {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}], "dimensions": [{"field": "status"}]}
BY_STATUS_AND_CARRIER = {**BY_STATUS, "dimensions": [{"field": "status"}, {"field": "carrierId"}]}
SETTLED = [{"field": "status", "value": "Settled"}]


@pytest.mark.asyncio
async def test_a_report_on_screen_drills_to_its_records(studio):
    o, b = studio.owner, studio.base
    r = await o.post(f"{b}/drill", json={"query": BY_STATUS, "at": SETTLED, "to": "records"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert sorted(row[0] for row in out["rows"]) == ["CL-1", "CL-2", "CL-4"]
    assert out["drilled"] == "The records behind Status Settled" and out["chart"] == "table"
    bad = await o.post(f"{b}/drill", json={"query": BY_STATUS, "at": SETTLED, "to": "down"})
    assert bad.status_code == 422 and "nothing finer" in bad.json()["detail"]


@pytest.mark.asyncio
async def test_a_member_drills_into_their_own_rows_only(studio):
    o, m, b = studio.owner, studio.member, studio.base
    rid = (await o.post(f"{b}/items", json={"kind": "report", "name": "By status", "body": {"query": BY_STATUS}})).json()["id"]
    await o.put(f"{b}/items/{rid}/shares", json={"shares": [{"principal_kind": "user", "principal_id": studio.mid, "level": "viewer"}]})
    r = await m.post(f"{b}/items/{rid}/run", json={"drill": {"tile": "t1", "at": SETTLED, "to": "records"}})
    assert r.status_code == 200, r.text
    # the member may read k1 and k2 only (the stand-in door): never CL-4, though the owner's bar counted it
    assert sorted(row[0] for row in r.json()["tiles"][0]["rows"]) == ["CL-1", "CL-2"]


@pytest.mark.asyncio
async def test_a_board_showing_its_owners_numbers_drills_down_but_never_into_the_owners_records(studio):
    o, m, b = studio.owner, studio.member, studio.base
    rid = (await o.post(f"{b}/items", json={"kind": "report", "name": "By status and carrier", "body": {"query": BY_STATUS_AND_CARRIER}})).json()["id"]
    await o.put(f"{b}/items/{rid}/shares", json={"shares": [{"principal_kind": "user", "principal_id": studio.mid, "level": "viewer"}],
                                                 "rows": "same"})
    refused = await m.post(f"{b}/items/{rid}/run", json={"drill": {"tile": "t1", "at": SETTLED, "to": "records"}})
    assert refused.status_code == 422 and "owner's numbers" in refused.json()["detail"]
    down = await m.post(f"{b}/items/{rid}/run", json={"drill": {"tile": "t1", "at": SETTLED, "to": "down"}})
    assert down.status_code == 200, down.text
    tile = down.json()["tiles"][0]
    assert dict(tile["rows"]) == {"Maersk Line": 2, "DB Schenker": 1} and tile["drilled"] == "Status Settled, by carrier"


@pytest.mark.asyncio
async def test_a_link_drills_only_when_it_may_be_changed_and_its_cut_holds(studio):
    o, b = studio.owner, studio.base
    rid = (await o.post(f"{b}/items", json={"kind": "report", "name": "By status and carrier", "body": {"query": BY_STATUS_AND_CARRIER}})).json()["id"]
    fixed = (await o.post(f"{b}/items/{rid}/links", json={"cut": [{"label": "Status", "value": "Open"}], "cut_label": "Open"})).json()["token"]
    editable = (await o.post(f"{b}/items/{rid}/links", json={"cut": [{"label": "Status", "value": "Open"}], "cut_label": "Open",
                                                             "mode": "edit"})).json()["token"]
    anyone = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        d = {"tile": "t1", "at": SETTLED, "to": "down"}
        assert (await anyone.post(f"/api/studio-links/{fixed}/open", json={"drill": d})).status_code == 403
        r = await anyone.post(f"/api/studio-links/{editable}/open", json={"drill": d})
        assert r.status_code == 200, r.text
        assert r.json()["tiles"][0]["rows"] == []          # drilling into Settled through an Open-only link finds nothing
        rec = await anyone.post(f"/api/studio-links/{editable}/open", json={"drill": {**d, "to": "records"}})
        assert rec.status_code == 422 and "owner's numbers" in rec.json()["detail"]
        # an open is counted once; filtering and drilling the opened link reads it further, not again
        await anyone.post(f"/api/studio-links/{editable}/open", json={})
        await anyone.post(f"/api/studio-links/{editable}/open", json={"filters": [{"label": "Carrier", "value": "Maersk Line"}]})
        links = (await o.get(f"{b}/items/{rid}/links")).json()
        links = links.get("links", links) if isinstance(links, dict) else links
        assert [x["opens"] for x in links if x.get("mode") == "edit"] == [1]
    finally:
        await anyone.aclose()


@pytest.mark.asyncio
async def test_why_a_number_changed_follows_the_persons_rows(studio):
    o, m, b = studio.owner, studio.member, studio.base
    q = {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}],
         "period": {"field": "dateFiled", "window": "last_30_days"}}
    owner = (await o.post(f"{b}/explain", json={"query": q})).json()
    assert owner["change"] == 1 and "MSC" in owner["said"]
    # the member reads claims k1 and k2 only: one in each period, so for them nothing changed
    member = (await m.post(f"{b}/explain", json={"query": q})).json()
    assert member["change"] == 0 and "MSC" not in member["said"]
    bad = await o.post(f"{b}/explain", json={"query": {**q, "period": None}})
    assert bad.status_code == 422 and "give it a period" in bad.json()["detail"]
