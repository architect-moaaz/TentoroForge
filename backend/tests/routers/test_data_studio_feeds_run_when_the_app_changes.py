"""A feed may run "when the app's data changes" (spec §9.2): after each copy of the apps' data, run it if its source
now holds something other than it held when the feed last ran. Turning the choice on never writes by itself, a feed
runs once per copy, and a feed can never run on its own writes."""
from __future__ import annotations

import datetime as dt
import uuid

import pytest

from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture
from tests import test_data_studio_answers_from_the_apps_data as base_data


def _body(**extra):
    return {"from": {"record": "ab12.claims"}, "steps": [], "to": {"kind": "dataset", "name": "Claims copy"},
            "mapping": {}, "on_change": True, **extra}


def _copy_again(org_id: str, monkeypatch, claims):
    from services.data_studio import sync

    monkeypatch.setattr(base_data, "CLAIMS", claims)
    sync.copy_all(uuid.UUID(org_id), base_data._cat(), {"ab12": ("postgres://stand-in", "preview")}, reader=base_data._reader)


def test_the_same_rows_in_any_order_have_one_digest_and_any_change_has_another():
    import pyarrow as pa
    from services.data_studio import sync

    a = pa.table({"id": ["k1", "k2", "k3"], "n": [1, 2, 2]})
    assert sync.digest_of(a) == sync.digest_of(a.take([2, 0, 1]))
    assert sync.digest_of(a) != sync.digest_of(pa.table({"id": ["k1", "k2", "k3"], "n": [1, 2, 3]}))
    assert sync.digest_of(a) != sync.digest_of(a.slice(0, 2))
    # two equal rows are not the same as none: they are not cancelled out
    assert sync.digest_of(pa.table({"x": [1, 1]})) != sync.digest_of(pa.table({"x": [2, 2]}))
    assert sync.digest_of(pa.table({"x": [1, 1]})) != sync.digest_of(pa.table({"x": pa.array([], pa.int64())}))


@pytest.mark.asyncio
async def test_a_feed_runs_after_a_copy_that_changed_its_source_and_only_then(studio, monkeypatch):
    from services.data_studio import feeds as F

    o, b = studio.owner, studio.base
    made = await o.post(f"{b}/feeds", json={"name": "Claims → copy", "body": _body()})
    assert made.status_code == 201, made.text
    fid = made.json()["id"]
    first = made.json()["body"]["seen"]["digest"]
    assert first                                                           # noted when the choice was made, nothing ran
    assert (await o.get(f"{b}/items/{fid}/runs")).json() == []

    oid = studio.org
    assert await F.run_on_changes(uuid.UUID(oid)) == []                   # the copy has not changed

    _copy_again(oid, monkeypatch, list(reversed(base_data.CLAIMS)))        # the same rows, another order
    assert await F.run_on_changes(uuid.UUID(oid)) == []

    new = base_data.CLAIMS + [("k99", "CL-99", "c1", "Open", 5.0, base_data.TODAY, "DE00")]
    _copy_again(oid, monkeypatch, new)                                     # a claim was added in the app
    ran = await F.run_on_changes(uuid.UUID(oid))
    assert [r["status"] for r in ran] == ["done"], ran
    runs = (await o.get(f"{b}/items/{fid}/runs")).json()
    assert len(runs) == 1 and runs[0]["dry_run"] is False
    assert (await o.get(f"{b}/items/{fid}")).json()["body"]["seen"]["digest"] != first

    assert await F.run_on_changes(uuid.UUID(oid)) == []                   # once per change, not once per copy
    _copy_again(oid, monkeypatch, new)
    assert await F.run_on_changes(uuid.UUID(oid)) == []


@pytest.mark.asyncio
async def test_a_feed_not_set_to_run_on_change_or_paused_never_does(studio, monkeypatch):
    from services.data_studio import feeds as F

    o, b = studio.owner, studio.base
    plain = (await o.post(f"{b}/feeds", json={"name": "Plain", "body": _body(on_change=False)})).json()
    paused = (await o.post(f"{b}/feeds", json={"name": "Paused", "body": _body(paused=True)})).json()
    assert "seen" not in plain["body"]
    _copy_again(studio.org, monkeypatch, base_data.CLAIMS + [("k98", "CL-98", "c1", "Open", 1.0, base_data.TODAY, "DE00")])
    assert await F.run_on_changes(uuid.UUID(studio.org)) == []
    for fid in (plain["id"], paused["id"]):
        assert (await o.get(f"{b}/items/{fid}/runs")).json() == []


@pytest.mark.asyncio
async def test_a_feed_cannot_run_on_the_changes_its_own_writes_make(studio):
    o, b = studio.owner, studio.base
    loop = {"from": {"record": "ab12.claims"}, "steps": [], "on_change": True,
            "to": {"kind": "app", "record": "ab12.claims", "side": "test", "match_on": "claimNumber"},
            "mapping": {"claimNumber": "claim_number"}}
    r = await o.post(f"{b}/feeds", json={"name": "Loop", "body": loop})
    assert r.status_code == 422 and "own writes" in r.json()["detail"]
    ok = await o.post(f"{b}/feeds", json={"name": "Fine", "body": {**loop, "on_change": False}})
    assert ok.status_code == 201
    again = await o.put(f"{b}/feeds/{ok.json()['id']}", json={"name": "Fine", "body": {**loop, "on_change": True}})
    assert again.status_code == 422


@pytest.mark.asyncio
async def test_a_person_cannot_set_what_the_feed_has_seen(studio, monkeypatch):
    from services.data_studio import feeds as F

    o, b = studio.owner, studio.base
    fid = (await o.post(f"{b}/feeds", json={"name": "F", "body": _body(seen={"digest": "forged"})})).json()
    assert fid["body"]["seen"]["digest"] != "forged"
    upd = await o.put(f"{b}/feeds/{fid['id']}", json={"name": "F", "body": _body(seen={"digest": "forged"})})
    assert upd.json()["body"]["seen"]["digest"] == fid["body"]["seen"]["digest"]
